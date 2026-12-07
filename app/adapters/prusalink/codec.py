"""Interpretation of PrusaLink answers into the shared status.

Source: PrusaLink OpenAPI (prusa3d/Prusa-Link-Web, spec/openapi.yaml, version 1.0.0-draft). The specification
is a draft; deviations on a physical CORE One are recorded in docs/compat-matrix.md.

- ``/api/v1/status``: ``printer.state`` (required), optional ``job`` with ``progress`` (per cent)
  and ``time_remaining`` (seconds).
- Each reading is a whole snapshot: fields that are missing are set to unknown.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from app.domain.status import UNSET, PrinterError, PrintState, StatusDelta

PRINTER_STATE = {
    "IDLE": PrintState.IDLE,
    "READY": PrintState.IDLE,  # ready and confirmed; the raw state is kept
    "BUSY": PrintState.BUSY,
    "PRINTING": PrintState.PRINTING,
    "PAUSED": PrintState.PAUSED,
    "FINISHED": PrintState.FINISHED,
    "STOPPED": PrintState.STOPPED,
    "ERROR": PrintState.ERROR,
    "ATTENTION": PrintState.ATTENTION,
}


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


def parse_status(status: Any, job_name: Any = UNSET) -> StatusDelta:
    if not isinstance(status, dict) or not isinstance(status.get("printer"), dict):
        raise ValueError("Missing printer object")
    printer = status["printer"]
    fields: Dict[str, Any] = {}

    raw = printer.get("state")
    raw_s = str(raw) if raw is not None else ""
    fields["state"] = PRINTER_STATE.get(raw_s.upper(), PrintState.UNKNOWN) if raw_s else UNSET
    fields["raw_state"] = raw_s or UNSET

    job = status.get("job")
    if isinstance(job, dict):
        pct = _num(job.get("progress"))
        fields["progress_pct"] = pct if pct is not None and 0 <= pct <= 100 else UNSET
        rem = _num(job.get("time_remaining"))
        fields["remaining_s"] = int(rem) if rem is not None and rem >= 0 else UNSET
        fields["job_name"] = job_name
    else:
        fields["progress_pct"] = None
        fields["remaining_s"] = None
        fields["job_name"] = None

    for src, dst in (("temp_nozzle", "nozzle_temp"), ("target_nozzle", "nozzle_target"),
                     ("temp_bed", "bed_temp"), ("target_bed", "bed_target")):
        v = _num(printer.get(src))
        if v is not None:
            fields[dst] = v

    # K7: the fans in revolutions per minute (CORE One 2026-11-26: "fan_hotend", "fan_print"). Speed in per
    # cent.
    fans = []
    for src, key in (("fan_print", "part"), ("fan_hotend", "hotend")):
        v = _num(printer.get(src))
        if v is not None and v >= 0:
            fans.append({"key": key, "rpm": int(v)})
    fields["fans"] = tuple(fans) if fans else UNSET
    spd = _num(printer.get("speed"))
    fields["speed_pct"] = int(spd) if spd is not None and 0 < spd <= 1000 else UNSET

    # status_printer is optional. If it is missing, the error list is unknown, not empty (finding 43).
    sp = printer.get("status_printer")
    if isinstance(sp, dict) and sp.get("ok") is False:
        fields["errors"] = [PrinterError("PRUSALINK", str(sp.get("message") or "") or None, "error")]
    elif isinstance(sp, dict) and sp.get("ok") is True:
        fields["errors"] = []
    return StatusDelta(**fields)


def job_id(status: Any) -> Optional[int]:
    job = status.get("job") if isinstance(status, dict) else None
    if isinstance(job, dict) and isinstance(job.get("id"), int):
        return job["id"]
    return None


def job_display_name(job: Any) -> Optional[str]:
    if not isinstance(job, dict) or not isinstance(job.get("file"), dict):
        return None
    f = job["file"]
    name = f.get("display_name") or f.get("name")
    return str(name) if name else None
