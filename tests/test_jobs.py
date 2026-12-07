"""Job flow against simulated printers: compatibility, busy, double click, partial transfer, lost start answer.
"""
from __future__ import annotations

import asyncio
import dataclasses
import shutil

import pytest

from app.db import Database
from app.domain import jobs as J
from app.domain.jobs import JobError, JobService, JobServiceConfig
from app.domain.status import PrintState
from tests.conftest import keys_of, raises_key, CORE, P1S, make_manager, wait_until
from tests.fakes import files

pytestmark = pytest.mark.anyio

BAMBU = dataclasses.replace(P1S, feeder="ams:0")
PRUSA = dataclasses.replace(CORE, feeder="single")
IDLE_P1S = {"state": PrintState.IDLE, "nozzle_diameter": 0.6, "errors": [], "job_name": "gammel_jobb_fra_i_gaar"}
IDLE_CORE = {"state": PrintState.IDLE, "nozzle_diameter": 0.4, "errors": [], "job_name": None}


class Env:
    def __init__(self, clock, tmp_path, *, window=120.0):
        self.clock, self.tmp = clock, tmp_path
        self.m, self.f = make_manager(clock, [BAMBU, PRUSA])
        self.f.controls["p1s"].set_initial(**IDLE_P1S)
        self.f.controls["core"].set_initial(**IDLE_CORE)
        self.db = Database(str(tmp_path / "db.sqlite3"))
        self.audit = []
        self.svc = JobService(self.db, self.m, JobServiceConfig(
            files_dir=tmp_path / "files", reconcile_interval_s=0.01, not_started_window_s=window,
            not_started_min_reads=3), audit=lambda *a: self.audit.append(a))

    async def __aenter__(self):
        await self.m.start()
        await self.svc.start()
        await wait_until(lambda: all(self.m.view(p)["fields"]["state"]["known"] for p in ("p1s", "core")))
        return self

    async def __aexit__(self, *exc):
        await self.svc.stop()
        await self.m.stop()

    def ctl(self, pid):
        return self.f.controls[pid]

    def new_job(self, pid="p1s", **kw):
        src = self.tmp / f"in_{len(self.svc.list())}"
        if pid == "p1s":
            p = files.bambu_3mf(src.with_suffix(".gcode.3mf"), **kw)
            name = "Lokk V.2_PETG.gcode.3mf"
        else:
            p = files.bgcode(src.with_suffix(".bgcode"), **kw)
            name = "brikke_PETG_COREONE.bgcode"
        return self.svc.create(pid, p, name, "PETG", "operatør")

    async def uploaded_job(self, pid="p1s"):
        jid = self.new_job(pid)
        self.svc.begin_transfer(jid, "operatør")
        await wait_until(lambda: self.svc.get(jid)["state"] == J.UPLOADED, msg="overført")
        return jid

    def state(self, jid):
        return self.svc.get(jid)["state"]


@pytest.mark.parametrize("pid", ["p1s", "core"])
async def test_happy_path_transfer_is_not_start_and_start_is_observed(clock, tmp_path, pid):
    async with Env(clock, tmp_path) as e:
        jid = e.new_job(pid)
        assert e.state(jid) == J.VALIDATED
        e.svc.begin_transfer(jid, "operatør")
        await wait_until(lambda: e.state(jid) == J.UPLOADED)
        assert e.ctl(pid).start_requests == []  # a transfer never starts a print
        with raises_key(JobError, "job.err.plate"):
            await e.svc.request_start(jid, "operatør", plate_confirmed=False)
        job = await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        assert job["state"] in (J.START_ACKED, J.START_OBSERVED)
        await wait_until(lambda: e.state(jid) == J.START_OBSERVED, msg="observert")
        states = [ev["state"] for ev in e.svc.events(jid)]
        assert states[:4] == [J.VALIDATED, J.UPLOADING, J.UPLOADED, J.START_REQUESTED]
        assert J.START_ACKED in states and states[-1] == J.START_OBSERVED
        remote = e.svc.get(jid)["remote_name"]
        assert e.svc.get(jid)["marker"] in remote and remote.endswith(".gcode.3mf" if pid == "p1s" else ".bgcode")


