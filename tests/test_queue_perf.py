"""The queue reads only requests that are still open (measured 2026-12-07: every round went through the whole
history)."""
from __future__ import annotations

import sqlite3

from app.db import SCHEMA, Database


def _old_db(tmp_path):
    """A database at schema 36 with requests in every state, then opened by the current code."""
    path = tmp_path / "old.sqlite3"
    c = sqlite3.connect(path)
    for script in SCHEMA[:36]:
        c.executescript(script)
    c.execute("PRAGMA user_version = 36")
    c.execute("INSERT INTO files (id, sha256, size, original_name, stored_path, profile, created_by, created_at) "
              "VALUES (1, 'a', 1, 'a.3mf', 'a', '{}', 'u', 't')")
    req = ("INSERT INTO print_requests (id, file_id, kind, copies, sort, source, created_by, created_at, cancelled_at) "
           "VALUES (?, 1, 'any', ?, ?, 'api', 'u', '2026-01-01T00:00:00+00:00', ?)")
    job = ("INSERT INTO jobs (printer_id, printer_name, printer_model, original_name, stored_path, sha256, size, "
           "material, profile, verdict, verdict_reasons, marker, remote_name, state, created_by, created_at, "
           "updated_at, request_id, outcome) VALUES ('p', 'p', 'P1S', 'a', 'a', 'a', 1, 'PLA', '{}', 'ok', '[]', ?, "
           "'a', ?, 'u', 't', '2026-02-02T00:00:00+00:00', ?, ?)")
    c.execute(req, (1, 1, 1, None))   # one copy, started and finished: closed
    c.execute(job, ("m1", "START_OBSERVED", 1, "FINISHED"))
    c.execute(req, (2, 2, 2, None))   # two copies, one started: open
    c.execute(job, ("m2", "START_OBSERVED", 2, None))
    c.execute(req, (3, 1, 3, None))   # nothing sent: open
    c.execute(req, (4, 1, 4, None))   # one started and one more on its way: open until that one is settled
    c.execute(job, ("m3", "START_OBSERVED", 4, None))
    c.execute(job, ("m4", "UPLOADED", 4, None))
    c.execute(req, (5, 1, 5, "2026-01-02T00:00:00+00:00"))  # cancelled: left as it is
    c.commit()
    c.close()
    return Database(str(path))


def test_the_upgrade_closes_requests_whose_copies_have_all_started(tmp_path):
    db = _old_db(tmp_path)
    closed = {r["id"]: r["closed_at"] for r in db.all("SELECT id, closed_at FROM print_requests")}
    assert closed[1] == "2026-02-02T00:00:00+00:00"  # when its last job changed
    assert closed[2] is None and closed[3] is None and closed[4] is None and closed[5] is None
    plan = " ".join(r["detail"] for r in db.all(
        "EXPLAIN QUERY PLAN SELECT * FROM print_requests WHERE cancelled_at IS NULL AND closed_at IS NULL ORDER BY sort, id"))
    assert "print_requests_open" in plan, plan


def test_open_requests_close_themselves_and_are_not_read_again(tmp_path):
    from app.domain.requests import PrintRequests
    db = _old_db(tmp_path)
    svc = PrintRequests.__new__(PrintRequests)
    svc.db = db
    assert [r["id"] for r in svc.open()] == [2, 3, 4]
    db.execute("UPDATE jobs SET state = 'START_OBSERVED' WHERE marker = 'm4'")  # the last one on its way started
    assert [r["id"] for r in svc.open()] == [2, 3]
    assert db.one("SELECT closed_at FROM print_requests WHERE id = 4")["closed_at"]
    seen = []
    db._conn.set_trace_callback(seen.append)
    svc.open()
    db._conn.set_trace_callback(None)
    assert not any("request_id = 4" in s or "request_id = 1" in s for s in seen)  # closed ones cost nothing
    assert sum("FROM jobs WHERE request_id" in s for s in seen) == 4  # two questions for each of the two open


def test_the_print_count_on_files_reads_an_index_and_not_every_job(tmp_path):
    """"Printed n times" (measured 2026-12-07: 0.09 s a visit with 220 000 jobs, 0.004 s with the index)."""
    from app.domain.archive import Archive
    db = _old_db(tmp_path)
    c = db.one("SELECT COUNT(*) AS n FROM jobs WHERE outcome = 'FINISHED'")["n"]
    db.execute("UPDATE jobs SET file_id = 1 WHERE outcome = 'FINISHED'")
    plan = " ".join(r["detail"] for r in db.all(
        "EXPLAIN QUERY PLAN SELECT file_id, COUNT(*) AS n FROM jobs WHERE file_id IS NOT NULL AND outcome = 'FINISHED' "
        "GROUP BY file_id"))
    assert "COVERING INDEX jobs_file_finished" in plan, plan
    assert Archive.printed_counts(type("A", (), {"db": db})()) == {1: c}


# --- from test_review_perf.py (review 2026-11-25): the indexes the queue and the log rely on
def test_indexes_for_log_and_open_requests(tmp_path):
    db = Database(str(tmp_path / "db.sqlite3"))
    names = {r["name"] for r in db.all("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert {"job_events_at", "jobs_open_request"} <= names
    plan = " ".join(str(tuple(r)) for r in db.all(
        "EXPLAIN QUERY PLAN SELECT * FROM jobs WHERE request_id IS NOT NULL AND outcome IS NULL "
        "AND state IN ('UPLOAD_FAILED','UPLOADED','VALIDATED') AND return_reason IS NULL"))
    assert "jobs_open_request" in plan  # the background queue does not scan the whole table every second
