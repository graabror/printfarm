"""The Quality record PDF report (design 8.1, layout from docs/design/quality-records-report-draft.pdf).

``build(record_dir, lang, t=..., options=...) -> bytes`` reads ``record.json``, ``raw/telemetry.csv``,
``raw/events.jsonl`` and ``photos/`` and returns an A4 PDF. It writes nothing.

- reportlab (BSD) draws it. The temperature graph is vector lines: targets dashed, a gap where the value was
  unknown or the status was old, the time axis as hh:mm.
- Cyrillic needs a TrueType font. DejaVu Sans is looked for in ``PRINTFARM_REPORT_FONTS``, ``<install>/fonts``
  and the usual system folders (``fonts-dejavu-core``). Without it the report uses Helvetica, prints a warning in
  its header, and characters Helvetica cannot show become "?". It is never silently wrong: ``font_status()``
  tells the record page the same.
"""
from __future__ import annotations

import io
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from app.domain.records import local_iso, parse_iso, read_telemetry

W, H = A4
ML = MR = 14 * mm
CW = W - ML - MR
BOTTOM = 20 * mm
INK, MUTED, LINE, SOFT = HexColor("#1d2329"), HexColor("#66707a"), HexColor("#c9ced3"), HexColor("#f2f4f6")
GREEN, GREEN_BG = HexColor("#1f7a3a"), HexColor("#e6f4ea")
RED, RED_BG = HexColor("#b3261e"), HexColor("#fbe9e7")
GREYRED, GREYRED_BG = HexColor("#7d4b48"), HexColor("#f1e9e8")
AMBER, AMBER_BG = HexColor("#8a5a00"), HexColor("#fff4dc")
C_NOZ, C_BED, C_CH, C_NOZ2 = HexColor("#d1495b"), HexColor("#2e6fba"), HexColor("#7a8a2a"), HexColor("#a05cb0")

FONT_FILES = {"S": "DejaVuSans.ttf", "SB": "DejaVuSans-Bold.ttf", "M": "DejaVuSansMono.ttf"}
FALLBACK = {"S": "Helvetica", "SB": "Helvetica-Bold", "M": "Courier"}
_fonts: Dict[str, Any] = {}


def font_dirs() -> List[Path]:
    dirs = []
    env = os.environ.get("PRINTFARM_REPORT_FONTS", "").strip()
    if env:
        dirs.append(Path(env))
    here = Path(__file__).resolve()
    dirs += [here.parents[2] / "fonts",  # /opt/printfarm/fonts (installed with the feature)
             Path("/usr/share/fonts/truetype/dejavu"), Path("/usr/share/fonts/dejavu"),
             Path("/usr/share/fonts/TTF"), Path("/usr/local/share/fonts"),
             Path("/Library/Fonts"), Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"]
    return dirs


def font_status() -> Dict[str, Any]:
    """{"ok": bool, "dir": path or None}: whether Cyrillic text can be shown in the report."""
    for d in font_dirs():
        if all((d / f).is_file() for f in FONT_FILES.values()):
            return {"ok": True, "dir": str(d)}
    return {"ok": False, "dir": None}


def _register() -> Dict[str, str]:
    """Font names for S (regular), SB (bold) and M (mono)."""
    st = font_status()
    key = st["dir"] or ""
    if key in _fonts:
        return _fonts[key]
    if st["ok"]:
        names = {}
        for k, f in FONT_FILES.items():
            name = f"PF-{k}"
            if name not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont(name, str(Path(st["dir"]) / f)))
            names[k] = name
    else:
        names = dict(FALLBACK)
    _fonts[key] = names
    return names


def _hms(s: Optional[float]) -> str:
    if s is None:
        return "–"
    s = int(round(s))
    sign = "−" if s < 0 else ""
    s = abs(s)
    return f"{sign}{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def _clock(iso: Optional[str], seconds: bool = True) -> str:
    d = parse_iso(iso)
    if d is None:
        return "–"
    d = d.astimezone()
    return d.strftime("%H:%M:%S" if seconds else "%H:%M")


def _when(iso: Optional[str]) -> str:
    d = parse_iso(iso)
    return d.astimezone().strftime("%Y-%m-%d %H:%M:%S") if d else "–"


def _f(v: Any, unit: str = "", nd: int = 1) -> str:
    if v is None:
        return "–"
    try:
        return f"{float(v):.{nd}f}{(' ' + unit) if unit else ''}"
    except (TypeError, ValueError):
        return str(v)


def _mask(serial: Optional[str]) -> str:
    if not serial:
        return "–"
    return serial[:3] + "•" * max(0, len(serial) - 6) + serial[-3:] if len(serial) > 6 else "•" * len(serial)


