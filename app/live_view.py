"""Live view from the printer cameras (docs/features/camera-addon.md, "Live view").

- MJPEG over HTTP: the browser gets ``multipart/x-mixed-replace`` JPEG pictures in an ordinary ``<img>``.
- One feed per printer camera, shared by everyone watching it, so the printer sees one connection. It starts with
  the first viewer and stops 15 s after the last one leaves (sooner when another camera needs its place).
- A view ends by itself after 5 minutes; the page then shows the still picture and "Keep watching".
- At most ``limit()`` cameras live at once on the server (``PRINTFARM_CAMERA_STREAMS``, or the add-on's row in
  Settings › Add-ons; default 6, 2 on a Raspberry Pi) and 2 views per session. Past that the page shows the still
  picture, refreshed every 10 s.
- Never for a read-only printer, and never where the camera stills are not offered (``CameraService.available``).
- A camera that breaks is tried again at most every 10 s while someone watches.
- Width and pace: 1280 px at 5 pictures/s, or ``PRINTFARM_CAMERA_LIVE_SIZE``.
- The smaller view (640 px at 2 pictures/s, or ``PRINTFARM_CAMERA_SMALL_SIZE``) for remote sign-ins and phones: a camera watched only by them is read
  small; once someone watches it full size it is read full size, and the small viewers get every picture that
  keeps them at 2 a second.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Dict, Optional, Tuple

from app.adapters.base import AdapterError, CameraError, NotSupported
from app.models import CAMERA_JPEG, camera_kind

ENV = "PRINTFARM_CAMERA_STREAMS"
SETTING = "camera_streams"
PER_SESSION = 2
LINGER_S = 15.0
VIEW_S = 300.0
RETRY_S = 10.0
FIRST_PICTURE_S = 15.0
WIDTH = 1280
FPS = 5.0
SMALL_WIDTH = 640
SMALL_FPS = 2.0
MAX_LIMIT = 64
# Width and pace, "<width>x<pictures a second>" (docs/operations/configuration.md). Width 320-1920, pace 0.5-15.
SIZE_ENV = "PRINTFARM_CAMERA_LIVE_SIZE"
SMALL_SIZE_ENV = "PRINTFARM_CAMERA_SMALL_SIZE"

log = logging.getLogger(__name__)
_WARNED: set = set()


def parse_size(value: str) -> Optional[Tuple[int, float]]:
    """``"1280x5"`` → (1280, 5.0); None when it is not a width 320-1920 and a pace 0.5-15 a second."""
    parts = (value or "").strip().lower().replace(" ", "").split("x")
    if len(parts) != 2:
        return None
    try:
        width, fps = int(parts[0]), float(parts[1])
    except ValueError:
        return None
    if not (320 <= width <= 1920 and 0.5 <= fps <= 15):
        return None
    return width, fps


def _size(env: str, default: Tuple[int, float]) -> Tuple[int, float]:
    raw = os.environ.get(env, "").strip()
    if not raw:
        return default
    got = parse_size(raw)
    if got is None:
        if env not in _WARNED:
            _WARNED.add(env)
            log.warning("%s=%r is not <width 320-1920>x<pictures a second 0.5-15>; using %dx%g", env, raw, *default)
        return default
    return got


def sizes() -> Dict[str, Tuple[int, float]]:
    """The full and the smaller view's width and pace, from the environment or the defaults (1280x5, 640x2)."""
    return {"full": _size(SIZE_ENV, (WIDTH, FPS)), "small": _size(SMALL_SIZE_ENV, (SMALL_WIDTH, SMALL_FPS))}


def on_pi() -> bool:
    """A Raspberry Pi, also inside Docker (where /proc/device-tree is hidden but /proc/cpuinfo is not)."""
    for path in ("/proc/cpuinfo", "/proc/device-tree/model"):
        try:
            if "Raspberry Pi" in Path(path).read_text(errors="replace"):
                return True
        except OSError:
            continue
    return False


