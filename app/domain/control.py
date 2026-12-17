"""Control of a running print from the app: pause, resume and cancel (docs/features/tiles-and-control.md).

The rules:
- Only printers with fresh status, connected, not read-only, and where the adapter supports the action.
- One control request at a time per printer, with two exceptions (D1, operator 2026-12-10): a light or speed
  change waits on its own and never hides Pause, Resume or Cancel, and Cancel is offered while a pause or resume
  waits. Cancel is the safety action, so it waits for nothing but a cancel already sent.
- An acknowledgement is not an effect. The effect is read from the printer's status. If it does not show
  within 30 s, a
  warning is given, and the app keeps watching for 5 more minutes. The command is never resent automatically.
- A cancel from the app is marked on the app's job (``stop_requested_by``), so that the outcome becomes
  CANCELLED also when
  the printer reports FAILED (P2S and H2S).

Which actions are shown (the tile and the panel) is decided here, so the rules can be tested without a
browser.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from app.adapters.base import ControlRejected, ControlUncertain
from app.auth import now_iso
from app.domain.status import Connection, Freshness, PrintState, errors_list
from app.i18n import Msg

log = logging.getLogger(__name__)

WARN_AFTER_S = 30.0
GIVE_UP_AFTER_S = 300.0 + WARN_AFTER_S

ACTIVE = (PrintState.PRINTING.value, PrintState.PREPARING.value)
PAUSED = PrintState.PAUSED.value
RUNNING_OR_PAUSED = ACTIVE + (PAUSED,)


class ControlError(Exception):
    def __init__(self, message: Msg) -> None:
        super().__init__(message.key)
        self.message = message


@dataclass
class Pending:
    action: str
    user: str
    since: float
    warned: bool = False
    uncertain: bool = False
    target: Any = None  # K9: wanted value for light (bool) and speed (1–4)


TUNING = ("light", "speed")
SPEED_LEVELS = (1, 2, 3, 4)


def _effect_seen(action: str, state: Optional[str]) -> bool:
    if state is None:
        return False
    if action == "pause":
        return state == PAUSED
    if action == "resume":
        return state in ACTIVE
    return state not in RUNNING_OR_PAUSED  # cancel: FAILED, STOPPED, IDLE or FINISHED


class PrinterControl:
    def __init__(self, db: Any, manager: Any, *, audit: Optional[Callable[..., None]] = None,
                 eventlog: Any = None, on_job_control: Optional[Callable[[int], None]] = None) -> None:
        self.on_job_control = on_job_control or (lambda job_id: None)
        self.db = db
        # The app's started jobs per printer, newest first: one read for every tile until the next write to the
        # database (performance review 2026-12-09, N+1). A database without PerWrite (a test's stand-in) reads
        # every time.
        from app.db import PerWrite  # noqa: PLC0415
        self._observed = PerWrite(db, self._load_observed) if hasattr(db, "changes") else None
        self.manager = manager
        self.audit = audit or (lambda *a, **k: None)
        self.eventlog = eventlog
        self.pending: Dict[str, Pending] = {}         # pause, resume and stop
        self.tuning_pending: Dict[str, Pending] = {}  # light and speed (K9), apart from the above (D1)

    # --- tilstand -------------------------------------------------------------------------
    def _state(self, pid: str) -> Optional[str]:
        st = self.manager.snapshot(pid).get("state")
        return getattr(st.value, "value", st.value) if st.known and st.value is not None else None

    def _job_name(self, pid: str) -> Optional[str]:
        jn = self.manager.snapshot(pid).get("job_name")
        return jn.value if jn.known and isinstance(jn.value, str) and jn.value else None

    def _has_error(self, pid: str) -> bool:
        # A note the app knows is no fault (app/hms.py APP_NOTES, such as HMS 0070: liveview was off at start-up)
        # does not make a resume need a confirmation (operator 2026-12-11, review L1)
        from app.hms import APP_NOTES
        return any(e.code not in APP_NOTES for e in errors_list(self.manager.snapshot(pid).get("errors")))

    def _ready(self, pid: str) -> bool:
        cfg = self.manager.configs.get(pid)
        return bool(cfg is not None and not cfg.read_only
                    and self.manager.snapshot(pid).connection == Connection.CONNECTED
                    and self.manager.freshness(pid) == Freshness.FRESH)

    def supported(self, pid: str) -> tuple:
        a = self.manager.adapters.get(pid)
        return tuple(a.capabilities().control) if a is not None else ()

    def available(self, pid: str) -> List[str]:
        """Actions that can be sent now (pause, resume, stop), in display order. A waiting light or speed change
        hides none of them; a waiting pause or resume leaves only Cancel (D1).
        """
        if not self._ready(pid):
            return []
        state, sup = self._state(pid), self.supported(pid)
        waiting = self.pending.get(pid)
        if waiting is not None:
            return ["stop"] if waiting.action != "stop" and state in RUNNING_OR_PAUSED and "stop" in sup else []
        out: List[str] = []
        if state in ACTIVE and "pause" in sup:
            out.append("pause")
        if state == PAUSED and "resume" in sup:
            out.append("resume")
        if state in RUNNING_OR_PAUSED and "stop" in sup:
            out.append("stop")
        return out

    def needs_confirm(self, pid: str, action: str) -> bool:
        """Cancel always requires confirmation. Resume requires it when the printer itself has paused with an
        error.
        """
        return action == "stop" or (action == "resume" and self._has_error(pid))

    def is_app_job(self, pid: str) -> Optional[Dict[str, Any]]:
        """The app's job the printer shows now (the marker in the job name), otherwise None."""
        name = self._job_name(pid)
        if not name:
            return None
        from app.domain.jobs import name_marker  # the same rule as the job service (the name has the content's hash)
        rows = (self._observed.get() if self._observed is not None else self._load_observed()).get(pid, [])[:5]
        for r in rows:
            mk = name_marker(r["remote_name"] or "", r["marker"])
            if mk and mk in name:
                return {"id": r["id"], "marker": mk}
        return None

    def _load_observed(self) -> Dict[str, List[Dict[str, Any]]]:
        out: Dict[str, List[Dict[str, Any]]] = {}
        for r in self.db.all("SELECT id, printer_id, marker, remote_name FROM jobs WHERE outcome IS NULL "
                             "AND state = 'START_OBSERVED' ORDER BY id DESC"):
            out.setdefault(r["printer_id"], []).append(dict(r))
        return out

    def pending_text(self, pid: str) -> Optional[Msg]:
        """What the card says about a pause, resume or cancel that waits for the printer."""
        return self._waiting_text(self.pending.get(pid))

    def tuning_pending_text(self, pid: str) -> Optional[Msg]:
        """What the panel says about a light or speed change that waits for the printer (D1)."""
        return self._waiting_text(self.tuning_pending.get(pid))

    def waiting(self) -> set:
        """Printers with a command that waits for the printer, of either kind."""
        return set(self.pending) | set(self.tuning_pending)

    @staticmethod
    def _waiting_text(p: Optional[Pending]) -> Optional[Msg]:
        if p is None:
            return None
        if p.warned:
            return Msg(f"control.not_confirmed.{p.action}")
        return Msg(f"control.sent.{p.action}")

    # --- handling -------------------------------------------------------------------------------
    async def request(self, pid: str, action: str, user: str, *, confirmed: bool = False) -> Msg:
        cfg = self.manager.configs.get(pid)
        if cfg is None:
            raise ControlError(Msg("control.err.unknown"))
        if cfg.read_only:
            raise ControlError(Msg("job.block.read_only"))
        waiting = self.pending.get(pid)
        if waiting is not None and not (action == "stop" and waiting.action != "stop"):
            raise ControlError(Msg("control.err.pending"))
        if action not in self.available(pid):
            raise ControlError(Msg("control.err.wrong_state"))
        if self.needs_confirm(pid, action) and not confirmed:
            raise ControlError(Msg("control.err.confirm"))
        job = self.is_app_job(pid)
        if job is not None:
            self.on_job_control(job["id"])  # before the command, so the stop watch does not react to the pause
        # This request's own wait: a late answer to it must never touch a later one (Kvalitet, D1 M1). A cancel can
        # be sent while a pause's send is still waiting for the printer.
        mine = self.pending[pid] = Pending(action, user, self.manager.clock())
        if action == "stop" and job is not None:
            self.db.execute("UPDATE jobs SET stop_requested_by = ?, stop_requested_at = ? WHERE id = ?",
                            (user, now_iso(), job["id"]))
        try:
            await self.manager.adapters[pid].send_control(action, self._job_name(pid))
        except ControlRejected as exc:
            self._restore(pid, mine, waiting)
            if action == "stop" and job is not None:
                self.db.execute("UPDATE jobs SET stop_requested_by = NULL, stop_requested_at = NULL WHERE id = ?",
                                (job["id"],))
            msg = exc.args[0] if exc.args and isinstance(exc.args[0], Msg) else Msg("control.err.rejected", reason="-")
            self._log("warning", pid, Msg("log.ev.control_rejected", action=Msg(f"control.action.{action}").to_json(),
                                          user=user, reason=msg.to_json()))
            raise ControlError(msg) from exc
        except ControlUncertain:
            mine.uncertain = True  # the effect is decided by the status
        except Exception as exc:  # noqa: BLE001  NotSupported o.l.
            self._restore(pid, mine, waiting)
            raise ControlError(Msg("control.err.unknown")) from exc
        self.audit(user, f"printer_{action}", pid, str(job["id"]) if job else None)
        self._log("info", pid, Msg("log.ev.control_sent", action=Msg(f"control.action.{action}").to_json(), user=user))
        if job is not None:
            self._job_event(job["id"], Msg(f"job.ev.control_{action}", user=user))
        return Msg(f"flash.control_{action}", name=cfg.name)

    def _restore(self, pid: str, mine: Pending, before: Optional[Pending]) -> None:
        """A request that was not sent leaves what waited before it as it was (D1). Only while its own wait is still
        the printer's: a later cancel that went through is never dropped by an earlier pause's late refusal.
        """
        if self.pending.get(pid) is not mine:
            return
        if before is None:
            self.pending.pop(pid, None)
        else:
            self.pending[pid] = before

    # --- K9: light and speed --------------------------------------------------------------------
    def tuning_supported(self, pid: str) -> tuple:
        a = self.manager.adapters.get(pid)
        return tuple(a.capabilities().extra.get("tuning", ())) if a is not None else ()

    def tuning_state(self, pid: str) -> Dict[str, Any]:
        """Light (True/False) and speed level (1–4) as the printer reports them. None = unknown."""
        snap = self.manager.snapshot(pid)
        lights, speed = snap.get("lights"), snap.get("speed_level")
        return {"light": (lights.value or {}).get("chamber") if lights.known and isinstance(lights.value, dict) else None,
                "speed": speed.value if speed.known else None}

    def tuning_available(self, pid: str) -> List[str]:
        """Light when the printer reports the light. Speed only during a print (the printer accepts it then).
        """
        if pid in self.pending or pid in self.tuning_pending or not self._ready(pid):
            return []
        sup, cur = self.tuning_supported(pid), self.tuning_state(pid)
        out = []
        if "light" in sup and cur["light"] is not None:
            out.append("light")
        if "speed" in sup and cur["speed"] is not None and self._state(pid) in RUNNING_OR_PAUSED:
            out.append("speed")
        return out

    async def request_tuning(self, pid: str, kind: str, value: Any, user: str) -> Msg:
        cfg = self.manager.configs.get(pid)
        if cfg is None:
            raise ControlError(Msg("control.err.unknown"))
        if cfg.read_only:
            raise ControlError(Msg("job.block.read_only"))
        if pid in self.pending or pid in self.tuning_pending:
            raise ControlError(Msg("control.err.pending"))
        if kind not in TUNING or kind not in self.tuning_available(pid):
            raise ControlError(Msg("control.err.wrong_state"))
        if kind == "light":
            if not isinstance(value, bool):
                raise ControlError(Msg("control.err.unknown"))
        elif isinstance(value, bool) or value not in SPEED_LEVELS:
            raise ControlError(Msg("control.err.unknown"))
        if self.tuning_state(pid)[kind] == value:
            # Nothing is sent, so the message must not say it was (translation review 2026-12-08).
            return Msg(f"flash.tuning_{kind}_already", name=cfg.name, value=self._value_msg(kind, value).to_json())
        mine = self.tuning_pending[pid] = Pending(kind, user, self.manager.clock(), target=value)
        try:
            await self.manager.adapters[pid].send_tuning(kind, value)
        except ControlRejected as exc:
            self._drop_tuning(pid, mine)
            msg = exc.args[0] if exc.args and isinstance(exc.args[0], Msg) else Msg("control.err.rejected", reason="-")
            self._log("warning", pid, Msg("log.ev.control_rejected", action=Msg(f"control.action.{kind}").to_json(),
                                          user=user, reason=msg.to_json()))
            raise ControlError(msg) from exc
        except ControlUncertain:
            mine.uncertain = True
        except Exception as exc:  # noqa: BLE001  NotSupported o.l.
            self._drop_tuning(pid, mine)
            raise ControlError(Msg("control.err.unknown")) from exc
        self.audit(user, f"printer_{kind}", pid, str(value))
        self._log("info", pid, Msg("log.ev.tuning_sent", action=Msg(f"control.action.{kind}").to_json(),
                                   value=self._value_msg(kind, value).to_json(), user=user))
        return Msg(f"flash.tuning_{kind}", name=cfg.name, value=self._value_msg(kind, value).to_json())

    def _drop_tuning(self, pid: str, mine: Pending) -> None:
        if self.tuning_pending.get(pid) is mine:
            self.tuning_pending.pop(pid, None)

    @staticmethod
    def _value_msg(kind: str, value: Any) -> Msg:
        return Msg(f"tuning.light.{'on' if value else 'off'}") if kind == "light" else Msg(f"tuning.speed.{value}")

    # --- follow-up -------------------------------------------------------------------------------
    def tick(self) -> None:
        for waiting in (self.pending, self.tuning_pending):
            self._follow(waiting)

    def _follow(self, waiting: Dict[str, Pending]) -> None:
        now = self.manager.clock()
        for pid, p in list(waiting.items()):
            if pid not in self.manager.configs:
                waiting.pop(pid, None)
                continue
            seen = (self.tuning_state(pid)[p.action] == p.target if p.action in TUNING
                    else _effect_seen(p.action, self._state(pid)))
            if seen:
                waiting.pop(pid, None)
                self._log("info", pid, Msg("log.ev.control_confirmed", action=Msg(f"control.action.{p.action}").to_json()))
                continue
            age = now - p.since
            if age >= GIVE_UP_AFTER_S:
                waiting.pop(pid, None)
                self._log("warning", pid, Msg("log.ev.control_gave_up", action=Msg(f"control.action.{p.action}").to_json()))
            elif age >= WARN_AFTER_S and not p.warned:
                p.warned = True
                self._log("warning", pid, Msg("log.ev.control_not_confirmed",
                                              action=Msg(f"control.action.{p.action}").to_json()))

    def _log(self, level: str, pid: str, msg: Msg) -> None:
        if self.eventlog is not None:
            self.eventlog.add(level, "printer", msg, printer_id=pid)

    def _job_event(self, job_id: int, msg: Msg) -> None:
        row = self.db.one("SELECT state FROM jobs WHERE id = ?", (job_id,))
        if row is not None:
            self.db.execute("INSERT INTO job_events (job_id, at, state, actor, detail) VALUES (?,?,?,?,?)",
                            (job_id, now_iso(), row["state"], "system", msg.to_json()))
