""""To maintenance" per printer (roadmap P1, operator 2026-11-24).

- Operator and administrator turn it on and off with one click. No fields.
- Blocks only new starts: the queue and multi-start skip the printer, and the start of a job is blocked with
  the reason.
  A running print continues. Status, log and control (pause, resume, cancel) work as before.
- On the wall the printer is shown as "To maintenance", also when it is switched off. It is not on Attention
  and is not counted as free.
- Each change is logged with who and when (audit log and log per printer). The basis for P2 and P3.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from app.auth import now_iso
from app.i18n import Msg


class Maintenance:
    def __init__(self, db: Any, *, eventlog: Any = None, audit: Optional[Callable[..., None]] = None) -> None:
        self.db = db
        self.eventlog = eventlog
        self.audit = audit or (lambda *a, **k: None)
        self._cache: Dict[str, Dict[str, str]] = {r["printer_id"]: dict(r) for r in db.all("SELECT * FROM printer_maintenance")}

    def is_on(self, pid: str) -> bool:
        return pid in self._cache

    def info(self, pid: str) -> Optional[Dict[str, str]]:
        return self._cache.get(pid)

    def count(self) -> int:
        return len(self._cache)

    def set(self, pid: str, on: bool, user: str) -> bool:
        """Turn on or off. Returns True if the state changed."""
        if on == self.is_on(pid):
            return False
        if on:
            row = {"printer_id": pid, "since": now_iso(), "by_user": user}
            self.db.execute("INSERT INTO printer_maintenance (printer_id, since, by_user) VALUES (?,?,?)",
                            (pid, row["since"], user))
            self._cache[pid] = row
        else:
            self.db.execute("DELETE FROM printer_maintenance WHERE printer_id = ?", (pid,))
            self._cache.pop(pid, None)
        self.audit(user, "maintenance_on" if on else "maintenance_off", pid, None)
        if self.eventlog is not None:
            self.eventlog.add("info", "printer", Msg("log.ev.maintenance_on" if on else "log.ev.maintenance_off", user=user),
                              printer_id=pid)
        return True
