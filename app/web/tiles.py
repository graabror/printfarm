"""The tile model: what the browser needs to draw a printer, finished formatted and translated.

The server owns all formatting and classification (tested in pytest, translated in one place). The browser
chooses only which fields are shown per size (S/M/L/XL) and draws.

Classification (visual class ``cls``):
  print  – preparing or printing
  pause  – paused
  error  – error, or paused/finished with an error
  idle   – idle, also finished and stopped (the plate is assessed at the next send, docs/features/queue-and-start.md)
  off    – no contact (can come back by itself)
  access – rejected login or certificate: needs a person (B3, 2026-11-24)
  unknown – connected, but the state is unknown

"Needs attention" (``attention``): error, paused with an error, no contact or an outdated status, and an
unresolved start.
"""
from __future__ import annotations

import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.domain import feeders
from app.domain.activity import clean_name
from app.hms import APP_NOTES, HmsCatalog
from app.i18n import Translator
from app.models import form_family, model_photo, model_short

CLASSES = ("print", "pause", "done", "error", "idle", "off", "access", "unknown", "maint")


# K3: Bambu's print phase ("stg_cur") → a key in stage.*. The numbers follow the public description of Bambu's
# local MQTT interface (OpenBambuAPI). -1, 0 and 255 mean the printer is not in a phase of its own. Physically
# confirmed: only -1 and 0 (recordings in tests/fixtures/bambu/real). Unknown numbers are shown as "Phase n".
STAGES = {
    1: "bed_leveling",
    2: "bed_heating",
    3: "xy_sweep",
    4: "changing_filament",
    5: "m400_pause",
    6: "filament_runout",
    7: "nozzle_heating",
    8: "extrusion_cali",
    9: "bed_scan",
    10: "first_layer_check",
    11: "plate_detect",
    12: "lidar_cali",
    13: "homing",
    14: "nozzle_clean",
    15: "temp_check",
    16: "paused_user",
    17: "paused_cover",
    18: "lidar_cali2",
    19: "flow_cali",
    20: "paused_nozzle_temp",
    21: "paused_bed_temp",
    22: "unloading",
    23: "paused_skipped_step",
    24: "loading",
    25: "motor_noise_cali",
    26: "paused_ams_lost",
    27: "paused_heatbreak_fan",
    28: "paused_chamber_temp",
    29: "chamber_cooling",
    30: "paused_gcode",
    31: "motor_noise_demo",
    32: "paused_nozzle_covered",
    33: "paused_cutter",
    34: "paused_first_layer",
    35: "paused_nozzle_clog",
    # Seen on H2C (2026-12-11); the names as Bambu Studio shows them (its stage list, read for the texts only).
    # 54 is left unnamed: Bambu Studio calls it waiting for the bed, but the X1C screen showed "Homing toolhead"
    # at stage 54 (2026-12-11).
    39: "nozzle_offset_cali",
    64: "preparing_hotend",
    72: "hotend_type_detect",
    74: "bed_object_check",
    75: "bed_underside_check",
}
NO_STAGE = (-1, 0, 255)
STAGE_STATES = ("PRINTING", "PAUSED", "PREPARING")


def stage_text(code: Optional[int], state: Optional[str], t) -> Optional[str]:
    """The phase as text, or None when it says nothing more than the state."""
    if code is None or code in NO_STAGE or state not in STAGE_STATES:
        return None
    slug = STAGES.get(code)
    return t(f"stage.{slug}") if slug else t("stage.other", n=code)


def wifi_quality(dbm: int) -> str:
    """A rough assessment of the Wi-Fi (a common rule of thumb): strong ≥ -60, fair ≥ -70, weak below."""
    return "strong" if dbm >= -60 else "ok" if dbm >= -70 else "weak"


def _t(tr: Translator, lang: str):
    return lambda key, **p: tr.t(key, lang, **p)


