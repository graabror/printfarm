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
from typing import Dict, Optional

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
