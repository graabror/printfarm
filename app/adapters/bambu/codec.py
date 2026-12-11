"""Interpretation of Bambu LAN messages into the shared status.

Source: the community documentation (Bambuddy v1.3.2 as a behaviour reference, no code copied). Bambu has not
published an official specification. Assumptions marked VERIFY must be confirmed on a physical printer and
recorded in docs/compat-matrix.md.

- The P1 series sends *partial* messages: only changed fields. An absent field = unchanged.
- ``mc_remaining_time`` is assumed to be minutes (VERIFY).
- Answers/echoes to commands (``command`` != ``push_status``) are not status.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from app.models import PROFILES
from app.domain.status import PrinterError, PrintState, StatusDelta

log = logging.getLogger("printfarm.bambu")

GCODE_STATE = {
    "IDLE": PrintState.IDLE,
    "PREPARE": PrintState.PREPARING,
    "SLICING": PrintState.PREPARING,
    "RUNNING": PrintState.PRINTING,
    "PAUSE": PrintState.PAUSED,
    "FINISH": PrintState.FINISHED,
    "FAILED": PrintState.FAILED,
}

HMS_SEVERITY = {1: "error", 2: "warning", 3: "info"}

REMAINING_TIME_UNIT_S = 60  # VERIFY: minutes on P1S


def _int(v: Any) -> Optional[int]:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, str):
        s = v.strip()
        try:
            return int(s, 16) if s.lower().startswith("0x") else int(s)
        except ValueError:
            return None
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return None


def _float(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    try:
        f = float(v)
    except ValueError:
        return None
    return f if f == f and abs(f) < 1000 else None


def _hms_entry(e: Any) -> Optional[PrinterError]:
    if not isinstance(e, dict):
        return None
    attr, code = _int(e.get("attr")), _int(e.get("code"))
    if attr is None or code is None:
        return None
    label = f"HMS_{attr >> 16:04X}_{attr & 0xFFFF:04X}_{code >> 16:04X}_{code & 0xFFFF:04X}"
    return PrinterError(label, None, HMS_SEVERITY.get(code >> 16, "warning"))


# The door (docs/features/door-ready.md): measured read-only on 2026-12-08. H2S (idle) and P2S (printing), both
# firmware 01.03.00.00, set this bit in "stat" (a hex string) while the door is open; "home_flag" did not change.
# Other models are not read: a model joins this set only after the same measurement.
DOOR_MODELS = frozenset({"H2S", "P2S"})
DOOR_BIT = 0x00800000


def door_open(stat: Any) -> Optional[bool]:
    """The door from Bambu's "stat" field, or None when the value cannot be read."""
    if isinstance(stat, bool) or stat is None:
        return None
    try:
        n = int(stat, 16) if isinstance(stat, str) else int(stat)
    except (TypeError, ValueError):
        return None
    return bool(n & DOOR_BIT) if n >= 0 else None


# P1S reports chamber_temper = 5 without a chamber sensor (verified 2026-11-23). Only these have a real value.
MODELS_WITH_CHAMBER_SENSOR = {p.model for p in PROFILES if p.vendor == "bambu" and p.chamber_sensor}
MODELS_WITH_TWO_NOZZLES = {p.model for p in PROFILES if p.vendor == "bambu" and p.nozzles > 1}


def _color(v: Any) -> Optional[str]:
    """"RRGGBBAA" from the printer → "#rrggbb". Unknown or empty → None."""
    if isinstance(v, str) and len(v) in (6, 8):
        try:
            int(v[:6], 16)
        except ValueError:
            return None
        if len(v) == 8 and v[6:].upper() == "00":
            return None  # fully transparent = empty slot (H2S sends 00000000 without a spool)
        return "#" + v[:6].lower()
    return None


# K7: fans in the MQTT status (OpenBambuAPI): part cooling, auxiliary (side fan), chamber and hotend.
FAN_FIELDS = (("cooling_fan_speed", "part"), ("big_fan1_speed", "aux"), ("big_fan2_speed", "chamber"),
              ("heatbreak_fan_speed", "hotend"))
