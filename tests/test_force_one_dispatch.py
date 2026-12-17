"""A forced start counts for one dispatch: the next ordinary attempt follows the start rules again (2026-12-12)."""
from __future__ import annotations

import asyncio

import pytest

from app.domain import jobs as J
from app.domain.scheduler import StartRules
from tests.conftest import wait_until
from tests.test_jobs import Env

pytestmark = pytest.mark.anyio


async def _ready(e):
    """A transferred job, and a batch rule that holds every ordinary start for an hour. The background loop stands
    still: the tests drive every round."""
    e.svc.hold_for_update = lambda: True
    jid = await e.uploaded_job("core")
    e.svc.scheduler.rules = StartRules(batch_on=True, batch_n=1, batch_gap_min=60)
    e.svc.scheduler.record("another")
    return jid


async def _round(e):
    sent = await e.svc.schedule_tick()
    await asyncio.gather(*list(e.svc._tasks))
    return sent


async def test_after_a_forced_start_that_failed_an_ordinary_attempt_follows_the_rules(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await _ready(e)
        e.ctl("core").start_mode = "busy"
        e.svc.force_start(jid, "kari")
        assert await _round(e) == 1
        assert e.state(jid) == J.START_REJECTED
        e.ctl("core").start_mode = "ok"
        sent_before = len(e.ctl("core").start_requests)
        await wait_until(lambda: e.svc.start_blockers(e.svc.get(jid)) == [], msg="ready again")
        await e.svc.start_or_queue(jid, "ola", plate_confirmed=True)
        for _ in range(3):
            assert await _round(e) == 0
        assert e.svc.get(jid)["queued_at"] and len(e.ctl("core").start_requests) == sent_before
        # forced again, by a person: past the batch rule as before
        e.svc.force_start(jid, "kari")
        assert await _round(e) == 1
        await wait_until(lambda: e.state(jid) == J.START_OBSERVED, msg="forced start")


async def test_a_value_left_by_an_earlier_version_does_not_force_an_ordinary_attempt(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await _ready(e)
        e.db.execute("UPDATE jobs SET force_by = 'kari' WHERE id = ?", (jid,))
        await e.svc.start_or_queue(jid, "ola", plate_confirmed=True)
        assert await _round(e) == 0 and e.ctl("core").start_requests == []
        assert e.svc.get(jid)["force_by"] is None  # so the job page offers "Start anyway now" again
