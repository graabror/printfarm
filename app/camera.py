"""Camera images (phase 5, operator 2026-11-24): still images on request, not a video stream.

- Shown only when someone asks for it: the camera button in the printer panel and the camera icon on the tile.
- Updated every 10 seconds while the image is open. The image is cached per printer, so several people
  watching
  the same printer share one fetch, and a printer that does not answer is not asked more often than every 10
  seconds.
- Read-only production printers get no camera until it has been tested physically (an extra connection to
  the printer can disturb Bambu Handy and Studio).
- How many are fetched at the same time is limited, so 100+ printers do not give a storm of connections.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional

from app.adapters.base import AdapterError, CameraError, NotSupported

REFRESH_S = 10.0
MAX_PARALLEL = 6


@dataclass
class Snapshot:
    data: Optional[bytes]
    mime: Optional[str]
    at: float  # time.time() when the image was fetched
    error: Optional[str] = None  # i18n key


class CameraService:
    def __init__(self, manager: Any, *, ttl_s: float = REFRESH_S - 1.0, clock: Any = time.monotonic) -> None:
        self.manager = manager
        self.ttl_s = ttl_s
        self.clock = clock
        self._cache: Dict[str, tuple] = {}  # pid -> (monotonic, Snapshot)
        self._locks: Dict[str, asyncio.Lock] = {}
        self._sem: Optional[asyncio.Semaphore] = None  # made in the event loop (Python 3.9)

    def available(self, pid: str) -> bool:
        cfg = self.manager.configs.get(pid)
        adapter = self.manager.adapters.get(pid)
        if cfg is None or adapter is None or cfg.read_only:
            return False
        try:
            return bool(adapter.capabilities().camera)
        except Exception:  # noqa: BLE001
            return False

    def _precheck(self, pid: str) -> Optional[str]:
        try:
            r = self.manager.snapshot(pid).get("camera_lan")
        except Exception:  # noqa: BLE001
            return None
        return "camera.err.liveview_off" if (r.known and r.value is False) else None

    async def snapshot(self, pid: str) -> Snapshot:
        if not self.available(pid):
            return Snapshot(None, None, time.time(), "camera.err.unsupported")
        lock = self._locks.setdefault(pid, asyncio.Lock())
        async with lock:
            hit = self._cache.get(pid)
            if hit and self.clock() - hit[0] < self.ttl_s:
                return hit[1]
            snap = await self._fetch(pid)
            self._cache[pid] = (self.clock(), snap)
            return snap

    async def _fetch(self, pid: str) -> Snapshot:
        pre = self._precheck(pid)
        if pre:
            return Snapshot(None, None, time.time(), pre)
        if self._sem is None:
            self._sem = asyncio.Semaphore(MAX_PARALLEL)
        async with self._sem:
            try:
                data, mime = await self.manager.adapters[pid].camera_snapshot()
            except NotSupported:
                return Snapshot(None, None, time.time(), "camera.err.unsupported")
            except CameraError as exc:
                return Snapshot(None, None, time.time(), str(exc) or "camera.err.unreachable")
            except AdapterError:
                return Snapshot(None, None, time.time(), "camera.err.unreachable")
        return Snapshot(data, mime, time.time())
