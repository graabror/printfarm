"""Log for the operator: printer changes, job events and app errors in one place.

- **Printer:** connection, state and error codes, stored in ``event_log`` when they change. The first reading
  after start-up is the baseline and is not logged (otherwise every restart would fill the log).
- **Job:** read from ``job_events``, so nothing is stored twice.
- **App:** warnings and errors from the app's own loggers (``app.*``). The log messages contain no
  connection data (see docs/requirements.md), so they can be shown in the interface.

The log handler can be called from other threads (MQTT). It only puts records in a queue, and ``flush`` writes
to the database from the event loop.
"""
from __future__ import annotations

import asyncio
import time
import collections
import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Deque, Dict, FrozenSet, List, Optional, Tuple

from app.auth import now_iso
from app.domain.stats import LEFTOVER_CANCEL
from app.i18n import Msg

log = logging.getLogger(__name__)

LEVELS = ("info", "warning", "error")
SOURCES = ("printer", "job", "app")
KEEP_DAYS = 90
POLL_S = 2.0

# Job states that mean something went wrong (error) or must be checked (warning).
JOB_ERROR = ("REJECTED", "UPLOAD_FAILED", "START_REJECTED", "NOT_STARTED")
JOB_WARNING = ("START_UNCERTAIN",)
# Events that give a level regardless of the job's state (the outcome is stored as an event, not a state).
JOB_ERROR_EVENTS = ("job.ev.ended_failed", "job.ev.ended_cancelled", "job.ev.upload_failed", "job.ev.start_unexpected")
JOB_WARNING_EVENTS = ("job.ev.ended_unknown", "job.ev.queue_start_failed", "job.ev.unqueued_busy", "job.ev.paused",
                      "job.ev.restart_during_start", "job.ev.restart_during_upload", "job.ev.start_uncertain")

_STATE_LEVEL = {"FAILED": "error", "ERROR": "error", "ATTENTION": "warning", "PAUSED": "warning", "STOPPED": "warning"}
_TRANSIENT = ("CONNECTING", "UNKNOWN")
# The last print on an idle tile (1.0.14, operator review): how it ended, and the states a print runs in.
ENDED = ("FINISHED", "FAILED", "STOPPED")
RUNNING = ("PREPARING", "PRINTING", "PAUSED")
_CONN_LEVEL = {"CONNECTED": "info", "AUTH_FAILED": "error", "CERT_MISMATCH": "error"}


class _Handler(logging.Handler):
    def __init__(self, sink: "EventLog") -> None:
        super().__init__(level=logging.WARNING)
        self.sink = sink

    def emit(self, record: logging.LogRecord) -> None:
        if record.name == __name__ or not record.name.startswith("app"):
            return
        try:
            text = record.getMessage()
        except Exception:  # noqa: BLE001  an error in the format must not bring down the app
            text = str(record.msg)
        if record.exc_info and record.exc_info[0] is not None:
            text += f" ({record.exc_info[0].__name__})"  # only the type; the traceback can contain connection data
        level = "error" if record.levelno >= logging.ERROR else "warning"
        self.sink._pending_app(level, record.name, text[:500])


