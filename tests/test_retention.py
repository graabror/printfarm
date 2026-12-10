"""How long history is kept (app/domain/retention.py, docs/features/operations.md; performance review L3)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.db import Database
from app.domain.retention import KINDS, Retention
from tests.conftest import csrf_of, login
from tests.test_web import build

NOW = datetime(2027, 6, 1, tzinfo=timezone.utc)


def _ago(days: int) -> str:
    return (NOW - timedelta(days=days)).isoformat(timespec="seconds")


def _job(db, outcome):
    ts = _ago(1000)
    cur = db.execute("INSERT INTO jobs (printer_id, printer_name, printer_model, original_name, stored_path, sha256, "
                     "size, material, profile, verdict, verdict_reasons, marker, remote_name, state, outcome, "
                     "created_by, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     ("p", "P", "P1S", "a", "/dev/null", "x" * 64, 1, "PLA", "{}", "OK", "[]", f"k{outcome}", "a",
                      "START_OBSERVED", outcome, "t", ts, ts))
    return cur.lastrowid


def _fill(db):
    done, open_ = _job(db, "FINISHED"), _job(db, None)
    for jid in (done, open_):
        for d in (10, 400):
            db.execute("INSERT INTO job_events (job_id, at, state, actor, detail) VALUES (?,?,?,?,?)",
                       (jid, _ago(d), "S", "t", "{}"))
    for action, detail, d in (("printer_add", None, 800), ("printer_add", None, 10), ("login", "192.168.1.5", 800),
                              ("login", "8.8.8.8", 100), ("login_failed", "8.8.8.8", 10)):
        db.execute("INSERT INTO audit_log (at, actor, action, detail) VALUES (?,?,?,?)", (_ago(d), "a", action, detail))
    for d in (800, 10):
        db.execute("INSERT INTO stock_moves (at, user, item_id, item_text, qty, kind) VALUES (?,?,?,?,?,?)",
                   (_ago(d), "a", 1, "x", 1, "in"))
    for d, used in ((400, False), (400, True), (10, False)):
        oid = db.execute("INSERT INTO operations (plate_mode, created_by, created_at) VALUES (?,?,?)",
                         ("group", "a", _ago(d))).lastrowid
        if used:
            db.execute("UPDATE jobs SET operation_id = ? WHERE id = ?", (oid, done))
    return done, open_


def _remote(ip: str) -> bool:
    return not ip.startswith("192.168.")


@pytest.mark.anyio
async def test_the_defaults_delete_only_what_is_older_and_keep_open_jobs_and_jobs():
    db = Database(":memory:")
    done, open_ = _fill(db)
    gone = await Retention(db, _remote).prune(NOW)
    assert db.one("SELECT COUNT(*) AS n FROM jobs")["n"] == 2  # jobs are always kept
    ev = {(r["job_id"], r["at"]) for r in db.all("SELECT job_id, at FROM job_events")}
    assert ev == {(done, _ago(10)), (open_, _ago(10)), (open_, _ago(400))}  # an open job keeps its events
    acts = sorted((r["action"], r["detail"]) for r in db.all("SELECT action, detail FROM audit_log"))
    assert acts == [("login_failed", "8.8.8.8"), ("printer_add", None)]  # 730 d local, 90 d remote
    assert db.one("SELECT COUNT(*) AS n FROM stock_moves")["n"] == 1
    assert db.one("SELECT COUNT(*) AS n FROM operations")["n"] == 2  # the old one a job refers to stays
    assert gone["job_events"] == 1 and gone["remote_logins"] == 1


@pytest.mark.anyio
async def test_zero_keeps_for_ever_and_the_remote_sign_ins_have_fixed_choices():
    db = Database(":memory:")
    _fill(db)
    r = Retention(db, _remote)
    assert r.set("job_events", 0, "a") and r.set("audit_log", 0, "a")
    assert not r.set("audit_log", 1, "a") and not r.set("audit_log", 89, "a")  # security review 2026-12-09, LOW 2
    assert not r.set("remote_logins", 45, "a") and not r.set("job_events", -1, "a")
    assert r.set("remote_logins", 365, "a") and r.days("remote_logins") == 365
    await r.prune(NOW)
    assert db.one("SELECT COUNT(*) AS n FROM job_events")["n"] == 4
    assert db.one("SELECT COUNT(*) AS n FROM audit_log")["n"] == 5


def test_the_defaults_are_the_operators():
    assert {k: v.default for k, v in KINDS.items()} == {"job_events": 365, "audit_log": 730, "operations": 365,
                                                         "stock_moves": 730, "remote_logins": 90}


def test_the_periods_are_set_on_their_pages(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        page = c.get("/admin/history")
        assert page.status_code == 200 and 'name="job_events"' in page.text and 'value="365"' in page.text
        c.post("/admin/history", data={"csrf": csrf_of(page.text), "job_events": "30", "audit_log": "730",
                                       "operations": "365", "stock_moves": "730"})
        assert app.state.retention.days("job_events") == 30
        remote = c.get("/admin/remote")
        assert '<option value="90" selected>' in remote.text
        c.post("/admin/remote/keep", data={"csrf": csrf_of(remote.text), "days": "730"})
        assert app.state.retention.days("remote_logins") == 730
        c.post("/admin/remote/keep", data={"csrf": csrf_of(remote.text), "days": "12"})
        assert app.state.retention.days("remote_logins") == 730


def test_who_did_what_has_nothing_under_90_days_and_a_shorter_period_is_logged(caplog):
    """A stolen administrator session cannot set the audit log to a day (security review 2026-12-09, LOW 2)."""
    db = Database(":memory:")
    r = Retention(db, _remote)
    assert KINDS["audit_log"].choices == (90, 365, 730, 0)
    for n in (1, 30, 89, 100, -1):
        assert not r.set("audit_log", n, "mallory")
    assert r.days("audit_log") == 730
    db.execute("INSERT INTO settings (key, value, updated_at) VALUES ('retention.audit_log', '1', 'x')")  # an old or edited value
    assert r.days("audit_log") == 730
    db.execute("DELETE FROM settings")
    with caplog.at_level("WARNING", logger="app.domain.retention"):
        assert r.set("audit_log", 90, "mallory")
        assert r.set("job_events", 400, "mallory")  # longer: not a warning
    lines = [m for m in caplog.messages if "retention_shortened" in m]
    assert len(lines) == 1 and "kind=audit_log" in lines[0] and "by=mallory" in lines[0]


def test_the_history_page_offers_the_audit_log_as_a_list(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        page = c.get("/admin/history")
        assert '<select id="keep-audit_log" name="audit_log"' in page.text
        assert 'type="number" id="keep-audit_log"' not in page.text
        c.post("/admin/history", data={"csrf": csrf_of(page.text), "job_events": "365", "audit_log": "1",
                                       "operations": "365", "stock_moves": "730"})
        assert app.state.retention.days("audit_log") == 730


def test_a_period_that_cannot_be_chosen_is_refused_with_a_word(clock, services):
    """Code review 2026-12-09, L3: not "Saved" when a value was skipped; nothing is changed."""
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        page = c.get("/admin/history")
        for bad in ("-5", "abc", "99999999"):
            r = c.post("/admin/history", data={"csrf": csrf_of(page.text), "job_events": "30", "audit_log": "730",
                                               "operations": bad, "stock_moves": "730"})
            assert "saved=1" not in str(r.url)
            assert "That period cannot be chosen." in r.text
        assert app.state.retention.days("job_events") == 365  # the valid one was not saved either
        assert app.state.retention.days("operations") == 365
        remote = c.get("/admin/remote")
        r = c.post("/admin/remote/keep", data={"csrf": csrf_of(remote.text), "days": "12"})
        assert "That period cannot be chosen." in r.text  # a flash key, so it is shown


@pytest.mark.anyio
async def test_the_deletion_reads_each_old_row_once_and_one_batch_at_a_time(monkeypatch):
    """Code review 2026-12-09, N2: the events an open job keeps and the other kind of sign-in are not read again in
    every batch, and the sign-ins are not all read into memory at once."""
    import app.domain.retention as rt
    monkeypatch.setattr(rt, "BATCH", 3)
    db = Database(":memory:")
    done, open_ = _job(db, "FINISHED"), _job(db, None)
    for i in range(10):
        for jid in (open_, done):
            db.execute("INSERT INTO job_events (job_id, at, state, actor, detail) VALUES (?,?,?,?,?)",
                       (jid, _ago(500 + i), "S", "t", "{}"))
        for ip in ("192.168.1.5", "8.8.8.8"):
            db.execute("INSERT INTO audit_log (at, actor, action, detail) VALUES (?,?,?,?)", (_ago(900), "a", "login", ip))
    reads = []
    real = db.all

    def all_(sql, args=()):
        rows = real(sql, args)
        if "job_events" in sql or "'login'" in sql:
            reads.append((sql, len(rows)))
        return rows

    monkeypatch.setattr(db, "all", all_)
    gone = await Retention(db, _remote).prune(NOW)
    assert gone["job_events"] == 10 and db.one("SELECT COUNT(*) AS n FROM job_events")["n"] == 10  # the open job's
    assert gone["remote_logins"] == 10 and gone["audit_log"] == 10
    assert reads and max(n for _, n in reads) <= 3  # one batch at a time
    ev = sum(n for q, n in reads if "job_events" in q)
    assert ev == 20  # every old event read once: the open job's 10 are not read again per batch


@pytest.mark.anyio
async def test_the_deletion_stops_at_the_newest_old_row_and_reads_off_the_event_loop(monkeypatch):
    """Code review 2026-12-09, L6: the newer rows (most of the table) are not read in the last batch, and the
    reads run in a worker thread, not on the event loop."""
    import threading
    db = Database(":memory:")
    done = _job(db, "FINISHED")
    for d in (500, 400):
        db.execute("INSERT INTO job_events (job_id, at, state, actor, detail) VALUES (?,?,?,?,?)",
                   (done, _ago(d), "S", "t", "{}"))
    for _ in range(50):  # newer than the cutoff
        db.execute("INSERT INTO job_events (job_id, at, state, actor, detail) VALUES (?,?,?,?,?)",
                   (done, _ago(1), "S", "t", "{}"))
    seen, main = [], threading.get_ident()
    db._conn.set_trace_callback(lambda q: seen.append((q, threading.get_ident())))
    try:
        gone = await Retention(db, _remote).prune(NOW)
    finally:
        db._conn.set_trace_callback(None)
    assert gone["job_events"] == 2
    walk = [(q, t) for q, t in seen if "FROM job_events e JOIN" in q]
    assert walk and all("e.id <= " in q for q, _ in walk)  # bounded by the newest old row
    assert all(t != main for _, t in walk)  # off the event loop