_DEFAULT: Dict[str, int] = {}


def default_limit() -> int:
    """6 on a VM or PC, 2 on a Raspberry Pi (operator 2026-12-20, after the measurements in camera-addon.md)."""
    if "n" not in _DEFAULT:
        _DEFAULT["n"] = 2 if on_pi() else 6
    return _DEFAULT["n"]


def parse_limit(value: str) -> Optional[int]:
    """A limit as written in the environment or the form: a whole number 0-64 (0 turns live view off)."""
    value = (value or "").strip()
    if not value.isdigit():
        return None
    n = int(value)
    return n if 0 <= n <= MAX_LIMIT else None


class Refused(Exception):
    """A live view that cannot be given. ``key`` is the i18n key; ``params`` fill it in."""

    def __init__(self, key: str, **params: Any) -> None:
        super().__init__(key)
        self.key, self.params = key, params


@dataclass
class _Feed:
    pid: str
    viewers: int = 0
    picture: Optional[bytes] = None
    seq: int = 0
    error: Optional[str] = None
    started_at: float = 0.0
    task: Optional["asyncio.Task[None]"] = None
    stop_at: Optional[float] = None  # when the last viewer left (it lingers for LINGER_S)
    small: bool = True  # read at the small size: until someone watches it full size
    changed: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass
class Viewer:
    pid: str
    key: Optional[str]  # None: login off, no limit per session
    feed: _Feed
    until: float  # monotonic: when the view ends by itself
    small: bool = False  # remote sign-in or phone: at most SMALL_FPS pictures a second


