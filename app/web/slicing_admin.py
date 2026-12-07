"""Settings → Slicing (docs/features/slicing.md, part 4d): status of the slicer service, default choices per model
and upload of own profiles. Administrator only.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.datastructures import UploadFile

from app.auth import csrf_ok
from app.domain.slicing import (MATERIALS, SlicingError, load_defaults, load_gui_url, pick_filament, pick_printer,
                                pick_process, save_defaults, save_gui_url)
from app.i18n import Msg, Translator
from app.web.flash import set_flash
from app.web.orca import gate_on, gate_port


def register(app: FastAPI, *, jobs: Any, require: Callable[..., Any], render: Callable[..., HTMLResponse],
             forbidden: Callable[[], Exception], tr: Translator, lang_of: Callable[[Request], str]) -> None:
    def svc() -> Any:
        return getattr(jobs, "slicing", None)

    def models() -> List[Dict[str, Any]]:
        seen: Dict[str, Dict[str, Any]] = {}
        for pid, cfg in jobs.manager.configs.items():
            if cfg.read_only:
                continue
            v = jobs.manager.snapshot(pid).get("nozzle_diameter")
            nz = float(v.value) if v.known and v.value else 0.4
            seen.setdefault(cfg.model, {"model": cfg.model, "vendor": cfg.vendor, "nozzle": nz})
        return sorted(seen.values(), key=lambda m: (m["vendor"], m["model"]))

    async def page(request: Request, s: Any, *, error: str = "", status_code: int = 200,
                   gui_typed: Any = None) -> HTMLResponse:
        sl = svc()
        lang = lang_of(request)
        health, rows, problem = None, [], None
        if sl is not None and sl.enabled:
            try:
                health = await sl.client.health()
                machines = await sl.client.profiles("machine")
                defaults = load_defaults(jobs.db)
                for m in models():
                    printer = pick_printer(machines, m["vendor"], m["model"], m["nozzle"])
                    procs = await sl.client.profiles("process", printer) if printer else []
                    fils = await sl.client.profiles("filament", printer) if printer else []
                    d = defaults.get(m["model"]) or {}
                    rows.append({**m, "printer": printer, "processes": procs,
                                 "process": d.get("process") or (pick_process(procs, m["model"], m["nozzle"]) if procs else None),
                                 "materials": [{"m": mat, "options": [f for f in fils if mat in f.upper()],
                                                "chosen": (d.get("filament") or {}).get(mat)
                                                or pick_filament(fils, m["vendor"], mat, m["model"])} for mat in MATERIALS]})
            except httpx.HTTPError as exc:
                problem = tr.t("slice.err.unreachable", lang, error=type(exc).__name__)
        return render(request, "admin_slicer.html", s, status_code=status_code, enabled=bool(sl and sl.enabled),
                      health=health, rows=rows, problem=problem, error=error,
                      gui_url=load_gui_url(jobs.db) if gui_typed is None else gui_typed,
                      gate_on=gate_on(), gate_port=gate_port(),
                      exchange=sl.exchange.status() if sl is not None and getattr(sl, "exchange", None) is not None
                      else {"configured": False},
                      mirror=sl.mirror.last if sl is not None and getattr(sl, "mirror", None) is not None else None)

    @app.get("/admin/slicer", response_class=HTMLResponse)
    async def admin_slicer(request: Request) -> HTMLResponse:
        return await page(request, require(request, "admin"))

    @app.post("/admin/slicer/defaults")
    async def admin_slicer_defaults(request: Request) -> Response:
        s = require(request, "admin")
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        data: Dict[str, Any] = {}
        for m in models():
            proc = str(form.get(f"process:{m['model']}", "") or "")
            fils = {mat: str(form.get(f"filament:{m['model']}:{mat}", "")) for mat in MATERIALS}
            data[m["model"]] = {"process": proc or None, "filament": {k: v for k, v in fils.items() if v}}
        save_defaults(jobs.db, data, s.user.username)
        return set_flash(RedirectResponse("/admin/slicer", status_code=303), Msg("flash.saved"))

    @app.post("/admin/slicer/gui")
    async def admin_slicer_gui(request: Request) -> Response:
        """The address of the full OrcaSlicer in the browser (optional). Empty clears it."""
        s = require(request, "admin")
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        typed = str(form.get("gui_url", ""))[:400]
        try:
            save_gui_url(jobs.db, typed, s.user.username)
        except SlicingError as exc:
            return await page(request, s, error=tr.text(exc.msg, lang_of(request)), status_code=400, gui_typed=typed)
        return set_flash(RedirectResponse("/admin/slicer", status_code=303), Msg("flash.saved"))

    @app.post("/admin/slicer/profile")
    async def admin_slicer_profile(request: Request) -> Response:
        s = require(request, "admin")
        form = await request.form(max_files=1, max_fields=5)
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        up = form.get("file")
        sl = svc()
        if sl is None or not sl.enabled or not isinstance(up, UploadFile):
            return await page(request, s, error=tr.t("slice.err.not_configured", lang_of(request)), status_code=400)
        try:
            res = await sl.client.upload_profile(up.filename or "profil.json", await up.read(2 << 20))
        except SlicingError as exc:
            return await page(request, s, error=tr.text(exc.msg, lang_of(request)), status_code=400)
        except httpx.HTTPError as exc:
            return await page(request, s, error=tr.t("slice.err.unreachable", lang_of(request), error=type(exc).__name__),
                              status_code=502)
        return set_flash(RedirectResponse("/admin/slicer", status_code=303),
                         Msg("flash.profile_uploaded", name=res.get("name", "")))
