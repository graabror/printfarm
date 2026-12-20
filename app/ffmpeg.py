"""ffmpeg, which turns the video from X1, H2 and P2S cameras into a picture (docs/features/camera-addon.md).

printfarm does not ship it. It is looked for in this order:

1. ``PRINTFARM_FFMPEG``: a file the administrator chose. When it is set, only that file is used, so that a wrong path is
   seen and not hidden by another ffmpeg.
2. ``/opt/addons/ffmpeg``: the camera add-on in Docker (the folder ``addons`` beside compose.yaml, mounted read-only).
3. ``ffmpeg`` on the path: Linux's own package.
"""
from __future__ import annotations

import asyncio
import os
import re
import shutil
from pathlib import Path
from typing import AsyncIterator, Dict, List, Optional

ENV = "PRINTFARM_FFMPEG"
ADDON = Path("/opt/addons/ffmpeg")


def _runnable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def find() -> Optional[str]:
    """The ffmpeg to use, or None when there is none."""
    chosen = os.environ.get(ENV, "").strip()
    if chosen:
        return chosen if _runnable(Path(chosen)) else None
    if _runnable(ADDON):
        return str(ADDON)
    return shutil.which("ffmpeg")


async def state() -> Dict[str, str]:
    """For Settings › Add-ons: ``none``, ``down`` (there, or named by PRINTFARM_FFMPEG, but it does not run) or ``ok``
    with the version. Runs ``ffmpeg -version`` once, on the machine itself."""
    path = find()
    if path is None:
        chosen = os.environ.get(ENV, "").strip()
        return {"state": "down", "path": chosen} if chosen else {"state": "none"}
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(path, "-hide_banner", "-version", stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), 5.0)
    except (OSError, asyncio.TimeoutError):
        if proc is not None and proc.returncode is None:
            proc.kill()
            await proc.wait()
        return {"state": "down", "path": path}
    m = re.match(rb"ffmpeg version ([\w.+~:-]{1,60})", out)
    if proc.returncode != 0 or not m:
        return {"state": "down", "path": path}
    return {"state": "ok", "path": path, "version": m.group(1).decode()}


MAX_PICTURE = 4 * 1024 * 1024


def live_args(ffmpeg: str, url: str, width: int, fps: float) -> List[str]:
    """The live view's ffmpeg (docs/features/camera-addon.md, "Live view"): the camera's H.264 from the app's RTSP
    proxy (no access code in ``url``), out as JPEG pictures at most ``width`` wide and ``fps`` a second, in ffmpeg's
    multipart format, which gives the size of every picture."""
    return [ffmpeg, "-hide_banner", "-loglevel", "error", "-rtsp_transport", "tcp", "-i", url, "-an",
            "-vf", f"fps={fps:g},scale='min({int(width)},iw)':-2", "-c:v", "mjpeg", "-q:v", "5", "-f", "mpjpeg",
            "pipe:1"]


async def read_mpjpeg(reader: asyncio.StreamReader, timeout_s: float) -> AsyncIterator[bytes]:
    """The JPEG pictures of ffmpeg's ``mpjpeg`` output: a boundary, headers with Content-length, then the picture.
    Ends when ffmpeg ends; ``asyncio.TimeoutError`` when no picture comes within ``timeout_s``."""
    while True:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout_s)
        except asyncio.IncompleteReadError:
            return
        except asyncio.LimitOverrunError:
            raise ValueError("mpjpeg header too long")
        m = re.search(rb"content-length:\s*(\d+)", head, re.I)
        if not m or not 0 < int(m.group(1)) <= MAX_PICTURE:
            raise ValueError("mpjpeg part without a size")
        try:
            data = await asyncio.wait_for(reader.readexactly(int(m.group(1))), timeout_s)
        except asyncio.IncompleteReadError:
            return
        if data[:2] == b"\xff\xd8":
            yield data
