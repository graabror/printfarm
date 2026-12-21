"""Stock (docs/features/stock.md): filament, parts, consumables and tools per location, counted in whole units.

All changes to the stock go through ``_apply``, which writes a movement in ``stock_moves`` and changes
``stock_levels`` in the same transaction. The count can never become negative (checked here and in the
database). "Undo" makes an opposite movement and marks the old one as undone. Only the person who made the
change can undo, and only for a while afterwards.
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from app.auth import now_iso
from app.db import Database
from app.i18n import LANGS, Msg, default_translator

HEX_RE = re.compile(r"^#[0-9a-f]{6}$")
SPOOLS_G = (250, 500, 750, 1000, 2000, 3000, 5000)
REASONS = ("used", "scrapped", "wet", "other")
UNDO_WINDOW = timedelta(minutes=10)
MAX_QTY = 9999
MAX_PRICE = 10_000_000
# The kinds of item that are not filament (stock_items.category, kind = 'part'); an operator may add their own.
CATEGORIES = ("part", "consumable", "tool")
# The open choice fields: the field name in a form → the column in stock_items. "where" (the locations) and
# "area" (stock_locations.area) are open too but live in their own table.
OPEN_FIELDS = {"kind": "category", "type": "type", "unit": "unit", "supplier": "supplier", "maker": "maker",
               "material": "material"}
OPTION_FIELDS = tuple(OPEN_FIELDS) + ("area",)
DEFAULT_MATERIALS = ("PLA", "PETG", "ASA", "ABS", "TPU", "PA", "PC")


class StockError(Exception):
    def __init__(self, msg: Msg) -> None:
        self.msg = msg
        super().__init__(str(msg))


@dataclass(frozen=True)
class Common:
    """The fields every item has, filament or not (the add form, 1.0.16)."""
    supplier: str = ""
    part_no: str = ""  # the supplier's part number
    price: Optional[float] = None  # per piece
    order_up_to: Optional[int] = None
    note: str = ""


@dataclass(frozen=True)
class Filament:
    maker: str
    material: str
    color_name: str
    color_hex: Optional[str]
    spool_g: int
    low_below: Optional[int]
    common: Common = Common()

    def text(self) -> str:
        kg = f"{self.spool_g / 1000:g} kg" if self.spool_g >= 1000 else f"{self.spool_g} g"
        return " ".join(x for x in (self.maker, self.material, self.color_name or "?", kg) if x)


@dataclass(frozen=True)
class Part:
    name: str
    part_no: str
    fits: Tuple[str, ...]  # empty = fits all
    note: str
    low_below: Optional[int]
    category: str = "part"  # one of CATEGORIES or an operator's own
    type: str = ""
    supplier: str = ""
    unit: str = ""
    price: Optional[float] = None
    order_up_to: Optional[int] = None

    def text(self) -> str:
        return f"{self.name} ({self.part_no})" if self.part_no else self.name


def _clean(value: Any, max_len: int) -> str:
    return " ".join(str(value or "").split())[:max_len]


def _int(value: Any, lo: int, hi: int, err: str, *, blank: Optional[int] = None) -> Optional[int]:
    s = str(value if value is not None else "").strip()
    if not s:
        if blank is None:
            raise StockError(Msg(err))
        return None if blank < 0 else blank
    try:
        n = int(s)
    except ValueError:
        raise StockError(Msg(err)) from None
    if not lo <= n <= hi:
        raise StockError(Msg(err))
    return n


def parse_price(value: Any) -> Optional[float]:
    """Price per piece: blank, or a number with a decimal point or comma ("12,50"). Two decimals are kept."""
    s = str(value if value is not None else "").strip().replace(" ", "").replace("\u00a0", "")
    if not s:
        return None
    s = s.replace(",", ".")
    if not re.fullmatch(r"\d{1,8}(\.\d{1,4})?", s):
        raise StockError(Msg("stock.err.price"))
    v = round(float(s), 2)
    if v > MAX_PRICE:
        raise StockError(Msg("stock.err.price"))
    return v


def _limits(form: Dict[str, Any]) -> Tuple[Optional[int], Optional[int]]:
    low = _int(form.get("low_below"), 0, MAX_QTY, "stock.err.low", blank=-1)
    top = _int(form.get("order_up_to"), 0, MAX_QTY, "stock.err.order_up_to", blank=-1)
    if top is not None and low is not None and top < low:
        raise StockError(Msg("stock.err.order_below_low"))
    return low, top


def parse_common(form: Dict[str, Any]) -> Common:
    _, top = _limits(form)
    return Common(_clean(form.get("supplier"), 60), _clean(form.get("part_no"), 40), parse_price(form.get("price")),
                  top, " ".join(str(form.get("note") or "").split())[:300])


def parse_filament(form: Dict[str, Any]) -> Filament:
    maker = _clean(form.get("maker"), 60)
    material = _clean(form.get("material"), 40)
    if not maker:
        raise StockError(Msg("stock.err.maker"))
    if not material:
        raise StockError(Msg("stock.err.material"))
    hex_ = str(form.get("color_hex") or "").strip().lower()
    if hex_ and not HEX_RE.match(hex_):
        raise StockError(Msg("stock.err.color"))
    if form.get("color_unknown") == "1":
        hex_ = ""
    spool = form.get("spool_g")
    if str(spool or "") == "other":
        spool = form.get("spool_other")
    spool_g = _int(spool, 1, 50000, "stock.err.spool")
    low, _ = _limits(form)
    return Filament(maker, material, _clean(form.get("color_name"), 60), hex_ or None, int(spool_g or 0), low,
                    parse_common(form))


def category_of(value: Any, labels: Optional[Dict[str, str]] = None) -> str:
    """The category for the text in the Kind field: a fixed key ("part", "consumable", "tool"), "filament", or
    an operator's own name. ``labels`` maps the shown names in every language (lower case) to the keys.
    """
    text = _clean(value, 40)
    low = text.lower()
    if low in CATEGORIES or low == "filament":
        return low
    if labels and low in labels:
        return labels[low]
    return text


def parse_part(form: Any, category: str = "") -> Part:
    """Everything that is not filament. ``fits`` is a list of printer models; "all" or none means all."""
    name = _clean(form.get("name"), 80)
    if not name:
        raise StockError(Msg("stock.err.part_name"))
    raw = form.getlist("fits") if hasattr(form, "getlist") else (form.get("fits") or [])
    if isinstance(raw, str):
        raw = [raw]
    fits = sorted({_clean(m, 40) for m in raw if _clean(m, 40) and m != "all"}, key=str.lower)[:20]
    low, _ = _limits(form)
    c = parse_common(form)
    cat = category or category_of(form.get("category")) or "part"
    if cat == "filament":
        raise StockError(Msg("stock.err.kind"))
    return Part(name, c.part_no, tuple(fits), c.note, low, cat, _clean(form.get("type"), 40), c.supplier,
                _clean(form.get("unit"), 20), c.price, c.order_up_to)


def parse_qty(value: Any, *, allow_zero: bool = False) -> int:
    return int(_int(value, 0 if allow_zero else 1, MAX_QTY, "stock.err.qty") or 0)


_PIECES: Optional[set] = None
# The fixed units offered in Count in whose word changes with the count ("1 metre", "5 metres"; uk "5 метрів").
# Pieces are shown as pcs and kg never changes, so neither is here.
PLURAL_UNITS = ("pack", "m", "l", "roll")
PLURAL_CATS = ("one", "few", "many", "other")
_FIXED: Optional[Dict[str, str]] = None


def _unit_words() -> Dict[str, str]:
    """Every word for a fixed unit, in every language and form (lower case) → its key: "metres", "метри", "метрів"
    → "m". A unit is stored as typed, so a row added in Ukrainian says "метри" and one added in English "metres"."""
    global _FIXED
    if _FIXED is None:
        tr = default_translator()
        words: Dict[str, str] = {}
        for k in PLURAL_UNITS:
            for lang in LANGS:
                for key in ["stock.unit." + k] + ["stock.unit.%s.%s" % (k, c) for c in PLURAL_CATS]:
                    w = tr.t(key, lang).strip().lower()
                    if w and w != key:
                        words.setdefault(w, k)
        _FIXED = words
    return _FIXED


def fixed_unit(unit: Any) -> str:
    """The key of a fixed unit ("m") for its word in any language or form, or "" for a unit typed freely."""
    return _unit_words().get(" ".join(str(unit or "").split()).lower(), "")


def unit_forms(lang: str) -> Dict[str, Dict[str, str]]:
    """For the Add note in the browser: every word for a fixed unit → its forms in ``lang`` by plural category."""
    tr = default_translator()
    forms = {k: {c: tr.t("stock.unit.%s.%s" % (k, c), lang) for c in PLURAL_CATS} for k in PLURAL_UNITS}
    return {w: forms[k] for w, k in _unit_words().items()}


def _unit_key(unit: Any) -> str:
    """A unit as the sum above Parts groups it: no unit and the words for pieces (stock.unit.pcs in every language,
    and "pcs") are the same, "" (Kvalitet 2, 2026-12-20); every word for a fixed unit is that unit's English word
    ("метри", "метрів" and "metres" are "metres")."""
    global _PIECES
    if _PIECES is None:
        tr = default_translator()
        _PIECES = {"pcs", "pc", "piece", "pieces"} | {tr.text(Msg("stock.unit.pcs"), lang).strip().lower() for lang in LANGS}
    u = " ".join(str(unit or "").split()).lower()
    if u in _PIECES:
        return ""
    k = fixed_unit(u)
    return default_translator().t("stock.unit.%s.other" % k, "en").lower() if k else u


def _unit_msg(n: Any, unit: str) -> Any:
    """The unit word for a count: a fixed unit in the form the count takes in the shown language ("1 метр",
    "2 метри", "5 метрів", "2.5 метра"), stored as a message; a unit typed freely as typed."""
    k = fixed_unit(unit)
    return Msg("stock.unit.%s.#" % k, n=n).to_json() if k else unit


def qty_text(n: Any, unit: Any) -> Msg:
    """A part row's count with its unit, as the sum above Parts shows it: "5 metres", and "2 pcs" for no unit or a
    word for pieces (the operator, 2026-12-21). A fixed unit takes the form that fits the count, in the language
    the message is shown in; a unit typed freely is shown as typed."""
    u = " ".join(str(unit or "").split())
    return Msg("stock.sum_unit", n=n, unit=_unit_msg(n, u)) if _unit_key(u) else Msg("stock.sum_part", n=n)


def unit_text(unit: Any, n: Any = None) -> Any:
    """The unit alone, under a part row's − and +: the form that fits the count ``n`` beside it for a fixed unit,
    the row's own text for a unit typed freely, or pcs (a message) for none or pieces."""
    u = " ".join(str(unit or "").split())
    if not _unit_key(u):
        return Msg("stock.unit_pcs_short")
    k = fixed_unit(u)
    return Msg("stock.unit.%s.#" % k, n=n) if k and n is not None else u


