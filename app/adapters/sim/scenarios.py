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


TOTAL_S = 45 * 60
PRINT_TRAYS = ({"source": "ams:0", "type": "PLA", "color": "#e5e5e5"}, {"source": "ams:1", "type": "PETG", "color": "#d9822b"},
               {"source": "external", "type": "PETG", "color": "#1f6feb"})
# Spools for a printer with several AMS units (docs/features/multi-filament.md): four per unit, made up.
MULTI_PALETTE = (("PLA", "#e5e5e5"), ("PLA", "#161616"), ("PETG", "#d9822b"), ("PETG", "#1f6feb"),
                 ("ASA", "#f72323"), ("PLA", "#2ea043"), ("PETG", "#8a8a8a"), ("TPU", "#a371f7"))


def multi_ams_trays(units: int) -> tuple:
    """Four slots per AMS unit (sources ams:0 … ams:4n-1, as the Bambu codec numbers them) and the external
    spool. The last slot of the last unit is empty: in the list without a type, so the
    tile draws it as an empty slot (a slot left out of the list is not drawn at all; quality review L1)."""
    trays = [{"source": f"ams:{n}", "type": MULTI_PALETTE[n % len(MULTI_PALETTE)][0],
              "color": MULTI_PALETTE[n % len(MULTI_PALETTE)][1]} for n in range(units * 4 - 1)]
    trays.append({"source": f"ams:{units * 4 - 1}", "type": "", "color": ""})
    return tuple(trays) + ({"source": "external", "type": "PETG", "color": "#1f6feb"},)


def _printing_fields(progress: float, *, ams_units: int = 1, errors: Optional[list] = None) -> Dict[str, Any]:
    trays = PRINT_TRAYS if ams_units == 1 else multi_ams_trays(ams_units)
    return dict(
        state=PrintState.PRINTING, raw_state="RUNNING", progress_pct=progress,
        remaining_s=int(TOTAL_S * (1 - progress / 100)), job_name="petg_testbrikke", errors=list(errors or []),
        firmware="sim-1.0",
        nozzle_temp=250.0, nozzle_target=250.0, bed_temp=70.0, bed_target=70.0, nozzle_diameter=0.4,
        filament={"source": "external", "type": "PETG", "color": "#1f6feb"} if ams_units == 1
        else {"source": "ams:2", "type": trays[2]["type"], "color": trays[2]["color"]},
        wifi_dbm=-58, layer=int(progress * 2.4), layer_total=240, stage=2,
        # K7–K9: fans, AMS with K value, light and speed as on a P1S with AMS
        fans=({"key": "part", "pct": 70}, {"key": "aux", "pct": 0}, {"key": "chamber", "pct": 30}, {"key": "hotend", "pct": 100}),
        trays=trays,
        ams_units=ams_units,
        tray_k={"ams:0": 0.02, "ams:1": 0.035, "external": 0.04},
        lights={"chamber": True}, speed_level=2, speed_pct=100,
    )


async def printing(ctl: SimControl, *, ams_units: int = 1, warning: Optional[PrinterError] = None) -> None:
    """Bambu-like: prints PETG, sends only changed fields. ``ams_units`` above 1 gives several AMS units with
    their spools; ``warning`` is a warning the printer reports the whole time (the same on many printers)."""
    progress = round(random.uniform(0, 95), 1)  # demo fleets must not start in step
    ctl.set_initial(**_printing_fields(progress, ams_units=ams_units, errors=[warning] if warning else []))
    await _print_loop(ctl, progress, phases=[2, 2, 1, 1, 1, 0])


async def _print_loop(ctl: SimControl, progress: float, phases: list) -> None:
    """Prints for TOTAL_S, stands finished for FINISHED_S (the plate is cleared) and begins again."""
    total_s = TOTAL_S
    # K3: each print begins with stages as on Bambu ("stg_cur"): heating the bed, levelling, then 0
    # (printing).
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


