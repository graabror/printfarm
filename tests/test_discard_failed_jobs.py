"""Feedback #35: jobs that did not reach the printer or did not start leave Active, by hand (several at once) or
after a day by themselves, but never the job that holds the queue on its printer."""
from __future__ import annotations

import pytest

from app.auth import now_iso
from app.domain import jobs as J
from tests.conftest import csrf_of, login
from tests.fakes import files
from tests.test_jobs import Env
from tests.test_web_jobs import web  # noqa: F401  (fixture)

OLD = "2026-01-01T00:00:00+00:00"


def _fail(e, jid, state, *, old=True, queued=False):
    e.db.execute("UPDATE jobs SET state = ?, updated_at = ?, queued_at = ? WHERE id = ?",
                 (state, OLD if old else now_iso(), OLD if queued else None, jid))


@pytest.mark.anyio
async def test_stale_failed_jobs_are_discarded_after_a_day(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        upload_failed = e.new_job("p1s")
        _fail(e, upload_failed, J.UPLOAD_FAILED)
        in_queue = e.new_job("p1s")
        _fail(e, in_queue, J.UPLOAD_FAILED, queued=True)
        fresh = e.new_job("core")
        e.db.execute("UPDATE jobs SET state = ? WHERE id = ?", (J.UPLOAD_FAILED, fresh))  # changed just now
        waiting = e.new_job("core")  # VALIDATED, waits to be sent: not a failure
        e.db.execute("UPDATE jobs SET updated_at = ? WHERE id = ?", (OLD, waiting))
        older_rejected = e.new_job("core")
        _fail(e, older_rejected, J.START_REJECTED)
        holding = e.new_job("core")
        _fail(e, holding, J.START_REJECTED)  # the latest start attempt on "core": holds the queue there
        assert e.svc.holds_printer(e.svc.get(holding)) and not e.svc.holds_printer(e.svc.get(older_rejected))
        assert e.svc.hold_reason("core") is not None

        assert e.svc.discard_stale() == 2
        assert e.state(upload_failed) == J.CANCELLED and e.state(older_rejected) == J.CANCELLED
        for jid in (in_queue, fresh, holding):
            assert e.state(jid) != J.CANCELLED
        assert e.state(waiting) == J.VALIDATED
        assert e.svc.hold_reason("core") is not None  # the hold is not lifted behind anyone's back
        assert "job.ev.discarded_auto" in str(e.svc.events(upload_failed)[-1]["detail"])
        assert {j["id"] for j in e.svc.browse("finished")} >= {upload_failed, older_rejected}

        e.svc.release("core", "ola")  # someone has looked: now it may go too
        assert e.svc.discard_stale() == 1 and e.state(holding) == J.CANCELLED


@pytest.mark.anyio
async def test_discard_many_keeps_the_job_that_holds_the_printer(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        a = e.new_job("p1s")
        _fail(e, a, J.UPLOAD_FAILED, old=False)
        held = e.new_job("core")
        _fail(e, held, J.START_REJECTED, old=False)
        running = await e.uploaded_job("p1s")
        await e.svc.request_start(running, "ola", plate_confirmed=True)
        assert e.svc.discard_many([a, held, running, a, 9999], "ola") == (1, 1)
        assert e.state(a) == J.CANCELLED and e.state(held) == J.START_REJECTED
        assert e.state(running) != J.CANCELLED


def test_active_tab_offers_discard_for_jobs_that_can_be_discarded(web):  # noqa: F811
    svc, factory, jobs, c, tmp = web
    p = files.bgcode(tmp / "a.bgcode")
    failed = jobs.create("core", p, "a.bgcode", "PETG", "ola")
    jobs.db.execute("UPDATE jobs SET state = ? WHERE id = ?", (J.UPLOAD_FAILED, failed))
    held = jobs.create("core", files.bgcode(tmp / "b.bgcode"), "b.bgcode", "PETG", "ola")
    jobs.db.execute("UPDATE jobs SET state = ? WHERE id = ?", (J.START_REJECTED, held))
    with c:
        login(c, "ola", "operatør-passord-1")
        page = c.get("/jobs?tab=active").text
        assert 'action="/jobs/discard"' in page and "data-confirm=" in page
        assert f'name="ids" value="{failed}"' in page and f'name="ids" value="{held}"' not in page
        assert "holds the queue there" in page and "discarded by the app after 24 hours" in page
        r = c.post("/jobs/discard", data={"csrf": csrf_of(page), "ids": [str(failed), str(held)]}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/jobs")
        assert jobs.get(failed)["state"] == J.CANCELLED and jobs.get(held)["state"] == J.START_REJECTED
        # Without the CSRF token nothing happens.
        assert c.post("/jobs/discard", data={"ids": [str(held)]}).status_code == 403


def test_discard_route_needs_an_operator(web):  # noqa: F811
    svc, factory, jobs, c, tmp = web
    with c:
        assert c.post("/jobs/discard", data={"ids": ["1"]}, follow_redirects=False).status_code in (303, 401, 403)

