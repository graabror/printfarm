"""Racks and the printers' places in them.

The placement is stored as separate fields (rack, place, short name), set by the administrator. The printer's
name does not control the placement. The number of printers per rack can change; columns are either automatic
(even rows) or set per rack.

Simulated printers (fleet file) get racks in memory with the id ``sim:<name>``; they are not stored.
"""
from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, replace
from typing import Dict, List, Optional

from app.auth import now_iso
from app.db import Database
from app.i18n import Msg

SHORT_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,16}$")
MAX_LEVEL = 20  # shelves in one rack


class RackError(Exception):
    def __init__(self, msg: Msg) -> None:
        self.msg = msg
        super().__init__(str(msg))


@dataclass(frozen=True)
class Rack:
    id: str
    name: str
    sort: int = 0
    cols: Optional[int] = None  # None = automatisk jevne rader
    require_plate_clear: bool = False
    simulated: bool = False
    row_id: Optional[str] = None  # the row the rack stands in; always None while rows are switched off

    def to_dict(self) -> Dict:
        return {"id": self.id, "name": self.name, "sort": self.sort, "cols": self.cols,
                "require_plate_clear": self.require_plate_clear, "simulated": self.simulated, "row": self.row_id}


@dataclass(frozen=True)
class Row:
    """A row of racks, as they stand next to each other in the room."""
    id: str
    name: str
    sort: int = 0

    def to_dict(self) -> Dict:
        return {"id": self.id, "name": self.name}


COLOUR_KEY = "wall.group_colour"  # Settings › Racks: "off", "rack" or "row"
COLOUR_MODES = ("off", "rack", "row")
ROWS_KEY = "feature.rows"  # Settings › Features: "1" = rows are in use


def _validate(name: str, cols: Optional[int]) -> str:
    name = (name or "").strip()
    if not 1 <= len(name) <= 40:
        raise RackError(Msg("rack.err.name"))
    if cols is not None and not 1 <= cols <= 64:
        raise RackError(Msg("rack.err.cols"))
    return name