class _Pdf:
    def __init__(self, t: Callable[..., str], fonts: Dict[str, str], unicode_ok: bool, title: str) -> None:
        self.buf = io.BytesIO()
        self.c = canvas.Canvas(self.buf, pagesize=A4, pageCompression=1)
        self.c.setTitle(title)
        self.c.setAuthor("printfarm")
        self.c.setCreator("printfarm quality records")
        self.t = t
        self.fonts = fonts
        self.unicode_ok = unicode_ok
        self.page = 0
        self.y = H
        self.header_args: Dict[str, Any] = {}

    def s(self, text: Any) -> str:
        text = "" if text is None else str(text)
        if self.unicode_ok:
            return text
        out = []
        for ch in text:  # Helvetica (WinAnsi) only: other characters would be empty boxes
            try:
                ch.encode("cp1252")
                out.append(ch)
            except UnicodeEncodeError:
                out.append({"−": "-", "–": "-", "·": "·", "✓": "+", "✗": "x", "→": "->", "•": "*", "±": "±",
                            "°": "°"}.get(ch, "?"))
        return "".join(out)

    def text(self, x: float, y: float, s: Any, size: float = 8.5, font: str = "S", color: Any = INK,
             align: str = "l") -> None:
        self.c.setFont(self.fonts[font], size)
        self.c.setFillColor(color)
        {"l": self.c.drawString, "r": self.c.drawRightString, "c": self.c.drawCentredString}[align](x, y, self.s(s))

    def wrap(self, x: float, y: float, s: Any, width: float, size: float = 8.0, font: str = "S", color: Any = INK,
             step: Optional[float] = None, max_lines: int = 12) -> float:
        lines = simpleSplit(self.s(s), self.fonts[font], size, width)[:max_lines]
        step = step or size * 1.35
        for ln in lines:
            self.text(x, y, ln, size, font, color)
            y -= step
        return y

    def fit(self, s: Any, width: float, size: float, font: str = "S") -> str:
        s = self.s(s)
        if pdfmetrics.stringWidth(s, self.fonts[font], size) <= width:
            return s
        while s and pdfmetrics.stringWidth(s + "…", self.fonts[font], size) > width:
            s = s[:-1]
        return s + "…"

    def box(self, x: float, y: float, w: float, h: float, fill: Any = None, stroke: Any = LINE, r: float = 2) -> None:
        self.c.setStrokeColor(stroke or LINE)
        self.c.setLineWidth(0.6)
        if fill is not None:
            self.c.setFillColor(fill)
        self.c.roundRect(x, y, w, h, r, stroke=1 if stroke else 0, fill=1 if fill is not None else 0)

    def section(self, title: str, need: float = 20 * mm) -> None:
        self.need(need)
        y = self.y
        self.text(ML, y, title.upper(), 7.6, "SB", MUTED)
        self.c.setStrokeColor(LINE)
        self.c.setLineWidth(0.6)
        self.c.line(ML, y - 2.2 * mm, ML + CW, y - 2.2 * mm)
        self.y = y - 6.2 * mm

    def kv(self, x: float, y: float, w: float, pairs: List[Tuple[str, Any]], kw: float = 34 * mm,
           step: float = 4.55 * mm, size: float = 8.2) -> float:
        for k, v in pairs:
            self.text(x, y, k, size - 0.4, "S", MUTED)
            font, fsize = "S", size
            if isinstance(v, tuple):
                v, font = v
            if font == "M7":  # a long hash: mono, a little smaller so 32 characters fit the column
                font, fsize = "M", size - 1.2
            self.text(x + kw, y, self.fit(v, w - kw, fsize, font), fsize, font)
            y -= step
        return y

    def need(self, h: float) -> None:
        if self.y - h < BOTTOM:
            self.new_page()

    def new_page(self) -> None:
        if self.page:
            self.c.showPage()
        self.page += 1
        self._header()
        self.y = H - 27 * mm

    def _header(self) -> None:
        a = self.header_args
        t, c = self.t, self.c
        c.setFillColor(INK)
        c.rect(0, H - 20 * mm, W, 20 * mm, stroke=0, fill=1)
        self.text(ML, H - 10.5 * mm, t("record.pdf.title"), 15, "SB", white)
        self.text(ML, H - 16 * mm, a.get("sub", ""), 8.2, "S", HexColor("#c7d0d8"))
        if a.get("site"):
            self.text(W - MR, H - 10.5 * mm, self.fit(a["site"], 70 * mm, 10, "SB"), 10, "SB", white, "r")
        self.text(W - MR, H - 16 * mm, a.get("generated", ""), 8.2, "S", HexColor("#c7d0d8"), "r")
        c.setStrokeColor(LINE)
        c.line(ML, 13 * mm, W - MR, 13 * mm)
        self.text(ML, 9 * mm, self.fit(a.get("footer", ""), CW - 25 * mm, 6.8), 6.8, "S", MUTED)
        self.text(W - MR, 9 * mm, t("record.pdf.page", n=self.page), 6.8, "S", MUTED, "r")
        if a.get("banner"):
            c.saveState()
            self.text(W / 2, 4.5 * mm, a["banner"], 7, "SB", HexColor("#b35c00"), "c")
            c.restoreState()

    def done(self) -> bytes:
        self.c.showPage()
        self.c.save()
        return self.buf.getvalue()


