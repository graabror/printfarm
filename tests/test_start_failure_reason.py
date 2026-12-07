"""A clear reason when a print does not start or stops (docs/design/start-failure-reason.md). Simulated."""
from __future__ import annotations

import asyncio

import pytest

from app.adapters.sim import scenarios
from app.adapters.sim.printers import SimControl
from app.domain import jobs as J
from app.domain.status import PrinterError, PrintState
from app.i18n import Msg, Translator
from tests.conftest import wait_until
from tests.test_jobs import Env

pytestmark = pytest.mark.anyio


async def _observed(e, pid="p1s"):
    jid = await e.uploaded_job(pid)
    await e.svc.request_start(jid, "operatør", plate_confirmed=True)
    await wait_until(lambda: e.state(jid) == J.START_OBSERVED, msg="observed")
    return jid


def _name(e, pid="p1s"):
    return e.m.view(pid)["fields"]["job_name"]["value"]


def _en(msg):
    return Translator().text(msg, "en")


async def test_code_that_comes_after_the_stop_is_collected_into_the_note_and_the_event(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await _observed(e)
        e.ctl("p1s").push(state=PrintState.PAUSED, job_name=_name(e))
        await wait_until(lambda: e.svc.get(jid)["note"] is not None, msg="note")
        assert e.svc.get(jid)["note"].params["codes"] == ""
        e.ctl("p1s").push(errors=[PrinterError("HMS_0700_6000_0002_0001", None, "error")])
        await wait_until(lambda: e.svc.get(jid)["note"].params["codes"] == "HMS_0700_6000_0002_0001", msg="late code")
        notes = [ev["detail"] for ev in e.svc.events(jid) if '"job.note.stopped"' in (ev["detail"] or "")]
        assert len(notes) == 1 and '"HMS_0700_6000_0002_0001"' in notes[0]  # the history shows the same reason
        why = e.svc.why(e.svc.get(jid))
        assert why.key == "reason.error" and why.params["code"] == "HMS_0700_6000_0002_0001"


async def test_codes_after_the_window_are_not_the_reason(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await _observed(e)
        e.ctl("p1s").push(state=PrintState.PAUSED, job_name=_name(e))
        await wait_until(lambda: jid in e.svc._reasons, msg="collecting")
        clock.advance(e.svc.cfg.reason_window_s + 1)
        e.svc.reconcile()
        assert jid not in e.svc._reasons
        e.ctl("p1s").push(errors=[PrinterError("HMS_0700_6000_0002_0001", None, "error")])
        e.svc.reconcile()
        assert e.svc.get(jid)["note"].params["codes"] == ""
        assert e.svc.why(e.svc.get(jid)) == Msg("reason.none")


async def test_failure_in_the_middle_of_the_print_gets_the_printers_reason(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        e.svc.cfg.watch_after_start_s = 5
        jid = await _observed(e)
        clock.advance(6)
        e.svc.reconcile()
        assert jid not in e.svc._after  # after the "right after the start" window
        e.ctl("p1s").push(state=PrintState.FAILED, job_name=_name(e),
                          errors=[PrinterError("HMS_0300_0100_0001_0007", None, "error")])
        await wait_until(lambda: e.svc.get(jid)["outcome"] == "FAILED", msg="failed")
        note = e.svc.get(jid)["note"]
        assert note.key == "job.note.failed" and note.params["codes"] == "HMS_0300_0100_0001_0007"
        hold = e.svc.hold_reason("p1s")
        assert hold.key == "hold.outcome_failed"
        assert "failed or was cancelled: error HMS_0300_0100_0001_0007. Check the plate" in _en(hold)


async def test_failure_without_a_code_says_so(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        e.svc.cfg.watch_after_start_s = 0
        jid = await _observed(e)
        e.ctl("p1s").push(state=PrintState.FAILED, job_name=_name(e))
        await wait_until(lambda: e.svc.get(jid)["outcome"] == "FAILED", msg="failed")
        assert _en(e.svc.get(jid)["note"]) == "The printer stopped during the print: no reason given by the printer."
        assert "no reason given by the printer" in _en(e.svc.hold_reason("p1s"))


async def test_cancelled_on_the_screen_is_not_a_failure(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        e.svc.cfg.watch_after_start_s = 0
        jid = await _observed(e)
        e.ctl("p1s").push(state=PrintState.FAILED, job_name=_name(e),
                          errors=[PrinterError("PRINT_ERROR_0300_400C", None, "error")])
        await wait_until(lambda: e.svc.get(jid)["outcome"] == "CANCELLED", msg="cancelled")
        assert e.svc.get(jid)["note"] is None and e.svc.why(e.svc.get(jid)) is None
        assert e.svc.hold_reason("p1s").key == "hold.outcome_cancelled"


async def test_prusalink_message_is_the_reason(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await _observed(e, "core")
        e.ctl("core").push(state=PrintState.ATTENTION, job_name=_name(e, "core"),
                           errors=[PrinterError("PRUSALINK", "Filament runout.", "error")])
        await wait_until(lambda: e.svc.get(jid)["note"] is not None, msg="note")
        note = e.svc.get(jid)["note"]
        assert note.params["codes"] == "" and note.params["message"] == "Filament runout."
        assert e.svc.why(e.svc.get(jid)) == Msg("reason.text", text="Filament runout")
        assert e.svc.hold_reason("core") is None  # still paused: no hold while the print is on the printer
        e.ctl("core").push(state=PrintState.IDLE, errors=[], job_name=None)  # the operator cancelled on the printer
        await wait_until(lambda: e.svc.get(jid)["outcome"] is not None, msg="ended")
        assert "stopped right after start: Filament runout. Check" in _en(e.svc.hold_reason("core"))


async def test_refused_start_gives_the_printers_reason(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded_job("p1s")
        e.ctl("p1s").on_start = lambda name: Msg("start.err.rejected_reason", reason="Wrong nozzle.")
        await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        assert e.state(jid) == J.START_REJECTED
        assert e.svc.why(e.svc.get(jid)) == Msg("reason.text", text="Wrong nozzle")
        assert "rejected the previous start (job #%d): Wrong nozzle. Check" % jid in _en(e.svc.hold_reason("p1s"))


async def test_not_started_without_codes_still_gets_a_reason(clock, tmp_path):
    async with Env(clock, tmp_path, window=0.0) as e:
        jid = await e.uploaded_job("p1s")
        ctl = e.ctl("p1s")
        ctl.start_mode = "lost_idle"
        await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        for i in range(4):
            ctl.push(bed_temp=20.0 + i)
            await asyncio.sleep(0.03)
        await wait_until(lambda: e.state(jid) == J.NOT_STARTED, msg="not started")
        assert _en(e.svc.get(jid)["note"]) == "Not started. Possible cause (not proven): no reason given by the printer."
        assert "Possible cause: no reason given by the printer." in _en(e.svc.hold_reason("p1s"))


def test_old_notes_without_a_reason_get_one_when_read():
    old = Msg("job.note.stopped", state=Msg("state.PAUSED").to_json(), codes="E1", earlier="")
    assert _en(J.with_why(old.to_json(), "p1s")) == "Started, but the printer stopped (Paused): error E1."
    assert J.with_why(Msg("job.ev.paused"), "p1s") == Msg("job.ev.paused")


def test_error_text_lookup_falls_back_to_the_template():
    tr = Translator()
    tr.dynamic["reason.error"] = lambda lang, code="", **_: "Filament ran out" if code == "E1" else None
    assert tr.text(Msg("reason.error", code="E1"), "en") == "Filament ran out"
    assert tr.text(Msg("reason.error", code="E2"), "en") == "error E2"
    tr.dynamic["reason.error"] = lambda lang, **_: 1 / 0
    assert tr.text(Msg("reason.error", code="E3"), "en") == "error E3"  # a broken lookup never breaks a page


async def test_simulator_cycles_through_the_failure_cases(monkeypatch):
    monkeypatch.setattr(scenarios, "FAIL_AFTER_S", 0.0)
    ctl = SimControl()
    task = asyncio.get_running_loop().create_task(scenarios.start_failures(ctl))
    await asyncio.sleep(0)
    try:
        answers = [ctl.on_start(f"job{i}") for i in range(len(scenarios.FAIL_CASES["bambu"]) + 1)]
        refused = [a for a in answers if a is not None]
        assert len(refused) == 1 and refused[0].key == "start.err.rejected_reason"
        assert answers[0] is None and answers[-1] is None  # the cases start over
        await asyncio.sleep(0.01)  # the failure tasks end at once: the printer is not printing
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


# --- the job list and the job page ----------------------------------------------------
from tests.test_web_jobs import upload, web  # noqa: E402,F401  (fixture)


def test_job_list_and_page_show_the_printers_reason(web):
    from tests.conftest import login
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        jid = int(upload(c, tmp).headers["location"].rsplit("/", 1)[1])
        # A simulated code without a catalogue text: the printer's own message is the reason.
        jobs._set_note(jid, Msg("job.note.failed", codes="SIM_RUNOUT", earlier="", message="The filament ran out."))
        assert "The printer stopped during the print: The filament ran out." in c.get(f"/jobs/{jid}").text
        assert 'class="muted why-line"' in c.get("/jobs").text and "The filament ran out" in c.get("/jobs").text


def test_simulated_printers_keep_the_pace_of_real_ones(monkeypatch):
    """A simulated print takes the time it says, and an idle printer drops out a few times a day at most. A
    demo fleet wrote 134 000 log lines a day at the old pace (measured 2026-12-07)."""
    import random

    class Ctl:
        in_session = True

        def __init__(self):
            self.current, self.events = {}, []

        def set_initial(self, **f):
            self.current.update(f)

        def push(self, **f):
            self.current.update(f)
            if "state" in f:
                self.events.append(("state", clock[0]))

        def drop(self, **_):
            self.events.append(("drop", clock[0]))

        def restore(self):
            self.events.append(("back", clock[0]))

    clock = [0.0]

    class Done(Exception):
        pass

    async def sleep(s):
        clock[0] += s
        if clock[0] > 6 * 3600:
            raise Done

    monkeypatch.setattr(scenarios.asyncio, "sleep", sleep)
    monkeypatch.setattr(random, "uniform", lambda a, b: a)  # the fastest the scenario can go

    def run(scenario):
        clock[0] = 0.0
        ctl = Ctl()
        try:
            asyncio.run(scenario(ctl))
        except Done:
            pass
        return ctl

    p = run(scenarios.printing)
    ends = [t for kind, t in p.events if kind == "state"]
    assert 2 * 6 * 3600 / (45 * 60) - 2 <= len(ends) <= 2 * 6 * 3600 / (45 * 60)  # finished and started again, per 45 minutes
    d = run(scenarios.idle_with_dropouts)
    assert 0 < len([1 for kind, _ in d.events if kind == "drop"]) <= 6 * 3  # at most one every 20 minutes
