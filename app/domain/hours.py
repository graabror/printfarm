"""K12: operating hours per printer (tile proposal K12, operator 2026-11-26: "the app counts, with a starting
value").

- The app counts the time the printer reports printing (PRINTING), with a connection and fresh status. Pause,
  preparation
  and time without contact are not counted: what the app has not seen is not added.
- The counter uses a monotonic clock and is stored every minute and on stop, so a restart loses at most one
  minute.
- The starting value (hours the printer had before the app began counting) is entered by hand. Without a
  starting value
  only what the app has counted is shown, marked with the date the counting began (the total is then unknown).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

from app.domain.status import Connection, Freshness, PrintState

SAVE_EVERY_S = 60.0
MAX_STEP_S = 10.0  # a jump in the clock (sleep, slow loop) does not count as print time


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class HoursCounter:
    def __init__(self, db: Any, manager: Any, clock: Optional[Callable[[], float]] = None) -> None:
        self.db = db
        self.manager = manager
        self.clock = clock or manager.clock
        self._last: Optional[float] = None
        self._unsaved: Dict[str, float] = {}
        self._saved_at: float = self.clock()
        self._rows: Dict[str, Dict[str, Any]] = {
            r["printer_id"]: {"counted_s": r["counted_s"], "base_hours": r["base_hours"], "since": r["since"]}
            for r in db.all("SELECT printer_id, counted_s, base_hours, since FROM printer_hours")}

    # --- lesing ------------------------------------------------------------------------------
    def get(self, pid: str) -> Dict[str, Any]:
        """{"counted_h", "base_h", "total_h" (None when the starting value is missing), "since"}."""
        r = self._rows.get(pid)  # in memory: the wall asks for every tile
        counted = (r["counted_s"] if r else 0.0) + self._unsaved.get(pid, 0.0)
        base = r["base_hours"] if r else None
        return {"counted_h": counted / 3600.0, "base_h": base,
                "total_h": (base + counted / 3600.0) if base is not None else None,
                "since": r["since"] if r else None}

    def set_base(self, pid: str, hours: Optional[float]) -> None:
        if hours is not None and not (0 <= hours <= 1_000_000):
            raise ValueError("Invalid number of hours")
        now = _now_iso()
        self.db.execute("INSERT INTO printer_hours (printer_id, counted_s, base_hours, since, updated_at) "
                        "VALUES (?, 0, ?, ?, ?) ON CONFLICT(printer_id) DO UPDATE SET base_hours = excluded.base_hours, "
                        "updated_at = excluded.updated_at", (pid, hours, now, now))
        row = self._rows.setdefault(pid, {"counted_s": 0.0, "base_hours": None, "since": now})
        row["base_hours"] = hours

    # --- telling -----------------------------------------------------------------------------
    def _printing(self, pid: str) -> bool:
        snap = self.manager.snapshot(pid)
        st = snap.get("state")
        return bool(st.known and st.value == PrintState.PRINTING and snap.connection == Connection.CONNECTED
                    and self.manager.freshness(pid) == Freshness.FRESH)

    def tick(self) -> None:
        now = self.clock()
        step = 0.0 if self._last is None else now - self._last
        self._last = now
        if 0 < step <= MAX_STEP_S:
            for pid in list(self.manager.configs):
                if self._printing(pid):
                    self._unsaved[pid] = self._unsaved.get(pid, 0.0) + step
        if now - self._saved_at >= SAVE_EVERY_S:
            self.save()

    def save(self) -> None:
        self._saved_at = self.clock()
        pending, self._unsaved = self._unsaved, {}
        now = _now_iso()
        for pid, secs in pending.items():
            if secs <= 0:
                continue
            self.db.execute("INSERT INTO printer_hours (printer_id, counted_s, base_hours, since, updated_at) "
                            "VALUES (?, ?, NULL, ?, ?) ON CONFLICT(printer_id) DO UPDATE SET "
                            "counted_s = printer_hours.counted_s + excluded.counted_s, updated_at = excluded.updated_at",
                            (pid, secs, now, now))
            row = self._rows.setdefault(pid, {"counted_s": 0.0, "base_hours": None, "since": now})
            row["counted_s"] += secs
