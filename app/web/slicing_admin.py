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
from app.domain import quality
from app.domain.slicing import (FILAMENT_MODEL, MATERIALS, SLICER_MIN, SlicingError, _model_tags, defaults_for,
                                filament_names, missing_features,
                                load_defaults, load_gui_url, pick_filament, save_defaults, save_gui_url, slicer_model,
                                type_key)
from app.i18n import Msg, Translator
from app.web.flash import set_flash
from app.web.orca import gate_on, gate_port


def register(app: FastAPI, *, jobs: Any, require: Callable[..., Any], render: Callable[..., HTMLResponse],
             forbidden: Callable[[], Exception], tr: Translator, lang_of: Callable[[Request], str]) -> None:
    def svc() -> Any:
        return getattr(jobs, "slicing", None)

    def types() -> List[Dict[str, Any]]:
        """Every model and nozzle in the farm (read-only printers left out). Unknown nozzle: 0.4 mm."""
        seen: Dict[str, Dict[str, Any]] = {}
        for pid, cfg in jobs.manager.configs.items():
            if cfg.read_only:
                continue
            v = jobs.manager.snapshot(pid).get("nozzle_diameter")
            nz = float(v.value) if v.known and v.value else 0.4
            k = type_key(cfg.model, nz)
            seen.setdefault(k, {"key": k, "label": f"{cfg.model} {nz:g}", "model": cfg.model, "vendor": cfg.vendor,
                                "nozzle": nz})
        return sorted(seen.values(), key=lambda m: (m["vendor"], m["model"], m["nozzle"]))

    def own_filament(name: str, vendor: str, model: str) -> bool:
        """A filament profile made for this model: Prusa names the model ("@CORE One", "@Prusa XL"), Bambu writes
        "@BBL"; generic profiles without "@" count too."""
        n = quality.norm(name).lower()
        if "@" not in n:
            return True
        if vendor == "bambu":
            return "@bbl" in n
        tags = _model_tags(model) + (["@xl", "@prusa xl"] if slicer_model(model).startswith("XL") else [])
        if model in FILAMENT_MODEL:
            tags += _model_tags(FILAMENT_MODEL[model])
        return any(n.endswith(t) or (t + " ") in n for t in tags)

    async def page(request: Request, s: Any, *, error: str = "", status_code: int = 200,
                   gui_typed: Any = None) -> HTMLResponse:
        from app.web.quality_web import type_options  # noqa: PLC0415
        sl = svc()
        lang = lang_of(request)
        health, rows, problem = None, [], None
        if sl is not None and sl.enabled:
            try:
                health = await sl.client.health()
                machines = await sl.client.profiles("machine")
                defaults = load_defaults(jobs.db)
                for t in await type_options(sl, types(), lambda k, **kw: tr.t(k, lang, **kw)):
                    fils = await filament_names(sl.client, machines, t["vendor"], t["model"], t["nozzle"],
                                                t["printer"]) if t["printer"] else []
                    d = defaults_for(defaults, t["model"], t["nozzle"])
                    mats = []
                    for mat in MATERIALS:
                        opts = [f for f in fils if mat in f.upper()]
                        if not opts:
                            continue
                        chosen = (d.get("filament") or {}).get(mat)
                        mats.append({"m": mat, "own": [f for f in opts if own_filament(f, t["vendor"], t["model"])],
                                     "other": [f for f in opts if not own_filament(f, t["vendor"], t["model"])],
                                     "chosen": chosen if chosen in opts else "",
                                     "auto": pick_filament(fils, t["vendor"], mat, t["model"], t["nozzle"])})
                    rows.append({**t, "materials": mats, "quality": t["default_quality"],
                                 "exact": t["default_exact"] or ""})
            except httpx.HTTPError as exc:
                problem = tr.t("slice.err.unreachable", lang, error=type(exc).__name__)
        return render(request, "admin_slicer.html", s, status_code=status_code, enabled=bool(sl and sl.enabled),
                      health=health, rows=rows, problem=problem, error=error,
                      too_old=bool(health) and bool(missing_features(health)), slicer_min=SLICER_MIN,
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
        # Per model and nozzle since 1.0.12. A model's entry from before is dropped once its types are saved: the
        # page showed its choices on each type, and they are saved there.
        data: Dict[str, Any] = dict(load_defaults(jobs.db))
        for t in types():
            k = t["key"]
            fils = {mat: str(form.get(f"filament:{k}:{mat}", "")) for mat in MATERIALS}
            data[k] = {"quality": quality.clean_intent(form.get(f"quality:{k}")) or "standard",
                       "process": str(form.get(f"process:{k}", "") or "") or None,
                       "filament": {m: v for m, v in fils.items() if v}}
            data.pop(t["model"], None)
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
