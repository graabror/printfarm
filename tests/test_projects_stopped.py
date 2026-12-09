"""A plate the printer stopped during its print (operator 2026-12-09, docs/features/projects.md "Stopped by the
printer"): a stop drops a ready flag from before; clearing a stopped printer needs a confirmation and makes the
plate Rejected by itself; a stopped print that ends without finishing is Rejected by itself; nothing is pulled to a
stopped printer or onto a plate that waits to be cleared. Against simulated printers."""
from __future__ import annotations

import time

import pytest

from app.domain import jobs as J
from app.domain import projects as P
from app.domain.projects import NeedsConfirm
from app.domain.status import PrintState, PrinterError
from tests.conftest import wait_until
from tests.test_background_queue import Farm
from tests.test_projects import _plate_jobs, _project

anyio = pytest.mark.anyio
RUNOUT = [PrinterError("PRUSALINK", "Filament runout (simulated)", "error")]


@pytest.fixture(autouse=True)
def _no_undo_wait(monkeypatch):
    monkeypatch.setattr(P, "UNDO_S", 0.0)
    monkeypatch.setattr(P, "UNDO_GRACE_S", 0.0)


def _ready(ps, pid):
    return ps.db.one("SELECT 1 FROM printer_ready WHERE printer_id = ?", (pid,)) is not None


async def _state(e, pid, state, **fields):
    e.f.controls[pid].push(state=state, **fields)
    await wait_until(lambda: e.m.snapshot(pid).get("state").value == state, msg=str(state))
    e.svc.projects.tick()


async def _printing_plate(e, ps):
    """p1 is cleared, pulls a plate and prints it; the plate's job."""
    ps.clear("p1", None, "ola")
    await wait_until(lambda: _plate_jobs(e, "p1") and _plate_jobs(e, "p1")[-1]["state"] == J.START_OBSERVED,
                     msg="printing")
    return _plate_jobs(e, "p1")[-1]


@anyio
async def test_a_stop_drops_a_ready_flag_set_before_it(clock, tmp_path, monkeypatch):
    monkeypatch.setattr(P, "UNDO_S", 3600.0)  # the flag stays in its undo window: nothing is pulled meanwhile
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _project(e)
        ps.clear("p1", None, "ola")
        assert _ready(ps, "p1")
        await _state(e, "p1", PrintState.ATTENTION, errors=RUNOUT)
        assert not _ready(ps, "p1")
        for st in (PrintState.ERROR, PrintState.PAUSED):  # every stop state does the same
            await _state(e, "p1", PrintState.IDLE, errors=[])
            ps.clear("p1", None, "ola")
            await _state(e, "p1", st)
            assert not _ready(ps, "p1"), st


