"""K11: "Print" on a file that is on the printer. The file is fetched to the archive in the background, with
progress.

PrusaLink sends only about 20 KB/s while the printer is printing (CORE One 2026-11-26: 13.9 MB took 707 s), so
the fetch cannot be done while the browser waits for an answer. The panel asks for the progress and opens the
file in the archive when it has been fetched. The start itself goes the ordinary way (model and nozzle, plate
confirmation and observed start).

- Read only on the printer: nothing is sent or started.
- One fetch per printer at a time, and at most ``MAX_RUNNING`` at the same time in the whole farm.
- A fetch that stands without progress for ``STALL_S`` is cancelled. Finished fetches are forgotten after
  ``KEEP_S``.
"""
from __future__ import annotations

import asyncio
import itertools
import logging
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from app.i18n import Msg

log = logging.getLogger(__name__)

MAX_RUNNING = 4
STALL_S = 180.0  # no new bytes in 3 minutes: cancel
KEEP_S = 3600.0


class FetchError(Exception):
    def __init__(self, msg: Msg) -> None:
        super().__init__(msg.key)
        self.msg = msg


@dataclass
class Fetch:
    id: int
    printer_id: str
    name: str
    display: str
    user: str
    state: str = "running"  # running | done | failed
    got: int = 0
    total: Optional[int] = None
    file_id: Optional[int] = None
    error: Optional[Msg] = None
    started: float = field(default_factory=time.monotonic)
    last_progress: float = field(default_factory=time.monotonic)
    ended: Optional[float] = None

    def to_dict(self, text: Callable[[Msg], str]) -> Dict[str, Any]:
        return {"id": self.id, "printer_id": self.printer_id, "name": self.name, "display": self.display,
                "state": self.state, "got": self.got, "total": self.total,
                "pct": round(100 * self.got / self.total) if self.total else None,
                "elapsed_s": round((self.ended or time.monotonic()) - self.started),
                "file_id": self.file_id, "error": text(self.error) if self.error else None}


class PrinterFileFetches:
    def __init__(self, manager: Any, archive: Any, *, audit: Optional[Callable[..., None]] = None) -> None:
        self.manager = manager
        self.archive = archive
        self.audit = audit or (lambda *a, **k: None)
        self.fetches: Dict[int, Fetch] = {}
        self._ids = itertools.count(1)
        self._tasks: Dict[int, "asyncio.Task[None]"] = {}

    def _prune(self) -> None:
        now = time.monotonic()
        for fid, f in list(self.fetches.items()):
            if f.ended is not None and now - f.ended > KEEP_S:
                self.fetches.pop(fid, None)

    def running_for(self, pid: str) -> Optional[Fetch]:
        return next((f for f in self.fetches.values() if f.printer_id == pid and f.state == "running"), None)

    def for_printer(self, pid: str) -> Optional[Fetch]:
        """The latest fetch for the printer (running first), for the panel."""
        self._prune()
        mine = [f for f in self.fetches.values() if f.printer_id == pid]
        return max(mine, key=lambda f: (f.state == "running", f.id)) if mine else None

    def start(self, pid: str, name: str, display: str, user: str) -> Fetch:
        self._prune()
        cfg = self.manager.configs.get(pid)
        adapter = self.manager.adapters.get(pid)
        if cfg is None or adapter is None or not adapter.capabilities().extra.get("files"):
            raise FetchError(Msg("printer_files.err.unsupported"))
        if cfg.read_only:
            raise FetchError(Msg("job.block.read_only"))
        if not name or len(name) > 300 or "/" in name.strip("/"):
            raise FetchError(Msg("printer_files.err.download"))
        if self.running_for(pid) is not None:
            raise FetchError(Msg("printer_files.err.busy"))
        if sum(1 for f in self.fetches.values() if f.state == "running") >= MAX_RUNNING:
            raise FetchError(Msg("printer_files.err.many"))
        f = Fetch(next(self._ids), pid, name, (display or name)[:300], user)
        self.fetches[f.id] = f
        self._tasks[f.id] = asyncio.get_running_loop().create_task(self._run(f))
        return f

    async def _run(self, f: Fetch) -> None:
        tmpdir = Path(tempfile.mkdtemp(prefix="pf-printer-", dir=str(self.archive.files_dir)))
        loop = asyncio.get_running_loop()

        def progress(got: int, total: Optional[int]) -> None:  # can be called from a thread (FTPS)
            def apply() -> None:
                if got > f.got:
                    f.last_progress = time.monotonic()
                f.got, f.total = got, total
            loop.call_soon_threadsafe(apply)

        try:
            tmp = tmpdir / "fil"
            dl = asyncio.ensure_future(self.manager.adapters[f.printer_id].download_file(
                f.name, str(tmp), self.archive.max_file_bytes, progress))
            while not dl.done():
                await asyncio.wait({dl}, timeout=5.0)
                if not dl.done() and time.monotonic() - f.last_progress > STALL_S:
                    dl.cancel()
                    raise FetchError(Msg("printer_files.err.stalled"))
            size = dl.result()
            f.got = size
            f.total = f.total or size
            f.file_id = await asyncio.to_thread(self.archive.add, tmp, f.display, f.user, None)
            f.state = "done"
            self.audit(f.user, "printer_file_fetch", f.printer_id, f.name[:100])
        except FetchError as exc:
            f.state, f.error = "failed", exc.msg
        except asyncio.CancelledError:
            f.state, f.error = "failed", Msg("printer_files.err.download")
            raise
        except Exception as exc:  # noqa: BLE001  shown as text in the panel
            messages = getattr(exc, "messages", None)  # ArchiveError
            f.state, f.error = "failed", messages[0] if messages else Msg("printer_files.err.download")
            log.info("The file from %s was not fetched (%s)", f.printer_id, type(exc).__name__)
        finally:
            f.ended = time.monotonic()
            self._tasks.pop(f.id, None)
            shutil.rmtree(tmpdir, ignore_errors=True)

    async def stop(self) -> None:
        for t in list(self._tasks.values()):
            t.cancel()
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)
