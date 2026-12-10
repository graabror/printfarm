"""The Projects page of 1.0.16 (operator 2026-12-09, items 7-9): a live card per active project, the shared printers
now, the Wall display's "Active projects, rotating", the words "Shared printers" and "Own printers", and the projects
folder shown translated and kept from being renamed."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.domain import projects as P
from tests.conftest import wait_until
from tests.test_background_queue import Farm
from tests.test_projects import _plate_jobs, _print_one, _project
from tests.test_projects_overview import _web

anyio = pytest.mark.anyio
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _no_undo_wait(monkeypatch):
    monkeypatch.setattr(P, "UNDO_S", 0.0)
    monkeypatch.setattr(P, "UNDO_GRACE_S", 0.5)


@anyio
async def test_a_card_has_the_bar_the_printers_and_what_needs_a_person(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        pid, part, _ = _project(e, target=10, printers=("p1", "p2"))
        e.svc.requests.tick()
        [c] = ps.cards()
        assert (c["id"], c["printing"], c["printers"], c["needs_n"]) == (pid, 0, 2, 0)
        assert [x["kind"] for x in c["chips"]] == ["idle", "idle"] and c["pace_h"] is None
        ps.clear("p1", None, "ola")
        ps.clear("p2", None, "ola")
        await wait_until(lambda: _plate_jobs(e, "p1") and _plate_jobs(e, "p2"), msg="both pulled")
        await wait_until(lambda: all(j["state"] == "START_OBSERVED" for j in e.jobs()), msg="both started")
        e.f.controls["p1"].push(progress_pct=30.0, remaining_s=600)
        await wait_until(lambda: e.m.snapshot("p1").get("remaining_s").value == 600, msg="p1 progress")
        c = ps.card(pid)
        assert c["printing"] == 2 and {x["id"]: x["kind"] for x in c["chips"]} == {"p1": "print", "p2": "print"}
        assert [x["pct"] for x in c["chips"] if x["id"] == "p1"] == [30]
        # p2 ends: it needs a person, with the plate's buttons on the card.
        await _print_one(e, "p2")
        c = ps.card(pid)
        assert [(n["kind"], n["printer_id"]) for n in c["needs"]] == [("clear", "p2")]
        assert {x["id"]: x["kind"] for x in c["chips"]}["p2"] == "clear"
        ps.clear("p2", "accepted", "ola")
        c = ps.card(pid)
        assert c["needs"] == [] and c["good"] == 2 and c["pace_h"] == round(2 / 24, 1)
        assert c["done_by"] == "pace" and c["done_about"]
        # Rejected is a segment of its own; the three never add up to more than the bar.
        assert c["pct_good"] + c["pct_progress"] + c["pct_rejected"] <= 100


@anyio
async def test_a_project_without_printers_or_a_file_says_what_fixes_it(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        pid, part, _ = _project(e, target=10, printers=())
        [n] = ps.card(pid)["needs"]
        assert n["kind"] == "no_printers" and n["href"] == f"/projects/{pid}?tab=printers"
        ps.allocate(pid, "printer", "p1", "ola")
        e.svc.projects.add_part(pid, "Lid", 4, "ola")  # a part with no approved file
        kinds = [n["kind"] for n in ps.card(pid)["needs"]]
        assert kinds == ["no_file"]


@anyio
async def test_the_shared_printers_now_say_which_project_each_prints_for(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _project(e, target=10, printers=("p1",), pool=True, name="Lids")
        e.svc.requests.tick()
        sh = ps.shared_rows()
        assert sh["total"] == 1 and sh["rows"] == [] and sh["idle"] == 1
        ps.clear("p1", None, "ola")
        await wait_until(lambda: _plate_jobs(e, "p1"), msg="pulled")
        await wait_until(lambda: _plate_jobs(e, "p1")[-1]["state"] == "START_OBSERVED", msg="started")
        e.f.controls["p1"].push(progress_pct=55.0, remaining_s=300)
        await wait_until(lambda: e.m.snapshot("p1").get("remaining_s").value == 300, msg="progress")
        [r] = ps.shared_rows()["rows"]
        assert (r["id"], r["state"], r["project"], r["pct"]) == ("p1", "print", "Lids", 55) and r["finish"]


def _ready(jobs, tmp_path, pid, name="Bracket", target=10):
    """A part with an approved file, so the project can be made active."""
    from tests.fakes import files
    ps = jobs.projects
    part = ps.add_part(pid, name, target, "ola")
    pf = ps.add_file(part, jobs.archive.add(files.bgcode(tmp_path / f"{name}.bgcode"), f"{name}.bgcode", "ola"), "ola")
    ps.set_per_plate(pf, 1, "ola")
    ps.approve(pf, "ola")
    return part


def test_the_page_opens_with_the_cards_and_folds_the_rest(tmp_path):
    from tests.conftest import VIEWER_PW, csrf_of, login
    c, jobs = _web(tmp_path)
    with c:
        login(c, "ola", "operatør-passord-1")
        page = c.get("/projects").text
        # "+ New project" is a button; the form is closed until it is pressed.
        assert '<details class="proj-newbox" id="pnewbox">' in page and "+ New project</summary>" in page
        assert "No active project." in page and 'data-live-url="/projects/live"' in page
        tok = csrf_of(page)
        ps = jobs.projects
        a = ps.create("Brackets", user="ola")
        ps.create("Lids", user="ola")
        ps.allocate(a, "printer", "core", "ola")
        _ready(jobs, tmp_path, a)
        part = ps.add_part(a, "Lid", 4, "ola")  # no file: the card says so, with the button that fixes it
        ps.activate(a, "ola")
        page = c.get("/projects").text
        assert 'aria-labelledby="pc-%d"' % a in page and "Done about" in page and "0 of 1 printing" in page
        assert "Needs a person" in page and "Add a file" in page and f"?tab=parts#part-{part}" in page
        # Drafts and Shared printers fold below the cards; the card comes first.
        assert page.index('id="pc-%d"' % a) < page.index('<details class="panel proj-fold" id="pg-draft">')
        assert '<details class="panel proj-fold" id="ppool">' in page and "Shared printers" in page
        assert "Choose printers…" in page and "Printing now" in page
        live = c.get("/projects/live")
        assert live.status_code == 200 and "<html" not in live.text and live.headers["cache-control"] == "no-store"
        assert 'id="projCards" data-live-swap' in live.text and 'id="sharedNow" class="proj-shared-now" data-live-swap' in live.text
        assert c.post("/projects/new", data={"csrf": tok, "name": "X"}, follow_redirects=False).status_code == 303
        c.cookies.clear()
        login(c, "leser", VIEWER_PW)
        page = c.get("/projects").text
        assert "proj-newbox" not in page and "Add a file" in page  # a viewer sees what is wrong, not the form


def test_full_screen_gets_one_entry_per_active_project(tmp_path):
    from tests.conftest import login
    c, jobs = _web(tmp_path)
    with c:
        login(c, "ola", "operatør-passord-1")
        d = c.get("/api/projects/wall").json()
        assert d["projects"] == [] and d["rotate_s"] == 15 and d["title"] == "Active projects"
        ps = jobs.projects
        a = ps.create("Brackets", reference="PO-9", user="ola")
        _ready(jobs, tmp_path, a)
        ps.activate(a, "ola")
        [w] = c.get("/api/projects/wall").json()["projects"]
        assert (w["name"], w["reference"], w["count"]) == ("Brackets", "PO-9", "0 of 10")
        assert w["printers"] == "0 of 0 printing" and w["needs"] == ["No printer works for this project"]
        assert w["needs_title"] == "Needs a person"
        assert "projwall.js" in c.get("/").text
        assert "projects" in {p["id"] for p in c.get("/api/fullscreen/config").json()["panels"]}  # a box of Full screen
        # the same entries come with the board's one data request (quality review 2026-12-10, L1)
        [w2] = c.get("/api/fullscreen/data?parts=projects").json()["projects"]["projects"]
        assert w2 == w
    # Full screen's panel registry: a turn every 15 s by default, the data from the board's feed, stopped on unmount.
    js = (ROOT / "app/web/static/js/projwall.js").read_text()
    assert "fetch(" not in js and "window.pfFsPanels.projects = {" in js and "mount:" in js and "unmount:" in js
    assert "data: function (d) { if (d && d.projects && host)" in js and ": 15)" in js


def test_full_screen_offers_the_panel_while_projects_is_on():
    """"projects" is one of Full screen's panel types (app/web/full_screen.py), only while Projects is on."""
    from app.web import full_screen as fs  # noqa: PLC0415
    for box in ("projects", "project"):
        [p] = [p for p in fs.BOXES if p.id == box]
        assert (p.group, p.feature, p.jobs) == ("projects", "projects", True)
        assert box not in [x.id for x in fs.box_types(lambda name: False, True)]
        assert box in [x.id for x in fs.box_types(lambda name: name == "projects", True)]


