"""Settings › Add-ons (docs/design/first-run-and-settings.md, 2c): what can be installed beside printfarm, whether it
is, and the line to run on the printfarm machine to add it.

The app never installs anything: it has no root and no Docker socket. The page itself contacts nothing on the
internet; it asks only the slicer service on the farm's own network whether it answers, and ffmpeg on the machine
itself for its version. Every line per way of
installing comes from app/install_track.py.
"""
from __future__ import annotations

import asyncio
from typing import Any, Callable, Dict

import httpx
from fastapi import Request
from fastapi.responses import HTMLResponse

from app import ffmpeg, install_track
from app.web.orca import gate_on


async def _slicer_state_for(jobs: Any) -> Dict[str, Any]:
    """Whether the slicer is set up and answers. Anything but a JSON object back counts as not answering."""
    sl = getattr(jobs, "slicing", None) if jobs is not None else None
    if sl is None or not sl.enabled:
        return {"state": "none"}
    try:
        health = await asyncio.wait_for(sl.client.health(), timeout=4.0)
    except (httpx.HTTPError, asyncio.TimeoutError, OSError, ValueError):  # ValueError: an answer that is not JSON
        return {"state": "down"}
    if not isinstance(health, dict):
        return {"state": "down"}
    return {"state": "ok", "version": str(health.get("version") or "")}


def register(app: Any, *, jobs: Any, require: Callable, render: Callable, features: Any) -> None:

    @app.get("/admin/addons", response_class=HTMLResponse)
    async def addons_page(request: Request) -> HTMLResponse:
        s = require(request, "admin")
        way = install_track.track()
        return render(request, "admin_addons.html", s, way=way, slicer=await _slicer_state_for(jobs),
                      slicing_on=features.on("slicing"), orca_on=gate_on(),
                      add_slicing=install_track.add_slicing(way), camera=await ffmpeg.state(),
                      add_camera=install_track.add_camera(way), has_jobs=jobs is not None)
