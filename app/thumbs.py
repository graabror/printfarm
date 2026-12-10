"""The image of the file being printed, fetched from the printer (K1, operator 2026-11-24).

Jobs sent from the app have the image in the archive. For prints started outside the app (Bambu Studio, the
screen, Prusa Connect) the image is fetched from the printer itself:
- Bambu: the plate image in the 3mf file on the printer's storage, over FTPS (read only, only the parts
  needed).
- Prusa: the thumbnail PrusaLink gives for the active job (``file.refs.thumbnail``).

Applies to all printers, also read-only ones (operator 2026-11-24): the app only fetches, it never sends
anything. One fetch per job. If it fails, it is tried again at the earliest after ``RETRY_S``. The images are
stored on disk with a key made from printer, job name, file and plate, so they survive a restart and are
shared by everyone watching the wall.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Set

from app.adapters.base import AdapterError, NotSupported

log = logging.getLogger(__name__)

RETRY_S = 600.0
MAX_PARALLEL = 3
MAX_BYTES = 2 * 1024 * 1024
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
WITH_JOB = ("PREPARING", "PRINTING", "PAUSED", "FINISHED")


class JobThumbs:
    def __init__(self, manager: Any, cache_dir: Path, *, clock: Callable[[], float] = time.monotonic,
                 on_ready: Optional[Callable[[str], None]] = None) -> None:
        self.manager = manager
        self.dir = Path(cache_dir)
        self.clock = clock
        self.on_ready = on_ready
        self._failed: Dict[str, float] = {}
        self._running: Set[str] = set()
        self._have: Set[str] = set()  # images known to be on disk: no file check per tile (performance review N2)
        self._sem: Optional[asyncio.Semaphore] = None

    @staticmethod
    def _value(view: Dict[str, Any], name: str) -> Any:
        f = view["fields"].get(name) or {}
        return f.get("value") if f.get("known") else None

    def key(self, view: Dict[str, Any]) -> Optional[str]:
        """Key for the job the printer shows now, or None (no job, or unknown)."""
        if self._value(view, "state") not in WITH_JOB:
            return None
        name = self._value(view, "job_name")
        if not name:
            return None
        raw = "|".join(str(x) for x in (view["id"], name, self._value(view, "job_file") or "", self._value(view, "plate") or ""))
        return hashlib.sha256(raw.encode()).hexdigest()[:24]

    def path(self, key: str) -> Path:
        return self.dir / f"{key}.png"

    def url_for(self, view: Dict[str, Any]) -> Optional[str]:
        """The address of the image once it has been fetched. Otherwise the fetch is started in the background,
        and None is returned.
        """
        k = self.key(view)
        if k is None:
            return None
        if k in self._have or self.path(k).exists():
            self._have.add(k)
            return f"/api/printers/{view['id']}/job-thumb.png?k={k}"
        self._schedule(view, k)
        return None

    def _schedule(self, view: Dict[str, Any], k: str) -> None:
        if k in self._running or (k in self._failed and self.clock() - self._failed[k] < RETRY_S):
            return
        if view.get("connection") != "CONNECTED":
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._running.add(k)
        loop.create_task(self._fetch(view["id"], k, self._value(view, "job_file"), self._value(view, "job_name"),
                                     self._value(view, "plate")))

    async def _fetch(self, pid: str, k: str, job_file: Optional[str], job_name: Optional[str],
                     plate: Optional[int]) -> None:
        if self._sem is None:
            self._sem = asyncio.Semaphore(MAX_PARALLEL)
        data: Optional[bytes] = None
        try:
            async with self._sem:
                adapter = self.manager.adapters.get(pid)
                if adapter is not None:
                    data = await adapter.job_thumbnail(job_file, job_name, plate)
        except NotSupported:
            data = None
        except (AdapterError, OSError, asyncio.TimeoutError) as exc:
            log.info("Printer %s: the image of the file was not fetched (%s)", pid, type(exc).__name__)
            data = None
        except Exception as exc:  # noqa: BLE001  an image is decoration; errors here must never stop the app
            log.warning("Printer %s: unexpected error while fetching the image (%s)", pid, type(exc).__name__)
            data = None
        finally:
            self._running.discard(k)
        if not data or data[:8] != PNG_MAGIC or len(data) > MAX_BYTES:
            self._failed[k] = self.clock()
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path(k).with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(self.path(k))
        self._failed.pop(k, None)
        if self.on_ready:
            self.on_ready(pid)

    def prune(self, max_age_s: float = 7 * 86400) -> int:
        """Delete images older than a week and forget old errors (review 2026-11-25, finding 40). Called every
        night.
        """
        n = 0
        self._have.clear()
        cutoff = time.time() - max_age_s
        if self.dir.is_dir():
            for p in self.dir.glob("*.png"):
                try:
                    if p.stat().st_mtime < cutoff:
                        p.unlink()
                        n += 1
                except OSError:
                    pass
        now = self.clock()
        for k in [k for k, t in self._failed.items() if now - t > RETRY_S]:
            self._failed.pop(k, None)
        return n
