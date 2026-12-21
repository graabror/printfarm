"""Printer labels (docs/features/printer-labels.md): a sheet of labels to stick on the printers, printed from the
browser.

This module holds what can be checked without a page: the fields and their defaults, the sizes (presets and a
custom size in mm), the check that a label fits on the page, which fields a small label has room for, the order
of the labels on the sheets, and the page's size as CSS. The page itself is ``app/web/printer_labels_web.py``.

Nothing secret passes through here: a label is built from the printer's configuration (name, model, place,
serial number, address), which never holds the access code or the PrusaLink password.
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

SETTING_KEY = "printer_labels"  # one JSON value in the settings table: fields, size, text size, cut lines
MAX_LABELS = 500  # labels in one print, copies included
MAX_COPIES = 10

# The fields in the order they stand on the label, with their default (operator 2026-12-21: the name, model,
# place, nozzle and QR code chosen; the short name, help line, farm name, date, rack colour and read-only line
# suggested and taken; the serial number and address off by default, because anyone near the printer can read it).
FIELDS: Tuple[Tuple[str, bool], ...] = (
    ("farm", False), ("short", True), ("name", True), ("model", True), ("place", True), ("nozzle", True),
    ("read_only", True), ("serial", False), ("qr", True), ("help", True), ("date", False),
)
FIELD_KEYS = tuple(k for k, _ in FIELDS)
# What a label that is too small for everything drops first; the name and the QR code are
# never dropped.
DROP_ORDER = ("date", "farm", "help", "serial", "read_only", "nozzle", "model", "place", "short")
TEXT_SIZES = {"small": 0.85, "normal": 1.0, "large": 1.2}
# A colour band on the left edge (operator 2026-12-21): none (the default), per rack (the rack's colour on the Status
# page) or per model. It takes no height, so it is never dropped.
BANDS = ("none", "rack", "model")
PAGES = {"a4": (210.0, 297.0), "letter": (215.9, 279.4)}  # "label": the page is the label


@dataclass(frozen=True)
class Layout:
    """A size: the page, the label, how many across and down, the margin at the top and the left, and the gap
    between labels. All in mm. ``page`` is "a4", "letter" or "label" (one label per page, for a label printer)."""
    page: str
    width: float
    height: float
    cols: int = 1
    rows: int = 1
    top: float = 0.0
    left: float = 0.0
    gap_x: float = 0.0
    gap_y: float = 0.0

    @property
    def page_size(self) -> Tuple[float, float]:
        return PAGES.get(self.page, (self.width, self.height))

    @property
    def per_page(self) -> int:
        return self.cols * self.rows

    @property
    def single(self) -> bool:
        return self.page == "label"


# The sizes offered (key → layout). The A4 sheets keep a margin of at least 5 mm, so an office printer prints all
# of it; 3 × 8 is the Stock labels' sheet (70 × 37 mm, edge to edge, for sticker sheets of that size).
PRESETS: Dict[str, Layout] = {
    "a4-2x5": Layout("a4", 100, 55, 2, 5, top=11, left=5),
    "a4-3x7": Layout("a4", 66, 38, 3, 7, top=15.5, left=6),
    "a4-3x8": Layout("a4", 70, 37, 3, 8, top=0.5, left=0),
    "62x29": Layout("label", 62, 29),
    "57x32": Layout("label", 57, 32),
    "54x25": Layout("label", 54, 25),
    "100x50": Layout("label", 100, 50),
}
DEFAULT_PRESET = "a4-2x5"
# The bounds of a custom size (mm and counts).
LIMITS = {"width": (25.0, 300.0), "height": (12.0, 300.0), "cols": (1, 10), "rows": (1, 30), "top": (0.0, 100.0),
          "left": (0.0, 100.0), "gap_x": (0.0, 30.0), "gap_y": (0.0, 30.0)}


class LabelError(ValueError):
    """A size or choice that cannot be used; ``key`` is the text key that says why."""

    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


def fits(layout: Layout) -> bool:
    """Whether all the labels, with the margins and the gaps, stand on the page."""
    if layout.single:
        return True
    pw, ph = layout.page_size
    w = layout.left + layout.cols * layout.width + (layout.cols - 1) * layout.gap_x
    h = layout.top + layout.rows * layout.height + (layout.rows - 1) * layout.gap_y
    return w <= pw + 0.01 and h <= ph + 0.01


def custom_layout(data: Dict[str, Any]) -> Layout:
    """A custom size from a form (text in, numbers out), checked against ``LIMITS`` and the page. Decimal commas
    are read as points."""
    page = str(data.get("page") or "a4")
    if page not in ("a4", "letter", "label"):
        raise LabelError("plabels.err.page")
    vals: Dict[str, Any] = {}
    for key, (lo, hi) in LIMITS.items():
        raw = str(data.get(key, "") if data.get(key) is not None else "").strip().replace(",", ".")
        if raw == "":
            raw = "1" if key in ("cols", "rows") else "0"
        try:
            v = float(raw)
        except ValueError:
            raise LabelError("plabels.err.number") from None
        if not math.isfinite(v) or not lo <= v <= hi:
            raise LabelError("plabels.err.number")
        if key in ("cols", "rows"):
            if v != int(v):
                raise LabelError("plabels.err.number")
            v = int(v)
        else:
            v = round(v, 1)
        vals[key] = v
    if page == "label":
        vals.update(cols=1, rows=1, top=0.0, left=0.0, gap_x=0.0, gap_y=0.0)
    layout = Layout(page, **vals)
    if not fits(layout):
        raise LabelError("plabels.err.fit")
    return layout


@dataclass
class Choices:
    """What is remembered (the settings table, the same for everyone): the fields, the size, the text size and
    the cut lines."""
    fields: Dict[str, bool]
    size: str = DEFAULT_PRESET  # a key of PRESETS, or "custom"
    custom: Optional[Layout] = None
    text: str = "normal"
    cut: bool = True
    band: str = "none"

    @property
    def layout(self) -> Layout:
        if self.size == "custom" and self.custom is not None:
            return self.custom
        return PRESETS.get(self.size, PRESETS[DEFAULT_PRESET])

    def to_json(self) -> str:
        return json.dumps({"fields": [k for k in FIELD_KEYS if self.fields.get(k)], "size": self.size,
                           "custom": asdict(self.custom) if self.custom else None, "text": self.text,
                           "cut": self.cut, "band": self.band}, sort_keys=True)


def default_choices() -> Choices:
    return Choices(fields={k: on for k, on in FIELDS})


def load_choices(raw: Optional[str]) -> Choices:
    """The stored choices; anything missing or unreadable falls back to the default, so a damaged value never
    stops the page."""
    c = default_choices()
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        return c
    if not isinstance(data, dict):
        return c
    if isinstance(data.get("fields"), list):
        on = {str(k) for k in data["fields"]}
        c.fields = {k: k in on for k in FIELD_KEYS}
    if isinstance(data.get("custom"), dict):
        try:
            c.custom = custom_layout(data["custom"])
        except (LabelError, TypeError):
            c.custom = None
    size = str(data.get("size") or "")
    if size in PRESETS or (size == "custom" and c.custom is not None):
        c.size = size
    if data.get("text") in TEXT_SIZES:
        c.text = data["text"]
    if isinstance(data.get("cut"), bool):
        c.cut = data["cut"]
    if data.get("band") in BANDS:
        c.band = data["band"]
    return c


def choices_from_form(form: Dict[str, Any], field_on: Iterable[str]) -> Choices:
    """The choices from the page's form; raises ``LabelError`` for a custom size that does not fit."""
    on = set(field_on)
    c = Choices(fields={k: k in on for k in FIELD_KEYS})
    size = str(form.get("size") or DEFAULT_PRESET)
    if size == "custom":
        c.custom = custom_layout({k: form.get("c_" + k) for k in ("page", *LIMITS)})
    elif size not in PRESETS:
        raise LabelError("plabels.err.size")
    c.size = size
    c.text = str(form.get("text") or "normal") if form.get("text") in TEXT_SIZES else "normal"
    c.cut = form.get("cut") == "1"
    c.band = str(form.get("band")) if form.get("band") in BANDS else "none"
    return c


