"""Shared, vendor-independent status model.

Rules:
- A field the printer has not reported in the current session is *unknown*.
- A field reported as ``None`` means the printer explicitly says "none" (for example no job).
- On a new session (reconnection) the fields are reset, so that old values do not look fresh.
- Freshness is calculated from a monotonic clock, not the wall clock (the VM may lack NTP).
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional


# How long a connected printer may be silent before the app says so (operator 2026-12-07).
NO_STATUS_AFTER_S = 30.0


class Connection(str, enum.Enum):
    UNKNOWN = "UNKNOWN"  # never attempted
    CONNECTING = "CONNECTING"
    CONNECTED = "CONNECTED"
    DISCONNECTED = "DISCONNECTED"
    AUTH_FAILED = "AUTH_FAILED"
    CERT_MISMATCH = "CERT_MISMATCH"


class PrintState(str, enum.Enum):
    IDLE = "IDLE"
    PREPARING = "PREPARING"
    PRINTING = "PRINTING"
    PAUSED = "PAUSED"
    FINISHED = "FINISHED"
    FAILED = "FAILED"
    STOPPED = "STOPPED"
    ATTENTION = "ATTENTION"
    ERROR = "ERROR"
    BUSY = "BUSY"
    UNKNOWN = "UNKNOWN"


class Freshness(str, enum.Enum):
    FRESH = "FRESH"
    STALE = "STALE"
    NO_DATA = "NO_DATA"


@dataclass(frozen=True)
class PrinterError:
    code: str
    message: Optional[str] = None
    severity: str = "error"  # error | warning | info

    def to_dict(self) -> Dict[str, Any]:
        return {"code": self.code, "message": self.message, "severity": self.severity}


# Fields adapters can report. New fields are added here (and in the view).
STATUS_FIELDS = (
    "state",  # PrintState
    "raw_state",  # str, the printer's own state text
    "progress_pct",  # float 0–100
    "remaining_s",  # int sekunder
    "job_name",  # str
    "job_file",  # str: the file the printer is printing (Bambu "gcode_file"), used for the image of the file (K1)
    "plate",  # int: plate number in a 3mf with several plates (Bambu "plate_idx", 1 and up)
    "errors",  # list[PrinterError]
    "firmware",  # str
    "nozzle_diameter",  # float mm
    "wifi_dbm",  # int, Wi-Fi signal (Bambu "wifi_signal"), R2
    "layer",  # int, current layer (Bambu "layer_num"), R2
    "layer_total",  # int, number of layers (Bambu "total_layer_num"), R2
    "stage",  # int, print stage (Bambu "stg_cur"; -1/0/255 = no stage of its own), K3. Prusa: unknown
    "camera_lan",  # bool: local camera (RTSPS) turned on on the printer; None = unknown (phase 5)
    # Milestone A (verified on P1S and CORE One 2026-11-23):
    "nozzle_temp",  # float °C
    "nozzle_target",  # float °C (0 = off)
    "bed_temp",  # float °C
    "bed_target",  # float °C
    "chamber_temp",  # float °C (only models with a chamber sensor)
    "filament",  # dict {type, color, source} for the active feeder, or None (none active)
    "trays",  # tuple of dict {source, type, color} for all feeders the printer reports
    "ams_units",  # int: number of AMS units (Bambu "ams_exist_bits"), 0 = no AMS (multi-filament, docs/features/multi-filament.md)
    # Models with two nozzles (H2C, H2D): one entry per extruder {id, temp, target, active, diameter, flow,
    # side}. Id 0 is the right (main) extruder and 1 the left (verified on H2C 2026-12-11).
    "nozzles",
    # Two extruders: every nozzle the printer knows, mounted (pos 0/1) and in the H2C's rack (pos 16–21), as
    # {pos, diameter, flow, wear, cate, color} (Bambu device.nozzle.info).
    "nozzle_inventory",
    # Tile proposals K7–K9 (2026-11-26, recordings from P1S, P2S, H2S and CORE One):
    "fans",  # tuple of dict {key, pct} (Bambu, 0–100 in steps of about 7 %) or {key, rpm} (PrusaLink). key: part|aux|chamber|hotend
    "lights",  # dict {"chamber": bool} (Bambu "lights_report"). Unknown when the printer does not report it
    "speed_level",  # int 1–4: silent, standard, sport, ludicrous (Bambu "spd_lvl")
    "speed_pct",  # int: speed in per cent (Bambu "spd_mag", PrusaLink "speed")
    "tray_k",  # dict source → K value (pressure advance) for feeders that report it (Bambu "k")
    # The door (docs/features/door-ready.md): True = open. Only models where it was measured (Bambu "stat" bit
    # 0x00800000 on H2S and P2S, 2026-12-08); unknown elsewhere.
    "door_open",
    # A laser or cutter module is mounted (Bambu device.ext_tool, H2D and X2D): no job is sent or started.
    "tool_mounted",
    # The model the printer names itself (Bambu get_version, the "ota" module's product_name), as one of our model
    # names; only set when we know the name. Compared with the registered model (feedback 2026-12-11).
    "reported_model",
)


class _Unset:
    def __repr__(self) -> str:  # pragma: no cover
        return "UNSET"


UNSET = _Unset()  # in a delta: "the field is now unknown" (removed from the snapshot)


class StatusDelta:
    """Partial status update. Missing keys are not changed; ``UNSET`` makes the field unknown."""

    __slots__ = ("values",)

    def __init__(self, **values: Any) -> None:
        unknown = set(values) - set(STATUS_FIELDS)
        if unknown:
            raise ValueError(f"Ukjente statusfelt: {sorted(unknown)}")
        if "state" in values and values["state"] is not None and values["state"] is not UNSET:
            values["state"] = PrintState(values["state"])
        if "errors" in values and values["errors"] is not None and values["errors"] is not UNSET:
            values["errors"] = tuple(values["errors"])
        self.values: Mapping[str, Any] = values

    def __repr__(self) -> str:  # pragma: no cover
        return f"StatusDelta({dict(self.values)!r})"


@dataclass
class FieldValue:
    value: Any
    received_mono: float


@dataclass
class PrinterSnapshot:
    printer_id: str
    connection: Connection = Connection.UNKNOWN
    connection_detail: Optional[str] = None
    session: int = 0
    last_contact_mono: Optional[float] = None
    last_contact_wall: Optional[datetime] = None
    # The last contact before this run of the app (stored in the database). Only for display: freshness and
    # every rule look at the contact in this run alone.
    seen_before: Optional[datetime] = None
    fields: Dict[str, FieldValue] = field(default_factory=dict)
    # Increases for each received status message with fields (not for pure signs of life). Used to decide
    # whether status was received *after* an event, regardless of the clock resolution.
    updates: int = 0
    # The same, counted from the start of this connection, and when the connection started. A printer can
    # accept the login and answer the keep-alive without ever sending status (a Bambu printer registered
    # with a wrong serial number: the app then listens on an address nothing is sent to).
    session_updates: int = 0
    session_mono: Optional[float] = None

    def start_session(self, now_mono: float, now_wall: datetime) -> None:
        self.session += 1
        self.fields = {}
        self.connection = Connection.CONNECTED
        self.connection_detail = None
        self.session_updates = 0
        self.session_mono = now_mono
        self.touch(now_mono, now_wall)

    def touch(self, now_mono: float, now_wall: datetime) -> None:
        self.last_contact_mono = now_mono
        self.last_contact_wall = now_wall

    def apply(self, delta: StatusDelta, now_mono: float, now_wall: datetime) -> None:
        for key, value in delta.values.items():
            if value is UNSET:
                self.fields.pop(key, None)
            else:
                self.fields[key] = FieldValue(value, now_mono)
        self.updates += 1
        self.session_updates += 1
        self.touch(now_mono, now_wall)

    def set_connection(self, connection: Connection, detail: Optional[str] = None) -> None:
        self.connection = connection
        self.connection_detail = detail

    def freshness(self, now_mono: float, stale_after_s: float) -> Freshness:
        if self.last_contact_mono is None:
            return Freshness.NO_DATA
        if self.connection != Connection.CONNECTED:
            return Freshness.STALE
        if self.session_mono is not None and not self.session_updates:
            return Freshness.NO_DATA  # connected, but no status in this connection: a keep-alive is not status
        if now_mono - self.last_contact_mono > stale_after_s:
            return Freshness.STALE
        return Freshness.FRESH

    def no_status(self, now_mono: float, after_s: float = NO_STATUS_AFTER_S) -> bool:
        """Connected for a while without a single status message: something a person must look at."""
        return (self.connection == Connection.CONNECTED and self.session_mono is not None
                and not self.session_updates and now_mono - self.session_mono > after_s)

    def get(self, key: str) -> "Reported":
        fv = self.fields.get(key)
        if fv is None:
            return Reported(known=False)
        return Reported(known=True, value=fv.value)


@dataclass(frozen=True)
class Reported:
    known: bool
    value: Any = None

    def to_dict(self) -> Dict[str, Any]:
        value = self.value
        if isinstance(value, enum.Enum):
            value = value.value
        elif isinstance(value, tuple):
            value = [v.to_dict() if isinstance(v, PrinterError) else v for v in value]
        return {"known": self.known, "value": value}


def errors_list(rep: Reported) -> List[PrinterError]:
    return list(rep.value or ()) if rep.known else []
