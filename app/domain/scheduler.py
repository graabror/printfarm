"""Start scheduler (milestone C, part 2): staggered start so that the power grid is not overloaded.

All starts in the app go through the scheduler: single jobs, multi-start and later the queue. A start is sent
only when **all rules that are turned on** allow it (the operator's decision 2026-11-24):

1. **Batches (global):** at most N starts within X minutes. N starts go at once; the next goes when the
   oldest of them is X minutes old.
2. **Per rack (group/power circuit):** the same rule with its own N and X, counted only for the printers in
   the rack.
3. **Heating:** at most N printers heating at the same time. A printer counts as heating from the start
   request
   until the status shows printing with the bed and nozzle near the target. Unknown status counts as heating, so that errors give
   fewer starts, not more.

The times are measured with the monotonic clock. After a restart the starts from the last hour are fetched
from the job history, so that a restart does not open for a new batch at once.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple

from app.auth import now_iso
from app.db import Database
from app.domain.status import Connection, Freshness, PrintState
from app.i18n import Msg

if TYPE_CHECKING:  # pragma: no cover
    from app.domain.manager import StatusManager

HEAT_WINDOW_S = 45 * 60  # a start older than this no longer counts as heating
NOZZLE_MARGIN, BED_MARGIN = 5.0, 3.0
SETTINGS_KEY = "start_rules"


@dataclass
class GroupRule:
    on: bool = False
    n: int = 2
    gap_min: float = 2.0


@dataclass
class StartRules:
    batch_on: bool = True
    batch_n: int = 3
    batch_gap_min: float = 2.0
    heat_on: bool = False
    heat_n: int = 5
    max_uploads: int = 4  # transfers at the same time (draw no power, but the network and the printers have limits)
    wait_after_min: float = 5.0  # not in use since docs/features/queue-and-start.md (K1); kept for stored rules
    transfer_tries: int = 3  # the background queue: attempts before the printer is held
    # A send that still waits for its printer after this long is cancelled (0 = never). Waiting for the start
    # rules does not count: that wait is planned (operator 2026-12-07).
    send_expire_min: float = 60.0
    # The door as the ready signal (docs/features/door-ready.md): the door must be open at least this long for a
    # closed → open → closed cycle to count as a cleared plate (operator 2026-12-08).
    door_open_min_s: float = 5.0
    groups: Dict[str, GroupRule] = field(default_factory=dict)  # reol-id → regel

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "StartRules":
        r = StartRules()
        for k in ("batch_on", "heat_on"):
            if k in d:
                setattr(r, k, bool(d[k]))
        for k in ("batch_n", "heat_n", "max_uploads", "transfer_tries"):
            if k in d:
                setattr(r, k, max(1, int(d[k])))
        if "batch_gap_min" in d:
            r.batch_gap_min = max(0.0, float(d["batch_gap_min"]))
        if "wait_after_min" in d:
            r.wait_after_min = max(0.0, float(d["wait_after_min"]))
        if "send_expire_min" in d:
            r.send_expire_min = max(0.0, float(d["send_expire_min"]))
        if "door_open_min_s" in d:
            r.door_open_min_s = min(600.0, max(1.0, float(d["door_open_min_s"])))
        r.groups = {str(k): GroupRule(bool(v.get("on")), max(1, int(v.get("n", 2))), max(0.0, float(v.get("gap_min", 2))))
                    for k, v in (d.get("groups") or {}).items()}
        return r

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["groups"] = {k: asdict(v) for k, v in self.groups.items()}
        return d


def load_rules(db: Database) -> StartRules:
    row = db.one("SELECT value FROM settings WHERE key = ?", (SETTINGS_KEY,))
    if row is None:
        return StartRules()
    try:
        return StartRules.from_dict(json.loads(row["value"]))
    except (ValueError, TypeError, AttributeError):
        return StartRules()


def save_rules(db: Database, rules: StartRules, user: str) -> None:
    db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, "
               "updated_by=excluded.updated_by", (SETTINGS_KEY, json.dumps(rules.to_dict()), now_iso(), user))


@dataclass
class Wait:
    """Why a start in the queue is waiting, and the earliest time it can go (monotonic, None = unknown)."""

    reason: Msg
    at: Optional[float]


class StartScheduler:
    def __init__(self, db: Database, manager: "StatusManager", *, rack_of: Callable[[str], Optional[str]]) -> None:
        self.db = db
        self.manager = manager
        self.rack_of = rack_of
        self.rules = load_rules(db)
        self._history: List[Tuple[float, str]] = []  # (monotonic time, printer) for sent start requests
        self._seed_from_history()

    # --- regler ------------------------------------------------------------------------
    def set_rules(self, rules: StartRules, user: str) -> None:
        save_rules(self.db, rules, user)
        self.rules = rules

    def _seed_from_history(self) -> None:
        now_mono, now_wall = self.manager.clock(), datetime.now(timezone.utc)
        for r in self.db.all("SELECT e.at, j.printer_id FROM job_events e JOIN jobs j ON j.id = e.job_id "
                             "WHERE e.state = 'START_REQUESTED' ORDER BY e.id DESC LIMIT 500"):
            try:
                age = (now_wall - datetime.fromisoformat(r["at"])).total_seconds()
            except ValueError:
                continue
            if 0 <= age <= 3600:
                self._history.append((now_mono - age, r["printer_id"]))
        self._history.sort()

    def record(self, pid: str) -> None:
        """Called when a start request is sent (also starts outside the queue)."""
        self._history.append((self.manager.clock(), pid))
        cutoff = self.manager.clock() - max(3600.0, HEAT_WINDOW_S)
        self._history = [h for h in self._history if h[0] >= cutoff]

    # --- vurdering ---------------------------------------------------------------------
    @staticmethod
    def _window_free_at(times: List[float], n: int, gap_s: float, now: float) -> float:
        """The earliest time a new start fits in "at most n starts within gap_s"."""
        recent = sorted(t for t in times if t > now - gap_s)
        if len(recent) < n:
            return now
        return recent[len(recent) - n] + gap_s

    def heating(self) -> List[str]:
        """Printers the app has started recently that have not finished heating (unknown counts as heating).
        """
        now = self.manager.clock()
        started = {pid for t, pid in self._history if t > now - HEAT_WINDOW_S}
        out = []
        for pid in started:
            if pid not in self.manager.configs:
                continue
            snap = self.manager.snapshot(pid)
            if snap.connection != Connection.CONNECTED or self.manager.freshness(pid) != Freshness.FRESH:
                out.append(pid)
                continue
            state = snap.get("state")
            if not state.known:
                out.append(pid)
                continue
            if state.value in (PrintState.IDLE, PrintState.FINISHED, PrintState.FAILED, PrintState.STOPPED,
                               PrintState.ERROR, PrintState.PAUSED, PrintState.ATTENTION):
                continue  # not heating (or has stopped)
            if state.value == PrintState.PREPARING:
                out.append(pid)
                continue
            if not _near("nozzle_temp", "nozzle_target", NOZZLE_MARGIN, snap) or \
                    not _near("bed_temp", "bed_target", BED_MARGIN, snap):
                out.append(pid)
        return sorted(out)

    def check(self, pid: str, *, extra: Optional[List[Tuple[float, str]]] = None,
              now: Optional[float] = None, heating: Optional[int] = None,
              batch: Optional[Tuple[int, float]] = None) -> Optional[Wait]:
        """None = the start can be sent now. Otherwise why it is waiting and the earliest time (without the
        heating rule).

        ``batch`` = (n, minutes) chosen for this multi-start. It replaces the batch rule (and applies even if
        the batch rule is turned off). The rack and heating rules still apply.
        """
        now = self.manager.clock() if now is None else now
        hist = self._history + (extra or [])
        r = self.rules
        waits: List[Wait] = []
        bn, bgap = batch if batch is not None else (r.batch_n, r.batch_gap_min)
        if batch is not None or r.batch_on:
            at = self._window_free_at([t for t, _ in hist], bn, bgap * 60, now)
            if at > now:
                waits.append(Wait(Msg("sched.wait.batch", n=bn, gap=_fmt(bgap)), at))
        rack = self.rack_of(pid)
        g = r.groups.get(rack) if rack else None
        if g and g.on:
            times = [t for t, p in hist if self.rack_of(p) == rack]
            at = self._window_free_at(times, g.n, g.gap_min * 60, now)
            if at > now:
                waits.append(Wait(Msg("sched.wait.group", n=g.n, gap=_fmt(g.gap_min)), at))
        if r.heat_on:
            n_heat = len(self.heating()) if heating is None else heating
            if n_heat >= r.heat_n:
                waits.append(Wait(Msg("sched.wait.heating", n=r.heat_n), None))
        if not waits:
            return None
        known = [w.at for w in waits if w.at is not None]
        at = None if any(w.at is None for w in waits) else max(known)
        return Wait(waits[0].reason if len(waits) == 1 else Msg("sched.wait.several",
                                                                    first=waits[0].reason.to_json()), at)

    def plan(self, queued: List[Tuple[int, str]],
             batches: Optional[Dict[int, Tuple[int, float]]] = None) -> Dict[int, Wait]:
        """Expected start for each job in the queue (in order), simulated with the rules. Used for display."""
        now = self.manager.clock()
        extra: List[Tuple[float, str]] = []
        heat = len(self.heating())
        out: Dict[int, Wait] = {}
        for job_id, pid in queued:
            t = now
            w = None
            for _ in range(50):  # find the earliest time all time rules allow
                w = self.check(pid, extra=extra, now=t, heating=heat, batch=(batches or {}).get(job_id))
                if w is None or w.at is None or w.at <= t:
                    break
                t = w.at
            if w is None:
                out[job_id] = Wait(Msg("sched.wait.ready") if t <= now else Msg("sched.wait.batch_later"), t)
                extra.append((t, pid))
                heat += 1
            else:
                out[job_id] = Wait(w.reason, w.at if w.at is not None else None)
        return out


def _near(cur_key: str, target_key: str, margin: float, snap: Any) -> bool:
    cur, target = snap.get(cur_key), snap.get(target_key)
    if not cur.known or not target.known:
        return False
    if not target.value:
        return True  # target 0: not heating
    return float(cur.value) >= float(target.value) - margin


def _fmt(x: float) -> str:
    return f"{x:g}"
