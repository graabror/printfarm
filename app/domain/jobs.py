"""Jobs: validated file → transfer → the operator's start confirmation → start requested → observed.

States:

    VALIDATED ─transfer→ UPLOADING ─→ UPLOADED ─(operator confirms plate, starts)→ START_REQUESTED
    UPLOADING ─→ UPLOAD_FAILED (partial/unconfirmed; can be retried, never startable)
    REJECTED: the file profile does not fit (or is unknown) for the printer. Never startable.
    START_REQUESTED ─→ START_ACKED     the printer acknowledged. This is NOT a start.
                    ─→ START_REJECTED  explicit refusal; certainly not started; can be retried
                    ─→ START_UNCERTAIN the answer is missing; a new start is blocked until the outcome is resolved
    START_ACKED | START_UNCERTAIN ─(reconciliation against status)→ START_OBSERVED | NOT_STARTED
    Before the start: CANCELLED (the operator discards the job).

Rules:
- The start request is stored in the database before it is sent. A unique partial index allows only one active
  start request (REQUESTED/ACKED/UNCERTAIN) per printer.
- "Start observed" requires fresh status received after the request, an active state and that the
  unique job marker is in the printer's job name. An old job name (P1S keeps it in IDLE)
  can therefore never be taken as our start.
- "Not started" is set automatically only after a window of repeated fresh readings where
  the printer is idle without the marker. Otherwise the operator decides, and the choice is logged.

Monitoring after the start (milestone B): in a window after "start observed" the app watches the printer. If
it goes to pause, error or ATTENTION with our job, the job gets the note "Started, but stopped" with the
printer's error codes. The note is an event, not a new state. If a job ends as "not started", the printer's
errors from the same time are stored as a possible cause (not proven).
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import re
import secrets
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Set, Tuple

from app.adapters.base import (
    AdapterError,
    PrinterUnreachable,
    RemoteFile,
    StartRejected,
    StartSpec,
    StartUncertain,
    UploadFailed,
)
from app.auth import now_iso
from app.domain import extruders
from app.domain import slots as slots_mod
from app.domain.archive import Archive, ArchiveError
from app.domain.circuits import Circuits
from app.domain.scheduler import StartScheduler, Wait
from app.i18n import Msg
from app.models import assumed_model
from app.db import Database, PerWrite
from app.domain.manager import StatusManager
from app.domain.status import Connection, Freshness, PrintState, errors_list
from app.files.profile import (
    MISMATCH,
    OK,
    FileFormatError,
    FileProfile,
    Verdict,
    check,
    detect_format,
    extract_thumbnail,
    read_profile,
)

log = logging.getLogger("printfarm.jobs")

VALIDATED = "VALIDATED"
REJECTED = "REJECTED"
UPLOADING = "UPLOADING"
UPLOADED = "UPLOADED"
UPLOAD_FAILED = "UPLOAD_FAILED"
START_REQUESTED = "START_REQUESTED"
START_ACKED = "START_ACKED"
START_REJECTED = "START_REJECTED"
START_UNCERTAIN = "START_UNCERTAIN"
START_OBSERVED = "START_OBSERVED"
NOT_STARTED = "NOT_STARTED"
CANCELLED = "CANCELLED"

ACTIVE_START = (START_REQUESTED, START_ACKED, START_UNCERTAIN)
# Can be put in the start queue: waiting for transfer or ready to start.
QUEUEABLE = (VALIDATED, UPLOADING, UPLOADED, UPLOAD_FAILED, START_REJECTED, NOT_STARTED)
# Blocks that take a start out of the queue: the plate may have changed, so the operator must confirm again.
# A file for another model can never start on the printer, so it leaves the queue at once too (operator 2026-12-19),
# for example after the app corrected the printer's model (app/domain/model_fix.py)
QUEUE_DROP_BLOCKERS = ("job.block.not_idle", "job.block.active_start", "job.block.errors", "job.block.read_only",
                       "job.block.maintenance", "file.chk.model")
STARTABLE = (UPLOADED, START_REJECTED, NOT_STARTED)
TRANSFERABLE = (VALIDATED, UPLOAD_FAILED, START_REJECTED, NOT_STARTED)  # the file may have disappeared
MARKER_CACHE = 5000  # markers for the job image on the tiles kept in memory (finding 37)
UPLOAD_BACKOFF_S = (60.0, 300.0, 900.0)  # the start queue: pause before a new transfer attempt (finding 15)
# "Send anyway" (docs/features/queue-and-start.md, K1): reasons from the file check that can be overridden. A wrong model or file
# type cannot, because the printer cannot print the file at all.
OVERRIDABLE_FIT = {"file.chk.nozzle", "file.chk.printer_nozzle_unknown", "file.chk.no_nozzle", "file.chk.material",
                   "file.chk.no_material", "file.chk.nozzle_side", "file.chk.nozzle_side_unknown",
                   "file.chk.flow_side"}
# States that give a message about the background (key, level). See app/domain/activity.py.
ACTIVITY_STATES = {
    "START_REQUESTED": ("activity.start_sent", "info"),
    "START_OBSERVED": ("activity.started", "info"),
    "UPLOAD_FAILED": ("activity.upload_failed", "info"),
    "START_REJECTED": ("activity.start_rejected", "need"),
    "START_UNCERTAIN": ("activity.start_uncertain", "need"),
    "NOT_STARTED": ("activity.not_started", "need"),
}
CANCELLABLE = (VALIDATED, REJECTED, UPLOADED, UPLOAD_FAILED, START_REJECTED, NOT_STARTED)
# Jobs that did not get to the printer or did not start, and are not in the start queue: discarded by the app after
# DISCARD_FAILED_AFTER_H hours, so they leave Active (feedback #35, operator 2026-12-10).
STALE_FAILED = (UPLOAD_FAILED, START_REJECTED, NOT_STARTED)
DISCARD_FAILED_AFTER_H = 24

IDLE_STATES = {
    "bambu": {PrintState.IDLE, PrintState.FINISHED, PrintState.FAILED},
    "prusa": {PrintState.IDLE, PrintState.FINISHED, PrintState.STOPPED},
}
RUNNING_STATES = {PrintState.PREPARING, PrintState.PRINTING, PrintState.PAUSED, PrintState.FINISHED}
STOP_STATES = {PrintState.PAUSED, PrintState.FAILED, PrintState.STOPPED, PrintState.ATTENTION, PrintState.ERROR}
MARKER_RE = re.compile(r"pf[0-9a-f]{8}")
# Bambu print_error "The task was canceled.": stays after a cancel until the next print starts.
LEFTOVER_CANCEL_CODE = "0300_400C"
# Notes that carry the printer's reason for a start that did not happen or a print that stopped
# (docs/design/start-failure-reason.md). The reason ("why") is made from the stored codes and message when read.
REASON_NOTES = frozenset({"job.note.possible_cause", "job.note.stopped", "job.note.failed"})
PRUSALINK_CODE = "PRUSALINK"  # PrusaLink has no codes: the printer's message is the reason
MAX_FILE_BYTES = 1024 ** 3


class JobError(Exception):
    """The action is not allowed now. The messages (translatable) are shown to the operator."""

    def __init__(self, *messages: Msg) -> None:
        self.messages: List[Msg] = list(messages)
        super().__init__(" ".join(str(m) for m in self.messages))


@dataclass
class _Watch:
    """Reconciliation of one start request (only in memory; started again after a restart)."""

    since_mono: float
    since_updates: int  # status messages received before the request
    last_updates: int = -1
    idle_reads: int = 0
    # The printer already showed the file's name before the request (the same file printed before). Then the
    # name says nothing about the new start: only a state that shows an active print counts as an observed
    # start.
    name_before: bool = False


@dataclass
class _Follow:
    """A started job that is followed until the printer reports the outcome (in memory; restored on restart).
    """

    pid: str
    marker: str
    last_state: Optional[str] = None
    before: FrozenSet[str] = frozenset()  # error codes when the start was observed (unknown after a restart)


@dataclass
class _After:
    """Monitoring of a job in the window after an observed start (in memory; restored on restart)."""

    until_mono: float
    pid: str
    marker: str
    before: FrozenSet[str] = frozenset()  # error codes the printer reported when the start was observed


@dataclass
class _Reason:
    """Codes are collected on a job's reason for a short window after the event: a printer often reports the
    code a few seconds after the state (in memory only).
    """

    until_mono: float
    pid: str
    before: FrozenSet[str]
    event_id: Optional[int]


@dataclass
class JobServiceConfig:
    files_dir: Path
    reconcile_interval_s: float = 1.0
    not_started_window_s: float = 120.0  # Bambu can stay in PREPARE for a long time
    not_started_min_reads: int = 3
    start_timeout_s: float = 30.0
    ack_silent_s: float = 600.0  # an acknowledged start that is still not seen after this long needs a person
    watch_after_start_s: float = 600.0  # 0 = off
    reason_window_s: float = 15.0  # codes that come this long after a stop still count as the reason
    max_file_bytes: int = MAX_FILE_BYTES


def reason_why(note: Any, pid: str) -> Msg:
    """The short reason in a reason note: the first new code, otherwise the printer's message, otherwise none.
    Missing data is said plainly ("no reason given by the printer"), never guessed.
    """
    p = getattr(note, "params", None) or {}
    codes = [c for c in str(p.get("codes") or "").split() if c != PRUSALINK_CODE]
    message = str(p.get("message") or "").strip().rstrip(".")
    if codes:  # the code's text from the error code catalogue, otherwise the printer's message, otherwise the code
        return Msg("reason.error", code=codes[0], pid=pid, message=message)
    if message:
        return Msg("reason.text", text=message)
    return Msg("reason.none")


def with_why(value: Any, pid: str) -> Any:
    """A reason note with its "why" filled in from the codes (also for notes stored before the reason)."""
    m = Msg.parse(value) if isinstance(value, str) else value
    if isinstance(m, Msg) and m.key in REASON_NOTES and "why" not in m.params:
        return Msg(m.key, **m.params, why=reason_why(m, pid).to_json())
    return m


def minutes_since(iso: Any) -> float:
    """Minutes since a stored time (0 when it is missing or cannot be read)."""
    try:
        t = datetime.fromisoformat(str(iso))
    except (TypeError, ValueError):
        return 0.0
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - t).total_seconds() / 60


def safe_stem(name: str) -> str:
    """A short, ASCII-safe file name without extension (the printers' storage is often FAT)."""
    base = Path(name).name
    for ext in (".gcode.3mf", ".bgcode", ".gcode"):
        if base.lower().endswith(ext):
            base = base[: -len(ext)]
            break
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", base).strip("_") or "jobb"
    return stem[:40]


def job_id_running(svc: "JobService", pid: str, job: Dict[str, Any]) -> bool:
    """Is the app still following the job (the print is running)?"""
    return job["id"] in svc._follow


def name_marker(remote_name: str, fallback: str) -> str:
    """The marker in the name on the printer (pf + 8 hex). Old jobs: the job's own marker."""
    m = MARKER_RE.search(remote_name or "")
    return m.group(0) if m else fallback


def extension(name: str) -> str:
    n = name.lower()
    for ext in (".gcode.3mf", ".bgcode", ".gcode"):
        if n.endswith(ext):
            return ext
    return ""


class JobService:
    def __init__(
        self,
        db: Database,
        manager: StatusManager,
        config: JobServiceConfig,
        *,
        audit: Optional[Callable[[str, str, Optional[str], Optional[str]], None]] = None,
    ) -> None:
        self.db = db
        self.manager = manager
        self.cfg = config
        self.cfg.files_dir.mkdir(parents=True, exist_ok=True)
        self._audit = audit or (lambda *a: None)
        self._locks: Dict[str, asyncio.Lock] = {}
        self.changing: Set[str] = set()  # printers whose model the app is changing now (app/domain/model_fix.py)
        self._transfer_later: Dict[int, str] = {}  # multi-start jobs whose transfer met a model change: job → user
        self._watch: Dict[int, _Watch] = {}
        self._after: Dict[int, _After] = {}
        self._before: Dict[int, FrozenSet[str]] = {}  # error codes when the start request was sent
        self._reasons: Dict[int, _Reason] = {}  # reasons still collecting codes
        self._tasks: List["asyncio.Task[Any]"] = []
        self._loop_errors: Dict[Tuple[str, str], float] = {}  # (half, error) → when the scheduler last logged it
        # job → (failed transfers, earliest next attempt; None while an attempt is running) in the start queue
        self._upload_retry: Dict[int, Tuple[int, Optional[float]]] = {}
        self._reconciler: Optional["asyncio.Task[None]"] = None
        self.archive = Archive(db, self.cfg.files_dir, max_file_bytes=self.cfg.max_file_bytes, audit=self._audit)
        self.scheduler = StartScheduler(db, manager, rack_of=self._rack_of, circuits=Circuits(db))
        self.scheduler.in_maintenance = lambda pid: self.in_maintenance(pid)  # a printer in maintenance draws 0 W
        self._queue_wait: Dict[int, Msg] = {}  # job in the start queue → why it is waiting (the latest assessment)
        from app.domain.activity import Activity
        self.activity = Activity()  # messages about what the app does in the background (operator 2026-11-28)
        # Job in the start queue → the printer's connection session when the plate was confirmed. A new
        # session (or unknown, after a restart of the app) means the app has not seen the printer the whole
        # time: the plate must be confirmed again.
        self._queued_session: Dict[int, int] = {}
        # The job name the printer reported when the job was queued. Another name after the contact came back
        # means the printer has started something else in the meantime (docs/features/queue-and-start.md, K3).
        self._queued_name: Dict[int, Optional[str]] = {}
        self._queue_by_printer: Dict[str, Dict[str, Any]] = {}  # for the status wall, updated each round
        self._tick_errors: Dict[int, str] = {}  # job in the start queue → the latest error type, so it is logged once
        self._follow: Dict[int, _Follow] = {}  # started jobs that are followed until the outcome is known
        from app.domain.requests import PrintRequests
        self.requests = PrintRequests(self)  # the background queue (docs/features/queue-and-start.md)
        from app.domain.door import DoorWatch
        self.door = DoorWatch(self)  # the door as the ready signal (docs/features/door-ready.md)
        from app.domain.projects import ProjectService  # noqa: PLC0415  (projects imports jobs' types)
        self.projects = ProjectService(self)  # orders with parts, pulled by ready printers (docs/features/projects.md)
        self.requests.projects = self.projects
        self.archive.projects_using = self.projects.projects_using  # a file an open project uses stays (feedback #45)
        # While an approved update is waiting (app/updates.py), nothing new is started from the queue. Set by
        # the app.
        self.hold_for_update: Callable[[], bool] = lambda: False
        self.in_maintenance: Callable[[str], bool] = lambda pid: False  # set by the app (P1)
        self._sched_task: Optional["asyncio.Task[None]"] = None
        self._uploads_active = 0
        self._upload_cond: Optional[asyncio.Condition] = None  # made in the event loop
        self.archive.hide_emptied()
        self.projects.drop_lost_files()  # before adopt_jobs, which makes new files
        self.archive.adopt_jobs()  # jobs from before the archive existed
        # marker in the name on the printer → the latest job id, for the job image on the status tiles Only
        # the newest jobs in memory (finding 37). Older ones are looked up in the database when needed.
        self._by_marker: Dict[str, int] = {}
        for r in db.all("SELECT id, marker, remote_name FROM (SELECT * FROM jobs ORDER BY id DESC LIMIT ?) ORDER BY id",
                        (MARKER_CACHE,)):
            self._by_marker[name_marker(r["remote_name"], r["marker"])] = r["id"]
        self._fill_name_markers()
        # Markers the database has no job for (a print from another app, a deleted job): asked once, not on every
        # tile (performance review 2026-12-09, M2). A new job takes its marker out again (_remember_marker).
        self._no_marker: Dict[str, None] = {}
        # The image address per job, until the next write to the database (the tiles ask for it every update).
        self._thumb_urls: PerWrite[Dict[int, Optional[str]]] = PerWrite(db, dict)
        # The jobs on their way to start, per printer: one read for every tile (performance review, N+1).
        self._active: PerWrite[Dict[str, Dict[str, Any]]] = PerWrite(db, lambda: {
            r["printer_id"]: self._decode(r) for r in db.all(
                f"SELECT * FROM jobs WHERE state IN ({','.join('?' * len(ACTIVE_START))})", ACTIVE_START)})

    def _fill_name_markers(self) -> None:
        """Jobs from before migration 50 get their marker column, once, in batches (performance review M2). About
        7 s for 300 000 jobs on a Mac, so the start says it is doing it (code review 2026-12-09, N1)."""
        left = self.db.one("SELECT COUNT(*) AS n FROM jobs WHERE name_marker IS NULL")["n"]
        if not left:
            return
        log.info("Filling in the picture markers of %s older jobs, once (migration 50); this can take a while", left)
        started = time.monotonic()
        while True:
            rows = self.db.all("SELECT id, marker, remote_name FROM jobs WHERE name_marker IS NULL LIMIT 5000")
            if not rows:
                log.info("Picture markers filled in for %s jobs in %.1f s", left, time.monotonic() - started)
                return
            with self.db.transaction():
                self.db.executemany("UPDATE jobs SET name_marker = ? WHERE id = ?",
                                    [(name_marker(r["remote_name"], r["marker"]), r["id"]) for r in rows])

    def _remember_marker(self, job_id: int, remote_name: str, job_key: str) -> None:
        """A new job row: its marker in the column, in the newest markers, and no longer a known miss."""
        mk = name_marker(remote_name, job_key)
        self.db.execute("UPDATE jobs SET name_marker = ? WHERE id = ?", (mk, job_id))
        self._by_marker[mk] = job_id
        if len(self._by_marker) > MARKER_CACHE:  # oldest out (dict keeps the insertion order)
            self._by_marker.pop(next(iter(self._by_marker)))
        self._no_marker.pop(mk, None)

    # --- livssyklus ---------------------------------------------------------
    async def start(self) -> None:
        # After a restart: a request that was in progress has an unknown outcome.
        for row in self.db.all("SELECT id FROM jobs WHERE state = ?", (START_REQUESTED,)):
            self._set_state(row["id"], START_UNCERTAIN, "system", Msg("job.ev.restart_during_start"))
        for row in self.db.all("SELECT id FROM jobs WHERE state = ?", (UPLOADING,)):
            self._set_state(row["id"], UPLOAD_FAILED, "system", Msg("job.ev.restart_during_upload"))
        # Jobs in the start queue: the name the printer showed when they were queued. Without it, a print
        # made from the printer's screen while the app was down went unseen, and the queued job started on a
        # plate with a finished part (review 2026-12-07).
        for row in self.db.all("SELECT id, queued_name FROM jobs WHERE queued_at IS NOT NULL AND queued_name IS NOT NULL"):
            self._queued_name[row["id"]] = row["queued_name"]
        # Multi-start jobs whose transfer met a model change and that the app went down before (review N3): their
        # last event says so; they are transferred in the first round, as before the restart
        for row in self.db.all(
                "SELECT j.id, j.created_by FROM jobs j JOIN operations o ON o.id = j.operation_id "
                "WHERE j.state = ? AND j.queued_at IS NULL AND o.cancelled_at IS NULL AND (SELECT detail FROM job_events e "
                "WHERE e.job_id = j.id ORDER BY e.id DESC LIMIT 1) LIKE ?", (VALIDATED, '%"job.block.model_changing"%')):
            self._transfer_later[row["id"]] = row["created_by"] or "system"
        now = self.manager.clock()
        for row in self.db.all("SELECT * FROM jobs WHERE state IN (?, ?)", (START_ACKED, START_UNCERTAIN)):
            pid = row["printer_id"]
            seen = self.manager.snapshot(pid).updates if pid in self.manager.configs else 0
            # After a restart we do not know what the printer showed before. FINISHED with the same name can
            # be the previous copy of the same file, so only an active print counts as an observed start
            # (review 2026-11-25, finding 4).
            self._watch[row["id"]] = _Watch(since_mono=now, since_updates=seen, name_before=True)
        # Jobs that were observed started recently are monitored for the rest of the window.
        wall_now = datetime.now(timezone.utc)
        for row in self.db.all("SELECT * FROM jobs WHERE state = ? AND note IS NULL", (START_OBSERVED,)):
            try:
                age = (wall_now - datetime.fromisoformat(row["updated_at"])).total_seconds()
            except ValueError:
                continue
            if 0 <= age < self.cfg.watch_after_start_s:
                # Codes from before the start are not stored; after a restart, what the printer reports now
                # counts as "from before".
                self._after[row["id"]] = _After(now + self.cfg.watch_after_start_s - age, row["printer_id"], row["marker"],
                                                self._code_set(row["printer_id"]))
        # Started jobs without a known outcome are followed further (at most three days old).
        for row in self.db.all("SELECT id, printer_id, marker, remote_name, updated_at FROM jobs "
                               "WHERE state = ? AND outcome IS NULL", (START_OBSERVED,)):
            try:
                age = (wall_now - datetime.fromisoformat(row["updated_at"])).total_seconds()
            except ValueError:
                continue
            if age < 3 * 86400:
                self._follow[row["id"]] = _Follow(row["printer_id"], name_marker(row["remote_name"], row["marker"]))
            else:
                # Older than three days: the outcome was never seen. Close as unknown instead of "in progress"
                # forever (review 2026-11-25, finding 17).
                self._end_unknown(row["id"])
        self._reconciler = asyncio.ensure_future(self._reconcile_loop())
        self._sched_task = asyncio.ensure_future(self._schedule_loop())

    async def stop(self) -> None:
        tasks = list(self._tasks) + [t for t in (self._reconciler, self._sched_task) if t]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks, self._reconciler, self._sched_task = [], None, None

    def _rack_of(self, pid: str) -> Optional[str]:
        cfg = self.manager.configs.get(pid)
        return cfg.rack_id if cfg else None

    def _lock(self, pid: str) -> asyncio.Lock:
        return self._locks.setdefault(pid, asyncio.Lock())

    def printer_lock(self, pid: str) -> asyncio.Lock:
        """The lock every start on the printer takes (``request_start``); the model correction takes it too."""
        return self._lock(pid)

    # --- lesing -------------------------------------------------------------
    def get(self, job_id: int) -> Optional[Dict[str, Any]]:
        r = self.db.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
        return self._decode(r) if r else None

    def list(self, limit: int = 50) -> List[Dict[str, Any]]:
        return [self._decode(r) for r in self.db.all("SELECT * FROM jobs ORDER BY id DESC LIMIT ?", (limit,))]

    # --- the job list: in progress, finished, hidden (clean-up; the jobs are kept) ----------------------
    # Finished: the outcome is known, or the job is discarded or rejected. Not started and failed transfer can
    # be started again and belong to "in progress".
    ENDED_SQL = "(outcome IS NOT NULL OR state IN ('CANCELLED', 'REJECTED'))"
    HIDE_AFTER_DAYS = 7

    def browse(self, tab: str = "active", *, printer: str = "", outcome: str = "", q: str = "",
               limit: int = 50, offset: int = 0) -> List[Dict[str, Any]]:
        where, params = self._tab_where(tab)
        if printer:
            where += " AND printer_id = ?"
            params.append(printer)
        if outcome in ("FINISHED", "FAILED", "CANCELLED", "UNKNOWN"):
            where += " AND outcome = ?"
            params.append(outcome)
        elif outcome in ("DISCARDED", "REJECTED"):
            where += " AND outcome IS NULL AND state = ?"
            params.append("CANCELLED" if outcome == "DISCARDED" else "REJECTED")
        if q:
            where += " AND original_name LIKE ? ESCAPE '\\'"
            params.append("%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        rows = self.db.all(f"SELECT * FROM jobs WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?",  # noqa: S608
                           (*params, limit, offset))
        return [self._decode(r) for r in rows]

    def tab_counts(self) -> Dict[str, int]:
        out = {}
        for tab in ("active", "finished", "hidden"):
            where, params = self._tab_where(tab)
            out[tab] = self.db.one(f"SELECT COUNT(*) AS n FROM jobs WHERE {where}", params)["n"]  # noqa: S608
        return out

    def _tab_where(self, tab: str):
        if tab == "hidden":
            return "hidden_at IS NOT NULL", []
        if tab == "finished":
            return f"hidden_at IS NULL AND {self.ENDED_SQL}", []
        return f"hidden_at IS NULL AND NOT {self.ENDED_SQL}", []

    def hide(self, ids: List[int], user: str) -> int:
        """Hide finished jobs. Running jobs are never hidden."""
        n = 0
        for jid in ids:
            cur = self.db.execute(f"UPDATE jobs SET hidden_at = ?, hidden_by = ? WHERE id = ? AND hidden_at IS NULL "
                                  f"AND {self.ENDED_SQL}", (now_iso(), user, jid))  # noqa: S608
            n += cur.rowcount
        if n:
            self._audit(user, "jobs_hidden", str(n), None)
        return n

    def unhide(self, ids: List[int], user: str) -> int:
        n = sum(self.db.execute("UPDATE jobs SET hidden_at = NULL, hidden_by = NULL WHERE id = ? AND hidden_at IS NOT NULL",
                                (jid,)).rowcount for jid in ids)
        if n:
            self._audit(user, "jobs_unhidden", str(n), None)
        return n

    def hide_older(self, days: float, user: str) -> int:
        """Hide finished jobs that ended more than ``days`` days ago (also automatically every night)."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        cur = self.db.execute(f"UPDATE jobs SET hidden_at = ?, hidden_by = ? WHERE hidden_at IS NULL AND {self.ENDED_SQL} "
                              "AND COALESCE(ended_at, updated_at) < ?", (now_iso(), user, cutoff))  # noqa: S608
        if cur.rowcount:
            self._audit(user, "jobs_hidden", str(cur.rowcount), f"older than {days:g} days")
        return cur.rowcount

    def delete_hidden(self, days: float, user: str) -> int:
        """Delete hidden jobs (with events) that were hidden more than ``days`` days ago. Administrator only.

        The files stay in the archive and Statistics keeps its counts (its own ``prints`` table), but the log loses
        those jobs' events (it reads ``job_events``).
        """
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        rows = self.db.all("SELECT id FROM jobs WHERE hidden_at IS NOT NULL AND hidden_at <= ?", (cutoff,))
        for r in rows:
            self.db.execute("DELETE FROM job_events WHERE job_id = ?", (r["id"],))
            self.db.execute("DELETE FROM jobs WHERE id = ?", (r["id"],))
        if rows:
            self._audit(user, "jobs_deleted", str(len(rows)), f"hidden more than {days:g} days ago")
        return len(rows)

    def events(self, job_id: int) -> List[Dict[str, Any]]:
        rows = [dict(r) for r in self.db.all("SELECT * FROM job_events WHERE job_id = ? ORDER BY id", (job_id,))]
        job = self.db.one("SELECT printer_id FROM jobs WHERE id = ?", (job_id,))
        for r in rows:
            if job is not None and r.get("detail") and '"job.note.' in r["detail"]:
                m = with_why(r["detail"], job["printer_id"])
                r["detail"] = m.to_json() if isinstance(m, Msg) else r["detail"]
        return rows

    # --- image of the job ---------------------------------------------------------
    def thumbnail_path(self, job: Dict[str, Any]) -> Optional[Path]:
        if job.get("file_id"):
            f = self.archive.get(job["file_id"])
            if f and f.get("thumb_path") and Path(f["thumb_path"]).exists():
                return Path(f["thumb_path"])
        p = self.cfg.files_dir / f"{job['job_key']}.png"
        return p if p.exists() else None

    def thumbnail_url(self, job: Dict[str, Any]) -> Optional[str]:
        return f"/jobs/{job['id']}/thumb.png" if self.thumbnail_path(job) else None

    def thumbnail_url_for(self, pid: str, job_name: str) -> Optional[str]:
        """The image for the job the printer reports, if it was sent from the app (the marker is in the name).
        """
        m = MARKER_RE.search(job_name or "")
        if not m:
            return None
        mk = m.group(0)
        job_id = self._by_marker.get(mk)
        if job_id is None:
            if mk in self._no_marker:
                return None
            # Exact match on an indexed column (migration 50), not LIKE '%pf…%' over every job (review M2).
            r = self.db.one("SELECT id FROM jobs WHERE name_marker = ? ORDER BY id DESC LIMIT 1", (mk,))
            if r is None:
                self._no_marker[mk] = None
                if len(self._no_marker) > MARKER_CACHE:
                    self._no_marker.pop(next(iter(self._no_marker)))
                return None
            job_id = int(r["id"])
        urls = self._thumb_urls.get()
        if job_id not in urls:
            job = self.get(job_id)
            urls[job_id] = f"/jobs/{job_id}/thumb.png" if job is not None and self.thumbnail_path(job) else None
        return urls[job_id]

    def active_start(self, pid: str) -> Optional[Dict[str, Any]]:
        """The printer's job on its way to start (at most one). Read for every printer at once, until the next write
        to the database, since every tile asks (performance review 2026-12-09)."""
        d = self._active.get().get(pid)
        return dict(d) if d is not None else None

    @staticmethod
    def _decode(r: Any) -> Dict[str, Any]:
        d = dict(r)
        # "marker" is the marker in the name on the printer (what the status shows). The unique key in the
        # database is "job_key". For jobs from before the archive they are equal; new jobs share the name when
        # the file is the same.
        d["job_key"] = d["marker"]
        d["marker"] = name_marker(d["remote_name"], d["marker"])
        d["profile"] = json.loads(d["profile"])
        d["verdict_reasons"] = [Msg.parse(r) if isinstance(r, str) else r for r in json.loads(d["verdict_reasons"])]
        d["detail"] = Msg.parse(d.get("detail"))
        d["remote"] = json.loads(d["remote"]) if d.get("remote") else None
        d["note"] = with_why(Msg.parse(d.get("note")), d["printer_id"])
        d["slots"] = json.loads(d["slots"]) if d.get("slots") else None  # flerfilament: lagret kobling
        return d

    def _set_note(self, job_id: int, note: Msg) -> Optional[int]:
        """A note on the job (shown on the job page) and as an event in the history. Does not change the state.
        Returns the event's id.
        """
        job = self.get(job_id)
        if job is None:
            return None
        self.db.execute("UPDATE jobs SET note = ?, updated_at = ? WHERE id = ?", (note.to_json(), now_iso(), job_id))
        cur = self.db.execute("INSERT INTO job_events (job_id, at, state, actor, detail) VALUES (?,?,?,?,?)",
                              (job_id, now_iso(), job["state"], "system", note.to_json()))
        self._audit("system", "job_note", str(job_id), note.key)
        return getattr(cur, "lastrowid", None)

    # --- the printer's reason (docs/design/start-failure-reason.md) ----------------------------
    def _reason_now(self, pid: str, before: FrozenSet[str]) -> Tuple[List[str], List[str], str]:
        """The printer's codes now, split into new and from before the start, and the printer's own message
        (PrusaLink's text, or the message on the first new code).
        """
        errs = errors_list(self.manager.snapshot(pid).get("errors")) if pid in self.manager.configs else []
        codes = [e.code for e in errs if e.code != PRUSALINK_CODE]
        message = next((e.message for e in errs if e.message and (e.code == PRUSALINK_CODE or e.code not in before)),
                       "") or ""
        return [c for c in codes if c not in before], [c for c in codes if c in before], message

    def _set_reason(self, job_id: int, key: str, pid: str, before: FrozenSet[str], **extra: Any) -> None:
        """A reason note with the codes now, then more codes are collected for ``reason_window_s``."""
        new, earlier, message = self._reason_now(pid, before)
        eid = self._set_note(job_id, Msg(key, **extra, codes=" ".join(new), earlier=" ".join(earlier),
                                         message=message))
        if self.cfg.reason_window_s > 0:
            self._reasons[job_id] = _Reason(self.manager.clock() + self.cfg.reason_window_s, pid, before, eid)

    def _grow_reason(self, job_id: int) -> None:
        r = self._reasons.get(job_id)
        if r is None:
            return
        if self.manager.clock() > r.until_mono or r.pid not in self.manager.configs:
            self._reasons.pop(job_id, None)
            return
        if self.manager.snapshot(r.pid).connection != Connection.CONNECTED \
                or self.manager.freshness(r.pid) != Freshness.FRESH:
            return
        row = self.db.one("SELECT note FROM jobs WHERE id = ?", (job_id,))
        note = Msg.parse(row["note"]) if row else None
        if not isinstance(note, Msg) or note.key not in REASON_NOTES:
            self._reasons.pop(job_id, None)
            return
        new, earlier, message = self._reason_now(r.pid, r.before)
        p = dict(note.params)
        codes = str(p.get("codes") or "").split()
        codes += [c for c in new if c not in codes]
        old = str(p.get("earlier") or "").split()
        old += [c for c in earlier if c not in old and c not in codes]
        changed = {"codes": " ".join(codes), "earlier": " ".join(old), "message": p.get("message") or message}
        if all(p.get(k, "") == v for k, v in changed.items()):
            return
        p.update(changed)
        text = Msg(note.key, **p).to_json()
        self.db.execute("UPDATE jobs SET note = ? WHERE id = ?", (text, job_id))
        if r.event_id is not None:
            self.db.execute("UPDATE job_events SET detail = ? WHERE id = ?", (text, r.event_id))

    def why(self, job: Dict[str, Any]) -> Optional[Msg]:
        """The printer's reason for a job that did not start or stopped (None = no such job)."""
        if job["state"] == START_REJECTED:
            d = job.get("detail")
            if isinstance(d, Msg) and d.key == "start.err.rejected_reason":
                text = str(d.params.get("reason") or "").strip().rstrip(".")
                return Msg("reason.text", text=text) if text and text != "-" else Msg("reason.none")
            if isinstance(d, Msg) and d.key != "start.err.rejected":
                return d
            return Msg("reason.none")
        note = job.get("note")
        if isinstance(note, Msg) and note.key in REASON_NOTES:
            return reason_why(note, job["printer_id"])
        return None

    def _event(self, job_id: int, detail: Msg) -> None:
        job = self.get(job_id)
        if job is not None:
            self.db.execute("INSERT INTO job_events (job_id, at, state, actor, detail) VALUES (?,?,?,?,?)",
                            (job_id, now_iso(), job["state"], "system", detail.to_json()))

    def _error_codes(self, pid: str) -> str:
        snap = self.manager.snapshot(pid)
        return " ".join(e.code for e in errors_list(snap.get("errors")))

    def _code_set(self, pid: str) -> FrozenSet[str]:
        return frozenset(self._error_codes(pid).split()) if pid in self.manager.configs else frozenset()

    def _observed(self, job_id: int) -> None:
        """Start observed: monitor the job in the window afterwards, and follow it until the outcome is known.
        """
        job = self.get(job_id)
        before = self._before.pop(job_id, None)
        if before is None:  # started outside the app's request (for example reconciled manually)
            before = self._code_set(job["printer_id"]) if job is not None else frozenset()
        if job is not None:
            st = self.manager.snapshot(job["printer_id"]).get("state") if job["printer_id"] in self.manager.configs else None
            first = getattr(st.value, "value", st.value) if st is not None and st.known else PrintState.PREPARING.value
            self._follow[job_id] = _Follow(job["printer_id"], job["marker"], last_state=first, before=before)
        if job is not None and self.cfg.watch_after_start_s > 0:
            self._after[job_id] = _After(self.manager.clock() + self.cfg.watch_after_start_s,
                                         job["printer_id"], job["marker"], before)

    def _set_state(self, job_id: int, state: str, actor: Optional[str], detail: Optional[Msg] = None,
                   *, expect: Optional[tuple] = None, **cols: Any) -> bool:
        detail = detail.to_json() if isinstance(detail, Msg) else detail
        sets = ["state = ?", "detail = ?", "updated_at = ?"] + [f"{k} = ?" for k in cols]
        params: List[Any] = [state, detail, now_iso(), *cols.values()]
        sql = f"UPDATE jobs SET {', '.join(sets)} WHERE id = ?"
        params.append(job_id)
        if expect:
            sql += f" AND state IN ({','.join('?' * len(expect))})"
            params.extend(expect)
        changed = self.db.execute(sql, params).rowcount == 1
        if changed:
            self.db.execute("INSERT INTO job_events (job_id, at, state, actor, detail) VALUES (?,?,?,?,?)",
                            (job_id, now_iso(), state, actor, detail))
            if state in ACTIVITY_STATES:
                self._activity(job_id, *ACTIVITY_STATES[state])
        return changed

    def _activity(self, job_id: int, key: str, level: str, **extra: Any) -> None:
        """A message about a job to the browsers (app/domain/activity.py)."""
        job = self.get(job_id)
        if job is None:
            return
        from app.domain.activity import short_name
        self.activity.add(key, Msg(key, printer=job["printer_name"], file=short_name(job["original_name"]), **extra),
                          level=level, printer=job["printer_id"], request_id=job.get("request_id"), job_id=job_id)

    def _wait(self, job_id: int, reason: Msg) -> None:
        """Why a job in the start queue is waiting. A new reason (not just a new countdown) gives a message.
        """
        old = self._queue_wait.get(job_id)
        self._queue_wait[job_id] = reason
        if old is None or old.key != reason.key:
            self._activity(job_id, "activity.waiting", "info", reason=reason.to_json())

    # --- creation and validation -------------------------------------------
    def _printer(self, pid: str):
        cfg = self.manager.configs.get(pid)
        if cfg is None:
            raise JobError(Msg("job.err.printer_missing"))
        return cfg

    def _writable(self, pid: str):
        """The printer exists and accepts files and commands (not read-only)."""
        cfg = self._printer(pid)
        if cfg.read_only:
            raise JobError(Msg("job.block.read_only"))
        return cfg

    def _verdict(self, pid: str, profile: FileProfile) -> Verdict:
        """All materials are approved (2026-11-23). The material is checked against what the printer has loaded.
        """
        cfg = self._printer(pid)
        snap = self.manager.snapshot(pid)
        nozzle = snap.get("nozzle_diameter")
        by_side = None
        if cfg.model in slots_mod.SIDED_MODELS and profile.format == "bambu_3mf":
            if slots_mod.sided(profile.to_dict()):
                # Two extruders: each side the file uses against the same side of the printer
                noz, inv = snap.get("nozzles"), snap.get("nozzle_inventory")
                by_side = extruders.check_sides(profile.filaments, noz.value if noz.known else None,
                                                inv.value if inv.known else None)
            else:
                # The file does not say which extruder prints what (sliced for one nozzle, or read before
                # 2026-12-11): the spool and nozzle cannot be chosen. Not overridable.
                by_side = ([], [Msg("file.chk.no_sides")])
        v = check(profile, vendor=cfg.vendor, model=cfg.model,
                  printer_nozzle=nozzle.value if nozzle.known else None, by_side=by_side)
        no_ams = self._no_ams(pid, profile.to_dict())
        if no_ams is not None:
            return Verdict(MISMATCH, [*(r for r in v.reasons), no_ams])
        return v

    def create(self, pid: str, upload_path: Path, original_name: str, material: Optional[str], user: str) -> int:
        """Make a job from a received file. The file is put in the archive (the same content is stored once).
        """
        self._writable(pid)
        try:
            file_id = self.archive.add(upload_path, original_name, user)
        except ArchiveError as exc:
            raise JobError(*exc.messages) from exc
        return self.create_from_file(pid, file_id, user)

    def fit(self, pid: str, f: Dict[str, Any]) -> Verdict:
        """Does the archive file fit the printer (model and nozzle)? The material is checked at the start."""
        if f.get("profile_error"):
            return Verdict("UNKNOWN", [f["profile_error"]])
        return self._verdict(pid, self.archive.profile_of(f))

    def _no_ams(self, pid: str, profile: Dict[str, Any]) -> Optional[Msg]:
        """Multi-filament: the file uses several filaments, but the printer has no AMS."""
        cfg = self.manager.configs.get(pid)
        if cfg is None or not slots_mod.is_multi(profile) or not slots_mod.multi_supported(cfg.vendor, cfg.model):
            return None
        snap = self.manager.snapshot(pid)
        au, tr = snap.get("ams_units"), snap.get("trays")
        if slots_mod.has_ams(au.value if au.known else None, (tr.value or ()) if tr.known else ()):
            return None
        return Msg("file.chk.no_ams", n=len(profile.get("filaments") or []))

    @staticmethod
    def fit_overridable(verdict: Verdict) -> bool:
        """Does the file not fit only because of the nozzle or material? Then "Send anyway" can override (K1).
        """
        keys = {m.key for m in verdict.reasons if hasattr(m, "key")}
        return verdict.status != OK and bool(keys) and keys <= OVERRIDABLE_FIT

    def create_from_file(self, pid: str, file_id: int, user: str, *, override_by: Optional[str] = None) -> int:
        """Make a job for one printer from an archive file. The name on the printer follows the content.

        ``override_by``: someone has pressed "Send anyway" after the warning. A wrong nozzle or material does
        not stop it then.
        """
        cfg = self._writable(pid)
        try:
            f = self.archive.require(file_id)
        except ArchiveError as exc:
            raise JobError(*exc.messages) from exc
        verdict = self.fit(pid, f)
        ext = extension(f["original_name"]) or extension(f["stored_path"])
        remote_name = f"{safe_stem(f['original_name'])}_pf{f['sha256'][:8]}{ext}"
        job_key = "pf" + secrets.token_hex(4)
        while self.db.one("SELECT 1 FROM jobs WHERE marker = ?", (job_key,)):
            job_key = "pf" + secrets.token_hex(4)
        material = ", ".join(f["profile"].get("materials") or [])
        state = VALIDATED if verdict.status == OK or (override_by and self.fit_overridable(verdict)) else REJECTED
        ts = now_iso()
        cur = self.db.execute(
            "INSERT INTO jobs (printer_id, printer_name, printer_model, original_name, stored_path, sha256, size, "
            "material, profile, verdict, verdict_reasons, marker, remote_name, state, detail, created_by, "
            "created_at, updated_at, file_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, cfg.name, cfg.model, f["original_name"], f["stored_path"], f["sha256"], f["size"], material,
             json.dumps(f["profile"]), verdict.status, json.dumps([m.to_json() for m in verdict.reasons]),
             job_key, remote_name, state, None, user, ts, ts, file_id),
        )
        job_id = int(cur.lastrowid)
        if override_by:
            self.db.execute("UPDATE jobs SET override_by = ? WHERE id = ?", (override_by, job_id))
        self._remember_marker(job_id, remote_name, job_key)
        self.db.execute("INSERT INTO job_events (job_id, at, state, actor, detail) VALUES (?,?,?,?,?)",
                        (job_id, ts, state, user, (verdict.reasons[0] if verdict.reasons else Msg("job.ev.profile_ok")).to_json()))
        self._audit(user, "job_created", str(job_id), f"{pid} {verdict.status}")
        return job_id

    def print_again(self, job_id: int, user: str) -> int:
        """R6: a new job with the same archive file and printer. Goes through the ordinary check and start
        (plate, material).
        """
        job = self._require(job_id)
        if not (job.get("outcome") or job["state"] in (CANCELLED, REJECTED)):
            raise JobError(Msg("job.err.again_not_ended"))
        if not job.get("file_id"):
            raise JobError(Msg("job.err.again_no_file"))
        new_id = self.create_from_file(job["printer_id"], int(job["file_id"]), user)
        self._audit(user, "job_print_again", str(new_id), f"from {job_id}")
        return new_id

    # --- transfer ----------------------------------------------------------
    def begin_transfer(self, job_id: int, user: str) -> None:
        """Start the transfer in the background. Fails fast if the job cannot be transferred now."""
        job = self._require(job_id)
        if job["state"] not in TRANSFERABLE:
            raise JobError(Msg("job.err.not_transferable"))
        self._writable(job["printer_id"])
        if job["printer_id"] in self.changing:  # app/domain/model_fix.py: the new connection is on its way
            raise JobError(Msg("job.block.model_changing"))
        snap = self.manager.snapshot(job["printer_id"])
        if snap.connection != Connection.CONNECTED:
            raise JobError(Msg("job.block.not_connected"))
        if not self._set_state(job_id, UPLOADING, user, Msg("job.ev.uploading"), expect=TRANSFERABLE):
            raise JobError(Msg("job.err.already_uploading"))
        task = asyncio.ensure_future(self._transfer(job_id, user))
        self._tasks.append(task)
        task.add_done_callback(self._task_done)  # finished transfers do not stay in the list (finding 61)

    @contextlib.asynccontextmanager
    async def _upload_slot(self):
        """The limit is read from the start rules every time, so a changed limit works without a restart (R4).
        """
        if self._upload_cond is None:
            self._upload_cond = asyncio.Condition()
        async with self._upload_cond:
            await self._upload_cond.wait_for(lambda: self._uploads_active < max(1, self.scheduler.rules.max_uploads))
            self._uploads_active += 1
        try:
            yield
        finally:
            async with self._upload_cond:
                self._uploads_active -= 1
                self._upload_cond.notify_all()

    async def _transfer(self, job_id: int, user: str) -> None:
        job = self._require(job_id)
        adapter = self.manager.adapters.get(job["printer_id"])
        cfg = self.manager.configs.get(job["printer_id"])
        try:
            if adapter is None or cfg is None:
                raise UploadFailed(Msg("job.err.printer_missing"))
            if cfg.read_only:  # may have been changed after the transfer was ordered
                raise UploadFailed(Msg("job.block.read_only"))
            async with self._upload_slot():  # at most N transfers at the same time (start rules, read every time)
                remote = await adapter.upload(job["stored_path"], job["remote_name"])
        except asyncio.CancelledError:
            self._set_state(job_id, UPLOAD_FAILED, "system", Msg("job.ev.upload_cancelled"), expect=(UPLOADING,))
            raise
        except AdapterError as exc:
            self._set_state(job_id, UPLOAD_FAILED, user, _msg(exc, Msg("job.ev.upload_failed")), expect=(UPLOADING,))
            return
        except Exception as exc:  # never let a background task die silently
            log.error("Job %s: unexpected error during transfer (%s)", job_id, type(exc).__name__)
            self._set_state(job_id, UPLOAD_FAILED, user, Msg("job.ev.upload_unexpected"), expect=(UPLOADING,))
            return
        if remote.size != job["size"]:
            self._set_state(job_id, UPLOAD_FAILED, user, Msg("upload.err.size_mismatch"), expect=(UPLOADING,))
            return
        ev = "job.ev.already_on_printer" if remote.existed else "job.ev.uploaded"
        self._set_state(job_id, UPLOADED, user, Msg(ev, storage=remote.storage, name=remote.name, size=remote.size),
                        expect=(UPLOADING,), remote=json.dumps(remote.__dict__))
        self._audit(user, "job_uploaded", str(job_id), remote.name)

    # --- start ---------------------------------------------------------------
    def availability_blockers(self, pid: str, own_job: Optional[int] = None, *, ignore_errors: bool = False) -> List[Msg]:
        """Why the printer is not idle and connected now (empty list = idle). Applies to the printer, not the
        file.

        ``ignore_errors``: "Send anyway" after the warning (K1). Error codes on the printer do not stop the
        start.
        """
        cfg = self.manager.configs.get(pid)
        if cfg is None:
            return [Msg("job.err.printer_missing")]
        out: List[Msg] = []
        snap = self.manager.snapshot(pid)
        if snap.connection != Connection.CONNECTED:
            out.append(Msg("job.block.not_connected"))
        elif self.manager.freshness(pid) != Freshness.FRESH:
            out.append(Msg("job.block.stale"))
        state = snap.get("state")
        if not state.known:
            out.append(Msg("job.block.state_unknown"))
        elif state.value not in IDLE_STATES[cfg.vendor]:
            out.append(Msg("job.block.not_idle", state=Msg(f"state.{PrintState(state.value).value}").to_json()))
        tool = snap.get("tool_mounted")
        if tool.known and tool.value:  # a laser or cutter: never overridden (operator 2026-12-22)
            out.append(Msg("job.block.tool_mounted"))
        blocking = [e for e in errors_list(snap.get("errors")) if e.severity == "error"]
        if cfg.vendor == "bambu" and state.known and state.value in (PrintState.FAILED, PrintState.FINISHED):
            # P2S keeps "The task was canceled." after a cancel, also after an acknowledgement on the screen
            # (observed 2026-11-24). It is a leftover, not an error, and does not block a new start (operator
            # 2026-11-24).
            blocking = [e for e in blocking if not e.code.endswith(LEFTOVER_CANCEL_CODE)]
        if blocking and not ignore_errors:
            out.append(Msg("job.block.errors"))
        active = self.active_start(pid)
        if active is not None and active["id"] != own_job:
            out.append(Msg("job.block.active_start", job=active["id"]))
        return out

    def start_blockers(self, job: Dict[str, Any]) -> List[Msg]:
        """Why the job cannot be started now (empty list = can be started). Used in the UI and at the start.
        """
        out: List[Msg] = []
        pid = job["printer_id"]
        override = bool(job.get("override_by"))
        if job["state"] not in STARTABLE:
            out.append(Msg("job.block.not_uploaded"))
        if job["verdict"] != OK and not override:
            out.append(Msg("job.block.profile"))
        cfg = self.manager.configs.get(pid)
        if cfg is None:
            return out + [Msg("job.err.printer_missing")]
        if cfg.read_only:
            out.append(Msg("job.block.read_only"))
        if self.in_maintenance(pid):
            out.append(Msg("job.block.maintenance"))
        plan = self.feeder_plan(job)
        if plan.blocker is not None and (not override or plan.hard):
            out.append(plan.blocker)
        elif not plan.feeder and not (override and cfg.feeder):
            out.append(Msg("job.block.feeder"))
        out.extend(self.availability_blockers(pid, own_job=job["id"], ignore_errors=override))
        if job["verdict"] == OK or override:
            v = self._verdict(pid, FileProfile.from_dict(job["profile"]))
            if v.status != OK and not (override and self.fit_overridable(v)):
                out.extend(v.reasons)
        return out

    # --- feeder and material -----------------------------------------------------------
    def feeder_plan(self, job: Dict[str, Any]) -> "FeederPlan":
        """Which feeder the start is to use, and whether the material in the file is loaded.

        - The printer reports the type in the slots (P2S, H2S, H2C, AMS): choose a slot with the same material
          as the file.
          The feeder set on the printer is preferred, then the active feeder, AMS slots in order and the
          external spool.
        - No slot has the material, but the printer knows what is loaded: the start is blocked with an
          explanation.
        - The printer does not know what is loaded in the feeder set on the printer (P1S with the external
          spool, Prusa):
          that feeder is used, and the operator confirms the material together with the plate.
        """
        cfg = self.manager.configs.get(job["printer_id"])
        if cfg is None:
            return FeederPlan(None, False, None, None)
        if cfg.vendor != "bambu":
            return FeederPlan(cfg.feeder, False, None, None)
        if slots_mod.slot_mode(job["profile"], cfg.vendor, cfg.model):
            return self._slot_plan(job, cfg)
        mats = {m.strip().upper() for m in (job["profile"].get("materials") or []) if m}
        if job.get("material_override"):  # the print dialog: matched against the chosen material (docs/features/queue-and-start.md)
            mats = {str(job["material_override"]).strip().upper()}
        snap = self.manager.snapshot(job["printer_id"])
        trays = snap.get("trays")
        known: Dict[str, str] = {}
        if trays.known:
            for t in trays.value or ():
                src, typ = t.get("source"), t.get("type")
                if src and typ and startable_feeder(src):
                    known[src] = str(typ).upper()
        if not mats or not known:
            return FeederPlan(cfg.feeder, False, None, None)
        matching = [src for src, typ in known.items() if typ in mats]
        if matching:
            active = snap.get("filament")
            active_src = active.value.get("source") if active.known and active.value else None
            order = [cfg.feeder, active_src] + sorted((s for s in matching if s.startswith("ams:")),
                                                      key=lambda s: int(s[4:])) + ["external"]
            chosen = next(s for s in order if s in matching)
            # Untested model: the slot choice is used, but the material does not count as confirmed by the
            # printer.
            confirmed = None if assumed_model(cfg.model) else known[chosen]
            return FeederPlan(chosen, chosen != cfg.feeder, confirmed, None)
        if cfg.feeder not in known:
            return FeederPlan(cfg.feeder, False, None, None)  # the content of the set feeder is unknown
        loaded = ", ".join(sorted(set(known.values())))
        return FeederPlan(None, False, None, Msg("job.block.material", file=", ".join(sorted(mats)), loaded=loaded))

    def _slot_plan(self, job: Dict[str, Any], cfg: Any) -> "FeederPlan":
        """Multi-filament (docs/features/multi-filament.md): each filament in the file gets a slot. A stored
        mapping (chosen when sending) is used as it is, but is stopped if the printer now reports something
        else in the slots. Otherwise it is chosen automatically. The blocks here cannot be overridden with
        "Send anyway": without a slot for each filament the start cannot be sent.
        """
        snap = self.manager.snapshot(job["printer_id"])
        tr = snap.get("trays")
        trays = list(tr.value or ()) if tr.known else []
        stored = job.get("slots")
        if isinstance(stored, str):
            stored = json.loads(stored)
        if stored:
            rows = [slots_mod.SlotRow.from_json(r) for r in stored]
            moved = slots_mod.changed(rows, trays)
            if moved:
                return FeederPlan(rows[0].source, True, None, Msg("job.block.slots_changed", slots=", ".join(
                    f"{r.filament}" for r in moved)), slots=tuple(rows), hard=True)
        else:
            active = snap.get("filament")
            active_src = active.value.get("source") if active.known and active.value else None
            rows = slots_mod.plan(job["profile"].get("filaments") or [], trays, prefer=[cfg.feeder, active_src])
        miss = slots_mod.missing(rows)
        sides = slots_mod.wrong_side(rows, trays) if miss else []
        if sides:  # two extruders: the material is loaded, but only on the other side
            return FeederPlan(None, True, None, sides[0] if len(sides) == 1 else Msg(
                "job.block.wrong_sides", list=slots_mod.join(sides).to_json()), slots=tuple(rows), hard=True)
        if miss:
            return FeederPlan(None, True, None, Msg("job.block.slots_missing", materials=", ".join(
                f"{r.type}" for r in miss)), slots=tuple(rows), hard=True)
        return FeederPlan(rows[0].source, True, None, None, slots=tuple(rows), hard=True)

    async def request_start(self, job_id: int, user: str, *, plate_confirmed: bool) -> Dict[str, Any]:
        job = self._require(job_id)
        pid = job["printer_id"]
        async with self._lock(pid):
            job = self._require(job_id)  # read again under the lock
            if job["state"] in ACTIVE_START or job["state"] == START_OBSERVED:
                return job  # double click / repeated form: no new request
            if not plate_confirmed:
                raise JobError(Msg("job.err.plate"))
            blockers = self.start_blockers(job)
            if blockers:
                raise JobError(*blockers)
            plan = self.feeder_plan(job)
            cfg = self.manager.configs[pid]
            if job.get("override_by") and not plan.hard and (plan.blocker is not None or not plan.feeder):
                plan = FeederPlan(plan.feeder or cfg.feeder, plan.auto, None, None)  # "Send anyway" (K1)
            if plan.blocker is not None or not plan.feeder:
                raise JobError(plan.blocker or Msg("job.block.feeder"))
            adapter = self.manager.adapters[pid]
            remote = RemoteFile(**job["remote"])
            profile = FileProfile.from_dict(job["profile"])
            inv = self.manager.snapshot(pid).get("nozzle_inventory")
            spec = StartSpec(remote=remote, marker=job["marker"], plate_param=profile.plate_param,
                             gcode_md5=profile.gcode_md5, feeder=plan.feeder, slots=plan.slots or None,
                             timelapse=bool(job.get("timelapse")),
                             filaments=tuple(dict(f) for f in profile.filaments if f.get("side")),
                             nozzle_inventory=tuple(inv.value or ()) if inv.known else ())
            # Stored BEFORE sending. The unique index stops a new active start for the same printer.
            try:
                extra = {"slots": json.dumps([r.to_json() for r in plan.slots])} if plan.slots else {}
                ok = self._set_state(job_id, START_REQUESTED, user, Msg("job.ev.start_requested"),
                                     expect=STARTABLE, feeder=plan.feeder, **extra)
            except Exception as exc:  # sqlite3.IntegrityError from the partial index
                raise JobError(Msg("job.err.other_active")) from exc
            if not ok:
                return self._require(job_id)
            self._audit(user, "job_start_requested", str(job_id), pid)
            self.scheduler.record(pid)
            for row in plan.slots:  # flerfilament: hele koblingen i jobbloggen
                self._event(job_id, Msg("job.ev.slot", n=row.filament, material=row.type,
                                        feeder=feeder_msg(row.source).to_json()))
            if plan.auto and not plan.slots:
                self._event(job_id, Msg("job.ev.feeder_auto", feeder=feeder_msg(plan.feeder).to_json(),
                                        material=plan.material or "-"))
            snap0 = self.manager.snapshot(pid)
            name0 = snap0.get("job_name")
            self._watch[job_id] = _Watch(since_mono=self.manager.clock(), since_updates=snap0.updates,
                                         name_before=bool(name0.known and isinstance(name0.value, str)
                                                          and job["marker"] in name0.value))
            self._before[job_id] = self._code_set(pid)
            try:
                await asyncio.wait_for(adapter.start(spec), self.cfg.start_timeout_s)
            except StartRejected as exc:
                self._watch.pop(job_id, None)
                self._set_state(job_id, START_REJECTED, user, _msg(exc, Msg("start.err.rejected")))
            except asyncio.CancelledError:
                self._set_state(job_id, START_UNCERTAIN, "system", Msg("job.ev.start_interrupted"))
                raise
            except (StartUncertain, PrinterUnreachable, asyncio.TimeoutError) as exc:
                self._set_state(job_id, START_UNCERTAIN, user,
                                Msg("job.ev.start_uncertain", reason=_msg(exc, Msg("start.err.no_answer")).to_json()))
            except Exception as exc:
                log.error("Job %s: unexpected error at start (%s)", job_id, type(exc).__name__)
                self._set_state(job_id, START_UNCERTAIN, user, Msg("job.ev.start_unexpected"))
            else:
                self._set_state(job_id, START_ACKED, user,
                                Msg("job.ev.start_acked"),
                                expect=(START_REQUESTED,))
            self._check(job_id)  # the status may already show the start
            return self._require(job_id)

    # --- start queue and scheduler (milestone C, part 2) ------------------------------------------
    async def start_or_queue(self, job_id: int, user: str, *, plate_confirmed: bool) -> Dict[str, Any]:
        """The operator presses start. If the rules allow it now, the start is sent; otherwise the job is put in
        the start queue.
        """
        job = self._require(job_id)
        if job["state"] in ACTIVE_START or job["state"] == START_OBSERVED:
            return job
        if not plate_confirmed:
            raise JobError(Msg("job.err.plate"))
        if job["state"] in STARTABLE:
            blockers = self.start_blockers(job)
            if blockers:
                raise JobError(*blockers)
            ahead = [j for j in self.queued() if j["id"] != job_id]
            if not ahead and self.scheduler.check(job["printer_id"]) is None:
                return await self.request_start(job_id, user, plate_confirmed=True)
        self.queue(job_id, user)
        return self._require(job_id)

    def queue(self, job_id: int, user: str, *, force_by: Optional[str] = None) -> None:
        """Put the job in the start queue. The plate is confirmed by ``user``; the start is sent when the rules
        allow it. ``force_by``: who forced it past the start rules. Without it, a force left from an earlier attempt
        is cleared, so an ordinary attempt always follows the rules.
        """
        job = self._require(job_id)
        if job["state"] not in QUEUEABLE:
            raise JobError(Msg("job.err.not_queueable"))
        self._writable(job["printer_id"])
        if job.get("queued_at"):
            return
        # The plate can be confirmed only when the printer is idle and connected. A confirmation given while
        # it is printing or disconnected says nothing about the plate when the start is sent.
        busy = self.availability_blockers(job["printer_id"], own_job=job_id, ignore_errors=bool(job.get("override_by")))
        if busy:
            raise JobError(*busy)
        snap = self.manager.snapshot(job["printer_id"])
        self._queued_session[job_id] = snap.session
        name = snap.get("job_name")
        # Unknown is stored as NULL, a known empty name as "" (the printer showed no job name).
        self._queued_name[job_id] = (name.value or "") if name.known else None
        self.db.execute("UPDATE jobs SET queued_at = ?, queued_by = ?, queued_name = ?, force_by = ? WHERE id = ?",
                        (now_iso(), user, self._queued_name[job_id], force_by, job_id))
        self._event(job_id, Msg("job.ev.queued", user=user))
        self._audit(user, "job_queued", str(job_id), job["printer_id"])
        # A person starts it now: the transfer is tried at once, and earlier failures do not count.
        self._upload_retry.pop(job_id, None)
        if job["state"] == UPLOAD_FAILED:
            self._upload_retry[job_id] = (0, self.manager.clock())
        self._refresh_queue_view()

    def force_start(self, job_id: int, user: str) -> Dict[str, Any]:
        """The operator forces the start: past the start rules (confirmed in a dialog). The printer's state and its
        power circuit still apply.
        """
        job = self._require(job_id)
        if job["state"] not in QUEUEABLE:
            raise JobError(Msg("job.err.not_queueable"))
        if not job.get("queued_at"):
            self.queue(job_id, user)  # raises if the printer is not idle: then a forced start is not set (finding 44)
        self.db.execute("UPDATE jobs SET force_by = ? WHERE id = ?", (user, job_id))
        self._event(job_id, Msg("job.ev.forced", user=user))
        self._audit(user, "job_forced", str(job_id), job["printer_id"])
        return self._require(job_id)

    def unqueue(self, job_id: int, user: str, reason: Optional[Msg] = None) -> bool:
        # The reason is stored on the job, so the background queue sees it even if other events come
        # afterwards (finding 42). A forced start applies only while the job is in the queue (finding 44).
        changed = self.db.execute("UPDATE jobs SET queued_at = NULL, queued_by = NULL, force_by = NULL, unqueue_reason = ? "
                                  "WHERE id = ? AND queued_at IS NOT NULL",
                                  (reason.key if reason else "job.ev.unqueued", job_id)).rowcount == 1
        self._forget_queue_state(job_id)
        if changed:
            self._event(job_id, reason or Msg("job.ev.unqueued", user=user))
            self._audit(user, "job_unqueued", str(job_id), None)
        return changed

    def _forget_queue_state(self, jid: int, *, retry: bool = False) -> None:
        """Forget what the queue remembers about the job (waiting reason, session, job name, errors). ``retry``:
        also new transfer attempts.
        """
        self._queue_wait.pop(jid, None)
        self._queued_session.pop(jid, None)
        self._queued_name.pop(jid, None)
        self._tick_errors.pop(jid, None)
        if retry:
            self._upload_retry.pop(jid, None)

    def queued(self) -> List[Dict[str, Any]]:
        return [self._decode(r) for r in self.db.all(
            "SELECT * FROM jobs WHERE queued_at IS NOT NULL ORDER BY queued_at, id")]

    def queue_plan(self) -> Dict[int, Dict[str, Any]]:
        """For display: place in the queue, expected start (seconds from now, None = unknown) and why it is
        waiting.
        """
        q = self.queued()
        plan = self.scheduler.plan([(j["id"], j["printer_id"]) for j in q if j["state"] in STARTABLE],
                                   {j["id"]: b for j in q if (b := self.batch_of(j)) is not None})
        now = self.manager.clock()
        out: Dict[int, Dict[str, Any]] = {}
        for i, j in enumerate(q, start=1):
            w: Optional[Wait] = plan.get(j["id"])
            reason = self._queue_wait.get(j["id"])
            if j["state"] == UPLOADING or (j["state"] not in STARTABLE and reason is None):
                reason = Msg("sched.wait.transfer")  # a failed transfer says when it is tried again instead
            eta = None if w is None or w.at is None else max(0.0, w.at - now)
            out[j["id"]] = {"position": i, "total": len(q), "eta_s": eta,
                            "reason": reason or (w.reason if w else None), "circuit": w.circuit if w else None}
        return out

    async def _schedule_loop(self) -> None:
        while True:
            # The two halves fail apart: an error while handing out waiting sends must not stop the starts that
            # are already queued (review 2026-12-07). The traceback is logged, at most once a minute per kind.
            if not self.hold_for_update():
                for name, step in (("sends", self.requests.tick), ("starts", self.schedule_tick)):
                    try:
                        result = step()
                        if asyncio.iscoroutine(result):
                            await result
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        key = (name, type(exc).__name__)
                        now = time.monotonic()
                        if now - self._loop_errors.get(key, -1e9) >= 60:
                            self._loop_errors[key] = now
                            log.exception("The start scheduler failed in %s (%s)", name, type(exc).__name__)
            await asyncio.sleep(self.cfg.reconcile_interval_s)

    def _wrong_model(self, job: Dict[str, Any]) -> Optional[Msg]:
        """The file check's "sliced for another model", against the printer's model now, or None."""
        if job["printer_id"] not in self.manager.configs:
            return None
        v = self._verdict(job["printer_id"], FileProfile.from_dict(job["profile"]))
        return next((m for m in v.reasons if getattr(m, "key", None) == "file.chk.model"), None)

    def _transfers_after_change(self) -> None:
        """The multi-start transfers that met a model change (create_operation), once the change is done."""
        for jid, user in list(self._transfer_later.items()):
            job = self.get(jid)
            if job is None or job["state"] != VALIDATED or job.get("queued_at"):
                self._transfer_later.pop(jid, None)  # moved on by itself (a queued job is transferred by the queue)
            elif job["printer_id"] not in self.changing:
                self._transfer_later.pop(jid, None)
                wrong = self._wrong_model(job)
                if wrong is not None:  # the new model does not take this file: say so, copy nothing (review N1)
                    self._event(jid, wrong)
                    continue
                try:
                    self.begin_transfer(jid, user)
                except JobError as exc:
                    self._event(jid, exc.messages[0])

    async def schedule_tick(self) -> int:
        """Send the starts in the queue that the rules allow now. Returns the number sent.

        Each start is sent in its own task, so one printer that answers slowly does not stop the queue for the
        others (review 2026-11-25, finding 16). The starts decided in this round are counted in the start
        rules.
        """
        self._transfers_after_change()
        sent = 0
        decided: List[Tuple[float, str]] = []
        now = self.manager.clock()
        self._round = self.scheduler.round()  # the circuits, read once per round (quality review M1)
        for job in self.queued():
            # One job that fails must not stop the rest of the queue (ChatGPT review 2026-12-01, item 4).
            try:
                if self._tick_one(job, now, decided):
                    sent += 1
                self._tick_errors.pop(job["id"], None)  # went well: the next error is logged again
            except Exception as exc:  # noqa: BLE001
                # The whole error is logged once per job and error type, not every second (code review
                # 2026-12-01)
                kind = type(exc).__name__
                if self._tick_errors.get(job["id"]) != kind:
                    self._tick_errors[job["id"]] = kind
                    log.error("Start queue: job %s failed", job["id"], exc_info=True)
        self._refresh_queue_view()
        return sent

    def _tick_one(self, job: Dict[str, Any], now: float, decided: List[Tuple[float, str]]) -> bool:
        """One job in the start queue. True = start sent."""
        jid, pid = job["id"], job["printer_id"]
        if pid not in self.manager.configs:
            # The printer was deleted or switched off while the job was in the queue. Before this, the whole
            # queue stopped here.
            self.unqueue(jid, "system", Msg("job.ev.unqueued_printer_missing"))
            return False
        snap = self.manager.snapshot(pid)
        # The send applies until the printer starts something else (docs/features/queue-and-start.md, K3). A new job name means
        # that, also when the app did not see the print because the contact was gone. If the printer is busy,
        # the blocks below take the job out of the queue. A name that is not known yet (the first round after a
        # restart of the app, or a reconnect whose first status has no name) never replaces a known one: before,
        # it did, and the printer's unchanged name then looked new, so every queued job on a Bambu printer was
        # dropped after an update (quality review 2026-12-10, H1). With no name remembered, the first known name
        # is kept and is not a change; only a later, different known name takes the job out of the queue.
        name = snap.get("job_name")
        now_name = name.value if name.known else None
        st = snap.get("state")
        idle = st.known and st.value in IDLE_STATES[self.manager.configs[pid].vendor]
        known = self._queued_name.get(jid)
        if idle and now_name and known is not None and now_name != known:
            self.unqueue(jid, "system", Msg("job.ev.unqueued_reconnected"))
            return False
        self._queued_session[jid] = snap.session
        if known is None and now_name is not None:
            self._queued_name[jid] = now_name
            self.db.execute("UPDATE jobs SET queued_name = ? WHERE id = ?", (now_name, jid))
        wrong = self._wrong_model(job) if job["state"] in (VALIDATED, UPLOAD_FAILED) else None
        if wrong is not None:
            # A file for another model is not copied to the printer only to be dropped after (review 2026-12-19, N1)
            self.unqueue(jid, "system", Msg("job.ev.unqueued_model", reason=wrong.to_json()))
            return False
        if job["state"] in (VALIDATED, UPLOAD_FAILED):
            # Failed transfer: a new attempt after 1, 5 and 15 min, then the job is taken out of the queue
            # with a reason (finding 15). Before, it was retried every second without a limit. The wait is
            # counted from when the failure is seen here, so a slow transfer does not use it up.
            if job["state"] == UPLOAD_FAILED:
                fails, next_at = self._upload_retry.get(jid, (0, None))
                if next_at is None:  # a failure not seen before
                    fails += 1
                    if fails > len(UPLOAD_BACKOFF_S):
                        self._upload_retry.pop(jid, None)
                        self.unqueue(jid, "system", Msg("job.ev.unqueued_upload_failed", n=fails))
                        return False
                    next_at = now + UPLOAD_BACKOFF_S[fails - 1]
                    self._upload_retry[jid] = (fails, next_at)
                if now < next_at:
                    self._wait(jid, Msg("queue.st.retry_in", min=max(1, round((next_at - now) / 60)), n=fails))
                    return False
            try:
                self.begin_transfer(jid, job["queued_by"] or "system")
                self._upload_attempt_running(jid)
            except JobError as exc:
                self._wait(jid, exc.messages[0])
            return False
        if job["state"] == UPLOADING:
            self._upload_attempt_running(jid)  # also one a person began on the job page during the wait
            return False
        self._upload_retry.pop(jid, None)  # transferred: a later failure is counted from the first again
        if job["state"] not in STARTABLE:
            self.unqueue(jid, "system", Msg("job.ev.unqueued_state"))
            return False
        if self.scheduler.deciding(pid) or any(p == pid for _, p in decided):
            # Another queued job for this printer was decided a moment ago and its start is on its way. This
            # one waits for the next round, where the printer has that job and the blocks below apply. Before,
            # it went on and was dropped with "start failed", and counted as one start too many (quality
            # review 2026-12-10, L2).
            self._wait(jid, Msg("sched.wait.other_start"))
            return False
        blockers = self.start_blockers(job)
        hard = [b for b in blockers if b.key in QUEUE_DROP_BLOCKERS]
        model = [b for b in hard if b.key == "file.chk.model"]
        if model:
            # The file can never start on the printer: the reason alone, not a plate to confirm again (review N2)
            self.unqueue(jid, "system", Msg("job.ev.unqueued_model", reason=model[0].to_json()))
            return False
        if hard:
            # The printer is busy or has errors: the plate may have changed. Requires a new confirmation.
            self.unqueue(jid, "system", Msg("job.ev.unqueued_busy", reason=hard[0].to_json()))
            return False
        if blockers:
            # Waiting for the printer (no contact, old status, the wrong material in the slot): after the limit
            # the send is cancelled, so it cannot start long after anyone looked at the plate. Waiting for
            # the start rules, below, is planned and has no limit.
            limit = self.scheduler.rules.send_expire_min
            if limit and minutes_since(job.get("queued_at")) >= limit:
                self.unqueue(jid, "system", Msg("job.ev.unqueued_expired", min=round(limit), reason=blockers[0].to_json()))
                self._activity(jid, "activity.expired", "need", min=round(limit))
                return False
            self._wait(jid, blockers[0])
            return False
        # forced start: without the start rules. Multi-start with its own batches: the operation's choice
        # replaces the batch rule.
        # A forced start skips the batch, rack and heating rules, never the power circuit: that is an electrical
        # limit an administrator set for a fuse (security review 2026-12-09).
        ctx = getattr(self, "_round", False)
        if job.get("force_by"):
            wait = self.scheduler.circuit_wait(pid, extra=decided, now=now, ctx=ctx or None)
        else:
            wait = self.scheduler.check(pid, extra=decided, now=now, batch=self.batch_of(job), ctx=ctx,
                                        extra_recorded=True)
        if wait is not None:
            self._wait(jid, wait.reason)
            return False
        user = job["queued_by"] or "system"
        # A forced start counts for this one dispatch. If it fails, the next attempt follows the start rules.
        self.db.execute("UPDATE jobs SET queued_at = NULL, queued_by = NULL, force_by = NULL WHERE id = ?", (jid,))
        self._forget_queue_state(jid, retry=True)
        decided.append((now, pid))
        self.scheduler.decide(pid, now)  # counted now, before its task reaches record() (quality review P1)
        task = asyncio.ensure_future(self._start_from_queue(jid, user, pid=pid, decided_at=now))
        self._tasks.append(task)
        task.add_done_callback(self._task_done)
        return True

    def _upload_attempt_running(self, jid: int) -> None:
        """The next failure of this job is a new one, and gets a wait of its own."""
        if jid in self._upload_retry:
            self._upload_retry[jid] = (self._upload_retry[jid][0], None)

    def _task_done(self, task: "asyncio.Task[Any]") -> None:
        try:
            self._tasks.remove(task)
        except ValueError:
            pass
        if not task.cancelled() and task.exception() is not None:
            log.error("Background task failed", exc_info=task.exception())

    async def _start_from_queue(self, jid: int, user: str, *, pid: Optional[str] = None,
                                decided_at: Optional[float] = None) -> None:
        try:
            await self.request_start(jid, user, plate_confirmed=True)
        except JobError as exc:
            self._event(jid, Msg("job.ev.queue_start_failed", reason=exc.messages[0].to_json()))
        except Exception:  # noqa: BLE001  an error in one start must not stop the queue
            log.error("Start from the queue failed (job %s)", jid, exc_info=True)
        finally:
            # request_start records the start before anything is sent to the printer. If it ended before that
            # (a blocker, the feeder, another start already active), nothing was sent, and the decision is taken
            # back so it does not hold the batch rule for an hour (quality review N1). After record() it stays.
            if pid is not None and decided_at is not None:
                self.scheduler.undecide(pid, decided_at)

    def _refresh_queue_view(self) -> None:
        plan = self.queue_plan()
        view: Dict[str, Dict[str, Any]] = {}
        for job in self.queued():
            if job["printer_id"] not in view:
                view[job["printer_id"]] = {"job_id": job["id"], **plan.get(job["id"], {})}
        self._queue_by_printer = view

    def queue_info(self, pid: str) -> Optional[Dict[str, Any]]:
        """Pending start for the printer (the status wall). Updated by the scheduler every second."""
        return self._queue_by_printer.get(pid)

    # --- operations: one file to many printers -------------------------------------------
    def create_operation(self, file_id: int, pids: List[str], user: str, plate_mode: str = "group"
                         ) -> Tuple[int, List[int], List[Tuple[str, List[Msg]]]]:
        """Make one job per printer the file fits, and begin the transfers. Returns (operation, jobs, skipped).
        """
        if plate_mode not in ("group", "printer"):
            raise JobError(Msg("op.err.plate_mode"))
        try:
            f = self.archive.require(file_id)
        except ArchiveError as exc:
            raise JobError(*exc.messages) from exc
        pids = list(dict.fromkeys(p for p in pids if p))
        if not pids:
            raise JobError(Msg("op.err.no_printers"))
        skipped: List[Tuple[str, List[Msg]]] = []
        ok: List[str] = []
        for pid in pids:
            cfg = self.manager.configs.get(pid)
            if cfg is None:
                skipped.append((pid, [Msg("job.err.printer_missing")]))
            elif cfg.read_only:
                skipped.append((pid, [Msg("job.block.read_only")]))
            elif self.in_maintenance(pid):
                skipped.append((pid, [Msg("job.block.maintenance")]))
            else:
                v = self.fit(pid, f)
                busy = self.availability_blockers(pid)
                if v.status != OK:
                    skipped.append((pid, v.reasons))
                elif busy:  # busy or without contact: blocked (operator 2026-11-24)
                    skipped.append((pid, busy))
                else:
                    ok.append(pid)
        if not ok:
            if len(skipped) == 1:
                raise JobError(*skipped[0][1])
            raise JobError(Msg("op.err.none_fit"))
        cur = self.db.execute("INSERT INTO operations (file_id, plate_mode, created_by, created_at) VALUES (?,?,?,?)",
                              (file_id, plate_mode, user, now_iso()))
        op_id = int(cur.lastrowid)
        job_ids = []
        for pid in ok:
            jid = self.create_from_file(pid, file_id, user)
            self.db.execute("UPDATE jobs SET operation_id = ? WHERE id = ?", (op_id, jid))
            job_ids.append(jid)
            try:
                self.begin_transfer(jid, user)
            except JobError as exc:
                self._event(jid, exc.messages[0])
                if exc.messages[0].key == "job.block.model_changing":
                    # Transferred as soon as the change is done, as the others are now; it is not queued, since
                    # that would confirm the plate before the operator does (review N3)
                    self._transfer_later[jid] = user
        self._audit(user, "operation_created", str(op_id), f"{len(job_ids)} jobber")
        return op_id, job_ids, skipped

    def operation(self, op_id: int) -> Optional[Dict[str, Any]]:
        r = self.db.one("SELECT * FROM operations WHERE id = ?", (op_id,))
        return dict(r) if r else None

    def batch_of(self, job: Dict[str, Any]) -> Optional[Tuple[int, float]]:
        """The batch the operator chose for the multi-start the job belongs to, or None (the start rules apply).
        """
        if not job.get("operation_id"):
            return None
        op = self.operation(int(job["operation_id"]))
        if op is None or op.get("batch_n") is None or op.get("batch_gap_min") is None:
            return None
        return int(op["batch_n"]), float(op["batch_gap_min"])

    def operation_jobs(self, op_id: int) -> List[Dict[str, Any]]:
        return [self._decode(r) for r in self.db.all("SELECT * FROM jobs WHERE operation_id = ? ORDER BY id", (op_id,))]

    def confirm_operation(self, op_id: int, user: str, job_ids: Optional[List[int]] = None,
                          batch: Optional[Tuple[int, float]] = None) -> int:
        """The plate is confirmed for the operation (or the chosen jobs): put them in the start queue.

        ``batch`` = (starts per round, minutes between the rounds) for this multi-start. Replaces the batch
        rule.
        """
        op = self.operation(op_id)
        if op is None or op["cancelled_at"]:
            raise JobError(Msg("op.err.not_found"))
        if batch is not None:
            n, gap = max(1, int(batch[0])), max(0.0, float(batch[1]))
            self.db.execute("UPDATE operations SET batch_n = ?, batch_gap_min = ? WHERE id = ?", (n, gap, op_id))
        n = 0
        refused: List[Msg] = []
        for job in self.operation_jobs(op_id):
            if job_ids is not None and job["id"] not in job_ids:
                continue
            if job["state"] in QUEUEABLE and not job.get("queued_at"):
                try:
                    self.queue(job["id"], user)
                except JobError as exc:  # the printer is not idle: skipped, the others are started
                    refused.append(Msg("op.err.not_ready", printer=job["printer_name"], reason=exc.messages[0].to_json()))
                    continue
                n += 1
        if refused and not n:
            raise JobError(*refused)
        return n

    def cancel_operation(self, op_id: int, user: str) -> None:
        op = self.operation(op_id)
        if op is None:
            raise JobError(Msg("op.err.not_found"))
        for job in self.operation_jobs(op_id):
            self.unqueue(job["id"], user)
            if job["state"] in CANCELLABLE:
                self.cancel(job["id"], user)
        self.db.execute("UPDATE operations SET cancelled_at = ? WHERE id = ?", (now_iso(), op_id))
        self._audit(user, "operation_cancelled", str(op_id), None)

    # --- avstemming ------------------------------------------------------------
    async def _reconcile_loop(self) -> None:
        while True:
            try:
                self.reconcile()
            except Exception as exc:
                log.error("Reconciliation failed (%s)", type(exc).__name__)
            await asyncio.sleep(self.cfg.reconcile_interval_s)

    def reconcile(self) -> None:
        for job_id in list(self._watch):
            self._check(job_id)
        for job_id in list(self._after):
            self._check_after(job_id)
        for job_id in list(self._follow):
            self._check_outcome(job_id)
        for job_id in list(self._reasons):
            self._grow_reason(job_id)

    def _check_outcome(self, job_id: int) -> None:
        """Follow a started job until the printer reports finished, failed, cancelled, or moves on to something
        else.

        Bambu uses FAILED both for cancelled and failed; PRINT_ERROR_0300_400C ("The task was canceled.")
        tells them apart where it exists (P2S). Pause and resume are logged as events.
        """
        fo = self._follow.get(job_id)
        if fo is None or fo.pid not in self.manager.configs:
            return
        snap = self.manager.snapshot(fo.pid)
        if snap.connection != Connection.CONNECTED or self.manager.freshness(fo.pid) != Freshness.FRESH:
            return
        state, name = snap.get("state"), snap.get("job_name")
        if not state.known:
            return
        sv = getattr(state.value, "value", state.value)
        ours = name.known and isinstance(name.value, str) and fo.marker in name.value
        prev, fo.last_state = fo.last_state, sv
        outcome = None
        if ours:
            if sv == PrintState.PAUSED.value and prev is not None and prev != sv:  # not on a restart of the app
                self._event(job_id, Msg("job.ev.paused"))
            elif prev == PrintState.PAUSED.value and sv == PrintState.PRINTING.value:
                self._event(job_id, Msg("job.ev.resumed"))
            if sv == PrintState.FINISHED.value:
                outcome = "FINISHED"
            elif sv in (PrintState.FAILED.value, PrintState.STOPPED.value) and self._stop_requested(job_id):
                outcome = "CANCELLED"  # cancelled from the app (P2S and H2S report FAILED)
            elif sv == PrintState.FAILED.value:
                codes = self._error_codes(fo.pid)
                outcome = "CANCELLED" if "0300_400C" in codes else "FAILED"
            elif sv == PrintState.STOPPED.value:
                outcome = "CANCELLED"
        elif name.known and name.value and sv in (PrintState.PREPARING.value, PrintState.PRINTING.value,
                                                  PrintState.PAUSED.value):
            outcome = "UNKNOWN"  # the printer is printing something else: we did not see the end of our job
        elif sv == PrintState.IDLE.value and prev != PrintState.IDLE.value:
            # Went to idle without us seeing finished (for example acknowledged while the app was down). prev
            # is None only for jobs that were picked up again after a restart: if the printer is idle then,
            # the job is over (findings 5 and 7).
            outcome = "UNKNOWN"
        elif name.known and name.value and sv in (PrintState.FINISHED.value, PrintState.FAILED.value,
                                                  PrintState.STOPPED.value):
            outcome = "UNKNOWN"  # the printer has finished something else: our job ended without us seeing it
        if outcome is None:
            return
        self._follow.pop(job_id, None)
        if self.db.execute("UPDATE jobs SET outcome = ?, ended_at = ? WHERE id = ? AND outcome IS NULL",
                           (outcome, now_iso(), job_id)).rowcount and outcome in ("FINISHED", "FAILED"):
            if outcome == "FAILED":
                note = (self.get(job_id) or {}).get("note")
                if not (isinstance(note, Msg) and note.key in REASON_NOTES):  # not already "stopped right after"
                    self._set_reason(job_id, "job.note.failed", fo.pid, fo.before)
            self._activity(job_id, f"activity.{outcome.lower()}", "info" if outcome == "FINISHED" else "need")
        self._event(job_id, Msg(f"job.ev.ended_{outcome.lower()}"))
        self._audit("system", "job_ended", str(job_id), outcome)

    def _end_unknown(self, job_id: int) -> None:
        self._follow.pop(job_id, None)
        if self.db.execute("UPDATE jobs SET outcome = 'UNKNOWN', ended_at = ? WHERE id = ? AND outcome IS NULL",
                           (now_iso(), job_id)).rowcount:
            self._event(job_id, Msg("job.ev.ended_unknown"))
            self._audit("system", "job_ended", str(job_id), "UNKNOWN")

    def end_finished(self, job_id: int) -> bool:
        """End a started job as FINISHED when the printer shows a finish but gives no job name (Projects: a stopped
        print that was resumed and finished, review L5 2026-12-09). True when it was still open."""
        self._follow.pop(job_id, None)
        if self.db.execute("UPDATE jobs SET outcome = 'FINISHED', ended_at = ? WHERE id = ? AND outcome IS NULL",
                           (now_iso(), job_id)).rowcount:
            self._event(job_id, Msg("job.ev.ended_finished"))
            self._audit("system", "job_ended", str(job_id), "FINISHED (no job name)")
            return True
        return False

    def reopen(self, job_id: int) -> None:
        """Take back an end that was set by hand (Projects: Undo of a confirmed unseen end): the job is open and
        followed again."""
        row = self.db.one("SELECT printer_id, marker, remote_name FROM jobs WHERE id = ? AND state = ?",
                          (job_id, START_OBSERVED))
        if row is None:
            return
        self.db.execute("UPDATE jobs SET outcome = NULL, ended_at = NULL WHERE id = ?", (job_id,))
        self._follow[job_id] = _Follow(row["printer_id"], name_marker(row["remote_name"], row["marker"]))

    def operator_controlled(self, job_id: int) -> None:
        """The operator has paused or cancelled the job from the app: do not mark it as "stopped right after the
        start".
        """
        self._after.pop(job_id, None)

    def _stop_requested(self, job_id: int) -> bool:
        r = self.db.one("SELECT stop_requested_by FROM jobs WHERE id = ?", (job_id,))
        return bool(r and r["stop_requested_by"])

    # --- hold and release (the queue holds back a printer with a clear reason) -----------------------
    def last_app_job(self, pid: str) -> Optional[Dict[str, Any]]:
        r = self.db.one("SELECT * FROM jobs WHERE printer_id = ? AND state = ? ORDER BY id DESC LIMIT 1",
                        (pid, START_OBSERVED))
        return self._decode(r) if r else None

    def last_start_attempt(self, pid: str) -> Optional[Dict[str, Any]]:
        """The latest start attempt from the app: an observed start, or a start that did not happen or was
        rejected.

        Review 2026-11-24: the hold looked only at observed starts. After an unresolved start that the
        reconciliation set to NOT_STARTED, a queue with automatic start sent a new job and a new start again
        and again.
        """
        r = self.db.one("SELECT * FROM jobs WHERE printer_id = ? AND state IN (?, ?, ?) ORDER BY id DESC LIMIT 1",
                        (pid, START_OBSERVED, NOT_STARTED, START_REJECTED))
        return self._decode(r) if r else None

    def hold_reason(self, pid: str) -> Optional[Msg]:
        """Why the queue should not start automatically on the printer after the latest job from the app (None =
        no hold).
        """
        attempt = self.last_start_attempt(pid)
        if attempt is None or attempt.get("released_by"):
            return None
        none = Msg("reason.none")
        if attempt["state"] == NOT_STARTED:  # docs/features/queue-and-start.md: stop after an unresolved start
            return Msg("hold.not_started", job=attempt["id"], why=(self.why(attempt) or none).to_json())
        if attempt["state"] == START_REJECTED:
            return Msg("hold.start_rejected", job=attempt["id"], why=(self.why(attempt) or none).to_json())
        job = attempt
        if job.get("outcome") is None and job["id"] in self._follow:
            # Reconcile first: the printer may have reported finished after the last round of the
            # reconciliation loop. Otherwise the background queue may see "the print is running" and skip the
            # waiting time (review 2026-11-25, finding 3).
            self._check_outcome(job["id"])
            job = self.get(job["id"]) or job
        outcome = job.get("outcome")
        if outcome == "FINISHED":
            return None  # also after a pause that was resumed
        if outcome == "FAILED":
            return Msg("hold.outcome_failed", job=job["id"], why=(self.why(job) or none).to_json())
        if outcome == "CANCELLED":
            return Msg("hold.outcome_cancelled", job=job["id"])
        if outcome is None and job_id_running(self, pid, job):
            return None  # the print is running
        note = job.get("note")
        if isinstance(note, Msg) and note.key == "job.note.stopped":
            return Msg("hold.stopped_early", job=job["id"], why=(self.why(job) or none).to_json())
        return Msg("hold.outcome_unknown", job=job["id"])

    def release(self, pid: str, user: str) -> None:
        """The operator has looked at the printer: the queue can use it again."""
        job = self.last_start_attempt(pid)
        if job is None:
            return
        # Every older attempt that was never released is released with it, so discarding this one later does not
        # bring back the hold of an older attempt that nobody has looked at since (Kvalitet L1, 2026-12-10).
        self.db.execute("UPDATE jobs SET released_by = ? WHERE id = ?", (user, job["id"]))
        self.db.execute("UPDATE jobs SET released_by = ? WHERE printer_id = ? AND id < ? AND released_by IS NULL "
                        "AND state IN (?, ?, ?)", (user, pid, job["id"], START_OBSERVED, NOT_STARTED, START_REJECTED))
        self._event(job["id"], Msg("job.ev.released", user=user))
        self._audit(user, "printer_released", pid, str(job["id"]))

    # --- avstemming (fortsetter) -------------------------------------------------

    def _possible_cause(self, job_id: int, pid: str) -> None:
        """Not started: the printer's codes and message are kept as a possible cause (or "no reason")."""
        self._set_reason(job_id, "job.note.possible_cause", pid, self._before.pop(job_id, frozenset()))

    def _check_after(self, job_id: int) -> None:
        """After an observed start: did the printer stop with our job? Then the job gets a note with the cause.
        """
        a = self._after.get(job_id)
        if a is None:
            return
        if self.manager.clock() > a.until_mono or a.pid not in self.manager.configs:
            self._after.pop(job_id, None)
            return
        snap = self.manager.snapshot(a.pid)
        if snap.connection != Connection.CONNECTED or self.manager.freshness(a.pid) != Freshness.FRESH:
            return
        state, name = snap.get("state"), snap.get("job_name")
        if not state.known:
            return
        ours = name.known and isinstance(name.value, str) and a.marker in name.value
        if state.value in STOP_STATES and (ours or not name.known):
            self._after.pop(job_id, None)
            # New codes can be the cause. Codes that were there before the start are shown separately
            # (probably not the cause).
            self._set_reason(job_id, "job.note.stopped", a.pid, a.before,
                             state=Msg(f"state.{getattr(state.value, 'value', state.value)}").to_json())
        elif state.value in (PrintState.FINISHED, PrintState.IDLE) or (name.known and not ours):
            self._after.pop(job_id, None)  # finished, or the printer has moved on
    def _check(self, job_id: int) -> None:
        w = self._watch.get(job_id)
        job = self.get(job_id)
        if w is None or job is None or job["state"] not in (START_ACKED, START_UNCERTAIN):
            if job is None or job["state"] not in ACTIVE_START:
                self._watch.pop(job_id, None)
            return
        pid = job["printer_id"]
        cfg = self.manager.configs.get(pid)
        if cfg is None:
            return
        snap = self.manager.snapshot(pid)
        now = self.manager.clock()
        if (snap.connection != Connection.CONNECTED or self.manager.freshness(pid) != Freshness.FRESH
                or snap.updates <= w.since_updates):
            self._silent(job_id, job, w, now)
            return  # no fresh status after the request yet
        state = snap.get("state")
        name = snap.get("job_name")
        ours = name.known and isinstance(name.value, str) and job["marker"] in name.value
        running = RUNNING_STATES - {PrintState.FINISHED} if w.name_before else RUNNING_STATES
        if ours and state.known and state.value in running:
            self._watch.pop(job_id, None)
            if self._set_state(job_id, START_OBSERVED, "system",
                               Msg("job.ev.observed", state=state.value), expect=(START_ACKED, START_UNCERTAIN)):
                self._audit("system", "job_start_observed", str(job_id), pid)
                self._observed(job_id)
                self._check_after(job_id)  # may already be paused
            return
        if ours and not w.name_before and state.known and state.value in (PrintState.FAILED, PrintState.STOPPED):
            # The printer took the job (our name), but stopped before the print got going, for example an
            # error in the preparation. The start happened: the outcome becomes FAILED through the follow-up
            # (found on 1-09 2026-11-28).
            self._watch.pop(job_id, None)
            if self._set_state(job_id, START_OBSERVED, "system",
                               Msg("job.ev.observed", state=state.value), expect=(START_ACKED, START_UNCERTAIN)):
                self._audit("system", "job_start_observed", str(job_id), pid)
                self._observed(job_id)
            return
        if state.known and state.value in IDLE_STATES[cfg.vendor] and (not ours or w.name_before):
            if snap.updates != w.last_updates:
                w.idle_reads += 1
                w.last_updates = snap.updates
            if now - w.since_mono >= self.cfg.not_started_window_s and w.idle_reads >= self.cfg.not_started_min_reads:
                self._watch.pop(job_id, None)
                if self._set_state(job_id, NOT_STARTED, "system", Msg("job.ev.not_started"),
                                   expect=(START_ACKED, START_UNCERTAIN)):
                    self._possible_cause(job_id, pid)
        elif ours and state.known and state.value in IDLE_STATES[cfg.vendor] \
                and now - w.since_mono >= max(600.0, 3 * self.cfg.not_started_window_s):
            # Our name, but the printer stays idle long after the start: it is no longer preparing. Before,
            # the app waited here forever, and the printer and updates were blocked (1-09, 2026-11-28).
            self._watch.pop(job_id, None)
            if self._set_state(job_id, NOT_STARTED, "system", Msg("job.ev.not_started"),
                               expect=(START_ACKED, START_UNCERTAIN)):
                self._possible_cause(job_id, pid)
        else:
            w.idle_reads = 0  # for example PREPARE without a name yet: wait
            self._silent(job_id, job, w, now)

    def _silent(self, job_id: int, job: Dict[str, Any], w: _Watch, now: float) -> None:
        """An acknowledged start that the status still does not show after ``ack_silent_s``: say that the
        outcome is unknown, so Attention and the messages ask for a person. Before, it waited without a word
        while the printer had no contact or showed something else (review 2026-12-07). Nothing is started
        or cancelled, and the reconciliation goes on.
        """
        if job["state"] == START_ACKED and now - w.since_mono >= self.cfg.ack_silent_s:
            self._set_state(job_id, START_UNCERTAIN, "system",
                            Msg("job.ev.ack_silent", min=round(self.cfg.ack_silent_s / 60)), expect=(START_ACKED,))

    def resolve(self, job_id: int, user: str, outcome: str) -> None:
        """The operator has checked the printer and decides an unresolved outcome."""
        job = self._require(job_id)
        if job["state"] not in (START_ACKED, START_UNCERTAIN):
            raise JobError(Msg("job.err.not_unresolved"))
        if outcome == "observed":
            state, detail = START_OBSERVED, Msg("job.ev.resolved_observed", user=user)
        elif outcome == "not_started":
            state, detail = NOT_STARTED, Msg("job.ev.resolved_not_started", user=user)
        else:
            raise JobError(Msg("job.err.unknown_outcome"))
        if self._set_state(job_id, state, user, detail, expect=(START_ACKED, START_UNCERTAIN)):
            self._watch.pop(job_id, None)
            self._audit(user, "job_start_resolved", str(job_id), outcome)
            if state == START_OBSERVED:
                self._observed(job_id)
            else:
                self._possible_cause(job_id, job["printer_id"])

    def cancel(self, job_id: int, user: str) -> None:
        job = self._require(job_id)
        if job["state"] not in CANCELLABLE:
            raise JobError(Msg("job.err.not_cancellable"))
        if self._set_state(job_id, CANCELLED, user, Msg("job.ev.cancelled"), expect=CANCELLABLE):
            self.db.execute("UPDATE jobs SET queued_at = NULL, queued_by = NULL WHERE id = ?", (job_id,))
            self._queue_wait.pop(job_id, None)
            self._audit(user, "job_cancelled", str(job_id), None)

    def holds_printer(self, job: Dict[str, Any]) -> bool:
        """The job is the start attempt that keeps the queue from starting on its printer until someone has looked
        (hold_reason). Discarding it would lift that hold without anyone looking, so neither the automatic discard
        nor a discard of several jobs at once touches it."""
        if job["state"] not in (NOT_STARTED, START_REJECTED) or job.get("released_by"):
            return False
        last = self.last_start_attempt(job["printer_id"])
        return last is not None and last["id"] == job["id"]

    @staticmethod
    def failed_to_get_going(job: Dict[str, Any]) -> bool:
        """A job that failed to transfer or start and is not in the start queue: the only kind Discard on Active
        takes several of at once (operator 2026-12-10, "Bare mislykkede"). Queued jobs, jobs waiting for "Start
        now" or a plate check, and requests that wait to be sent keep their own way out on the job's page."""
        return job["state"] in STALE_FAILED and not job.get("queued_at") and job.get("outcome") is None

    def discard_many(self, ids: List[int], user: str) -> Tuple[int, int]:
        """Discard several jobs from Active. Gives (discarded, kept): only jobs that failed to get going
        (failed_to_get_going) are taken, and of those a job that holds its printer is kept."""
        done = kept = 0
        for jid in dict.fromkeys(ids):
            job = self.get(jid)
            if job is None or not self.failed_to_get_going(job):
                continue
            if self.holds_printer(job):
                kept += 1
                continue
            try:
                self.cancel(jid, user)
                done += 1
            except JobError:
                continue
        return done, kept

    def discard_stale(self, hours: float = DISCARD_FAILED_AFTER_H) -> int:
        """Jobs that failed to transfer or start, are not in the start queue and have not changed for ``hours``
        are discarded, as the operator would do on the job's page. A job that holds its printer stays."""
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat(timespec="seconds")
        marks = ",".join("?" * len(STALE_FAILED))
        rows = self.db.all(f"SELECT * FROM jobs WHERE state IN ({marks}) AND queued_at IS NULL AND outcome IS NULL "  # noqa: S608
                           "AND updated_at <= ? ORDER BY id", (*STALE_FAILED, cutoff))
        n = 0
        for row in rows:
            job = self._decode(row)
            if self.holds_printer(job):
                continue
            if self._set_state(job["id"], CANCELLED, "system", Msg("job.ev.discarded_auto", n=round(hours)),
                               expect=STALE_FAILED):
                self._queue_wait.pop(job["id"], None)
                n += 1
        if n:
            self._audit("system", "jobs_discarded_auto", str(n), None)
        return n

    def _require(self, job_id: int) -> Dict[str, Any]:
        job = self.get(job_id)
        if job is None:
            raise JobError(Msg("job.err.not_found"))
        return job


@dataclass
class FeederPlan:
    feeder: Optional[str]  # feeder used at the start
    auto: bool  # chosen automatically (not the feeder set on the printer)
    material: Optional[str]  # the material the printer reports in the chosen feeder (None = unknown)
    blocker: Optional[Msg]  # the material in the file is not loaded
    slots: Tuple[Any, ...] = ()  # flerfilament: SlotRow per filament (app/domain/slots.py)
    hard: bool = False  # the block cannot be overridden with "Send anyway" (multi-filament)


def startable_feeder(source: str) -> bool:
    """Feeders the start command can use (external spool, the two external spools on a two-extruder printer,
    AMS slots 0–15 and an AMS HT, app/domain/feeders.py)."""
    from app.domain import feeders
    return source in ("external", "external:254", "external:255") or feeders.unit_slot(source) is not None


def feeder_msg(source: Optional[str]) -> Msg:
    """The feeder's name as a translatable message (the same texts as on the status wall)."""
    if source == "external":
        return Msg("feeder.external")
    if source in ("external:254", "external:255"):  # two extruders: 254 is the left spool, 255 the right one
        return Msg("feeder.external_left") if source == "external:254" else Msg("feeder.external_right")
    if source and source.startswith("external:"):
        return Msg("feeder.external_n", n=source.split(":", 1)[1])
    from app.domain import feeders
    parts = feeders.label_parts(source)
    if parts is not None:
        return Msg(parts[0], **parts[1])
    return Msg("ui.unknown")


def _msg(exc: Exception, default: Msg) -> Msg:
    """The message from an adapter error (translatable), or the default message."""
    arg = exc.args[0] if exc.args else None
    return arg if isinstance(arg, Msg) else default
