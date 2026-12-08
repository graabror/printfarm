"""Projects (docs/features/projects.md): the Projects page, the project page, and clearing the plate.

Everyone logged in sees the projects. Operators and administrators create and manage them and clear plates.
The forms send back to the page with a message; clearing from the wall and Attention answers with JSON and
the wall shows Undo for 10 seconds.
"""
from __future__ import annotations

import asyncio
import csv
import io
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from typing import Any, Callable, Dict, List, Optional

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.datastructures import UploadFile

from app.auth import csrf_ok
from app.domain.archive import ArchiveError
from app.domain.projects import PRIORITIES, NeedsOrder, ProjectError, type_label
from app.i18n import Msg, Translator
from app.web.flash import set_flash


def _local(iso: Optional[str]) -> str:
    """Local time, 24-hour clock."""
    if not iso:
        return ""
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return iso


def _int(value: Any) -> Optional[int]:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def _sel(form: Any) -> tuple:
    """The allocation choice "scope|ref" (row, rack or printer)."""
    scope, _, ref = str(form.get("sel", "")).partition("|")
    return scope, ref


def _cell(value: Any) -> str:
    """CSV: text starting with = + - @ gets an apostrophe, so a spreadsheet does not run it as a formula."""
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        return str(value)
    v = str(value)
    return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


