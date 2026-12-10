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
4. **Power circuits** (feature "power_circuits", app/domain/circuits.py): the printers heating on a circuit, plus the
   new one, must stay within the circuit's limit in watts. Here every printer on the circuit counts, not only
   those the app started, and unknown status counts as heating.

The times are measured with the monotonic clock. After a restart the starts from the last hour are fetched
from the job history, so that a restart does not open for a new batch at once.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Set, Tuple

from app.auth import now_iso
from app.db import Database
from app.domain.status import Connection, Freshness, PrintState
from app.i18n import Msg

if TYPE_CHECKING:  # pragma: no cover
    from app.domain.manager import StatusManager

HEAT_WINDOW_S = 45 * 60  # a start older than this no longer counts as heating
# A start sent less than this ago counts as heating even while the printer still reports idle: a printer takes a
# few seconds to show that it has begun, and the next round of the scheduler must not take it for cold (1.0.16).
START_GRACE_S = 120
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
    circuit: Optional[str] = None  # the power circuit's name when that is (one of) the reasons


class StartScheduler:
    def __init__(self, db: Database, manager: "StatusManager", *, rack_of: Callable[[str], Optional[str]],
                 circuits: Any = None) -> None:
        self.db = db
        self.manager = manager
        self.rack_of = rack_of
        self.circuits = circuits  # app.domain.circuits.Circuits, or None (tests without circuits)
        self.in_maintenance: Callable[[str], bool] = lambda pid: False  # set by the job service
        self._map_cache: Optional[tuple] = None
        self._pending: Dict[str, float] = {}  # printer → when the queue decided its start (decide → record)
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

    def decide(self, pid: str, at: float) -> None:
        """The queue has decided to start ``pid`` now; the start itself runs in its own task a moment later.
        Counted at once, so a start sent from elsewhere in that moment sees it (quality review 2026-12-09, P1).
        The ``record`` that follows from the same start is then not counted again."""
        self._history.append((at, pid))
        self._pending[pid] = at

    def deciding(self, pid: str) -> bool:
        """The queue has decided a start for ``pid`` that has not reached record() or ended yet."""
        return pid in self._pending

    def undecide(self, pid: str, at: float) -> bool:
        """The queue's start for ``pid`` (decided at ``at``) ended before record(): nothing was sent to the
        printer, so it does not count (quality review 2026-12-09, N1). A start that reached record() is kept,
        whatever happened after. True when it was taken out."""
        if self._pending.get(pid) != at:
            return False
        del self._pending[pid]
        try:
            self._history.remove((at, pid))
        except ValueError:
            pass
        return True

    def record(self, pid: str) -> None:
        """Called when a start request is sent (also starts outside the queue)."""
        if self._pending.pop(pid, None) is not None:
            return  # decided by the queue and counted then, however long the start waited (quality review L1)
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
        just = {pid for t, pid in self._history if t > now - START_GRACE_S}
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
                if pid in just:  # the start was sent seconds ago: the status has not caught up yet (1.0.16)
                    out.append(pid)
                continue  # not heating (or has stopped)
            if state.value == PrintState.PREPARING:
                out.append(pid)
                continue
            if not _near("nozzle_temp", "nozzle_target", NOZZLE_MARGIN, snap) or \
                    not _near("bed_temp", "bed_target", BED_MARGIN, snap):
                out.append(pid)
        return sorted(out)

    def hot_by_status(self, pid: str) -> bool:
        """The printer is heating by its own status, whoever started it (power circuits). No contact, old
        status, an unknown state or unknown temperatures count as heating."""
        snap = self.manager.snapshot(pid)
        if snap.connection != Connection.CONNECTED or self.manager.freshness(pid) != Freshness.FRESH:
            return True
        state = snap.get("state")
        if not state.known or state.value in (PrintState.UNKNOWN, PrintState.PREPARING):
            return True
        if state.value in (PrintState.PRINTING, PrintState.BUSY):  # unknown temperatures count as heating
            return not (_near("nozzle_temp", "nozzle_target", NOZZLE_MARGIN, snap) and
                        _near("bed_temp", "bed_target", BED_MARGIN, snap))
        # Idle, finished, paused or stopped: heating only when it says so (a preheat from the printer's screen)
        return _below("nozzle_temp", "nozzle_target", NOZZLE_MARGIN, snap) or \
            _below("bed_temp", "bed_target", BED_MARGIN, snap)

    def hot_now(self, pids: Optional[List[str]] = None) -> Set[str]:
        """Printers that count as heating on a circuit: by their status, and those the app started that have
        not finished heating (their status may not show it yet, also just after a restart). A printer in
        maintenance counts as nothing: a person has taken it out (quality review 2026-12-09, L1)."""
        pids = list(self.manager.configs) if pids is None else pids
        started = set(self.heating())
        return {pid for pid in pids if pid in self.manager.configs and not self.in_maintenance(pid)
                and (pid in started or self.hot_by_status(pid))}

    def no_contact(self, pid: str) -> bool:
        snap = self.manager.snapshot(pid)
        return snap.connection != Connection.CONNECTED or self.manager.freshness(pid) != Freshness.FRESH

    def _circuit_map(self) -> Tuple[Dict[str, Any], Dict[str, List[str]]]:
        """rack → circuit and circuit id → its printers. Rebuilt only when a printer is added, removed or moved,
        or the circuits change (quality review 2026-12-09, M1: it walked every printer for every queued job)."""
        c = self.circuits
        key = (getattr(self.manager, "config_version", None), c.revision, id(self.rack_of), len(self.manager.configs))
        if self._map_cache is None or self._map_cache[0] != key or key[0] is None:
            rack_circuit = {r: ci for ci in c.circuits for r in ci.racks}
            members: Dict[str, List[str]] = {ci.id: [] for ci in c.circuits}
            for pid in self.manager.configs:
                ci = rack_circuit.get(self.rack_of(pid))
                if ci is not None:
                    members[ci.id].append(pid)
            self._map_cache = (key, rack_circuit, members)
        return self._map_cache[1], self._map_cache[2]

    def round(self) -> Optional["CircuitRound"]:
        """What one round of the scheduler needs about the circuits, read once: which printers are on which
        circuit, which of them heat and what they draw. None when circuits are off."""
        c = self.circuits
        if c is None or not c.enabled():
            return None
        rack_circuit, members = self._circuit_map()
        everyone = [p for ps in members.values() for p in ps]
        hot = self.hot_now(everyone)
        draw = {p: c.draw(getattr(self.manager.configs.get(p), "model", None)) for p in everyone}
        base = {cid: sum(draw[p] for p in ps if p in hot) for cid, ps in members.items()}
        off = {cid: [p for p in ps if p in hot and self.no_contact(p)] for cid, ps in members.items()}
        return CircuitRound(rack_circuit, members, hot, draw, base, off)

    def circuit_wait(self, pid: str, *, extra: Optional[List[Tuple[float, str]]] = None, now: Optional[float] = None,
                     ctx: Optional["CircuitRound"] = None) -> Optional[Wait]:
        """Wait when starting ``pid`` would take its circuit over the limit. None when there is no circuit.
        ``ctx`` is the round's view (``round()``); without one it is read now."""
        if ctx is None:
            ctx = self.round()
            if ctx is None:
                return None
        circuit = ctx.rack_circuit.get(self.rack_of(pid))
        if circuit is None:
            return None
        now = self.manager.clock() if now is None else now
        used = ctx.base[circuit.id] - (ctx.draw.get(pid, 0) if pid in ctx.hot else 0)
        seen = set()
        for t, p in ctx.extra_on(circuit.id, extra, self.rack_of):  # starts decided this round heat too
            if t <= now and p != pid and p not in ctx.hot and p not in seen and not self.in_maintenance(p):
                seen.add(p)
                used += ctx.draw.get(p) or self.circuits.draw(getattr(self.manager.configs.get(p), "model", None))
        need = ctx.draw.get(pid) or self.circuits.draw(getattr(self.manager.configs.get(pid), "model", None))
        if used + need <= circuit.limit_w:
            return None
        heating = len([p for p in ctx.members[circuit.id] if p in ctx.hot and p != pid]) + len(seen)
        off = [p for p in ctx.off[circuit.id] if p != pid]
        params = dict(circuit=circuit.name, used=used, limit=circuit.limit_w, need=need, n=heating)
        if need > circuit.limit_w:
            key = "sched.wait.circuit_small"
        elif off:
            # Name the printers without contact: they count as heating while nobody knows, and may be switched
            # off for days (quality review 2026-12-09, L1).
            key = "sched.wait.circuit_off"
            names = [self._short(p) for p in off[:5]] + (["…"] if len(off) > 5 else [])
            params.update(off=len(off), names=", ".join(names))
        else:
            key = "sched.wait.circuit"
        return Wait(Msg(key, **params), None, circuit=circuit.name)

    def _short(self, pid: str) -> str:
        cfg = self.manager.configs.get(pid)
        return (getattr(cfg, "short_name", None) or getattr(cfg, "name", None) or pid) if cfg else pid

    def check(self, pid: str, *, extra: Optional[List[Tuple[float, str]]] = None,
              now: Optional[float] = None, heating: Optional[int] = None,
              batch: Optional[Tuple[int, float]] = None, ctx: Any = False,
              extra_recorded: bool = False) -> Optional[Wait]:
        """None = the start can be sent now. Otherwise why it is waiting and the earliest time (without the
        heating rule).

        ``batch`` = (n, minutes) chosen for this multi-start. It replaces the batch rule (and applies even if
        the batch rule is turned off). The rack and heating rules still apply.

        ``ctx`` is the round's circuit view (``round()``, None when circuits are off); left out, it is read now.
        ``extra_recorded``: the starts in ``extra`` are in the history already (the queue records a start when it
        decides it), so the time rules do not count them twice.
        """
        now = self.manager.clock() if now is None else now
        hist = self._history if extra_recorded else self._history + (extra or [])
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
            # Starts decided in this round heat too: two can otherwise go in one round (1.0.16)
            n_heat = len(set(self.heating()) | {p for t, p in (extra or []) if t <= now}) if heating is None else heating
            if n_heat >= r.heat_n:
                waits.append(Wait(Msg("sched.wait.heating", n=r.heat_n), None))
        if ctx is False:
            ctx = self.round()
        cw = self.circuit_wait(pid, extra=extra, now=now, ctx=ctx) if ctx is not None else None
        if cw is not None:
            waits.insert(0, cw)  # the circuit first: it is the reason a person may need to act on
        if not waits:
            return None
        known = [w.at for w in waits if w.at is not None]
        at = None if any(w.at is None for w in waits) else max(known)
        return Wait(waits[0].reason if len(waits) == 1 else Msg("sched.wait.several",
                                                                    first=waits[0].reason.to_json()), at,
                    circuit=cw.circuit if cw is not None else None)

    def plan(self, queued: List[Tuple[int, str]],
             batches: Optional[Dict[int, Tuple[int, float]]] = None) -> Dict[int, Wait]:
        """Expected start for each job in the queue (in order), simulated with the rules. Used for display."""
        now = self.manager.clock()
        extra: List[Tuple[float, str]] = []
        heat = len(self.heating())
        ctx = self.round()
        out: Dict[int, Wait] = {}
        for job_id, pid in queued:
            t = now
            w = None
            for _ in range(50):  # find the earliest time all time rules allow
                w = self.check(pid, extra=extra, now=t, heating=heat, batch=(batches or {}).get(job_id), ctx=ctx)
                if w is None or w.at is None or w.at <= t:
                    break
                t = w.at
            if w is None:
                out[job_id] = Wait(Msg("sched.wait.ready") if t <= now else Msg("sched.wait.batch_later"), t)
                extra.append((t, pid))
                heat += 1
            else:
                out[job_id] = Wait(w.reason, w.at if w.at is not None else None, circuit=w.circuit)
        return out