SPEED_LEVELS = (1, 2, 3, 4)


class BambuStatusParser:
    """One instance per session. Keeps the error sources and feeders that can come in separate messages."""

    def __init__(self, model: str = "") -> None:
        self._hms: List[PrinterError] = []
        self._print_error: Optional[PrinterError] = None
        self._errors_known = False
        self._has_chamber = model in MODELS_WITH_CHAMBER_SENSOR
        self._multi_ext = model in MODELS_WITH_TWO_NOZZLES
        self._door = model in DOOR_MODELS
        self._trays: Dict[str, Dict[str, Any]] = {}  # kilde → {type, color}
        self._tray_now: Optional[str] = None
        self._ams_units: Optional[int] = None  # multi-filament: number of AMS units, None = not reported
        self._active_src: Optional[str] = None  # from device.extruder (newer models), takes precedence over tray_now
        self._active_known = False
        self._fans: Dict[str, int] = {}  # K7: vifte → prosent
        self._tray_k: Dict[str, float] = {}  # K8: kilde → K-verdi
        # L2: nozzle id → diameter, from device.nozzle (H2C recording). Read only through extruder.info[].hnow, so
        # the nozzles in an H2C's rack (id 16 and up) are stored but never shown
        self._noz_dia: Dict[int, float] = {}

    def parse(self, msg: Any) -> Optional[StatusDelta]:
        """Returns a delta, or ``None`` for messages without status (echoes, unknown)."""
        if not isinstance(msg, dict):
            return None
        if isinstance(msg.get("info"), dict):
            return self._parse_info(msg["info"])
        p = msg.get("print")
        if not isinstance(p, dict):
            return None
        if p.get("command") not in (None, "push_status"):
            return None
        fields: Dict[str, Any] = {}

        if "gcode_state" in p:
            raw = p["gcode_state"]
            raw_s = str(raw) if raw is not None else ""
            fields["state"] = GCODE_STATE.get(raw_s.upper(), PrintState.UNKNOWN)
            fields["raw_state"] = raw_s or None

        if "mc_percent" in p:
            pct = _int(p["mc_percent"])
            if pct is not None and 0 <= pct <= 100:
                fields["progress_pct"] = float(pct)
            else:
                log.debug("Invalid mc_percent ignored")

        if "mc_remaining_time" in p:
            rem = _int(p["mc_remaining_time"])
            if rem is not None and rem >= 0:
                fields["remaining_s"] = rem * REMAINING_TIME_UNIT_S

        if "subtask_name" in p:
            name = p["subtask_name"]
            fields["job_name"] = str(name) if name else None

        if "gcode_file" in p:
            gf = p["gcode_file"]
            fields["job_file"] = str(gf) if gf else None

        if "plate_idx" in p:
            pi = _int(p["plate_idx"])
            fields["plate"] = pi if pi is not None and pi >= 1 else None

        if "nozzle_diameter" in p:
            try:
                fields["nozzle_diameter"] = float(p["nozzle_diameter"])
            except (TypeError, ValueError):
                pass

        for src, dst in (("nozzle_temper", "nozzle_temp"), ("nozzle_target_temper", "nozzle_target"),
                         ("bed_temper", "bed_temp"), ("bed_target_temper", "bed_target")):
            if src in p:
                v = _float(p[src])
                if v is not None:
                    fields[dst] = v
        if self._has_chamber and "chamber_temper" in p:
            v = _float(p["chamber_temper"])
            if v is not None:
                fields["chamber_temp"] = v
        if "wifi_signal" in p:  # for example "-62dBm"
            m = re.match(r"\s*(-?\d+)", str(p["wifi_signal"] or ""))
            fields["wifi_dbm"] = int(m.group(1)) if m else None
        if self._door and "stat" in p:
            fields["door_open"] = door_open(p["stat"])
        if "stg_cur" in p:  # K3: utskriftsfase. Tallet tolkes i visningen (app/web/tiles.py STAGES)
            fields["stage"] = _int(p["stg_cur"])
        for src, dst in (("layer_num", "layer"), ("total_layer_num", "layer_total")):
            if src in p:
                v = _int(p[src])
                fields[dst] = v if v is not None and v >= 0 else None
        cam = p.get("ipcam")
        if isinstance(cam, dict) and "rtsp_url" in cam:
            url = str(cam.get("rtsp_url") or "")
            fields["camera_lan"] = True if url.startswith("rtsp") else False if url == "disable" else None
        dev = p.get("device")
        if isinstance(dev, dict):
            fields.update(self._parse_device(dev))

        fields.update(self._parse_trays(p))
        fields.update(self._parse_k(p))
        fields.update(self._parse_fans(p))
        lights = p.get("lights_report")
        if isinstance(lights, list):  # K9: the chamber light ("chamber_light", H2S also has "chamber_light2")
            modes = [str(x.get("mode")) for x in lights if isinstance(x, dict) and str(x.get("node", "")).startswith("chamber_light")]
            if modes:
                fields["lights"] = {"chamber": any(m == "on" for m in modes)}
        if "spd_lvl" in p:  # K9: 1 stille, 2 standard, 3 sport, 4 ludicrous
            lvl = _int(p["spd_lvl"])
            fields["speed_level"] = lvl if lvl in SPEED_LEVELS else None
        if "spd_mag" in p:
            mag = _int(p["spd_mag"])
            fields["speed_pct"] = mag if mag is not None and 0 < mag <= 1000 else None

        errors_changed = False
        if "hms" in p and isinstance(p["hms"], list):
            self._hms = [e for e in (_hms_entry(x) for x in p["hms"]) if e]
            errors_changed = True
        if "print_error" in p:
            code = _int(p["print_error"])
            if code is not None:
                self._print_error = (
                    PrinterError(f"PRINT_ERROR_{code >> 16:04X}_{code & 0xFFFF:04X}", None, "error")
                    if code else None
                )
                errors_changed = True
        if errors_changed:
            self._errors_known = True
            fields["errors"] = ([self._print_error] if self._print_error else []) + self._hms

        return StatusDelta(**fields)

    def _parse_trays(self, p: Dict[str, Any]) -> Dict[str, Any]:
        """Feeders (AMS and external spool) and which one is active. Partial messages are merged."""
        changed = False
        ams = p.get("ams")
        if isinstance(ams, dict):
            for unit in ams.get("ams") or []:
                if not isinstance(unit, dict):
                    continue
                uid = _int(unit.get("id"))
                for tray in unit.get("tray") or []:
                    tid = _int(tray.get("id")) if isinstance(tray, dict) else None
                    if uid is None or tid is None:
                        continue
                    src = f"ams:{uid * 4 + tid}"
                    cur = self._trays.setdefault(src, {"type": None, "color": None})
                    if "tray_type" in tray:
                        cur["type"] = (str(tray["tray_type"]).upper() or None) if tray["tray_type"] else None
                    if "tray_color" in tray:
                        cur["color"] = _color(tray["tray_color"])
                    changed = True
            if "tray_now" in ams:
                self._tray_now = str(ams["tray_now"])
                changed = True
            if "ams_exist_bits" in ams:
                # Bit mask in hexadecimal text, one bit per AMS unit (recordings: H2C "1", P2S and H2S "0")
                try:
                    self._ams_units = bin(int(str(ams["ams_exist_bits"]), 16)).count("1")
                except ValueError:
                    self._ams_units = None
                changed = True
        for slot in p.get("vir_slot") or []:
            # Newer models (P2S, H2S, H2C): the external spool as a list with id 254/255 (recordings
            # 2026-11-23)
            if not isinstance(slot, dict) or _int(slot.get("id")) is None:
                continue
            cur = self._trays.setdefault(self._vir_source(_int(slot.get("id"))), {"type": None, "color": None})
            if "tray_type" in slot:
                cur["type"] = (str(slot["tray_type"]).upper() or None) if slot["tray_type"] else None
            if "tray_color" in slot:
                cur["color"] = _color(slot["tray_color"])
            changed = True
        vt = p.get("vt_tray")
        if isinstance(vt, dict):
            cur = self._trays.setdefault("external", {"type": None, "color": None})
            if "tray_type" in vt:
                cur["type"] = (str(vt["tray_type"]).upper() or None) if vt["tray_type"] else None
            if "tray_color" in vt:
                cur["color"] = _color(vt["tray_color"])
            changed = True
        if not changed and not self._active_known:
            return {}
        out: Dict[str, Any] = {
            # Every AMS slot the printer reported, an empty one too (type None: the tile draws "–"), so a unit with
            # one free slot shows four places, not three (quality review 2026-12-11). The external spool only when
            # something is on it.
            "trays": tuple({"source": s, **v} for s, v in sorted(self._trays.items())
                           if s.startswith("ams:") or v["type"] or v["color"]),
        }
        if self._ams_units is not None:
            out["ams_units"] = self._ams_units
        now = self._tray_now
        if self._active_known:
            src = self._active_src
            cur = self._trays.get(src) if src else None
            out["filament"] = {"source": src, **cur} if cur and (cur["type"] or cur["color"]) else None
        elif now is not None:
            src = "external" if now == "254" else None if now == "255" else f"ams:{_int(now)}" if _int(now) is not None else None
            cur = self._trays.get(src) if src else None
            out["filament"] = {"source": src, **cur} if cur and (cur["type"] or cur["color"]) else None
        return out

    def _parse_fans(self, p: Dict[str, Any]) -> Dict[str, Any]:
        """K7: the fans are reported as text 0–15 (OpenBambuAPI). Shown in per cent, rounded to whole tens."""
        changed = False
        for src, key in FAN_FIELDS:
            if src in p:
                v = _int(p[src])
                if v is not None and 0 <= v <= 15:
                    self._fans[key] = int(round(v * 100 / 15 / 10.0) * 10)
                else:
                    self._fans.pop(key, None)
                changed = True
        if not changed:
            return {}
        return {"fans": tuple({"key": k, "pct": self._fans[k]} for _, k in FAN_FIELDS if k in self._fans)}

    def _parse_k(self, p: Dict[str, Any]) -> Dict[str, Any]:
        """K8: the K value (pressure advance) per feeder, from the AMS slots and the external spool."""
        changed = False

        def take(src: str, tray: Dict[str, Any]) -> None:
            nonlocal changed
            if "k" in tray:
                k = _float(tray["k"])
                if k is not None and 0 < k < 2:
                    self._tray_k[src] = round(k, 3)
                else:
                    self._tray_k.pop(src, None)
                changed = True
        ams = p.get("ams")
        if isinstance(ams, dict):
            for unit in ams.get("ams") or []:
                uid = _int(unit.get("id")) if isinstance(unit, dict) else None
                for tray in (unit.get("tray") or []) if uid is not None else []:
                    tid = _int(tray.get("id")) if isinstance(tray, dict) else None
                    if tid is not None:
                        take(f"ams:{uid * 4 + tid}", tray)
        for slot in p.get("vir_slot") or []:
            if isinstance(slot, dict) and _int(slot.get("id")) is not None:
                take(self._vir_source(_int(slot.get("id"))), slot)
        if isinstance(p.get("vt_tray"), dict):
            take("external", p["vt_tray"])
        return {"tray_k": dict(self._tray_k)} if changed else {}

    def _vir_source(self, vid: int) -> str:
        """External spool: "external" when there is only one, otherwise "external:<id>" (H2C has 254 and 255).
        """
        if not self._multi_ext and vid in (254, 255):
            return "external"
        return f"external:{vid}"

    def _parse_device(self, dev: Dict[str, Any]) -> Dict[str, Any]:
        """The ``device`` block in newer models. Temperatures are packed as (target << 16) | actual.

        The interpretation is derived from recordings 2026-11-23 (P2S, H2S, H2C) where the same values also
        appear unencoded (``bed_temper``, ``nozzle_temper``). Active feeder: ``snow`` = (unit << 8) | slot,
        0xFFFF = none; unit 254/255 is the external spool. Active extruder: bits 4–7 of ``extruder.state``.
        Must be confirmed against the screen.
        """
        out: Dict[str, Any] = {}
        # L2 (review 2026-12-09): the diameter of each nozzle. device.nozzle.info lists the nozzles the printer
        # knows (on H2C also those in its nozzle rack, id 16 and up); extruder.info[].hnow names the one each
        # extruder holds (H2C recording 2026-11-23: hnow 0 and 1 → ids 0 and 1). Unconfirmed on a printer.
        noz = dev.get("nozzle")
        if isinstance(noz, dict) and isinstance(noz.get("info"), list):
            for e in noz["info"]:
                nid = _int(e.get("id")) if isinstance(e, dict) else None
                dia = _float(e.get("diameter")) if isinstance(e, dict) else None
                if nid is not None and dia is not None and dia > 0:
                    self._noz_dia[nid] = dia
        ctc = dev.get("ctc")
        if self._has_chamber and isinstance(ctc, dict) and isinstance(ctc.get("info"), dict):
            raw = _int(ctc["info"].get("temp"))
            if raw is not None and raw >= 0:
                out["chamber_temp"] = float(raw & 0xFFFF)
        ext = dev.get("extruder")
        if isinstance(ext, dict) and isinstance(ext.get("info"), list):
            state = _int(ext.get("state"))
            active = (state >> 4) & 0xF if state is not None and self._multi_ext else 0
            if self._multi_ext:
                # Temperature per nozzle, packed as (target << 16) | actual (H2C recording 2026-11-23: 72/25
                # and 260/260).
                nozzles = []
                for e in ext["info"]:
                    raw, nid = (_int(e.get("temp")), _int(e.get("id"))) if isinstance(e, dict) else (None, None)
                    if raw is None or nid is None or raw < 0:
                        continue
                    n = {"id": nid, "temp": float(raw & 0xFFFF), "target": float(raw >> 16), "active": nid == active}
                    held = _int(e.get("hnow"))
                    if held is not None and held in self._noz_dia:
                        n["diameter"] = self._noz_dia[held]
                    nozzles.append(n)
                if nozzles:
                    out["nozzles"] = tuple(sorted(nozzles, key=lambda n: n["id"]))
            for e in ext["info"]:
                if isinstance(e, dict) and _int(e.get("id")) == active and "snow" in e:
                    snow = _int(e.get("snow"))
                    self._active_known = snow is not None
                    self._active_src = self._source_from_snow(snow) if snow is not None else None
        return out

    def _source_from_snow(self, snow: int) -> Optional[str]:
        if snow == 0xFFFF:
            return None
        unit, slot = snow >> 8, snow & 0xFF
        if unit in (254, 255):
            return self._vir_source(unit)
        if unit < 16 and slot < 4:
            return f"ams:{unit * 4 + slot}"
        return None  # for example AMS HT (unit 128+): not mapped yet

    @staticmethod
    def _parse_info(info: Dict[str, Any]) -> Optional[StatusDelta]:
        if info.get("command") != "get_version":
            return None
        modules = info.get("module")
        if not isinstance(modules, list):
            return None
        for m in modules:
            if isinstance(m, dict) and m.get("name") == "ota" and m.get("sw_ver"):
                return StatusDelta(firmware=str(m["sw_ver"]))
        return None


