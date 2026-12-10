"""Allowlist of fields. Only what is listed here gets out of the MCP process.

Address, serial number, access code, camera address and connection details are not listed here and are never
let through. Missing data is shown as ``"unknown"``.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

UNKNOWN = "unknown"

# Card fields from /api/printers shown in the overview.
SUMMARY_KEYS = (
    "id", "name", "short", "vendor", "model", "simulated", "read_only", "state_code", "conn", "fresh", "stale",
    "start_uncertain", "attention", "attention_text", "progress_value", "eta_ts", "remaining_known", "age_s",
    "maintenance", "job_id", "queue_text", "hold_text", "next_text",
)
# I tillegg i detaljvisningen.
DETAIL_KEYS = SUMMARY_KEYS + ("rack", "pos", "no_job", "cls", "camera", "speed", "hours", "since_ts")
# Display texts (d) that are safe.
# Since 1.0.16 the tile's "d" has no nozzle_temp, bed_temp, errors or class_label: the temperatures are made below
# from the tile's "temps", the errors are in "errors", and the state is "state".
DISPLAY_KEYS = (
    "state", "stage", "progress", "remaining", "job", "job_full", "nozzle", "firmware", "wifi", "layers",
    "chamber", "filament", "connection", "connection_detail", "freshness", "ams",
)
# Raw data from the printer (fields). camera_lan and similar are deliberately not listed here.
FIELD_KEYS = (
    "state", "raw_state", "progress_pct", "remaining_s", "job_name", "job_file", "plate", "errors", "firmware",
    "nozzle_diameter", "wifi_dbm", "layer", "layer_total", "stage", "nozzle_temp", "nozzle_target", "bed_temp",
    "bed_target", "chamber_temp", "filament", "trays", "ams_units", "nozzles", "fans", "speed_level", "speed_pct",
)
ERROR_KEYS = ("code", "text", "severity", "level", "url")
JOB_KEYS = ("id", "state", "state_label", "detail", "updated_at")
ACTIVITY_KEYS = ("seq", "level", "text", "batch", "href")
BATCH_KEYS = ("id", "file", "total", "started", "stopped", "done", "title", "status")
REQUEST_KEYS = ("id", "file_id", "copies", "done", "live", "owed", "status")


def pick(d: Dict[str, Any], keys) -> Dict[str, Any]:
    return {k: d[k] for k in keys if k in d}


def clock(ts: Any) -> Any:
    """Timestamp as local time with the 24-hour clock, otherwise unknown."""
    if not isinstance(ts, (int, float)):
        return UNKNOWN if ts is None else ts
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def _errors(errs: Any) -> List[Dict[str, Any]]:
    return [pick(e, ERROR_KEYS) for e in errs or [] if isinstance(e, dict)]


def _fields(fields: Any) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k in FIELD_KEYS:
        f = (fields or {}).get(k)
        if isinstance(f, dict) and f.get("known"):
            out[k] = f.get("value")
        else:
            out[k] = UNKNOWN
    return out


def printer_summary(p: Dict[str, Any]) -> Dict[str, Any]:
    out = pick(p, SUMMARY_KEYS)
    if out.get("progress_value") is None:
        out["progress_value"] = UNKNOWN
    out["eta"] = clock(out.pop("eta_ts", None))
    out["errors"] = _errors(p.get("errors"))
    return out


def printer_detail(p: Dict[str, Any]) -> Dict[str, Any]:
    out = pick(p, DETAIL_KEYS)
    if out.get("progress_value") is None:
        out["progress_value"] = UNKNOWN
    out["eta"] = clock(out.pop("eta_ts", None))
    if "since_ts" in out:
        out["since"] = clock(out.pop("since_ts"))
    out["errors"] = _errors(p.get("errors"))
    out["display"] = pick(p.get("d") or {}, DISPLAY_KEYS)
    temps_ = [{"label": str(x.get("label", "")), "value": str(x.get("value", UNKNOWN))}
              for x in (p.get("temps") or []) if isinstance(x, dict)]
    if temps_:
        out["display"]["temperatures"] = temps_  # "Nozzle: 215 °C → 220 °C", as on the printer's panel
    out["fields"] = _fields(p.get("fields"))
    out["connection"] = p.get("connection", UNKNOWN)
    out["freshness"] = p.get("freshness", UNKNOWN)
    return out


def temps(series: Dict[str, Any]) -> Dict[str, Any]:
    pts = []
    for row in series.get("points") or []:
        if not isinstance(row, (list, tuple)) or not row:
            continue
        vals = list(row[1:4]) + [None] * (3 - len(row[1:4]))
        pts.append({"at": clock(row[0]), **{k: (UNKNOWN if v is None else v)
                                            for k, v in zip(("nozzle", "bed", "chamber"), vals)}})
    return {"interval_s": series.get("interval_s"), "points": pts}


def job(j: Dict[str, Any]) -> Dict[str, Any]:
    out = pick(j, JOB_KEYS)
    for k in JOB_KEYS:
        if out.get(k) in (None, ""):
            out[k] = UNKNOWN
    return out


def activity(a: Dict[str, Any]) -> Dict[str, Any]:
    return {"seq": a.get("seq"), "events": [pick(e, ACTIVITY_KEYS) for e in a.get("events") or []],
            "batches": [pick(b, BATCH_KEYS) for b in a.get("batches") or [] if isinstance(b, dict)]}


def requests(rs: Any) -> List[Dict[str, Any]]:
    out = []
    for r in rs or []:
        item = pick(r, REQUEST_KEYS)
        if item.get("status") is None:
            item["status"] = UNKNOWN
        out.append(item)
    return out


def find(printers: Any, pid: str) -> Optional[Dict[str, Any]]:
    return next((p for p in printers or [] if isinstance(p, dict) and p.get("id") == pid), None)
