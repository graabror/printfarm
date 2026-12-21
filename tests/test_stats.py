"""Statistics (docs/features/statistics.md): recording of prints, building from the log, deletion and
numbers.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.domain.status import PrinterError, StatusDelta
from app.domain.stats import PrintStats, compute, utilization
from app.web.app import create_app
from tests.conftest import csrf_of, login, make_manager

T0 = datetime(2026, 11, 30, 8, 0, tzinfo=timezone.utc).timestamp()


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")


class Tick:
    def __init__(self, t: float = T0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def _rows(db):
    return [dict(r) for r in db.all("SELECT printer_id, job_name, outcome, error_codes, source, started_at, ended_at "
                                    "FROM prints ORDER BY id")]


def test_each_print_is_recorded_with_job_outcome_and_errors(clock, services):
    m, _ = make_manager(clock)
    p = m.sink_for("p1s")
    p.session_started()
    p.update(StatusDelta(state="IDLE", errors=[], job_name=None))
    tick = Tick()
    st = PrintStats(services.auth.db, m, clock=tick)
    st.observe()
    # 1: ferdig
    p.update(StatusDelta(state="PRINTING", job_name="lokk_pf8c004592"))
    st.observe()
    tick.t += 3600
    p.update(StatusDelta(state="FINISHED"))
    st.observe()
    st.observe()  # stays on Finished: no new row
    # 2: an error during the print (filament runout), then failed
    p.update(StatusDelta(state="PRINTING", job_name="kube"))
    st.observe()
    p.update(StatusDelta(state="PAUSED", errors=[PrinterError("0700_8010", "Filament ran out", "error")]))
    st.observe()
    p.update(StatusDelta(state="FAILED"))
    st.observe()
    # 3: cancelled by the operator (Bambu reports only the leftover code after a cancel)
    p.update(StatusDelta(state="PRINTING", job_name="tarn", errors=[]))
    st.observe()
    p.update(StatusDelta(state="FAILED", errors=[PrinterError("0300_400C", "Cancelled", "error")]))
    st.observe()
    rows = _rows(services.auth.db)
    assert [(r["job_name"], r["outcome"]) for r in rows] == [("lokk_pf8c004592", "FINISHED"), ("kube", "FAILED"),
                                                             ("tarn", "CANCELLED")]
    assert json.loads(rows[1]["error_codes"]) == ["0700_8010"]
    assert rows[0]["started_at"] == _iso(T0) and rows[0]["ended_at"] == _iso(T0 + 3600)
    assert {r["source"] for r in rows} == {"live"}


def _view(conn, state, job=None):
    k = lambda v: {"known": True, "value": v}
    return {"id": "p1s", "name": "1-01", "model": "P1S", "connection": conn,
            "fields": {"state": k(state), "errors": k([]), "job_name": k(job)}}


class FakeManager:
    def __init__(self) -> None:
        self.v = []

    def views(self):
        return self.v

    briefs = views


def test_a_disconnect_mid_print_keeps_the_print_open(services):
    fm = FakeManager()
    st = PrintStats(services.auth.db, fm, clock=Tick())
    for conn, state in (("CONNECTED", "PRINTING"), ("DISCONNECTED", "IDLE"), ("CONNECTED", "PRINTING"),
                        ("CONNECTED", "FINISHED")):
        fm.v = [_view(conn, state, "lokk")]
        st.observe()
    assert [(r["job_name"], r["outcome"]) for r in _rows(services.auth.db)] == [("lokk", "FINISHED")]


def _ev(db, at, pid, code, kind, level="info"):
    db.execute("INSERT INTO event_log (at, level, source, printer_id, code, detail) VALUES (?,?,?,?,?,?)",
               (_iso(at), level, "printer", pid, code, json.dumps({"k": kind, "p": {}})))


def test_backfill_from_the_log_once_and_purge(clock, services):
    db = services.auth.db
    m, _ = make_manager(clock)
    _ev(db, T0, "p1s", "PRINTING", "log.ev.state")
    _ev(db, T0 + 60, "p1s", "0700_8010", "log.ev.error_code", "error")
    _ev(db, T0 + 120, "p1s", "FAILED", "log.ev.state", "warning")
    _ev(db, T0 + 200, "p1s", "PREPARING", "log.ev.state")
    _ev(db, T0 + 900, "p1s", "FINISHED", "log.ev.state")
    _ev(db, T0 + 950, "p1s", "PRINTING", "log.ev.state")  # in progress: taken by the recording, not here
    st = PrintStats(db, m, clock=Tick(T0 + 1000))
    assert st.backfill() == 2
    assert st.backfill() == 0  # only once
    assert [(r["outcome"], r["source"], r["job_name"]) for r in _rows(db)] == [("FAILED", "log", None),
                                                                              ("FINISHED", "log", None)]
    assert asyncio.run(st.purge_all("admin")) == 2 and _rows(db) == []
    assert st.backfill() == 0  # not rebuilt after deletion


def test_keep_days_is_clamped_and_old_prints_are_pruned(clock, services):
    db = services.auth.db
    m, _ = make_manager(clock)
    tick = Tick(T0)
    st = PrintStats(db, m, clock=tick)
    assert st.keep_days() == 90
    assert st.set_keep_days(3, "admin") == 7 and st.set_keep_days(9999, "admin") == 365
    st.set_keep_days(30, "admin")
    for age in (40, 10):
        db.execute("INSERT INTO prints (printer_id, printer_name, model, ended_at, outcome) VALUES "
                   "('p1s', 'P1S', 'P1S', ?, 'FINISHED')", (_iso(T0 - age * 86400),))
    assert asyncio.run(st.prune()) == 1 and len(_rows(db)) == 1


def test_numbers_success_utilization_problems_and_files(services):
    db = services.auth.db
    now = T0 + 10 * 3600
    # p1s: connected from T0, printing 6 h, error 1 h, idle 3 h
    _ev(db, T0, "p1s", "CONNECTED", "log.ev.connection")
    _ev(db, T0, "p1s", "PRINTING", "log.ev.state")
    _ev(db, T0 + 6 * 3600, "p1s", "PAUSED", "log.ev.state")
    _ev(db, T0 + 6 * 3600, "p1s", "0700_8010", "log.ev.error_code", "error")
    _ev(db, T0 + 7 * 3600, "p1s", "IDLE", "log.ev.state")
    # core: without contact the whole time
    _ev(db, T0, "core", "DISCONNECTED", "log.ev.connection")
    u = utilization(db, T0, now)
    assert round(u["p1s"]["print"]) == 6 * 3600 and round(u["p1s"]["error"]) == 3600 and round(u["p1s"]["idle"]) == 3 * 3600
    assert round(u["core"]["off"]) == 10 * 3600
    rows = [("p1s", "kube_pf8c004592.gcode.3mf", "FINISHED", "[]"), ("p1s", "kube_pf8c004592.gcode.3mf", "FAILED", '["0700_8010"]'),
            ("p1s", "kube_pf8c004592.gcode.3mf", "FINISHED", "[]"), ("p1s", None, "CANCELLED", "[]")]
    for i, (pid, job, oc, codes) in enumerate(rows):
        db.execute("INSERT INTO prints (printer_id, printer_name, model, job_name, started_at, ended_at, outcome, error_codes) "
                   "VALUES (?,?,?,?,?,?,?,?)", (pid, "1-01", "P1S", job, _iso(T0 + i * 3600), _iso(T0 + i * 3600 + 1800), oc, codes))
    d = compute(db, "24h", now, text_for=lambda c, p: "Filament ran out" if c == "0700_8010" else None,
                printer_names={"p1s": ("1-01", "P1S"), "core": ("2-01", "CORE One")})
    assert (d["prints"], d["finished"], d["failed"], d["cancelled"], d["success"]) == (4, 2, 1, 1, 67)
    assert d["util"] == 30  # 6 h of 20 known hours (p1s 10 h + core 10 h without contact)
    p1s = next(m for m in d["models"] if m["model"] == "P1S")
    assert (p1s["prints"], p1s["success"], p1s["util"], p1s["fail_per_100h"]) == (4, 67, 60, 16.7)
    assert d["problems"] == [{"id": "p1s", "name": "1-01", "failed": 1, "success": 67, "error": "Filament ran out"}]
    assert d["errors"] == [{"key": "routine", "n": 1, "printers": 1, "routine": True, "more": None,  # a spool ran out
                            "rows": [{"code": "0700_8010", "text": "Filament ran out", "n": 1, "printers": 1}]}]
    assert d["files"] == [{"name": "kube", "prints": 3, "success": 67, "avg_s": 1800.0, "objects": None}]
    assert [u["name"] for u in d["utilization"]] == ["1-01", "2-01"]


def test_stats_page_and_admin_only_settings(services):
    from app.features import Features
    Features(services.db).set("stats", True, "admin")
    with TestClient(create_app(*_app(services))) as c:
        login(c)
        c.get("/lang/uk")
        page = c.get("/stats").text
        assert "Статистика" in page and "Успішність" in page and 'href="/stats"' in page
        assert c.get("/stats?p=30d").status_code == 200 and c.get("/stats?p=tull").status_code == 200
        # "Delete all" is gone (operator 2026-12-09): switching the feature off does that, after a question
        assert c.post("/stats/purge", data={"csrf": csrf_of(page)}).status_code == 404
        assert c.post("/settings/statistics/keep", data={"csrf": "feil", "days": "45"}).status_code == 403
        r = c.post("/settings/statistics/keep", data={"csrf": csrf_of(page), "days": "45"}, follow_redirects=False)
        assert r.status_code == 303
        assert "зберігається 45 дн." in c.get("/stats").text
        assert "0 на день" in c.get("/stats").text  # numbers with a comma in Ukrainian (25,6), not a point


def _app(services):
    from tests.conftest import FakeClock
    m, _ = make_manager(FakeClock())
    return m, services.auth, services.repo


def test_start_after_restart_is_unknown_unless_the_last_logged_state_is_a_print(services):
    """2026-12-01: 2-01 got the start time 24.11. because the last transition to "printing" was old."""
    db = services.auth.db
    _ev(db, T0 - 6 * 86400, "p1s", "PRINTING", "log.ev.state")
    _ev(db, T0 - 5 * 86400, "p1s", "FINISHED", "log.ev.state")
    st = PrintStats(db, FakeManager(), clock=Tick())
    assert st._last_start("p1s") is None
    _ev(db, T0 - 3600, "p1s", "PREPARING", "log.ev.state")
    _ev(db, T0 - 3000, "p1s", "PRINTING", "log.ev.state")
    _ev(db, T0 - 600, "p1s", "PAUSED", "log.ev.state")
    _ev(db, T0 - 300, "p1s", "PRINTING", "log.ev.state")
    assert st._last_start("p1s") == T0 - 3600  # the start of the run, not the last resumption


def test_gcode_suffix_is_removed_from_job_names():
    from app.domain.activity import clean_name
    assert clean_name("TESTSpool_holder_PETG_8h15m_gcode_pf2eb51234") == "TESTSpool_holder_PETG_8h15m"
    assert clean_name("lokk_gcode_gcode") == "lokk"


def test_utilization_reads_only_the_period_and_starts_from_what_each_printer_was_doing(services):
    """The whole log was read on every visit (measured 2026-12-07). Now the period is read, and the last state
    and connection change before it say what each printer was doing when the period began."""
    db = services.auth.db
    day = 86400
    # p1s started a print two days before the period and says nothing in it: printing the whole period
    _ev(db, T0 - 3 * day, "p1s", "CONNECTED", "log.ev.connection")
    _ev(db, T0 - 3 * day, "p1s", "IDLE", "log.ev.state")
    _ev(db, T0 - 2 * day, "p1s", "PRINTING", "log.ev.state")
    # core lost contact after its last status, before the period, and comes back idle two hours into it
    _ev(db, T0 - 2 * day, "core", "IDLE", "log.ev.state")
    _ev(db, T0 - day, "core", "DISCONNECTED", "log.ev.connection")
    _ev(db, T0 + 2 * 3600, "core", "IDLE", "log.ev.state")
    # h2s had a connection change first and a status after it: the status counts
    _ev(db, T0 - 2 * day, "h2s", "DISCONNECTED", "log.ev.connection")
    _ev(db, T0 - day, "h2s", "PAUSED", "log.ev.state")
    u = utilization(db, T0, T0 + 10 * 3600)
    assert u["p1s"] == {"print": 10 * 3600.0, "idle": 0.0, "error": 0.0, "off": 0.0}
    assert u["core"]["off"] == 2 * 3600 and u["core"]["idle"] == 8 * 3600
    assert u["h2s"]["error"] == 10 * 3600
    seen = []
    real = db.read_all
    db.read_all = lambda sql, params=(): seen.append(sql) or real(sql, params)
    try:
        utilization(db, T0, T0 + 10 * 3600)
    finally:
        db.read_all = real
    assert all("at >= ?" in s or "DISTINCT" in s for s in seen)  # no read of the log without a lower limit


@pytest.mark.anyio
async def test_deleting_and_counting_leave_the_event_loop_free(clock, services, monkeypatch):
    """Quality review 2026-12-09, M2: a million prints took seconds to count and delete. Now in batches, off the
    event loop, with a pause between: other work goes on in between."""
    from app.domain import stats as stats_mod
    monkeypatch.setattr(stats_mod, "DELETE_BATCH", 4)
    db = services.auth.db
    m, _ = make_manager(clock)
    st = PrintStats(db, m, clock=Tick(T0))
    for i in range(10):
        db.execute("INSERT INTO prints (printer_id, printer_name, model, ended_at, outcome) VALUES "
                   "('p1s', 'P1S', 'P1S', ?, 'FINISHED')", (_iso(T0 - (40 + i) * 86400),))
    db.execute("INSERT INTO prints (printer_id, printer_name, model, ended_at, outcome) VALUES "
               "('p1s', 'P1S', 'P1S', ?, 'FINISHED')", (_iso(T0 - 86400),))
    turns = []
    batches = []
    real = db.execute

    def spy(sql, params=()):
        if sql.startswith("DELETE FROM prints"):
            batches.append(len(turns))
        return real(sql, params)

    monkeypatch.setattr(db, "execute", spy)

    async def other():
        while True:
            turns.append(1)
            await asyncio.sleep(0)

    t = asyncio.create_task(other())
    try:
        assert await st.count() == 11 and await st.count_older(30) == 10
        assert await st.delete_older(30) == 10
    finally:
        t.cancel()
    assert len(batches) == 3  # 4 + 4 + 2
    assert batches[0] < batches[1] < batches[2]  # the other task ran between the batches
    assert await st.count() == 1
    assert await st.purge_all("admin") == 1 and await st.count() == 0


def test_stat_bar_names_only_the_parts_it_has_on_pointing_and_on_a_tap(services):
    """Operator 2026-12-21: the colours were not understood; the breakdown shows on pointing (title) and on a tap
    (a line under the bar), with the parts that are 0 % left out, in the order of the bar."""
    import re
    import time
    from app.features import Features
    Features(services.db).set("stats", True, "admin")
    db = services.auth.db
    now = time.time()
    _ev(db, now - 4 * 3600, "p1s", "CONNECTED", "log.ev.connection")
    _ev(db, now - 4 * 3600, "p1s", "PRINTING", "log.ev.state")
    _ev(db, now - 1 * 3600, "p1s", "IDLE", "log.ev.state")
    with TestClient(create_app(*_app(services))) as c:
        login(c)
        page = c.get("/stats").text
    # the name is on the summary only; the bar inside is hidden, so a screen reader hears it once
    m = re.search(r'<details class="stat-bar-fold"><summary title="([^"]*)" aria-label="([^"]*)"><span class="stat-bar" '
                  r'aria-hidden="true">(.*?)</span></summary><p class="stat-bar-text muted" aria-hidden="true">([^<]*)</p>',
                  page)
    assert m, page[page.find("stats-util"):][:1500]
    title, aria, bar, line = m.groups()
    assert title == aria == line
    assert re.fullmatch(r"Printing [\d.]+\u00a0%, Idle [\d.]+\u00a0%", title), title  # % never wraps from its number
    assert "Error" not in title and "No connection" not in title
    assert 'class="sb-error"' not in bar and 'class="sb-off"' not in bar