def test_the_words_are_shared_printers_and_own_printers():
    en = json.loads((ROOT / "app/web/i18n/en.json").read_text())
    texts = [re.sub(r"\{\w+\}", "", v) for k, v in en.items() if k.startswith(("project.", "send.", "wall.sel", "flash.project"))]
    assert not [v for v in texts if re.search(r"\bpool\b", v, re.I)]
    assert not [v for v in texts if re.search(r"\breserved\b", v, re.I)]
    assert en["project.pool.title"] == "Shared printers" and en["project.alloc.title"] == "Own printers"
    assert en["project.pick.open"] == en["project.pick.open_pool"] == "Choose printers…"
    glossary = (ROOT / "docs/glossary.md").read_text()
    assert "| shared printers |" in glossary and "| own printers, own printer of a project |" in glossary


def test_the_projects_folder_is_shown_translated_and_cannot_be_renamed(tmp_path):
    from tests.conftest import csrf_of, login
    c, jobs = _web(tmp_path)
    with c:
        login(c, "ola", "operatør-passord-1")
        ps = jobs.projects
        a = ps.create("Brackets", reference="PO-9", user="ola")
        ps.project_folder(a, "ola")
        root = next(f for f in jobs.archive.folders(None) if f["name"] == P.ROOT_FOLDER)
        page = c.get("/files").text
        assert ">Projects<" in page
        tok = csrf_of(page)
        page = c.get(f"/files?folder={root['id']}").text
        assert "cannot be renamed or moved" in page and f'action="/folders/{root["id"]}/rename"' not in page
        r = c.post(f"/folders/{root['id']}/rename", data={"csrf": tok, "name": "Other"})
        assert r.status_code == 409 and "cannot be renamed" in r.text
        assert jobs.archive.folder(root["id"])["name"] == "projects"  # on disk it stays "projects"


