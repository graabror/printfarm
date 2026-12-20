"""Settings › Add-ons (docs/design/first-run-and-settings.md, 2c): what can be installed beside printfarm, whether it
is, and the line to run on the printfarm machine to add it.

The app never installs anything: it has no root and no Docker socket. The page itself contacts nothing on the
internet; it asks only the slicer service on the farm's own network whether it answers, and ffmpeg on the machine
itself for its version. Every line per way of
installing comes from app/install_track.py.
"""
from __future__ import annotations

import asyncio
from typing import Any, Callable, Dict, Optional

import httpx
from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app import ffmpeg, install_track, live_view
from app.web import firstrun_web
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


def _streams(live: Any) -> Optional[Dict[str, Any]]:
    """The camera add-on's row for live view: the limit, where it comes from, and how many run now."""
    if live is None:
        return None
    live.forget_limit()  # read afresh for the page
    return {"limit": live.limit(), "source": live.limit_source(), "default": live_view.default_limit(),
            "used": live.busy(), "env": live_view.ENV, "sizes": live_view.sizes()}


def register(app: Any, *, jobs: Any, require: Callable, render: Callable, features: Any, live: Any = None,
             db: Any = None, form_with_csrf: Optional[Callable] = None, audit: Optional[Callable] = None) -> None:

    async def page(request: Request, s: Any, status_code: int = 200, **extra: Any) -> HTMLResponse:
        way = install_track.track()
        return render(request, "admin_addons.html", s, status_code=status_code, way=way,
                      slicer=await _slicer_state_for(jobs), slicing_on=features.on("slicing"), orca_on=gate_on(),
                      add_slicing=install_track.add_slicing(way), camera=await ffmpeg.state(),
                      add_camera=install_track.add_camera(way), has_jobs=jobs is not None, streams=_streams(live),
                      **extra)

    @app.get("/admin/addons", response_class=HTMLResponse)
    async def addons_page(request: Request) -> HTMLResponse:
        s = require(request, "admin")
        return await page(request, s, streams_saved=request.query_params.get("saved") == "streams")

    @app.post("/admin/addons/camera-streams")
    async def save_camera_streams(request: Request) -> Response:
        """The add-on's row: how many cameras may be live at once (PRINTFARM_CAMERA_STREAMS wins when it is set).
        An empty field goes back to the machine's default."""
        s = require(request, "admin")
        if live is None or db is None or form_with_csrf is None:
            return Response(status_code=404)
        data = await form_with_csrf(request, s)
        value = (data.get("streams") or "").strip()
        if value and live_view.parse_limit(value) is None:
            return await page(request, s, status_code=400, streams_error=True, streams_typed=value)
        firstrun_web.save(db, live_view.SETTING, value, s.user.username)
        live.forget_limit()
        if audit is not None:
            audit(request, s, "camera_streams", None, value or "default")
        return RedirectResponse("/admin/addons?saved=streams#camera", status_code=303)
