"""Power circuits (feature "power_circuits", off by default; docs/features/queue-and-start.md, "Power circuits").

A circuit is a fuse (10, 16 or 20 A at 230 V) and the racks that are on it. The start scheduler lets a printer on
a circuit start only when the printers on that circuit that are heating, plus the new one, stay within the limit
(80 % of the fuse unless an administrator changes it). Only heating counts: a printer that has reached its
temperatures draws far less. A printer whose status is unknown counts as heating, so that missing data gives
fewer starts, not more.

The draw per model is a built-in table that an administrator can edit; a model that is not in it counts as
1100 W. Everything is stored as one JSON value in ``settings`` (key ``power_circuits``), so it travels with the
setup file and needs no schema change.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional

from app.auth import now_iso

SETTINGS_KEY = "power_circuits"
VOLTS = 230
FUSES = (10, 16, 20)
DEFAULT_LIMIT_PCT = 80
UNKNOWN_MODEL_W = 1100
# Heating draw per model in watts (operator 2026-12-09). Rough peak figures while the bed and nozzle heat up.
DEFAULT_DRAW_W: Dict[str, int] = {
    "P1S": 1100,
    "P1P": 1100,
    "X1C": 1100,
    "H2S": 1800,
    "H2D": 2200,
    "CORE One": 240,
}
MAX_CIRCUITS = 200
_FEATURE_TTL_S = 2.0


@dataclass
class Circuit:
    id: str
    name: str
    fuse_a: int = 16
    limit_pct: int = DEFAULT_LIMIT_PCT
    racks: List[str] = field(default_factory=list)

    @property
    def fuse_w(self) -> int:
        return self.fuse_a * VOLTS

    @property
    def limit_w(self) -> int:
        return int(self.fuse_a * VOLTS * self.limit_pct / 100)

    def to_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "name": self.name, "fuse_a": self.fuse_a, "limit_pct": self.limit_pct,
                "racks": list(self.racks)}


def _circuit(d: Dict[str, Any]) -> Optional[Circuit]:
    try:
        fuse = int(d.get("fuse_a", 16))
        pct = int(d.get("limit_pct", DEFAULT_LIMIT_PCT))
        cid, name = str(d["id"]), str(d.get("name") or "").strip()
    except (KeyError, TypeError, ValueError):
        return None
    if fuse not in FUSES or not 10 <= pct <= 100 or not cid or not name:
        return None
    racks = [str(r) for r in (d.get("racks") or []) if isinstance(r, str)]
    return Circuit(cid, name[:60], fuse, pct, racks)


class CircuitError(ValueError):
    pass


class Circuits:
    """The circuits, the draw table and the check that the scheduler asks."""

    def __init__(self, db: Any, *, feature_on: Optional[Callable[[], bool]] = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.db = db
        self._feature_on = feature_on or self._read_feature
        self._clock = clock
        self._feature_cache: Optional[tuple] = None
        self.circuits: List[Circuit] = []
        self.draw_w: Dict[str, int] = {}  # the administrator's values; the rest come from DEFAULT_DRAW_W
        self.revision = 0  # goes up on every change, so the scheduler knows when to rebuild its map
        self.reload()

    # --- stored ---------------------------------------------------------------------------
    def _read_feature(self) -> bool:
        from app.features import Features
        return Features(self.db).on("power_circuits")

    def enabled(self) -> bool:
        """The feature is on. Read at most every two seconds: the scheduler asks many times a second."""
        now = self._clock()
        if self._feature_cache is None or now - self._feature_cache[0] > _FEATURE_TTL_S:
            self._feature_cache = (now, bool(self._feature_on()))
        return self._feature_cache[1]

    def forget_feature(self) -> None:
        self._feature_cache = None

    def reload(self) -> None:
        row = self.db.one("SELECT value FROM settings WHERE key = ?", (SETTINGS_KEY,))
        self.revision += 1
        self.circuits, self.draw_w = [], {}
        if row is None:
            return
        try:
            data = json.loads(row["value"])
        except (TypeError, ValueError):
            return
        if not isinstance(data, dict):
            return
        seen: set = set()
        for d in data.get("circuits") or []:
            c = _circuit(d) if isinstance(d, dict) else None
            if c is None or c.id in seen:
                continue
            c.racks = [r for r in c.racks if r not in seen]  # a rack is on one circuit only
            seen.add(c.id)
            seen.update(c.racks)
            self.circuits.append(c)
        for model, w in (data.get("draw_w") or {}).items():
            try:
                w = int(w)
            except (TypeError, ValueError):
                continue
            if isinstance(model, str) and 0 <= w <= 10000:
                self.draw_w[model[:60]] = w

    def _save(self, user: str) -> None:
        self.revision += 1
        value = json.dumps({"circuits": [c.to_dict() for c in self.circuits], "draw_w": self.draw_w})
        self.db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, "
                        "updated_by=excluded.updated_by", (SETTINGS_KEY, value, now_iso(), user))

    # --- changes (Settings › Power circuits) ----------------------------------------------
    def get(self, cid: str) -> Optional[Circuit]:
        return next((c for c in self.circuits if c.id == cid), None)

    def save_circuit(self, cid: Optional[str], *, name: str, fuse_a: int, limit_pct: int, racks: Iterable[str],
                     user: str) -> str:
        name = (name or "").strip()[:60]
        if not name:
            raise CircuitError("circuits.err.name")
        if fuse_a not in FUSES:
            raise CircuitError("circuits.err.fuse")
        if not 10 <= limit_pct <= 100:
            raise CircuitError("circuits.err.limit")
        if any(c.name.lower() == name.lower() and c.id != cid for c in self.circuits):
            raise CircuitError("circuits.err.name_taken")
        racks = list(dict.fromkeys(str(r) for r in racks if r))
        if cid is None:
            if len(self.circuits) >= MAX_CIRCUITS:
                raise CircuitError("circuits.err.too_many")
            n = 1
            ids = {c.id for c in self.circuits}
            while f"c{n}" in ids:
                n += 1
            c = Circuit(f"c{n}", name)
            self.circuits.append(c)
        else:
            c = self.get(cid)
            if c is None:
                raise CircuitError("circuits.err.unknown")
        c.name, c.fuse_a, c.limit_pct, c.racks = name, fuse_a, limit_pct, racks
        for other in self.circuits:  # a rack moves to the circuit it was last put on
            if other is not c:
                other.racks = [r for r in other.racks if r not in racks]
        self._save(user)
        return c.id

    def delete(self, cid: str, user: str) -> None:
        if self.get(cid) is None:
            raise CircuitError("circuits.err.unknown")
        self.circuits = [c for c in self.circuits if c.id != cid]
        self._save(user)

    def set_draws(self, values: Dict[str, Optional[int]], user: str) -> None:
        """model → watts; None puts the built-in value back."""
        for model, w in values.items():
            if w is None or (model in DEFAULT_DRAW_W and DEFAULT_DRAW_W[model] == w) or \
                    (model not in DEFAULT_DRAW_W and w == UNKNOWN_MODEL_W):
                self.draw_w.pop(model, None)
            else:
                if not 0 <= w <= 10000:
                    raise CircuitError("circuits.err.watts")
                self.draw_w[model] = int(w)
        self._save(user)

    # --- reading --------------------------------------------------------------------------
    def draw(self, model: Optional[str]) -> int:
        m = model or ""
        if m in self.draw_w:
            return self.draw_w[m]
        return DEFAULT_DRAW_W.get(m, UNKNOWN_MODEL_W)

    def default_draw(self, model: str) -> int:
        return DEFAULT_DRAW_W.get(model, UNKNOWN_MODEL_W)

    def of_rack(self, rack_id: Optional[str]) -> Optional[Circuit]:
        if not rack_id:
            return None
        return next((c for c in self.circuits if rack_id in c.racks), None)

    def load(self, circuit: Circuit, printers: Dict[str, Any], rack_of: Callable[[str], Optional[str]],
             hot: Iterable[str], *, without: Optional[str] = None) -> Dict[str, Any]:
        """Watts drawn now on the circuit by heating printers (``hot``), and which printers they are."""
        hot = set(hot)
        racks = set(circuit.racks)
        members = [pid for pid in printers if rack_of(pid) in racks]
        heating = [pid for pid in members if pid in hot and pid != without]
        used = sum(self.draw(getattr(printers[pid], "model", None)) for pid in heating)
        return {"used_w": used, "limit_w": circuit.limit_w, "fuse_w": circuit.fuse_w, "heating": sorted(heating),
                "printers": len(members)}