# --- quality review 2026-12-09: H1 (no query per printer), N2 (24 chips), L1 (what a screen reader hears), N1 (tz)
async def _shared_farm(clock, tmp_path, n_printers: int, n_projects: int):
    """``n_printers`` printers, all shared, and ``n_projects`` active projects of three parts each."""
    import dataclasses  # noqa: PLC0415

    from app.db import Database  # noqa: PLC0415
    from app.domain.jobs import JobService, JobServiceConfig  # noqa: PLC0415
    from app.features import Features  # noqa: PLC0415
    from tests.conftest import P1S, make_manager  # noqa: PLC0415
    from tests.fakes import files  # noqa: PLC0415
    from tests.test_background_queue import IDLE  # noqa: PLC0415
    cfgs = [dataclasses.replace(P1S, id=f"p{n}", name=f"P1S {n}", feeder="ams:0", rack_id=f"R{n // 16}",
                                position=n % 16) for n in range(n_printers)]
    m, f = make_manager(clock, cfgs)
    for c in cfgs:
        f.controls[c.id].set_initial(**IDLE)
    db = Database(str(tmp_path / "db.sqlite3"))
    for r in sorted({c.rack_id for c in cfgs}):
        db.execute("INSERT INTO racks (id, name, created_at, updated_at) VALUES (?,?,?,?)", (r, r, "2026-01-01", "2026-01-01"))
    svc = JobService(db, m, JobServiceConfig(files_dir=tmp_path / "files"))
    await m.start()
    await wait_until(lambda: all(m.snapshot(c.id).connection.value == "CONNECTED" for c in cfgs), msg="connected")
    ps = svc.projects
    Features(db).set("projects", True, "admin")
    fid = svc.archive.add(files.bambu_3mf(tmp_path / "in.gcode.3mf"), "Lid.gcode.3mf", "ola")
    for r in sorted({c.rack_id for c in cfgs}):
        ps.allocate(None, "rack", r, "ola")
    for i in range(n_projects):
        pid = ps.create(f"Project {i}", reference=f"PO-{i}", priority="medium", user="ola")
        for k in range(3):
            pf = ps.add_file(ps.add_part(pid, f"Part {k}", 100, "ola"), fid, "ola")
            ps.set_per_plate(pf, 2, "ola")
            ps.approve(pf, "ola")
        ps.activate(pid, "ola")
    return m, db, ps


