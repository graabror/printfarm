"""Two holes found in the review of the start path (2026-12-07): a queued job that started on a used plate
after a restart of the app, and an acknowledged start that waited without a word.
"""
from __future__ import annotations

import asyncio

import pytest

from app.domain import jobs as J
from app.domain.jobs import JobService, JobServiceConfig
from app.domain.scheduler import StartRules
from app.domain.status import PrintState
from tests.conftest import wait_until
from tests.test_jobs import Env

pytestmark = pytest.mark.anyio


async def _queued(e, pid):
    """A job in the start queue, held back by the start rules."""
    e.svc.scheduler.rules = StartRules(batch_on=True, batch_n=1, batch_gap_min=10)
    e.svc.scheduler.record("another")
    jid = await e.uploaded_job(pid)
    await e.svc.start_or_queue(jid, "ola", plate_confirmed=True)
    assert e.svc.get(jid)["queued_at"]
    return jid


async def _restart(e):
    """The app stops and starts again on the same database. The start rules no longer hold anything back."""
    await e.svc.stop()
    e.svc = JobService(e.db, e.m, JobServiceConfig(files_dir=e.tmp / "files", reconcile_interval_s=0.01))
    e.svc.scheduler.rules = StartRules(batch_on=False)
    await e.svc.start()


@pytest.mark.parametrize("pid", ["core", "p1s"])
async def test_a_print_from_the_screen_while_the_app_was_down_takes_the_job_out_of_the_queue(clock, tmp_path, pid):
    async with Env(clock, tmp_path) as e:
        jid = await _queued(e, pid)
        await e.svc.stop()
        e.ctl(pid).push(state=PrintState.FINISHED, job_name="from_the_screen")  # printed and finished meanwhile
        await asyncio.sleep(0.05)
        await _restart(e)
        await wait_until(lambda: e.svc.get(jid)["queued_at"] is None, msg="out of the queue")
        await asyncio.sleep(0.05)
        assert e.ctl(pid).start_requests == [] and e.svc.get(jid)["state"] == J.UPLOADED
        assert '"job.ev.unqueued_reconnected"' in e.svc.events(jid)[-1]["detail"]


async def test_a_restart_with_the_printer_unchanged_keeps_the_job_and_starts_it(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await _queued(e, "core")
        await _restart(e)
        await wait_until(lambda: e.svc.get(jid)["state"] == J.START_OBSERVED, msg="started")
        assert len(e.ctl("core").start_requests) == 1


@pytest.mark.parametrize("case", ["no_contact", "another_job", "preparing_without_a_name"])
async def test_an_acknowledged_start_that_stays_unseen_asks_for_a_person_after_ten_minutes(clock, tmp_path, case):
    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded_job("p1s")
        e.ctl("p1s").start_mode = "ack_only"
        assert (await e.svc.request_start(jid, "ola", plate_confirmed=True))["state"] == J.START_ACKED

        async def later(seconds):
            clock.advance(seconds)
            if case == "another_job":
                e.ctl("p1s").push(state=PrintState.PRINTING, job_name="something_else")
            elif case == "preparing_without_a_name":
                e.ctl("p1s").push(state=PrintState.PREPARING, job_name=None)
            await asyncio.sleep(0.05)

        if case == "no_contact":
            e.ctl("p1s").drop(reachable=False)
        await later(300)
        assert e.state(jid) == J.START_ACKED  # five minutes: still waiting for the printer
        await later(301)
        await wait_until(lambda: e.state(jid) == J.START_UNCERTAIN, msg="asks for a person")
        assert '"job.ev.ack_silent"' in e.svc.events(jid)[-1]["detail"]
        assert e.svc.active_start("p1s")["id"] == jid  # the printer is still blocked, and nothing was sent again
        assert len(e.ctl("p1s").start_requests) == 1
