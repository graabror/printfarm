"""Stock (docs/features/stock.md, L1): filament per location, counted in whole spools.

All changes to the stock go through ``_apply``, which writes a movement in ``stock_moves`` and changes
``stock_levels`` in the same transaction. The count can never become negative (checked here and in the
database). "Undo" makes an opposite movement and marks the old one as undone. Only the person who made the
change can undo, and only for a while afterwards.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from app.auth import now_iso
from app.db import Database
from app.i18n import Msg

HEX_RE = re.compile(r"^#[0-9a-f]{6}$")
SPOOLS_G = (250, 500, 750, 1000, 2000, 3000, 5000)
REASONS = ("used", "scrapped", "wet", "other")
UNDO_WINDOW = timedelta(minutes=10)
MAX_QTY = 9999


class StockError(Exception):
    def __init__(self, msg: Msg) -> None:
        self.msg = msg
        super().__init__(str(msg))


@dataclass(frozen=True)
class Filament:
    maker: str
    material: str
    color_name: str
    color_hex: Optional[str]
    spool_g: int
    low_below: Optional[int]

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
    low = _int(form.get("low_below"), 0, MAX_QTY, "stock.err.low", blank=-1)
    return Filament(maker, material, _clean(form.get("color_name"), 60), hex_ or None, int(spool_g or 0), low)


def parse_part(form: Any) -> Part:
    """Spare part (L2). ``fits`` is a list of printer models; "all" or none means all."""
    name = _clean(form.get("name"), 80)
    if not name:
        raise StockError(Msg("stock.err.part_name"))
    raw = form.getlist("fits") if hasattr(form, "getlist") else (form.get("fits") or [])
    if isinstance(raw, str):
        raw = [raw]
    fits = sorted({_clean(m, 40) for m in raw if _clean(m, 40) and m != "all"}, key=str.lower)[:20]
    low = _int(form.get("low_below"), 0, MAX_QTY, "stock.err.low", blank=-1)
    note = " ".join(str(form.get("note") or "").split())[:300]
    return Part(name, _clean(form.get("part_no"), 40), tuple(fits), note, low)


def parse_qty(value: Any, *, allow_zero: bool = False) -> int:
    return int(_int(value, 0 if allow_zero else 1, MAX_QTY, "stock.err.qty") or 0)


class StockRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    # --- lokasjoner -----------------------------------------------------------------------------
    def locations(self) -> List[Dict[str, Any]]:
        rows = self.db.all("""SELECT l.id, l.name, l.sort, COALESCE(SUM(s.qty), 0) AS qty,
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

    def add_location(self, name: Any) -> int:
        name = self._check_loc_name(name)
        top = self.db.one("SELECT COALESCE(MAX(sort), 0) + 1 AS n FROM stock_locations")["n"]
        return int(self.db.execute("INSERT INTO stock_locations (name, sort) VALUES (?, ?)", (name, top)).lastrowid)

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
                item_id = int(self.db.execute(
                    """INSERT INTO stock_items (kind, maker, material, color_name, color_hex, spool_g, low_below,
                       created_at, updated_at) VALUES ('filament', ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (f.maker, f.material, f.color_name, f.color_hex, f.spool_g, f.low_below, now, now)).lastrowid)
            elif f.low_below is not None or f.color_hex:
                self.db.execute("""UPDATE stock_items SET low_below = COALESCE(?, low_below),
                                   color_hex = COALESCE(?, color_hex), updated_at = ? WHERE id = ?""",
                                (f.low_below, f.color_hex, now, item_id))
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
        self.db.execute("""UPDATE stock_items SET maker = ?, material = ?, color_name = ?, color_hex = ?, spool_g = ?,
                           low_below = ?, updated_at = ? WHERE id = ?""",
                        (f.maker, f.material, f.color_name, f.color_hex, f.spool_g, f.low_below, now_iso(), item["id"]))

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
                    """INSERT INTO stock_items (kind, name, part_no, fits, note, low_below, created_at, updated_at)
                       VALUES ('part', ?, ?, ?, ?, ?, ?, ?)""",
                    (p.name, p.part_no or None, json.dumps(list(p.fits)), p.note or None, p.low_below, now,
                     now)).lastrowid)
            elif p.low_below is not None:
                self.db.execute("UPDATE stock_items SET low_below = ?, updated_at = ? WHERE id = ?",
                                (p.low_below, now, item_id))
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
        self.db.execute("""UPDATE stock_items SET name = ?, part_no = ?, fits = ?, note = ?, low_below = ?, updated_at = ?
                           WHERE id = ?""", (p.name, p.part_no or None, json.dumps(list(p.fits)), p.note or None,
                                             p.low_below, now_iso(), item["id"]))

    def remove_row(self, item_id: Any, loc_id: Any) -> None:
        """Removes an empty row (item at a location). The item is deleted when it is no longer anywhere."""
        item, loc = self._item(item_id), self._location(loc_id)
        with self.db.transaction():
            if self.qty(item["id"], loc["id"]):
                raise StockError(Msg("stock.err.row_not_empty"))
            self.db.execute("DELETE FROM stock_levels WHERE item_id = ? AND location_id = ?", (item["id"], loc["id"]))
            self._drop_orphans()

    def _drop_orphans(self) -> None:
        self.db.execute("DELETE FROM stock_items WHERE id NOT IN (SELECT item_id FROM stock_levels)")

    # --- bevegelser -----------------------------------------------------------------------------
    def _apply(self, user: str, item_id: int, from_loc: Optional[int], to_loc: Optional[int], qty: int, kind: str,
               reason: Optional[str] = None, undo_of: Optional[int] = None) -> int:
        """Must be called inside a transaction."""
        if qty <= 0:
            raise StockError(Msg("stock.err.qty"))
        item = self._item(item_id)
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
        return int(self.db.execute(
            """INSERT INTO stock_moves (at, user, item_id, item_text, from_name, to_name, from_loc, to_loc, qty, kind,
               reason, undo_of) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (now_iso(), user, item_id, self._text(item), names.get(from_loc), names.get(to_loc), from_loc, to_loc,
             qty, kind, reason, undo_of)).lastrowid)

    def step(self, user: str, item_id: Any, loc_id: Any, delta: int) -> int:
        """− or + in the list: one whole spool out or in."""
        item, loc = self._item(item_id), self._location(loc_id)
        with self.db.transaction():
            if delta > 0:
                return self._apply(user, item["id"], None, loc["id"], 1, "in")
            return self._apply(user, item["id"], loc["id"], None, 1, "out", "used")

    def set_qty(self, user: str, item_id: Any, loc_id: Any, qty: int) -> Optional[int]:
        """Correction of the count at one location (stocktaking). Logged as "fix" with the difference."""
        item, loc = self._item(item_id), self._location(loc_id)
        with self.db.transaction():
            have = self.qty(item["id"], loc["id"])
            if qty == have:
                return None
            if qty > have:
                return self._apply(user, item["id"], None, loc["id"], qty - have, "fix")
            return self._apply(user, item["id"], loc["id"], None, have - qty, "fix")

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
        if m is None or m["user"] != user or m["undone"] or m["kind"] == "undo" or (since and m["at"] < since):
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
    def suggestions(self) -> Dict[str, List[str]]:
        def col(c: str) -> List[str]:
            return [r[0] for r in self.db.all(
                f"SELECT {c} FROM stock_items WHERE kind = 'filament' AND {c} != '' "
                f"GROUP BY lower({c}) ORDER BY {c} COLLATE NOCASE")]
        return {"maker": col("maker"), "material": col("material"), "color_name": col("color_name")}

    def rows(self, *, q: str = "", locs: Sequence[str] = (), materials: Sequence[str] = (),
             makers: Sequence[str] = (), colors: Sequence[str] = (), low: bool = False) -> Dict[str, Any]:
        """The rows (item × location) for the list, with counts per filter value. The counts for a group are
        calculated with the other groups' filters on, so they say how many rows a click gives.
        """
        all_rows = [dict(r) for r in self.db.all(
            """SELECT i.id AS item_id, i.maker, i.material, i.color_name, i.color_hex, i.spool_g, i.low_below,
                      l.id AS loc_id, l.name AS loc_name, s.qty
               FROM stock_levels s JOIN stock_items i ON i.id = s.item_id JOIN stock_locations l ON l.id = s.location_id
               WHERE i.kind = 'filament'
               ORDER BY lower(i.material), lower(i.maker), lower(i.color_name), i.spool_g, l.sort, l.name""")]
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
                  low: bool = False) -> Dict[str, Any]:
        """Spare parts (L2) like ``rows``. The "Fits" filter shows the parts for the model, also those that fit
        all.
        """
        all_rows = [dict(r) for r in self.db.all(
            """SELECT i.id AS item_id, i.name, i.part_no, i.fits, i.note, i.low_below,
                      l.id AS loc_id, l.name AS loc_name, s.qty
               FROM stock_levels s JOIN stock_items i ON i.id = s.item_id JOIN stock_locations l ON l.id = s.location_id
               WHERE i.kind = 'part' ORDER BY lower(i.name), lower(COALESCE(i.part_no, '')), l.sort, l.name""")]
        for r in all_rows:
            try:
                r["fits"] = [str(m) for m in json.loads(r["fits"] or "[]")]
            except ValueError:
                r["fits"] = []
            r["state"] = "empty" if r["qty"] == 0 else ("low" if r["low_below"] is not None and r["qty"] < r["low_below"]
                                                        else "ok")
        words = [w.lower() for w in q.split() if w]
        sel_loc, sel_fit = {str(x) for x in locs}, {x.lower() for x in fits}

        def ok(r: Dict[str, Any], skip: str = "") -> bool:
            hay = " ".join([r["name"], r["part_no"] or "", r["note"] or "", r["loc_name"]] + r["fits"]).lower()
            if not all(w in hay for w in words):
                return False
            if low and skip != "low" and r["state"] == "ok":
                return False
            if sel_loc and skip != "loc" and str(r["loc_id"]) not in sel_loc:
                return False
            if sel_fit and skip != "fits" and r["fits"] and not sel_fit & {m.lower() for m in r["fits"]}:
                return False
            return True

        shown = [r for r in all_rows if ok(r)]
        locs_f: Dict[str, Dict[str, Any]] = {}
        models: Dict[str, Dict[str, Any]] = {}
        for r in all_rows:
            e = locs_f.setdefault(str(r["loc_id"]), {"value": str(r["loc_id"]), "label": r["loc_name"], "n": 0,
                                                     "on": str(r["loc_id"]) in sel_loc})
            if ok(r, "loc"):
                e["n"] += r["qty"]
            for m in r["fits"]:
                models.setdefault(m.lower(), {"value": m, "label": m, "n": 0, "on": m.lower() in sel_fit})
        for r in all_rows:
            if ok(r, "fits"):
                for k, e in models.items():
                    if not r["fits"] or k in {m.lower() for m in r["fits"]}:
                        e["n"] += r["qty"]
        n_low = sum(1 for r in all_rows if r["state"] != "ok" and ok(r, "low"))
        return {"rows": shown, "facets": {"loc": list(locs_f.values()),
                                          "fits": sorted(models.values(), key=lambda e: e["label"].lower())},
                "n_low": n_low, "count": sum(r["qty"] for r in shown),
                "active": len(sel_loc) + len(sel_fit) + (1 if low else 0), "total_rows": len(all_rows)}

    def existing_parts(self) -> Dict[str, Dict[str, int]]:
        out: Dict[str, Dict[str, int]] = {}
        for r in self.db.all("""SELECT i.name, i.part_no, s.location_id, s.qty FROM stock_items i
                                JOIN stock_levels s ON s.item_id = i.id WHERE i.kind = 'part'"""):
            k = "|".join((" ".join(r["name"].split()).lower(), (r["part_no"] or "").lower()))
            out.setdefault(k, {})[str(r["location_id"])] = r["qty"]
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