# --- what a label has room for --------------------------------------------------------------------------
PAD_MM = 2.0
PT_MM = 0.3528  # one point in mm


def font_pt(layout: Layout, text: str = "normal") -> float:
    """The body text in points: from the label's height, so a 29 mm label and a 59 mm label both read well, between
    6 and 11 pt before the text size is applied."""
    base = max(6.0, min(11.0, layout.height * 0.19))
    return round(base * TEXT_SIZES.get(text, 1.0), 1)


def line_mm(layout: Layout, text: str = "normal") -> float:
    """The height of one line of body text in mm."""
    return font_pt(layout, text) * PT_MM * 1.25


def qr_mm(layout: Layout, text: str = "normal", under: float = 0.0) -> float:
    """The QR code's side: the label's height inside the padding, less the ``under`` lines that stand below it
    (the help line, the date), and never more than 42 % of the label's width."""
    side = min(layout.height - 2 * PAD_MM - under * line_mm(layout, text), layout.width * 0.42)
    return round(max(8.0, side), 1)


QR_MIN_MM = 8.0  # smaller than this a phone does not read the code from a step away
TEXT_MIN_MM = 10.0  # the width the text beside the code needs at the least


def qr_fits(layout: Layout) -> bool:
    """Whether the label has room for a QR code of at least ``QR_MIN_MM`` and text beside it; on a smaller label the
    code is left out and the name has the label to itself (Kvalitet, 2026-12-21)."""
    side = min(layout.height - 2 * PAD_MM, layout.width * 0.42)
    return side >= QR_MIN_MM and layout.width - 2 * PAD_MM - 2.0 - side >= TEXT_MIN_MM


