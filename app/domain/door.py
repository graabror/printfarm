"""The door as the ready signal (docs/features/door-ready.md, design: docs/design/door-ready.md).

A door opened and then closed on a finished printer means the plate has been cleared. Optional, per printer type
and per printer, off by default, and only for models where the door was measured (Bambu "stat",
``app/adapters/bambu/codec.py`` DOOR_MODELS).

What a cleared plate does:
- the send warning "Has the part been removed?" is not shown while the printer stays finished;
- after a failed, cancelled or early-stopped job from the app, the hold is released when the undo window has
  passed (30 s). Other holds (an unresolved start, failed transfers, another print) still need a person.

Nothing starts because of the door. The state lives in the ``settings`` table, so it survives a restart.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Dict, Optional

from app.adapters.bambu.codec import DOOR_MODELS
from app.auth import now_iso
from app.domain.status import PrintState, PrinterSnapshot
from app.i18n import Msg

if TYPE_CHECKING:  # pragma: no cover
    from app.domain.jobs import JobService

log = logging.getLogger(__name__)

SETTINGS_KEY = "door_ready"  # {"models": [...], "printers": {pid: "on" | "off"}}
CLEARS_KEY = "door_clears"  # {pid: clear}, the plates cleared by the door and not yet followed by a new start
UNDO_S = 30.0  # operator 2026-12-08: longer than the 10 s of a tap, so the person at the printer can turn round
DOOR_USER = "door"
# A cycle counts only while the printer shows a print that has ended.
ENDED = frozenset({PrintState.FINISHED, PrintState.FAILED, PrintState.STOPPED})
# Holds a door cycle releases: the previous job from the app failed, was cancelled or stopped right after the
# start (operator 2026-12-08). A hold that says nothing about the plate (an unresolved start, failed transfers,
# another print, lost contact) still needs a person.
RELEASES = frozenset({"hold.outcome_failed", "hold.outcome_cancelled", "hold.stopped_early"})
# A print that starts again ends the cleared plate.
RUNNING = frozenset({PrintState.PREPARING, PrintState.PRINTING, PrintState.PAUSED, PrintState.BUSY})
# What the printer showed when the door cleared the plate. If it later shows something else, a print has run
# that the app did not see (the app was down or the printer out of contact), and the clear no longer holds.
IDENTITY = ("state", "job_name", "job_file", "plate")


def offered(model: str) -> bool:
    return model in DOOR_MODELS


@dataclass
class _Track:
    session: int = -1
    door: Optional[bool] = None  # None = not known in this session
    ended_since: Optional[float] = None  # monotonic time the printer was first seen ended in this session
    opened: Optional[float] = None
    opened_wall: Optional[datetime] = None


@dataclass
class DoorSettings:
    models: set = field(default_factory=set)
    printers: Dict[str, str] = field(default_factory=dict)  # pid → "on" | "off"; missing = as the model

    def to_json(self) -> str:
        return json.dumps({"models": sorted(self.models), "printers": self.printers})

    @staticmethod
    def parse(raw: Optional[str]) -> "DoorSettings":
        try:
            d = json.loads(raw or "{}")
            models = {str(m) for m in d.get("models") or [] if offered(str(m))}
            printers = {str(k): v for k, v in (d.get("printers") or {}).items() if v in ("on", "off")}
            return DoorSettings(models, printers)
        except (ValueError, TypeError, AttributeError):
            return DoorSettings()


class DoorWatch:
    def __init__(self, jobs: "JobService") -> None:
        self.jobs = jobs
        self.db = jobs.db
        self.manager = jobs.manager
        self._track: Dict[str, _Track] = {}
        self.settings = self._load_settings()
        self.clears: Dict[str, Dict[str, Any]] = self._load_clears()
        self.manager.add_listener(self.on_status)

    # --- settings --------------------------------------------------------------------------
    def _load_settings(self) -> DoorSettings:
        r = self.db.one("SELECT value FROM settings WHERE key = ?", (SETTINGS_KEY,))
        return DoorSettings.parse(r["value"] if r else None)

    def _save(self, key: str, value: str, user: str) -> None:
        self.db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, "
                        "updated_by=excluded.updated_by", (key, value, now_iso(), user))

    def set_model(self, model: str, on: bool, user: str) -> None:
        if not offered(model):
            raise ValueError(model)
        (self.settings.models.add if on else self.settings.models.discard)(model)
        self._save(SETTINGS_KEY, self.settings.to_json(), user)
        self.jobs._audit(user, "door_model_on" if on else "door_model_off", model, None)

    def set_printer(self, pid: str, value: str, user: str) -> None:
        """value: "model" (follow the printer type), "on" or "off"."""
        if value not in ("model", "on", "off"):
            raise ValueError(value)
        if value == "model":
            self.settings.printers.pop(pid, None)
        else:
            self.settings.printers[pid] = value
        self._save(SETTINGS_KEY, self.settings.to_json(), user)
        self.jobs._audit(user, f"door_printer_{value}", pid, None)
        if pid in self.manager.configs:
            self.manager.refresh(pid)

    def choice(self, pid: str) -> str:
        return self.settings.printers.get(pid, "model")

    def enabled(self, pid: str) -> bool:
        cfg = self.manager.configs.get(pid)
        if cfg is None or not offered(cfg.model):
            return False
        own = self.settings.printers.get(pid)
        return own == "on" if own else cfg.model in self.settings.models

    # --- the cleared plates ---------------------------------------------------------------
    def _load_clears(self) -> Dict[str, Dict[str, Any]]:
        r = self.db.one("SELECT value FROM settings WHERE key = ?", (CLEARS_KEY,))
        try:
            d = json.loads(r["value"]) if r else {}
            return d if isinstance(d, dict) else {}
        except ValueError:
            return {}

    def _store_clears(self) -> None:
        self._save(CLEARS_KEY, json.dumps(self.clears), "system")

    def _now(self) -> datetime:
        return datetime.now(timezone.utc)

    def cleared(self, pid: str) -> Optional[Dict[str, Any]]:
        """The plate was cleared by the door since the printer last started a print (and the door is on)."""
        c = self.clears.get(pid)
        return c if c is not None and self.enabled(pid) else None

    def undo_open(self, pid: str) -> bool:
        c = self.clears.get(pid)
        return bool(c and not c.get("applied") and self._now() < datetime.fromisoformat(c["undo_until"]))

    # --- following the door -----------------------------------------------------------------
    @staticmethod
    def _shown(snap: PrinterSnapshot) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for name in IDENTITY:
            f = snap.get(name)
            if f.known and f.value is not None:
                out[name] = f.value.value if isinstance(f.value, PrintState) else f.value
        return out

    def _stale(self, pid: str, c: Dict[str, Any], snap: PrinterSnapshot, sv: Any) -> bool:
        if sv in RUNNING:
            return True  # a new print: the cleared plate is used
        if not self.enabled(pid):
            return True  # the door was turned off for this printer
        if sv is not None and sv not in ENDED:
            return False  # idle, offline, unknown: nothing to compare with
        # A different ended print than at clear time: something ran while the app did not see it.
        shown = self._shown(snap)
        return any(k in c and k in shown and shown[k] != c[k] for k in IDENTITY)

    def on_status(self, pid: str, snap: PrinterSnapshot) -> None:
        state = snap.get("state")
        sv = state.value if state.known else None
        c = self.clears.get(pid)
        if c is not None and self._stale(pid, c, snap, sv):
            del self.clears[pid]
            self._store_clears()
        if not self.enabled(pid):
            self._track.pop(pid, None)
            return
        tr = self._track.setdefault(pid, _Track())
        if tr.session != snap.session:  # a new connection: the door's past is not known
            self._track[pid] = tr = _Track(session=snap.session)
        now = self.manager.clock()
        door = snap.get("door_open")
        is_open = door.value if door.known and isinstance(door.value, bool) else None
        if sv not in ENDED:
            tr.ended_since, tr.opened, tr.door = None, None, is_open
            return
        was_ended = tr.ended_since is not None
        if not was_ended:
            tr.ended_since = now
        prev, tr.door = tr.door, is_open
        if is_open is None:
            tr.opened = None
        elif prev is False and is_open:
            # Only an opening that starts after the print had ended, seen in an earlier message, counts.
            if was_ended:
                tr.opened, tr.opened_wall = now, self.manager.wall()
        elif prev is True and not is_open and tr.opened is not None:
            open_s = now - tr.opened
            opened_wall = tr.opened_wall
            tr.opened = None
            if open_s >= self.jobs.scheduler.rules.door_open_min_s:
                self._cleared(pid, sv, open_s, opened_wall, self._shown(snap))

    def _cleared(self, pid: str, state: PrintState, open_s: float, opened_wall: Optional[datetime],
                 shown: Dict[str, Any]) -> None:
        job = self.jobs.last_start_attempt(pid)
        now = self._now()
        local = (opened_wall or now).astimezone()
        closed = now.astimezone()
        self.clears[pid] = {
            "at": now.isoformat(timespec="seconds"), "closed": closed.strftime("%H:%M"),
            "open_s": round(open_s), "job_id": job["id"] if job else None, "state": state.value,
            "undo_until": (now + timedelta(seconds=UNDO_S)).isoformat(), "applied": False,
        }
        # What the printer showed (IDENTITY), to notice a print the app did not see. "state" stays as above.
        self.clears[pid].update({k: v for k, v in shown.items() if k != "state"})
        self._store_clears()
        if job is not None:
            self.jobs._event(job["id"], Msg("job.ev.door_cleared", opened=local.strftime("%H:%M:%S"),
                                            closed=closed.strftime("%H:%M:%S"), s=round(open_s)))
        self.jobs._audit("system", "door_cleared", pid, str(job["id"]) if job else None)
        self.manager.refresh(pid)

    def undo(self, pid: str, user: str) -> bool:
        """Undo within the window: the plate counts as not cleared, and the hold stays."""
        if not self.undo_open(pid):
            return False
        c = self.clears.pop(pid)
        self._store_clears()
        if c.get("job_id"):
            self.jobs._event(c["job_id"], Msg("job.ev.door_undone", user=user))
        self.jobs._audit(user, "door_undone", pid, str(c["job_id"]) if c.get("job_id") else None)
        self.manager.refresh(pid)
        return True

    def tick(self) -> None:
        """After the undo window: release a hold the door may release."""
        changed = False
        for pid, c in list(self.clears.items()):
            if not self.enabled(pid):
                # Turned off for the printer or its type within the undo window: the clear goes, and with it the
                # release (final code review 2026-12-08).
                self.clears.pop(pid)
                changed = True
                continue
            if c.get("applied") or self._now() < datetime.fromisoformat(c["undo_until"]):
                continue
            c["applied"] = True
            changed = True
            try:
                self._release(pid, c)
            except Exception:  # noqa: BLE001  one printer must not stop the others
                log.warning("Door release failed for %s", pid, exc_info=True)
            if pid in self.manager.configs:
                self.manager.refresh(pid)
        if changed:
            self._store_clears()

    def _release(self, pid: str, c: Dict[str, Any]) -> None:
        if self.jobs.requests._own_hold(pid) is not None:
            return  # a hold of the queue's own (transfers, another print, lost contact): a person decides
        hold = self.jobs.hold_reason(pid)
        if hold is None or hold.key not in RELEASES:
            return
        job = self.jobs.last_start_attempt(pid)
        if job is None or job.get("released_by"):
            return
        self.db.execute("UPDATE jobs SET released_by = ? WHERE id = ? AND released_by IS NULL", (DOOR_USER, job["id"]))
        self.jobs._event(job["id"], Msg("job.ev.door_released"))
        self.jobs._audit("system", "printer_released_door", pid, str(job["id"]))
        c["released"] = job["id"]