def _count_sql(db, fn):
    seen: list = []
    db._conn.set_trace_callback(seen.append)
    try:
        out = fn()
    finally:
        db._conn.set_trace_callback(None)
    return out, len(seen)


@anyio
async def test_the_cards_ask_the_database_the_same_whatever_the_number_of_printers(clock, tmp_path):
    """H1: the cards read what every printer shares once per round, so the number of SQL statements depends on
    the projects, not on the printers; and a second look before the next write reads nothing."""
    counts = {}
    for n in (40, 400):
        m, db, ps = await _shared_farm(clock, tmp_path / str(n), n, 5)
        try:
            cards, counts[n] = _count_sql(db, ps.cards)
            assert len(cards) == 5 and all(c["printers"] == n for c in cards)
            again, n_again = _count_sql(db, ps.cards)
            assert again is cards and n_again == 0
            ps._cards_cache = None
            # N2: a chip only for the 24 shown, the rest counted.
            assert len(cards[0]["chips"]) == P.ProjectService.CHIP_MAX and cards[0]["chips_more"] == n - 24
        finally:
            await m.stop()
    assert counts[40] == counts[400], counts
    assert counts[400] <= 5 * 25 + 20, counts  # about twenty a card, plus the round


@anyio
async def test_a_write_builds_the_cards_again(clock, tmp_path):
    m, db, ps = await _shared_farm(clock, tmp_path, 4, 1)
    try:
        [c] = ps.cards()
        ps.update(c["id"], name="Renamed", reference=c["reference"], note="", priority=c["priority"], user="ola")
        assert ps.cards()[0]["name"] == "Renamed"
    finally:
        await m.stop()


def test_the_cards_are_built_away_from_the_event_loop():
    src = (ROOT / "app/web/projects_web.py").read_text()
    # wall() calls ps.cards() and runs in a thread: through asyncio.to_thread, or inside the data request's read()
    assert "ps.cards()" not in src.replace("lambda: (ps.cards(), ps.shared_rows())", "").replace("        for c in ps.cards():", "")
    assert "await asyncio.to_thread(wall, lang_of(request), tz)" in src and "asyncio.to_thread(lambda: (ps.cards(), ps.shared_rows()))" in src
    app_src = (ROOT / "app/web/app.py").read_text()
    assert 'out["projects"] = wall(lang, tz)' in app_src.split("def read() -> None:")[1].split("await asyncio.to_thread(read)")[0]


def test_the_wall_card_is_not_read_aloud_at_every_turn():
    """L1: no aria-live on the card; a status line says only what newly needs a person, nothing on the first load."""
    js = (ROOT / "app/web/static/js/projwall.js").read_text()
    assert 'class="pw-card" aria-live' not in js and "aria-live" in js
    assert 'role="status" aria-live="polite"' in js and "if (heard && !heard[k])" in js


def test_the_wall_time_is_in_the_viewers_time_zone():
    """N1: "Done about" in the time zone of the cookie pf_tz, as Statistics."""
    from datetime import datetime, timedelta, timezone  # noqa: PLC0415

    from app.domain import stats_period  # noqa: PLC0415
    from app.web.projects_web import _short  # noqa: PLC0415
    soon = (datetime.now(timezone.utc) + timedelta(days=3)).replace(hour=10, minute=5, second=0, microsecond=0)
    iso = soon.isoformat()
    assert _short(iso, stats_period.zone("UTC")).endswith("10:05")
    assert _short(iso, stats_period.zone("Asia/Tokyo")).endswith("19:05")
    now = datetime.now(timezone.utc).isoformat()
    assert len(_short(now, stats_period.zone("UTC"))) == 5  # today: the time alone
    js = (ROOT / "app/web/static/js/projwall.js").read_text()
    assert 'document.cookie = "pf_tz="' in js