def pushall(seq: int) -> Dict[str, Any]:
    return {"pushing": {"sequence_id": str(seq), "command": "pushall", "version": 1, "push_target": 1}}


def get_version(seq: int) -> Dict[str, Any]:
    return {"info": {"sequence_id": str(seq), "command": "get_version"}}


# --- start command (milestone 3) ---------------------------------------------
# Source: OpenBambuAPI mqtt.md (GFDL documentation, only field names used). VERIFY on P1S:
# - The URL form for a file on the SD card (the documentation shows both file:///… and ftp:///…).
# - ams_mapping for one filament (a list of slot numbers, indexed by the filament in the file).
SDCARD_URL_TEMPLATE = "file:///sdcard/{name}"


def feeder_mapping(feeder: str) -> Dict[str, Any]:
    """``external`` → ekstern spole; ``ams:N`` → AMS-spor N (0-basert, AMS 1 = 0–3)."""
    if feeder == "external":
        return {"use_ams": False, "ams_mapping": []}
    if feeder.startswith("ams:") and feeder[4:].isdigit() and 0 <= int(feeder[4:]) <= 15:
        return {"use_ams": True, "ams_mapping": [int(feeder[4:])]}
    raise ValueError("Unknown feeder setup")


def slots_mapping(slots: Any, model: str = "") -> Dict[str, Any]:
    """Multi-filament: one slot per filament in the file (app/domain/slots.py). VERIFY on a test printer
    (docs/features/multi-filament.md). H2S also gets ``ams_mapping2`` (F4).
    """
    from app.domain.slots import MAPPING2_MODELS, ams_mapping, ams_mapping2
    use_ams, mapping = ams_mapping(slots)
    out: Dict[str, Any] = {"use_ams": use_ams, "ams_mapping": mapping}
    if model in MAPPING2_MODELS:
        out["ams_mapping2"] = ams_mapping2(slots)
    return out