async def print_soon(ctl: SimControl) -> None:
    """Idle when the app connects, then a print begins that the app sees begin, so the XL tile has its time line
    ("Started 14:02 · 3 min gone"). Then it prints as ``printing`` does."""
    _idle_bambu(ctl)
    await _idle_for(ctl, random.uniform(*SOON_S))
    ctl.push(**_printing_fields(0.0))
    await _print_loop(ctl, 0.0, phases=[2, 1, 1, 0])


# Prints that end while the app looks, and stay so until someone clears the plate in the app (Status at S to
# XL: the result strip "Finished 14:02 · 4 min", "Stopped 10:40 · 97%", "Failed …" with its reason).
SOON_S = (15.0, 60.0)  # idle before the print begins: the app sees it begin
LAST_S = (120.0, 300.0)  # how long the last part of the print takes
BEAT_S = 2.0  # the polling interval of a Prusa printer
STOP_CODE = PrinterError("PRINT_ERROR_0300_400C", "The task was cancelled (simulated)", "error")  # how Bambu reports a stop
FAIL_ERROR = PrinterError("SIM_NOZZLE", "The nozzle may be clogged (simulated)", "error")
ENDINGS = {
    ("finished", "bambu"): {"state": PrintState.FINISHED, "raw_state": "FINISH", "progress_pct": 100.0},
    ("finished", "prusa"): {"state": PrintState.FINISHED, "raw_state": "FINISHED", "progress_pct": 100.0},
    ("stopped", "bambu"): {"state": PrintState.FAILED, "raw_state": "FAILED", "errors": [STOP_CODE]},
    ("stopped", "prusa"): {"state": PrintState.STOPPED, "raw_state": "STOPPED"},
    ("failed", "bambu"): {"state": PrintState.FAILED, "raw_state": "FAILED", "errors": [FAIL_ERROR]},
    ("failed", "prusa"): {"state": PrintState.FAILED, "raw_state": "ERROR", "errors": [FAIL_ERROR]},
}


async def ends(ctl: SimControl, end: str = "finished", vendor: str = "bambu") -> None:
    """Idle, then the last part of a print the app sees begin, then ``end`` (finished, stopped or failed), which
    stays: the simulated printer is not cleared by itself."""
    _idle_bambu(ctl)
    await _idle_for(ctl, random.uniform(*SOON_S))
    progress = 90.0
    fields = {**_printing_fields(progress), "stage": 0}  # past heating and levelling: printing
    if vendor == "prusa":  # no spools, AMS, light or speed: PrusaLink reports none of them
        for key in ("filament", "trays", "ams_units", "tray_k", "lights", "speed_level", "speed_pct", "stage"):
            fields.pop(key)
    ctl.push(**fields)
    steps = max(1, int(random.uniform(*LAST_S) / BEAT_S))
    for _ in range(steps):
        await _wait_session(ctl)
        await asyncio.sleep(BEAT_S)
        progress = min(99.9, progress + 10.0 / steps)
        if end != "finished" and progress >= 97.0:
            break
        ctl.push(progress_pct=round(progress, 1), remaining_s=int(TOTAL_S * (1 - progress / 100)))
    ctl.push(remaining_s=0, **({"stage": -1} if vendor == "bambu" else {}), **ENDINGS[(end, vendor)])
    await _idle_for(ctl, float("inf"))


async def _idle_for(ctl: SimControl, seconds: float) -> None:
    """Stand as it is for ``seconds`` in session, with a sign of life every BEAT_S: a Prusa printer is out of date
    after 10 s without one, and an empty Bambu message does not count as contact."""
    waited = 0.0
    while waited < seconds:
        await _wait_session(ctl)
        await asyncio.sleep(BEAT_S)
        waited += BEAT_S
        ctl.push(nozzle_temp=round(25.0 + random.uniform(0, 0.4), 1))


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


async def idle_multi_ams(ctl: SimControl, units: int = 2) -> None:
    """Bambu-like, idle, with several AMS units (four spools each, the last slot empty), which accepts jobs."""
    trays = multi_ams_trays(units)
    _idle_bambu(ctl, trays=trays, ams_units=units, filament=dict(trays[0]))
    await _stay(ctl)