class EventLog:
    def __init__(self, db: Any, manager: Any) -> None:
        self.db = db
        self.manager = manager
        self._last: Dict[str, Tuple[str, Optional[str], FrozenSet[str]]] = {}
        self._pending: Deque[Tuple[str, str, str, str]] = collections.deque(maxlen=500)
        self._lock = threading.Lock()
        self.handler = _Handler(self)
        # When the printer went into the state it has now (the tile: "Finished 14:02", operator 2026-11-29)
        self._since: Dict[str, Tuple[str, float]] = {}
        # The last print that ended, per printer: {"result", "ts", "job"}, and the job name seen while printing
        # (Prusa clears the name when the print ends).
        self._last_print: Dict[str, Dict[str, Any]] = {}
        self._job: Dict[str, str] = {}
        # B1 (operator 2026-12-10, the result strip): when the print began and how far it came, for "3 h 12 min"
        # on a finished tile and "41 %" on a stopped or failed one.
        self._started: Dict[str, float] = {}
        self._progress: Dict[str, float] = {}
        # The last state read while connected: a print that runs on after a lost connection is the same print, and
        # an end read again after one is the same end (Kvalitet L3, 2026-12-10).
        self._conn_state: Dict[str, str] = {}

    def last_print(self, pid: str) -> Optional[Dict[str, Any]]:
        """How the printer's last print ended ("FINISHED", "FAILED" or "STOPPED"), when, and the job name when
        it is known. None when no print has ended since the log began, or a print has started since."""
        x = self._last_print.get(pid)
        return dict(x) if x else None

    def _seed_last_print(self, pid: str) -> None:
        """After start-up: the newest end of a print in the log, unless a print started after it. The job name
        is not in the log, so it is left out until the next print ends."""
        for r in self.db.all("SELECT at, code FROM event_log WHERE printer_id = ? AND source = 'printer' AND detail LIKE ? "
                             "ORDER BY id DESC LIMIT 50", (pid, '%"log.ev.state"%')):
            if r["code"] in RUNNING:
                return
            if r["code"] in ENDED:
                try:
                    self._last_print[pid] = {"result": r["code"], "ts": datetime.fromisoformat(r["at"]).timestamp(), "job": None,
                                             "took_s": None, "progress": None, "error": None, "stopped": None}
                except ValueError:
                    pass
                return

    def started(self, pid: str) -> Optional[float]:
        """When the print now running began, as seen by the app (PAUSED and back is the same print). None when the
        app has not seen it begin, for example after a restart: the XL tile then leaves its time line out."""
        return self._started.get(pid)

    def since(self, pid: str, state: Optional[str]) -> Optional[float]:
        """The time the printer went into ``state``, or None when it is not known."""
        x = self._since.get(pid)
        return x[1] if x and state and x[0] == state else None

    def _seed_since(self, pid: str, state: str) -> None:
        """After start-up: the last logged transition to the same state, if it is the latest transition."""
        r = self.db.one("SELECT at, code FROM event_log WHERE printer_id = ? AND source = 'printer' AND detail LIKE ? "
                        "ORDER BY id DESC LIMIT 1", (pid, '%"log.ev.state"%'))
        if r and r["code"] == state:
            try:
                self._since[pid] = (state, datetime.fromisoformat(r["at"]).timestamp())
            except ValueError:
                pass

    # --- innsamling ------------------------------------------------------------------------
    def _pending_app(self, level: str, name: str, text: str) -> None:
        with self._lock:
            self._pending.append((now_iso(), level, name, text))

    def add(self, level: str, source: str, detail: Any, *, printer_id: Optional[str] = None,
            code: Optional[str] = None, at: Optional[str] = None) -> None:
        text = detail.to_json() if isinstance(detail, Msg) else str(detail)
        self.db.execute("INSERT INTO event_log (at, level, source, printer_id, code, detail) VALUES (?,?,?,?,?,?)",
                        (at or now_iso(), level, source, printer_id, code, text))

    def flush(self) -> None:
        with self._lock:
            items, self._pending = list(self._pending), collections.deque(maxlen=500)
        for at, level, name, text in items:
            self.add(level, "app", text, code=name, at=at)

    def observe(self) -> None:
        """Compare each printer with the previous reading and log what has changed."""
        for v in self.manager.briefs():  # the short view (improvement 5, 2026-12-09)
            pid = v["id"]
            f = v["fields"]
            conn = v["connection"]
            state = f["state"]["value"] if f["state"]["known"] else None
            errs = (f["errors"]["value"] or []) if f["errors"]["known"] else []
            codes = frozenset(e["code"] for e in errs)
            if conn in _TRANSIENT:
                continue  # "Connecting" is a transition; the state before and after is logged
            if conn == "CONNECTED" and (state is None or not f["errors"]["known"]):
                continue  # wait for the first complete reading
            job = f["job_name"]["value"] if "job_name" in f and f["job_name"]["known"] else None
            if state in RUNNING and job:
                self._job[pid] = str(job)
            if state in RUNNING and conn == "CONNECTED":
                pf = f.get("progress_pct") or {}
                if pf.get("known") and isinstance(pf.get("value"), (int, float)):
                    self._progress[pid] = float(pf["value"])
            prev = self._last.get(pid)
            self._last[pid] = (conn, state, codes)
            before = self._conn_state.get(pid)
            if conn == "CONNECTED" and state is not None:
                self._conn_state[pid] = state
            if prev is None:
                if conn == "CONNECTED" and state is not None:
                    self._seed_since(pid, state)
                    if state not in RUNNING:  # printing now: its last print is not over yet
                        self._seed_last_print(pid)
                continue  # baseline: the first resolved reading after start-up
            pconn, pstate, pcodes = prev
            if conn != pconn:
                self.add(_CONN_LEVEL.get(conn, "warning"), "printer",
                         Msg("log.ev.connection", state=Msg(f"conn.{conn}").to_json()), printer_id=pid, code=conn)
            if conn == "CONNECTED" and state is not None and state != pstate:
                self._since[pid] = (state, time.time())
                if state in ENDED and pstate not in ENDED and before not in ENDED:
                    # The name is used once: a later stop or failure without a print in between must not carry
                    # the name of a print that ended earlier.
                    now = time.time()
                    started = self._started.pop(pid, None)
                    progress = self._progress.pop(pid, None)
                    # Why it ended: the code and the printer's own words, if any. The text is looked up when the
                    # tile is built, in the reader's language and for the model (Kvalitet M1). Bambu's leftover
                    # "The task was canceled." is not a reason: a FAILED with only that, or with no error, is a stop.
                    real = [e for e in errs if not str(e.get("code", "")).endswith(LEFTOVER_CANCEL)]
                    error = None
                    if state != "FINISHED" and real:
                        error = {"code": str(real[0]["code"]), "message": real[0].get("message") or None}
                    stopped = state == "STOPPED" or (state == "FAILED" and not any(
                        e.get("severity", "error") == "error" for e in real))
                    self._last_print[pid] = {"result": state, "ts": now, "job": job or self._job.pop(pid, None),
                                             "took_s": round(now - started) if started else None,
                                             "progress": round(progress) if progress is not None else None,
                                             "error": error, "stopped": stopped}
                    self._job.pop(pid, None)
                elif state in RUNNING:
                    self._last_print.pop(pid, None)
                    # A new print begins only from an ended or idle state: PAUSED → PRINTING is the same print,
                    # and so is a print that runs on after a lost connection (L3).
                    if before not in RUNNING:
                        # Only when the app saw the printer connected and not running: a printer that was out of
                        # reach since start-up and comes back mid-print did not begin now (Kvalitet L1 on XL)
                        if before is not None:
                            self._started[pid] = time.time()
                        else:
                            self._started.pop(pid, None)
                        self._progress.pop(pid, None)
                    if not job:
                        self._job.pop(pid, None)
                self.add(_STATE_LEVEL.get(state, "info"), "printer",
                         Msg("log.ev.state", state=Msg(f"state.{state}").to_json()), printer_id=pid, code=state)
            if f["errors"]["known"]:
                for e in errs:
                    if e["code"] not in pcodes:
                        lvl = "error" if e.get("severity", "error") == "error" else "warning"
                        self.add(lvl, "printer", Msg("log.ev.error_code", code=e["code"], message=e.get("message") or ""),
                                 printer_id=pid, code=e["code"])
                for c in sorted(pcodes - codes):
                    self.add("info", "printer", Msg("log.ev.error_cleared", code=c), printer_id=pid, code=c)

    def prune(self, days: int = KEEP_DAYS) -> None:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        self.db.execute("DELETE FROM event_log WHERE at < ?", (cutoff,))

    async def run(self) -> None:
        self.prune()
        last_prune = time.monotonic()
        while True:
            try:
                self.flush()
                self.observe()
                if time.monotonic() - last_prune > 86400:  # once a day, not only at start-up (finding 35)
                    self.prune()
                    last_prune = time.monotonic()
            except Exception:  # noqa: BLE001
                log.warning("The log could not be updated", exc_info=True)
            await asyncio.sleep(POLL_S)

    # --- lesing ------------------------------------------------------------------------------
    def query(self, *, level: str = "", source: str = "", printer: str = "", limit: int = 100,
              offset: int = 0) -> List[Dict[str, Any]]:
        """All three sources, newest first. ``level`` = "warning" gives warnings and errors, "error" only errors.
        """
        key_of = "json_extract(CASE WHEN json_valid(e.detail) THEN e.detail END, '$.k')"
        job_level = ("CASE WHEN {k} IN ({ee}) THEN 'error' WHEN {k} IN ({we}) THEN 'warning' "
                     "WHEN e.state IN ({es}) THEN 'error' WHEN e.state IN ({ws}) THEN 'warning' ELSE 'info' END").format(
            k=key_of, ee=",".join("?" * len(JOB_ERROR_EVENTS)), we=",".join("?" * len(JOB_WARNING_EVENTS)),
            es=",".join("?" * len(JOB_ERROR)), ws=",".join("?" * len(JOB_WARNING)))
        # Each source gives its newest lines by its own index, and the two lists are merged here. Before, both
        # tables were put together and sorted in full for every page (4 s with 800 000 events, measured
        # 2026-12-07). Read on the connection for reading, so the page does not hold up the rest of the app.
        read = getattr(self.db, "read_all", self.db.all)
        want = limit + offset
        out: List[Dict[str, Any]] = []
        if source != "job":
            sql = ("SELECT 'l' || id AS key, id AS n, at, level, source, printer_id, code, detail, NULL AS job_id, "
                   "NULL AS state, NULL AS actor FROM event_log WHERE 1=1")
            params: List[Any] = []
            if level == "warning":
                sql += " AND level IN ('warning','error')"
            elif level == "error":
                sql += " AND level = 'error'"
            if source in SOURCES:
                sql += " AND source = ?"
                params.append(source)
            if printer:
                sql += " AND printer_id = ?"
                params.append(printer)
            out += [dict(r) for r in read(sql + " ORDER BY at DESC, id DESC LIMIT ?", [*params, want])]
        if source in ("", "job"):
            sql = (f"SELECT * FROM (SELECT 'j' || e.id AS key, e.id AS n, e.at, {job_level} AS level, 'job' AS source, "
                   "j.printer_id, NULL AS code, e.detail, e.job_id, e.state, e.actor "
                   "FROM job_events e JOIN jobs j ON j.id = e.job_id) WHERE 1=1")
            params = [*JOB_ERROR_EVENTS, *JOB_WARNING_EVENTS, *JOB_ERROR, *JOB_WARNING]
            if level == "warning":
                sql += " AND level IN ('warning','error')"
            elif level == "error":
                sql += " AND level = 'error'"
            if printer:
                sql += " AND printer_id = ?"
                params.append(printer)
            out += [dict(r) for r in read(sql + " ORDER BY at DESC, n DESC LIMIT ?", [*params, want])]
        # Newest first; in the same second the log's own lines come before the job's, the highest number first
        out.sort(key=lambda r: (r["at"], r["key"][0], r.pop("n")), reverse=True)
        return out[offset:offset + limit]
