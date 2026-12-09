"""The app as a print host for OrcaSlicer on a PC, and "Open in OrcaSlicer" (docs/features/slicer-link.md).

OrcaSlicer sends a file as it would to an OctoPrint server: ``GET …/api/version`` to test the connection and
``POST …/api/files/local`` with the file. The file goes into the archive through the same check as any upload.
With "upload and print" the app also sends it to a free printer of the model in the address, through the queue
and with every check a send from the app has. Nothing here talks to a printer, and no answer names one.

The other way: a button in the app makes an address that is good once and for a short time, and hands it to
OrcaSlicer on the PC with an ``orcaslicer://`` link. OrcaSlicer fetches the file itself, without a session.
"""
from __future__ import annotations

import asyncio
import io
import json
import re
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import FastAPI, Request
from starlette.datastructures import UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response

from app import __version__
from app.auth import LoginLimiter, csrf_ok
from app.domain.archive import ArchiveError
from app.domain.hostkeys import SHARED, HostKeys
from app.domain.jobs import JobError
from app.domain.requests import RequestError
from app.domain.slicing import slicer_model
from app.i18n import Msg
from app.web.orca import Tickets, host_name

BASE = "/print-host"
SETUP = "/settings/slicer-link"
FETCH_TTL_S = 120.0
ROLE = "operator"
SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def model_slug(model: str) -> str:
    """The model as it stands in an address: "CORE One L" → "core-one-l"."""
    return re.sub(r"[^a-z0-9]+", "-", model.lower()).strip("-")


def profile_for(vendor: str, model: str, nozzle: float, url: str, key: str) -> Dict[str, Any]:
    """A printer profile OrcaSlicer imports (File, Import, Import Configs): its own profile for the model with the
    app as the print host. The fields are the ones OrcaSlicer 2.5.3 writes when the same is set up by hand."""
    base = ("Bambu Lab " if vendor == "bambu" else "Prusa ") + f"{slicer_model(model)} {nozzle:g} nozzle"
    name = f"printfarm {model} {nozzle:g} nozzle"
    out: Dict[str, Any] = {"from": "User", "inherits": base, "name": name, "printer_settings_id": name,
                           "host_type": "octoprint", "print_host": url, "printhost_apikey": key,
                           "version": "2.0.0.0"}
    if vendor == "bambu":
        out["bbl_use_printhost"] = "1"  # "Use 3rd-party print host": the send goes to the app, not Bambu's own road
    return out


def host_of(header: str) -> str:
    """The Host header as it can stand in an address the app hands out: a plain name or number and, at most, a
    port. Empty for anything else, so that nothing a client puts after the name ends up in a profile or a link."""
    h = (header or "").strip()
    name = host_name(h)
    rest = h[len(name):] if name else "x"
    return h if re.fullmatch(r"(:\d{1,5})?", rest) else ""


def safe_name(name: str) -> str:
    """A file name that can stand in an address as it is. OrcaSlicer reads the file type from its end."""
    return SAFE_NAME.sub("_", Path(name).name).strip("._")[:120] or "file"


