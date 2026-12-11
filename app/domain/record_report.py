"""The quality report as one HTML file (docs/features/quality-records.md, "The report").

At each inspection ``RecordService.write_report`` stores ``report/QA-report-v<n>.html``. The file stands alone: the
graph is SVG drawn here, the photos are inside it (data addresses), and the styles are ours, with print rules, so
a browser prints it or saves it as PDF. No package is needed for it.

Each part a person may leave out of an export is marked in the stored file (``<!--part:graph-->`` …
``<!--/part:graph-->``). An export (``extract``) removes the parts that are not ticked from the *stored* file, so
what is handed out is always a piece of a stored version, and it says so at the top.

The texts are escaped by Jinja's autoescape; nothing a user typed is read as markup.
"""
from __future__ import annotations

import base64
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.domain.records import DEFAULT_REPORT_PARTS, REPORT_PARTS, mask_serial, parse_iso, read_telemetry

PARTS = REPORT_PARTS
DEFAULT_PARTS = DEFAULT_REPORT_PARTS

WEB = Path(__file__).resolve().parents[1] / "web"
TEMPLATE = "record_report.html"
STYLE = WEB / "static" / "css" / "record-report.css"
_env = Environment(loader=FileSystemLoader(str(WEB / "templates")), autoescape=select_autoescape(["html"]),
                   trim_blocks=True, lstrip_blocks=True)
_DEC_POINT = re.compile(r"(?<=\d)\.(?=\d)")  # as app.web.app: a point between digits only

EVENT_KEYS = ("armed", "sampling", "start_observed", "start_observed_after_all", "state", "paused", "resumed",
              "errors", "errors_cleared", "contact_lost", "contact_back", "filament_change", "speed_change",
              "app_restart", "ended", "photo", "photo_missing", "abandoned", "inspection", "revoked")
PHOTO_TYPES = {".jpg": "image/jpeg", ".png": "image/png", ".svg": "image/svg+xml"}
MAX_GRAPH_POINTS = 1500


# --- small formatters (24-hour clock, the machine's own time zone) ---------------------------------------

def _feeder_name(source, t) -> str:
    """The feeder's name as the app shows it ("Left external spool", "AMS 1, slot 2", "AMS HT 1"), not the key
    (screen review 1.0.20, N3). A setup the app does not name is shown as it is."""
    if not source:
        return ""
    if source == "single":
        return t("feeder.single")
    from app.domain.jobs import feeder_msg
    m = feeder_msg(str(source))
    return str(source) if m.key == "ui.unknown" else t(m.key, **m.params)

def hms(s: Optional[float]) -> str:
    if s is None:
        return "–"
    s = int(round(s))
    sign = "−" if s < 0 else ""
    s = abs(s)
    return f"{sign}{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def clock(iso: Optional[str], seconds: bool = True) -> str:
    d = parse_iso(iso)
    return d.astimezone().strftime("%H:%M:%S" if seconds else "%H:%M") if d else "–"


def when(iso: Optional[str], seconds: bool = True) -> str:
    d = parse_iso(iso)
    return d.astimezone().strftime("%Y-%m-%d %H:%M" + (":%S" if seconds else "")) if d else "–"


def num(v: Any, unit: str = "", nd: int = 1) -> str:
    if v is None:
        return "–"
    try:
        return f"{float(v):.{nd}f}{(' ' + unit) if unit else ''}"
    except (TypeError, ValueError):
        return str(v)


def event_text(t: Callable[..., str], e: Dict[str, Any]) -> str:
    """One line of raw/events.jsonl as a sentence in the report's language."""
    kind = e.get("event", "")
    if kind not in EVENT_KEYS:
        return str(kind)
    p = {k: v for k, v in e.items() if k not in ("time", "event")}
    if kind == "errors":
        p["errors"] = "; ".join(f"{x.get('code')}{(': ' + x['text']) if x.get('text') else ''}"
                                for x in (e.get("errors") or []) if isinstance(x, dict))
    if kind in ("state", "paused", "resumed"):
        p["state"] = t(f"state.{e.get('state')}") if e.get("state") else "–"
    if kind == "photo_missing":
        reason = str(e.get("reason") or "")
        p["reason"] = t(reason) if reason.startswith("camera.err.") else reason
    if kind == "inspection":
        p["verdict"] = t(f"record.verdict.{e.get('verdict')}") if e.get("verdict") else "–"
    if kind == "ended":
        p["outcome"] = t(f"record.outcome.{e.get('outcome')}") if e.get("outcome") else "–"
    p = {k: ("–" if v is None else v) for k, v in p.items()}
    try:
        return t(f"record.ev.{kind}", **p)
    except Exception:  # noqa: BLE001  a broken event never stops the report
        return str(kind)


