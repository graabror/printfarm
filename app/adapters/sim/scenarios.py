"""Demo scenarios for simulator mode. Used by the start-up command, not by the tests."""
from __future__ import annotations

import asyncio
import itertools
import random
from functools import partial
from typing import Any, Awaitable, Callable, Dict, Optional, Set

from app.adapters.sim.printers import SimControl
from app.domain.status import PrinterError, PrintState
from app.i18n import Msg

TICK_S = 1.0
# The simulated printers keep the pace of real ones (2026-12-07). Before, a "45 minute" print was done in
# 3.5 minutes and an idle printer dropped off the network every 52 seconds; a demo fleet of 96 printers then
# wrote 134 000 log lines and 22 000 prints a day, which no real farm does, and the log and the statistics
# became slow from it.
FINISHED_S = 120.0  # the plate is "cleared" before the next print starts
DROPOUT_EVERY_S = (20 * 60.0, 90 * 60.0)  # between two dropouts, drawn per printer so they do not go in step
DROPOUT_FOR_S = (12.0, 60.0)


async def _wait_session(ctl: SimControl) -> None:
    while not ctl.in_session:
        await asyncio.sleep(0.2)


async def printing(ctl: SimControl) -> None:
    """Bambu-like: prints PETG, sends only changed fields."""
    total_s = 45 * 60
    progress = round(random.uniform(0, 95), 1)  # demo fleets must not start in step
    ctl.set_initial(
        state=PrintState.PRINTING, raw_state="RUNNING", progress_pct=progress,
        remaining_s=int(total_s * (1 - progress / 100)), job_name="petg_testbrikke", errors=[], firmware="sim-1.0",
        nozzle_temp=250.0, nozzle_target=250.0, bed_temp=70.0, bed_target=70.0, nozzle_diameter=0.4,
        filament={"source": "external", "type": "PETG", "color": "#1f6feb"},
        wifi_dbm=-58, layer=int(progress * 2.4), layer_total=240, stage=2,
        # K7–K9: fans, AMS with K value, light and speed as on a P1S with AMS
        fans=({"key": "part", "pct": 70}, {"key": "aux", "pct": 0}, {"key": "chamber", "pct": 30}, {"key": "hotend", "pct": 100}),
        trays=({"source": "ams:0", "type": "PLA", "color": "#e5e5e5"}, {"source": "ams:1", "type": "PETG", "color": "#d9822b"},
               {"source": "external", "type": "PETG", "color": "#1f6feb"}),
        ams_units=1,
        tray_k={"ams:0": 0.02, "ams:1": 0.035, "external": 0.04},
        lights={"chamber": True}, speed_level=2, speed_pct=100,
    )
    # K3: each print begins with stages as on Bambu ("stg_cur"): heating the bed, levelling, then 0
    # (printing).
    phases = [2, 2, 1, 1, 1, 0]
    while True:
        await _wait_session(ctl)
        await asyncio.sleep(TICK_S)
        if phases:
            ctl.push(stage=phases.pop(0))
            continue
        step = 100.0 * TICK_S / total_s  # the print takes the time it says it takes
        progress = (progress + step) % 100
        if progress < step:
            ctl.push(state=PrintState.FINISHED, raw_state="FINISH", progress_pct=100.0, remaining_s=0, stage=-1)
            await asyncio.sleep(FINISHED_S)
            ctl.push(state=PrintState.PRINTING, raw_state="RUNNING", progress_pct=0.0, remaining_s=total_s, stage=2)
            phases = [2, 1, 1, 0]
            continue
        ctl.push(progress_pct=round(progress, 1), remaining_s=int(total_s * (1 - progress / 100)), layer=int(progress * 2.4))


async def idle_with_dropouts(ctl: SimControl) -> None:
    """Prusa-like: stands ready, drops off the network now and then and comes back."""
    ctl.set_initial(
        state=PrintState.IDLE, raw_state="IDLE", progress_pct=None, remaining_s=None,
        job_name=None, errors=[], firmware="sim-6.4.0", nozzle_diameter=0.4,
    )
    while True:
        await _wait_session(ctl)
        for _ in range(int(random.uniform(*DROPOUT_EVERY_S) / 2)):
            await asyncio.sleep(2)  # the polling interval
            ctl.push()
        ctl.drop(reachable=False)
        await asyncio.sleep(random.uniform(*DROPOUT_FOR_S))
        ctl.restore()