def project_file(seq: str, *, name: str, subtask_name: str, plate_param: str, md5: str, feeder: str,
                 url_template: str = SDCARD_URL_TEMPLATE, slots: Any = None, model: str = "",
                 timelapse: bool = False) -> Dict[str, Any]:
    return {"print": {
        "sequence_id": seq,
        "command": "project_file",
        "param": plate_param,
        "url": url_template.format(name=name),
        "subtask_name": subtask_name,
        "md5": md5,
        "project_id": "0", "profile_id": "0", "task_id": "0", "subtask_id": "0",
        "bed_type": "auto",
        "timelapse": bool(timelapse),
        "bed_levelling": True,
        "flow_cali": False,
        "vibration_cali": False,
        "layer_inspect": False,
        **(slots_mapping(slots, model) if slots else feeder_mapping(feeder)),
    }}


def print_control(seq: str, action: str) -> Dict[str, Any]:
    """Pause, resume or cancel (OpenBambuAPI mqtt.md: print.pause / print.resume / print.stop, empty param).
    """
    if action not in ("pause", "resume", "stop"):
        raise ValueError("Unknown control command")
    return {"print": {"sequence_id": seq, "command": action, "param": ""}}


def light_control(seq: str, on: bool, nodes: Tuple[str, ...] = ("chamber_light",)) -> List[Dict[str, Any]]:
    """K9: the chamber light off or on (OpenBambuAPI mqtt.md: system.ledctrl). One message per light (H2S has
    two).
    """
    return [{"system": {"sequence_id": seq if i == 0 else f"{seq}n{i}", "command": "ledctrl", "led_node": node,
                        "led_mode": "on" if on else "off", "led_on_time": 500, "led_off_time": 500,
                        "loop_times": 0, "interval_time": 0}} for i, node in enumerate(nodes)]