class LiveService:
    def __init__(self, manager: Any, camera: Any, *, stored_limit: Callable[[], str] = lambda: "",
                 clock: Callable[[], float] = time.monotonic, linger_s: Optional[float] = None,
                 view_s: Optional[float] = None, retry_s: Optional[float] = None,
                 first_picture_s: Optional[float] = None) -> None:
        self.manager = manager
        self.camera = camera
        camera.live_picture = self.live_picture
        self.stored_limit = stored_limit
        self.clock = clock
        self.linger_s = LINGER_S if linger_s is None else linger_s
        self.view_s = VIEW_S if view_s is None else view_s
        self.retry_s = RETRY_S if retry_s is None else retry_s
        self.first_picture_s = FIRST_PICTURE_S if first_picture_s is None else first_picture_s
        self.feeds: Dict[str, _Feed] = {}
        self.sessions: Dict[str, int] = {}
        self._missing: Dict[str, tuple] = {}  # pid -> (monotonic, reason): the ffmpeg look-up is not free
        self._reaper: Optional["asyncio.Task[None]"] = None
        # A feed's task that was stopped and may still be closing its camera connection: the next stream of that
        # camera waits for it (Kvalitet 2, L1: a restart from small to full had two connections open for a moment).
        self._closing: Dict[str, "asyncio.Task[None]"] = {}
        self._limit: Optional[tuple] = None

    # --- the limit -------------------------------------------------------------------------------------------
    def limit_source(self) -> str:
        """``env`` when PRINTFARM_CAMERA_STREAMS decides, ``saved`` for the add-on's row, else ``default``."""
        if parse_limit(os.environ.get(ENV, "")) is not None:
            return "env"
        return "saved" if parse_limit(self.stored_limit()) is not None else "default"

    def limit(self) -> int:
        """Asked for every tile, so kept for 5 s (``forget_limit`` when the add-on's row is saved)."""
        now = self.clock()
        if self._limit is not None and now - self._limit[0] < 5.0:
            return self._limit[1]
        n = next((v for v in (parse_limit(os.environ.get(ENV, "")), parse_limit(self.stored_limit())) if v is not None),
                 None)
        if n is None:
            n = default_limit()
        self._limit = (now, n)
        return n

    def forget_limit(self) -> None:
        self._limit = None

    def live_picture(self, pid: str) -> Optional[bytes]:
        """The newest live picture of ``pid`` while it is live, for a still asked for meanwhile."""
        feed = self.feeds.get(pid)
        return feed.picture if feed is not None else None

    def busy(self) -> int:
        """Cameras live now, not counting those lingering after their last viewer."""
        return sum(1 for f in self.feeds.values() if f.viewers > 0)

    # --- which printers --------------------------------------------------------------------------------------
    def missing(self, pid: str) -> Optional[str]:
        """Why ``pid`` has no live view (an i18n key), or None when it has one. Cached for 30 s."""
        if not self.camera.available(pid):  # read-only, no camera, unknown
            return "camera.err.unsupported"
        hit = self._missing.get(pid)
        now = self.clock()
        if hit and now - hit[0] < 30.0:
            reason = hit[1]
        else:
            try:
                reason = self.manager.adapters[pid].camera_live_missing()
            except Exception:  # noqa: BLE001
                reason = "camera.err.unsupported"
            self._missing[pid] = (now, reason)
        return reason or self.camera.precheck(pid)

    def untried(self, pid: str) -> bool:
        """P1/A1: the port 6000 picture stream, not yet tried on a printer (decision 7). Not said for a simulator."""
        cfg, adapter = self.manager.configs.get(pid), self.manager.adapters.get(pid)
        if cfg is None or adapter is None or cfg.vendor != "bambu" or camera_kind("bambu", cfg.model) != CAMERA_JPEG:
            return False
        try:
            return not adapter.capabilities().extra.get("simulated")
        except Exception:  # noqa: BLE001
            return False

    def available(self, pid: str) -> bool:
        return self.limit() > 0 and self.missing(pid) is None

    # --- viewers ---------------------------------------------------------------------------------------------
    def refusal(self, pid: str, key: Optional[str]) -> Optional[Refused]:
        """Why one more viewer of ``pid`` would be refused now, or None. The one place that decides it, for the
        stream and for ``/live/state`` alike. ``key`` None: no limit per session (login off, where every device
        behind one NAT or proxy shares an address); the limit for the server still holds."""
        reason = self.missing(pid)
        if reason:
            return Refused(reason)
        limit = self.limit()
        if limit <= 0:
            return Refused("camera.live.off")
        if key is not None and self.sessions.get(key, 0) >= PER_SESSION:
            return Refused("camera.live.session", n=PER_SESSION)
        feed = self.feeds.get(pid)
        if (feed is None or feed.viewers == 0) and self.busy() >= limit:
            return Refused("camera.live.busy", used=self.busy(), limit=limit)
        return None

    def join(self, pid: str, key: Optional[str], small: bool = False) -> Viewer:
        """A place for one viewer, or ``Refused``. Nothing waits here; the pictures come in ``pictures``."""
        refused = self.refusal(pid, key)
        if refused is not None:
            raise refused
        limit = self.limit()
        feed = self.feeds.get(pid)
        if feed is None or feed.viewers == 0:
            if feed is None:
                for other in [f for f in self.feeds.values() if f.viewers == 0]:  # a lingering one gives way
                    if len(self.feeds) < limit:
                        break
                    self._stop(other)
                feed = self.feeds[pid] = _Feed(pid)
        if feed.small and not small:  # read it full size from now on; a running small stream starts again
            feed.small = False
            self._cancel(feed)
            feed.task = None
        feed.viewers += 1
        feed.stop_at = None
        if key is not None:
            self.sessions[key] = self.sessions.get(key, 0) + 1
        if feed.task is None or feed.task.done():
            feed.error = None
            feed.task = asyncio.ensure_future(self._run(feed))
        self._ensure_reaper()
        return Viewer(pid, key, feed, self.clock() + self.view_s, small)

    def leave(self, viewer: Viewer) -> None:
        feed = viewer.feed
        if feed.viewers > 0:
            feed.viewers -= 1
            if feed.viewers == 0:
                feed.stop_at = self.clock()
        if viewer.key is None:
            return
        n = self.sessions.get(viewer.key, 0) - 1
        if n > 0:
            self.sessions[viewer.key] = n
        else:
            self.sessions.pop(viewer.key, None)

    async def pictures(self, viewer: Viewer) -> AsyncIterator[bytes]:
        """The viewer's pictures as they come, until the view's time is up or the camera fails before its first
        picture. The caller calls ``leave`` afterwards (in a ``finally``)."""
        feed, seen, sent = viewer.feed, -1, None
        first_by = self.clock() + self.first_picture_s
        gap = 0.9 / sizes()["small"][1] if viewer.small else 0.0
        while self.clock() < viewer.until:
            if feed.picture is not None and feed.seq != seen:
                seen = feed.seq
                if sent is not None and self.clock() - sent < gap:
                    continue  # a small view of a camera read full size: not more than SMALL_FPS a second
                sent = self.clock()
                yield feed.picture
                continue
            if feed.picture is None and (feed.error or self.clock() > first_by):
                return
            feed.changed.clear()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(feed.changed.wait(), min(1.0, max(0.05, viewer.until - self.clock())))

    def error(self, pid: str) -> Optional[str]:
        feed = self.feeds.get(pid)
        return feed.error if feed is not None else None

    # --- the feed ----------------------------------------------------------------------------------------------
    async def _run(self, feed: _Feed) -> None:
        """Reads the camera while someone watches; tries again at most every ``retry_s``."""
        prev = self._closing.pop(feed.pid, None)
        if prev is not None and prev is not asyncio.current_task():
            await asyncio.gather(prev, return_exceptions=True)  # its camera connection is closed first
        while True:
            feed.started_at = self.clock()
            source = None
            lock = self.camera.lock(feed.pid)  # not while a still is being fetched from the same camera
            await lock.acquire()
            held = True
            try:
                width, fps = sizes()["small" if feed.small else "full"]
                source = self.manager.adapters[feed.pid].camera_live(width, fps)
                async for picture in source:
                    feed.picture, feed.error = picture, None
                    feed.seq += 1
                    feed.changed.set()
                    if held:
                        held = False
                        lock.release()  # from the first picture on, a still is this picture (CameraService)
                feed.error = "camera.err.unreachable"  # the stream ended
            except asyncio.CancelledError:
                raise
            except NotSupported:
                feed.error = "camera.err.unsupported"
            except CameraError as exc:
                feed.error = str(exc) or "camera.err.unreachable"
            except (AdapterError, OSError, KeyError):
                feed.error = "camera.err.unreachable"
            finally:
                try:
                    if source is not None:
                        with contextlib.suppress(Exception):
                            await source.aclose()  # closed before a still may use the camera
                finally:
                    if held:
                        lock.release()
            feed.picture = None  # an old picture is not shown as live
            feed.changed.set()
            if feed.viewers == 0:
                return
            await asyncio.sleep(max(0.0, self.retry_s - (self.clock() - feed.started_at)))
            if feed.viewers == 0:
                return

    def _cancel(self, feed: _Feed) -> None:
        if feed.task is not None and not feed.task.done():
            feed.task.cancel()
            self._closing[feed.pid] = feed.task

    def _stop(self, feed: _Feed) -> None:
        self._cancel(feed)
        self.feeds.pop(feed.pid, None)

    def sweep(self) -> None:
        """Stops the feeds whose last viewer left ``linger_s`` ago."""
        now = self.clock()
        for feed in list(self.feeds.values()):
            if feed.viewers == 0 and (feed.stop_at is None or now - feed.stop_at >= self.linger_s):
                self._stop(feed)

    def _ensure_reaper(self) -> None:
        if self._reaper is None or self._reaper.done():
            self._reaper = asyncio.ensure_future(self._reap())

    async def _reap(self) -> None:
        while self.feeds:
            await asyncio.sleep(1.0)
            self.sweep()

    async def close(self) -> None:
        for feed in list(self.feeds.values()):
            self._stop(feed)
        if self._reaper is not None:
            self._reaper.cancel()