async def idle_no_ams(ctl: SimControl) -> None:
    """Bambu-like, idle, without AMS: only the external spool with PETG."""
    _idle_bambu(ctl, trays=({"source": "external", "type": "PETG", "color": "#161616"},), ams_units=0,
                filament={"source": "external", "type": "PETG", "color": "#161616"})
    await _stay(ctl)


# Two extruders (docs/features/two-extruders.md): an idle H2C as the test printer was on 2026-12-11. Right
# (extruder 0) and left (1) hold 0.4 Standard; the rack has a 0.4 Standard and a 0.6 High Flow. The AMS feeds the
# right extruder; external spool 254 feeds the left and 255 the right.
H2C_TRAYS = (
    {"source": "ams:0", "type": "PLA", "color": "#ffffff", "side": "right"},
    {"source": "ams:1", "type": "PLA", "color": "#161616", "side": "right"},
    {"source": "ams:2", "type": "PETG", "color": "#d9822b", "side": "right"},
    {"source": "ams:3", "type": "PLA", "color": "#2ea043", "side": "right"},
    {"source": "external:254", "type": "PLA", "color": "#f0d020", "side": "left"},
    {"source": "external:255", "type": "ASA", "color": "#8a8a8a", "side": "right"},
)
H2C_NOZZLES = (
    {"id": 0, "temp": 25.0, "target": 0.0, "active": False, "diameter": 0.4, "flow": "Standard", "side": "right"},
    {"id": 1, "temp": 25.0, "target": 0.0, "active": True, "diameter": 0.4, "flow": "Standard", "side": "left"},
)
H2C_INVENTORY = (
    {"pos": 0, "diameter": 0.4, "flow": "Standard", "wear": 0.0, "cate": "GFL99", "color": "FFFFFFFF"},
    {"pos": 1, "diameter": 0.4, "flow": "Standard", "wear": 0.0, "cate": "GFL99", "color": "F0D020FF"},
    {"pos": 16, "diameter": 0.4, "flow": "Standard", "wear": 0.0, "cate": "GFL99", "color": "161616FF"},
    {"pos": 18, "diameter": 0.6, "flow": "High Flow", "wear": 0.0, "cate": "GFB98", "color": "8A8A8AFF"},
)


async def idle_h2c(ctl: SimControl) -> None:
    """H2C-like, idle: two extruders, a nozzle rack, one AMS on the right and two external spools."""
    _idle_bambu(ctl, trays=H2C_TRAYS, ams_units=1, nozzles=H2C_NOZZLES, nozzle_inventory=H2C_INVENTORY,
                filament={"source": "external:254", "type": "PLA", "color": "#f0d020"})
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


# One warning on many printers at once (Status: "8 printers: warning …" said once above the racks).
SHARED_WARNING = PrinterError("SIM_0C00_8001", "The camera lens may be dirty (simulated)", "warning")


SCENARIOS: Dict[str, Callable[[SimControl], Awaitable[None]]] = {
    "printing": printing,
    "idle_with_dropouts": idle_with_dropouts,
    "auth_failure": auth_failure,
    "partial_data": partial_data,
    "idle_ams": idle_ams,
    "idle_no_ams": idle_no_ams,
    "idle_h2c": idle_h2c,
    "start_failures": start_failures,
    "start_failures_prusa": partial(start_failures, vendor="prusa"),
    "door_ready": door_ready,
    # Richer demo fleet (1.0.19): what the reviews of the tiles needed to see on screen.
    "printing_ams2": partial(printing, ams_units=2),
    "printing_ams4": partial(printing, ams_units=4),
    "idle_ams2": partial(idle_multi_ams, units=2),
    "printing_shared_warning": partial(printing, warning=SHARED_WARNING),
    "print_soon": print_soon,
    "ends_finished": partial(ends, end="finished"),
    "ends_stopped": partial(ends, end="stopped"),
    "ends_failed": partial(ends, end="failed"),
    "ends_finished_prusa": partial(ends, end="finished", vendor="prusa"),
    "ends_stopped_prusa": partial(ends, end="stopped", vendor="prusa"),
    "ends_failed_prusa": partial(ends, end="failed", vendor="prusa"),
}