# How many lines of body text each field takes (the short name and the name are larger).
LINES = {"farm": 0.9, "short": 2.4, "name": 1.6, "model": 1.0, "place": 1.0, "nozzle": 1.0, "read_only": 1.0,
         "serial": 1.8}  # the serial number and the address may take two lines
UNDER_QR = {"help": 0.9, "date": 0.9}  # stand under the QR code (or in the text column without it)
QR_MIN_SHARE = 0.6  # the lines under the code may take at most 40 % of the height from it


def fitted(fields: Dict[str, bool], layout: Layout, text: str = "normal", *, has: Iterable[str] = ()) -> List[str]:
    """The fields that are on and that this label has room for, in label order. ``has``: the fields this printer has
    a value for (a printer with no rack has no place line; with both the name and the short name off, the name
    stays). A field that does not fit is dropped in ``DROP_ORDER`` rather than cut in half."""
    present = set(has) | {"qr", "help", "date"}
    keep = [k for k in FIELD_KEYS if fields.get(k) and k in present]
    if "name" not in keep and "short" not in keep:
        keep.insert(0, "name")  # a label always says which printer it is
    line = line_mm(layout, text)
    room = layout.height - 2 * PAD_MM
    if "qr" in keep and not qr_fits(layout):
        keep.remove("qr")
    qr = "qr" in keep

    def under_of(ks: Sequence[str]) -> float:
        return sum(UNDER_QR.get(k, 0) for k in ks)

    def need(ks: Sequence[str]) -> float:
        body = sum(LINES.get(k, 0) for k in ks) * line
        if qr:  # the help line and the date stand under the code, beside the text
            return body
        return body + under_of(ks) * line

    for k in DROP_ORDER:
        if need(keep) <= room:
            break
        if k in keep and not (k == "short" and "name" not in keep):
            keep.remove(k)
    if qr:  # the lines under the code go before the code gets too small to scan from a step away
        for k in ("date", "help"):
            if k in keep and under_of(keep) * line > room * (1 - QR_MIN_SHARE):
                keep.remove(k)
    return keep


def under_lines(fields: Dict[str, bool], layout: Layout, text: str = "normal") -> float:
    """The lines under the QR code on this size (the same on every label: the help line and the date do not depend
    on the printer)."""
    keep = fitted(fields, layout, text, has=FIELD_KEYS)
    return sum(UNDER_QR.get(k, 0) for k in keep) if "qr" in keep else 0.0


# --- the sheets -----------------------------------------------------------------------------------------
def sheets(items: Sequence[Any], layout: Layout, copies: int = 1, start: int = 1) -> List[List[Optional[Any]]]:
    """The labels page by page: each item ``copies`` times, one after the other, and the first ``start - 1``
    places of the first page left empty (``None``) for a sticker sheet that is partly used. At most ``MAX_LABELS``
    labels."""
    copies = max(1, min(MAX_COPIES, int(copies)))
    start = max(1, min(layout.per_page, int(start)))
    run: List[Optional[Any]] = [None] * (start - 1)
    for it in items:
        run.extend([it] * copies)
    run = run[:(start - 1) + MAX_LABELS]
    n = layout.per_page
    return [run[i:i + n] for i in range(0, len(run), n)] if any(x is not None for x in run) else []


def page_css(layout: Layout, text: str = "normal", cut: bool = True, under: float = 0.0) -> str:
    """The page and label size for ``layout`` as CSS (served by the app, because the page may not carry styles of
    its own). Numbers only: nothing from the form reaches the CSS as text."""
    pw, ph = layout.page_size
    f = font_pt(layout, text)
    q = qr_mm(layout, text, under)

    def n(v: float) -> str:
        return f"{float(v):g}"

    css = [
        f"@page {{ size: {n(pw)}mm {n(ph)}mm; margin: 0; }}",
        f".sheet {{ width: {n(pw)}mm; height: {n(ph)}mm; padding: {n(layout.top)}mm 0 0 {n(layout.left)}mm; }}",
        f".grid {{ grid-template-columns: repeat({layout.cols}, {n(layout.width)}mm); "
        f"grid-auto-rows: {n(layout.height)}mm; column-gap: {n(layout.gap_x)}mm; row-gap: {n(layout.gap_y)}mm; }}",
        f".label {{ width: {n(layout.width)}mm; height: {n(layout.height)}mm; padding: {n(PAD_MM)}mm; "
        f"font-size: {n(f)}pt; }}",
        f".label .qrcol {{ width: {n(q)}mm; }}",
        f".label .qrcol svg {{ width: {n(q)}mm; height: {n(q)}mm; }}",
    ]
    if not cut or layout.single:  # a label printer cuts by itself: no cut lines on one label per page
        css.append(".sheet .label { border-color: transparent; }")
    return "\n".join(css) + "\n"