class RackRepo:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._sim: Dict[str, Rack] = {}

    # --- simulated racks (in memory only) ------------------------------------
    def add_sim(self, name: str, cols: Optional[int] = None, require_plate_clear: bool = False) -> str:
        rid = f"sim:{name}"
        if rid not in self._sim:
            self._sim[rid] = Rack(rid, name, sort=1000 + len(self._sim), cols=cols,
                                  require_plate_clear=require_plate_clear, simulated=True)
        return rid

    # --- lesing -------------------------------------------------------------
    def list(self) -> List[Rack]:
        """The racks in the order they are read everywhere: on the Status page, in lists and by "any free
        printer". With rows in use that is row by row, each row from its first rack to its last, and then
        the racks that stand in no row."""
        rows = [Rack(r["id"], r["name"], r["sort"], r["cols"], bool(r["require_plate_clear"]))
                for r in self.db.all("SELECT * FROM racks ORDER BY sort, name")]
        racks = rows + sorted(self._sim.values(), key=lambda r: (r.sort, r.name))
        if not self.rows_on():
            return racks
        row_at = {r.id: i for i, r in enumerate(self.rows())}
        place = {m["rack_id"]: (row_at[m["row_id"]], m["sort"], m["row_id"])
                 for m in self.db.all("SELECT rack_id, row_id, sort FROM rack_row_members") if m["row_id"] in row_at}
        racks = [replace(r, row_id=place[r.id][2]) if r.id in place else r for r in racks]
        base = {r.id: i for i, r in enumerate(racks)}
        return sorted(racks, key=lambda r: (place[r.id][0], place[r.id][1], base[r.id]) if r.id in place
                      else (len(row_at), 0, base[r.id]))

    # --- a colour per row or rack on Status, full screen and the map (1.0.14, feedback #34) ------------
    def colour_mode(self) -> str:
        """"off" (the default), "rack" or "row". "row" counts as off while rows are switched off."""
        r = self.db.one("SELECT value FROM settings WHERE key = ?", (COLOUR_KEY,))
        mode = r["value"] if r and r["value"] in COLOUR_MODES else "off"
        return "off" if mode == "row" and not self.rows_on() else mode

    def set_colour_mode(self, mode: str, user: str) -> None:
        if mode not in COLOUR_MODES:
            raise RackError(Msg("racks.colour_bad"))
        self.db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
                        "updated_by = excluded.updated_by", (COLOUR_KEY, mode, now_iso(), user))

    # --- rows of racks (optional, Settings › Features) ----------------------------------------
    def rows_on(self) -> bool:
        r = self.db.one("SELECT value FROM settings WHERE key = ?", (ROWS_KEY,))
        return bool(r) and r["value"] == "1"

    def rows(self) -> List[Row]:
        return [Row(r["id"], r["name"], r["sort"]) for r in self.db.all("SELECT * FROM rack_rows ORDER BY sort, name")]

    def _row_name(self, name: str, but: str = "") -> str:
        name = (name or "").strip()
        if not 1 <= len(name) <= 40:
            raise RackError(Msg("rack.err.row_name"))
        if self.db.one("SELECT 1 FROM rack_rows WHERE name = ? AND id != ?", (name, but)):
            raise RackError(Msg("rack.err.row_exists"))
        return name

    def _need_row(self, row_id: str) -> None:
        if not self.db.one("SELECT 1 FROM rack_rows WHERE id = ?", (row_id,)):
            raise RackError(Msg("rack.err.row_not_found"))

    def create_row(self, name: str) -> str:
        name = self._row_name(name)
        row_id = "row-" + secrets.token_hex(4)
        nxt = self.db.one("SELECT COALESCE(MAX(sort), 0) + 1 AS n FROM rack_rows")["n"]
        ts = now_iso()
        self.db.execute("INSERT INTO rack_rows (id, name, sort, created_at, updated_at) VALUES (?,?,?,?,?)",
                        (row_id, name, nxt, ts, ts))
        return row_id

    def rename_row(self, row_id: str, name: str) -> None:
        self._need_row(row_id)
        self.db.execute("UPDATE rack_rows SET name = ?, updated_at = ? WHERE id = ?",
                        (self._row_name(name, row_id), now_iso(), row_id))

    def move_row(self, row_id: str, direction: int) -> None:
        self._need_row(row_id)
        ids = [r.id for r in self.rows()]
        i = ids.index(row_id)
        j = max(0, min(len(ids) - 1, i + direction))
        ids[i], ids[j] = ids[j], ids[i]
        for n, x in enumerate(ids, start=1):
            self.db.execute("UPDATE rack_rows SET sort = ? WHERE id = ?", (n, x))

    def delete_row(self, row_id: str) -> None:
        """The racks of the row stay, and stand in no row afterwards."""
        self._need_row(row_id)
        self.db.execute("DELETE FROM rack_row_members WHERE row_id = ?", (row_id,))
        self.db.execute("DELETE FROM rack_rows WHERE id = ?", (row_id,))

    def _members(self, row_id: str) -> List[str]:
        return [m["rack_id"] for m in self.db.all("SELECT rack_id FROM rack_row_members WHERE row_id = ? "
                                                  "ORDER BY sort, rack_id", (row_id,))]

    def _number_row(self, row_id: str, ids: List[str]) -> None:
        for n, rid in enumerate(ids, start=1):
            self.db.execute("UPDATE rack_row_members SET sort = ? WHERE rack_id = ? AND row_id = ?", (n, rid, row_id))

    def set_row(self, rack_id: str, row_id: Optional[str]) -> None:
        """Put the rack last in the row, or take it out of its row (``row_id`` None)."""
        if self.get(rack_id) is None:
            raise RackError(Msg("rack.err.not_found"))
        if row_id:
            self._need_row(row_id)
        old = self.db.one("SELECT row_id FROM rack_row_members WHERE rack_id = ?", (rack_id,))
        if old and old["row_id"] == row_id:
            return
        self.db.execute("DELETE FROM rack_row_members WHERE rack_id = ?", (rack_id,))
        if old:
            self._number_row(old["row_id"], self._members(old["row_id"]))
        if row_id:
            self.db.execute("INSERT INTO rack_row_members (rack_id, row_id, sort) VALUES (?,?,?)",
                            (rack_id, row_id, len(self._members(row_id)) + 1))

    def move_in_row(self, rack_id: str, direction: int) -> None:
        m = self.db.one("SELECT row_id FROM rack_row_members WHERE rack_id = ?", (rack_id,))
        if not m:
            raise RackError(Msg("rack.err.not_found"))
        ids = self._members(m["row_id"])
        i = ids.index(rack_id)
        j = max(0, min(len(ids) - 1, i + direction))
        ids[i], ids[j] = ids[j], ids[i]
        self._number_row(m["row_id"], ids)

    def get(self, rid: Optional[str]) -> Optional[Rack]:
        if not rid:
            return None
        if rid in self._sim:
            return self._sim[rid]
        r = self.db.one("SELECT * FROM racks WHERE id = ?", (rid,))
        return Rack(r["id"], r["name"], r["sort"], r["cols"], bool(r["require_plate_clear"])) if r else None

    # --- endring --------------------------------------------------------------
    def create(self, name: str, cols: Optional[int] = None, require_plate_clear: bool = False) -> str:
        name = _validate(name, cols)
        if self.db.one("SELECT 1 FROM racks WHERE name = ?", (name,)):
            raise RackError(Msg("rack.err.exists"))
        rid = "rack-" + secrets.token_hex(4)
        nxt = (self.db.one("SELECT COALESCE(MAX(sort), 0) + 1 AS n FROM racks")["n"])
        ts = now_iso()
        self.db.execute("INSERT INTO racks (id, name, sort, cols, require_plate_clear, created_at, updated_at) "
                        "VALUES (?,?,?,?,?,?,?)", (rid, name, nxt, cols, int(require_plate_clear), ts, ts))
        return rid

    def update(self, rid: str, name: str, cols: Optional[int], require_plate_clear: bool) -> None:
        if self.get(rid) is None or rid.startswith("sim:"):
            raise RackError(Msg("rack.err.not_found"))
        name = _validate(name, cols)
        other = self.db.one("SELECT id FROM racks WHERE name = ? AND id != ?", (name, rid))
        if other:
            raise RackError(Msg("rack.err.exists"))
        self.db.execute("UPDATE racks SET name=?, cols=?, require_plate_clear=?, updated_at=? WHERE id=?",
                        (name, cols, int(require_plate_clear), now_iso(), rid))

    def move(self, rid: str, direction: int) -> None:
        racks = [r for r in self.list() if not r.simulated]
        ids = [r.id for r in racks]
        if rid not in ids:
            raise RackError(Msg("rack.err.not_found"))
        i = ids.index(rid)
        j = max(0, min(len(ids) - 1, i + direction))
        ids[i], ids[j] = ids[j], ids[i]
        for n, x in enumerate(ids, start=1):
            self.db.execute("UPDATE racks SET sort = ? WHERE id = ?", (n, x))

    def delete(self, rid: str) -> None:
        if rid.startswith("sim:") or self.get(rid) is None:
            raise RackError(Msg("rack.err.not_found"))
        self.db.execute("UPDATE printers SET rack_id = NULL, position = NULL, level = NULL WHERE rack_id = ?", (rid,))
        self.set_row(rid, None)
        self.db.execute("DELETE FROM racks WHERE id = ?", (rid,))

    def _row(self, rack_id: str, level: Optional[int], without: str) -> List[str]:
        """The printers on one level of a rack (``level`` None: those without a level), in order."""
        rows = self.db.all("SELECT id FROM printers WHERE rack_id = ? AND level IS ? AND id != ? "
                           "ORDER BY COALESCE(position, 1000000), name COLLATE NOCASE", (rack_id, level, without))
        return [r["id"] for r in rows]

    def _number(self, ids: List[str]) -> None:
        for n, pid in enumerate(ids, start=1):
            self.db.execute("UPDATE printers SET position = ? WHERE id = ?", (n, pid))

    def place(self, printer_id: str, rack_id: Optional[str], position: Optional[int], short_name: Optional[str],
              level: Optional[int] = None) -> None:
        """Set the rack, level, place and short name for a registered printer.

        The printers on a level stand close together: ``position`` is the place in the row the printer is put
        in (the others move along), and no place gives the end of the row. The row the printer leaves closes up.
        ``level`` is the shelf, 1 = the bottom one; None is a rack without levels.
        """
        if rack_id and (rack_id.startswith("sim:") or self.get(rack_id) is None):
            raise RackError(Msg("rack.err.not_found"))
        if position is not None and not 1 <= position <= 999:
            raise RackError(Msg("rack.err.position"))
        if level is not None and not 1 <= level <= MAX_LEVEL:
            raise RackError(Msg("rack.err.level"))
        short_name = (short_name or "").strip() or None
        if short_name and not SHORT_RE.match(short_name):
            raise RackError(Msg("rack.err.short"))
        old = self.db.one("SELECT rack_id, level FROM printers WHERE id = ?", (printer_id,))
        if not rack_id:
            self.db.execute("UPDATE printers SET rack_id = NULL, position = NULL, level = NULL, short_name = ?, "
                            "updated_at = ? WHERE id = ?", (short_name, now_iso(), printer_id))
        else:
            row = self._row(rack_id, level, printer_id)
            row.insert(len(row) if position is None else min(position - 1, len(row)), printer_id)
            self.db.execute("UPDATE printers SET rack_id = ?, level = ?, short_name = ?, updated_at = ? WHERE id = ?",
                            (rack_id, level, short_name, now_iso(), printer_id))
            self._number(row)
        if old and old["rack_id"] and (old["rack_id"], old["level"]) != (rack_id, level):
            self._number(self._row(old["rack_id"], old["level"], printer_id))