def register(app: FastAPI, *, jobs: Any, manager: Any, racks: Any, require: Callable[..., Any],
             render: Callable[..., HTMLResponse], forbidden: Callable[[], Exception], tr: Translator,
             lang_of: Callable[[Request], str], refresh: Callable[[str], None]) -> None:
    ps = jobs.projects
    ps.on_change = refresh

    async def form_of(request: Request, role: str = "operator") -> tuple:
        s = require(request, role)
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        request.state.tab = str(form.get("tab", ""))  # the tab the form was on: the answer goes back to it
        return s, form

    def back_to(project_id: Optional[int], msg: Msg, anchor: str = "") -> Response:
        url = f"/projects/{project_id}{anchor}" if project_id else "/projects"
        return set_flash(RedirectResponse(url, status_code=303), msg)

    def tab_of(request: Request) -> str:
        """"?tab=…" for the tab a form was sent from (the app sends no Referer), or "" for the overview."""
        tab = getattr(request.state, "tab", "")
        return f"?tab={tab}" if tab in ("parts", "printers", "plates") else ""

    def failed(request: Request, project_id: Optional[int], exc: Exception) -> Response:
        m = exc.msg if isinstance(exc, ProjectError) else (exc.messages[0] if getattr(exc, "messages", None)
                                                            else Msg("project.err.internal"))
        return back_to(project_id, Msg("flash.project_error", error=tr.text(m, lang_of(request))), tab_of(request))

    def scopes(lang: str) -> Dict[str, List[Dict[str, str]]]:
        """What can be given to a project: rows (when in use), racks and printers."""
        rows = [{"ref": r["id"], "name": r["name"]} for r in jobs.db.all("SELECT id, name FROM rack_rows ORDER BY sort, name")]
        return {"row": rows if racks.rows_on() else [],
                "rack": [{"ref": r.id, "name": r.name} for r in racks.list()],
                "printer": sorted(({"ref": p, "name": c.name} for p, c in manager.configs.items()),
                                  key=lambda x: x["name"].lower())}

    def alloc_rows(project_id: Optional[int], lang: str) -> List[Dict[str, Any]]:
        names = {(k, x["ref"]): x["name"] for k, v in scopes(lang).items() for x in v}
        out = []
        for a in ps.allocations(project_id):
            n = len(ps.printers_of(a))
            out.append({**a, "name": names.get((a["scope"], a["ref"]), a["ref"]), "printers": n})
        return out

    def plate_filter(qp: Any) -> Dict[str, Any]:
        """The plate log's filters from the address (part, printer, verdict), and the same as a query string."""
        from urllib.parse import urlencode  # noqa: PLC0415
        part = _int(qp.get("part"))
        printer = str(qp.get("printer", ""))[:100] or None
        verdict = qp.get("verdict") if qp.get("verdict") in ps.PLATE_FILTERS else None
        q = {k: v for k, v in (("part", part), ("printer", printer), ("verdict", verdict)) if v}
        return {"part": part, "printer": printer, "verdict": verdict, "query": ("?" + urlencode(q)) if q else ""}

    # --- the list -------------------------------------------------------------------------------------
    async def process_options(project_id: int) -> Dict[str, Any]:
        """The process profiles the slicing service lists for each of the project's printer types, for a part's
        "Slicer settings". When the service does not answer the list is empty and says so."""
        import httpx  # noqa: PLC0415

        from app.domain.slicing import pick_printer  # noqa: PLC0415
        sl = jobs.slicing
        out: List[Dict[str, Any]] = []

        # The slicer lists a maker's profiles for every printer when they name no compatible printers (Prusa's do),
        # so a P1S got 181, most of them Prusa's. The type's own maker comes first; the rest wait in "Other
        # makers" at the end (operator 2026-12-08). Profiles without "@" belong to no maker and stay.
        tags = {"bambu": ("@bbl",), "prusa": ("@prusa",)}

        async def fetch() -> None:
            machines = await sl.client.profiles("machine")
            for key, nozzle, model, _names in ps.project_types(project_id):
                vendor = sl.vendor_of(model) or ""
                printer = pick_printer(machines, vendor, model, nozzle)
                names = await sl.client.profiles("process", printer) if printer else []
                mine = tags.get(vendor)
                own = [n for n in names if not mine or "@" not in n or any(x in n.lower() for x in mine)]
                other = [n for n in names if n not in own]
                out.append({"type": type_label(key, nozzle), "key": key, "nozzle": nozzle, "names": names,
                            "own": own, "other": other})
        try:
            await asyncio.wait_for(fetch(), 8)  # the page does not wait long for a slow slicing service
        except (httpx.HTTPError, asyncio.TimeoutError):
            return {"types": out, "unreachable": True}
        return {"types": out, "unreachable": False}

    @app.get("/projects", response_class=HTMLResponse)
    async def projects_page(request: Request) -> HTMLResponse:
        s = require(request)
        lang = lang_of(request)
        groups: Dict[str, List[Dict[str, Any]]] = {k: [] for k in ("active", "paused", "draft", "done", "cancelled")}
        for p in ps.list():
            p["pct"] = round(100 * p["good"] / p["target"]) if p["target"] else 0
            p["forecast"] = ps.forecast(p["id"]) if p["state"] in ("active", "paused") else None
            groups[p["state"]].append(p)
        return render(request, "projects.html", s, groups=groups, priorities=PRIORITIES, pool=alloc_rows(None, lang),
                      scopes=scopes(lang), can_edit=s.user.has_role("operator"),
                      waiting=ps.waiting_to_be_cleared(), local=_local)

    @app.post("/projects/new")
    async def project_new(request: Request) -> Response:
        s, form = await form_of(request)
        try:
            pid = ps.create(str(form.get("name", "")), reference=str(form.get("reference", "")),
                            note=str(form.get("note", "")), priority=str(form.get("priority", "medium")),
                            user=s.user.username)
        except ProjectError as exc:
            return failed(request, None, exc)
        return back_to(pid, Msg("flash.project_created"))

    @app.post("/projects/pool")
    async def project_pool(request: Request) -> Response:
        s, form = await form_of(request)
        try:
            if form.get("remove"):
                ps.unallocate(_int(form.get("remove")) or 0, s.user.username)
            else:
                ps.allocate(None, *_sel(form), s.user.username)
        except ProjectError as exc:
            return failed(request, None, exc)
        return back_to(None, Msg("flash.project_saved"))

    # --- one project ----------------------------------------------------------------------------------
    @app.get("/projects/{project_id}", response_class=HTMLResponse)
    async def project_page(request: Request, project_id: int, ask_order: bool = False) -> HTMLResponse:
        s = require(request)
        lang = lang_of(request)
        p = ps.get(project_id)
        if p is None:
            return render(request, "projects.html", s, status_code=404, groups={}, priorities=PRIORITIES, pool=[],
                          scopes={}, can_edit=False, waiting=[], local=_local, missing=True)
        parts = ps.progress(project_id)
        blocked = ps.blocked(active_only=False)
        cfgs = manager.configs
        # A draft has nothing to show on the overview yet: it opens on Parts and files (design review M5).
        # Decided before the tab's data is gathered, so a draft opened without ?tab gets its file table.
        tab = request.query_params.get("tab", "parts" if p["state"] == "draft" else "overview")
        tab = tab if tab in ("overview", "parts", "printers", "plates") else "overview"
        if ask_order:
            tab = "overview"
        for pt in parts:
            pt["files"] = [f for f in ps.files(pt["id"]) if f["state"] != "retired"]
            if tab == "parts":
                pt["coverage"] = ps.coverage(pt["id"])
                pt["rows"] = ps.approval_rows(pt["id"])
                src = jobs.archive.get(pt["source_file_id"]) if pt["source_file_id"] else None
                pt["source_name"] = src["original_name"] if src else None
                # A source with no printer type to slice for: said, not left silent (hand trial 2026-12-08).
                pt["no_types"] = bool(src) and not pt["coverage"]
            pt["blocked"] = sorted(({"printer": pid, "name": cfgs[pid].name} for part, pid in blocked
                                    if part == pt["id"] and pid in cfgs), key=lambda x: x["name"])
        # Which printer types work for this project, and which parts lack a file for one of them.
        mine = {x for a in ps.allocations(project_id) for x in ps.printers_of(a)} | ps.pool()
        types = sorted({ps.printer_type(pid) for pid in mine if pid in cfgs}, key=lambda k: (str(k[0]), k[1] or 0))
        for pt in parts:
            have = {(f["printer_key"], round(float(f["nozzle"] or 0), 2)) for f in pt["files"] if f["state"] == "approved"}
            pt["missing"] = [type_label(k, n) for k, n in types if k and n and (k, round(n, 2)) not in have]
        started = []
        if ask_order:
            started = [x for x in ps.list() if x["state"] == "active" and x["started_at"]
                       and PRIORITIES.index(x["priority"]) > PRIORITIES.index(p["priority"])]
        qp = request.query_params
        flt = plate_filter(qp)
        plates = ps.plates(project_id, 200, part=flt["part"], printer=flt["printer"], verdict=flt["verdict"])
        names_all = {pid: c.name for pid, c in manager.configs.items()}
        plate_printers = sorted(({"id": r["printer_id"], "name": names_all.get(r["printer_id"], r["printer_name"])}
                                 for r in jobs.db.all("SELECT DISTINCT pp.printer_id, pp.printer_name FROM project_plates pp "
                                                      "JOIN project_parts pt ON pt.id = pp.part_id WHERE pt.project_id = ?",
                                                      (project_id,))), key=lambda x: x["name"].lower())
        for pl in plates:
            pl["when"] = _local(pl["ended_at"] or pl["started_at"] or pl["sent_at"])
        folder = p["folder_id"] if p["folder_id"] and jobs.archive.folder(p["folder_id"]) else None
        from app.domain.slicing import MATERIALS  # noqa: PLC0415
        sl = getattr(jobs, "slicing", None)
        procs = await process_options(project_id) if tab == "parts" and sl is not None and sl.enabled else None
        if procs is not None:
            for pt in parts:
                own = ps.type_processes(pt["id"])
                pt["process_types"] = []
                for o in procs["types"]:
                    used = ps.process_for(pt, o["key"], o["nozzle"])
                    pt["process_types"].append({**o, "own_names": o["own"], "other_names": o["other"],
                                                "own": own.get((o["key"], round(o["nozzle"], 2)), ""),
                                                "used": used, "as_is": bool(used) and used in o["names"]})
                pt["per_type"] = bool(own)
        return render(request, "project.html", s, p=p, parts=parts, priorities=PRIORITIES, tab=tab, pool_n=len(ps.pool()),
                      materials=MATERIALS, slicing_on=bool(sl is not None and sl.enabled), procs=procs, flt=flt,
                      plate_printers=plate_printers,
                      ov=ps.overview(project_id) if tab == "overview" else None,
                      allocs=alloc_rows(project_id, lang), scopes=scopes(lang), plates=plates,
                      adjustments=ps.adjustments(project_id), can_edit=s.user.has_role("operator"),
                      ask_order=started, local=_local, folder=folder,
                      copied_from=ps.get(p["copied_from"]) if p["copied_from"] else None)

    @app.post("/projects/{project_id}/edit")
    async def project_edit(request: Request, project_id: int) -> Response:
        s, form = await form_of(request)
        try:
            ps.update(project_id, name=str(form.get("name", "")), reference=str(form.get("reference", "")),
                      note=str(form.get("note", "")), priority=str(form.get("priority", "medium")),
                      user=s.user.username)
        except ProjectError as exc:
            return failed(request, project_id, exc)
        return back_to(project_id, Msg("flash.project_saved"))

    @app.post("/projects/{project_id}/state")
    async def project_state(request: Request, project_id: int) -> Response:
        s, form = await form_of(request)
        action = str(form.get("action", ""))
        user = s.user.username
        try:
            if action == "activate":
                order = str(form.get("order", "")) or None
                try:
                    ps.activate(project_id, user, order)
                except NeedsOrder:
                    return await project_page(request, project_id, ask_order=True)
                msg = Msg("flash.project_activated")
            elif action == "pause":
                ps.pause(project_id, user)
                msg = Msg("flash.project_paused")
            elif action == "resume":
                ps.resume(project_id, user)
                msg = Msg("flash.project_resumed")
            elif action == "cancel":
                ps.cancel(project_id, user)
                msg = Msg("flash.project_cancelled")
            elif action == "copy":
                new = ps.copy(project_id, user, source=form.get("with_source") == "1",
                              material=form.get("with_material") == "1", slicer=form.get("with_slicer") == "1")
                return back_to(new, Msg("flash.project_copied"))
            elif action == "delete":
                ps.delete_draft(project_id, user)
                return back_to(None, Msg("flash.project_deleted"))
            else:
                return JSONResponse({"detail": "bad request"}, status_code=400)
        except ProjectError as exc:
            return failed(request, project_id, exc)
        return back_to(project_id, msg, tab_of(request))

    @app.post("/projects/{project_id}/parts")
    async def project_parts(request: Request, project_id: int) -> Response:
        s, form = await form_of(request)
        user = s.user.username
        action = str(form.get("action", "add"))
        part_id = _int(form.get("part"))
        try:
            if part_id is not None and ps.part(part_id)["project_id"] != project_id:
                raise ProjectError(Msg("project.err.part_not_found"))
            if action == "add":
                ps.add_part(project_id, str(form.get("name", "")), form.get("target"), user)
            elif action == "edit" and part_id:
                ps.update_part(part_id, str(form.get("name", "")), form.get("target"), user)
            elif action == "remove" and part_id:
                ps.remove_part(part_id, user)
            elif action in ("pause", "resume") and part_id:
                ps.pause_part(part_id, action == "pause", user)
            elif action == "adjust" and part_id:
                ps.adjust(part_id, form.get("delta"), str(form.get("reason", "")), user)
            elif action == "try_again" and part_id:
                ps.try_again(part_id, str(form.get("printer", "")), user)
            else:
                return JSONResponse({"detail": "bad request"}, status_code=400)
        except ProjectError as exc:
            return failed(request, project_id, exc)
        return back_to(project_id, Msg("flash.project_saved"), f"?tab=parts#part-{part_id}" if part_id else "?tab=parts")

    @app.post("/projects/{project_id}/files")
    async def project_files(request: Request, project_id: int) -> Response:
        s, form = await form_of(request)
        user = s.user.username
        action = str(form.get("action", ""))
        pf_id = _int(form.get("file"))
        try:
            if pf_id is not None:
                f = ps._file(pf_id)
                if ps.part(f["part_id"])["project_id"] != project_id:
                    raise ProjectError(Msg("project.err.file_not_found"))
            if action == "per_plate" and pf_id:
                ps.set_per_plate(pf_id, form.get("per_plate"), user)
            elif action == "approve" and pf_id:
                if form.get("per_plate"):
                    ps.set_per_plate(pf_id, form.get("per_plate"), user)
                ps.approve(pf_id, user)
                # Approved for a type no printer of the project has: it is kept, but nothing will print it
                # until such a printer is given to the project (design review L13).
                f = ps._file(pf_id)
                have = {(k, round(float(n or 0), 2)) for k, n, _m, _p in ps.project_types(project_id)}
                if (f["printer_key"], round(float(f["nozzle"] or 0), 2)) not in have:
                    return back_to(project_id, Msg("flash.project_approved_unused"), tab_of(request) or "?tab=parts")
            elif action == "remove" and pf_id:
                ps.remove_file(pf_id, user)
            elif action == "archive":
                part_id = _int(form.get("part")) or 0
                if ps.part(part_id)["project_id"] != project_id:
                    raise ProjectError(Msg("project.err.part_not_found"))
                ps.add_file(part_id, _int(form.get("file_id")) or 0, user)
            else:
                return JSONResponse({"detail": "bad request"}, status_code=400)
        except ProjectError as exc:
            return failed(request, project_id, exc)
        return back_to(project_id, Msg("flash.project_saved"), "?tab=parts")

    @app.post("/projects/{project_id}/upload")
    async def project_upload(request: Request, project_id: int) -> Response:
        s = require(request, "operator")
        limit = jobs.archive.max_file_bytes
        try:
            if int(request.headers.get("content-length", "0")) > limit + 1024 * 1024:
                return back_to(project_id, Msg("flash.project_error", error=tr.t("job.err.too_large", lang_of(request))))
        except ValueError:
            return HTMLResponse("Bad request", status_code=400)
        form = await request.form(max_files=1, max_fields=10)
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        part_id = _int(form.get("part")) or 0
        upload = form.get("file")
        try:
            if ps.part(part_id)["project_id"] != project_id:
                raise ProjectError(Msg("project.err.part_not_found"))
            if not isinstance(upload, UploadFile) or not upload.filename:
                raise ProjectError(Msg("jobs.err.choose_file"))
        except ProjectError as exc:
            return failed(request, project_id, exc)
        tmpdir = Path(tempfile.mkdtemp(prefix="pf-upload-", dir=str(jobs.archive.files_dir)))
        try:
            tmp = tmpdir / "fil"

            def receive() -> int:
                written = 0
                with open(tmp, "wb") as out:
                    while True:
                        chunk = upload.file.read(1024 * 1024)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > limit:
                            raise ArchiveError(Msg("job.err.too_large"))
                        out.write(chunk)
                return ps.upload(part_id, tmp, upload.filename, s.user.username)

            await asyncio.to_thread(receive)
        except (ProjectError, ArchiveError) as exc:
            return failed(request, project_id, exc)
        finally:
            await upload.close()
            shutil.rmtree(tmpdir, ignore_errors=True)
        return back_to(project_id, Msg("flash.project_file_added"), f"?tab=parts#part-{part_id}")

    @app.post("/projects/{project_id}/source")
    async def project_source(request: Request, project_id: int) -> Response:
        """A source file on a part: sliced by the app for each of the project's printer types (phase 2)."""
        s = require(request, "operator")
        limit = jobs.archive.max_file_bytes
        try:
            if int(request.headers.get("content-length", "0")) > limit + 1024 * 1024:
                return back_to(project_id, Msg("flash.project_error", error=tr.t("job.err.too_large", lang_of(request))),
                               "?tab=parts")
        except ValueError:
            return HTMLResponse("Bad request", status_code=400)
        form = await request.form(max_files=1, max_fields=10)
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        part_id = _int(form.get("part")) or 0
        material = str(form.get("material", ""))
        upload = form.get("file")
        try:
            if ps.part(part_id)["project_id"] != project_id:
                raise ProjectError(Msg("project.err.part_not_found"))
            if not isinstance(upload, UploadFile) or not upload.filename:
                raise ProjectError(Msg("jobs.err.choose_file"))
        except ProjectError as exc:
            return failed(request, project_id, exc)
        tmpdir = Path(tempfile.mkdtemp(prefix="pf-upload-", dir=str(jobs.archive.files_dir)))
        try:
            tmp = tmpdir / "fil"

            def receive() -> int:
                written = 0
                with open(tmp, "wb") as out:
                    while True:
                        chunk = upload.file.read(1024 * 1024)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > limit:
                            raise ArchiveError(Msg("job.err.too_large"))
                        out.write(chunk)
                return ps.upload_source(part_id, tmp, upload.filename, material, s.user.username)

            await asyncio.to_thread(receive)
        except (ProjectError, ArchiveError) as exc:
            return failed(request, project_id, exc)
        finally:
            await upload.close()
            shutil.rmtree(tmpdir, ignore_errors=True)
        done = Msg("flash.project_slicing") if ps.project_types(project_id) else Msg("project.cov.no_types")
        return back_to(project_id, done, f"?tab=parts#part-{part_id}")

    @app.post("/projects/{project_id}/drop")
    async def project_drop(request: Request, project_id: int) -> Response:
        """One or more files dropped on a part (operator 2026-12-08). Each is sorted by its kind: a source file
        (STL, 3MF, OBJ, STEP) is sliced for the project's printer types with the chosen material; finished
        G-code is added for the printer type it was sliced for."""
        from app.files.profile import SOURCE_EXTS, detect_format  # noqa: PLC0415
        s = require(request, "operator")
        lang = lang_of(request)
        limit = jobs.archive.max_file_bytes
        try:
            if int(request.headers.get("content-length", "0")) > 20 * (limit + 1024 * 1024):
                return back_to(project_id, Msg("flash.project_error", error=tr.t("job.err.too_large", lang)), "?tab=parts")
        except ValueError:
            return HTMLResponse("Bad request", status_code=400)
        form = await request.form(max_files=20, max_fields=10)
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        part_id = _int(form.get("part")) or 0
        material = str(form.get("material", ""))
        uploads = [u for u in form.getlist("file") if isinstance(u, UploadFile) and u.filename]
        try:
            if ps.part(part_id)["project_id"] != project_id:
                raise ProjectError(Msg("project.err.part_not_found"))
            if not uploads:
                raise ProjectError(Msg("jobs.err.choose_file"))
        except ProjectError as exc:
            return failed(request, project_id, exc)
        added, sources, errors = 0, 0, []
        for upload in uploads:
            name = upload.filename
            is_source = name.lower().endswith(SOURCE_EXTS) and detect_format(name) not in ("bambu_3mf",)
            tmpdir = Path(tempfile.mkdtemp(prefix="pf-upload-", dir=str(jobs.archive.files_dir)))
            try:
                tmp = tmpdir / "fil"

                def receive() -> None:
                    written = 0
                    with open(tmp, "wb") as out:
                        while True:
                            chunk = upload.file.read(1024 * 1024)
                            if not chunk:
                                break
                            written += len(chunk)
                            if written > limit:
                                raise ArchiveError(Msg("job.err.too_large"))
                            out.write(chunk)
                    if is_source:
                        ps.upload_source(part_id, tmp, name, material, s.user.username)
                    else:
                        ps.upload(part_id, tmp, name, s.user.username)

                await asyncio.to_thread(receive)
                if is_source:
                    sources += 1
                else:
                    added += 1
            except (ProjectError, ArchiveError) as exc:
                m = exc.msg if isinstance(exc, ProjectError) else (exc.messages[0] if exc.messages else Msg("project.err.internal"))
                errors.append(f"{name}: {tr.text(m, lang)}")
            finally:
                await upload.close()
                shutil.rmtree(tmpdir, ignore_errors=True)
        if errors and not (added or sources):
            return back_to(project_id, Msg("flash.project_error", error="; ".join(errors)[:180]), f"?tab=parts#part-{part_id}")
        note = "; ".join(errors)[:150] if errors else ""
        if sources and not ps.project_types(project_id):
            note = (tr.t("project.cov.no_types", lang) + (" " + note if note else ""))[:300]
        msg = Msg("flash.project_dropped", added=added, sources=sources, errors=note)
        return back_to(project_id, msg, f"?tab=parts#part-{part_id}")

    @app.post("/projects/{project_id}/slice")
    async def project_slice(request: Request, project_id: int) -> Response:
        s, form = await form_of(request)
        user = s.user.username
        part_id = _int(form.get("part")) or 0
        action = str(form.get("action", ""))
        try:
            if ps.part(part_id)["project_id"] != project_id:
                raise ProjectError(Msg("project.err.part_not_found"))
            if action == "types":
                n = ps.slice_types(part_id, user)
                msg = Msg("flash.project_sliced", n=n) if n or ps.project_types(project_id) else \
                    Msg("project.cov.no_types")
            elif action == "reslice":
                ps.reslice(part_id, str(form.get("key", "")), float(str(form.get("nozzle", "0")) or 0), user)
                msg = Msg("flash.project_sliced", n=1)
            elif action == "process":
                per_type: Dict[Any, str] = {}
                if form.get("per_type") == "1":
                    for i in range(200):
                        if f"tkey_{i}" not in form:
                            break
                        per_type[(str(form[f"tkey_{i}"]), float(str(form.get(f"tnoz_{i}", "0")) or 0))] = \
                            str(form.get(f"tproc_{i}", ""))
                n = ps.set_process(part_id, str(form.get("process", "")), user, per_type)
                msg = Msg("flash.project_process", n=n)
            elif action == "approve_alike":
                msg = Msg("flash.project_approved", n=ps.approve_all_alike(part_id, user))
            else:
                return JSONResponse({"detail": "bad request"}, status_code=400)
        except (ProjectError, ValueError) as exc:
            return failed(request, project_id, exc if isinstance(exc, ProjectError) else ProjectError(Msg("project.err.internal")))
        return back_to(project_id, msg, f"?tab=parts#part-{part_id}")

    @app.post("/projects/{project_id}/printers")
    async def project_printers(request: Request, project_id: int) -> Response:
        s, form = await form_of(request)
        try:
            if form.get("remove"):
                a = jobs.db.one("SELECT project_id FROM project_printers WHERE id = ?", (_int(form.get("remove")) or 0,))
                if a is None or a["project_id"] != project_id:
                    raise ProjectError(Msg("project.err.not_found"))
                ps.unallocate(_int(form.get("remove")) or 0, s.user.username)
            else:
                ps.allocate(project_id, *_sel(form), s.user.username)
        except ProjectError as exc:
            return failed(request, project_id, exc)
        return back_to(project_id, Msg("flash.project_saved"), "?tab=printers")

    @app.get("/projects/{project_id}/plates.csv")
    async def project_plates_csv(request: Request, project_id: int) -> Response:
        require(request)
        p = ps.get(project_id)
        if p is None:
            return Response(status_code=404)
        lang = lang_of(request)
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
        w.writerow([tr.t(k, lang) for k in ("project.csv.job", "project.csv.part", "project.csv.printer",
                                             "project.csv.file", "project.csv.sha256", "project.csv.per_plate",
                                             "project.csv.started", "project.csv.ended", "project.csv.verdict",
                                             "project.csv.by", "project.csv.cleared_by", "project.csv.corrected_by")])
        flt = plate_filter(request.query_params)
        for r in ps.plates(project_id, 1_000_000, part=flt["part"], printer=flt["printer"], verdict=flt["verdict"]):
            w.writerow([_cell(x) for x in (
                r["job_id"], r["part"], r["printer_name"], r["file_name"], r["sha256"], r["parts_per_plate"],
                _local(r["started_at"]), _local(r["ended_at"]),
                (tr.t(f"project.verdict.{r['verdict']}", lang) + (" (" + tr.t("project.plate.assumed", lang) + ")"
                 if r["verdict_auto"] and r["verdict"] == "accepted" else "")) if r["verdict"] else "",
                r["verdict_by"] or "",
                r["cleared_by"] or "", r["corrected_by"] or "")])
        full = (p["reference"] or p["name"])[:60]
        # The header is Latin-1: an ASCII name for old clients, and the full name as RFC 6266 filename*.
        name = "".join(ch if (ch.isascii() and ch.isalnum()) or ch in "-_" else "_" for ch in full)
        return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="plates-{name}.csv"; '
                                                        f"filename*=UTF-8''{quote('plates-' + full + '.csv', safe='')}",
                                 "Cache-Control": "no-store"})

    # --- a plate's verdict, later (the job page) --------------------------------------------------------
    @app.post("/projects/plates/{job_id}/correct")
    async def plate_correct(request: Request, job_id: int) -> Response:
        s, form = await form_of(request)
        try:
            ps.correct(job_id, str(form.get("verdict", "")), s.user.username)
        except ProjectError as exc:
            return set_flash(RedirectResponse(f"/jobs/{job_id}", status_code=303),
                             Msg("flash.project_error", error=tr.text(exc.msg, lang_of(request))))
        return set_flash(RedirectResponse(f"/jobs/{job_id}", status_code=303), Msg("flash.plate_corrected"))

    # --- clearing the plate (the wall, the panel, Attention) ----------------------------------------------
    async def json_of(request: Request) -> tuple:
        s = require(request, "operator")
        if not csrf_ok(s.csrf, request.headers.get("x-csrf-token")):
            raise forbidden()
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            body = {}
        return s, body

    @app.get("/api/projects/band")
    async def api_band(request: Request) -> JSONResponse:
        """The TV wall's band (phase 3): each active project's progress and finish, and those done today."""
        require(request)
        lang = lang_of(request)

        def short(iso: Optional[str]) -> str:
            if not iso:
                return ""
            try:
                return datetime.fromisoformat(iso).astimezone().strftime("%d.%m %H:%M")
            except ValueError:
                return ""
        rows = []
        for b in ps.band():
            if b["state"] == "done":
                when = tr.t("project.band.done", lang, time=short(b["finished_at"]))
            elif b["earliest"] or b["pace"]:
                when = " – ".join(x for x in (short(b["earliest"]), short(b["pace"])) if x)
            elif b.get("why"):  # say why instead of leaving the time empty (design review M4)
                when = (tr.t("project.ov.why_no_file", lang, part=b.get("why_part") or "") if b["why"] == "no_file"
                        else tr.t("project.ov.why_no_printers", lang))
            else:
                when = ""
            rows.append({"name": b["name"], "reference": b["reference"], "state": b["state"], "pct": b["pct"],
                         "count": tr.t("project.col.progress_label", lang, good=b["good"], target=b["target"]),
                         "when": when, "priority": b["priority"]})
        return JSONResponse({"projects": rows}, headers={"Cache-Control": "no-store"})

    @app.post("/api/projects/clear")
    async def api_clear(request: Request) -> JSONResponse:
        """{"printer": id, "verdict": "accepted" | "rejected" | null}. null = Ready for projects."""
        s, body = await json_of(request)
        lang = lang_of(request)
        pid = str(body.get("printer", ""))
        verdict = body.get("verdict")
        try:
            r = ps.clear(pid, verdict if verdict in ("accepted", "rejected") else None, s.user.username)
        except ProjectError as exc:
            return JSONResponse({"ok": False, "message": tr.text(exc.msg, lang)}, status_code=409)
        finally:
            refresh(pid)
        name = manager.configs[pid].name
        if r["verdict"] is None:
            text = tr.t("project.cleared.ready", lang, name=name)
        elif r["auto"]:
            text = tr.t("project.cleared.auto", lang, name=name)
        else:
            text = tr.t(f"project.cleared.{r['verdict']}", lang, name=name, n=r["parts"])
        return JSONResponse({"ok": True, "message": text, "undo_s": 10})

    @app.post("/api/projects/undo")
    async def api_undo(request: Request) -> JSONResponse:
        """{"ids": [printer, …]}: take back the last clear on each."""
        s, body = await json_of(request)
        lang = lang_of(request)
        ids = [str(x) for x in (body.get("ids") or [])][:2000]
        done, late = 0, 0
        for pid in dict.fromkeys(ids):
            try:
                ps.undo(pid, s.user.username)
                done += 1
            except ProjectError:
                late += 1
            refresh(pid)
        text = tr.t("project.undo.done", lang, n=done) + (" " + tr.t("project.undo.late", lang, n=late) if late else "")
        return JSONResponse({"ok": not late, "message": text})

    @app.post("/api/projects/try-again")
    async def api_try_again(request: Request) -> JSONResponse:
        s, body = await json_of(request)
        pid = str(body.get("printer", ""))
        try:
            ps.try_again(_int(body.get("part")) or 0, pid, s.user.username)
        except ProjectError as exc:
            return JSONResponse({"ok": False, "message": tr.text(exc.msg, lang_of(request))}, status_code=409)
        refresh(pid)
        return JSONResponse({"ok": True, "message": tr.t("project.try_again.done", lang_of(request))})