# Multi-filament (docs/features/multi-filament.md): idle Bambu printers with and without AMS, which accept jobs.
AMS_TRAYS = (
    {"source": "ams:0", "type": "PETG", "color": "#161616"},
    {"source": "ams:1", "type": "ASA", "color": "#f72323"},
    {"source": "ams:2", "type": "PLA", "color": "#ffffff"},
    {"source": "ams:3", "type": "PETG", "color": "#8a8a8a"},
    {"source": "external", "type": "PETG", "color": "#1f6feb"},
)


def _idle_bambu(ctl: SimControl, **extra: Any) -> None:
    ctl.set_initial(
        state=PrintState.IDLE, raw_state="IDLE", progress_pct=None, remaining_s=None, job_name=None, errors=[],
        firmware="sim-1.0", nozzle_diameter=0.4, nozzle_temp=25.0, nozzle_target=0.0, bed_temp=25.0, bed_target=0.0,
        **extra)


async def _stay(ctl: SimControl) -> None:
    while True:
        await _wait_session(ctl)
        await asyncio.sleep(5)
        # An empty Bambu message does not count as contact: always send a field. A started job finishes after
        # one minute.
        if ctl.current.get("state") == PrintState.PRINTING:
            pct = min(100.0, float(ctl.current.get("progress_pct") or 0.0) + 10.0)
            ctl.push(progress_pct=pct, **({"state": PrintState.FINISHED, "raw_state": "FINISH"} if pct >= 100 else {}))
        else:
            ctl.push(nozzle_temp=round(25.0 + random.uniform(0, 0.4), 1))


async def idle_ams(ctl: SimControl) -> None:
    """Bambu-like, idle, with one AMS: PETG black, ASA red, PLA white, PETG grey and external PETG blue."""
    _idle_bambu(ctl, trays=AMS_TRAYS, ams_units=1,
                filament={"source": "ams:0", "type": "PETG", "color": "#161616"})
    await _stay(ctl)


async def idle_no_ams(ctl: SimControl) -> None:
    """Bambu-like, idle, without AMS: only the external spool with PETG."""
    _idle_bambu(ctl, trays=({"source": "external", "type": "PETG", "color": "#161616"},), ams_units=0,
                filament={"source": "external", "type": "PETG", "color": "#161616"})
    await _stay(ctl)


async def auth_failure(ctl: SimControl) -> None:
    """Wrong access code registered: the printer rejects every login."""
    ctl.reject_auth = True
    while True:
        await asyncio.sleep(3600)


async def partial_data(ctl: SimControl) -> None:
    """The printer reports only the state and one error; the rest stays unknown."""
    ctl.set_initial(
        state=PrintState.PAUSED, raw_state="PAUSE",
        errors=[PrinterError("SIM-0300-0001", "Simulert feil: filament mangler", "warning")],
    )
    while True:
        await _wait_session(ctl)
        await asyncio.sleep(5)
        ctl.push(state=PrintState.PAUSED)


# Start failures (docs/design/start-failure-reason.md): each start gets the next case. The codes are made
# up for the simulator (SIM_…) except Bambu's cancel code, so imported error texts never describe them wrongly.
FAIL_CASES = {
    "bambu": ("runout", "screen_cancel", "plate", "rejected", "no_code"),
    "prusa": ("runout", "screen_cancel", "rejected", "no_code"),
}
FAIL_AFTER_S = 20.0  # printing first, so the start is observed
LATE_CODE_S = 3.0  # the code comes a little after the state, as on the printers
CLEARED_AFTER_S = 60.0  # then the operator clears the printer: idle again


