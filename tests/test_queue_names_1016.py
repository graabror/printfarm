"""The job name a queued start remembers, and starts the queue counts (quality review 2026-12-10: H1, L1, L2).

H1: after a restart of the app (a new process, so a new status manager with nothing known) or a reconnect whose
first status has no job name, the unknown name replaced the remembered one. The printer's unchanged name then
looked new, and the job was taken out of the queue. Every round here is driven by the test; the background loop
stands still.
"""
from __future__ import annotations

import asyncio

import pytest

from app.domain import jobs as J
from app.domain.jobs import JobService, JobServiceConfig
from app.domain.scheduler import StartRules
from app.domain.status import PrintState
from tests.conftest import make_manager, wait_until
from tests.test_jobs import BAMBU, IDLE_P1S, PRUSA, Env

pytestmark = pytest.mark.anyio

SLOW = 30.0  # only the simulated printer's status is waited for, with a generous limit
OLD_NAME = IDLE_P1S["job_name"]


async def _queued(e, pid="p1s"):
    """A job in the start queue, held back by the batch rule."""
    e.svc.scheduler.rules = StartRules(batch_on=True, batch_n=1, batch_gap_min=10)
    e.svc.scheduler.record("another")
    jid = await e.uploaded_job(pid)
    await e.svc.start_or_queue(jid, "ola", plate_confirmed=True)
    assert e.svc.get(jid)["queued_at"]
    return jid


def _known(m, pid, field):
    return m.view(pid)["fields"][field]["known"]


def _last_event(e, jid):
    return e.svc.events(jid)[-1]["detail"] or ""


async def test_a_restart_with_a_new_manager_keeps_the_job_and_starts_it(clock, tmp_path):
    """A new process: the first round runs before the printer has answered."""
    async with Env(clock, tmp_path) as e:
        jid = await _queued(e)
        old_ctl = e.ctl("p1s")
        await e.svc.stop()
        await e.m.stop()
        m2, f2 = make_manager(clock, [BAMBU, PRUSA])
        f2.controls["p1s"].set_initial(**IDLE_P1S)  # the printer still shows its last job's name
        f2.controls["p1s"].files = dict(old_ctl.files)  # and still has the transferred file
        svc2 = JobService(e.db, m2, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.01))
        svc2.hold_for_update = lambda: True
        e.m, e.svc = m2, svc2  # so Env stops these at the end
        await svc2.start()
        svc2.scheduler.rules = StartRules(batch_on=False)
        assert not _known(m2, "p1s", "job_name")
        for _ in range(3):  # rounds before any printer has answered
            assert await svc2.schedule_tick() == 0
        assert svc2.get(jid)["queued_at"]
        await m2.start()
        await wait_until(lambda: _known(m2, "p1s", "job_name") and _known(m2, "p1s", "state"), timeout=SLOW)
        assert await svc2.schedule_tick() == 1  # the same name as when it was queued: it starts
        await asyncio.gather(*list(svc2._tasks))
        assert len(f2.controls["p1s"].start_requests) == 1
        assert svc2.get(jid)["state"] in (J.START_REQUESTED, J.START_ACKED, J.START_OBSERVED)


