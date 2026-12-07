"""Review 2026-11-25, findings 34–41: indexes, clean-up and lookups that do not grow without limit."""
from __future__ import annotations

import os
import time

from app.db import Database


def test_indexes_for_log_and_open_requests(tmp_path):
    db = Database(str(tmp_path / "db.sqlite3"))
    names = {r["name"] for r in db.all("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert {"job_events_at", "jobs_open_request"} <= names
    plan = " ".join(str(tuple(r)) for r in db.all(
        "EXPLAIN QUERY PLAN SELECT * FROM jobs WHERE request_id IS NOT NULL AND outcome IS NULL "
        "AND state IN ('UPLOAD_FAILED','UPLOADED','VALIDATED') AND return_reason IS NULL"))
    assert "jobs_open_request" in plan  # the background queue does not scan the whole table every second


def test_job_thumbs_pruned_after_a_week(tmp_path):
    from app.thumbs import JobThumbs
    t = JobThumbs(None, tmp_path / "job-thumbs")
    t.dir.mkdir(parents=True)
    old, new = t.dir / "a.png", t.dir / "b.png"
    old.write_bytes(b"x")
    new.write_bytes(b"x")
    week_ago = time.time() - 8 * 86400
    os.utime(old, (week_ago, week_ago))
    t._failed["gammel"] = t.clock() - 10_000
    assert t.prune() == 1 and not old.exists() and new.exists() and "gammel" not in t._failed
