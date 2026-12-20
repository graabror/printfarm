"""Performance review 2026-12-09 (1000 printers): one test per finding, by counting work, not by timing it.

H1 and N1 are in tests/test_tile_scaling.py. Measured numbers are in docs/features/tiles-and-control.md (scripts/loadtest.py).
"""
from __future__ import annotations

import asyncio
import gzip
import json
import re
import time

import pytest
from fastapi.testclient import TestClient

from app.adapters.base import PrinterConfig
from app.db import Database, PerWrite
from app.domain.jobs import JobService, JobServiceConfig
from app.domain.status import StatusDelta
from app.web.access import AccessPolicy
from app.web.app import create_app
from app.web.tilehub import Listener, MAX_PENDING, patch_of
from tests.conftest import login, make_manager
from tests.test_web import _sse, build


# --- PerWrite: one read until the next write ---------------------------------------------------
def test_a_value_read_once_is_kept_until_something_is_written():
    db = Database(":memory:")
    reads = []
    cached = PerWrite(db, lambda: reads.append(1) or len(db.all("SELECT * FROM settings")))
    assert cached.get() == 0 and cached.get() == 0 and len(reads) == 1
    db.execute("INSERT INTO settings (key, value, updated_by, updated_at) VALUES ('x', '1', 't', 't')")
    assert cached.get() == 1 and len(reads) == 2
    db.execute("UPDATE settings SET value = '1' WHERE key = 'nothing'")  # changes no row
    assert cached.get() == 1 and len(reads) == 2


# --- M2: the job's picture is found by an indexed column, and a miss is asked once -------------------
def _jobs(tmp_path, clock):
    m, _ = make_manager(clock)
    db = Database(str(tmp_path / "db.sqlite3"))
    return db, m


def _old_job(db, i: int, marker: str) -> None:
    ts = "2026-01-01T00:00:00+00:00"
    db.execute("INSERT INTO jobs (printer_id, printer_name, printer_model, original_name, stored_path, sha256, size, "
               "material, profile, verdict, verdict_reasons, marker, remote_name, state, outcome, created_by, "
               "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               ("p1s", "P1S", "P1S", "a.gcode.3mf", "/dev/null", f"{i:064x}", 1, "PLA", "{}", "OK", "[]", f"k{i}",
                f"a_{marker}.gcode.3mf", "START_OBSERVED", "FINISHED", "t", ts, ts))


def test_an_old_job_is_found_by_its_marker_column_not_by_like(tmp_path, clock, monkeypatch):
    db, m = _jobs(tmp_path, clock)
    _old_job(db, 1, "pf0000aaaa")  # written before migration 50: no marker column yet
    svc = JobService(db, m, JobServiceConfig(files_dir=tmp_path / "files"))
    svc._by_marker.clear()  # older than the newest markers kept in memory
    assert db.one("SELECT name_marker FROM jobs WHERE id = 1")["name_marker"] == "pf0000aaaa"  # filled at start-up
    plan = db.all("EXPLAIN QUERY PLAN SELECT id FROM jobs WHERE name_marker = ? ORDER BY id DESC LIMIT 1", ("x",))
    assert any("jobs_name_marker" in r["detail"] for r in plan)
    seen = []
    db._conn.set_trace_callback(seen.append)
    try:
        svc.thumbnail_url_for("p1s", "a_pf0000aaaa.gcode.3mf")
        assert not any("LIKE" in q for q in seen)
        seen.clear()
        assert svc.thumbnail_url_for("p1s", "other_pf0000bbbb.gcode.3mf") is None
        assert svc.thumbnail_url_for("p1s", "other_pf0000bbbb.gcode.3mf") is None
        assert sum("name_marker" in q for q in seen) == 1  # the miss is remembered
    finally:
        db._conn.set_trace_callback(None)


def test_a_new_job_takes_its_marker_out_of_the_misses(tmp_path, clock):
    db, m = _jobs(tmp_path, clock)
    svc = JobService(db, m, JobServiceConfig(files_dir=tmp_path / "files"))
    assert svc.thumbnail_url_for("p1s", "x_pf0000cccc.gcode.3mf") is None
    assert "pf0000cccc" in svc._no_marker
    _old_job(db, 2, "pf0000cccc")
    jid = db.one("SELECT id FROM jobs WHERE marker = 'k2'")["id"]
    svc._remember_marker(jid, "x_pf0000cccc.gcode.3mf", "k2")
    assert "pf0000cccc" not in svc._no_marker and svc._by_marker["pf0000cccc"] == jid
    assert db.one("SELECT name_marker FROM jobs WHERE id = ?", (jid,))["name_marker"] == "pf0000cccc"