def fmt_duration(seconds: Optional[float], t) -> str:
    s = int(round(seconds or 0))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return t("dur.h_m", h=h, m=m)
    if m:
        return t("dur.m", m=m)
    return t("dur.s", s=sec)


def fmt_age(age_s: Optional[float], t) -> str:
    if age_s is None:
        return t("age.never")
    a = int(age_s)
    if a < 60:
        return t("age.sec", n=a)
    if a < 3600:
        return t("age.min", n=a // 60)
    return t("age.hour", n=a // 3600)


def _date(iso: str) -> str:
    """"2026-11-26T…" → "26.11.2026" (the date format in the app)."""
    try:
        y, m, d = iso[:10].split("-")
        return f"{int(d)}.{int(m)}.{y}"
    except ValueError:
        return iso[:10]


def _fold_unique(names) -> List[str]:
    """Material names once each, case folded ("PLA" and "pla" are one), in the order first seen."""
    seen: Dict[str, str] = {}
    for n in names:
        k = n.strip().lower()
        if k and k not in seen:
            seen[k] = n.strip()
    return list(seen.values())


def feeder_text(source: Optional[str], t) -> str:
    if not source:
        return t("ui.unknown")
    if source == "external":
        return t("feeder.external")
    if source in ("external:254", "external:255"):  # two extruders: 254 is the left spool, 255 the right one
        return t("feeder.external_left") if source == "external:254" else t("feeder.external_right")
    if source.startswith("external:"):
        return t("feeder.external_n", n=source.split(":", 1)[1])
    if source == "single":
        return t("feeder.single")
    parts = feeders.label_parts(source)
    if parts is not None:
        return t(parts[0], **parts[1])
    return source


# Bambu print_error "The task was canceled.": remains after a cancel and is not an error in itself.
LEFTOVER_CANCEL = "0300_400C"


# #39 (operator 2026-12-10, less noise): the jobs a Bambu runs by itself carry an internal file name, such as
# "new_machine_auto_cali_for_user" for the calibration after setup. The tile says "Calibration"; the title (the
# whole name when the pointer rests on it) keeps the printer's own name.
BAMBU_CALIBRATION = re.compile(r"^(?:.*/)?(?:new_machine_)?auto_cali(?:_for_user)?(?:_param)?$", re.I)


def job_title(name: str, t: Callable[..., str]) -> str:
    """The job's name as the tile shows it: the file name without extension, or "Calibration" for Bambu's own."""
    s = clean_name(name)
    return t("ui.job_calibration") if BAMBU_CALIBRATION.match(s) else s


def last_print_for_tile(lp: Optional[Dict[str, Any]], state_code: Optional[str], cls: str, tr: Translator,
                        lang: str, *, hms: Optional[HmsCatalog] = None,
                        device: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The last print as the tile shows it (B1, Kvalitet M1 2026-12-10): ``reason`` is the printer's own words, or
    the text for the code in the reader's language and for the model, or "error 0300-8000"; ``stopped`` is true for
    a print the operator stopped, also when a Bambu says FAILED with only the leftover cancel code. After a restart
    the log does not know, and a FAILED that ``classify`` calls idle has no real error: that is a stop too."""
    if not lp:
        return None
    x = {k: v for k, v in lp.items() if k != "error"}
    e = lp.get("error")
    reason = None
    if e and e.get("code"):
        reason = e.get("message") or (hms.text(e["code"], lang, tr, device=device) if hms is not None else None) \
            or tr.t("tile.err_code", lang, code=str(e["code"]).replace("_", "-"))
    x["reason"] = reason
    if x.get("job"):
        x["job"] = job_title(x["job"], lambda k: tr.t(k, lang))  # #39: "Calibration" here too
    if x.get("stopped") is None and x.get("result") == "FAILED" and state_code == "FAILED":
        x["stopped"] = cls == "idle"
    x["stopped"] = bool(x.get("stopped")) or x.get("result") == "STOPPED"
    return x


def classify(view: Dict[str, Any], *, start_uncertain: bool = False, maintenance: bool = False) -> Dict[str, Any]:
    f = view["fields"]
    conn = view["connection"]
    state = f["state"]["value"] if f["state"]["known"] else None
    errs = (f["errors"]["value"] or []) if f["errors"]["known"] else []
    has_error = any(e.get("severity") == "error" for e in errs)
    real_error = any(e.get("severity") == "error" and not str(e.get("code", "")).endswith(LEFTOVER_CANCEL) for e in errs)
    stale = view["freshness"] == "STALE" and conn == "CONNECTED"
    reasons: List[str] = []

    if conn in ("AUTH_FAILED", "CERT_MISMATCH"):
        cls = "access"
        reasons.append("attn.conn_" + conn.lower())
    elif conn != "CONNECTED":
        cls = "off"
        reasons.append("attn.off")
    elif view.get("no_status"):
        # The login went through, but the printer sends nothing: as far as the operator is concerned there is
        # no contact, and the panel says what to check.
        cls = "off"
        reasons.append("attn.no_status")
    elif state in ("FAILED", "STOPPED") and not real_error:
        # Stopped without finishing (cancelled): idle. The warning at the next send mentions it
        # (docs/features/queue-and-start.md, K1).
        cls = "idle"
    elif state in ("ERROR", "ATTENTION", "FAILED") or (has_error and state not in ("IDLE", "FINISHED", None)):
        cls = "error"
        reasons.append("attn.error")
    elif state == "PAUSED":
        # Paused by the printer itself (all severities, for example a filament runout) waits for a person.
        cls = "error" if has_error else "pause"
        if errs:
            reasons.append("attn.paused_error")
    elif state in ("PRINTING", "PREPARING"):
        cls = "print"
    elif state == "FINISHED":
        cls = "idle"
        if has_error:
            cls = "error"
            reasons.append("attn.error")
    elif state in ("IDLE", "BUSY"):
        cls = "idle"
        if has_error:
            cls = "error"
            reasons.append("attn.error")
    else:
        cls = "unknown"
    if stale:
        reasons.append("attn.stale")
    if start_uncertain:
        reasons.append("attn.uncertain")
    rep = f.get("reported_model")
    if conn == "CONNECTED" and rep and rep["known"] and rep["value"] and rep["value"] != view.get("model"):
        # Registered as another model than the printer reports (feedback 2026-12-11): the tile's warning says which
        # and where to change it; here it also counts under Attention. An unknown name is never reported (codec).
        reasons.append("attn.model_mismatch")
    tool = f.get("tool_mounted")
    if tool and tool["known"] and tool["value"]:
        reasons.append("attn.tool_mounted")  # a laser or cutter module: no job is started (G10)
    if maintenance:
        # To maintenance (P1): often turned off on purpose. Not attention, not idle. A print in progress is
        # shown as before.
        reasons = ["attn.uncertain"] if start_uncertain else []
        if cls not in ("print", "pause"):
            cls = "maint"
    return {"cls": cls, "attention": bool(reasons), "reasons": reasons, "stale": stale}


def tile(view: Dict[str, Any], tr: Translator, lang: str, *, hms: Optional[HmsCatalog] = None,
         rack: Optional[Dict[str, Any]] = None, start_uncertain: bool = False,
         maintenance: bool = False, hours: Optional[Dict[str, Any]] = None,
         now: Optional[float] = None, device: Optional[str] = None,
         model_changed: Optional[Tuple[str, str]] = None, model_auto: bool = False) -> Dict[str, Any]:
    t = _t(tr, lang)
    f = view["fields"]
    unknown = t("ui.unknown")
    none = t("ui.none")

    def val(key: str):
        x = f.get(key)  # fields newer than the view count as unknown
        return (True, x["value"]) if x and x["known"] else (False, None)

    cl = classify(view, start_uncertain=start_uncertain, maintenance=maintenance)

    # tilstand
    k, st = val("state")
    _, raw = val("raw_state")
    if not k:
        state_text = unknown
    else:
        state_text = t(f"state.{st}" if st else "state.UNKNOWN")
        if st == "UNKNOWN" and raw:
            state_text += f" ({raw})"

    ks, sc = val("stage")
    stage = stage_text(sc if ks else None, st if k else None, t)

    k, pr = val("progress_pct")
    progress = unknown if not k else (none if pr is None else f"{pr:.0f} %")
    progress_value = pr if k and pr is not None else None

    k, rem = val("remaining_s")
    remaining = unknown if not k else (none if rem is None else fmt_duration(rem, t))
    # Rounded to the minute, so the signature does not change every second.
    eta_ts = int(round(((now if now is not None else time.time()) + rem) / 60) * 60) if k and rem else None

    k, job = val("job_name")
    job_text = unknown if not k else (job_title(job, t) if job else t("ui.no_job"))
    if k and not job and cl["cls"] in ("print", "pause"):
        job_text = t("ui.job_unnamed")  # printing, but does not report the job name (for example H2C): not "no job"
    job_full = clean_name(job) if k and job else job_text  # the whole name when the pointer hovers

    k, nz = val("nozzle_diameter")
    nozzle = unknown if not k or nz is None else f"{nz:g} mm"
    k, fw = val("firmware")
    firmware = unknown if not k else (fw or unknown)
    k_wifi, dbm = val("wifi_dbm")
    k = k_wifi
    wifi = unknown if not k or dbm is None else f"{dbm} dBm · {t('detail.wifi_' + wifi_quality(dbm))}"
    kl, lay = val("layer")
    kt, tot = val("layer_total")
    layers = (f"{lay} / {tot}" if kl and kt and lay is not None and tot else None)  # only when both are known (R2)

    def heat(cur: Optional[float], target: Optional[float]) -> str:
        """The panel: "77 °C", and "77 °C → 25 °C" only while it heats or cools towards a target."""
        if cur is None:
            return unknown
        if target and abs(cur - target) > 2:
            return f"{cur:.0f} °C → {target:.0f} °C"
        return f"{cur:.0f} °C"

    def now_c(cur: Optional[float]) -> str:
        """The tile (1.0.15): only the temperature now, "215 °C"; the target is in its title and in the panel."""
        return unknown if cur is None else f"{cur:.0f} °C"

    temps: List[Dict[str, Any]] = []
    kn, nozzles = val("nozzles")
    if kn and nozzles:
        for n in nozzles:
            temps.append({"label": t("tile.nozzle_n", n=n["id"] + 1), "value": heat(n["temp"], n["target"]),
                          "now": now_c(n["temp"]), "active": bool(n.get("active"))})
    else:
        kt, nt = val("nozzle_temp")
        _, ntg = val("nozzle_target")
        temps.append({"label": t("tile.nozzle"), "value": heat(nt if kt else None, ntg), "now": now_c(nt if kt else None),
                      "active": False})
    kb, bt = val("bed_temp")
    _, btg = val("bed_target")
    temps.append({"label": t("tile.bed"), "value": heat(bt if kb else None, btg), "now": now_c(bt if kb else None),
                  "active": False})
    kc, ch = val("chamber_temp")
    chamber = f"{ch:.0f} °C" if kc and ch is not None else ""

    kf, fil = val("filament")
    if not kf:
        filament, color = unknown, None
    elif not fil:
        filament, color = none, None
    else:
        parts = [fil.get("type") or "", feeder_text(fil.get("source"), t)]
        filament, color = " · ".join(p for p in parts if p), fil.get("color")

    # Multi-filament: whether the printer has an AMS (docs/features/multi-filament.md). Empty when the printer
    # has not reported it
    kams, ams_n = val("ams_units")
    ams = (t("detail.ams_units", n=ams_n) if ams_n else t("detail.ams_none")) if kams and ams_n is not None else ""

    # K7: fans (the panel). Bambu in percent, Prusa in revolutions per minute. Unknown when the printer does
    # not report them
    kfan, fan_list = val("fans")
    fans = [{"key": x["key"], "label": t(f"tile.fan.{x['key']}"),
             "value": f"{x['pct']} %" if "pct" in x else t("tile.rpm", n=x.get("rpm"))}
            for x in (fan_list or ()) if isinstance(x, dict) and x.get("key")] if kfan else None

    # K8: all feeders with type, colour and K value. The feeder in use is marked with text, not only a frame
    _, tray_list = val("trays")
    _, kmap = val("tray_k")
    active_src = fil.get("source") if kf and fil else None
    trays = []
    for x in tray_list or ():
        if not isinstance(x, dict):
            continue
        kv = (kmap or {}).get(x.get("source"))
        src = str(x.get("source") or "")
        us = feeders.unit_slot(src)
        name = feeders.unit_name(src)
        trays.append({"label": feeder_text(x.get("source"), t), "type": x.get("type") or unknown,
                      "color": x.get("color"), "k": f"{kv:.3f}" if isinstance(kv, (int, float)) else None,
                      "active": bool(active_src and x.get("source") == active_src),
                      # 1.0.15: the spools on the L and XL tile show one AMS at a time, its four slots in order
                      "unit": us[0] if us else None, "slot": us[1] + 1 if us else None,
                      # the unit's name on the XL tile's rows: "AMS 2", or "AMS HT 1" for unit 128
                      "unit_name": t(name[0], **name[1]) if name else None,
                      "empty": not (isinstance(x.get("type"), str) and x["type"].strip())})
    if not trays and kf and fil:  # one feeder without a list (for example Prusa)
        trays.append({"label": feeder_text(fil.get("source"), t), "type": fil.get("type") or unknown,
                      "color": fil.get("color"), "k": None, "active": True})

    # #29/#30 (operator 2026-12-09): one short line on every card size with the nozzle diameter and the loaded
    # material, "0.4 · PETG". Several feeders: the one in use, else "AMS" (or the count). Unknown parts are left
    # out, never "?". #31: the materials and the nozzle are also what the Status filter offers.
    # Review 2026-12-09: the loaded trays, so the card can say why it matches a material filter (M1), an idle AMS
    # can list what it holds (M1b), and a Bambu without AMS shows its one loaded spool when none is in use (L1).
    has_ams = bool(kams and ams_n)
    loaded_trays = []
    for x in tray_list or ():
        m = (x.get("type") or "").strip() if isinstance(x, dict) and isinstance(x.get("type"), str) else ""
        if m:
            src = x.get("source") or ""
            loaded_trays.append({"m": m, "c": x.get("color"), "f": feeder_text(src, t),
                                 "s": t("tile.kit.ams") if src.startswith("ams") else feeder_text(src, t),
                                 "ams": src.startswith("ams"), "active": bool(active_src and src == active_src)})
    use = fil if kf and fil and (fil.get("type") or "").strip() else None
    if use is None and not has_ams and len(loaded_trays) == 1:
        one = loaded_trays[0]
        use = {"type": one["m"], "color": one["c"], "source": None}
        feeder_line = one["f"]
    else:
        feeder_line = feeder_text(use.get("source"), t) if use and use.get("source") else None
    kit_material = use["type"].strip() if use else None
    kit_ams = ams_list = None
    if not kit_material and has_ams:
        kit_ams = t("tile.kit.ams") if ams_n == 1 else t("tile.kit.ams_n", n=ams_n)
        names = _fold_unique([x["m"] for x in loaded_trays if x["ams"]])
        ams_list = t("tile.kit.ams_list", ams=kit_ams, materials=", ".join(names)) if names else None
    # L2: a printer with two nozzles of different sizes shows both ("0.4/0.6"), and the filter matches either
    dias = sorted({n["diameter"] for n in (nozzles or ()) if kn and isinstance(n, dict)
                   and isinstance(n.get("diameter"), (int, float)) and n["diameter"] > 0})
    if len(dias) > 1:
        noz_list = [f"{d:g}" for d in dias]
    elif isinstance(nz, (int, float)) and nz > 0:
        noz_list = [f"{nz:g}"]
    else:
        noz_list = [f"{dias[0]:g}"] if dias else []
    kit = {"nozzle": "/".join(noz_list) or None, "nozzles": noz_list,
           "material": kit_material, "color": use.get("color") if use else None,
           "feeder": feeder_line, "ams": kit_ams, "ams_list": ams_list, "trays": loaded_trays}
    materials = _fold_unique([x["m"] for x in loaded_trays] + ([kit_material] if kit_material else []))
    materials.sort(key=str.lower)

    # K9: light and speed as the printer reports them
    kl_, lights = val("lights")
    light_on = (lights or {}).get("chamber") if kl_ and isinstance(lights, dict) else None
    ksl, slv = val("speed_level")
    ksp, spct = val("speed_pct")
    speed_text = None
    if ksl and slv:
        speed_text = t(f"tuning.speed.{slv}") + (f" · {spct} %" if ksp and spct else "")
    elif ksp and spct:
        speed_text = f"{spct} %"

    # K12: operating hours. Without a starting value, what the app has counted is shown, with the date the
    # count began
    hours_text = None
    if hours is not None:
        if hours.get("total_h") is not None:
            hours_text = t("tile.hours", n=f"{hours['total_h']:.0f}")
        elif hours.get("since"):
            hours_text = t("tile.hours_since", n=f"{hours['counted_h']:.0f}", date=_date(hours["since"]))
        else:
            hours_text = t("tile.hours_counting")  # no print time stored yet

    # errors, with text from Bambu's error codes when imported
    ke, errs = val("errors")
    items: List[Dict[str, Any]] = []
    notes: List[Dict[str, Any]] = []  # codes the app knows are no fault: the panel only (app/hms.py APP_NOTES)
    for e in (errs or []) if ke else []:
        if e["code"] in APP_NOTES:
            notes.append({"code": e["code"], "text": tr.t(APP_NOTES[e["code"]], lang), "severity": "info",
                          "hint": None, "own": True})
            continue
        text = e.get("message")
        own = False  # the text is the administrator's own, not Bambu's or the printer's (review L2)
        if not text and hms is not None:
            text, own = hms.lookup(e["code"], lang, tr, device=device)  # the text for the printer's model (#17)
        hint = None
        if not text and hms is not None:
            fam = [t(f"hms.fam.{f}") for f in hms.families(e["code"], device)]
            hint = t("hms.fam_two", a=fam[0], b=fam[1]) if len(fam) == 2 else fam[0] if fam else None
        items.append({"code": e["code"], "text": text, "severity": e.get("severity", "error"), "hint": hint,
                      "own": own})
    # Corrected by the app in the last day (app/domain/model_fix.py): the panel says so, on a line of its own, not
    # among the notes from the printer (review N3)
    model_note = t("log.ev.model_corrected", old=model_changed[0], new=model_changed[1]) if model_changed else None
    # The printer names another model than the one it is registered as (feedback 2026-12-11): a warning of its own
    # on the tile and in the panel. Shown only; it blocks nothing.
    km, rep = val("reported_model")
    if km and rep and rep != view["model"]:
        items.append({"code": None, "severity": "warning", "hint": None,  # no code: not the printer's own
                      "text": t("printer.model_mismatch_auto" if model_auto else "printer.model_mismatch",
                                registered=view["model"], reported=rep)})
    kt, tool = val("tool_mounted")
    if kt and tool:
        items.append({"code": None, "severity": "warning", "hint": None, "text": t("job.block.tool_mounted")})
    # K2: what the tile's bottom line reads (wall.js wifiMark and metaLine): the connection and Wi-Fi always, then
    # maintenance and the operating hours when they apply. Since 1.0.16 no error or firmware badge: nothing has read
    # them since 1.0.15, and the errors are in ``errors``, the firmware in ``d.firmware`` (improvement 8, 2026-12-09).
    connected = view["connection"] == "CONNECTED"
    badges: List[Dict[str, Any]] = [{"kind": "conn", "tone": "ok" if connected else "bad",
                                     "text": t(f"conn.{view['connection']}")}]
    if dbm is not None and k_wifi:
        q = wifi_quality(dbm)
        # 1.0.15 (operator 2026-12-09): the tile draws the Wi-Fi symbol with this many arcs filled (3 strong, 2 fair,
        # 1 weak, 0 unknown)
        badges.append({"kind": "wifi", "tone": "bad" if q == "weak" else "ok", "level": {"strong": 3, "ok": 2}.get(q, 1),
                       "text": t("tile.badge.wifi", q=t("detail.wifi_" + q)), "title": f"{dbm} dBm"})
    else:
        badges.append({"kind": "wifi", "tone": "unknown", "level": 0, "text": t("tile.badge.wifi", q=unknown)})
    if maintenance:
        badges.append({"kind": "maint", "tone": "warn", "text": t("cls.maint")})
    # On the card only when there is something to show: a total, or at least one counted hour (the panel
    # always shows it)
    if hours_text and hours is not None and (hours.get("total_h") is not None or hours.get("counted_h", 0) >= 1):
        badges.append({"kind": "hours", "tone": "plain", "text": hours_text})

    detail = view.get("connection_detail") or ""
    detail_text = tr.t(detail, lang) if detail.startswith("conn.detail.") else detail

    return {
        "id": view["id"], "name": view["name"], "short": view.get("short_name") or None,
        "vendor": view["vendor"], "model": view["model"], "model_short": model_short(view["model"]),
        "simulated": view["simulated"],
        "read_only": bool(view.get("read_only")),
        "rack": view.get("rack_id"), "pos": view.get("position"), "level": view.get("level"),
        "cls": cl["cls"], "attention": cl["attention"],
        "attention_text": [t(r) for r in cl["reasons"]],
        "attention_keys": list(cl["reasons"]),  # the same reasons as keys (attn.*), for what must not follow the language
        "state_code": (st if f["state"]["known"] and st else "UNKNOWN"),
        "conn": view["connection"], "fresh": view["freshness"], "stale": cl["stale"],
        "start_uncertain": bool(start_uncertain),
        # The printer reports an empty job name (Prusa after finishing), or no job name at all: the card shows no
        # job line instead of "no job" (2026-11-28) or "unknown" (2026-12-08)
        "no_job": not (f["job_name"]["known"] and f["job_name"]["value"]),
        "progress_value": progress_value, "eta_ts": eta_ts, "remaining_known": bool(f["remaining_s"]["known"] and rem is not None),
        "age_s": view["last_contact_age_s"],
        "seen_ts": view.get("last_seen_ts"),
        "color": color,
        "d": {
            "state": state_text, "stage": stage, "progress": progress, "remaining": remaining, "job": job_text, "job_full": job_full,
            # Not here since 1.0.16 (improvements 3 and 8, 2026-12-09), as nothing read them: nozzle_temp and bed_temp
            # (in ``temps``), errors (in ``errors``) and class_label.
            "nozzle": nozzle, "firmware": firmware, "wifi": wifi, "layers": layers,
            "chamber": chamber, "filament": filament, "ams": ams,
            "connection": t(f"conn.{view['connection']}"), "connection_detail": detail_text,
            "freshness": t(f"fresh.{view['freshness']}"), "vendor": t(f"vendor.{view['vendor']}"),
        },
        "errors": items,
        "notes": notes,
        "model_note": model_note,
        "temps": temps,
        "form": form_family(view["vendor"], view["model"]),
        "photo": model_photo(view["vendor"], view["model"]),
        "maintenance": bool(maintenance),
        "badges": badges,
        "fans": fans,
        "trays": trays,
        "kit": kit,
        "materials": materials,
        "light_on": light_on,
        "speed": speed_text,
        "speed_level": slv if ksl else None,
        "hours": hours_text,
        "thumb": None,
    }