def register(app: FastAPI, *, db: Any, jobs: Any, auth: Any, access: Any, require: Callable[..., Any],
             render: Callable[..., HTMLResponse], audit: Callable[..., None], tr: Any,
             lang_of: Callable[[Request], str], err_text: Callable[[Exception, str], str],
             forbidden: Callable[[], Exception], scheme_of: Callable[[Request], str], box: Any = None) -> HostKeys:
    keys = HostKeys(db, box)
    archive = jobs.archive
    wrong = LoginLimiter(max_failures=10, lockout_s=60.0)
    tickets = Tickets(ttl_s=FETCH_TTL_S)

    def models() -> Dict[str, str]:
        """slug → model, for the models the farm has."""
        return {model_slug(c.model): c.model for c in jobs.manager.configs.values() if c.model}

    def profile_rows() -> List[Dict[str, Any]]:
        """One row per model and nozzle the farm has: 0.4 mm when no printer of the model has reported its own."""
        seen: Dict[Tuple[str, float], str] = {}
        for pid, c in jobs.manager.configs.items():
            if not c.model:
                continue
            nz = jobs.manager.snapshot(pid).get("nozzle_diameter")
            val = float(nz.value) if nz is not None and getattr(nz, "known", False) and nz.value else 0.4
            seen.setdefault((c.model, val), c.vendor)
        return [{"model": m, "nozzle": nz, "vendor": v, "slug": model_slug(m), "id": f"{model_slug(m)}-{nz:g}"}
                for (m, nz), v in sorted(seen.items())]

    def local_only(request: Request) -> Optional[Response]:
        if access.is_remote(access.client_ip(request)) or access.forwarded_unverified(request):
            return PlainTextResponse("The slicer link answers on the local network only.", status_code=403)
        return None

    def person(request: Request) -> Any:
        """The user name behind the key in the request, or the answer to give instead."""
        far = local_only(request)
        if far is not None:
            return far
        addr = access.client_ip(request)
        if wrong.blocked("host-key", addr):
            return PlainTextResponse("Too many wrong keys. Wait a minute.", status_code=429)
        name = keys.owner(request.headers.get("x-api-key", ""))
        if name is not None and (name == SHARED or name.startswith("device:")):
            if access.mode == "all":  # made while login was off: not good once everyone has to log in
                name = None
        elif name is not None:
            u = next((u for u in auth.users() if u.username == name), None)
            if u is None or not u.active or not u.has_role(ROLE):
                name = None
        if name is None:
            wrong.failure("host-key", addr)
            return PlainTextResponse("The key is not known. Make one in the app: Settings, Slicer link.", status_code=401)
        return name

    def log(request: Request, user: str, action: str, target: Optional[str], detail: Optional[str]) -> None:
        auth.audit(user, action, target, detail, device="orcaslicer", origin=f"local:{access.client_ip(request)}")

    # --- the print host -----------------------------------------------------------------------------
    async def version(request: Request, slug: str = "") -> Response:
        who = person(request)
        if isinstance(who, Response):
            return who
        if slug and slug not in models():
            return PlainTextResponse("No printer model has this address.", status_code=404)
        # OrcaSlicer accepts the test when the text starts with "OctoPrint"
        return JSONResponse({"api": "0.1", "server": __version__, "text": f"OctoPrint API of printfarm {__version__}"})

    async def upload(request: Request, slug: str = "") -> Response:
        who = person(request)
        if isinstance(who, Response):
            return who
        user: str = who
        lang = lang_of(request)
        model = models().get(slug) if slug else None
        if slug and model is None:
            return PlainTextResponse("No printer model has this address.", status_code=404)
        limit = archive.max_file_bytes
        raw = request.headers.get("content-length", "")
        if not raw.isdigit():
            return PlainTextResponse("Length required", status_code=411)
        if int(raw) > limit + (1 << 20):
            return PlainTextResponse(tr.t("job.err.too_large", lang), status_code=413)
        form = await request.form(max_files=1, max_fields=10)
        up = form.get("file")
        if not isinstance(up, UploadFile) or not up.filename:
            return PlainTextResponse("No file in the upload.", status_code=400)
        name = Path(up.filename.replace("\\", "/")).name
        tmpdir = Path(tempfile.mkdtemp(prefix="pf-upload-", dir=str(archive.files_dir)))
        try:
            tmp = tmpdir / "fil"

            def receive() -> int:
                written = 0
                with open(tmp, "wb") as out:
                    while True:
                        chunk = up.file.read(1024 * 1024)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > limit:
                            raise ArchiveError(Msg("job.err.too_large"))
                        out.write(chunk)
                return archive.add(tmp, name, user)

            fid = await asyncio.to_thread(receive)
        except ArchiveError as exc:
            return PlainTextResponse(err_text(exc, lang), status_code=400)
        finally:
            await up.close()
            shutil.rmtree(tmpdir, ignore_errors=True)
        log(request, user, "slicer_link.upload", str(fid), name[:120])
        done = {"files": {"local": {"name": name, "origin": "local"}}, "done": True, "file_id": fid}
        if str(form.get("print", "")).lower() != "true":
            return JSONResponse(done, status_code=201)
        # "Upload and print": the same road as "Print" in the app with "any free printer". What a person would
        # have to confirm in the app is not confirmed here: the file stays in the archive and the answer says why.
        kept = tr.t("slicer_link.kept", lang)
        plate = str(form.get("plateindex", "1")).strip() or "1"
        if plate not in ("0", "1"):
            return PlainTextResponse(f"{kept} {tr.t('slicer_link.err.plate', lang, n=plate[:4])}", status_code=409)
        try:
            async with app.state.send_lock():  # as the print dialog: the pick and the send with nothing between
                plan = app.state.plan_send({"file_id": fid, "mode": "any", "model": model, "copies": "1"}, user)
                if not plan["ok"] or plan["blocked"] or any(w["warnings"] for w in plan["ok"]):
                    why = (plan["blocked"][0]["reason"] if plan["blocked"]
                           else next((w["warnings"][0] for w in plan["ok"] if w["warnings"]), Msg("send.err.none_free")))
                    raise RequestError(why)
                ids = app.state.do_send(plan, user, source="slicer")
        except (RequestError, JobError) as exc:
            return PlainTextResponse(f"{kept} {tr.t('slicer_link.err.not_sent', lang, reason=err_text(exc, lang))}",
                                     status_code=409)
        log(request, user, "slicer_link.print", str(fid), f"request {ids[0]} {plan['ok'][0]['name']}" if ids else None)
        done["request_id"] = ids[0] if ids else None
        return JSONResponse(done, status_code=201)

    @app.get(BASE + "/api/version")
    async def host_version(request: Request) -> Response:
        return await version(request)

    @app.post(BASE + "/api/files/local")
    async def host_upload(request: Request) -> Response:
        return await upload(request)

    @app.get(BASE + "/m/{slug}/api/version")
    async def host_version_model(request: Request, slug: str) -> Response:
        return await version(request, slug)

    @app.post(BASE + "/m/{slug}/api/files/local")
    async def host_upload_model(request: Request, slug: str) -> Response:
        return await upload(request, slug)

    # --- "Open in OrcaSlicer" -----------------------------------------------------------------------
    def openable(body: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
        """(path, name, what is logged) for the file the button stands by."""
        sl = getattr(jobs, "slicing", None)
        if "slice_job" in body and sl is not None:
            try:
                jid = int(body["slice_job"])
            except (TypeError, ValueError):
                return None
            job = sl.get(jid)
            if job is None:
                return None
            src = archive.get(job["source_id"]) or {}
            path = sl.project_for(jid)
            if path is not None:  # the project has the farm's profiles in it
                stem = Path(str(src.get("original_name") or "model")).stem
                return str(path), f"{stem}-{model_slug(str(job['model']))}.3mf", f"slice job {jid} project"
            if src and not src.get("deleted_at"):
                return str(src["stored_path"]), str(src["original_name"]), f"slice job {jid} source"
            return None
        try:
            f = archive.get(int(body.get("file_id", 0)))
        except (TypeError, ValueError):
            return None
        if f is None or f.get("deleted_at"):
            return None
        return str(f["stored_path"]), str(f["original_name"]), f"file {f['id']}"

    @app.post(BASE + "/open")
    async def open_in_slicer(request: Request) -> Response:
        s = require(request, ROLE)
        if not csrf_ok(s.csrf, request.headers.get("x-csrf-token")):
            raise forbidden()
        try:
            body = await request.json()
        except ValueError:
            body = None
        got = openable(body) if isinstance(body, dict) else None
        host = host_of(request.headers.get("host", ""))
        if got is None or not host or not Path(got[0]).is_file():
            return JSONResponse({"ok": False}, status_code=404)
        path, name, what = got
        ref = json.dumps([path, safe_name(name)])
        ticket = tickets.issue(ref, s.user.username)
        audit(request, s, "slicer_link.open", what)
        url = f"{scheme_of(request)}://{host}{BASE}/fetch/{ticket}/{safe_name(name)}"
        return JSONResponse({"ok": True, "url": "orcaslicer://open?file=" + url})

    @app.get(BASE + "/fetch/{ticket}/{name}")
    async def fetch_once(request: Request, ticket: str, name: str) -> Response:
        """OrcaSlicer fetches the file. The ticket in the address is the only proof: one file, once, for two minutes."""
        far = local_only(request)
        if far is not None:
            return far
        got = tickets.redeem(ticket)
        if got is None:
            return PlainTextResponse("This address was good once and for a short time. Press the button in the app again.",
                                     status_code=404)
        path, safe = json.loads(got[0])
        if name != safe or not Path(path).is_file():
            return PlainTextResponse("Not found", status_code=404)
        log(request, got[1], "slicer_link.fetch", None, safe)
        return FileResponse(path, filename=safe, media_type="application/octet-stream")

    # --- the page with the key ----------------------------------------------------------------------
    def owner_of(request: Request, s: Any) -> str:
        """Whose key the page is about: the person's, or the installation's one key when nobody is logged in."""
        return SHARED if getattr(request.state.ident, "anonymous", False) else s.user.username

    def setup_page(request: Request, s: Any) -> HTMLResponse:
        host = host_of(request.headers.get("host", ""))
        base = f"{scheme_of(request)}://{host}{BASE}" if host else BASE
        rows: List[Dict[str, str]] = [{"model": m, "url": f"{base}/m/{slug}"} for slug, m in sorted(models().items())]
        who = owner_of(request, s)
        shown = keys.read(who) or ""
        return render(request, "slicer_link.html", s, key=keys.of(who), shown=shown, rows=rows, owner=who,
                      profiles=profile_rows() if shown else [], base=base, shared=who == SHARED,
                      all_keys=keys.all() if s.user.has_role("admin") else [])

    @app.get(SETUP, response_class=HTMLResponse)
    async def slicer_link_page(request: Request) -> HTMLResponse:
        return setup_page(request, require(request, ROLE))

    @app.post(SETUP + "/key")
    async def slicer_link_key(request: Request) -> Response:
        """Make the key, or revoke one. A key is never replaced by itself: it stays until it is revoked."""
        s = require(request, ROLE)
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        mine = owner_of(request, s)
        if "revoke" in form:
            who = str(form.get("revoke", "")) or mine
            if who != mine and not s.user.has_role("admin"):  # another person's key: an administrator only
                raise forbidden()
            if keys.revoke(who):
                audit(request, s, "slicer_link.key_revoked", who)
        elif keys.make(mine) is not None:
            audit(request, s, "slicer_link.key_made", mine)
        return RedirectResponse(SETUP, status_code=303)

    @app.post(SETUP + "/profiles")
    async def slicer_link_profiles(request: Request) -> Response:
        """Ready printer profiles for OrcaSlicer, with the address and the owner's key in them."""
        s = require(request, ROLE)
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        key, host = keys.read(owner_of(request, s)), host_of(request.headers.get("host", ""))
        if not key or not host:
            return PlainTextResponse("There is no key to put in the profiles. Make one first.", status_code=400)
        base = f"{scheme_of(request)}://{host}{BASE}"
        made = [(f"{p['id']}", profile_for(p["vendor"], p["model"], p["nozzle"], f"{base}/m/{p['slug']}", key))
                for p in profile_rows()]
        one = str(form.get("profile", ""))
        audit(request, s, "slicer_link.profiles", one or "all")
        if one:
            hit = next((d for pid, d in made if pid == one), None)
            if hit is None:
                return PlainTextResponse("Not found", status_code=404)
            return Response(json.dumps(hit, indent=4), media_type="application/json", headers={
                "Content-Disposition": f'attachment; filename="{safe_name(hit["name"])}.json"'})
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for _pid, d in made:
                z.writestr(f"{safe_name(d['name'])}.json", json.dumps(d, indent=4))
        return Response(buf.getvalue(), media_type="application/zip", headers={
            "Content-Disposition": 'attachment; filename="printfarm-orcaslicer-profiles.zip"'})

    return keys