async def _fail(ctl: SimControl, case: str, vendor: str) -> None:
    await asyncio.sleep(FAIL_AFTER_S)
    if ctl.current.get("state") != PrintState.PRINTING:
        return
    if case == "runout" and vendor == "prusa":
        ctl.push(state=PrintState.ATTENTION, raw_state="ATTENTION")
        await asyncio.sleep(LATE_CODE_S)
        ctl.push(errors=[PrinterError("PRUSALINK", "Filament runout (simulated)", "error")])
    elif case == "runout":
        ctl.push(state=PrintState.PAUSED, raw_state="PAUSE")
        await asyncio.sleep(LATE_CODE_S)
        ctl.push(errors=[PrinterError("SIM_RUNOUT", "The filament ran out (simulated)", "error")])
    elif case == "screen_cancel" and vendor == "bambu":
        ctl.push(state=PrintState.FAILED, raw_state="FAILED",
                 errors=[PrinterError("PRINT_ERROR_0300_400C", "The task was cancelled (simulated)", "error")])
    elif case == "screen_cancel":
        ctl.push(state=PrintState.STOPPED, raw_state="STOPPED")
    elif case == "plate":
        ctl.push(state=PrintState.FAILED, raw_state="FAILED")
        await asyncio.sleep(LATE_CODE_S)
        ctl.push(errors=[PrinterError("SIM_PLATE", "No build plate detected (simulated)", "error")])
    else:  # no_code
        ctl.push(state=PrintState.FAILED, raw_state="FAILED")
    await asyncio.sleep(CLEARED_AFTER_S)
    ctl.push(state=PrintState.IDLE, raw_state="IDLE", errors=[], progress_pct=None, job_name=None)


async def start_failures(ctl: SimControl, vendor: str = "bambu") -> None:
    """An idle printer where every start fails in the next way: filament runout, cancelled on the screen,
    missing plate (Bambu), refused at the start, and failed without a code.
    """
    if vendor == "bambu":
        _idle_bambu(ctl)
    else:
        ctl.set_initial(state=PrintState.IDLE, raw_state="IDLE", progress_pct=None, remaining_s=None,
                        job_name=None, errors=[], firmware="sim-6.4.0", nozzle_diameter=0.4)
    cases = itertools.cycle(FAIL_CASES[vendor])
    tasks: Set["asyncio.Task[None]"] = set()

    def on_start(job_name: str) -> Optional[Msg]:
        case = next(cases)
        if case == "rejected":
            return Msg("start.err.rejected_reason", reason="Simulated: the file is for a 0.6 mm nozzle")
        task = asyncio.get_running_loop().create_task(_fail(ctl, case, vendor))
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return None

    ctl.on_start = on_start
    await _stay(ctl)


async def door_ready(ctl: SimControl) -> None:
    """The door as the ready signal (docs/features/door-ready.md): an idle H2S or P2S that reports its door. A
    started job finishes after about a minute. 20 s after the finish the door is opened for 2 s (too short to
    count), then for 8 s (counts as a cleared plate).
    """
    _idle_bambu(ctl, door_open=False)
    while True:
        await _wait_session(ctl)
        await asyncio.sleep(5)
        state = ctl.current.get("state")
        if state == PrintState.PRINTING:
            pct = min(100.0, float(ctl.current.get("progress_pct") or 0.0) + 10.0)
            if pct < 100:
                ctl.push(progress_pct=pct)
                continue
            ctl.push(progress_pct=100.0, state=PrintState.FINISHED, raw_state="FINISH")
            for open_s, closed_s in ((2, 4), (8, 4)):
                await asyncio.sleep(20 if open_s == 2 else closed_s)
                ctl.push(door_open=True)
                await asyncio.sleep(open_s)
                ctl.push(door_open=False)
        else:
            ctl.push(nozzle_temp=round(25.0 + random.uniform(0, 0.4), 1))


SCENARIOS: Dict[str, Callable[[SimControl], Awaitable[None]]] = {
    "printing": printing,
    "idle_with_dropouts": idle_with_dropouts,
    "auth_failure": auth_failure,
    "partial_data": partial_data,
    "idle_ams": idle_ams,
    "idle_no_ams": idle_no_ams,
    "start_failures": start_failures,
    "start_failures_prusa": partial(start_failures, vendor="prusa"),
    "door_ready": door_ready,
}