def build(record_dir: Path, lang: str = "en", *, t: Optional[Callable[..., str]] = None,
          options: Optional[Dict[str, Any]] = None) -> bytes:
    """The report as PDF bytes. ``t(key, **params)`` gives the texts in ``lang``."""
    root = Path(record_dir)
    opts = options or {}
    if t is None:
        from app.i18n import Translator  # texts from the language files only (no database)

        class _NoDb:
            def all(self, *_a: Any, **_k: Any) -> list:
                return []

            def one(self, *_a: Any, **_k: Any) -> None:
                return None

        tr = Translator(_NoDb())
        t = lambda key, **p: tr.t(key, lang, **p)  # noqa: E731
    data: Dict[str, Any] = {}
    try:
        data = json.loads((root / "record.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    rec = opts.get("record") or {}
    rows = read_telemetry(root / "raw" / "telemetry.csv")
    fs = font_status()
    fonts = _register()
    rid = rec.get("id") or data.get("id")
    version = opts.get("version") or data.get("report_version") or 0
    pdf = _Pdf(t, fonts, fs["ok"], t("record.pdf.doc_title", id=rid))
    sub = t("record.pdf.sub", id=rid, v=version, app=opts.get("app_version") or data.get("printfarm_version") or "")
    if opts.get("preview"):
        sub = t("record.pdf.sub_preview", id=rid, app=opts.get("app_version") or "")
    banner = ""
    if opts.get("preview"):
        banner = t("record.pdf.preview_banner")
    if not fs["ok"]:
        banner = (banner + "  ·  " if banner else "") + t("record.pdf.font_missing")
    pdf.header_args = {"sub": sub, "site": opts.get("site") or "",
                       "generated": t("record.pdf.generated", at=datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
                       "footer": t("record.pdf.footer", folder="records/" + (rec.get("folder") or data.get("folder") or "")),
                       "banner": banner}
    pdf.new_page()
    _banner(pdf, t, data, rec, opts)
    _photos_and_facts(pdf, t, data, rec, root)
    _columns(pdf, t, data, rec, opts)
    _temp_table(pdf, t, data)
    _warnings(pdf, t, data)
    _graph(pdf, t, data, rows)
    _progress(pdf, t, rows)
    _events(pdf, t, root)
    _proof(pdf, t, data, opts)
    _inspection(pdf, t, data, rec, opts)
    return pdf.done()


# --- parts of the report -------------------------------------------------------------------------------
def _process_text(data: Dict[str, Any], rec: Dict[str, Any]) -> str:
    p = data.get("printer_at_start") or {}
    noz = rec.get("nozzle") or p.get("nozzle_diameter")
    parts = [f"{p.get('vendor_label') or ''}{rec.get('model') or p.get('model') or ''}".strip()]
    if noz:
        parts.append(f"{float(noz):g} mm")
    if rec.get("material"):
        parts.append(rec["material"])
    if rec.get("plate_type"):
        parts.append(rec["plate_type"])
    return "  ·  ".join(x for x in parts if x)


def _banner(pdf: _Pdf, t: Callable[..., str], data: Dict[str, Any], rec: Dict[str, Any], opts: Dict[str, Any]) -> None:
    verdict = rec.get("verdict")
    outcome = data.get("outcome") or rec.get("outcome")
    if opts.get("preview") or not verdict:
        colors, label = (AMBER, AMBER_BG), t("record.pdf.not_inspected")
    else:
        colors = {"approved": (GREEN, GREEN_BG), "rejected": (RED, RED_BG), "failed": (GREYRED, GREYRED_BG)}[verdict]
        label = t(f"record.verdict.{verdict}").upper()
    fg, bg = colors
    bh = 19 * mm
    y = pdf.y
    pdf.box(ML, y - bh, CW, bh, bg, fg, 3)
    pdf.c.setFillColor(fg)
    pdf.c.roundRect(ML + 3 * mm, y - bh + 3.5 * mm, 38 * mm, bh - 7 * mm, 2, stroke=0, fill=1)
    pdf.text(ML + 22 * mm, y - bh / 2 - 1.6 * mm, pdf.fit(label, 35 * mm, 11.5, "SB"), 11.5, "SB", white, "c")
    x = ML + 45 * mm
    w = CW - 48 * mm
    fname = rec.get("file_name") or (data.get("file") or {}).get("name") or ""
    if verdict == "approved" and not opts.get("preview"):
        line1 = t("record.pdf.qualified", file=fname)
    elif verdict in ("rejected", "failed") and not opts.get("preview"):
        line1 = t("record.pdf.not_qualified", file=fname)
    else:
        line1 = t("record.pdf.awaiting", file=fname)
    pdf.text(x, y - 6.5 * mm, pdf.fit(line1, w, 11, "SB"), 11, "SB", fg)
    pdf.text(x, y - 11.5 * mm, pdf.fit(t("record.pdf.for_process", process=_process_text(data, rec)), w, 7.9), 7.9)
    line3 = t("record.pdf.outcome_line", outcome=t(f"record.outcome.{outcome}") if outcome else "–")
    if verdict and not opts.get("preview"):
        line3 += "  " + t("record.pdf.inspected_by", at=_when(rec.get("verdict_at"))[:16], by=rec.get("verdict_by") or "")
    hist = opts.get("history") or []
    if len(hist) > 1 and not opts.get("preview"):
        prev = hist[-2]
        line3 += "  " + t("record.pdf.corrected", verdict=t(f"record.verdict.{prev['verdict']}"), by=hist[-1]["by"],
                          at=_when(hist[-1]["at"])[:16])
    pdf.text(x, y - 15.8 * mm, pdf.fit(line3, w, 7.6), 7.6, "S", MUTED)
    pdf.y = y - bh - 5 * mm


def _image(pdf: _Pdf, path: Path, x: float, y: float, w: float, h: float) -> bool:
    try:
        img = ImageReader(str(path))
        iw, ih = img.getSize()
        scale = min(w / iw, h / ih)
        dw, dh = iw * scale, ih * scale
        pdf.c.drawImage(img, x + (w - dw) / 2, y + (h - dh) / 2, dw, dh, mask="auto")
        return True
    except Exception:  # noqa: BLE001  a broken image never stops the report
        return False


def _photos_and_facts(pdf: _Pdf, t: Callable[..., str], data: Dict[str, Any], rec: Dict[str, Any], root: Path) -> None:
    pdf.section(t("record.pdf.s_photo"), need=80 * mm)
    y = pdf.y
    pw = 112 * mm
    ph = pw * 9 / 16
    pdf.box(ML, y - ph, pw, ph, SOFT)
    photo = next((root / "photos" / f"end.{e}" for e in ("jpg", "png") if (root / "photos" / f"end.{e}").exists()), None)
    svg = root / "photos" / "end.svg"
    shown = photo is not None and _image(pdf, photo, ML, y - ph, pw, ph)
    if shown:
        cap = t("record.pdf.photo_caption", name=f"photos/{photo.name}")
    elif svg.exists():
        pdf.wrap(ML + 6 * mm, y - ph / 2, t("record.pdf.photo_svg"), pw - 12 * mm, 8.5, "S", MUTED)
        cap = t("record.pdf.photo_caption", name="photos/end.svg")
    else:
        why = data.get("photo_end") or rec.get("photo_end") or ""
        reason = t(why) if why and why != "ok" and why.startswith("camera.err.") else t("record.pdf.photo_none_pending")
        pdf.wrap(ML + 6 * mm, y - ph / 2, t("record.pdf.photo_none", reason=reason), pw - 12 * mm, 8.5, "S", MUTED)
        cap = ""
    pdf.box(ML, y - ph, pw, ph, None)
    if cap:
        pdf.text(ML, y - ph - 3.6 * mm, pdf.fit(cap, pw, 7), 7, "S", MUTED)
    sx = ML + pw + 5 * mm
    sw = CW - pw - 5 * mm
    tw = 27 * mm
    thumb = root / "photos" / "thumbnail.png"
    pdf.box(sx, y - tw, tw, tw, SOFT)
    if not (thumb.exists() and _image(pdf, thumb, sx, y - tw, tw, tw)):
        pdf.text(sx + tw / 2, y - tw / 2, "–", 10, "S", MUTED, "c")
    pdf.box(sx, y - tw, tw, tw, None)
    pdf.text(sx + tw + 2.5 * mm, y - 4 * mm, t("record.pdf.preview_title"), 7.6, "SB", MUTED)
    pdf.wrap(sx + tw + 2.5 * mm, y - 8 * mm, t("record.pdf.preview_note"), sw - tw - 2.5 * mm, 7, "S", MUTED)
    times = data.get("times") or {}
    summ = data.get("summary") or {}
    p_from, p_to = parse_iso(summ.get("printing_from")), parse_iso(summ.get("printing_to"))
    print_s = (p_to - p_from).total_seconds() if p_from and p_to else None
    planned = times.get("planned_s")
    total = times.get("duration_s")
    diff = ""
    if planned and print_s:
        diff = t("record.pdf.actual_vs", pct=f"{100.0 * (print_s - planned) / planned:+.1f}")
    grams = sum(float(f.get("used_g") or 0) for f in ((data.get("job") or {}).get("planned_filaments") or []))
    big = [(t("record.pdf.k_print"), _hms(print_s), t("record.pdf.k_print_note")),
           (t("record.pdf.k_total"), _hms(total), t("record.pdf.k_total_note")),
           (t("record.pdf.k_planned"), _hms(planned) if planned else "–", diff),
           (t("record.pdf.k_grams"), f"{grams:.1f} g" if grams else "–", t("record.pdf.k_grams_note"))]
    for i, (k, v, note) in enumerate(big):
        bx = sx + (i % 2) * (sw / 2)
        by = y - tw - 6 * mm - (i // 2) * 15 * mm
        pdf.text(bx, by, pdf.fit(k, sw / 2 - 2 * mm, 7.2), 7.2, "S", MUTED)
        pdf.text(bx, by - 5.6 * mm, v, 13, "SB")
        pdf.text(bx, by - 9.4 * mm, pdf.fit(note, sw / 2 - 2 * mm, 6.6), 6.6, "S", MUTED)
    pdf.y = y - ph - 9 * mm


def _columns(pdf: _Pdf, t: Callable[..., str], data: Dict[str, Any], rec: Dict[str, Any], opts: Dict[str, Any]) -> None:
    job = data.get("job") or {}
    f = data.get("file") or {}
    p0 = data.get("printer_at_start") or {}
    p1 = (data.get("printer") or {}).get("at_end") or {}
    sha = rec.get("file_sha256") or f.get("sha256") or ""
    colw = (CW - 6 * mm) / 2
    pdf.need(70 * mm)
    y0 = pdf.y
    pdf.text(ML, y0, t("record.pdf.s_file").upper(), 7.6, "SB", MUTED)
    pdf.text(ML + colw + 6 * mm, y0, t("record.pdf.s_machine").upper(), 7.6, "SB", MUTED)
    pdf.c.setStrokeColor(LINE)
    pdf.c.line(ML, y0 - 2.2 * mm, ML + colw, y0 - 2.2 * mm)
    pdf.c.line(ML + colw + 6 * mm, y0 - 2.2 * mm, ML + CW, y0 - 2.2 * mm)
    y = y0 - 6.2 * mm
    fils = job.get("planned_filaments") or []
    fil_text = ", ".join(f"{x.get('type') or '?'}{(' ' + x['color']) if x.get('color') else ''}"
                         f"{(' %.1f g' % x['used_g']) if x.get('used_g') else ''}" for x in fils) or (rec.get("material") or "–")
    plate = job.get("plate_param") or ""
    plate_no = plate.rsplit("_", 1)[-1].split(".")[0] if plate else ""
    proj = data.get("project") or {}
    yl = pdf.kv(ML, y, colw, [
        (t("record.pdf.file"), rec.get("file_name") or f.get("name") or "–"),
        (t("record.pdf.size"), f"{int(f.get('size') or job.get('size') or 0):,} bytes".replace(",", " ")),
        ("SHA-256", (sha[:32], "M7")),
        ("", (sha[32:], "M7")),
        (t("record.pdf.copy"), f.get("copy") or t("record.pdf.copy_missing")),
        (t("record.pdf.hash_file"), (f.get("copy") + ".sha256") if f.get("copy") else "–"),
        (t("record.pdf.archive_id"), str(f.get("archive_id") or "–")),
        (t("record.pdf.material"), rec.get("material") or job.get("material") or "–"),
        (t("record.pdf.planned_fil"), fil_text),
        (t("record.pdf.plate"), " · ".join(x for x in (plate_no and t("record.pdf.plate_no", n=plate_no),
                                                        rec.get("plate_type")) if x) or "–"),
        (t("record.pdf.sent_by"), f"{job.get('sent_by') or '–'} · {_when(job.get('sent_at'))}"),
        (t("record.pdf.project"), " › ".join(str(x) for x in (proj.get("project_name"), proj.get("part_name")) if x) or "–"),
    ] + [(t("record.pdf.tdp"), f"{d.get('package_name')} v{d.get('package_version')} · {d.get('variant_id')}"
                               f" · {str(d.get('package_hash') or '')[:12]}") for d in (data.get("tdp") or [])[:3]])
    serial = p0.get("serial")
    serial_text = (serial or "–") if opts.get("serial_full", True) else _mask(serial)
    h0, h1 = p0.get("hours") or {}, p1.get("hours") or {}

    def hrs(h: Dict[str, Any]) -> str:
        if not h:
            return "–"
        v = h.get("total_h") if h.get("total_h") is not None else h.get("counted_h")
        return f"{float(v):.1f} h" if v is not None else "–"

    loc = " · ".join(x for x in (p0.get("short_name"), p0.get("rack_id") and f"{t('record.pdf.rack')} {p0['rack_id']}",
                                  p0.get("level") and f"{t('record.pdf.level')} {p0['level']}",
                                  p0.get("position") and f"{t('record.pdf.position')} {p0['position']}") if x)
    fil = p0.get("filament") or {}
    fil_loaded = " · ".join(x for x in (fil.get("type"), fil.get("color"), fil.get("source")) if x) or "–"
    xr = ML + colw + 6 * mm
    yr = pdf.kv(xr, y, colw, [
        (t("record.pdf.printer"), p0.get("name") or rec.get("printer_name") or "–"),
        (t("record.pdf.location"), loc or "–"),
        (t("record.pdf.model"), " ".join(x for x in (p0.get("vendor") and t(f"vendor.{p0['vendor']}"), rec.get("model")) if x) or "–"),
        (t("record.pdf.serial"), (serial_text, "M")),
        (t("record.pdf.firmware"), p1.get("firmware") or p0.get("firmware") or "–"),
        (t("record.pdf.nozzle"), f"{float(rec['nozzle']):g} mm" if rec.get("nozzle") else "–"),
        (t("record.pdf.hours"), f"{hrs(h0)} → {hrs(h1)}"),
        ("", (t("record.pdf.hours_note"), "S")),
        (t("record.pdf.feeder"), job.get("feeder") or "–"),
        (t("record.pdf.filament"), fil_loaded),
        (t("record.pdf.lot"), rec.get("lot") or "–"),
        (t("record.pdf.ams"), str(p0.get("ams_units")) if p0.get("ams_units") is not None else "–"),
    ])
    pdf.y = min(yl, yr) - 3 * mm


def _temp_table(pdf: _Pdf, t: Callable[..., str], data: Dict[str, Any]) -> None:
    summ = data.get("summary") or {}
    chans = summ.get("channels") or {}
    band = summ.get("band_c", 5)
    pdf.section(t("record.pdf.s_temps", start=_clock(summ.get("printing_from")), end=_clock(summ.get("printing_to"))),
                need=30 * mm)
    y = pdf.y
    cols = [ML, ML + 30 * mm, ML + 52 * mm, ML + 74 * mm, ML + 96 * mm, ML + 118 * mm, ML + 146 * mm]
    hdr = ["", t("record.pdf.target"), t("record.pdf.min"), t("record.pdf.max"), t("record.pdf.mean"),
           t("record.pdf.within", band=f"{float(band):g}"), t("record.pdf.drop")]
    for x, h in zip(cols, hdr):
        pdf.text(x, y, h, 7.4, "SB", MUTED)
    y -= 4.8 * mm
    if not chans:
        pdf.text(ML, y, t("record.pdf.no_temps"), 8, "S", MUTED)
        y -= 4.8 * mm
    for key, col in (("nozzle", C_NOZ), ("nozzle2", C_NOZ2), ("bed", C_BED), ("chamber", C_CH)):
        st = chans.get(key)
        if not st:
            continue
        pdf.c.setFillColor(col)
        pdf.c.rect(ML, y - 0.3 * mm, 3 * mm, 2.6 * mm, stroke=0, fill=1)
        pdf.text(ML + 4.5 * mm, y, t(f"record.ch.{key}"), 8.2, "SB")
        pdf.text(cols[1], y, _f(st.get("target"), "°C", 0) if st.get("target") else t("record.pdf.no_target"), 8.2)
        pdf.text(cols[2], y, _f(st["min"], "°C"), 8.2)
        pdf.text(cols[3], y, _f(st["max"], "°C"), 8.2)
        pdf.text(cols[4], y, _f(st["mean"], "°C"), 8.2)
        pdf.text(cols[5], y, _f(st.get("within_pct"), "%") if st.get("within_pct") is not None else "–", 8.2)
        drop = st.get("largest_drop")
        dtext = "–"
        if drop:
            dtext = f"−{drop:.1f} °C"
            if st.get("largest_drop_s"):
                dtext += f" ({int(st['largest_drop_s'])} s, {_clock(st.get('largest_drop_at'), False)})"
        pdf.text(cols[6], y, pdf.fit(dtext, ML + CW - cols[6], 8.2), 8.2)
        y -= 4.8 * mm
    p = summ.get("pauses") or {}
    y = pdf.wrap(ML, y, t("record.pdf.temps_note", n=summ.get("samples", 0), pauses=p.get("count", 0),
                          paused=_hms(p.get("total_s", 0))), CW, 6.8, "S", MUTED)
    pdf.y = y - 3 * mm


def _warnings(pdf: _Pdf, t: Callable[..., str], data: Dict[str, Any]) -> None:
    warns = data.get("warnings") or []
    if not warns:
        return
    pdf.section(t("record.pdf.s_warnings"), need=8 * mm + 4.4 * mm * len(warns))
    y = pdf.y
    for w in warns:
        key = "record.warn." + ("target_not_held" if w.startswith("target_not_held_") else w)
        ch = w.rsplit("_", 1)[-1] if w.startswith("target_not_held_") else ""
        pdf.text(ML, y, "!", 8.4, "SB", AMBER)
        pdf.text(ML + 5 * mm, y, pdf.fit(t(key, channel=t(f"record.ch.{ch}") if ch else ""), CW - 5 * mm, 7.8), 7.8)
        y -= 4.4 * mm
    pdf.text(ML, y, t("record.pdf.warnings_note"), 6.8, "S", MUTED)
    pdf.y = y - 6 * mm


def _graph(pdf: _Pdf, t: Callable[..., str], data: Dict[str, Any], rows: List[Dict[str, Any]]) -> None:
    pdf.section(t("record.pdf.s_graph"), need=95 * mm)
    c = pdf.c
    y = pdf.y
    gx, gw, gh = ML + 11 * mm, CW - 13 * mm, 64 * mm
    gy = y - gh - 4 * mm
    if len(rows) < 2:
        pdf.box(gx, gy, gw, gh, SOFT)
        pdf.text(gx + gw / 2, gy + gh / 2, t("record.pdf.no_samples"), 9, "S", MUTED, "c")
        pdf.y = gy - 8 * mm
        return
    t0, t1 = rows[0]["t"], rows[-1]["t"]
    span = max(t1 - t0, 1.0)
    vals = [r[k] for r in rows for k in ("nozzle_temp", "bed_temp", "chamber_temp", "nozzle_target", "bed_target",
                                         "nozzle2_temp") if r.get(k) is not None]
    hi = max([30.0] + vals)
    hi = (int(hi // 30) + 1) * 30
    lo = 0.0

    def X(tt: float) -> float:
        return gx + gw * (tt - t0) / span

    def Y(v: float) -> float:
        return gy + gh * (v - lo) / (hi - lo)

    # shade everything before the first PRINTING row (heating, levelling)
    first_print = next((r["t"] for r in rows if r["state"] == "PRINTING"), None)
    if first_print and first_print > t0:
        c.setFillColor(HexColor("#fbf1e2"))
        c.rect(X(t0), gy, X(first_print) - X(t0), gh, stroke=0, fill=1)
    # paused stretches
    c.setFillColor(HexColor("#e8eef7"))
    for a, b in zip(rows, rows[1:]):
        if a["state"] == "PAUSED":
            c.rect(X(a["t"]), gy, max(0.3, X(b["t"]) - X(a["t"])), gh, stroke=0, fill=1)
    c.setLineWidth(0.4)
    step = 30 if hi <= 300 else 50
    v = 0
    while v <= hi:
        c.setStrokeColor(HexColor("#e4e7ea"))
        c.line(gx, Y(v), gx + gw, Y(v))
        pdf.text(gx - 1.5 * mm, Y(v) - 1, f"{v:g}", 6.6, "S", MUTED, "r")
        v += step
    pdf.text(gx - 9.5 * mm, gy + gh + 2 * mm, "°C", 6.8, "S", MUTED)
    for tick_s in (300, 600, 900, 1800, 3600, 7200, 10800):
        if span / tick_s <= 12:
            break
    label_every = 1 if span / tick_s <= 8 else 2
    k = 0
    m = 0.0
    while m <= span + 1:
        c.setStrokeColor(HexColor("#e4e7ea"))
        c.line(X(t0 + m), gy, X(t0 + m), gy + gh)
        if k % label_every == 0:
            pdf.text(X(t0 + m), gy - 3.6 * mm, datetime.fromtimestamp(t0 + m).strftime("%H:%M"), 6.6, "S", MUTED, "c")
        m += tick_s
        k += 1
    c.setStrokeColor(LINE)
    c.rect(gx, gy, gw, gh, stroke=1, fill=0)
    interval = (data.get("settings") or {}).get("interval_s") or 10

    def series(key: str, col: Any, width: float = 1.0, dash: Optional[Tuple[float, float]] = None) -> None:
        c.setStrokeColor(col)
        c.setLineWidth(width)
        c.setDash(*dash) if dash else c.setDash()
        p = c.beginPath()
        started, prev_t = False, None
        for r in rows:
            v = r.get(key)
            gap = prev_t is not None and r["t"] - prev_t > 3 * float(interval)
            prev_t = r["t"]
            if v is None or r.get("fresh") == 0.0 or (dash and not v) or gap:
                if gap and v is not None and r.get("fresh") != 0.0 and not (dash and not v):
                    p.moveTo(X(r["t"]), Y(v))
                    started = True
                else:
                    started = False
                continue
            if not started:
                p.moveTo(X(r["t"]), Y(v))
                started = True
            else:
                p.lineTo(X(r["t"]), Y(v))
        c.drawPath(p, stroke=1, fill=0)
        c.setDash()

    series("nozzle_target", C_NOZ, 0.6, (2, 1.5))
    series("bed_target", C_BED, 0.6, (2, 1.5))
    series("nozzle2_target", C_NOZ2, 0.6, (2, 1.5))
    series("nozzle_temp", C_NOZ, 1.0)
    series("nozzle2_temp", C_NOZ2, 1.0)
    series("bed_temp", C_BED, 1.0)
    series("chamber_temp", C_CH, 1.0)
    # min/max of the nozzle while printing
    pr = [r for r in rows if r["state"] == "PRINTING" and r.get("nozzle_temp") is not None and r.get("fresh") != 0.0]
    if pr:
        pmax = max(pr, key=lambda r: r["nozzle_temp"])
        pmin = min(pr, key=lambda r: r["nozzle_temp"])
        for r, lab, up in ((pmax, t("record.pdf.max_label", v=f"{pmax['nozzle_temp']:.1f}"), True),
                           (pmin, t("record.pdf.min_label", v=f"{pmin['nozzle_temp']:.1f}"), False)):
            c.setFillColor(C_NOZ)
            c.circle(X(r["t"]), Y(r["nozzle_temp"]), 0.9 * mm, stroke=0, fill=1)
            right = X(r["t"]) > gx + gw * 0.8
            pdf.text(X(r["t"]) + (-1.5 * mm if right else 1.5 * mm), Y(r["nozzle_temp"]) + (2 * mm if up else -4 * mm),
                     lab, 6.4, "SB", C_NOZ, "r" if right else "l")
    # markers: first layer, errors, end
    marks = []
    if first_print:
        marks.append((first_print, t("record.pdf.m_first")))
    prev_state = None
    for r in rows:
        if r["state"] in ("ERROR", "FAILED", "ATTENTION") and prev_state != r["state"]:
            marks.append((r["t"], t(f"state.{r['state']}")))
        prev_state = r["state"]
    end_state = rows[-1]["state"]
    if end_state in ("FINISHED", "FAILED", "STOPPED", "IDLE"):
        marks.append((rows[-1]["t"], t(f"record.outcome.{data.get('outcome')}") if data.get("outcome") else end_state))
    for tt, label in marks[:8]:
        c.setStrokeColor(HexColor("#444444"))
        c.setLineWidth(0.5)
        c.line(X(tt), gy + gh, X(tt), gy + gh + 2 * mm)
        pdf.text(X(tt), gy + gh + 3 * mm, label, 6.2, "S", MUTED, "r" if X(tt) > gx + gw * 0.85 else "c")
    ly = gy - 9 * mm
    lx = gx
    legend = [(t("record.ch.nozzle"), C_NOZ, None), (t("record.pdf.l_target", ch=t("record.ch.nozzle")), C_NOZ, (2, 1.5)),
              (t("record.ch.bed"), C_BED, None), (t("record.pdf.l_target", ch=t("record.ch.bed")), C_BED, (2, 1.5))]
    if any(r.get("chamber_temp") is not None for r in rows):
        legend.append((t("record.ch.chamber"), C_CH, None))
    if any(r.get("nozzle2_temp") is not None for r in rows):
        legend.append((t("record.ch.nozzle2"), C_NOZ2, None))
    lw = gw / len(legend)
    for name, col, dash in legend:
        c.setStrokeColor(col)
        c.setLineWidth(1.2)
        c.setDash(*dash) if dash else c.setDash()
        c.line(lx, ly + 1, lx + 7 * mm, ly + 1)
        c.setDash()
        pdf.text(lx + 8.5 * mm, ly, pdf.fit(name, lw - 9 * mm, 7.2), 7.2)
        lx += lw
    pdf.wrap(gx, ly - 4.5 * mm, t("record.pdf.graph_note", n=len(rows), s=interval), gw, 6.6, "S", MUTED)
    pdf.y = ly - 12 * mm


def _progress(pdf: _Pdf, t: Callable[..., str], rows: List[Dict[str, Any]]) -> None:
    if len(rows) < 2 or not any(r.get("progress_pct") is not None for r in rows):
        return
    pdf.section(t("record.pdf.s_progress"), need=30 * mm)
    c = pdf.c
    gx, gw = ML + 11 * mm, CW - 13 * mm
    sh = 17 * mm
    sy = pdf.y - sh - 1 * mm
    t0, t1 = rows[0]["t"], rows[-1]["t"]
    span = max(t1 - t0, 1.0)
    c.setStrokeColor(LINE)
    c.rect(gx, sy, gw, sh, stroke=1, fill=0)
    for key, col, width in (("progress_pct", HexColor("#555555"), 1.0), ("fan_part", HexColor("#4aa3a2"), 0.7)):
        p = c.beginPath()
        started = False
        c.setStrokeColor(col)
        c.setLineWidth(width)
        for r in rows:
            v = r.get(key)
            if v is None or r.get("fresh") == 0.0:
                started = False
                continue
            x = gx + gw * (r["t"] - t0) / span
            yy = sy + sh * max(0.0, min(100.0, v)) / 100 * 0.98
            if started:
                p.lineTo(x, yy)
            else:
                p.moveTo(x, yy)
                started = True
        c.drawPath(p, stroke=1, fill=0)
    for v in (0, 50, 100):
        pdf.text(gx - 1.5 * mm, sy + sh * v / 100 - 1, f"{v}%", 6.2, "S", MUTED, "r")
    layers = [r.get("layer_total") for r in rows if r.get("layer_total")]
    pdf.text(gx + 2 * mm, sy + sh - 4 * mm, t("record.pdf.l_progress", layers=int(layers[-1]) if layers else "–"),
             6.6, "S", HexColor("#555555"))
    pdf.text(gx + 60 * mm, sy + sh - 4 * mm, t("record.pdf.l_fan"), 6.6, "S", HexColor("#2f8584"))
    pdf.y = sy - 8 * mm


EVENT_KEYS = ("armed", "sampling", "start_observed", "start_observed_after_all", "state", "paused", "resumed",
              "errors", "errors_cleared", "contact_lost", "contact_back", "filament_change", "speed_change",
              "app_restart", "ended", "photo", "photo_missing", "abandoned", "inspection", "revoked")


def _event_text(t: Callable[..., str], e: Dict[str, Any]) -> str:
    kind = e.get("event", "")
    if kind not in EVENT_KEYS:
        return kind
    p = {k: v for k, v in e.items() if k not in ("time", "event")}
    if kind == "errors":
        p["errors"] = "; ".join(f"{x.get('code')}{(': ' + x['text']) if x.get('text') else ''}"
                                for x in (e.get("errors") or []))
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
    except Exception:  # noqa: BLE001
        return kind


def _events(pdf: _Pdf, t: Callable[..., str], root: Path) -> None:
    events: List[Dict[str, Any]] = []
    try:
        for line in (root / "raw" / "events.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
    except OSError:
        pass
    keep = sorted((e for e in events if e.get("event") not in ("sampling",)), key=lambda e: str(e.get("time") or ""))
    if len(keep) > 20:
        keep = keep[:6] + [{"event": "...", "time": None}] + keep[-13:]
    pdf.section(t("record.pdf.s_events"), need=12 * mm)
    y = pdf.y
    for e in keep:
        if y < BOTTOM + 4 * mm:
            pdf.new_page()
            y = pdf.y
        if e.get("event") == "...":
            pdf.text(ML + 18 * mm, y, t("record.pdf.events_more", n=len(events) - 19), 7.4, "S", MUTED)
        else:
            pdf.text(ML, y, _clock(e.get("time")), 7.6, "M", MUTED)
            pdf.text(ML + 18 * mm, y, pdf.fit(_event_text(t, e), CW - 18 * mm, 7.6), 7.6)
        y -= 4.1 * mm
    pdf.y = y - 3 * mm


def _proof(pdf: _Pdf, t: Callable[..., str], data: Dict[str, Any], opts: Dict[str, Any]) -> None:
    checks = data.get("proof") or []
    pdf.section(t("record.pdf.s_proof"), need=8 * mm + 4.4 * mm * max(1, len(checks)) + 8 * mm)
    y = pdf.y
    if not checks:
        pdf.text(ML, y, t("record.pdf.proof_pending"), 7.8, "S", MUTED)
        y -= 4.4 * mm
    for ch in checks:
        ok = ch.get("ok")
        mark, col = ("✓", GREEN) if ok else ("–", MUTED) if ok is None else ("✗", RED)
        pdf.text(ML, y, mark, 8.4, "SB", col)
        pdf.text(ML + 5 * mm, y, pdf.fit(t(f"record.proof.{ch['key']}"), CW - 50 * mm, 7.8), 7.8)
        pdf.text(W - MR, y, pdf.fit(str(ch.get("ref") or ""), 42 * mm, 7.2, "M"), 7.2, "M", MUTED, "r")
        y -= 4.4 * mm
    if opts.get("sums_sha256"):
        pdf.text(ML + 5 * mm, y, pdf.fit(t("record.pdf.sums", h=opts["sums_sha256"]), CW - 5 * mm, 6.8), 6.8, "S", MUTED)
        y -= 4.4 * mm
    y = pdf.wrap(ML + 5 * mm, y, t("record.pdf.proof_note"), CW - 5 * mm, 6.6, "S", MUTED)
    pdf.y = y - 3 * mm


def _inspection(pdf: _Pdf, t: Callable[..., str], data: Dict[str, Any], rec: Dict[str, Any], opts: Dict[str, Any]) -> None:
    pdf.section(t("record.pdf.s_inspection"), need=32 * mm)
    y = pdf.y
    verdict = rec.get("verdict")
    if not verdict or opts.get("preview"):
        pdf.text(ML, y, t("record.pdf.not_inspected_long"), 8, "S", MUTED)
        y -= 8 * mm
    else:
        defects = ", ".join(t(f"record.defect.{d}") for d in rec.get("defects") or []) or t("record.pdf.none")
        y = pdf.kv(ML, y, CW, [(t("record.pdf.verdict"), (t(f"record.verdict.{verdict}"), "SB")),
                               (t("record.pdf.defects"), defects),
                               (t("record.pdf.plate_type"), rec.get("plate_type") or "–"),
                               (t("record.pdf.lot"), rec.get("lot") or "–"),
                               (t("record.pdf.inspected"), f"{rec.get('verdict_by') or ''} · {_when(rec.get('verdict_at'))}")],
                   kw=30 * mm, step=4.4 * mm, size=7.9)
        y = pdf.wrap(ML + 30 * mm, y, rec.get("note") or "–", CW - 30 * mm, 7.9)
        pdf.text(ML, y + 7.9 * 1.35, t("record.pdf.note"), 7.5, "S", MUTED)
        hist = opts.get("history") or []
        if len(hist) > 1:
            y -= 1 * mm
            pdf.text(ML, y, t("record.pdf.history"), 7.4, "SB", MUTED)
            y -= 4 * mm
            for h in hist:
                pdf.text(ML + 4 * mm, y, pdf.fit(f"{_when(h['at'])}  {h['by']}  {t('record.verdict.' + h['verdict'])}"
                                              f"  {h.get('note') or ''}", CW - 4 * mm, 7.2), 7.2)
                y -= 3.8 * mm
    y -= 4 * mm
    pdf.c.setStrokeColor(LINE)
    pdf.c.line(W - MR - 60 * mm, y + 1 * mm, W - MR, y + 1 * mm)
    pdf.text(W - MR - 60 * mm, y - 2.6 * mm, t("record.pdf.signature"), 6.6, "S", MUTED)
    pdf.y = y - 8 * mm