def test_the_tiles_ask_the_database_once_per_picture_not_once_per_printer(tmp_path, clock, services):
    """N+1: the active start, the app's job, the waiting job and the projects switch are read once for all tiles."""
    fleet = [PrinterConfig(id=f"s{i}", name=f"S{i:03d}", vendor="bambu", model="P1S", transport="sim",
                           stale_after_s=30) for i in range(40)]
    m, _ = make_manager(clock, fleet)
    jobs = JobService(services.auth.db, m, JobServiceConfig(files_dir=tmp_path / "files"))
    app = create_app(m, services.auth, services.repo, start_manager=False, jobs=jobs)
    with TestClient(app) as c:
        login(c)
        c.get("/api/wall")
        seen = []
        services.auth.db._conn.set_trace_callback(seen.append)
        try:
            assert len(c.get("/api/wall").json()["tiles"]) == 40
        finally:
            services.auth.db._conn.set_trace_callback(None)
        per_tile = [q for q in seen if "printer_id = ?" in q or "FROM settings WHERE key = ?" in q]
        assert len(per_tile) < 10, per_tile


# --- M1: the tiles are built once and only the changed fields are sent -------------------------------
def test_a_patch_has_only_what_changed():
    old = {"id": "a", "x": 1, "y": 2, "gone": 3, "age_s": 5}
    new = {"id": "a", "x": 1, "y": 4, "z": 5, "age_s": 6}
    assert patch_of(old, new) == {"id": "a", "y": 4, "z": 5, "_del": ["gone"], "age_s": 6}
    assert patch_of(old, {**old, "age_s": 9}) == {"id": "a"}  # the age alone is counted by the browser


@pytest.mark.anyio
async def test_a_slow_stream_gets_a_new_picture_instead_of_a_long_queue():
    li = Listener("en")
    for i in range(MAX_PENDING + 1):
        li.push(i + 1, f"t{i}")
    assert li.resync and li.pending == []


@pytest.mark.anyio
async def test_two_streams_share_one_build_of_each_tile(clock, services):
    m, f, app = build(clock, services, access=AccessPolicy(services.auth, mode="off"), coalesce_s=0.05)
    hub = app.state.hub
    built = []
    orig = hub.build
    hub.build = lambda v, lang: built.append(v["id"]) or orig(v, lang)

    def burst():
        m.sink_for("p1s").update(StatusDelta(progress_pct=50.0))

    a = asyncio.ensure_future(_sse(app, "", lambda ev: len(ev) >= 2))
    await asyncio.sleep(0.2)
    built.clear()
    events = await _sse(app, "", lambda ev: len(ev) >= 2, push=burst)
    first = await a
    assert built.count("p1s") == 1  # one build for both streams (and the notifications)
    assert first[1][1]["patches"][0]["id"] == "p1s"
    patch = events[1][1]["patches"][0]
    assert patch["id"] == "p1s" and "name" not in patch and patch["d"]["progress"] == "50 %"


@pytest.mark.anyio
async def test_the_attention_page_stream_carries_only_what_the_page_reads(clock, services):
    m, f, app = build(clock, services, access=AccessPolicy(services.auth, mode="off"), coalesce_s=0.05)
    events, done = [], asyncio.Event()

    async def receive():
        await done.wait()
        return {"type": "http.disconnect"}

    async def send(msg):
        if msg["type"] == "http.response.body" and b"event: snapshot" in msg.get("body", b""):
            events.append(json.loads(msg["body"].decode().split("data: ", 1)[1]))
            done.set()

    scope = {"type": "http", "method": "GET", "path": "/events", "raw_path": b"/events",
             "query_string": b"only=attention", "headers": [(b"host", b"test")], "client": ("127.0.0.1", 5000),
             "server": ("test", 80), "scheme": "http", "http_version": "1.1", "root_path": ""}
    task = asyncio.ensure_future(app(scope, receive, send))
    await asyncio.wait_for(done.wait(), 5)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert {k for t in events[0]["tiles"] for k in t} <= {"id", "attention", "attention_text"}


def test_the_notifications_use_the_walls_tiles(clock, services):
    m, f, app = build(clock, services)
    assert app.state.hub.on_round  # the notifier is one of the hub's listeners; it builds no tiles of its own