async def test_wrong_profile_is_rejected_and_never_startable(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = e.new_job("p1s", nozzle="0.4")
        job = e.svc.get(jid)
        assert job["state"] == J.REJECTED and job["verdict"] == "MISMATCH"
        with pytest.raises(JobError):
            e.svc.begin_transfer(jid, "operatør")
        with raises_key(JobError, "job.block.not_uploaded"):
            await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        # A CORE One L file on a CORE One:
        jid2 = e.new_job("core", model="COREONEL")
        assert e.state(jid2) == J.REJECTED


async def test_busy_printer_blocks_start_before_anything_is_sent(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded_job("core")
        e.ctl("core").push(state=PrintState.PRINTING, job_name="noen_andres_jobb.bgcode")
        await wait_until(lambda: e.m.view("core")["fields"]["state"]["value"] == "PRINTING")
        with raises_key(JobError, "job.block.not_idle"):
            await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        assert e.ctl("core").start_requests == [] and e.state(jid) == J.UPLOADED


async def test_printer_says_busy_gives_rejected_and_retry_is_allowed(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded_job("core")
        e.ctl("core").start_mode = "busy"
        job = await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        assert job["state"] == J.START_REJECTED and keys_of(job["detail"]) == ["start.err.busy"]
        assert e.svc.active_start("core") is None
        e.ctl("core").start_mode = "ok"
        await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        await wait_until(lambda: e.state(jid) == J.START_OBSERVED)


async def test_double_click_sends_one_request(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded_job("p1s")
        e.ctl("p1s").start_delay_s = 0.05
        r1, r2 = await asyncio.gather(
            e.svc.request_start(jid, "operatør", plate_confirmed=True),
            e.svc.request_start(jid, "operatør", plate_confirmed=True),
        )
        assert len(e.ctl("p1s").start_requests) == 1
        await wait_until(lambda: e.state(jid) == J.START_OBSERVED)


async def test_second_job_cannot_start_while_first_is_unresolved(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        a = await e.uploaded_job("core")
        b = await e.uploaded_job("core")
        e.ctl("core").start_mode = "lost_idle"
        assert (await e.svc.request_start(a, "operatør", plate_confirmed=True))["state"] == J.START_UNCERTAIN
        e.ctl("core").start_mode = "ok"
        with raises_key(JobError, "job.block.active_start"):
            await e.svc.request_start(b, "operatør", plate_confirmed=True)
        assert e.ctl("core").start_requests == [e.svc.get(a)["marker"]]


async def test_database_index_is_last_line_of_defence(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        a = await e.uploaded_job("core")
        b = await e.uploaded_job("core")
        e.db.execute("UPDATE jobs SET state = ? WHERE id = ?", (J.START_UNCERTAIN, a))
        with pytest.raises(Exception):
            e.db.execute("UPDATE jobs SET state = ? WHERE id = ?", (J.START_REQUESTED, b))


async def test_partial_upload_is_not_startable_and_can_be_retried(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = e.new_job("p1s")
        e.ctl("p1s").upload_mode = "partial"
        e.svc.begin_transfer(jid, "operatør")
        await wait_until(lambda: e.state(jid) == J.UPLOAD_FAILED)
        assert keys_of(e.svc.get(jid)["detail"]) == ["upload.err.size_deleted"]
        with raises_key(JobError, "job.block.not_uploaded"):
            await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        e.ctl("p1s").upload_mode = "ok"
        e.svc.begin_transfer(jid, "operatør")
        await wait_until(lambda: e.state(jid) == J.UPLOADED)


async def test_lost_start_response_but_printer_started_is_reconciled(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded_job("p1s")
        e.ctl("p1s").start_mode = "lost_started"
        job = await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        assert job["state"] in (J.START_UNCERTAIN, J.START_OBSERVED)
        await wait_until(lambda: e.state(jid) == J.START_OBSERVED, msg="avstemt")
        assert any(ev["state"] == J.START_UNCERTAIN for ev in e.svc.events(jid))


async def test_lost_response_and_idle_becomes_not_started_only_after_window(clock, tmp_path):
    async with Env(clock, tmp_path, window=120) as e:
        jid = await e.uploaded_job("p1s")
        e.ctl("p1s").start_mode = "lost_idle"
        assert (await e.svc.request_start(jid, "operatør", plate_confirmed=True))["state"] == J.START_UNCERTAIN
        for _ in range(5):  # ferske, ledige avlesninger, men innenfor vinduet
            clock.advance(5)
            e.ctl("p1s").push(state=PrintState.IDLE)
            await asyncio.sleep(0.03)
        assert e.state(jid) == J.START_UNCERTAIN
        clock.advance(120)
        for _ in range(3):
            e.ctl("p1s").push(state=PrintState.IDLE)
            await asyncio.sleep(0.03)
        await wait_until(lambda: e.state(jid) == J.NOT_STARTED, msg="ikke startet")
        # Now it can be started again
        e.ctl("p1s").start_mode = "ok"
        await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        await wait_until(lambda: e.state(jid) == J.START_OBSERVED)


async def test_no_fresh_status_means_no_conclusion(clock, tmp_path):
    async with Env(clock, tmp_path, window=1) as e:
        jid = await e.uploaded_job("core")
        e.ctl("core").start_mode = "lost_idle"
        await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        e.ctl("core").drop(reachable=False)
        await wait_until(lambda: e.m.view("core")["connection"] == "DISCONNECTED")
        clock.advance(600)
        await asyncio.sleep(0.1)
        assert e.state(jid) == J.START_UNCERTAIN


async def test_old_job_name_is_never_taken_as_our_start(clock, tmp_path):
    """The P1S keeps the previous subtask_name in IDLE/FINISH. Only our marker counts."""
    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded_job("p1s")
        e.ctl("p1s").start_mode = "acked_idle"
        assert (await e.svc.request_start(jid, "operatør", plate_confirmed=True))["state"] == J.START_ACKED
        e.ctl("p1s").push(state=PrintState.PRINTING, job_name="gammel_jobb_fra_i_gaar")
        await asyncio.sleep(0.1)
        assert e.state(jid) == J.START_ACKED


async def test_stale_status_blocks_start(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded_job("core")
        clock.advance(60)
        with raises_key(JobError, "job.block.stale"):
            await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        assert e.ctl("core").start_requests == []


async def test_bambu_without_feeder_setting_cannot_start(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        await e.m.upsert(dataclasses.replace(BAMBU, feeder=None))
        e.f.controls["p1s"].set_initial(**IDLE_P1S)
        await wait_until(lambda: e.m.view("p1s")["fields"]["state"]["known"])
        jid = e.new_job("p1s")
        e.svc.begin_transfer(jid, "operatør")
        await wait_until(lambda: e.state(jid) == J.UPLOADED)
        with raises_key(JobError, "job.block.feeder"):
            await e.svc.request_start(jid, "operatør", plate_confirmed=True)


async def test_manual_resolution_is_audited(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded_job("core")
        e.ctl("core").start_mode = "lost_idle"
        await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        e.svc.resolve(jid, "kari", "not_started")
        assert e.state(jid) == J.NOT_STARTED
        assert ("kari", "job_start_resolved", str(jid), "not_started") in e.audit
        with pytest.raises(JobError):
            e.svc.resolve(jid, "kari", "observed")


async def test_restart_during_start_makes_outcome_uncertain(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded_job("core")
        e.db.execute("UPDATE jobs SET state = ? WHERE id = ?", (J.START_REQUESTED, jid))
    m2, f2 = make_manager(clock, [BAMBU, PRUSA])
    svc2 = JobService(e.db, m2, JobServiceConfig(files_dir=tmp_path / "files"))
    await svc2.start()
    try:
        assert svc2.get(jid)["state"] == J.START_UNCERTAIN
        assert keys_of(svc2.get(jid)["detail"]) == ["job.ev.restart_during_start"]
    finally:
        await svc2.stop()


async def test_file_gone_from_printer_can_be_transferred_again(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded_job("core")
        e.ctl("core").files.clear()  # the USB stick was changed / the file was deleted on the printer
        job = await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        assert job["state"] == J.START_REJECTED and keys_of(job["detail"]) == ["start.err.file_missing"]
        e.svc.begin_transfer(jid, "operatør")
        await wait_until(lambda: e.state(jid) == J.UPLOADED)
        await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        await wait_until(lambda: e.state(jid) == J.START_OBSERVED)


async def test_upload_does_not_overwrite_existing_file(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = e.new_job("core")
        e.ctl("core").files[e.svc.get(jid)["remote_name"]] = 1
        e.svc.begin_transfer(jid, "operatør")
        await wait_until(lambda: e.state(jid) == J.UPLOAD_FAILED)
        assert keys_of(e.svc.get(jid)["detail"]) == ["upload.err.exists"]


async def test_acked_start_with_our_name_on_idle_printer_does_not_hang(clock, tmp_path):
    """1-09 2026-11-28: the printer acknowledged and got our name, but stayed idle. The app waited forever, and
        the printer and updates were blocked. Now: after the long window it counts as not started.
    """
    async with Env(clock, tmp_path, window=120) as e:
        jid = await e.uploaded_job("p1s")
        e.ctl("p1s").start_mode = "acked_idle"
        assert (await e.svc.request_start(jid, "operatør", plate_confirmed=True))["state"] == J.START_ACKED
        for _ in range(4):  # within the long window: may still be preparing
            clock.advance(60)
            e.ctl("p1s").push(state=PrintState.IDLE)
            await asyncio.sleep(0.03)
        assert e.state(jid) == J.START_ACKED
        clock.advance(400)
        e.ctl("p1s").push(state=PrintState.IDLE)
        await wait_until(lambda: e.state(jid) == J.NOT_STARTED, msg="ikke startet")


async def test_acked_start_that_fails_in_preparation_is_a_started_failed_print(clock, tmp_path):
    async with Env(clock, tmp_path, window=120) as e:
        jid = await e.uploaded_job("p1s")
        e.ctl("p1s").start_mode = "acked_failed"
        await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        clock.advance(5)
        e.ctl("p1s").push(state=PrintState.FAILED)
        await wait_until(lambda: e.state(jid) == J.START_OBSERVED, msg="startet")
        await wait_until(lambda: e.svc.get(jid)["outcome"] == "FAILED", msg="feilet")