def warning_text(t: Callable[..., str], w: str) -> str:
    if w.startswith("target_not_held_"):
        return t("record.warn.target_not_held", channel=t("record.ch." + w.rsplit("_", 1)[-1]))
    return t("record.warn." + w)


def _data_uri(path: Path) -> Optional[str]:
    mime = PHOTO_TYPES.get(path.suffix.lower())
    if mime is None or not path.is_file():
        return None
    try:
        return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")
    except OSError:
        return None


# --- the graph ---------------------------------------------------------------------------------------------
def graph(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """What the template draws: lines as SVG paths, the grid and the time ticks. A gap where a value was unknown
    or old, and where the samples are far apart. None with fewer than two samples."""
    if len(rows) < 2:
        return None
    step = max(1, len(rows) // MAX_GRAPH_POINTS)
    pts = rows[::step]
    W, H, x0, y0 = 900, 300, 44, 16
    w, h = W - x0 - 12, H - y0 - 30
    t0, t1 = pts[0]["t"], pts[-1]["t"]
    span = max(1.0, t1 - t0)
    hi = 30.0
    for r in pts:
        for k in ("nozzle_temp", "nozzle_target", "bed_temp", "bed_target", "chamber_temp", "nozzle2_temp"):
            if r.get(k) is not None and r[k] > hi:
                hi = r[k]
    hi = float(int((hi + 29.999) // 30) * 30)

    def X(tt: float) -> float:
        return x0 + w * (tt - t0) / span

    def Y(v: float) -> float:
        return y0 + h - h * v / hi

    gap_after = max(60.0, 3 * span / len(pts))
    lines = []
    for col, cls, target in (("nozzle_target", "noz", True), ("bed_target", "bed", True),
                             ("nozzle2_target", "noz2", True), ("nozzle_temp", "noz", False),
                             ("bed_temp", "bed", False), ("chamber_temp", "ch", False),
                             ("nozzle2_temp", "noz2", False)):
        d, on, prev = [], False, None
        for r in pts:
            v = r.get(col)
            if prev is not None and r["t"] - prev > gap_after:
                on = False
            prev = r["t"]
            if v is None or r.get("fresh") == 0.0 or (target and not v):
                on = False
                continue
            d.append(f"{'L' if on else 'M'}{X(r['t']):.1f} {Y(v):.1f}")
            on = True
        if d:
            lines.append({"d": "".join(d), "cls": cls + (" tgt" if target else "")})
    grid = [{"y": f"{Y(v):.1f}", "label": str(int(v))} for v in range(0, int(hi) + 1, 30)]
    ticks = []
    for k in range(7):
        tt = t0 + span * k / 6
        ticks.append({"x": f"{X(tt):.1f}", "label": datetime.fromtimestamp(tt).strftime("%H:%M")})
    keys = [c for c in ("noz", "bed", "ch", "noz2") if any(l["cls"] == c for l in lines)]
    return {"W": W, "H": H, "x0": x0, "x1": x0 + w, "lines": lines, "grid": grid, "ticks": ticks,
            "tick_y": H - 8, "keys": keys}


# --- building the report -----------------------------------------------------------------------------------
def _process_text(dec: Callable[[str], str], data: Dict[str, Any], rec: Dict[str, Any]) -> str:
    p = data.get("printer_at_start") or {}
    noz = rec.get("nozzle") or p.get("nozzle_diameter")
    parts = [str(rec.get("model") or p.get("model") or "")]
    if noz:
        parts.append(dec(f"{float(noz):g} mm"))
    if rec.get("material"):
        parts.append(rec["material"])
    if rec.get("plate_type"):
        parts.append(rec["plate_type"])
    return " · ".join(x for x in parts if x)


def _hours(h: Any) -> str:
    if not isinstance(h, dict) or not h:
        return "–"
    v = h.get("total_h") if h.get("total_h") is not None else h.get("counted_h")
    return num(v, "h") if v is not None else "–"


def context(root: Path, t: Callable[..., str], options: Dict[str, Any], lang: str = "en") -> Dict[str, Any]:
    """Everything the template shows, as finished strings. Numbers get a decimal comma in nb and uk."""
    def dec(s: str) -> str:
        return _DEC_POINT.sub(",", s) if lang in ("nb", "uk") else s

    try:
        data = json.loads((root / "record.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    rec = options.get("record") or {}
    preview = bool(options.get("preview"))
    rid = rec.get("id") or data.get("id")
    version = options.get("version") or data.get("report_version") or 0
    verdict = None if preview else rec.get("verdict")
    outcome = data.get("outcome") or rec.get("outcome")
    fname = rec.get("file_name") or (data.get("file") or {}).get("name") or ""
    if verdict == "approved":
        headline = t("record.report.qualified", file=fname)
    elif verdict in ("rejected", "failed"):
        headline = t("record.report.not_qualified", file=fname)
    else:
        headline = t("record.report.awaiting", file=fname)
    hist = options.get("history") or []
    corrected = None
    if verdict and len(hist) > 1:
        corrected = t("record.report.corrected", verdict=t(f"record.verdict.{hist[-2]['verdict']}"),
                      by=hist[-1]["by"], at=when(hist[-1]["at"], False))

    # times
    times = data.get("times") or {}
    summ = data.get("summary") or {}
    p_from, p_to = parse_iso(summ.get("printing_from")), parse_iso(summ.get("printing_to"))
    print_s = (p_to - p_from).total_seconds() if p_from and p_to else None
    planned = times.get("planned_s")
    job = data.get("job") or {}
    grams = sum(float(f.get("used_g") or 0) for f in (job.get("planned_filaments") or []) if isinstance(f, dict))
    figures = [
        (t("record.report.k_print"), hms(print_s), t("record.report.k_print_note")),
        (t("record.report.k_total"), hms(times.get("duration_s")), t("record.report.k_total_note")),
        (t("record.report.k_planned"), hms(planned) if planned else "–",
         t("record.report.actual_vs", pct=dec(f"{100.0 * (print_s - planned) / planned:+.1f}")) if planned and print_s else ""),
        (t("record.report.k_grams"), dec(f"{grams:.1f} g") if grams else "–", t("record.report.k_grams_note")),
    ]

    # photos
    end_photo = next((root / "photos" / f"end.{e}" for e in ("jpg", "png", "svg")
                      if (root / "photos" / f"end.{e}").exists()), None)
    why = data.get("photo_end") or rec.get("photo_end") or ""
    photo_none = t("record.report.photo_none", reason=t(why) if why.startswith("camera.err.") else
                   t("record.report.photo_none_pending"))

    # the file
    f = data.get("file") or {}
    sha = rec.get("file_sha256") or f.get("sha256") or ""
    fils = job.get("planned_filaments") or []
    fil_text = ", ".join(f"{x.get('type') or '?'}{(' ' + x['color']) if x.get('color') else ''}"
                         f"{dec(' %.1f g' % x['used_g']) if x.get('used_g') else ''}"
                         for x in fils if isinstance(x, dict)) or (rec.get("material") or "–")
    plate = job.get("plate_param") or ""
    plate_no = plate.rsplit("_", 1)[-1].split(".")[0] if plate else ""
    proj = data.get("project") or {}
    size = f.get("size") or job.get("size")
    file_rows = [
        (t("record.report.file"), rec.get("file_name") or f.get("name") or "–", False),
        (t("record.report.size"), f"{int(size):,} bytes".replace(",", " ") if size else "–", False),
        ("SHA-256", sha or "–", True),
        (t("record.report.copy"), f.get("copy") or t("record.report.copy_missing"), True),
        (t("record.report.material"), rec.get("material") or job.get("material") or "–", False),
        (t("record.report.planned_fil"), fil_text, False),
        (t("record.report.plate"), " · ".join(x for x in (plate_no and t("record.report.plate_no", n=plate_no),
                                                           rec.get("plate_type")) if x) or "–", False),
        (t("record.report.sent_by"), f"{job.get('sent_by') or '–'} · {when(job.get('sent_at'))}", False),
        (t("record.report.project"), " › ".join(str(x) for x in (proj.get("project_name"), proj.get("part_name"))
                                                if x) or "–", False),
    ]

    # the machine
    p0 = data.get("printer_at_start") or {}
    p1 = (data.get("printer") or {}).get("at_end") or {}
    loc = " · ".join(str(x) for x in (p0.get("short_name"),
                                      p0.get("rack_id") and f"{t('record.report.rack')} {p0['rack_id']}",
                                      p0.get("level") and f"{t('record.report.level')} {p0['level']}",
                                      p0.get("position") and f"{t('record.report.position')} {p0['position']}") if x)
    fil = p0.get("filament") if isinstance(p0.get("filament"), dict) else {}
    machine_rows = [
        (t("record.report.printer"), p0.get("name") or rec.get("printer_name") or "–"),
        (t("record.report.location"), loc or "–"),
        (t("record.report.model"), rec.get("model") or p0.get("model") or "–"),
        (t("record.report.firmware"), p1.get("firmware") or p0.get("firmware") or "–"),
        (t("record.report.nozzle"), dec(f"{float(rec['nozzle']):g} mm") if rec.get("nozzle") else "–"),
        (t("record.report.hours"), dec(f"{_hours(p0.get('hours'))} → {_hours(p1.get('hours'))}")),
        (t("record.report.feeder"), _feeder_name(job.get("feeder"), t) or "–"),
        (t("record.report.filament"), " · ".join(str(x) for x in (fil.get("type"), fil.get("color"),
                                                                    _feeder_name(fil.get("source"), t)) if x) or "–"),
        (t("record.report.lot"), rec.get("lot") or "–"),
    ]
    serial = p0.get("serial") or ""
    if serial and p0.get("serial_masked") is None:
        serial = mask_serial(serial)  # a record made before this version stored it in full: show it masked

    # temperatures
    band = summ.get("band_c", options.get("band_c", 5))
    channels = []
    for key, cls in (("nozzle", "noz"), ("nozzle2", "noz2"), ("bed", "bed"), ("chamber", "ch")):
        st = (summ.get("channels") or {}).get(key)
        if not st:
            continue
        drop = st.get("largest_drop")
        dtext = "–"
        if drop:
            dtext = dec(f"−{float(drop):.1f} °C")
            if st.get("largest_drop_s"):
                dtext += f" ({int(st['largest_drop_s'])} s, {clock(st.get('largest_drop_at'), False)})"
        two = "nozzle2" in (summ.get("channels") or {})
        channels.append({"name": t("record.ch.nozzle1") if (two and key == "nozzle") else t(f"record.ch.{key}"), "cls": cls,
                         "target": num(st.get("target"), "°C", 0) if st.get("target") else t("record.report.no_target"),
                         "min": dec(num(st.get("min"), "°C")), "max": dec(num(st.get("max"), "°C")),
                         "mean": dec(num(st.get("mean"), "°C")),
                         "within": dec(num(st.get("within_pct"), "%")) if st.get("within_pct") is not None else "–",
                         "drop": dtext})
    pauses = summ.get("pauses") or {}

    # events, without the sampling line; a long list keeps its start and its end
    events: List[Dict[str, Any]] = []
    try:
        for line in (root / "raw" / "events.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict) and e.get("event") != "sampling":
                events.append(e)
    except OSError:
        pass
    events.sort(key=lambda e: str(e.get("time") or ""))
    more = 0
    if len(events) > 40:
        more = len(events) - 30
        events = events[:10] + [{"event": "..."}] + events[-20:]
    event_rows = [{"time": clock(e.get("time")), "text": event_text(t, e), "more": e.get("event") == "..."}
                  for e in events]

    # proof and inspection
    proof = [{"ok": ch.get("ok"), "text": t(f"record.proof.{ch.get('key')}"), "ref": str(ch.get("ref") or "")}
             for ch in (data.get("proof") or []) if isinstance(ch, dict)]
    inspection = None
    if verdict:
        inspection = {
            "verdict": t(f"record.verdict.{verdict}"),
            "defects": ", ".join(t(f"record.defect.{d}") for d in rec.get("defects") or []) or t("record.report.none"),
            "plate_type": rec.get("plate_type") or "–", "lot": rec.get("lot") or "–",
            "by": f"{rec.get('verdict_by') or ''} · {when(rec.get('verdict_at'))}", "note": rec.get("note") or "–",
            "history": [f"{when(h['at'])} · {h['by']} · {t('record.verdict.' + h['verdict'])}"
                        f"{(' · ' + h['note']) if h.get('note') else ''}" for h in hist] if len(hist) > 1 else []}

    app = options.get("app_version") or data.get("printfarm_version") or ""
    return {
        "t": t, "rid": rid, "version": version, "preview": preview, "site": options.get("site") or "",
        "title": t("record.report.doc_title", id=rid),
        "sub": t("record.report.sub_preview", id=rid, app=app) if preview else
        t("record.report.sub", id=rid, v=version, app=app),
        "generated": t("record.report.generated", at=datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        "folder": "records/" + str(rec.get("folder") or data.get("folder") or ""),
        "verdict": verdict, "headline": headline, "process": _process_text(dec, data, rec),
        "outcome": t(f"record.outcome.{outcome}") if outcome else "–",
        "inspected_by": t("record.report.inspected_by", at=when(rec.get("verdict_at"), False),
                          by=rec.get("verdict_by") or "") if verdict else "",
        "corrected": corrected, "figures": figures,
        "warnings": [warning_text(t, w) for w in data.get("warnings") or []],
        "photo": _data_uri(end_photo) if end_photo else None,
        "photo_name": f"photos/{end_photo.name}" if end_photo else "", "photo_none": photo_none,
        "thumb": _data_uri(root / "photos" / "thumbnail.png"),
        "file_rows": file_rows, "machine_rows": machine_rows, "serial": serial or "–",
        "temps_title": t("record.report.s_temps", start=clock(summ.get("printing_from")),
                         end=clock(summ.get("printing_to"))),
        "band": dec(f"{float(band):g}"), "channels": channels,
        "temps_note": t("record.report.temps_note", n=summ.get("samples", 0), pauses=pauses.get("count", 0),
                        paused=hms(pauses.get("total_s", 0))),
        "graph": graph(read_telemetry(root / "raw" / "telemetry.csv")),
        "events": event_rows, "events_more": more, "proof": proof,
        "sums": t("record.report.sums", h=options["sums_sha256"]) if options.get("sums_sha256") else "",
        "inspection": inspection,
    }


def build(root: Path, *, t: Callable[..., str], lang: str = "en", options: Optional[Dict[str, Any]] = None,
          parts: Optional[Iterable[str]] = None) -> str:
    """The report as one HTML document. ``parts`` (None: all) leaves the other parts out, as an export does."""
    ctx = context(Path(root), t, options or {}, lang)
    try:
        style = STYLE.read_text(encoding="utf-8")
    except OSError:  # pragma: no cover  (shipped with the app)
        style = ""
    html = _env.get_template(TEMPLATE).render(**ctx, lang=lang, style=style)
    return html if parts is None else _keep(html, parts)


def _keep(html: str, parts: Iterable[str]) -> str:
    keep = set(parts)
    for p in PARTS:
        if p not in keep:
            html = re.sub(rf"<!--part:{p}-->.*?<!--/part:{p}-->", "", html, flags=re.S)
    return html


def extract(stored: str, parts: Iterable[str], *, t: Callable[..., str], name: str, sha256: str) -> str:
    """An extract of a stored report: the parts that are not ticked are taken out of the stored file, and a line
    at the top says it is an extract, from which file, and that file's SHA-256."""
    chosen = [p for p in PARTS if p in set(parts)]
    note = t("record.report.extract_note", name=name, sha=sha256,
             parts=", ".join(t(f"record.part.{p}") for p in chosen) or "–")
    html = _keep(stored, chosen)
    return html.replace("<!--extract-->", f'<p class="extract">{_escape(note)}</p>', 1)


def _escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def parse_parts(values: Iterable[str]) -> Tuple[str, ...]:
    """The parts named in a request, in report order; unknown names are ignored."""
    got = set(values)
    return tuple(p for p in PARTS if p in got)
