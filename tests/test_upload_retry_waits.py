"""The start queue's pauses after a failed transfer: 1, 5 and 15 min, then out of the queue (2026-12-12). The clock and
every round are driven by the tests."""
from __future__ import annotations

import asyncio
import json

import pytest

from app.domain import jobs as J
from app.domain.jobs import JobService, JobServiceConfig
from app.domain.scheduler import StartRules
from app.domain.status import PrintState
from tests.conftest import wait_until
from tests.test_jobs import Env

pytestmark = pytest.mark.anyio


class Uploads:
    """Counts the transfers to the CORE One. ``seconds``: how long each takes on the test's clock."""

    def __init__(self, e):
        self.e, self.n, self.seconds = e, 0, 0.0
        adapter = e.m.adapters["core"]
        self.real = adapter.upload
        adapter.upload = self

    async def __call__(self, *args, **kw):
        self.n += 1
        self.e.clock.advance(self.seconds)
        return await self.real(*args, **kw)


async def _round(e):
    """One round of the queue on a printer with fresh status, and the transfer or start it began, to its end."""
    before = e.m.snapshot("core").updates
    e.ctl("core").push(state=PrintState.IDLE)
    await wait_until(lambda: e.m.snapshot("core").updates > before, msg="fresh status")
    await e.svc.schedule_tick()
    await asyncio.gather(*list(e.svc._tasks), return_exceptions=True)


async def _failing(e):
    """A job in the start queue whose first transfer has just failed."""
    e.svc.hold_for_update = lambda: True  # the background loop stands still
    e.svc.scheduler.rules = StartRules(batch_on=False)
    e.ctl("core").upload_mode = "partial"
    up = Uploads(e)
    jid = e.new_job("core")
    await e.svc.start_or_queue(jid, "ola", plate_confirmed=True)
    await _round(e)
    assert up.n == 1 and e.state(jid) == J.UPLOAD_FAILED
    return jid, up


def _waiting(e, jid):
    w = e.svc._queue_wait[jid]
    assert w.key == "queue.st.retry_in"
    return w.params["min"], w.params["n"]


async def _wait_out(e, jid, up, seconds, minutes, n):
    """The failure is seen now: nothing is sent until the whole wait is over."""
    sent = up.n
    await _round(e)
    assert up.n == sent and _waiting(e, jid) == (minutes, n)
    e.clock.advance(seconds - 1)
    await _round(e)
    assert up.n == sent and _waiting(e, jid) == (1, n)
    e.clock.advance(1)
    await _round(e)
    assert up.n == sent + 1


@pytest.mark.parametrize("seconds", [0.0, 400.0])  # a slow transfer does not use up the wait after it
async def test_the_waits_are_1_5_and_15_minutes_and_then_the_job_leaves_the_queue(clock, tmp_path, seconds):
    async with Env(clock, tmp_path) as e:
        jid, up = await _failing(e)
        up.seconds = seconds
        await _wait_out(e, jid, up, 60, 1, 1)
        await _wait_out(e, jid, up, 300, 5, 2)
        await _wait_out(e, jid, up, 900, 15, 3)
        assert e.state(jid) == J.UPLOAD_FAILED and e.svc.get(jid)["queued_at"]
        await _round(e)  # the attempt after the last wait failed too
        assert e.svc.get(jid)["queued_at"] is None and up.n == 4
        detail = json.loads(e.svc.events(jid)[-1]["detail"])
        assert "job.ev.unqueued_upload_failed" in json.dumps(detail) and '"n": 4' in json.dumps(detail)
        clock.advance(3600)
        await _round(e)
        assert up.n == 4 and e.ctl("core").start_requests == []


async def test_a_transfer_that_succeeds_starts_the_count_again(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid, up = await _failing(e)
        await _wait_out(e, jid, up, 60, 1, 1)
        await _round(e)
        assert _waiting(e, jid) == (5, 2)
        e.ctl("core").upload_mode = "ok"
        e.svc.scheduler.rules = StartRules(batch_on=True, batch_n=1, batch_gap_min=600)
        e.svc.scheduler.record("another")  # transferred, and then held back by the start rules
        clock.advance(300)
        await _round(e)
        await _round(e)
        assert e.state(jid) == J.UPLOADED and e.svc.get(jid)["queued_at"]
        e.db.execute("UPDATE jobs SET state = ? WHERE id = ?", (J.UPLOAD_FAILED, jid))
        await _round(e)
        assert _waiting(e, jid) == (1, 1)


async def test_a_transfer_begun_by_hand_during_the_wait_gets_a_wait_of_its_own(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid, up = await _failing(e)
        await _round(e)
        assert _waiting(e, jid) == (1, 1)
        clock.advance(50)
        e.svc.begin_transfer(jid, "ola")  # "Transfer to printer" on the job page
        await e.svc.schedule_tick()  # seen while it runs
        await asyncio.gather(*list(e.svc._tasks), return_exceptions=True)
        assert up.n == 2
        await _wait_out(e, jid, up, 300, 5, 2)


async def test_after_a_restart_of_the_app_the_count_and_the_wait_begin_again(clock, tmp_path):
    """The count is kept in memory only: this is how it is, not a wish. Nothing is sent at once after a restart."""
    async with Env(clock, tmp_path) as e:
        jid, up = await _failing(e)
        await _wait_out(e, jid, up, 60, 1, 1)
        await _round(e)
        assert _waiting(e, jid) == (5, 2)
        await e.svc.stop()
        e.svc = JobService(e.db, e.m, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.01))
        e.svc.hold_for_update = lambda: True
        e.svc.scheduler.rules = StartRules(batch_on=False)
        await e.svc.start()
        await _wait_out(e, jid, up, 60, 1, 1)


async def test_the_tile_shows_the_minutes_and_the_failures(clock, tmp_path):
    """Kvalitet L2 (2026-12-16): it said "Waiting for the transfer to finish" during the whole wait."""
    async with Env(clock, tmp_path) as e:
        jid, up = await _failing(e)
        await _round(e)
        reason = e.svc.queue_plan()[jid]["reason"]
        assert reason.key == "queue.st.retry_in" and (reason.params["min"], reason.params["n"]) == (1, 1)
        e.svc._refresh_queue_view()
        assert "queue.st.retry_in" in repr(e.svc.queue_info("core"))
        e.db.execute("UPDATE jobs SET state = ? WHERE id = ?", (J.UPLOADING, jid))
        assert e.svc.queue_plan()[jid]["reason"].key == "sched.wait.transfer"
        e.db.execute("UPDATE jobs SET state = ? WHERE id = ?", (J.UPLOAD_FAILED, jid))


async def test_a_person_who_starts_the_job_again_does_not_wait_for_earlier_failures(clock, tmp_path):
    """Kvalitet L4: the job kept its old count and up to 15 minutes of waiting."""
    async with Env(clock, tmp_path) as e:
        jid, up = await _failing(e)
        await _wait_out(e, jid, up, 60, 1, 1)
        await _round(e)
        assert _waiting(e, jid) == (5, 2)
        e.svc.unqueue(jid, "ola")
        e.svc.queue(jid, "ola")
        await _round(e)
        assert up.n == 3  # sent at once
        await _wait_out(e, jid, up, 60, 1, 1)  # and counted from the first failure again
        assert e.ctl("core").start_requests == []