def speed_control(seq: str, level: int) -> Dict[str, Any]:
    """K9: speed level 1–4 during a print (OpenBambuAPI mqtt.md: print.print_speed, param as text)."""
    if level not in SPEED_LEVELS:
        raise ValueError("Unknown speed level")
    return {"print": {"sequence_id": seq, "command": "print_speed", "param": str(level)}}


def command_echo(msg: Any) -> Optional[Dict[str, Any]]:
    """Echo of a command we have sent (``print.command`` != ``push_status``, or ``system``), otherwise ``None``.
    """
    if isinstance(msg, dict) and isinstance(msg.get("system"), dict):
        sy = msg["system"]
        if sy.get("command") and sy.get("sequence_id") is not None:
            return {"command": sy.get("command"), "sequence_id": str(sy.get("sequence_id", "")),
                    "result": str(sy.get("result", "")).lower() or None, "reason": sy.get("reason")}
        return None
    if not isinstance(msg, dict) or not isinstance(msg.get("print"), dict):
        return None
    p = msg["print"]
    cmd = p.get("command")
    if cmd in (None, "push_status"):
        return None
    return {"command": cmd, "sequence_id": str(p.get("sequence_id", "")),
            "result": str(p.get("result", "")).lower() or None, "reason": p.get("reason")}