@anyio
async def test_clearing_a_printer_that_stopped_its_plate_needs_a_confirmation(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _, part, _ = _project(e, target=10)
        job = await _printing_plate(e, ps)
        await _state(e, "p1", PrintState.ATTENTION, errors=RUNOUT, job_name=e.m.view("p1")["fields"]["job_name"]["value"])
        plate = ps.plate_of_job(job["id"])
        assert plate["stopped_at"] and "Filament runout" in plate["stop_reason"]
        t = ps.tiles["p1"]
        assert t["clear"]["stopped"] and t["clear"]["running"] and t["clear"]["auto_rejected"]
        assert not ps.can_ready("p1")
        for verdict in (None, "accepted", "rejected"):  # Ready, Accepted, Rejected and Cleared: all refused
            with pytest.raises(NeedsConfirm) as err:
                ps.clear("p1", verdict, "ola")
            assert err.value.msg.key == "project.confirm.stopped"
        assert not _ready(ps, "p1") and ps.plate_of_job(job["id"])["cleared_at"] is None
        assert ps.counts([part])[part]["progress"] == 2
        # Confirmed: Rejected by itself (even when Accepted was tapped), cleared, and ready.
        r = ps.clear("p1", "accepted", "ola", confirm="stopped")
        assert (r["verdict"], r["auto"], r["parts"]) == ("rejected", True, 0)
        pl = ps.plate_of_job(job["id"])
        assert pl["verdict"] == "rejected" and pl["verdict_auto"] and pl["cleared_at"]
        assert ps.counts([part])[part] == {"good": 0, "progress": 0, "adjusted": 0}
        assert _ready(ps, "p1")
        # Still stopped: nothing is pulled, and the flag stays through this stop.
        e.svc.requests.tick()
        ps.tick()
        assert _ready(ps, "p1") and len(_plate_jobs(e, "p1")) == 1
        assert ps.status["p1"].key == "project.st.stopped"
        # Aborted on the printer's screen, which gives no job name: the stopped job ends, the flag stays, and the
        # next plate is pulled now that the printer is idle.
        await _state(e, "p1", PrintState.IDLE, errors=[], job_name=None)
        await wait_until(lambda: e.svc.get(job["id"])["outcome"] is not None, msg="ended")
        ps.tick()
        await wait_until(lambda: len(_plate_jobs(e, "p1")) == 2, msg="next plate after the idle")


@anyio
async def test_a_flag_confirmed_during_a_stop_goes_at_the_next_stop(clock, tmp_path, monkeypatch):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _project(e, target=10)
        await _printing_plate(e, ps)
        await _state(e, "p1", PrintState.PAUSED)
        monkeypatch.setattr(P, "UNDO_S", 3600.0)
        ps.clear("p1", None, "ola", confirm="stopped")
        assert _ready(ps, "p1")
        ps.tick()
        assert _ready(ps, "p1")  # kept through this stop
        await _state(e, "p1", PrintState.IDLE, job_name=None)
        assert _ready(ps, "p1")
        await _state(e, "p1", PrintState.ATTENTION, errors=RUNOUT)
        assert not _ready(ps, "p1")  # a new stop takes it


@anyio
async def test_a_stopped_print_that_ends_without_finishing_is_rejected_by_itself_and_blocks_the_pull(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _, part, _ = _project(e, target=10)
        job = await _printing_plate(e, ps)
        await _state(e, "p1", PrintState.ATTENTION, errors=RUNOUT)
        # Aborted on the screen with no job name, and nobody tapped anything.
        await _state(e, "p1", PrintState.IDLE, errors=[], job_name=None)
        await wait_until(lambda: e.svc.get(job["id"])["outcome"] is not None, msg="ended")
        ps.tick()
        w = ps.waiting_plate("p1")
        assert w is not None and w.auto_rejected and "Filament runout" in w.stop_reason
        assert ps.tiles["p1"]["clear"]["stopped"] and "stop" in ps.tiles["p1"]
        assert ps.counts([part])[part]["good"] == 0
        # Even a ready flag put there by hand pulls nothing while the plate waits.
        ps.db.execute("INSERT INTO printer_ready (printer_id, since, by, undo_until, after_job) VALUES "
                      "('p1', '2026-01-01T00:00:00+00:00', 'x', '2026-01-01T00:00:00+00:00', 999999)")
        e.svc.requests.tick()
        ps.tick()
        assert len(_plate_jobs(e, "p1")) == 1 and ps.status["p1"].key == "project.st.plate_waiting"
        r = ps.clear("p1", "accepted", "ola")  # one Cleared; it stays Rejected
        assert r["verdict"] == "rejected" and r["auto"]
        ps.correct(job["id"], "accepted", "kari")  # correctable on the job page
        assert ps.counts([part])[part]["good"] == 2


@anyio
async def test_a_stopped_print_that_is_resumed_and_finishes_is_judged_as_usual(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _, part, _ = _project(e, target=10)
        job = await _printing_plate(e, ps)
        name = e.m.view("p1")["fields"]["job_name"]["value"]
        await _state(e, "p1", PrintState.PAUSED, job_name=name)
        await _state(e, "p1", PrintState.PRINTING, job_name=name)
        await _state(e, "p1", PrintState.FINISHED, job_name=name)
        await wait_until(lambda: e.svc.get(job["id"])["outcome"] == "FINISHED", msg="finished")
        ps.tick()
        w = ps.waiting_plate("p1")
        assert w is not None and not w.auto_rejected
        assert ps.clear("p1", "accepted", "ola")["parts"] == 2 and ps.counts([part])[part]["good"] == 2


def test_the_web_asks_before_clearing_a_stopped_printer_and_bulk_skips_it(tmp_path):
    from fastapi.testclient import TestClient

    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.features import Features
    from app.web.app import create_app
    from tests.conftest import FAST, Services, csrf_of, login
    from tests.fakes import files
    from tests.test_web_jobs import PRUSA

    svc = Services(str(tmp_path / "db.sqlite3"))
    svc.auth.create_user("ola", "operatør-passord-1", "operator")
    factory = AdapterFactory()
    manager = StatusManager([PRUSA], factory, backoff=FAST, watchdog_interval_s=0.05)
    factory.controls["core"].set_initial(state=PrintState.ATTENTION, nozzle_diameter=0.4, errors=RUNOUT, job_name=None)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    c = TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs))
    with c:
        Features(svc.db).set("projects", True, "admin")
        ps = jobs.projects
        pid = ps.create("Brackets", user="ola")
        part = ps.add_part(pid, "Bracket", 10, "ola")
        fid = jobs.archive.add(files.bgcode(tmp_path / "b.bgcode"), "bracket.bgcode", "ola")
        pf = ps.add_file(part, fid, "ola")
        ps.set_per_plate(pf, 2, "ola")
        ps.approve(pf, "ola")
        ps.allocate(pid, "printer", "core", "ola")
        ps.activate(pid, "ola")
        when = "2026-12-09T10:00:00+00:00"
        jid = svc.db.execute(
            "INSERT INTO jobs (printer_id, printer_name, printer_model, original_name, stored_path, sha256, size, "
            "material, profile, verdict, verdict_reasons, marker, remote_name, state, outcome, created_by, created_at, "
            "updated_at, ended_at) VALUES ('core', 'Core', 'CORE One', 'bracket.bgcode', '', '', 0, '', '{}', 'ok', "
            "'[]', 'm1', 'bracket.bgcode', 'FINISHED', 'FINISHED', 'ola', ?, ?, ?)", (when, when, when)).lastrowid
        svc.db.execute("INSERT INTO project_plates (job_id, part_id, project_file_id, printer_id, printer_name, "
                       "file_name, sha256, parts_per_plate, sent_at, ended_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (jid, part, pf, "core", "Core", "bracket.bgcode", "", 2, when, when))
        login(c, "ola", "operatør-passord-1")
        deadline = time.monotonic() + 5  # the simulated printer reports its stop
        while manager.snapshot("core").get("state").value != PrintState.ATTENTION and time.monotonic() < deadline:
            time.sleep(0.05)
        h = {"x-csrf-token": csrf_of(c.get(f"/projects/{pid}").text)}
        r = c.post("/api/projects/clear", json={"printer": "core", "verdict": "accepted"}, headers=h)
        assert r.status_code == 409 and "Filament runout" in r.json()["confirm"] and r.json()["confirm_ok"]
        assert ps.waiting_plate("core") is not None  # nothing changed
        r = c.post("/api/printers/bulk", json={"action": "accept", "ids": ["core"]}, headers=h)
        msg = r.json()["message"]
        assert r.json()["done"] == 0 and "Stopped during a print, not cleared: 1." in msg
        assert "did not apply" not in msg  # counted once (review N1)
        r = c.post("/api/projects/clear", json={"printer": "core", "verdict": "accepted", "confirm": True}, headers=h)
        assert r.status_code == 409 and r.json()["kind"] == "stopped"  # a bare yes answers no question (review N5)
        r = c.post("/api/projects/clear", json={"printer": "core", "verdict": "accepted", "confirm": "stopped"}, headers=h)
        assert r.status_code == 200 and r.json()["ok"]


# --- review of the stopped-plate change (2026-12-09): M1, L1 and the reviewer's probes -------------------------
@anyio
async def test_a_confirmed_stop_that_is_resumed_and_finishes_waits_to_be_judged(clock, tmp_path, monkeypatch):
    """M1: the person confirmed "aborted and emptied", and someone resumed instead. The clear is taken back at the
    resume, so the finished print waits for Accepted or Rejected, and nothing is pulled onto it."""
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _, part, _ = _project(e, target=10)
        job = await _printing_plate(e, ps)
        name = e.m.view("p1")["fields"]["job_name"]["value"]
        await _state(e, "p1", PrintState.PAUSED, job_name=name)
        monkeypatch.setattr(P, "UNDO_S", 3600.0)
        ps.clear("p1", None, "ola", confirm="stopped")
        assert ps.plate_of_job(job["id"])["cleared_at"]
        await _state(e, "p1", PrintState.PRINTING, job_name=name)
        pl = ps.plate_of_job(job["id"])
        assert pl["cleared_at"] is None and pl["verdict"] is None and not _ready(ps, "p1")
        assert ps.counts([part])[part]["progress"] == 2
        await _state(e, "p1", PrintState.FINISHED, job_name=name)
        await wait_until(lambda: e.svc.get(job["id"])["outcome"] == "FINISHED", msg="finished")
        ps.tick()
        w = ps.waiting_plate("p1")
        assert w is not None and not w.auto_rejected and w.stop_reason is None
        assert not ps.can_ready("p1") and "stop" not in ps.tiles["p1"]
        e.svc.requests.tick()
        assert len(_plate_jobs(e, "p1")) == 1  # nothing onto the full bed
        assert ps.clear("p1", "accepted", "ola")["parts"] == 2 and ps.counts([part])[part]["good"] == 2


@anyio
async def test_a_confirmed_stop_without_a_job_name_still_notices_a_print_it_missed(clock, tmp_path, monkeypatch):
    """L1: the flag keeps "" (no ended job) when the printer shows no name, so another ended print takes it."""
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _project(e, target=10)
        await _printing_plate(e, ps)
        await _state(e, "p1", PrintState.ATTENTION, errors=RUNOUT, job_name=None)
        monkeypatch.setattr(P, "UNDO_S", 3600.0)
        ps.clear("p1", None, "ola", confirm="stopped")
        assert ps.db.one("SELECT ended_job FROM printer_ready WHERE printer_id = 'p1'")["ended_job"] == ""
        await _state(e, "p1", PrintState.FINISHED, errors=[], job_name="something_else_printed")
        assert not _ready(ps, "p1")


@anyio
async def test_undo_after_a_confirmed_stop_puts_the_plate_back(clock, tmp_path, monkeypatch):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _project(e, target=10)
        job = await _printing_plate(e, ps)
        name = e.m.view("p1")["fields"]["job_name"]["value"]
        await _state(e, "p1", PrintState.ATTENTION, errors=RUNOUT, job_name=name)
        monkeypatch.setattr(P, "UNDO_S", 3600.0)
        ps.clear("p1", None, "ola", confirm="stopped")
        ps.undo("p1", "ola")
        pl = ps.plate_of_job(job["id"])
        assert pl["verdict"] is None and not pl["verdict_auto"] and pl["cleared_at"] is None
        assert not _ready(ps, "p1") and "p1" not in ps._stop_ok
        e.svc.requests.tick()
        ps.tick()
        assert len(_plate_jobs(e, "p1")) == 1


@anyio
async def test_a_restart_during_the_stop_drops_the_confirmed_flag(clock, tmp_path, monkeypatch):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _project(e, target=10)
        await _printing_plate(e, ps)
        name = e.m.view("p1")["fields"]["job_name"]["value"]
        await _state(e, "p1", PrintState.PAUSED, job_name=name)
        monkeypatch.setattr(P, "UNDO_S", 3600.0)
        ps.clear("p1", None, "ola", confirm="stopped")
        ps._stop_ok.clear()  # what a restart does: the mark is kept in memory only
        ps.tick()
        assert not _ready(ps, "p1")


@anyio
async def test_a_prusa_busy_after_a_confirmed_stop_keeps_the_flag(clock, tmp_path, monkeypatch):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _project(e, target=10)
        await _printing_plate(e, ps)
        await _state(e, "p1", PrintState.ATTENTION, errors=RUNOUT, job_name=None)
        monkeypatch.setattr(P, "UNDO_S", 3600.0)
        ps.clear("p1", None, "ola", confirm="stopped")
        await _state(e, "p1", PrintState.BUSY, errors=[], job_name=None)
        assert _ready(ps, "p1")
        await _state(e, "p1", PrintState.IDLE, job_name=None)
        assert _ready(ps, "p1")


@anyio
async def test_the_normal_queue_also_waits_for_a_stopped_and_aborted_plate(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _project(e, target=10)
        job = await _printing_plate(e, ps)
        await _state(e, "p1", PrintState.ATTENTION, errors=RUNOUT)
        assert not e.svc.requests.printer_state("p1").ok
        await _state(e, "p1", PrintState.IDLE, errors=[], job_name=None)
        await wait_until(lambda: e.svc.get(job["id"])["outcome"] is not None, msg="ended")
        ps.tick()
        e.svc.requests.tick()
        assert not e.svc.requests.printer_state("p1").ok and ps.waiting_plate("p1") is not None


@pytest.mark.parametrize("restart", [False, True])
@anyio
async def test_a_confirmed_stop_whose_resume_was_not_seen_waits_when_it_finishes(clock, tmp_path, monkeypatch, restart):
    """Review M1b: paused, cleared with a confirmation, and the next thing the app sees is the same job FINISHED
    (no contact or the app down, with or without a restart). Nothing is pulled; the plate waits to be judged."""
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _, part, _ = _project(e, target=10)
        job = await _printing_plate(e, ps)
        name = e.m.view("p1")["fields"]["job_name"]["value"]
        await _state(e, "p1", PrintState.PAUSED, job_name=name)
        ps.clear("p1", None, "ola", confirm="stopped")
        if restart:
            ps._stop_ok.clear()  # what a restart does
        e.f.controls["p1"].push(state=PrintState.FINISHED, job_name=name)  # the resume is not seen
        await wait_until(lambda: e.m.snapshot("p1").get("state").value == PrintState.FINISHED, msg="finished seen")
        ps.tick()
        e.svc.requests.tick()
        await wait_until(lambda: e.svc.get(job["id"])["outcome"] == "FINISHED", msg="job finished")
        ps.tick()
        e.svc.requests.tick()
        ps.tick()
        assert len(_plate_jobs(e, "p1")) == 1  # never onto the finished print
        assert not _ready(ps, "p1")
        w = ps.waiting_plate("p1")
        assert w is not None and not w.auto_rejected and w.stop_reason is None
        assert ps.counts([part])[part]["progress"] == 2
        assert ps.clear("p1", "accepted", "ola")["parts"] == 2



@anyio
async def test_a_stopped_print_whose_end_is_not_seen_can_be_cleared_with_a_confirmation(clock, tmp_path, monkeypatch):
    """Review L4: cleared during the stop, then the printer is idle under the job's own name, so the job never ends.
    The pull waits, but the person has a way out: "Waiting: the print's end was not seen" and Cleared, confirmed."""
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _project(e, target=10)
        job = await _printing_plate(e, ps)
        name = e.m.view("p1")["fields"]["job_name"]["value"]
        await _state(e, "p1", PrintState.ATTENTION, errors=RUNOUT, job_name=name)
        ps.clear("p1", None, "ola", confirm="stopped")
        await _state(e, "p1", PrintState.IDLE, errors=[], job_name=name)  # idle, still under its own name
        e.svc.requests.tick()
        ps.tick()
        assert e.svc.get(job["id"])["outcome"] is None and len(_plate_jobs(e, "p1")) == 1
        assert ps.end_unseen("p1") is not None and ps.tiles["p1"]["stop_unseen"]
        assert ps.status["p1"].key == "project.st.end_unseen"
        assert any(m.key == "project.attn.end_unseen" for m in ps.attention())
        with pytest.raises(NeedsConfirm) as err:
            ps.clear("p1", None, "ola")
        assert err.value.msg.key == "project.confirm.end_unseen"
        ps.clear("p1", None, "ola", confirm="end_unseen")
        assert e.svc.get(job["id"])["outcome"] == "UNKNOWN"
        assert ps.plate_of_job(job["id"])["verdict"] == "rejected"
        await wait_until(lambda: len(_plate_jobs(e, "p1")) == 2, msg="the next plate after the confirmed end")


# --- review of the follow-up (2026-12-09): L5, N4, N5 -------------------------------------------------------------
async def _held_idle_under_own_name(e, ps):
    """A plate cleared with a confirmation during a stop, then the printer idle under the job's own name."""
    job = await _printing_plate(e, ps)
    name = e.m.view("p1")["fields"]["job_name"]["value"]
    await _state(e, "p1", PrintState.ATTENTION, errors=RUNOUT, job_name=name)
    ps.clear("p1", None, "ola", confirm="stopped")
    await _state(e, "p1", PrintState.IDLE, errors=[], job_name=name)
    return job, name


@anyio
async def test_a_resumed_print_that_finishes_with_no_job_name_is_judged_not_rejected(clock, tmp_path):
    """L5: the printer shows FINISHED but no name (a CORE One), and no newer print: it was resumed and finished."""
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _, part, _ = _project(e, target=10)
        job = await _printing_plate(e, ps)
        await _state(e, "p1", PrintState.ATTENTION, errors=RUNOUT, job_name=None)
        ps.clear("p1", None, "ola", confirm="stopped")
        await _state(e, "p1", PrintState.FINISHED, errors=[], job_name=None)
        ps.tick()
        assert e.svc.get(job["id"])["outcome"] == "FINISHED"
        assert ps.end_unseen("p1") is None and not _ready(ps, "p1")
        w = ps.waiting_plate("p1")
        assert w is not None and not w.auto_rejected
        e.svc.requests.tick()
        assert len(_plate_jobs(e, "p1")) == 1
        assert ps.clear("p1", "accepted", "ola")["parts"] == 2 and ps.counts([part])[part]["good"] == 2


@anyio
async def test_undo_of_a_confirmed_unseen_end_opens_the_job_again(clock, tmp_path, monkeypatch):
    """N4: Undo puts the job back as it was, so its later end is still followed."""
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _project(e, target=10)
        job, name = await _held_idle_under_own_name(e, ps)
        monkeypatch.setattr(P, "UNDO_S", 3600.0)
        ps.clear("p1", None, "ola", confirm="end_unseen")
        assert e.svc.get(job["id"])["outcome"] == "UNKNOWN"
        ps.undo("p1", "ola")
        assert e.svc.get(job["id"])["outcome"] is None and not _ready(ps, "p1")
        assert ps.end_unseen("p1") is not None  # the way out is offered again
        await _state(e, "p1", PrintState.FINISHED, job_name=name)
        await wait_until(lambda: e.svc.get(job["id"])["outcome"] == "FINISHED", msg="followed again")


@anyio
async def test_each_confirmation_answers_only_its_own_question(clock, tmp_path):
    """N5: "stopped" does not answer "end not seen", nor the other way round."""
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _project(e, target=10)
        await _printing_plate(e, ps)
        await _state(e, "p1", PrintState.ATTENTION, errors=RUNOUT)
        with pytest.raises(NeedsConfirm) as err:
            ps.clear("p1", None, "ola", confirm="end_unseen")
        assert err.value.kind == "stopped"
        ps.clear("p1", None, "ola", confirm="stopped")
        name = e.m.view("p1")["fields"]["job_name"]["value"]
        await _state(e, "p1", PrintState.IDLE, errors=[], job_name=name)
        assert ps.end_unseen("p1") is not None
        with pytest.raises(NeedsConfirm) as err:
            ps.clear("p1", None, "ola", confirm="stopped")
        assert err.value.kind == "end_unseen"



# --- review of follow-up 2 (2026-12-09): L6, N7 -------------------------------------------------------------------
@anyio
async def test_a_nameless_finish_after_a_stop_asks_to_check_the_parts(clock, tmp_path):
    """L6: with no job name the finish may be another print's. It stays a plate to judge (safe), marked so that
    Accepted is chosen after looking at the parts."""
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _project(e, target=10)
        await _printing_plate(e, ps)
        await _state(e, "p1", PrintState.ATTENTION, errors=RUNOUT, job_name=None)
        ps.clear("p1", None, "ola", confirm="stopped")
        await _state(e, "p1", PrintState.FINISHED, errors=[], job_name=None)
        ps.tick()
        w = ps.waiting_plate("p1")
        assert w is not None and w.uncertain and not w.auto_rejected and w.stop_reason is None
        assert ps.tiles["p1"]["uncertain"] and not ps.tiles["p1"]["clear"]["auto_rejected"]
        assert [x["uncertain"] for x in ps.waiting_to_be_cleared()] == [True]
        assert ps.clear("p1", "rejected", "ola")["verdict"] == "rejected"  # both verdicts stay possible


@anyio
async def test_a_held_job_behind_a_newer_one_has_a_way_out(clock, tmp_path):
    """N7: a held job, a newer started job on the printer, then FINISHED with no name: nothing ends the held job by
    itself, so "end not seen" is offered, with its own confirmation."""
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _project(e, target=10)
        job = await _printing_plate(e, ps)
        await _state(e, "p1", PrintState.ATTENTION, errors=RUNOUT, job_name=None)
        ps.clear("p1", None, "ola", confirm="stopped")
        row = dict(ps.db.one("SELECT * FROM jobs WHERE id = ?", (job["id"],)))
        row.pop("id")
        row.update(marker="pf00000001", outcome=None)
        cols = ", ".join(row)
        newer = ps.db.execute(f"INSERT INTO jobs ({cols}) VALUES ({', '.join('?' * len(row))})",
                              tuple(row.values())).lastrowid
        assert newer > job["id"]
        await _state(e, "p1", PrintState.FINISHED, errors=[], job_name=None)
        ps.tick()
        assert e.svc.get(job["id"])["outcome"] is None  # not ended by itself
        assert ps.end_unseen("p1") is not None
        with pytest.raises(NeedsConfirm) as err:
            ps.clear("p1", None, "ola", confirm="stopped")
        assert err.value.kind == "end_unseen"
        ps.clear("p1", None, "ola", confirm="end_unseen")
        assert e.svc.get(job["id"])["outcome"] == "UNKNOWN"