async def test_a_reconnect_whose_first_status_has_no_name_keeps_the_job(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await _queued(e)
        e.svc.hold_for_update = lambda: True
        ctl = e.ctl("p1s")
        sessions = ctl.sessions
        ctl.initial.pop("job_name")  # the first status of the new session has no name
        ctl.drop(reachable=True)
        await wait_until(lambda: ctl.sessions > sessions and ctl.in_session, timeout=SLOW, msg="reconnected")
        await wait_until(lambda: not _known(e.m, "p1s", "job_name") and _known(e.m, "p1s", "state"), timeout=SLOW)
        assert await e.svc.schedule_tick() == 0  # held by the batch rule, and still queued
        assert e.svc.get(jid)["queued_at"]
        ctl.push(job_name=OLD_NAME)  # then the name comes: the same as before
        await wait_until(lambda: _known(e.m, "p1s", "job_name"), timeout=SLOW)
        assert await e.svc.schedule_tick() == 0
        assert e.svc.get(jid)["queued_at"], _last_event(e, jid)
        # a different name afterwards is a print the app did not start: the job leaves the queue, as before
        ctl.push(job_name="from_the_screen")
        await wait_until(lambda: e.m.view("p1s")["fields"]["job_name"]["value"] == "from_the_screen", timeout=SLOW)
        await e.svc.schedule_tick()
        assert e.svc.get(jid)["queued_at"] is None
        assert '"job.ev.unqueued_reconnected"' in _last_event(e, jid)
        assert ctl.start_requests == []


async def test_a_new_name_after_a_restart_still_takes_the_job_out(clock, tmp_path):
    """The other side of H1: a print made while the app was down still ends the send, also when the first round
    after the restart ran before the printer answered."""
    async with Env(clock, tmp_path) as e:
        jid = await _queued(e)
        await e.svc.stop()
        await e.m.stop()
        m2, f2 = make_manager(clock, [BAMBU, PRUSA])
        f2.controls["p1s"].set_initial(**{**IDLE_P1S, "state": PrintState.FINISHED, "job_name": "from_the_screen"})
        svc2 = JobService(e.db, m2, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.01))
        svc2.hold_for_update = lambda: True
        e.m, e.svc = m2, svc2
        await svc2.start()
        svc2.scheduler.rules = StartRules(batch_on=False)
        assert await svc2.schedule_tick() == 0
        await m2.start()
        await wait_until(lambda: _known(m2, "p1s", "job_name") and _known(m2, "p1s", "state"), timeout=SLOW)
        assert await svc2.schedule_tick() == 0
        assert svc2.get(jid)["queued_at"] is None
        assert '"job.ev.unqueued_reconnected"' in _last_event(e, jid)
        assert f2.controls["p1s"].start_requests == []


async def test_a_name_learnt_after_queueing_is_kept_over_a_restart(clock, tmp_path):
    """Queued while the name was unknown: the first known name is stored, so a restart compares with it."""
    async with Env(clock, tmp_path) as e:
        jid = await _queued(e)
        e.svc.hold_for_update = lambda: True
        e.svc._queued_name[jid] = None  # as if the name was unknown when it was queued
        e.db.execute("UPDATE jobs SET queued_name = NULL WHERE id = ?", (jid,))
        await e.svc.schedule_tick()
        assert e.svc.get(jid)["queued_name"] == OLD_NAME


def test_a_start_decided_long_before_it_is_sent_counts_once(clock, tmp_path):
    """L1: a queued start that waited more than two minutes for the printer is still counted once."""
    from app.db import Database
    from app.domain.scheduler import StartScheduler
    m, _ = make_manager(clock, [BAMBU, PRUSA])
    s = StartScheduler(Database(str(tmp_path / "db.sqlite3")), m, rack_of=lambda pid: None)
    s.decide("p1s", clock())
    clock.advance(600)
    s.record("p1s")
    assert [p for _, p in s._history] == ["p1s"]


async def test_two_queued_jobs_for_one_printer_start_one_and_the_other_waits(clock, tmp_path):
    """L2: the second job waits for the next round, is not counted, and leaves with a true reason."""
    async with Env(clock, tmp_path) as e:
        e.svc.scheduler.rules = StartRules(batch_on=True, batch_n=1, batch_gap_min=10)
        e.svc.scheduler.record("another")
        a = await e.uploaded_job("core")
        b = await e.uploaded_job("core")
        await e.svc.start_or_queue(a, "ola", plate_confirmed=True)
        e.svc._queued_session.pop(b, None)
        e.db.execute("UPDATE jobs SET queued_at = ?, queued_by = 'ola', queued_name = '' WHERE id = ?",
                     (e.svc.get(a)["queued_at"], b))  # both queued for the same plate, as before the fix allowed
        e.svc._queued_name[b] = ""
        e.svc.hold_for_update = lambda: True
        e.svc.scheduler.rules = StartRules(batch_on=False)
        assert await e.svc.schedule_tick() == 1
        assert e.svc.get(b)["queued_at"]
        assert e.svc._queue_wait[b].key == "sched.wait.other_start"
        assert [p for _, p in e.svc.scheduler._history].count("core") == 1
        await asyncio.gather(*list(e.svc._tasks))
        assert [p for _, p in e.svc.scheduler._history].count("core") == 1
        await wait_until(lambda: e.m.view("core")["fields"]["state"]["value"] != "IDLE", timeout=SLOW)
        await e.svc.schedule_tick()  # the printer has the other job now
        assert e.svc.get(b)["queued_at"] is None
        assert '"job.ev.queue_start_failed"' not in "".join(ev["detail"] or "" for ev in e.svc.events(b))
        assert len(e.ctl("core").start_requests) == 1
