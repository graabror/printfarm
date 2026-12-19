"""The app corrects a wrong registered model by itself (operator 2026-12-19, "Automatisk").

A Bambu Lab printer names its model in the answer to ``get_version``. When that is a model the app knows and differs
from the registered one, the app changes the registered model, as if an administrator had saved it on Edit: the
printer is reconnected with a new adapter, so the start URL, camera kind, file check, nozzle mapping and door all
follow the new model.

- Bambu only, and only a model in ``app.models.PROFILES``. An unknown name never changes anything (the codec drops
  it).
- Only when it is safe: the printer is connected and not printing, preparing or paused, and nothing is on its way
  to it (an open send to it, a transfer, or a start sent and not yet confirmed). Until then the tile's warning and
  the Attention reason stay, and the change is made at the first safe moment. A job that only waits in the start
  queue does not hold it back, or a busy queue could hold it back for ever: its file is checked again at its start.
- The change is made under the printer's job lock and the send lock, so no start or send can run in the middle of
  it with the old model; the printer also takes no new transfer until it is done (``JobService.changing``).
- Not for a read-only printer, a read-only model (registered or reported), or a printer in maintenance.
- Written to the audit log and the event log with the old and the new model. The printer's panel shows the same for
  a day (``recent``).

Queued jobs need no extra step: a job's file is checked against the printer's current model at the start
(``Jobs.start_blockers``), and a waiting send picks and checks its file every round.
"""
from __future__ import annotations

import contextlib
import logging
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from app.i18n import Msg
from app.domain.status import Connection
from app.models import profile, read_only_model

log = logging.getLogger(__name__)

CODE = "model_corrected"  # the event log's code for a correction
SHOW_S = 24 * 3600  # how long the panel shows that the model was changed
BUSY = ("PREPARING", "PRINTING", "PAUSED")
ON_ITS_WAY = ("UPLOADING", "START_REQUESTED", "START_ACKED", "START_UNCERTAIN")  # a queued or transferred job is not


class ModelFix:
    def __init__(self, db: Any, repo: Any, manager: Any, *, jobs: Any = None,
                 maintenance: Optional[Callable[[str], bool]] = None, eventlog: Any = None,
                 audit: Optional[Callable[..., None]] = None,
                 apply: Optional[Callable[[str], Awaitable[None]]] = None,
                 send_lock: Optional[Callable[[], Any]] = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.db = db
        self.repo = repo
        self.manager = manager
        self.jobs = jobs
        self.maintenance = maintenance or (lambda pid: False)
        self.eventlog = eventlog
        self.audit = audit or (lambda *a, **k: None)
        self.apply = apply or self._apply
        self.send_lock = send_lock  # the lock a send takes (app/web/queues.py), made when it is first asked for
        self.clock = clock
        self._recent: Dict[str, Tuple[str, str, float]] = {}  # pid → (old, new, when)
        since = datetime.fromtimestamp(clock() - SHOW_S, timezone.utc).isoformat(timespec="seconds")
        for r in db.all("SELECT printer_id, at, detail FROM event_log WHERE code = ? AND at >= ? ORDER BY id",
                        (CODE, since)):
            try:
                m = Msg.parse(r["detail"])
                at = datetime.fromisoformat(r["at"]).timestamp()
                self._recent[r["printer_id"]] = (str(m.params["old"]), str(m.params["new"]), at)
            except Exception:  # noqa: BLE001  an old or odd line is only not shown
                continue

    async def _apply(self, pid: str) -> None:
        row = self.repo.get(pid)
        if row is not None and row["enabled"]:
            await self.manager.upsert(self.repo.to_config(row))

    # --- what to change --------------------------------------------------------------------
    def wanted(self, pid: str) -> Optional[str]:
        """The model the printer reports, when the registered one should become it (safe or not); else None."""
        cfg = self.manager.configs.get(pid)
        if cfg is None or cfg.vendor != "bambu" or cfg.read_only or self.maintenance(pid):
            return None
        rep = self.manager.snapshot(pid).get("reported_model")
        new = rep.value if rep.known else None
        if not new or new == cfg.model:
            return None
        p = profile(str(new))
        if p is None or p.vendor != "bambu" or read_only_model(str(new)) or read_only_model(cfg.model):
            return None
        return str(new)

    def safe(self, pid: str) -> bool:
        """Nothing is printing on the printer, and nothing is on its way to it. Reads the snapshot, not the whole view:
        it runs for every printer with a wrong model every round."""
        snap = self.manager.snapshot(pid)
        if snap.connection != Connection.CONNECTED:
            return False
        st = snap.get("state")
        if not st.known or st.value in BUSY:
            return False
        if self.jobs is None:
            return True
        if self.jobs.active_start(pid) is not None:
            return False
        marks = ",".join("?" * len(ON_ITS_WAY))
        if self.db.one(f"SELECT 1 FROM jobs WHERE printer_id = ? AND state IN ({marks}) LIMIT 1", (pid, *ON_ITS_WAY)):
            return False
        reqs = getattr(self.jobs, "requests", None)
        return not (reqs is not None and reqs.waiting_on([pid]))

    # --- the change ------------------------------------------------------------------------
    async def round(self) -> List[str]:
        """Correct every printer whose correction is due and safe now. Returns their ids."""
        done = []
        for pid in list(self.manager.configs):
            if self.wanted(pid) is None or not self.safe(pid):
                continue
            try:
                async with self._locks(pid):
                    new = self.wanted(pid)  # again under the locks: a start or a send may have come first
                    if new is None or not self.safe(pid):
                        continue
                    await self.correct(pid, new)
                done.append(pid)
            except Exception:  # noqa: BLE001  one printer must not stop the rest
                log.warning("Correcting the model of %s failed", pid, exc_info=True)
        return done

    @contextlib.asynccontextmanager
    async def _locks(self, pid: str):
        """The send lock, then the printer's job lock: the order a send that starts at once takes them in."""
        async with contextlib.AsyncExitStack() as stack:
            lock = self.send_lock() if self.send_lock is not None else None
            if lock is not None:  # none without the job system
                await stack.enter_async_context(lock)
            if self.jobs is not None:
                await stack.enter_async_context(self.jobs.printer_lock(pid))
            yield

    async def correct(self, pid: str, new: str) -> None:
        old = self.manager.configs[pid].model
        self.repo.set_model(pid, new)
        changing = getattr(self.jobs, "changing", set())
        changing.add(pid)  # no new transfer until the new connection is there
        try:
            await self.apply(pid)
        except BaseException:
            # The old connection still runs: the stored model goes back, and nothing says it changed (review N1)
            self.repo.set_model(pid, old)
            raise
        finally:
            changing.discard(pid)
        self.audit("system", "printer_model_corrected", pid, f"{old} -> {new}")
        if self.eventlog is not None:
            self.eventlog.add("info", "printer", Msg("log.ev.model_corrected", old=old, new=new), printer_id=pid,
                              code=CODE)
        self._recent[pid] = (old, new, self.clock())

    def recent(self, pid: str) -> Optional[Tuple[str, str]]:
        """(old, new) when the model was corrected within the last day."""
        r = self._recent.get(pid)
        if r is None or self.clock() - r[2] > SHOW_S:
            return None
        return r[0], r[1]
