"""Sends and the queue as a safety net (docs/features/queue-and-start.md, operator 2026-11-28).

To send is to start. Whoever sends a file to printers has seen the warning about printers that are not ready
(error code, finished or stopped print, wrong material or nozzle) and possibly pressed "Send anyway".
Afterwards no "Plate cleared" is needed.

- A **send** is one archive file to one printer. It stays in the queue until the job has started, and is
  retried on errors
  during the transfer, while the file is being sliced, while the start rules wait, and when the printer
  briefly loses contact.
- **The printer starts something else** before the send has started: the send is stopped with a hold and shown
  under Attention.
- **Hold** (unresolved start, rejected start, too many transfer errors, lost contact) stops only sends that
  are
  already in the queue. A new send to the printer releases it.
- The printer's own state (busy, disconnected, read-only) cannot be overridden.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Set, Tuple

from app.auth import now_iso
from app.domain.status import Connection, Freshness, PrintState
from app.domain import slots as slots_mod
from app.domain.activity import short_name
from app.i18n import Msg

if TYPE_CHECKING:  # pragma: no cover
    from app.domain.jobs import JobService

log = logging.getLogger("printfarm.requests")

KINDS = ("printer", "any")  # "any" exists only in older data: new sends always go to specific printers
# Jobs that still count as "in progress" for the request.
LIVE_STATES = ("VALIDATED", "UPLOADING", "UPLOADED", "START_REQUESTED", "START_ACKED", "START_UNCERTAIN",
               "START_OBSERVED")
PENDING_STATES = tuple(x for x in LIVE_STATES if x != "START_OBSERVED")  # sent, but not started yet
OPEN_SQL = "cancelled_at IS NULL AND closed_at IS NULL"  # the index print_requests_open (migration 37)
BACKOFF_MIN = (1.0, 5.0, 15.0)  # pause before the next attempt on the same printer after 1, 2 and 3 errors
MAX_COPIES = 1  # one job per printer (K4)
MAX_ANY_COUNT = 99  # the highest quantity for "Any free printer"; also capped by the printers that fit
# The warning before sending (K1): the printer is free enough to get the job, but something suggests it is not
# ready.
WARN_KEYS = ("send.warn.errors", "send.warn.finished", "send.warn.finished_unnamed", "send.warn.stopped", "send.warn.fit", "send.warn.material",
             "send.warn.waiting")


# Reasons from the profile check that new slicing fixes, and reasons it does not fix (the filament in the
# printer does not change).
RESLICE_FIXES = {"file.chk.model", "file.chk.nozzle", "file.chk.format"}
RESLICE_CANNOT_FIX = {"file.chk.material", "file.chk.multi_material", "file.chk.printer_nozzle_unknown", "file.chk.no_ams"}


def slot_warning(r: "slots_mod.SlotRow") -> Msg:
    """One row in the mapping that must be confirmed: the filament, the slot and why."""
    from app.domain.jobs import feeder_msg
    why = "slot.by_hand" if r.match == slots_mod.EXACT else f"slot.{r.match}"
    return Msg("send.warn.slot", n=r.filament, material=r.type, feeder=feeder_msg(r.source).to_json(),
               tray=r.tray_type or "?", why=Msg(why).to_json())


def _material_of(f: Dict[str, Any], r: Dict[str, Any]) -> str:
    """The material a new slicing is to use: the one the file is sliced for ("PETG-CF" → PETG), otherwise the
    request's, otherwise PLA.
    """
    from app.domain.slicing import MATERIALS
    for m in list((f.get("profile") or {}).get("materials") or []) + [r.get("material") or ""]:
        base = str(m).upper().split("-")[0].split(" ")[0]
        if base in MATERIALS:
            return base
    return "PLA"


class RequestError(Exception):
    def __init__(self, *messages: Msg) -> None:
        self.messages: List[Msg] = list(messages)
        super().__init__(" ".join(str(m) for m in self.messages))


@dataclass
class PrinterStatus:
    """What the background queue does with one printer now. ``force`` = can be forced; ``release`` = can be
    released.
    """

    pid: str
    name: str
    message: Msg
    ok: bool = False
    force: bool = False
    release: bool = False
    job_id: Optional[int] = None
    next_request: Optional[int] = None  # the request the printer takes the next copy from (the wall tile: "Next: …")


class PrintRequests:
    # Reasons that pass by themselves: not shown as attention.
    _NOT_FOR_WALL = ("queue.st.retry_in",)

    def __init__(self, jobs: "JobService") -> None:
        self.jobs = jobs
        self.db = jobs.db
        self.rack_order: Callable[[], List[str]] = self._db_rack_order
        self.rack_name: Callable[[str], str] = lambda rid: rid  # set by the web app (rack names)
        self.rack_rows: Callable[[], List[Dict[str, Any]]] = lambda: []  # set by the web app (rows of racks, if in use)
        self.printer_status: Dict[str, PrinterStatus] = {}  # printer → the latest assessment
        self.request_status: Dict[int, Msg] = {}  # request → what is happening now
        self._tick_errors: Dict[str, float] = {}  # what failed in tick() → when it was last logged
        self._said: Dict[str, str] = {}  # printer → the latest reason said in a message (app/domain/activity.py)
        self.projects: Any = None  # ProjectService (app/domain/projects.py): pulls plates for ready printers
        self._dedicated: Set[str] = set()  # printers dedicated to an active project, read once a round
        self._migrate_queues()
        self._migrate_safety_net()

    # --- requests ------------------------------------------------------------------
    def create(self, file_id: int, *, user: str, copies: int = 1, printer: Optional[str] = None,
               model: Optional[str] = None, racks: Optional[List[str]] = None, source: str = "archive",
               material: Optional[str] = None, slots: Optional[List[Dict[str, Any]]] = None,
               timelapse: bool = False, record: bool = False) -> int:
        """A new send to one printer. Use ``send`` from pages and the API: it replaces pending sends and releases
        holds. ``model``/``racks`` (old "any" queues) are used only by the transition from the queues in
        milestone C.
        """
        f = self.jobs.archive.get(file_id)
        if f is None or f.get("deleted_at"):
            raise RequestError(Msg("file.err.not_found"))
        if not 1 <= int(copies) <= MAX_COPIES:
            raise RequestError(Msg("queue.err.copies"))
        racks = [r for r in (racks or []) if r]
        is_source = (f.get("profile") or {}).get("format") == "source"
        if is_source:
            # Source file: each printer gets a variant sliced for its model and nozzle
            # (docs/features/slicing.md, case 3).
            sl = getattr(self.jobs, "slicing", None)
            if sl is None or not sl.enabled:
                raise RequestError(Msg("slice.err.not_configured"))
            from app.domain.slicing import MATERIALS
            if (material or "").upper() not in MATERIALS:
                raise RequestError(Msg("slice.err.material"))
            material = material.upper()
        else:
            material = (material or "").strip().upper()[:20] or None  # materialoverstyring (docs/features/queue-and-start.md)
        if printer:
            if printer not in self.jobs.manager.configs:
                raise RequestError(Msg("job.err.printer_missing"))
            kind, printers = "printer", [printer]
        elif source != "queue":
            raise RequestError(Msg("op.err.no_printers"))  # K4: no queues per group or model
        else:
            kind, printers = "any", []
            if not model and not racks and not is_source:
                raise RequestError(Msg("queue.err.scope"))  # a source file can go to all printers that exist
        top = self.db.one("SELECT COALESCE(MAX(sort), 0) AS m FROM print_requests")["m"]
        cur = self.db.execute(
            "INSERT INTO print_requests (file_id, kind, printers, model, racks, copies, sort, source, created_by, "
            "created_at, material, slots, timelapse, record) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (file_id, kind, json.dumps(printers), model or None, json.dumps(racks), int(copies), top + 1, source,
             user, now_iso(), material, json.dumps(slots) if slots else None, 1 if timelapse else 0,
             1 if record else 0))  # record: a quality record of this print (app/domain/records.py)
        rid = int(cur.lastrowid)
        self.jobs._audit(user, "request_created", str(rid), f"{file_id}×{copies} {kind}:{printer or model or ''}")
        return rid

    def get(self, rid: int) -> Optional[Dict[str, Any]]:
        r = self.db.one("SELECT * FROM print_requests WHERE id = ?", (rid,))
        return self._view(dict(r)) if r else None

    def require(self, rid: int) -> Dict[str, Any]:
        r = self.get(rid)
        if r is None:
            raise RequestError(Msg("request.err.not_found"))
        return r

    def open(self) -> List[Dict[str, Any]]:
        """Requests that are not cancelled and have copies owed or in progress, in order."""
        out = []
        for r in self.db.all(f"SELECT * FROM print_requests WHERE {OPEN_SQL} ORDER BY sort, id"):  # noqa: S608
            v = self._view(dict(r))
            if v["owed"] > 0 or v["live"] > 0:
                out.append(v)
            else:
                # Every copy has started: closed for good, so the queue does not read it again (a started job
                # never leaves that state, and the history of a farm is far longer than its queue).
                self.db.execute("UPDATE print_requests SET closed_at = ? WHERE id = ? AND closed_at IS NULL",
                                (now_iso(), v["id"]))
        return out

    def _view(self, r: Dict[str, Any]) -> Dict[str, Any]:
        r["printers"] = json.loads(r.get("printers") or "[]")
        r["racks"] = json.loads(r.get("racks") or "[]")
        # The send is done when the job has started (K3). How the print goes afterwards gives no new send.
        done = self.db.one("SELECT COUNT(*) AS n FROM jobs WHERE request_id = ? AND state = 'START_OBSERVED'",
                           (r["id"],))["n"]
        marks = ",".join("?" * len(PENDING_STATES))
        live = self.db.one(f"SELECT COUNT(*) AS n FROM jobs WHERE request_id = ? AND outcome IS NULL "
                           f"AND state IN ({marks})", (r["id"], *PENDING_STATES))["n"]
        r["done"], r["live"] = done, live
        r["owed"] = 0 if r.get("cancelled_at") else max(0, r["copies"] - done - live)
        return r

    def cancel(self, rid: int, user: str) -> None:
        """Cancel the rest: copies not sent are not made. Running prints are not affected."""
        self.require(rid)
        self.db.execute("UPDATE print_requests SET cancelled_at = ?, cancelled_by = ? WHERE id = ? AND cancelled_at IS NULL",
                        (now_iso(), user, rid))
        # Also jobs being transferred: they are in the start queue and would otherwise start when the transfer
        # is done (review 2026-11-25, finding 14).
        for j in self.db.all("SELECT id, state FROM jobs WHERE request_id = ? AND outcome IS NULL "
                             "AND state IN ('VALIDATED','UPLOADING','UPLOADED','UPLOAD_FAILED')", (rid,)):
            self.jobs.unqueue(j["id"], user)
            try:
                self.jobs.cancel(j["id"], user)
            except Exception:  # noqa: BLE001  already running: allowed to finish
                pass
        self.request_status.pop(rid, None)
        self.jobs._audit(user, "request_cancelled", str(rid), None)

    def move(self, rid: int, direction: int) -> None:
        rows = [dict(x) for x in self.db.all(f"SELECT id FROM print_requests WHERE {OPEN_SQL} ORDER BY sort, id")]  # noqa: S608
        ids = [x["id"] for x in rows]
        if rid not in ids:
            return
        i = ids.index(rid)
        j = i + (1 if direction > 0 else -1)
        if 0 <= j < len(ids):
            ids[i], ids[j] = ids[j], ids[i]
            for n, x in enumerate(ids, start=1):
                self.db.execute("UPDATE print_requests SET sort = ? WHERE id = ?", (n, x))

    def again(self, job_id: int, user: str) -> int:
        """"Print again": a new request with the same file and target as the job (one copy)."""
        job = self.jobs.get(job_id)
        if job is None or not job.get("file_id"):
            raise RequestError(Msg("job.err.not_found"))
        return self.send(job["file_id"], [job["printer_id"]], user=user, source="again")[0]

    # --- targets ---------------------------------------------------------------------------
    def candidates(self, r: Dict[str, Any]) -> List[str]:
        """Printers the request can go to (before the state and file check)."""
        cfgs = self.jobs.manager.configs
        if r["kind"] == "printer":
            return [p for p in r["printers"] if p in cfgs]
        # A printer dedicated to an active project takes only that project's plates, or a send to it by name.
        return [p for p, c in cfgs.items()
                if (not r.get("model") or c.model == r["model"]) and (not r["racks"] or c.rack_id in r["racks"])
                and p not in self._dedicated]

    def _db_rack_order(self) -> List[str]:
        return [r["id"] for r in self.db.all("SELECT id FROM racks ORDER BY sort, name")]

    def _printer_order(self, pids: List[str]) -> List[str]:
        order = {rid: i for i, rid in enumerate(self.rack_order())}
        cfgs = self.jobs.manager.configs

        def key(p: str) -> Tuple[int, int, int, str]:
            # As the rack is read on the wall: the top level first, and left to right on each level.
            c = cfgs[p]
            return (order.get(c.rack_id, 10 ** 6), -(c.level or 0),
                    c.position if c.position is not None else 10 ** 6, c.name.lower())
        return sorted(pids, key=key)

    # --- holds per printer (survive a restart) ----------------------------------------------
    def _own_hold(self, pid: str) -> Optional[Msg]:
        r = self.db.one("SELECT reason FROM printer_holds WHERE printer_id = ?", (pid,))
        return Msg.parse(r["reason"]) if r else None

    def _set_hold(self, pid: str, reason: Msg) -> None:
        self.db.execute("INSERT OR IGNORE INTO printer_holds (printer_id, reason, since) VALUES (?,?,?)",
                        (pid, reason.to_json(), now_iso()))

    def release(self, pid: str, user: str) -> None:
        """The operator has looked at the printer: the background queue can use it again."""
        self.db.execute("DELETE FROM printer_holds WHERE printer_id = ?", (pid,))
        # Reset the count of failed transfers.
        self.db.execute("UPDATE jobs SET released_by = ? WHERE printer_id = ? AND state = 'UPLOAD_FAILED' "
                        "AND request_id IS NOT NULL AND released_by IS NULL", (user, pid))
        self.jobs.release(pid, user)

    def hold_for(self, pid: str) -> Optional[Msg]:
        """Holds that require someone to look at the printer. Only when a request is waiting for it (otherwise no
        attention).
        """
        ps = self.printer_status.get(pid)
        if ps is not None and ps.force and ps.message.key not in self._NOT_FOR_WALL:
            return ps.message
        return None

    def next_for(self, pid: str) -> Optional[Dict[str, Any]]:
        """The file the printer takes the next time the background queue gives it a job, or None."""
        ps = self.printer_status.get(pid)
        if ps is None or ps.next_request is None:
            return None
        r = self.get(ps.next_request)
        if r is None:
            return None
        f = self.jobs.archive.get(r["file_id"])
        return {"request_id": r["id"], "file": f["original_name"] if f else "?", "kind": r["kind"],
                "why": None if ps.ok else ps.message}

    def waiting_on(self, pids: List[str]) -> Dict[str, List[Dict[str, Any]]]:
        """Requests to specific printers that still have copies left to send (beta report #16)."""
        want, out = set(pids), {}
        for r in self.open():
            if r["kind"] != "printer" or r["owed"] <= 0:
                continue
            for p in r["printers"]:
                if p in want:
                    f = self.jobs.archive.get(r["file_id"])
                    out.setdefault(p, []).append({**r, "file_name": f["original_name"] if f else "?"})
        return out

    def wall_hold(self, pid: str) -> Optional[Msg]:
        return self.hold_for(pid)

    # --- assessment of one printer ----------------------------------------------------------
    def _fails(self, pid: str) -> List[Dict[str, Any]]:
        """Failed transfers in a row (newest first) since the latest release."""
        out = []
        for r in self.db.all("SELECT id, state, released_by, updated_at FROM jobs WHERE printer_id = ? "
                             "AND request_id IS NOT NULL ORDER BY id DESC LIMIT ?",
                             (pid, max(10, self.jobs.scheduler.rules.transfer_tries))):  # funn 45
            if r["state"] != "UPLOAD_FAILED" or r["released_by"]:
                break
            out.append(dict(r))
        return out

    def printer_state(self, pid: str, *, ignore_holds: bool = False, ignore_errors: bool = False) -> PrinterStatus:
        """Can the background queue send the next job to the printer now? Always gives a clear reason when the
        answer is no.
        """
        jobs, m = self.jobs, self.jobs.manager
        cfg = m.configs[pid]
        st = lambda msg, **kw: PrinterStatus(pid, cfg.name, msg, **kw)  # noqa: E731
        if cfg.read_only:
            return st(Msg("job.block.read_only"))
        if jobs.in_maintenance(pid):
            return st(Msg("job.block.maintenance"))
        caps = m.adapters[pid].capabilities()
        if not (caps.upload and caps.start):
            return st(Msg("files.no_upload"))
        snap = m.snapshot(pid)
        if snap.connection != Connection.CONNECTED:
            return st(Msg("job.block.not_connected"))
        if m.freshness(pid) != Freshness.FRESH:
            return st(Msg("job.block.stale"))
        busy = self.db.one("SELECT id FROM jobs WHERE printer_id = ? AND outcome IS NULL AND state IN "
                           "('VALIDATED','UPLOADING','UPLOADED','START_REQUESTED','START_ACKED','START_UNCERTAIN') "
                           "ORDER BY id DESC LIMIT 1", (pid,))
        if busy is not None:
            return st(Msg("queue.st.has_job", job=busy["id"]), job_id=busy["id"])
        state = snap.get("state")
        if not state.known:
            return st(Msg("job.block.state_unknown"))
        sv = getattr(state.value, "value", state.value)
        if sv in (PrintState.PREPARING.value, PrintState.PRINTING.value, PrintState.PAUSED.value, PrintState.BUSY.value):
            return st(Msg("queue.st.printing"))
        from app.domain.jobs import IDLE_STATES
        if state.value not in IDLE_STATES[cfg.vendor]:
            return st(Msg("job.block.not_idle", state=sv))
        ab = jobs.availability_blockers(pid, ignore_errors=ignore_errors)  # errors on the printer, or an unresolved start
        if ab:
            return st(ab[0])
        if ignore_holds:
            return st(Msg("queue.st.ready"), ok=True)
        # --- safeguards (can be overridden by the operator) ---
        own = self._own_hold(pid)
        if own is not None:
            return st(own, force=True, release=True)
        hold = jobs.hold_reason(pid)
        if hold is not None:
            return st(hold, force=True, release=True)
        fails = self._fails(pid)
        if fails:
            if len(fails) >= max(1, jobs.scheduler.rules.transfer_tries):
                msg = Msg("hold.transfer_failed", n=len(fails))
                self._set_hold(pid, msg)
                return st(msg, force=True, release=True)
            left = self._minutes_left(fails[0]["updated_at"], BACKOFF_MIN[min(len(fails), len(BACKOFF_MIN)) - 1])
            if left > 0:
                return st(Msg("queue.st.retry_in", min=max(1, round(left / 60)), n=len(fails)), force=True)
        return st(Msg("queue.st.ready"), ok=True)

    @staticmethod
    def _minutes_left(since: Optional[str], minutes: float) -> float:
        """Seconds left of ``minutes`` counted from the time ``since`` (0 when it has passed, or unknown)."""
        try:
            t = datetime.fromisoformat(str(since))
        except (TypeError, ValueError):
            return 0.0
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        return minutes * 60 - (datetime.now(timezone.utc) - t).total_seconds()

    def _file_for(self, r: Dict[str, Any], pid: str) -> Tuple[Optional[Dict[str, Any]], Optional[Msg]]:
        """The file the printer is to get for the request. For a source file: the variant for the printer's model
        and nozzle. For a sliced file that is only sliced for the wrong model, nozzle or vendor: a new variant
        from the source file, or from the file itself when the model is included (operator 2026-11-25). If the
        variant is missing, slicing is ordered (once), and the reason is returned instead of the file.
        """
        f = self.jobs.archive.get(r["file_id"])
        if f is None or f.get("deleted_at"):
            return None, None
        sl = getattr(self.jobs, "slicing", None)
        if (f.get("profile") or {}).get("format") != "source":
            if sl is None or not sl.enabled or not self._reslice_helps(pid, f):
                return f, None
            src = sl.source_for(f)
            if src is None:
                return f, None  # cannot be fixed: "does not fit" with the reason from the profile check
            return self._variant(r, pid, src, _material_of(f, r))
        if sl is None or not sl.enabled:
            return None, Msg("slice.err.not_configured")
        return self._variant(r, pid, f, r.get("material") or "PLA")

    def _reslice_helps(self, pid: str, f: Dict[str, Any]) -> bool:
        """Does the file not fit only because it is sliced for another model, nozzle or vendor?"""
        verdict = self.jobs.fit(pid, f)
        if verdict.status != "MISMATCH":
            return False
        keys = {m.key for m in verdict.reasons if hasattr(m, "key")}
        return bool(keys & RESLICE_FIXES) and not keys & RESLICE_CANNOT_FIX

    def _variant(self, r: Dict[str, Any], pid: str, src: Dict[str, Any],
                 material: str) -> Tuple[Optional[Dict[str, Any]], Optional[Msg]]:
        sl = self.jobs.slicing
        cfg = self.jobs.manager.configs[pid]
        nz = self.jobs.manager.snapshot(pid).get("nozzle_diameter")
        if not nz.known or not nz.value:
            return None, Msg("queue.st.slice_nozzle_unknown")
        nozzle = float(nz.value)
        variant = sl.variant_for(src["id"], cfg.model, nozzle, material)
        if variant is not None:
            return variant, None
        last = self.db.one("SELECT state, error FROM slice_jobs WHERE source_id = ? AND model = ? AND nozzle = ? "
                           "AND material = ? ORDER BY id DESC LIMIT 1", (src["id"], cfg.model, nozzle, material.upper()))
        if last is not None and last["state"] == "failed":
            # Do not retry by itself: the operator sees the reason and slices again from the file page.
            return None, Msg("queue.st.slice_failed", model=cfg.model, error=Msg(f"slice.err.{last['error']}").to_json())
        if last is None:
            try:
                sl.create(src["id"], model=cfg.model, nozzle=nozzle, material=material, user=r["created_by"],
                          request_id=r["id"])
            except Exception as exc:  # noqa: BLE001  SlicingError: the reason is shown on the printer
                return None, getattr(exc, "msg", Msg("slice.err.slicer_failed"))
        return None, Msg("queue.st.slicing", model=cfg.model, nozzle=f"{nozzle:g}")

    def _slot_wait(self, r: Dict[str, Any], pid: str) -> Optional[Msg]:
        """Multi-filament (item 5): why the queue is waiting for the printer. With a stored mapping: the block
        (the slot has changed, a filament is missing). Without: the printer lacks an exact match, and the text
        says which filaments.
        """
        f, _why = self._file_for(r, pid)
        if f is None:
            return None
        plan = self.jobs.feeder_plan({"printer_id": pid, "profile": f["profile"], "slots": r.get("slots")})
        if plan.hard and plan.blocker is not None:
            return plan.blocker
        if r.get("slots") or not plan.slots or slots_mod.all_exact(list(plan.slots)):
            return None
        off = [x for x in plan.slots if x.match != slots_mod.EXACT]
        return Msg("queue.st.slots_wait", filaments=slots_mod.join(
            [slots_mod.describe({"type": x.type, "color": x.color}) for x in off]).to_json())

    def _fits(self, r: Dict[str, Any], pid: str) -> bool:
        f, _why = self._file_for(r, pid)
        if f is None:
            return False
        verdict = self.jobs.fit(pid, f)
        plan = self.jobs.feeder_plan({"printer_id": pid, "profile": f["profile"], "slots": r.get("slots")})
        if plan.hard and plan.blocker is not None:
            return False  # multi-filament: without a slot for each filament, "Send anyway" does not help
        if plan.slots and not r.get("slots") and not slots_mod.all_exact(list(plan.slots)):
            return False  # the queue itself chooses only where all filaments have an exact match (multi-filament, item 5)
        if r.get("override_by"):  # "Send anyway": a wrong nozzle or material does not stop it (K1)
            return verdict.status == "OK" or self.jobs.fit_overridable(verdict)
        if verdict.status != "OK":
            return False
        return plan.blocker is None

    # --- jobs that have come back ------------------------------------------------------
    def _returns(self) -> None:
        """Jobs from requests that did not get through: give the copy back, and hold the printer in case of
        doubt.
        """
        for j in self.db.all("SELECT * FROM jobs WHERE request_id IS NOT NULL AND outcome IS NULL "
                             "AND state IN ('UPLOAD_FAILED','UPLOADED','VALIDATED') AND return_reason IS NULL"):
            j = dict(j)
            if j["state"] == "UPLOAD_FAILED":
                # Do not retry the same job: the copy is free again, and the count controls the next attempt.
                self.jobs.unqueue(j["id"], "system", Msg("job.ev.returned_upload"))
                self.db.execute("UPDATE jobs SET return_reason = 'upload_failed' WHERE id = ?", (j["id"],))
                continue
            if j["queued_at"] or self.jobs.active_start(j["printer_id"]) is not None:
                continue
            if j.get("operation_id"):
                # Waiting for the plate confirmation from the operator ("Start now"): do not give it back
                # until the operation is cancelled.
                op = self.db.one("SELECT cancelled_at FROM operations WHERE id = ?", (j["operation_id"],))
                if op is not None and not op["cancelled_at"]:
                    continue
            # Taken out of the start queue (the printer became busy, or lost contact): the copy goes back.
            lost = j.get("unqueue_reason") == "job.ev.unqueued_reconnected"  # stored when taken out of the queue (finding 42)
            expired = j.get("unqueue_reason") == "job.ev.unqueued_expired"
            try:
                self.jobs.cancel(j["id"], "system")
            except Exception:  # noqa: BLE001
                continue
            if expired:
                # Waited too long for its printer: the send is over, and the copy does not go back. The file
                # stays in the archive and can be sent again.
                self.db.execute("UPDATE jobs SET return_reason = 'expired' WHERE id = ?", (j["id"],))
                self._expire(j["request_id"])
                continue
            self.db.execute("UPDATE jobs SET return_reason = ? WHERE id = ?", ("lost_contact" if lost else "unqueued", j["id"]))
            self.jobs._event(j["id"], Msg("job.ev.returned"))
            if lost:
                self._set_hold(j["printer_id"], Msg("hold.lost_contact", job=j["id"]))

    # --- fordeling --------------------------------------------------------------------------
    def _expire(self, rid: int) -> None:
        self.db.execute("UPDATE print_requests SET cancelled_at = ?, cancelled_by = 'system' WHERE id = ? AND cancelled_at IS NULL",
                        (now_iso(), rid))
        self.request_status.pop(rid, None)
        self.jobs._audit("system", "request_expired", str(rid), None)

    def _expire_unsent(self) -> None:
        """Sends with no job on the way (the printer is held, or the copy came back) end at the same limit."""
        limit = self.jobs.scheduler.rules.send_expire_min
        if not limit:
            return
        for r in self.open():
            if r["live"] == 0 and r["owed"] > 0 and self._minutes_left(r.get("created_at"), limit) <= 0 and r.get("created_at"):
                self._expire(r["id"])

    def tick(self) -> int:
        """Give ready printers the next job. Returns the number of jobs made."""
        try:
            self.jobs.door.tick()  # a plate cleared by the door releases its hold after the undo window
        except Exception:  # noqa: BLE001
            self._tick_failed("door")
        self._returns()
        self._expire_unsent()
        if getattr(self, "projects", None) is not None:
            try:
                self._dedicated = self.projects.dedicated_active()
                self.projects.tick()  # a ready printer pulls one ordinary send, which this round dispatches
            except Exception:  # noqa: BLE001  projects must not stop the queue
                self._tick_failed("projects")
        reqs = self.open()
        owed = {r["id"]: r["owed"] for r in reqs}
        cands: Dict[int, set] = {}
        for r in list(reqs):
            try:
                cands[r["id"]] = set(self.candidates(r))
            except Exception:  # one send that cannot be read must not stop the others (review 2026-12-07)
                self._tick_failed(f"send {r['id']}")
                reqs.remove(r)
        everyone = sorted({p for s in cands.values() for p in s})
        statuses: Dict[str, PrinterStatus] = {}
        made = 0
        for pid in self._printer_order(everyone):
            try:
                made += self._tick_printer(pid, reqs, cands, owed, statuses)
            except Exception:  # one printer's send that raises must not stop the other printers
                self._tick_failed(f"printer {pid}")
                if pid in self.printer_status:
                    statuses[pid] = self.printer_status[pid]
        self._finish_tick(reqs, cands, owed, statuses)
        return made

    def _tick_failed(self, what: str) -> None:
        """Log the traceback, at most once a minute for the same thing."""
        now = time.monotonic()
        if now - self._tick_errors.get(what, -1e9) >= 60:
            self._tick_errors[what] = now
            log.exception("The queue could not handle %s in this round", what)

    def _tick_printer(self, pid: str, reqs: List[Dict[str, Any]], cands: Dict[int, set], owed: Dict[int, int],
                      statuses: Dict[str, PrinterStatus]) -> int:
        made = 0
        wanted = [r for r in reqs if pid in cands[r["id"]] and owed[r["id"]] > 0]
        ps = self.printer_state(pid, ignore_errors=any(r.get("override_by") for r in wanted))
        if wanted and ps.message.key == "queue.st.printing":
            # The printer has started something else before the send started (K3): stop and show under
            # Attention.
            self._set_hold(pid, Msg("hold.started_other"))
            ps = PrinterStatus(pid, ps.name, Msg("hold.started_other"), force=True, release=True)
        if not wanted:
            if ps.force:
                ps = PrinterStatus(pid, ps.name, Msg("queue.st.empty"))  # nothing is waiting: no attention
        elif ps.ok:
            r = next((r for r in wanted if self._fits(r, pid)), None)
            if r is None:
                # Waiting for slicing (or slicing failed): say so, instead of "nothing fits".
                why = next((w for w in (self._file_for(x, pid)[1] for x in wanted) if w is not None), None)
                why = why or next((w for w in (self._slot_wait(x, pid) for x in wanted) if w is not None), None)
                ps = PrinterStatus(pid, ps.name, why or Msg("queue.st.nothing_fits"))
            else:
                ps.job_id = self._dispatch(r, pid, by=f"queue:{r['id']}")
                ps.message = Msg("queue.st.sent", job=ps.job_id)
                owed[r["id"]] -= 1
                made += 1
        statuses[pid] = ps
        self._tell(pid, ps, wanted)
        return made

    def _finish_tick(self, reqs: List[Dict[str, Any]], cands: Dict[int, set], owed: Dict[int, int],
                     statuses: Dict[str, PrinterStatus]) -> None:
        # "Next: …" on the wall tile: each copy still owed is shown on one printer, in the distribution order.
        # Otherwise three waiting printers would all show "Next" for one copy.
        claim = dict(owed)
        for pid in self._printer_order(list(statuses)):
            r = next((r for r in reqs if pid in cands[r["id"]] and claim[r["id"]] > 0 and self._fits(r, pid)), None)
            if r is not None:
                statuses[pid].next_request = r["id"]
                claim[r["id"]] -= 1
        self.printer_status = statuses
        self.request_status = {}
        for r in reqs:
            if owed[r["id"]] <= 0:
                sent_now = owed[r["id"]] < r["owed"]  # sent in this round: in progress, even if the count is older
                self.request_status[r["id"]] = Msg("requests.st.underway") if r["live"] or sent_now \
                    else Msg("requests.st.done")
                continue
            reasons = [statuses[p] for p in self._printer_order(list(cands[r["id"]])) if p in statuses]
            if not reasons:
                self.request_status[r["id"]] = Msg("requests.st.no_printer")
            elif r["kind"] == "printer":
                self.request_status[r["id"]] = reasons[0].message
            elif any(s.message.key == "queue.st.slots_wait" for s in reasons) and not any(s.ok for s in reasons):
                # Multi-filament: no free printer has the filaments loaded (item 5)
                fils = ((self.jobs.archive.get(r["file_id"]) or {}).get("profile") or {}).get("filaments") or []
                self.request_status[r["id"]] = Msg("requests.st.slots_wait", filaments=slots_mod.join(
                    [slots_mod.describe(x) for x in fils]).to_json()) if fils else Msg("requests.st.waiting_any")
            else:
                self.request_status[r["id"]] = Msg("requests.st.waiting_any")

    # Reasons not worth a message: everything goes as it should, or the job has its own messages (the start
    # queue).
    _QUIET = ("queue.st.ready", "queue.st.sent", "queue.st.has_job", "queue.st.empty", "queue.st.printing")

    def _tell(self, pid: str, ps: PrinterStatus, wanted: List[Dict[str, Any]]) -> None:
        """A message when a send on the printer waits with a new reason, or stops and needs a person."""
        key = ps.message.key if wanted else ""
        if key == self._said.get(pid, ""):
            return
        self._said[pid] = key
        if not wanted or key in self._QUIET:
            return
        r = wanted[0]
        f = self.jobs.archive.get(r["file_id"]) or {}
        level = "need" if ps.force else "info"
        self.jobs.activity.add("activity.stopped" if ps.force else "activity.waiting",
                               Msg("activity.stopped" if ps.force else "activity.waiting", printer=ps.name,
                                   file=short_name(str(f.get("original_name", "?"))), reason=ps.message.to_json()),
                               level=level, printer=pid, request_id=r["id"])

    def _dispatch(self, r: Dict[str, Any], pid: str, *, by: str, force_by: Optional[str] = None) -> int:
        f, _why = self._file_for(r, pid)
        jid = self.jobs.create_from_file(pid, f["id"] if f else r["file_id"], by, override_by=r.get("override_by"))
        self.db.execute("UPDATE jobs SET request_id = ?, force_by = ?, slots = ?, timelapse = ?, record = ? WHERE id = ?",
                        (r["id"], force_by, r.get("slots"), 1 if r.get("timelapse") else 0,
                         1 if r.get("record") else 0, jid))  # multi-filament: the mapping chosen when sending
        src = self.jobs.archive.get(r["file_id"]) or {}
        if r.get("material") and (src.get("profile") or {}).get("format") != "source":
            # Material override from the print dialog (a source file uses the material for slicing instead).
            self.db.execute("UPDATE jobs SET material_override = ? WHERE id = ?", (r["material"], jid))
        self.jobs._event(jid, Msg("job.ev.from_request", request=r["id"]))
        if r.get("project_file_id") and self.projects is not None:
            self.projects.on_dispatch(r, pid, jid)  # the job is a plate of the project
        try:
            self.jobs.begin_transfer(jid, by)
        except Exception as exc:  # noqa: BLE001  JobError: shown on the job; the next round assesses again
            log.info("Request %s: transfer to %s not started (%s)", r["id"], pid, type(exc).__name__)
        try:
            self.jobs.queue(jid, force_by or by)
        except Exception as exc:  # noqa: BLE001  the printer became busy in the meantime: the job is given back
            log.info("Request %s: start on %s not queued (%s)", r["id"], pid, type(exc).__name__)
        return jid

    def force(self, pid: str, user: str) -> int:
        """The operator forces the next job to the printer now: ignores the hold, the waiting time and the start
        rules, but not the power circuit (the job waits in the queue while its circuit is full).
        """
        if pid not in self.jobs.manager.configs:
            raise RequestError(Msg("job.err.printer_missing"))
        ps = self.printer_state(pid, ignore_holds=True)
        if not ps.ok:
            raise RequestError(ps.message)  # the printer's own state cannot be overridden
        r = next((r for r in self.open() if r["owed"] > 0 and pid in self.candidates(r) and self._fits(r, pid)), None)
        if r is None:
            raise RequestError(Msg("queue.st.nothing_fits"))
        self.release(pid, user)
        jid = self._dispatch(r, pid, by=user, force_by=user)
        self.jobs._audit(user, "request_forced", str(r["id"]), f"{pid} job {jid}")
        return jid

    # --- sending (docs/features/queue-and-start.md) ------------------------------------------------------------------
    def send_blocker(self, pid: str, f: Dict[str, Any]) -> Optional[Msg]:
        """Why the file cannot be sent to the printer at all (None = can be sent, possibly with a warning)."""
        cfgs = self.jobs.manager.configs
        if pid not in cfgs:
            return Msg("job.err.printer_missing")
        ps = self.printer_state(pid, ignore_holds=True, ignore_errors=True)
        if not ps.ok and ps.message.key != "queue.st.has_job":
            return ps.message
        if ps.message.key == "queue.st.has_job" and not self.waiting_on([pid]):
            return ps.message  # a job that did not come from a send (for example from the job page)
        if (f.get("profile") or {}).get("format") == "source":
            return None  # being sliced for the printer
        verdict = self.jobs.fit(pid, f)
        if verdict.status != "OK" and not self.jobs.fit_overridable(verdict) and not self._reslice_possible(pid, f):
            return verdict.reasons[0] if verdict.reasons else Msg("queue.st.nothing_fits")
        return None

    def _reslice_possible(self, pid: str, f: Dict[str, Any]) -> bool:
        sl = getattr(self.jobs, "slicing", None)
        return bool(sl is not None and sl.enabled and self._reslice_helps(pid, f) and sl.source_for(f) is not None)

    def stopped(self, pid: str) -> bool:
        """The previous print on the printer stopped before it was finished (the printer reports FAILED or
        STOPPED).
        """
        st = self.jobs.manager.snapshot(pid).get("state") if pid in self.jobs.manager.configs else None
        return bool(st is not None and st.known and getattr(st.value, "value", st.value) in
                    (PrintState.FAILED.value, PrintState.STOPPED.value))

    def slot_rows(self, pid: str, f: Dict[str, Any], manual: Optional[Dict[Any, str]] = None,
                  user: str = slots_mod.AUTO) -> Optional[List[slots_mod.SlotRow]]:
        """Multi-filament: the mapping filament → slot for the printer, with the operator's choices (``manual``).
        None when the file is not a multi-filament file for this printer, or the printer has no AMS (the file
        check says so then).
        """
        cfg = self.jobs.manager.configs.get(pid)
        prof = f.get("profile") or {}
        if cfg is None or not slots_mod.slot_mode(prof, cfg.vendor, cfg.model):
            return None
        if self.jobs._no_ams(pid, prof) is not None:
            return None
        snap = self.jobs.manager.snapshot(pid)
        tr = snap.get("trays")
        active = snap.get("filament")
        active_src = active.value.get("source") if active.known and active.value else None
        return slots_mod.plan(prof.get("filaments") or [], list(tr.value or ()) if tr.known else [],
                              prefer=[cfg.feeder, active_src], manual=manual, user=user)

    def _trays(self, pid: str) -> List[Dict[str, Any]]:
        tr = self.jobs.manager.snapshot(pid).get("trays")
        return list(tr.value or ()) if tr.known else []

    def warnings(self, pid: str, f: Dict[str, Any], material: Optional[str] = None,
                 slots: Optional[Dict[Any, str]] = None) -> List[Msg]:
        """The warning before sending (K1): what the printer reports that suggests it is not ready."""
        m = self.jobs.manager
        out: List[Msg] = []
        snap = m.snapshot(pid)
        st = snap.get("state")
        sv = getattr(st.value, "value", st.value) if st.known else None
        if self.jobs.availability_blockers(pid) != self.jobs.availability_blockers(pid, ignore_errors=True):
            from app.domain.status import errors_list
            codes = ", ".join(e.code for e in errors_list(snap.get("errors")) if e.severity == "error")[:120]
            out.append(Msg("send.warn.errors", codes=codes or "?"))
        if sv == PrintState.FINISHED.value and self.jobs.door.cleared(pid):
            pass  # the door says the plate was cleared (docs/features/door-ready.md)
        elif sv == PrintState.FINISHED.value:
            name = snap.get("job_name")
            if name.known and name.value:
                out.append(Msg("send.warn.finished", name=short_name(str(name.value), 60)))
            else:  # the printer does not report the name (CORE One): not "(?)" (physical test 2026-11-29)
                out.append(Msg("send.warn.finished_unnamed"))
        elif sv in (PrintState.FAILED.value, PrintState.STOPPED.value):
            out.append(Msg("send.warn.stopped"))
        if (f.get("profile") or {}).get("format") != "source":
            verdict = self.jobs.fit(pid, f)
            if verdict.status != "OK" and self.jobs.fit_overridable(verdict) and not self._reslice_possible(pid, f):
                out.extend(Msg("send.warn.fit", reason=x.to_json()) for x in verdict.reasons)
            rows = self.slot_rows(pid, f, slots)
            if rows is not None:
                # Multi-filament: missing slots, and everything that is not an automatic, exact match, must be
                # confirmed
                sides = slots_mod.wrong_side(rows, self._trays(pid)) if slots_mod.missing(rows) else []
                if sides:  # two extruders: the material is loaded, but only on the other side
                    out.extend(sides)
                elif slots_mod.missing(rows):
                    out.append(Msg("send.warn.slots_missing",
                                   materials=", ".join(r.type for r in slots_mod.missing(rows))))
                out.extend(slot_warning(r) for r in slots_mod.needs_confirm(rows))
            else:
                plan = self.jobs.feeder_plan({"printer_id": pid, "profile": f.get("profile") or {},
                                              "material_override": material})
                if plan.blocker is not None:
                    out.append(Msg("send.warn.material", reason=plan.blocker.to_json()))
        for r in self.waiting_on([pid]).get(pid, []):
            out.append(Msg("send.warn.waiting", file=r["file_name"][:80]))
        if self.projects is not None and self.projects.enabled():
            d = self.projects.dedicated_to(pid)
            if d is not None:
                out.append(Msg("send.warn.dedicated", project=d["name"]))
        return out

    def file_fits(self, pid: str, f: Dict[str, Any]) -> Optional[Msg]:
        """Would the queue send this sliced file to the printer now? None = yes, else the first reason. The same
        file and material checks as a send (_fits), for the projects' pull (app/domain/projects.py)."""
        verdict = self.jobs.fit(pid, f)
        if verdict.status != "OK":
            return verdict.reasons[0] if verdict.reasons else Msg("queue.st.nothing_fits")
        plan = self.jobs.feeder_plan({"printer_id": pid, "profile": f["profile"], "slots": None})
        if plan.blocker is not None:
            return plan.blocker
        if plan.slots and not slots_mod.all_exact(list(plan.slots)):
            return Msg("queue.st.nothing_fits")
        return None

    def pick_free(self, f: Any, *, model: Optional[str] = None, racks: Optional[List[str]] = None,
                  material: Optional[str] = None) -> Optional[str]:
        """"Any free printer that fits" (K2): the first printer that is free now, fits the file and has no
        warning. ``f`` can be one file or a list of alternatives (docs/features/queue-and-start.md).
        """
        picked, _ = self.pick_free_many(f, 1, model=model, racks=racks, material=material)
        return picked[0] if picked else None

    def pick_free_many(self, f: Any, n: int, *, model: Optional[str] = None, racks: Optional[List[str]] = None,
                       material: Optional[str] = None) -> Tuple[List[str], int]:
        """Up to ``n`` different printers for "Any free printer" with a quantity (feedback #32): each one free
        now, fitting the file and without a warning, in the order of rack and position. Also returns how many
        printers in the choice (model, racks) fit the file at all, so the answer can say why fewer went.
        A printer is free only while it has no open send (``waiting_on``), so the pick and the send that writes
        that send must follow each other with nothing in between: see "No two sends pick the same printer" in
        docs/features/queue-and-start.md.
        """
        files = f if isinstance(f, list) else [f]
        cfgs = self.jobs.manager.configs
        racks = [r for r in (racks or []) if r]
        pids = [p for p, c in cfgs.items() if (not model or c.model == model) and (not racks or c.rack_id in racks)]
        out: List[str] = []
        fitting = 0
        for pid in self._printer_order(pids):
            one = self.best_file(pid, files)
            if one is None:
                continue
            fitting += 1
            if len(out) >= n or self.send_blocker(pid, one) is not None or self.waiting_on([pid]):
                continue
            if self.printer_state(pid, ignore_holds=True).ok and not self.warnings(pid, one, material):
                out.append(pid)
        return out, fitting

    def best_file(self, pid: str, files: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Alternatives (docs/features/queue-and-start.md): the file that fits the printer best. First one that fits fully, then
        one that can be re-sliced, then one that only deviates in nozzle or material ("Send anyway"), and
        finally a source file.
        """
        ranked: List[Tuple[int, int, Dict[str, Any]]] = []
        for f in files:
            if (f.get("profile") or {}).get("format") == "source":
                ranked.append((3, f["id"], f))
                continue
            v = self.jobs.fit(pid, f)
            if v.status == "OK":
                ranked.append((0, f["id"], f))
            elif self._reslice_possible(pid, f):
                ranked.append((1, f["id"], f))
            elif self.jobs.fit_overridable(v):
                ranked.append((2, f["id"], f))
        return min(ranked, key=lambda x: (x[0], x[1]))[2] if ranked else None

    def send(self, file_id: int, pids: List[str], *, user: str, material: Optional[str] = None,
             override: Any = False, source: str = "archive",
             per_printer: Optional[Dict[str, int]] = None,
             slots: Optional[Dict[str, List[Dict[str, Any]]]] = None, timelapse: bool = False,
             record: bool = False) -> List[int]:
        """Send the file to the printers now (K1–K5). A send that has not started on the printer is replaced. A
        hold on the printer is released, because the sender has seen the warning. ``override``: True, or the
        printers where someone has pressed "Send anyway". ``per_printer``: alternatives, printer → file
        (otherwise ``file_id``). Returns the sends.
        """
        ids: List[int] = []
        per = per_printer or {}
        for pid in dict.fromkeys(pids):
            fid = per.get(pid, file_id)
            for old in self.waiting_on([pid]).get(pid, []):
                self.cancel(old["id"], user)
            if self._own_hold(pid) is not None or self.jobs.hold_reason(pid) is not None or self._fails(pid):
                self.release(pid, user)
            rid = self.create(fid, user=user, printer=pid, source=source, material=material,
                              slots=(slots or {}).get(pid), timelapse=timelapse, record=record)
            if override is True or (not isinstance(override, bool) and pid in override):
                self.db.execute("UPDATE print_requests SET override_by = ? WHERE id = ?", (user, rid))
                self.jobs._audit(user, "request_override", str(rid), pid)
            ids.append(rid)
        f = self.jobs.archive.get(file_id) or {}
        self.jobs.activity.batch(ids, str(f.get("original_name", "?"))[:80])
        self.tick()
        return ids

    def _migrate_safety_net(self) -> None:
        """Once at the upgrade to the queue as a safety net (K6): sends that are not in progress are cancelled
        and logged. Those in progress are allowed to finish, without more copies.
        """
        key = "migr.ko_2026_11_28"
        if self.db.one("SELECT 1 FROM settings WHERE key = ?", (key,)):
            return
        n = 0
        starting = ("START_REQUESTED", "START_ACKED", "START_UNCERTAIN")
        for r in self.db.all("SELECT * FROM print_requests WHERE cancelled_at IS NULL"):
            v = self._view(dict(r))
            # In progress = started or about to start. A transferred job that is waiting (for example for the
            # old plate confirmation in a multi-start) is not in progress (found during the installation
            # 2026-11-28).
            marks = ",".join("?" * len(starting))
            going = self.db.one(f"SELECT COUNT(*) AS n FROM jobs WHERE request_id = ? AND outcome IS NULL "
                                f"AND state IN ({marks})", (v["id"], *starting))["n"]
            if v["live"] > 0 and going == 0:
                self.cancel(v["id"], "system")
                self.jobs._audit("system", "request_cancelled", str(v["id"]), "docs/features/queue-and-start.md K6")
                n += 1
            elif v["live"] == 0 and v["owed"] > 0:
                self.db.execute("UPDATE print_requests SET cancelled_at = ?, cancelled_by = 'system' WHERE id = ?",
                                (now_iso(), v["id"]))
                self.jobs._audit("system", "request_cancelled", str(v["id"]), "docs/features/queue-and-start.md K6")
                n += 1
            elif v["owed"] > 0:
                self.db.execute("UPDATE print_requests SET copies = ? WHERE id = ?", (v["done"] + v["live"], v["id"]))
        self.db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?, ?, ?, 'system')",
                        (key, json.dumps({"cancelled": n}), now_iso()))
        if n:
            log.info("The queue as a safety net: %s waiting sends cancelled at the upgrade", n)

    # --- transition from queues (milestone C part 3) ----------------------------------------------------
    def _migrate_queues(self) -> None:
        """Queue lines that are not finished become requests with the same target and remaining count (once).
        """
        try:
            rows = self.db.all("SELECT i.*, q.scope_type, q.scope_value FROM queue_items i JOIN print_queues q "
                               "ON q.id = i.queue_id WHERE i.removed_at IS NULL")
        except Exception:  # noqa: BLE001  the tables do not exist (a new database without queues)
            return
        for it in rows:
            it = dict(it)
            done = self.db.one("SELECT COUNT(*) AS n FROM jobs WHERE queue_item_id = ? AND outcome = 'FINISHED'",
                               (it["id"],))["n"]
            left = it["copies"] - done
            if left > 0:
                kw: Dict[str, Any] = {}
                if it["scope_type"] == "printer":
                    kw["printer"] = it["scope_value"]
                elif it["scope_type"] == "rack":
                    kw["racks"] = [it["scope_value"]]
                else:
                    kw["model"] = it["scope_value"]
                try:
                    rid = self.create(it["file_id"], user=it["created_by"], copies=left, source="queue", **kw)
                except RequestError:
                    rid = None
                if rid is not None:
                    self.db.execute("UPDATE jobs SET request_id = ? WHERE queue_item_id = ? AND outcome IS NULL",
                                    (rid, it["id"]))
            self.db.execute("UPDATE queue_items SET removed_at = ? WHERE id = ?", (now_iso(), it["id"]))