class CircuitRound:
    """One round's view of the circuits (StartScheduler.round). The starts decided during the round are sorted
    to their circuit as they come, so each check reads only its own circuit's."""

    def __init__(self, rack_circuit: Dict[str, Any], members: Dict[str, List[str]], hot: Set[str],
                 draw: Dict[str, int], base: Dict[str, int], off: Dict[str, List[str]]) -> None:
        self.rack_circuit, self.members, self.hot, self.draw, self.base, self.off = \
            rack_circuit, members, hot, draw, base, off
        self._extra_id: Optional[int] = None
        self._seen = 0
        self._by: Dict[str, List[Tuple[float, str]]] = {}

    def extra_on(self, cid: str, extra: Optional[List[Tuple[float, str]]],
                 rack_of: Callable[[str], Optional[str]]) -> List[Tuple[float, str]]:
        if not extra:
            return []
        if id(extra) != self._extra_id or len(extra) < self._seen:  # another list: start again
            self._extra_id, self._seen, self._by = id(extra), 0, {}
        for t, p in extra[self._seen:]:
            ci = self.rack_circuit.get(rack_of(p))
            if ci is not None:
                self._by.setdefault(ci.id, []).append((t, p))
        self._seen = len(extra)
        return self._by.get(cid, [])


def _near(cur_key: str, target_key: str, margin: float, snap: Any) -> bool:
    cur, target = snap.get(cur_key), snap.get(target_key)
    if not cur.known or not target.known:
        return False
    if not target.value:
        return True  # target 0: not heating
    return float(cur.value) >= float(target.value) - margin


def _below(cur_key: str, target_key: str, margin: float, snap: Any) -> bool:
    """A known target above zero that the temperature has not reached."""
    cur, target = snap.get(cur_key), snap.get(target_key)
    if not target.known or not target.value:
        return False
    return not cur.known or float(cur.value) < float(target.value) - margin


def _fmt(x: float) -> str:
    return f"{x:g}"


def readback(rules: StartRules, printers: int) -> List[Msg]:
    """The start rules read back in plain words, with the farm's own number of printers (30 when there are
    none yet): "30 printers take about 18 minutes to get going". Shown under the simple rule."""
    p = printers if printers > 0 else 30
    out: List[Msg] = []
    if not rules.batch_on or rules.batch_n >= p:
        out.append(Msg("rules.readback.at_once", p=p))
    else:
        batches = -(-p // rules.batch_n)
        minutes = (batches - 1) * rules.batch_gap_min
        out.append(Msg("rules.readback", p=p, min=_fmt(round(minutes, 1)), n=rules.batch_n,
                       gap=_fmt(rules.batch_gap_min)))
    if rules.heat_on:
        out.append(Msg("rules.readback.heat", h=rules.heat_n))
    return out