def test_the_attention_count_reads_the_kept_tiles(clock, services):
    m, f, app = build(clock, services)
    hub = app.state.hub
    hub.tiles["en"] = {"a": {"attention": True}, "b": {"attention": False}, "c": {"attention": True}}
    assert hub.attention_count("en") == 2


# --- M4: the XL graphs come in one request ----------------------------------------------------------
def test_the_temperature_graphs_of_many_printers_come_in_one_answer(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        r = c.get("/api/temps?ids=p1s,core,nope")
        assert r.status_code == 200 and set(r.json()) == {"p1s", "core"}
        assert "points" in r.json()["p1s"]
    wall = (app.state.hub.__class__.__module__ and open("app/web/static/js/wall.js", encoding="utf-8").read())
    assert '"/api/temps?ids="' in wall and '"/temps"' not in wall


# --- L2: static files with their version, kept a year, compressed -----------------------------------
def test_static_files_have_their_version_in_the_address_and_are_kept(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        page = c.get("/").text
        srcs = re.findall(r'(?:src|href)="(/static/(?:js|css)/[^"]+)"', page)
        assert srcs and all(re.search(r"\?v=[0-9a-f]{12}$", s) for s in srcs), srcs
        js = [s for s in srcs if "wall.js" in s][0]
        r = c.get(js, headers={"Accept-Encoding": "gzip"})
        assert r.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert r.headers["content-encoding"] == "gzip"
        assert r.headers["content-security-policy"]  # the security headers go on compressed answers too
        assert c.get("/static/js/wall.js").headers["cache-control"] == "no-cache"  # without a version: ask again
        html = c.get("/", headers={"Accept-Encoding": "gzip"})
        assert "content-encoding" not in html.headers  # pages carry the form token: not compressed (BREACH)
        assert html.headers["cache-control"] == "no-store"
        # Only a found file is kept for a year: a 404 (or a refusal) cached by a proxy would break the page until the
        # next release (security review 2026-12-09, LOW 1). A 304 revalidation keeps the file's own rule.
        missing = c.get("/static/js/no-such-file.js?v=0123456789ab")
        assert missing.status_code == 404 and missing.headers["cache-control"] == "no-store"
        again = c.get("/static/js/wall.js", headers={"If-None-Match": c.get("/static/js/wall.js").headers["etag"]})
        assert again.status_code == 304 and again.headers["cache-control"] == "no-cache"


def test_every_template_names_its_static_files_through_asset():
    from pathlib import Path
    for p in Path("app/web/templates").glob("*.html"):
        text = re.sub(r"\{#.*?#\}", "", p.read_text(encoding="utf-8"), flags=re.S)
        assert not re.search(r'"/static/(js|css)/', text), p.name


# --- N2, N4, N5 ----------------------------------------------------------------------------------
def test_the_printer_picture_is_looked_up_once_in_a_while(monkeypatch):
    from app import models
    calls = []
    real = models._photo_lookup
    monkeypatch.setattr(models, "_photo_lookup", lambda n: calls.append(n) or real(n))
    models._photo_seen.clear()
    for _ in range(100):
        models.photo_file("bambu-enclosed.png")
    assert len(calls) == 1


def test_one_tls_context_for_every_bambu_connection():
    from app.adapters.bambu.adapter import tls_context
    assert tls_context() is tls_context()


def test_the_firmware_is_stored_when_it_changes_not_on_every_message(clock):
    stored = []
    m, _ = make_manager(clock)
    m.on_firmware = lambda pid, fw: stored.append(fw)
    s = m.sink_for("p1s")
    s.session_started()
    for _ in range(20):
        s.update(StatusDelta(firmware="01.08.00.00"))
    s.update(StatusDelta(firmware="01.09.00.00"))
    assert stored == ["01.08.00.00", "01.09.00.00"]
    clock.advance(m.seen_every_s + 1)
    s.update(StatusDelta(firmware="01.09.00.00"))  # its "last seen" is kept fresh now and then
    assert len(stored) == 3


def test_a_gzip_answer_is_still_json(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        r = c.get("/api/wall", headers={"Accept-Encoding": "gzip"})
        assert r.headers.get("content-encoding") == "gzip" and len(r.json()["tiles"]) == 2
        assert gzip  # the client unpacks it by itself


# --- Code review 2026-12-09 of the branch ------------------------------------------------------------
def _hub(clock, build, **kw):
    from app.web.tilehub import TileHub
    m, _ = make_manager(clock)
    return m, TileHub(m, build, coalesce_s=0.01, base_langs=lambda: ["en"], **kw)


async def _until(pred, timeout=2.0):
    end = asyncio.get_event_loop().time() + timeout
    while not pred():
        assert asyncio.get_event_loop().time() < end, "timed out"
        await asyncio.sleep(0.01)


@pytest.mark.anyio
async def test_one_tile_that_cannot_be_built_does_not_stop_the_hub(clock, caplog):
    """M1: a tile_for that raises keeps the last picture of that tile, logs, and the next round goes on."""
    calls = {"n": 0, "fail": False}

    def build(v, lang):
        calls["n"] += 1
        if calls["fail"] and v["id"] == "p1s":
            calls["fail"] = False
            raise RuntimeError("bad data")
        return {"id": v["id"], "attention": False, "n": calls["n"]}

    m, hub = _hub(clock, build)
    task = hub.start()
    try:
        await _until(lambda: "p1s" in hub.tiles.get("en", {}))
        before = hub.tiles["en"]["p1s"]
        calls["fail"] = True
        with caplog.at_level("ERROR"):
            m.republish("p1s")
            await _until(lambda: not calls["fail"])
            await asyncio.sleep(0.05)
        assert hub.tiles["en"]["p1s"] is before  # the last picture is kept
        assert "could not be built" in caplog.text
        m.republish("p1s")
        await _until(lambda: hub.tiles["en"]["p1s"] is not before)  # and the next round builds it again
        assert not task.done()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.anyio
async def test_a_round_that_fails_is_logged_and_the_hub_goes_on(clock, caplog, monkeypatch):
    """M1: an error outside the tile build (here in the round itself) does not end the hub's task."""
    m, hub = _hub(clock, lambda v, lang: {"id": v["id"], "attention": False})
    real, state = hub._round, {"boom": True}

    async def round_(pids, removed):
        if state["boom"]:
            state["boom"] = False
            raise RuntimeError("round failed")
        await real(pids, removed)

    monkeypatch.setattr(hub, "_round", round_)
    task = hub.start()
    try:
        await _until(lambda: "en" in hub.tiles)
        with caplog.at_level("ERROR"):
            m.republish("p1s")
            await _until(lambda: not state["boom"])
            await asyncio.sleep(0.05)
        assert not task.done() and "round of the live tiles failed" in caplog.text
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.anyio
async def test_after_a_round_that_failed_part_way_every_stream_gets_a_new_picture(clock, monkeypatch):
    """N6: a tile kept in the hub whose patch was never sent would stay stale in the browser; the stream is told to
    send a new picture instead."""
    state = {"n": 0}
    m, hub = _hub(clock, lambda v, lang: {"id": v["id"], "attention": False, "n": state["n"]})
    real = hub._round

    async def round_(pids, removed):
        state["n"] += 1
        if state["n"] == 1:
            hub.tiles["en"]["p1s"] = {"id": "p1s", "attention": False, "n": 99}  # changed here, never sent
            raise RuntimeError("failed after a tile was updated")
        await real(pids, removed)

    monkeypatch.setattr(hub, "_round", round_)
    task = hub.start()
    try:
        await _until(lambda: "en" in hub.tiles)
        li = hub.listen("en")
        at = hub.round
        m.republish("p1s")
        await _until(lambda: state["n"] >= 1)
        await asyncio.sleep(0.05)
        assert li.resync and hub.round > at  # the stream sends a new picture made from the kept tiles
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.anyio
async def test_a_hub_that_stops_with_an_error_is_started_again(clock, monkeypatch):
    """M1: the watchdog. A cancelled hub (the app stops) stays stopped."""
    import app.web.tilehub as th
    monkeypatch.setattr(th, "RESTART_S", 0.01)
    m, hub = _hub(clock, lambda v, lang: {"id": v["id"], "attention": False})
    real, state = hub.run, {"n": 0}

    async def run():
        state["n"] += 1
        if state["n"] == 1:
            raise RuntimeError("stopped")
        await real()

    monkeypatch.setattr(hub, "run", run)
    first = hub.start()
    await _until(lambda: state["n"] == 2)
    assert hub._task is not first and hub.restarts == 1 and state["n"] == 2
    second = hub._task
    second.cancel()
    await asyncio.gather(second, return_exceptions=True)
    await asyncio.sleep(0.05)
    assert hub._task is second and hub.restarts == 1


def test_a_write_during_the_load_makes_the_next_read_load_again(tmp_path):
    """M2: the count from before the load marks the value; a write that lands while it loads is seen next time."""
    db = Database(tmp_path / "t.sqlite3")
    db.execute("CREATE TABLE t (v INTEGER)")
    db.execute("INSERT INTO t (v) VALUES (1)")
    state = {"write": True}

    def load():
        v = db.one("SELECT v FROM t")["v"]
        if state["write"]:  # as a worker thread on the same connection would, between the read and the end
            state["write"] = False
            db.execute("UPDATE t SET v = 2")
        return v

    pw = PerWrite(db, load)
    assert pw.get() == 1
    assert pw.get() == 2  # not 1 kept as fresh


@pytest.mark.anyio
async def test_what_changes_without_a_status_message_reaches_the_tile_within_the_probe(clock):
    """L1: a hold (or maintenance, a waiting Start …) changes the probe's key; the tile is built again within
    about PROBE_S, not the 60 s of the full refresh."""
    held = {"p1s": False}
    m, hub = _hub(clock, lambda v, lang: {"id": v["id"], "attention": held[v["id"]] if v["id"] in held else False},
                  probe=lambda pid: held.get(pid), probe_s=0.05)
    task = hub.start()
    try:
        await _until(lambda: "en" in hub.tiles)
        assert hub.attention_count("en") == 0
        held["p1s"] = True  # no status message
        await _until(lambda: hub.attention_count("en") == 1, timeout=1.0)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def test_the_app_gives_the_hub_a_probe(clock, services):
    m, f, app = build(clock, services)
    hub = app.state.hub
    assert hub.probe is not None and hub.probe_s <= 2.0
    assert hub.probe("p1s") == hub.probe("p1s")  # the same state gives the same key


def test_only_the_current_version_is_kept_for_a_year(clock, services):
    """L2: an old or made-up ?v= is answered with no-cache, so it is never kept under that address."""
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        js = re.search(r'src="(/static/js/wall\.js\?v=[0-9a-f]{12})"', c.get("/").text).group(1)
        assert c.get(js).headers["cache-control"] == "public, max-age=31536000, immutable"
        old = c.get("/static/js/wall.js?v=000000000000")
        assert old.status_code == 200 and old.headers["cache-control"] == "no-cache"


def test_a_patch_of_the_display_texts_carries_only_the_changed_ones():
    """N4: ``d`` comes as its own patch, named in ``_dm``, which wall.js merges."""
    old = {"id": "a", "d": {"progress": "10 %", "job": "x", "eta": "14:00"}}
    new = {"id": "a", "d": {"progress": "11 %", "job": "x"}}
    assert patch_of(old, new) == {"id": "a", "d": {"progress": "11 %", "_del": ["eta"]}, "_dm": ["d"]}
    src = open("app/web/static/js/wall.js", encoding="utf-8").read()
    assert "q._dm" in src and "delete p._dm" in src


def test_tiles_off_the_screen_are_brought_up_to_date_for_find_and_print():
    """L5: before printing, on Ctrl/Cmd+F, and when idle at most every 30 s."""
    src = open("app/web/static/js/wall.js", encoding="utf-8").read()
    assert 'addEventListener("beforeprint", flushStale)' in src
    assert "requestIdleCallback" in src and "setInterval(idleStale, 30000)" in src
    assert "redraw(ids, true)" in src


def test_the_marker_backfill_says_what_it_does(tmp_path, clock, caplog):
    """N1: one line before and one after, so a slow first start is explained."""
    db, m = _jobs(tmp_path, clock)
    for i in range(3):
        _old_job(db, i, f"pf000{i}aaaa")
    with caplog.at_level("INFO", logger="printfarm.jobs"):
        JobService(db, m, JobServiceConfig(files_dir=tmp_path / "files"))
    assert "Filling in the picture markers of 3 older jobs" in caplog.text
    assert db.one("SELECT COUNT(*) AS n FROM jobs WHERE name_marker IS NULL")["n"] == 0


@pytest.mark.anyio
async def test_the_notifications_still_being_sent_are_cancelled_at_shutdown():
    """N3."""
    from app.domain.notify import Notifier
    n = Notifier.__new__(Notifier)
    n._tasks = set()
    t = asyncio.ensure_future(asyncio.sleep(10))
    n._tasks.add(t)
    await n.close()
    assert t.cancelled()


def test_the_screenshot_library_has_its_version_in_the_address(clock, services):
    """N5."""
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        page = c.get("/").text
        lib = re.search(r'data-lib="([^"]+)"', page).group(1)
        assert re.search(r"html2canvas\.min\.js\?v=[0-9a-f]{12}$", lib)
        assert c.get(lib).headers["cache-control"] == "public, max-age=31536000, immutable"
    assert "data-lib" in open("app/web/static/js/feedback.js", encoding="utf-8").read()


# --- Improvements 2026-12-09 (Kvalitet's list on dev 5657c4e) -----------------------------------------
def test_the_last_contact_is_not_sent_while_the_printer_is_connected():
    """Improvement 2: seen_ts changes with every status message; wall.js reads it only on a tile without a
    connection, so it makes no patch while connected, and is sent when the connection changes."""
    old = {"id": "a", "conn": "CONNECTED", "seen_ts": 1.0, "age_s": 0.1, "x": 1}
    assert patch_of(old, {**old, "seen_ts": 2.0, "age_s": 0.2}) == {"id": "a"}
    gone = {**old, "conn": "DISCONNECTED", "seen_ts": 2.0}
    assert patch_of(old, gone)["seen_ts"] == 2.0


@pytest.mark.anyio
async def test_a_connected_printer_with_nothing_new_gets_its_age_now_and_then(clock, monkeypatch):
    """Improvement 2: without seen_ts in the patch, a talking printer still gets its age once a minute, so the
    browser does not count it as silent."""
    import app.web.tilehub as th
    monkeypatch.setattr(th, "AGE_EVERY_S", 0.0)
    m, hub = _hub(clock, lambda v, lang: {"id": v["id"], "conn": "CONNECTED", "age_s": 0.0,
                                                   "seen_ts": time.time()})
    await hub.ensure("en")
    li = hub.listen("en")
    await hub._round(["p1s"], [])
    assert li.pending and '"age_s"' in li.pending[-1][1] and "seen_ts" not in li.pending[-1][1]


def test_the_temperatures_come_as_a_patch_of_the_entries_that_changed():
    """Improvement 3."""
    a = {"label": "Nozzle", "value": "215 °C", "now": "215 °C", "active": True}
    b = {"label": "Bed", "value": "60 °C", "now": "60 °C", "active": False}
    old = {"id": "p", "temps": [a, b]}
    new = {"id": "p", "temps": [a, {**b, "value": "61 °C", "now": "61 °C"}]}
    assert patch_of(old, new) == {"id": "p", "temps": {"1": new["temps"][1]}, "_dm": ["temps"]}
    assert patch_of(old, {"id": "p", "temps": [a]}) == {"id": "p", "temps": {"_len": 1}, "_dm": ["temps"]}
    src = open("app/web/static/js/wall.js", encoding="utf-8").read()
    assert "Array.isArray(was)" in src and "sub.length = q[k]._len" in src


def test_the_tile_carries_no_text_nothing_reads(clock, services):
    """Improvements 3 and 8: no copies of the temperatures, errors or class in "d", and only the badges the
    tile's bottom line reads."""
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        tiles = c.get("/api/wall").json()["tiles"]
    for t in tiles:
        assert not {"nozzle_temp", "bed_temp", "class_label", "errors"} & set(t["d"])
        assert {b["kind"] for b in t["badges"]} <= {"conn", "wifi", "maint", "hours"}


def test_the_wall_and_the_printer_list_are_served_from_the_kept_tiles(clock, services):
    """Improvement 4: no build of every tile per request while the hub runs."""
    m, f, app = build(clock, services)
    hub = app.state.hub
    with TestClient(app) as c:
        login(c)
        c.get("/api/wall")
        built = []
        orig = hub.build
        hub.build = lambda v, lang: built.append(v["id"]) or orig(v, lang)
        try:
            assert c.get("/api/wall").json()["tiles"] and c.get("/api/printers").json()
            assert built == []
            c.get("/attention")
            assert len(built) <= sum(1 for t in hub.tiles["en"].values() if t["attention"])  # only those
        finally:
            hub.build = orig


def test_the_log_and_the_statistics_read_a_short_view(clock, services):
    """Improvement 5: no full view of every printer every 2 s."""
    m, f, app = build(clock, services)
    m.views = lambda: (_ for _ in ()).throw(AssertionError("a full view was built"))
    app.state.eventlog.observe()
    b = m.briefs()
    assert b and set(b[0]) == {"id", "name", "model", "connection", "fields"}
    assert set(b[0]["fields"]) == {"state", "errors", "job_name", "progress_pct"}
    src = open("app/domain/stats.py", encoding="utf-8").read()
    assert "self.manager.briefs()" in src and "self.manager.views()" not in src


@pytest.mark.anyio
async def test_a_status_message_builds_no_view_when_nobody_wants_one(clock):
    """Improvement 6: the tile hub needs only the printer's id."""
    m, _ = make_manager(clock)
    sub = m.subscribe_latest()
    calls = []
    real = m.view
    m.view = lambda pid: calls.append(pid) or real(pid)
    m.refresh("p1s")
    assert calls == [] and sub.take() == [{"id": "p1s"}]
    q = m.subscribe()
    m.refresh("p1s")
    assert calls == ["p1s"] and q.get_nowait()["id"] == "p1s"  # a queue subscriber still gets the whole view


def test_the_hub_compares_tiles_without_making_json_of_them():
    """Improvement 7: one pass of patch_of compares and makes the patch; no sorted JSON per tile."""
    import app.web.tiles as tiles_mod
    src = open("app/web/tilehub.py", encoding="utf-8").read()
    assert not hasattr(tiles_mod, "signature") and "signature(" not in src


def test_the_wall_merges_the_patches_of_lists_and_texts():
    """Improvement 3: wall.js's own merge code, run in a JavaScript engine (macOS's JavaScriptCore through
    osascript; skipped where there is none)."""
    import shutil
    import subprocess
    if shutil.which("osascript") is None:
        pytest.skip("no JavaScript engine here")
    src = open("app/web/static/js/wall.js", encoding="utf-8").read()
    start = src.index("(q._dm || []).forEach(function (k) {")
    body = src[start:src.index("delete p._del; delete p._dm;", start)]
    js = ("function merge(old, q) { var p = old ? Object.assign({}, old, q) : q;\n" + body +
          "\ndelete p._del; delete p._dm; return p; }\n"
          'var A={label:"N",value:"215"}, B={label:"B",value:"60"}, C={label:"N2",value:"30"};\n'
          'var old={id:"p",temps:[A,B],d:{progress:"10",job:"x",eta:"14:00"}};\n'
          'JSON.stringify({one: merge(old,{id:"p",temps:{"1":{label:"B",value:"61"}},_dm:["temps"]}).temps,'
          ' shorter: merge(old,{id:"p",temps:{"_len":1},_dm:["temps"]}).temps,'
          ' longer: merge(old,{id:"p",temps:{"2":C,"_len":3},_dm:["temps"]}).temps,'
          ' d: merge(old,{id:"p",d:{progress:"11",_del:["eta"]},_dm:["d"]}).d, old: old})')
    out = subprocess.run(["osascript", "-l", "JavaScript", "-e", js], capture_output=True, text=True, timeout=30)
    got = json.loads(out.stdout)
    a, b, c = {"label": "N", "value": "215"}, {"label": "B", "value": "60"}, {"label": "N2", "value": "30"}
    assert got["one"] == [a, {"label": "B", "value": "61"}]
    assert got["shorter"] == [a] and got["longer"] == [a, b, c]
    assert got["d"] == {"progress": "11", "job": "x"}
    assert got["old"] == {"id": "p", "temps": [a, b], "d": {"progress": "10", "job": "x", "eta": "14:00"}}


def test_a_printer_that_drops_sends_its_last_contact_even_when_the_kept_tile_has_it():
    """Code review 2026-12-10, M1: while connected, seen_ts makes no patch, so the kept tile has a newer one than
    the browser. When the printer drops, the patch must carry it, or the tile says "Last contact: 3 hours ago"."""
    kept = {"id": "a", "conn": "CONNECTED", "seen_ts": 1000.0, "age_s": 0.1}
    dropped = {**kept, "conn": "DISCONNECTED"}  # the same seen_ts as the kept tile
    assert patch_of(kept, dropped)["seen_ts"] == 1000.0
    back = {**kept}
    assert patch_of(dropped, back)["seen_ts"] == 1000.0  # and when it comes back
    still_off = {**dropped, "seen_ts": 1000.0}
    assert "seen_ts" not in patch_of(dropped, still_off)  # nothing new while off: nothing sent
    assert patch_of(dropped, {**dropped, "seen_ts": 1005.0})["seen_ts"] == 1005.0


def test_the_assistant_tools_show_no_display_text_the_tile_no_longer_has():
    """Code review 2026-12-10, L1: tools/mcp_printfarm lists only display texts the tile has, and the
    temperatures from the tile's "temps"."""
    from tools.mcp_printfarm import filters as F
    assert not {"nozzle_temp", "bed_temp", "errors", "class_label"} & set(F.DISPLAY_KEYS)
    out = F.printer_detail({"id": "p", "d": {"state": "Printing"},
                            "temps": [{"label": "Nozzle", "value": "215 °C", "now": "215 °C", "active": True}]})
    assert out["display"]["state"] == "Printing"
    assert out["display"]["temperatures"] == [{"label": "Nozzle", "value": "215 °C"}]


def test_the_load_test_reports_the_pages_block_as_the_median_of_three_rounds():
    """Code review 2026-12-10, N2: one round can meet a full refresh by chance; the report gives the median."""
    import statistics
    import subprocess
    import sys
    out = subprocess.run([sys.executable, "scripts/loadtest.py", "--printers", "10", "--clients", "1", "--seconds", "1",
                          "--idle-seconds", "1", "--history", "0"], capture_output=True, text=True, timeout=120)
    text = out.stdout or out.stderr
    report = json.loads(text[text.index("{"):])
    rounds = report["pages_event_loop_max_block_ms_rounds"]
    assert len(rounds) == 3 and report["pages_event_loop_max_block_ms"] == statistics.median(rounds)


def test_the_start_up_objects_are_frozen_once_per_process():
    """Pi load test 2026-12-18: gc.freeze() after start-up shortens the full collections; a second call would freeze
    what later app instances made, so it does nothing. In a process of its own, so the tests' objects stay unfrozen."""
    import subprocess
    import sys
    code = ("import gc; from app.web import app as web; first = web.freeze_startup_objects(); n = gc.get_freeze_count(); "
            "print(first, n > 0, web.freeze_startup_objects(), gc.get_freeze_count() == n)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert out.stdout.split() == ["True", "True", "False", "True"], out.stderr


def test_an_app_made_for_the_tests_does_not_freeze(services, clock):
    """Kvalitet 2026-12-18: the first test app's start-up froze every earlier test's objects. Only create_app(
    freeze_gc=True) freezes, which app/main.py and scripts/loadtest.py use."""
    import gc
    m, _ = make_manager(clock, [PrinterConfig(id="g1", name="G1", vendor="bambu", model="P1S", transport="sim",
                                              stale_after_s=30)])
    before = gc.get_freeze_count()
    with TestClient(create_app(m, services.auth, services.repo, start_manager=False)) as c:
        login(c)
    assert gc.get_freeze_count() == before


def test_the_load_test_counts_the_block_of_one_request_not_of_three_in_a_row(monkeypatch):
    """Pi load test 2026-12-18: the three calls of a page were one block for the loop watcher (no I/O between them).

    Everything runs on a clock of its own: a call moves it by 40 ms, and the event loop moves it to the next timer
    when it has nothing else to do. So what is measured depends on the order of events, not on how busy the machine
    is: one call is a block of 30 to 40 ms (the call's 40 ms less the watcher's own 10 ms sleep, plus what had
    already passed of that sleep when the call began), three in a row would be 110 to 120 ms, and the 20 ms pauses
    between the calls would make the time 53 ms if they were counted in it."""
    import importlib.util
    import selectors
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("loadtest", Path(__file__).resolve().parent.parent / "scripts" / "loadtest.py")
    lt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lt)

    clock = [0.0]
    monkeypatch.setattr(lt, "time", type("FakeTime", (), {"perf_counter": staticmethod(lambda: clock[0])}))

    class Idle(selectors.DefaultSelector):  # where the loop would wait, the clock moves on instead
        def select(self, timeout=None):
            assert timeout is not None, "the loop would wait for ever"
            clock[0] += max(0.0, timeout)
            return super().select(0)

    class Loop(asyncio.SelectorEventLoop):
        def time(self):
            return clock[0]

    class Slow:  # a call that blocks the loop for 40 ms, as a page build does
        async def get(self, _path):
            clock[0] += 0.04  # no await: the loop gets no turn during the call
            return type("R", (), {"content": b"x" * 2048, "status_code": 200})()

    async def run():
        stop, lag = asyncio.Event(), {}
        watcher = asyncio.ensure_future(lt.loop_lag(stop, lag))
        await asyncio.sleep(0)  # the watcher takes its first tick before the calls
        got = await lt.timed_get(Slow(), "/x")
        stop.set()
        await watcher
        return got, lag["max_ms"]

    loop = Loop(Idle())
    try:
        got, block = loop.run_until_complete(run())
    finally:
        loop.close()
    assert got["ms"] == pytest.approx(40) and got["first_ms"] == pytest.approx(40)  # the pauses are not in the time
    assert 30 - 1e-6 <= block <= 40 + 1e-6  # one call, not three in a row (110 to 120 ms)