class StockRepo:
    def __init__(self, db: Database) -> None:
        self.db = db
        # Items that went below their warn level in the latest changes (``take_low`` empties it): for a
        # notification after the change is saved.
        self._went_low: List[Dict[str, Any]] = []

    # --- lokasjoner -----------------------------------------------------------------------------
    def locations(self) -> List[Dict[str, Any]]:
        rows = self.db.all("""SELECT l.id, l.name, l.sort, l.area, COALESCE(SUM(s.qty), 0) AS qty,
                                     COUNT(s.item_id) AS rows_n,
                                     COALESCE(SUM(s.qty * i.spool_g), 0) AS grams
                              FROM stock_locations l LEFT JOIN stock_levels s ON s.location_id = l.id
                              LEFT JOIN stock_items i ON i.id = s.item_id
                              GROUP BY l.id ORDER BY l.sort, l.name COLLATE NOCASE""")
        return [dict(r) for r in rows]

    def _location(self, loc_id: Any) -> Dict[str, Any]:
        try:
            r = self.db.one("SELECT id, name FROM stock_locations WHERE id = ?", (int(loc_id),))
        except (TypeError, ValueError):
            r = None
        if r is None:
            raise StockError(Msg("stock.err.location"))
        return dict(r)

    def _check_loc_name(self, name: Any, except_id: Optional[int] = None) -> str:
        name = _clean(name, 40)
        if not name:
            raise StockError(Msg("stock.err.loc_name"))
        clash = self.db.one("SELECT id FROM stock_locations WHERE name = ? COLLATE NOCASE AND id IS NOT ?",
                            (name, except_id))
        if clash:
            raise StockError(Msg("stock.err.loc_exists", name=name))
        return name

    def add_location(self, name: Any, area: Any = None) -> int:
        name = self._check_loc_name(name)
        top = self.db.one("SELECT COALESCE(MAX(sort), 0) + 1 AS n FROM stock_locations")["n"]
        return int(self.db.execute("INSERT INTO stock_locations (name, sort, area) VALUES (?, ?, ?)",
                                   (name, top, _clean(area, 40) or None)).lastrowid)

    def location_by_name(self, name: Any, *, create: bool = False) -> Optional[int]:
        """The location with this name (case does not matter); with ``create`` a new one is made ("+ Use as new")."""
        name = _clean(name, 40)
        if not name:
            return None
        r = self.db.one("SELECT id FROM stock_locations WHERE name = ? COLLATE NOCASE", (name,))
        if r:
            return int(r["id"])
        return self.add_location(name) if create else None

    def set_area(self, loc_id: Any, area: Any) -> None:
        loc = self._location(loc_id)
        self.db.execute("UPDATE stock_locations SET area = ? WHERE id = ?", (_clean(area, 40) or None, loc["id"]))

    def areas(self) -> List[str]:
        return [r[0] for r in self.db.all("""SELECT area FROM stock_locations WHERE area IS NOT NULL AND area != ''
                                             GROUP BY lower(area) ORDER BY area COLLATE NOCASE""")]

    def rename_location(self, loc_id: Any, name: Any) -> str:
        loc = self._location(loc_id)
        name = self._check_loc_name(name, loc["id"])
        self.db.execute("UPDATE stock_locations SET name = ? WHERE id = ?", (name, loc["id"]))
        return name

    def delete_location(self, loc_id: Any) -> str:
        loc = self._location(loc_id)
        with self.db.transaction():
            left = self.db.one("SELECT COALESCE(SUM(qty), 0) AS n FROM stock_levels WHERE location_id = ?",
                               (loc["id"],))["n"]
            if left:
                raise StockError(Msg("stock.err.loc_not_empty", name=loc["name"], n=left))
            if self.db.one("SELECT COUNT(*) AS n FROM stock_locations")["n"] <= 1:
                raise StockError(Msg("stock.err.loc_last"))
            self.db.execute("DELETE FROM stock_levels WHERE location_id = ?", (loc["id"],))
            self.db.execute("DELETE FROM stock_locations WHERE id = ?", (loc["id"],))
            self._drop_orphans()
        return loc["name"]

    # --- varer ----------------------------------------------------------------------------------
    def _item(self, item_id: Any) -> Dict[str, Any]:
        try:
            r = self.db.one("SELECT * FROM stock_items WHERE id = ?", (int(item_id),))
        except (TypeError, ValueError):
            r = None
        if r is None:
            raise StockError(Msg("stock.err.item"))
        return dict(r)

    @staticmethod
    def _text(item: Dict[str, Any]) -> str:
        if item["kind"] == "part":
            return Part(item["name"], item["part_no"] or "", (), "", None).text()
        return Filament(item["maker"], item["material"], item["color_name"], item["color_hex"],
                        item["spool_g"] or 0, item["low_below"]).text()

    def _find(self, f: Filament, except_id: Optional[int] = None) -> Optional[int]:
        r = self.db.one("""SELECT id FROM stock_items WHERE kind = 'filament' AND lower(maker) = lower(?)
                           AND lower(material) = lower(?) AND lower(color_name) = lower(?) AND spool_g = ?
                           AND id IS NOT ?""", (f.maker, f.material, f.color_name, f.spool_g, except_id))
        return int(r["id"]) if r else None

    def kind_of(self, item_id: int) -> Optional[str]:
        r = self.db.one("SELECT kind FROM stock_items WHERE id = ?", (item_id,))
        return r["kind"] if r else None

    def qty(self, item_id: int, loc_id: int) -> int:
        r = self.db.one("SELECT qty FROM stock_levels WHERE item_id = ? AND location_id = ?", (item_id, loc_id))
        return int(r["qty"]) if r else 0

    def add_filament(self, user: str, f: Filament, loc_id: Any, qty: int) -> Tuple[int, Optional[int], int]:
        """Adds ``qty`` spools. If the same filament exists already, they are added there (no duplicate items).
        Gives (item, movement or None when qty is 0, the count at the location before).
        """
        loc = self._location(loc_id)
        now = now_iso()
        with self.db.transaction():
            item_id = self._find(f)
            if item_id is None:
                c = f.common
                item_id = int(self.db.execute(
                    """INSERT INTO stock_items (kind, maker, material, color_name, color_hex, spool_g, low_below,
                       supplier, part_no, price, order_up_to, note, created_at, updated_at)
                       VALUES ('filament', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (f.maker, f.material, f.color_name, f.color_hex, f.spool_g, f.low_below, c.supplier or None,
                     c.part_no or None, c.price, c.order_up_to, c.note or None, now, now)).lastrowid)
            else:
                c = f.common
                self.db.execute("""UPDATE stock_items SET low_below = COALESCE(?, low_below),
                                   color_hex = COALESCE(?, color_hex), supplier = COALESCE(?, supplier),
                                   part_no = COALESCE(?, part_no), price = COALESCE(?, price),
                                   order_up_to = COALESCE(?, order_up_to), note = COALESCE(?, note), updated_at = ?
                                   WHERE id = ?""",
                                (f.low_below, f.color_hex, c.supplier or None, c.part_no or None, c.price,
                                 c.order_up_to, c.note or None, now, item_id))
            self.remember_item(f)
            before = self.qty(item_id, loc["id"])
            move = self._apply(user, item_id, None, loc["id"], qty, "in") if qty else None
            if not qty:
                self.db.execute("INSERT OR IGNORE INTO stock_levels (item_id, location_id, qty) VALUES (?, ?, 0)",
                                (item_id, loc["id"]))
        return item_id, move, before

    def update_filament(self, user: str, item_id: Any, f: Filament) -> None:
        item = self._item(item_id)
        if item["kind"] != "filament":
            raise StockError(Msg("stock.err.item"))
        if self._find(f, item["id"]) is not None:
            raise StockError(Msg("stock.err.duplicate", item=f.text()))
        c = f.common
        self.db.execute("""UPDATE stock_items SET maker = ?, material = ?, color_name = ?, color_hex = ?, spool_g = ?,
                           low_below = ?, supplier = ?, part_no = ?, price = ?, order_up_to = ?, note = ?, updated_at = ?
                           WHERE id = ?""",
                        (f.maker, f.material, f.color_name, f.color_hex, f.spool_g, f.low_below, c.supplier or None,
                         c.part_no or None, c.price, c.order_up_to, c.note or None, now_iso(), item["id"]))
        self.remember_item(f)

    def _find_part(self, p: Part, except_id: Optional[int] = None) -> Optional[int]:
        r = self.db.one("""SELECT id FROM stock_items WHERE kind = 'part' AND lower(name) = lower(?)
                           AND lower(COALESCE(part_no, '')) = lower(?) AND id IS NOT ?""", (p.name, p.part_no, except_id))
        return int(r["id"]) if r else None

    def add_part(self, user: str, p: Part, loc_id: Any, qty: int) -> Tuple[int, Optional[int], int]:
        """Like ``add_filament``: the same part (name and part number) at the same location is added together.
        """
        loc = self._location(loc_id)
        now = now_iso()
        with self.db.transaction():
            item_id = self._find_part(p)
            if item_id is None:
                item_id = int(self.db.execute(
                    """INSERT INTO stock_items (kind, name, part_no, fits, note, low_below, category, type, supplier,
                       unit, price, order_up_to, created_at, updated_at)
                       VALUES ('part', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (p.name, p.part_no or None, json.dumps(list(p.fits)), p.note or None, p.low_below, p.category,
                     p.type or None, p.supplier or None, p.unit or None, p.price, p.order_up_to, now,
                     now)).lastrowid)
            else:
                self.db.execute("""UPDATE stock_items SET low_below = COALESCE(?, low_below),
                                   type = COALESCE(?, type), supplier = COALESCE(?, supplier),
                                   unit = COALESCE(?, unit), price = COALESCE(?, price),
                                   order_up_to = COALESCE(?, order_up_to), note = COALESCE(?, note), updated_at = ?
                                   WHERE id = ?""",
                                (p.low_below, p.type or None, p.supplier or None, p.unit or None, p.price,
                                 p.order_up_to, p.note or None, now, item_id))
            self.remember_item(p)
            before = self.qty(item_id, loc["id"])
            move = self._apply(user, item_id, None, loc["id"], qty, "in") if qty else None
            if not qty:
                self.db.execute("INSERT OR IGNORE INTO stock_levels (item_id, location_id, qty) VALUES (?, ?, 0)",
                                (item_id, loc["id"]))
        return item_id, move, before

    def update_part(self, user: str, item_id: Any, p: Part) -> None:
        item = self._item(item_id)
        if item["kind"] != "part":
            raise StockError(Msg("stock.err.item"))
        if self._find_part(p, item["id"]) is not None:
            raise StockError(Msg("stock.err.duplicate", item=p.text()))
        self.db.execute("""UPDATE stock_items SET name = ?, part_no = ?, fits = ?, note = ?, low_below = ?, category = ?,
                           type = ?, supplier = ?, unit = ?, price = ?, order_up_to = ?, updated_at = ? WHERE id = ?""",
                        (p.name, p.part_no or None, json.dumps(list(p.fits)), p.note or None, p.low_below, p.category,
                         p.type or None, p.supplier or None, p.unit or None, p.price, p.order_up_to, now_iso(),
                         item["id"]))
        self.remember_item(p)

    def remove_row(self, item_id: Any, loc_id: Any) -> None:
        """Removes an empty row (item at a location). The item is deleted when it is no longer anywhere."""
        item, loc = self._item(item_id), self._location(loc_id)
        with self.db.transaction():
            if self.qty(item["id"], loc["id"]):
                raise StockError(Msg("stock.err.row_not_empty"))
            self.db.execute("DELETE FROM stock_levels WHERE item_id = ? AND location_id = ?", (item["id"], loc["id"]))
            self._drop_orphans()

    REMOVE_MAX = 500  # one form; the web server takes at most 1000 fields

    def remove_rows(self, user: str, rows: Sequence[Tuple[Any, Any]]) -> Tuple[int, int, int]:
        """Remove rows (item at a location) together, also those with stock left (feedback farm-50, operator
        2026-12-20). What is left is taken out, logged in History as "Removed", and the rows and the items that are
        then nowhere are deleted. It is one batch: Undo under History puts the items, rows and counts back, all or
        nothing. Gives (batch, rows, rows that still had stock): parts are counted in different units, so what was
        taken out is never summed (quality review 2026-12-20, L2)."""
        pairs: List[Tuple[int, int]] = []
        for item_id, loc_id in rows:
            try:
                p = (int(item_id), int(loc_id))
            except (TypeError, ValueError):
                raise StockError(Msg("stock.err.remove_none")) from None
            if p not in pairs:
                pairs.append(p)
        if not pairs:
            raise StockError(Msg("stock.err.remove_none"))
        if len(pairs) > self.REMOVE_MAX:
            raise StockError(Msg("stock.err.remove_many", n=self.REMOVE_MAX))
        with self.db.transaction(immediate=True):
            bid = int(self.db.execute(
                "INSERT INTO stock_batches (at, user, kind, action, state, summary, data) "
                "VALUES (?, ?, 'count', 'remove', 'done', '{}', '{}')", (now_iso(), user)).lastrowid)
            items: Dict[int, Dict[str, Any]] = {}
            levels, stocked = [], 0
            for item_id, loc_id in pairs:
                self._location(loc_id)
                items.setdefault(item_id, dict(self.db.one("SELECT * FROM stock_items WHERE id = ?", (self._item(item_id)["id"],))))
                if self.db.one("SELECT 1 FROM stock_levels WHERE item_id = ? AND location_id = ?", (item_id, loc_id)) is None:
                    raise StockError(Msg("stock.err.remove_gone"))
                q = self.qty(item_id, loc_id)
                if q:
                    self._apply(user, item_id, loc_id, None, q, "out", reason="removed", batch=bid)
                    stocked += 1
                self.db.execute("DELETE FROM stock_levels WHERE item_id = ? AND location_id = ?", (item_id, loc_id))
                levels.append([item_id, loc_id])
            # The items that are now nowhere: kept in the batch whole, so Undo can make them again with the same id
            gone = {str(i): it for i, it in items.items()
                    if not self.db.one("SELECT 1 FROM stock_levels WHERE item_id = ?", (i,))}
            self._drop_orphans()
            self.db.execute("UPDATE stock_batches SET summary = ?, data = ? WHERE id = ?",
                            (json.dumps({"rows": len(levels), "stocked": stocked}),
                             json.dumps({"moves": self._batch_moves(bid), "levels": levels, "items": gone}), bid))
        self._went_low = []  # a removal is not news about low stock
        return bid, len(levels), stocked

    def _drop_orphans(self) -> None:
        self.db.execute("DELETE FROM stock_items WHERE id NOT IN (SELECT item_id FROM stock_levels)")

    # --- bevegelser -----------------------------------------------------------------------------
    def total(self, item_id: int) -> int:
        return int(self.db.one("SELECT COALESCE(SUM(qty), 0) AS n FROM stock_levels WHERE item_id = ?",
                               (item_id,))["n"])

    def _apply(self, user: str, item_id: int, from_loc: Optional[int], to_loc: Optional[int], qty: int, kind: str,
               reason: Optional[str] = None, undo_of: Optional[int] = None, batch: Optional[int] = None) -> int:
        """Must be called inside a transaction."""
        if qty <= 0:
            raise StockError(Msg("stock.err.qty"))
        item = self._item(item_id)
        before_total = self.total(item_id) if from_loc is not None and to_loc is None else None
        names = {}
        for loc in (from_loc, to_loc):
            if loc is not None:
                names[loc] = self._location(loc)["name"]
        if from_loc is not None:
            have = self.qty(item_id, from_loc)
            if have < qty:
                raise StockError(Msg("stock.err.too_few", n=have))
            self.db.execute("UPDATE stock_levels SET qty = qty - ? WHERE item_id = ? AND location_id = ?",
                            (qty, item_id, from_loc))
        if to_loc is not None:
            self.db.execute("""INSERT INTO stock_levels (item_id, location_id, qty) VALUES (?, ?, ?)
                               ON CONFLICT (item_id, location_id) DO UPDATE SET qty = qty + excluded.qty""",
                            (item_id, to_loc, qty))
        low = item["low_below"]
        if before_total is not None and low is not None and before_total >= low > before_total - qty:
            self._went_low.append({"item_id": item_id, "text": self._text(item), "n": before_total - qty, "low": low,
                                   "kind": item["kind"]})
        return int(self.db.execute(
            """INSERT INTO stock_moves (at, user, item_id, item_text, from_name, to_name, from_loc, to_loc, qty, kind,
               reason, undo_of, batch_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (now_iso(), user, item_id, self._text(item), names.get(from_loc), names.get(to_loc), from_loc, to_loc,
             qty, kind, reason, undo_of, batch)).lastrowid)

    def take_low(self) -> List[Dict[str, Any]]:
        """The items that went below their warn level since the last call (for a notification)."""
        out, self._went_low = self._went_low, []
        return out

    def step(self, user: str, item_id: Any, loc_id: Any, delta: int) -> int:
        """− or + in the list: one whole spool out or in."""
        item, loc = self._item(item_id), self._location(loc_id)
        with self.db.transaction():
            if delta > 0:
                return self._apply(user, item["id"], None, loc["id"], 1, "in")
            return self._apply(user, item["id"], loc["id"], None, 1, "out", "used")

    def set_qty(self, user: str, item_id: Any, loc_id: Any, qty: int, *, reason: Optional[str] = None,
                batch: Optional[int] = None) -> Optional[int]:
        """Correction of the count at one location. Logged as "fix" with the difference; ``reason`` "count" marks a
        count (counting mode) and "import" an import."""
        item, loc = self._item(item_id), self._location(loc_id)
        with self.db.transaction():
            return self._set_qty(user, item["id"], loc["id"], qty, reason, batch)

    def _set_qty(self, user: str, item_id: int, loc_id: int, qty: int, reason: Optional[str],
                 batch: Optional[int]) -> Optional[int]:
        have = self.qty(item_id, loc_id)
        if qty == have:
            self.db.execute("INSERT OR IGNORE INTO stock_levels (item_id, location_id, qty) VALUES (?, ?, 0)",
                            (item_id, loc_id))
            return None
        if qty > have:
            return self._apply(user, item_id, None, loc_id, qty - have, "fix", reason, batch=batch)
        return self._apply(user, item_id, loc_id, None, have - qty, "fix", reason, batch=batch)

    def move(self, user: str, item_id: Any, from_loc: Any, to_loc: Any, qty: int) -> int:
        item, a, b = self._item(item_id), self._location(from_loc), self._location(to_loc)
        if a["id"] == b["id"]:
            raise StockError(Msg("stock.err.same_location"))
        with self.db.transaction():
            return self._apply(user, item["id"], a["id"], b["id"], qty, "move")

    def take_out(self, user: str, item_id: Any, loc_id: Any, qty: int, reason: str) -> int:
        item, loc = self._item(item_id), self._location(loc_id)
        with self.db.transaction():
            return self._apply(user, item["id"], loc["id"], None, qty, "out", reason if reason in REASONS else "other")

    def undo(self, user: str, move_id: Any, since: Optional[str] = None) -> int:
        """``since``: the user's creation time; a change made under the same name before it was someone else's."""
        try:
            m = self.db.one("SELECT * FROM stock_moves WHERE id = ?", (int(move_id),))
        except (TypeError, ValueError):
            m = None
        # A removal's take-outs go back together, with its batch (remove_rows), never one by one
        if m is None or m["user"] != user or m["undone"] or m["kind"] == "undo" or (since and m["at"] < since) \
                or m["reason"] == "removed":
            raise StockError(Msg("stock.err.undo"))
        at = datetime.fromisoformat(m["at"].replace("Z", "+00:00"))
        if datetime.now(timezone.utc) - at > UNDO_WINDOW:
            raise StockError(Msg("stock.err.undo_late"))
        with self.db.transaction():
            for loc in (m["from_loc"], m["to_loc"]):
                if loc is not None:
                    self._location(loc)  # the location may have been deleted since
            if self.db.one("SELECT 1 FROM stock_items WHERE id = ?", (m["item_id"],)) is None:
                raise StockError(Msg("stock.err.undo"))
            new = self._apply(user, m["item_id"], m["to_loc"], m["from_loc"], m["qty"], "undo", undo_of=m["id"])
            self.db.execute("UPDATE stock_moves SET undone = 1 WHERE id = ?", (m["id"],))
        return new

    # --- lesing ---------------------------------------------------------------------------------
    # --- open choices (1.0.16) -------------------------------------------------------------------
    def remember(self, field: str, value: Any) -> None:
        """Keep a value an operator used in an open field, so it is offered next time (also after the item is gone)."""
        v = _clean(value, 60)
        if not v or field not in OPTION_FIELDS or (field == "kind" and v.lower() in CATEGORIES + ("filament",)):
            return
        self.db.execute("INSERT OR IGNORE INTO stock_options (field, value, created_at) VALUES (?, ?, ?)",
                        (field, v, now_iso()))

    def remember_item(self, x: Any) -> None:
        if isinstance(x, Filament):
            pairs = [("maker", x.maker), ("material", x.material), ("supplier", x.common.supplier)]
        else:
            pairs = [("kind", x.category), ("type", x.type), ("unit", x.unit), ("supplier", x.supplier)]
        for field, value in pairs:
            self.remember(field, value)

    def _used(self, field: str) -> List[Tuple[str, int]]:
        """(value, how many items or locations use it), the most used first."""
        if field == "area":
            sql = """SELECT area AS v, COUNT(*) AS n FROM stock_locations WHERE area IS NOT NULL AND area != ''
                     GROUP BY lower(area) ORDER BY n DESC, area COLLATE NOCASE"""
        elif field == "kind":
            sql = """SELECT CASE WHEN kind = 'filament' THEN 'filament' ELSE COALESCE(category, 'part') END AS v,
                     COUNT(*) AS n FROM stock_items GROUP BY lower(v) ORDER BY n DESC, v COLLATE NOCASE"""
        else:
            col = OPEN_FIELDS[field]
            sql = f"""SELECT {col} AS v, COUNT(*) AS n FROM stock_items WHERE {col} IS NOT NULL AND {col} != ''
                      GROUP BY lower({col}) ORDER BY n DESC, {col} COLLATE NOCASE"""
        return [(r["v"], int(r["n"])) for r in self.db.all(sql)]

    def options(self) -> Dict[str, List[str]]:
        """Per open field the values to offer: those in use (the most used first), then those kept, then the
        defaults. "kind" has the keys "filament", "part", "consumable", "tool" for the fixed kinds."""
        out: Dict[str, List[str]] = {}
        for field in OPTION_FIELDS:
            vals = [v for v, _ in self._used(field)]
            seen = {v.lower() for v in vals}
            kept = [r["value"] for r in self.db.all(
                "SELECT value FROM stock_options WHERE field = ? ORDER BY value COLLATE NOCASE", (field,))]
            extra = {"kind": ("filament",) + CATEGORIES, "material": DEFAULT_MATERIALS}.get(field, ())
            for v in kept + list(extra):
                if v.lower() not in seen:
                    vals.append(v)
                    seen.add(v.lower())
            out[field] = vals
        out["where"] = [r["name"] for r in self.db.all(
            """SELECT l.name, COUNT(s.item_id) AS n FROM stock_locations l LEFT JOIN stock_levels s ON s.location_id = l.id
               GROUP BY l.id ORDER BY n DESC, l.sort, l.name COLLATE NOCASE""")]
        out["color_name"] = [r[0] for r in self.db.all(
            """SELECT color_name FROM stock_items WHERE kind = 'filament' AND color_name != ''
               GROUP BY lower(color_name) ORDER BY COUNT(*) DESC, color_name COLLATE NOCASE""")]
        return out

    def suggestions(self) -> Dict[str, List[str]]:
        o = self.options()
        return {"maker": o["maker"], "material": o["material"], "color_name": o["color_name"]}

    def option_rows(self, field: str) -> List[Dict[str, Any]]:
        """For Stock settings: every value of a field, with how many use it and whether it is kept on its own."""
        if field not in OPTION_FIELDS:
            raise StockError(Msg("stock.err.option"))
        rows: Dict[str, Dict[str, Any]] = {}
        for v, n in self._used(field):
            rows[v.lower()] = {"value": v, "n": n, "kept": False}
        for r in self.db.all("SELECT value FROM stock_options WHERE field = ?", (field,)):
            rows.setdefault(r["value"].lower(), {"value": r["value"], "n": 0, "kept": False})["kept"] = True
        out = list(rows.values())
        if field == "kind":
            out = [r for r in out if r["value"].lower() not in CATEGORIES + ("filament",)]
        return sorted(out, key=lambda r: r["value"].lower())

    def rename_option(self, field: str, old: Any, new: Any) -> int:
        """Rename a value everywhere it is used. When ``new`` exists already, the two are merged. Gives how many
        items or locations changed."""
        if field not in OPTION_FIELDS:
            raise StockError(Msg("stock.err.option"))
        old_v, new_v = _clean(old, 60), _clean(new, 60 if field != "unit" else 20)
        if not old_v or not new_v:
            raise StockError(Msg("stock.err.option_name"))
        if field == "kind":
            if old_v.lower() in CATEGORIES + ("filament",) or new_v.lower() == "filament":
                raise StockError(Msg("stock.err.option_fixed"))
            if new_v.lower() in CATEGORIES:
                new_v = new_v.lower()
        now = now_iso()
        try:
            with self.db.transaction():
                if field == "area":
                    n = self.db.execute("UPDATE stock_locations SET area = ? WHERE lower(area) = lower(?)",
                                        (new_v, old_v)).rowcount
                else:
                    col = OPEN_FIELDS[field]
                    extra = " AND kind = 'part'" if field == "kind" else ""
                    n = self.db.execute(f"UPDATE stock_items SET {col} = ?, updated_at = ? WHERE lower({col}) = lower(?)"
                                        + extra, (new_v, now, old_v)).rowcount
                self.db.execute("DELETE FROM stock_options WHERE field = ? AND value = ?", (field, old_v))
                self.remember(field, new_v)
        except sqlite3.IntegrityError:
            raise StockError(Msg("stock.err.option_clash")) from None
        return int(n)

    def remove_option(self, field: str, value: Any) -> None:
        """Take a value out of the offered list. A value in use must be renamed or merged instead."""
        v = _clean(value, 60)
        used = {k.lower(): n for k, n in self._used(field)} if field in OPTION_FIELDS else {}
        if field not in OPTION_FIELDS:
            raise StockError(Msg("stock.err.option"))
        if used.get(v.lower()):
            raise StockError(Msg("stock.err.option_used", n=used[v.lower()]))
        self.db.execute("DELETE FROM stock_options WHERE field = ? AND value = ?", (field, v))

    # --- warnings, one item, counting (1.0.16) ---------------------------------------------------
    def low_items(self) -> List[Dict[str, Any]]:
        """Items whose count in all locations together is below their warn level (Attention)."""
        out = []
        for r in self.db.all("""SELECT i.*, COALESCE(SUM(s.qty), 0) AS n FROM stock_items i
                                LEFT JOIN stock_levels s ON s.item_id = i.id WHERE i.low_below IS NOT NULL
                                GROUP BY i.id HAVING n < i.low_below"""):
            out.append({"item_id": r["id"], "text": self._text(dict(r)), "n": int(r["n"]), "low": r["low_below"],
                        "kind": r["kind"]})
        return sorted(out, key=lambda r: r["text"].lower())

    def item(self, item_id: Any) -> Dict[str, Any]:
        """One item with its count in each location (the page a label's QR code opens)."""
        item = self._item(item_id)
        try:
            item["fits"] = [str(m) for m in json.loads(item["fits"] or "[]")]
        except ValueError:
            item["fits"] = []
        item["text"] = self._text(item)
        item["levels"] = [dict(r) for r in self.db.all(
            """SELECT l.id AS loc_id, l.name AS loc_name, l.area, s.qty FROM stock_levels s
               JOIN stock_locations l ON l.id = s.location_id WHERE s.item_id = ? ORDER BY l.sort, l.name""",
            (item["id"],))]
        item["total"] = sum(r["qty"] for r in item["levels"])
        return item

    def count_rows(self, *, loc_ids: Sequence[int] = (), area: str = "") -> List[Dict[str, Any]]:
        """What a count goes through: every item (filament and the rest) in the chosen locations, in shelf order."""
        sql = """SELECT i.*, l.id AS loc_id, l.name AS loc_name, l.area, s.qty FROM stock_levels s
                 JOIN stock_items i ON i.id = s.item_id JOIN stock_locations l ON l.id = s.location_id"""
        args: List[Any] = []
        if loc_ids:
            sql += f" WHERE l.id IN ({', '.join('?' * len(loc_ids))})"
            args += [int(x) for x in loc_ids]
        elif area:
            sql += " WHERE lower(l.area) = lower(?)"
            args.append(area)
        out = []
        for r in self.db.all(sql, args):
            d = dict(r)
            d["text"] = self._text(d)
            out.append(d)
        return sorted(out, key=lambda d: (self._loc_sort(d), d["text"].lower()))

    @staticmethod
    def _loc_sort(d: Dict[str, Any]) -> Tuple[Any, ...]:
        return ((d.get("area") or "").lower(), d["loc_name"].lower())

    def save_count(self, user: str, counts: Sequence[Tuple[Any, Any, int]], scope: str) -> Tuple[int, int]:
        """Save a count: (item, location, counted) for each row counted. Gives (batch, rows that changed)."""
        with self.db.transaction(immediate=True):
            batch = int(self.db.execute(
                "INSERT INTO stock_batches (at, user, kind, state, summary, data) VALUES (?, ?, 'count', 'done', ?, '{}')",
                (now_iso(), user, json.dumps({"scope": scope, "rows": len(counts)}))).lastrowid)
            changed = 0
            for item_id, loc_id, qty in counts:
                item, loc = self._item(item_id), self._location(loc_id)
                if self._set_qty(user, item["id"], loc["id"], int(qty), "count", batch) is not None:
                    changed += 1
            self.db.execute("UPDATE stock_batches SET summary = ?, data = ? WHERE id = ?",
                            (json.dumps({"scope": scope, "rows": len(counts), "changed": changed}),
                             json.dumps({"moves": self._batch_moves(batch)}), batch))
        return batch, changed

    # --- import and the batches (1.0.16) ---------------------------------------------------------
    SNAP = ("maker", "material", "color_name", "color_hex", "spool_g", "name", "part_no", "fits", "note", "low_below",
            "category", "type", "supplier", "unit", "price", "order_up_to")

    def _form_of(self, item: Dict[str, Any]) -> Dict[str, Any]:
        """An item as the form fields the parse functions read."""
        try:
            fits = [str(m) for m in json.loads(item.get("fits") or "[]")]
        except ValueError:
            fits = []
        return {"maker": item["maker"], "material": item["material"], "color_name": item["color_name"],
                "color_hex": item["color_hex"] or "", "spool_g": item["spool_g"], "name": item["name"],
                "part_no": item["part_no"] or "", "fits": fits, "note": item["note"] or "",
                "low_below": "" if item["low_below"] is None else item["low_below"],
                "category": item.get("category") or "part", "type": item.get("type") or "",
                "supplier": item.get("supplier") or "", "unit": item.get("unit") or "",
                "price": "" if item.get("price") is None else item["price"],
                "order_up_to": "" if item.get("order_up_to") is None else item["order_up_to"]}

    @staticmethod
    def _values(x: Any) -> Dict[str, Any]:
        if isinstance(x, Filament):
            c = x.common
            return {"maker": x.maker, "material": x.material, "color_name": x.color_name, "color_hex": x.color_hex,
                    "spool_g": x.spool_g, "low_below": x.low_below, "supplier": c.supplier or None,
                    "part_no": c.part_no or None, "price": c.price, "order_up_to": c.order_up_to, "note": c.note or None}
        return {"name": x.name, "part_no": x.part_no or None, "fits": json.dumps(list(x.fits)), "note": x.note or None,
                "low_below": x.low_below, "category": x.category, "type": x.type or None, "supplier": x.supplier or None,
                "unit": x.unit or None, "price": x.price, "order_up_to": x.order_up_to}

    def plan_import(self, tab: str, rows: Sequence[Tuple[int, Dict[str, Any]]]) -> List[Dict[str, Any]]:
        """What an import would do, row by row: "new", "changed", "same" or "error" (with ``error`` a Msg).
        ``rows`` are (line in the file, the fields found); a field missing from the file is left as it is."""
        out: List[Dict[str, Any]] = []
        seen: Dict[Tuple[Any, ...], int] = {}
        for line, raw in rows:
            res: Dict[str, Any] = {"line": line, "raw": raw}
            try:
                if tab == "filament":
                    probe = parse_filament({"maker": raw.get("maker"), "material": raw.get("material"),
                                            "color_name": raw.get("color_name", ""), "spool_g": raw.get("spool_g")})
                    item_id = self._find(probe)
                    base = self._form_of(self._item(item_id)) if item_id else {}
                    obj: Any = parse_filament({**base, **raw})
                    key: Tuple[Any, ...] = (obj.maker.lower(), obj.material.lower(), obj.color_name.lower(),
                                            obj.spool_g)
                else:
                    probe_p = parse_part({"name": raw.get("name"), "part_no": raw.get("part_no", "")})
                    item_id = self._find_part(probe_p)
                    base = self._form_of(self._item(item_id)) if item_id else {}
                    obj = parse_part({**base, **raw})
                    key = (obj.name.lower(), obj.part_no.lower())
                where = _clean(raw.get("where"), 40)
                if not where:
                    raise StockError(Msg("stock.err.location"))
                qty = parse_qty(raw.get("qty"), allow_zero=True)
            except StockError as exc:
                res.update(status="error", error=exc.msg)
                out.append(res)
                continue
            k = key + (where.lower(),)
            if k in seen:
                res.update(status="error", error=Msg("stock.err.import_twice", line=seen[k]))
                out.append(res)
                continue
            seen[k] = line
            loc_id = self.location_by_name(where)
            text = obj.text()
            changes: List[str] = []
            if item_id:
                item = self._item(item_id)
                new_vals = self._values(obj)
                changes = [c for c, v in new_vals.items() if (item.get(c) if c != "fits" else item["fits"] or "[]") != v
                           and not (item.get(c) in (None, "") and v in (None, ""))]
            have = self.qty(item_id, loc_id) if item_id and loc_id else None
            level = self.db.one("SELECT 1 FROM stock_levels WHERE item_id = ? AND location_id = ?",
                                (item_id, loc_id)) if item_id and loc_id else None
            if not item_id or not level:
                status = "new"
            elif changes or have != qty:
                status = "changed"
            else:
                status = "same"
            res.update(status=status, text=text, where=where, new_where=loc_id is None, qty=qty, before=have,
                       changes=changes, item_id=item_id)
            out.append(res)
        return out

    def stage_import(self, user: str, tab: str, rows: Sequence[Tuple[int, Dict[str, Any]]], note: str = "") -> int:
        """Keep a read file until it is saved (or thrown away); gives the batch."""
        self.db.execute("DELETE FROM stock_batches WHERE state = 'pending' AND (user = ? OR at < ?)",
                        (user, (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="seconds")))
        return int(self.db.execute(
            "INSERT INTO stock_batches (at, user, kind, state, summary, data) VALUES (?, ?, 'import', 'pending', ?, ?)",
            (now_iso(), user, json.dumps({"tab": tab, "note": note}),
             json.dumps({"tab": tab, "rows": [[line, raw] for line, raw in rows]}))).lastrowid)

    def pending(self, user: str, batch_id: Any) -> Tuple[str, List[Tuple[int, Dict[str, Any]]], Dict[str, Any]]:
        try:
            b = self.db.one("SELECT * FROM stock_batches WHERE id = ? AND state = 'pending' AND kind = 'import'",
                            (int(batch_id),))
        except (TypeError, ValueError):
            b = None
        if b is None or b["user"] != user:
            raise StockError(Msg("stock.err.import_gone"))
        data = json.loads(b["data"])
        return data["tab"], [(int(line), raw) for line, raw in data["rows"]], json.loads(b["summary"] or "{}")

    def drop_pending(self, user: str, batch_id: Any) -> None:
        self.pending(user, batch_id)
        self.db.execute("DELETE FROM stock_batches WHERE id = ?", (int(batch_id),))

    def apply_import(self, user: str, batch_id: Any) -> Dict[str, int]:
        """Save a staged import. Rows with errors are skipped. Everything in one transaction; the batch keeps what
        is needed to undo it."""
        tab, rows, summary = self.pending(user, batch_id)
        bid = int(batch_id)
        counts = {"new": 0, "changed": 0, "same": 0, "error": 0}
        undo: Dict[str, Any] = {"before": {}, "created": [], "created_locs": [], "new_levels": []}
        with self.db.transaction(immediate=True):
            for r in self.plan_import(tab, rows):
                counts[r["status"]] += 1
                if r["status"] in ("error", "same"):
                    continue
                raw = r["raw"]
                loc_id = self.location_by_name(r["where"])
                if loc_id is None:
                    loc_id = self.add_location(r["where"])
                    undo["created_locs"].append(loc_id)
                item_id = r["item_id"]
                if tab == "filament":
                    base = self._form_of(self._item(item_id)) if item_id else {}
                    obj: Any = parse_filament({**base, **raw})
                else:
                    base = self._form_of(self._item(item_id)) if item_id else {}
                    obj = parse_part({**base, **raw})
                vals = self._values(obj)
                now = now_iso()
                if item_id:
                    item = self._item(item_id)
                    if r["changes"] and str(item_id) not in undo["before"]:
                        undo["before"][str(item_id)] = {c: item[c] for c in self.SNAP}
                    sets = ", ".join(f"{c} = ?" for c in vals)
                    self.db.execute(f"UPDATE stock_items SET {sets}, updated_at = ? WHERE id = ?",
                                    (*vals.values(), now, item_id))
                else:
                    cols = ["kind"] + list(vals) + ["created_at", "updated_at"]
                    item_id = int(self.db.execute(
                        f"INSERT INTO stock_items ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                        ("filament" if tab == "filament" else "part", *vals.values(), now, now)).lastrowid)
                    undo["created"].append(item_id)
                self.remember_item(obj)
                if self.db.one("SELECT 1 FROM stock_levels WHERE item_id = ? AND location_id = ?",
                               (item_id, loc_id)) is None:
                    undo["new_levels"].append([item_id, loc_id])
                self._set_qty(user, item_id, loc_id, r["qty"], "import", bid)
            summary.update(counts)
            undo["moves"] = self._batch_moves(bid)
            self.db.execute("UPDATE stock_batches SET state = 'done', at = ?, summary = ?, data = ? WHERE id = ?",
                            (now_iso(), json.dumps(summary), json.dumps(undo), bid))
        return counts

    def _has_item_column(self, name: str) -> bool:
        return any(r["name"] == name for r in self.db.all("PRAGMA table_info(stock_items)"))

    def batches(self, limit: int = 20) -> List[Dict[str, Any]]:
        out = []
        # A removal is stored as a 'count' with action 'remove' (migration 54), and shown as its own kind
        for r in self.db.all("SELECT id, at, user, COALESCE(action, kind) AS kind, state, summary FROM stock_batches "
                             "WHERE state != 'pending' ORDER BY id DESC LIMIT ?", (limit,)):
            d = dict(r)
            d["summary"] = json.loads(d["summary"] or "{}")
            out.append(d)
        return out

    def _batch_moves(self, batch_id: int) -> int:
        """How many movements a batch made (its own, not the undo's)."""
        return int(self.db.one("SELECT COUNT(*) AS n FROM stock_moves WHERE batch_id = ? AND kind != 'undo'",
                               (batch_id,))["n"])

    def undo_batch(self, user: str, batch_id: Any) -> Dict[str, Any]:
        """Undo an import or a count: its movements backwards, the items' fields as they were, and what it made
        (items, locations) removed again when empty. All or nothing: if the stock has changed so it cannot be done,
        nothing changes."""
        try:
            b = self.db.one("SELECT * FROM stock_batches WHERE id = ?", (int(batch_id),))
        except (TypeError, ValueError):
            b = None
        if b is None or b["state"] != "done":
            raise StockError(Msg("stock.err.batch_undo"))
        data = json.loads(b["data"] or "{}")
        try:
            with self.db.transaction(immediate=True):
                # Retention may have deleted some of the batch's movements (stock_moves older than the set days).
                # Then the counts cannot go back as they were, so nothing is undone (quality review 2026-12-09).
                if self._batch_moves(b["id"]) < int(data.get("moves") or 0):
                    raise StockError(Msg("stock.err.batch_changed"))
                if b["action"] == "remove":
                    # The items and rows first, as they were (an id taken since by a new item: nothing is undone)
                    for iid, it in (data.get("items") or {}).items():
                        if self.db.one("SELECT 1 FROM stock_items WHERE id = ?", (int(iid),)) is not None:
                            raise StockError(Msg("stock.err.batch_changed"))
                        cols = [c for c in it if self._has_item_column(c)]
                        self.db.execute(f"INSERT INTO stock_items ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                                        [it[c] for c in cols])
                    for item_id, loc_id in data.get("levels") or []:
                        self._location(loc_id)
                        self.db.execute("INSERT INTO stock_levels (item_id, location_id, qty) VALUES (?, ?, 0)",
                                        (item_id, loc_id))
                for m in self.db.all("""SELECT * FROM stock_moves WHERE batch_id = ? AND undone = 0 AND kind != 'undo'
                                        ORDER BY id DESC""", (b["id"],)):
                    if self.db.one("SELECT 1 FROM stock_items WHERE id = ?", (m["item_id"],)) is None:
                        raise StockError(Msg("stock.err.batch_changed"))
                    self._apply(user, m["item_id"], m["to_loc"], m["from_loc"], m["qty"], "undo", undo_of=m["id"],
                                batch=b["id"])
                    self.db.execute("UPDATE stock_moves SET undone = 1 WHERE id = ?", (m["id"],))
                for iid, before in (data.get("before") or {}).items():
                    sets = ", ".join(f"{c} = ?" for c in before)
                    self.db.execute(f"UPDATE stock_items SET {sets}, updated_at = ? WHERE id = ?",
                                    (*before.values(), now_iso(), int(iid)))
                for item_id, loc_id in data.get("new_levels") or []:
                    self.db.execute("DELETE FROM stock_levels WHERE item_id = ? AND location_id = ? AND qty = 0",
                                    (item_id, loc_id))
                for iid in data.get("created") or []:
                    if not self.db.one("SELECT 1 FROM stock_levels WHERE item_id = ?", (iid,)):
                        self.db.execute("DELETE FROM stock_items WHERE id = ?", (iid,))
                for lid in data.get("created_locs") or []:
                    if not self.db.one("SELECT 1 FROM stock_levels WHERE location_id = ?", (lid,)):
                        self.db.execute("DELETE FROM stock_locations WHERE id = ?", (lid,))
                self.db.execute("UPDATE stock_batches SET state = 'undone' WHERE id = ?", (b["id"],))
        except StockError as exc:
            if exc.msg.key == "stock.err.too_few":
                raise StockError(Msg("stock.err.batch_changed")) from None
            raise
        except sqlite3.IntegrityError:
            raise StockError(Msg("stock.err.batch_changed")) from None
        self._went_low = []  # an undo is not news
        out = dict(b)
        out["kind"] = b["action"] or b["kind"]
        return out

    def rows(self, *, q: str = "", locs: Sequence[str] = (), materials: Sequence[str] = (),
             makers: Sequence[str] = (), colors: Sequence[str] = (), low: bool = False,
             item: Optional[int] = None) -> Dict[str, Any]:
        """The rows (item × location) for the list, with counts per filter value. The counts for a group are
        calculated with the other groups' filters on, so they say how many rows a click gives.
        """
        all_rows = [dict(r) for r in self.db.all(
            """SELECT i.id AS item_id, i.maker, i.material, i.color_name, i.color_hex, i.spool_g, i.low_below,
                      i.supplier, i.part_no, i.price, i.order_up_to, i.note,
                      l.id AS loc_id, l.name AS loc_name, l.area, s.qty
               FROM stock_levels s JOIN stock_items i ON i.id = s.item_id JOIN stock_locations l ON l.id = s.location_id
               WHERE i.kind = 'filament' AND (? IS NULL OR i.id = ?)
               ORDER BY lower(i.material), lower(i.maker), lower(i.color_name), i.spool_g, l.sort, l.name""", (item, item))]
        for r in all_rows:
            r["state"] = "empty" if r["qty"] == 0 else ("low" if r["low_below"] is not None and r["qty"] < r["low_below"]
                                                        else "ok")
        words = [w.lower() for w in q.split() if w]
        sel = {"loc": {str(x) for x in locs}, "material": {x.lower() for x in materials},
               "maker": {x.lower() for x in makers}, "color": {x.lower() for x in colors}}
        key = {"loc": lambda r: str(r["loc_id"]), "material": lambda r: r["material"].lower(),
               "maker": lambda r: r["maker"].lower(), "color": lambda r: r["color_name"].lower()}

        def text_ok(r: Dict[str, Any]) -> bool:
            hay = " ".join(str(r[k] or "") for k in ("maker", "material", "color_name", "loc_name")).lower()
            return all(w in hay for w in words)

        def ok(r: Dict[str, Any], skip: str = "") -> bool:
            if not text_ok(r) or (low and skip != "low" and r["state"] == "ok"):
                return False
            return all(not v or g == skip or key[g](r) in v for g, v in sel.items())

        shown = [r for r in all_rows if ok(r)]
        facets: Dict[str, List[Dict[str, Any]]] = {}
        for g in ("loc", "material", "maker", "color"):
            seen: Dict[str, Dict[str, Any]] = {}
            for r in all_rows:
                k = key[g](r)
                label = {"loc": r["loc_name"], "material": r["material"], "maker": r["maker"],
                         "color": r["color_name"]}[g]
                e = seen.setdefault(k, {"value": str(r["loc_id"]) if g == "loc" else label, "label": label,
                                        "hex": r["color_hex"], "n": 0, "on": k in sel[g]})
                if ok(r, g):
                    e["n"] += r["qty"]
            facets[g] = list(seen.values()) if g == "loc" else sorted(seen.values(), key=lambda e: e["label"].lower())
        n_low = sum(1 for r in all_rows if r["state"] != "ok" and ok(r, "low"))
        return {"rows": shown, "facets": facets, "n_low": n_low,
                "spools": sum(r["qty"] for r in shown), "grams": sum(r["qty"] * (r["spool_g"] or 0) for r in shown),
                "active": sum(len(v) for v in sel.values()) + (1 if low else 0), "total_rows": len(all_rows)}

    def part_rows(self, *, q: str = "", locs: Sequence[str] = (), fits: Sequence[str] = (),
                  low: bool = False, kinds: Sequence[str] = (), item: Optional[int] = None) -> Dict[str, Any]:
        """Spare parts (L2) like ``rows``. The "Fits" filter shows the parts for the model, also those that fit
        all.
        """
        all_rows = [dict(r) for r in self.db.all(
            """SELECT i.id AS item_id, i.name, i.part_no, i.fits, i.note, i.low_below, COALESCE(i.category, 'part') AS category,
                      i.type, i.supplier, i.unit, i.price, i.order_up_to,
                      l.id AS loc_id, l.name AS loc_name, l.area, s.qty
               FROM stock_levels s JOIN stock_items i ON i.id = s.item_id JOIN stock_locations l ON l.id = s.location_id
               WHERE i.kind = 'part' AND (? IS NULL OR i.id = ?)
               ORDER BY lower(i.name), lower(COALESCE(i.part_no, '')), l.sort, l.name""", (item, item))]
        for r in all_rows:
            try:
                r["fits"] = [str(m) for m in json.loads(r["fits"] or "[]")]
            except ValueError:
                r["fits"] = []
            r["state"] = "empty" if r["qty"] == 0 else ("low" if r["low_below"] is not None and r["qty"] < r["low_below"]
                                                        else "ok")
        words = [w.lower() for w in q.split() if w]
        sel_loc, sel_fit, sel_kind = {str(x) for x in locs}, {x.lower() for x in fits}, {x.lower() for x in kinds}

        def ok(r: Dict[str, Any], skip: str = "") -> bool:
            hay = " ".join([r["name"], r["part_no"] or "", r["note"] or "", r["loc_name"], r["type"] or "",
                            r["supplier"] or "", r["category"]] + r["fits"]).lower()
            if not all(w in hay for w in words):
                return False
            if low and skip != "low" and r["state"] == "ok":
                return False
            if sel_loc and skip != "loc" and str(r["loc_id"]) not in sel_loc:
                return False
            if sel_fit and skip != "fits" and r["fits"] and not sel_fit & {m.lower() for m in r["fits"]}:
                return False
            if sel_kind and skip != "kind" and r["category"].lower() not in sel_kind:
                return False
            return True

        shown = [r for r in all_rows if ok(r)]
        locs_f: Dict[str, Dict[str, Any]] = {}
        models: Dict[str, Dict[str, Any]] = {}
        kinds_f: Dict[str, Dict[str, Any]] = {}
        for r in all_rows:
            e = locs_f.setdefault(str(r["loc_id"]), {"value": str(r["loc_id"]), "label": r["loc_name"], "n": 0,
                                                     "on": str(r["loc_id"]) in sel_loc})
            if ok(r, "loc"):
                e["n"] += r["qty"]
            k = kinds_f.setdefault(r["category"].lower(), {"value": r["category"], "label": r["category"], "n": 0,
                                                            "on": r["category"].lower() in sel_kind})
            if ok(r, "kind"):
                k["n"] += r["qty"]
            for m in r["fits"]:
                models.setdefault(m.lower(), {"value": m, "label": m, "n": 0, "on": m.lower() in sel_fit})
        for r in all_rows:
            if ok(r, "fits"):
                for k, e in models.items():
                    if not r["fits"] or k in {m.lower() for m in r["fits"]}:
                        e["n"] += r["qty"]
        n_low = sum(1 for r in all_rows if r["state"] != "ok" and ok(r, "low"))
        order = {c: i for i, c in enumerate(CATEGORIES)}
        return {"rows": shown, "facets": {"kind": sorted(kinds_f.values(), key=lambda e: (order.get(e["value"], 9),
                                                                                           e["label"].lower())),
                                          "loc": list(locs_f.values()),
                                          "fits": sorted(models.values(), key=lambda e: e["label"].lower())},
                # Parts are counted in different units (metres, packs …): summed only when the rows shown share one
                "n_low": n_low, "count": sum(r["qty"] for r in shown), "lines": len(shown),
                "units": sorted({_unit_key(r.get("unit")) for r in shown}),
                "active": len(sel_loc) + len(sel_fit) + len(sel_kind) + (1 if low else 0), "total_rows": len(all_rows)}

    def fits_models(self) -> set:
        """The printer models named in any item's "Fits" (also models no longer in the farm)."""
        out = set()
        for r in self.db.all("SELECT DISTINCT fits FROM stock_items WHERE kind = 'part' AND fits IS NOT NULL"):
            try:
                out |= {str(m) for m in json.loads(r["fits"] or "[]")}
            except ValueError:
                pass
        return out

    def existing_parts(self) -> Dict[str, Dict[str, int]]:
        out: Dict[str, Dict[str, int]] = {}
        for r in self.db.all("""SELECT i.name, i.part_no, s.location_id, s.qty FROM stock_items i
                                JOIN stock_levels s ON s.item_id = i.id WHERE i.kind = 'part'"""):
            k = "|".join((" ".join(r["name"].split()).lower(), (r["part_no"] or "").lower()))
            out.setdefault(k, {})[str(r["location_id"])] = r["qty"]
        return out

    def existing_part_units(self) -> Dict[str, str]:
        """The unit of each part (the same keys as ``existing_parts``), so Add can say "2 metres → 6 metres";
        "" for no unit or pieces, which the page shows as pcs."""
        out: Dict[str, str] = {}
        for r in self.db.all("SELECT name, part_no, unit FROM stock_items WHERE kind = 'part'"):
            u = " ".join(str(r["unit"] or "").split())
            out["|".join((" ".join(r["name"].split()).lower(), (r["part_no"] or "").lower()))] = u if _unit_key(u) else ""
        return out

    def get_move(self, move_id: int) -> Dict[str, Any]:
        return dict(self.db.one("SELECT * FROM stock_moves WHERE id = ?", (move_id,)))

    def history(self, since: Optional[str] = None, until: Optional[str] = None, limit: int = 500) -> List[Dict[str, Any]]:
        sql, args = "SELECT * FROM stock_moves WHERE 1 = 1", []  # type: str, List[Any]
        if since:
            sql += " AND at >= ?"
            args.append(since)
        if until:
            sql += " AND at < ?"
            args.append(until)
        return [dict(r) for r in self.db.all(sql + " ORDER BY id DESC LIMIT ?", (*args, limit))]

    def existing(self) -> Dict[str, Dict[str, int]]:
        """For the form: how many spools each filament type has per location, so it can say "now 2 → 6"."""
        out: Dict[str, Dict[str, int]] = {}
        for r in self.db.all("""SELECT i.maker, i.material, i.color_name, i.spool_g, s.location_id, s.qty
                                FROM stock_items i JOIN stock_levels s ON s.item_id = i.id WHERE i.kind = 'filament'"""):
            k = "|".join((r["maker"].lower(), r["material"].lower(), r["color_name"].lower(), str(r["spool_g"])))
            out.setdefault(k, {})[str(r["location_id"])] = r["qty"]
        return out


def iter_ids(values: Iterable[Any]) -> List[str]:
    return [str(v) for v in values if str(v).isdigit()]
