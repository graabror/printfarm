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
from datetime import datetime, timezone, tzinfo
from pathlib import Path
from urllib.parse import quote, unquote
from typing import Any, Callable, Dict, List, Optional

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.datastructures import UploadFile

from app.auth import csrf_ok
from app.domain import stats_period
from app.domain.archive import ArchiveError
from app.domain.projects import PRIORITIES, NeedsConfirm, NeedsOrder, ProjectError, type_label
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


def _short(iso: Optional[str], tz: Optional[tzinfo] = None) -> str:
    """The time for Full screen's Active projects: "14:20" today, otherwise the date too (24-hour clock), in the viewer's time
    zone (``tz``, from the cookie pf_tz as in Statistics; quality review 2026-12-09, N1), else the machine's."""
    if not iso:
        return ""
    try:
        t = datetime.fromisoformat(iso).astimezone(tz)
    except ValueError:
        return iso
    return t.strftime("%H:%M") if t.date() == datetime.now(t.tzinfo).date() else t.strftime("%Y-%m-%d %H:%M")


# Files a part takes from the archive (feedback #36): the same kinds as the drop zone accepts.
ARCHIVE_PICK_EXTS = (".stl", ".3mf", ".obj", ".step", ".stp", ".gcode", ".bgcode")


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
    async def process_options(project_id: int, lang: str) -> Dict[str, Any]:
        """Print quality for each of the project's printer types, for a part's "Slicer settings": what each choice
        resolves to, and the profiles made for the type ("Advanced"; the rest behind "Show all"). When the service
        does not answer the list is empty and says so."""
        import httpx  # noqa: PLC0415

        from app.web.quality_web import type_options  # noqa: PLC0415
        sl = jobs.slicing
        types = [{"label": type_label(key, nozzle), "type": type_label(key, nozzle), "key": key, "nozzle": nozzle,
                  "model": model} for key, nozzle, model, _names in ps.project_types(project_id)]
        out: List[Dict[str, Any]] = []

        async def fetch() -> None:
            out.extend(await type_options(sl, types, lambda k, **kw: tr.t(k, lang, **kw)))
        try:
            await asyncio.wait_for(fetch(), 8)  # the page does not wait long for a slow slicing service
        except (httpx.HTTPError, asyncio.TimeoutError):
            return {"types": out, "unreachable": True}
        return {"types": out, "unreachable": False}

    async def live_now() -> tuple:
        """The cards and the shared printers now, built away from the event loop (quality review 2026-12-09, H1).
        ``cards()`` is built once and kept until the next write or for a couple of seconds, for the page, its live
        part and every screen in Full screen alike."""
        return await asyncio.to_thread(lambda: (ps.cards(), ps.shared_rows()))

    @app.get("/projects", response_class=HTMLResponse)
    async def projects_page(request: Request) -> HTMLResponse:
        s = require(request)
        lang = lang_of(request)
        groups: Dict[str, List[Dict[str, Any]]] = {k: [] for k in ("active", "paused", "draft", "done", "cancelled")}
        for p in ps.list():
            p["pct"] = round(100 * p["good"] / p["target"]) if p["target"] else 0
            # The active projects are shown as cards, with their own forecast; the table has the paused ones.
            p["forecast"] = ps.forecast(p["id"]) if p["state"] == "paused" else None
            groups[p["state"]].append(p)
        cards, shared = await live_now()
        return render(request, "projects.html", s, groups=groups, priorities=PRIORITIES, pool=alloc_rows(None, lang),
                      scopes=scopes(lang), can_edit=s.user.has_role("operator"),
                      waiting=ps.waiting_to_be_cleared(), local=_local, cards=cards, shared=shared,
                      root_name=tr.t("files.projects_root", lang))

    @app.get("/projects/live", response_class=HTMLResponse)
    async def projects_live(request: Request) -> HTMLResponse:
        """The live part of the Projects page (the cards and the shared printers now), read again every 15 s."""
        s = require(request)
        cards, shared = await live_now()
        resp = render(request, "_projects_live.html", s, cards=cards, shared=shared,
                      can_edit=s.user.has_role("operator"), local=_local)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    def wall(lang: str, tz: Any) -> Dict[str, Any]:
        """One entry per active project, texts ready to show: the Projects boxes of Full screen read it as the part
        "projects" of the board's one data request (quality review 2026-12-10, L1), and the board editor through
        /api/projects/wall. Runs in a worker thread."""
        def t(key: str, **kw: Any) -> str:
            return tr.t(key, lang, **kw)
        out = []
        for c in ps.cards():
            needs = [needs_text(n, lang) for n in c["needs"]]
            if c["needs_more"]:
                needs.append(t("project.card.needs_more", n=c["needs_more"]))
            out.append({"id": c["id"], "name": c["name"], "reference": c["reference"],
                        "count": t("project.sbar.of", good=c["good"], target=c["target"]),
                        "pct_good": c["pct_good"], "pct_progress": c["pct_progress"],
                        "pct_rejected": c["pct_rejected"],
                        "printing": t("project.card.printing_n", n=c["progress"]) if c["progress"] else "",
                        "rejected": t("project.card.rejected_n", n=c["rejected"]) if c["rejected"] else "",
                        "done": (t("project.card.done_about", when=_short(c["done_about"], tz)) if c["done_about"]
                                 else t("project.card.done_unknown")),
                        "pace": (t("project.card.pace", n=c["pace_h"]) if c["pace_h"] is not None
                                 else t("project.card.pace_none")),
                        "printers": t("project.card.printers", x=c["printing"], y=c["printers"]),
                        "needs_title": t("project.card.needs"), "needs": needs})
        return {"projects": out, "title": t("fs.box.projects"), "empty": t("project.wall.empty"),
                "gone": t("fs.project_gone"), "rotate_s": 15}
    app.state.projects_wall = wall

    @app.get("/api/projects/wall")
    async def projects_wall(request: Request) -> JSONResponse:
        """The same, on its own: the board editor reads it once for its list of projects."""
        require(request)
        tz = stats_period.zone(unquote(request.cookies.get("pf_tz", ""))[:64])
        resp = JSONResponse(await asyncio.to_thread(wall, lang_of(request), tz))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    def needs_text(n: Dict[str, Any], lang: str) -> str:
        """One line under "Needs a person", as plain text (Full screen has no buttons)."""
        t = lambda key, **kw: tr.t(key, lang, **kw)  # noqa: E731
        k = n["kind"]
        if k == "clear":
            if n["stop"]:
                what = t("project.tile.stopped", reason=tr.text(n["stop"], lang))
            elif n["uncertain"]:
                what = t("project.tile.finish_unseen", part=n["part"])
            elif n["auto_rejected"]:
                what = t("project.tile.failed", part=n["part"])
            else:
                what = t("project.tile.to_clear", part=n["part"], n=n["n"])
            return f"{n['printer']}: {what}"
        if k == "cannot":
            return f"{n['printer']}: " + t("project.prn.cannot", reason=tr.text(n["why"], lang))
        if k == "blocked":
            return f"{n['printer']}: " + t("project.prn.blocked", part=n["part"])
        if k == "no_file":
            return t("project.card.no_file", part=n["part"], types=n["types"])
        if k == "no_verdict":
            return t("project.card.no_verdict", n=n["n"])
        return t("project.card.no_printers")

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

    def live_ctx(project_id: int) -> Dict[str, Any]:
        """The live part of the Overview tab: the status bar, Waiting to be cleared and Printers in the project.
        Read again every 15 seconds by the page (``/projects/{id}/live``)."""
        rk = {r.id: r.name for r in racks.list()}
        now = datetime.now(timezone.utc)
        waiting = []
        for w in ps.waiting_to_be_cleared():
            if w["project_id"] != project_id:
                continue
            t = None
            try:
                t = datetime.fromisoformat(w["ended_at"]) if w["ended_at"] else None
            except ValueError:
                pass
            waiting.append({**w, "rack_name": rk.get(w["rack"] or "", ""),
                            "waited_s": max(0, int((now - t).total_seconds())) if t else None})
        return {"sm": ps.summary(project_id), "waiting": waiting, "prn": ps.printer_rows(project_id)}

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
        procs = await process_options(project_id, lang) if tab == "parts" and sl is not None and sl.enabled else None
        if procs is not None:
            from app.domain import quality as pq  # noqa: PLC0415
            for pt in parts:
                pt["adjust_v"] = pq.adjust_load(pt.get("adjust"))
                pt["process_types"] = []
                for o in procs["types"]:
                    # "Advanced": the type's exact profile, its own or the part's from before 1.0.12.
                    used = ps.process_for(pt, o["key"], o["nozzle"]) or ""
                    pt["process_types"].append({**o, "own_names": o["own"], "other_names": o["other"],
                                                "exact": used, "as_is": bool(used) and used in o["names"],
                                                "now": (used if used in o["names"] else
                                                        tr.t("project.proc.moved_from", lang, name=used)) if used
                                                else (o["res"][pt["quality"]] if pt.get("quality") else o["default_text"])})
                pt["per_type"] = any(x["exact"] for x in pt["process_types"])
        return render(request, "project.html", s, p=p, parts=parts, priorities=PRIORITIES, tab=tab, pool_n=len(ps.pool()),
                      materials=MATERIALS, slicing_on=bool(sl is not None and sl.enabled), procs=procs, flt=flt,
                      plate_printers=plate_printers,
                      ov=ps.overview(project_id) if tab == "overview" else None,
                      **(live_ctx(project_id) if tab == "overview" else {}),
                      allocs=alloc_rows(project_id, lang), scopes=scopes(lang), plates=plates,
                      adjustments=ps.adjustments(project_id), can_edit=s.user.has_role("operator"),
                      ask_order=started, local=_local, folder=folder,
                      copied_from=ps.get(p["copied_from"]) if p["copied_from"] else None)

    @app.get("/projects/{project_id}/live", response_class=HTMLResponse)
    async def project_live(request: Request, project_id: int) -> HTMLResponse:
        """The live part of the Overview tab as HTML, for the page to swap in (no clearing logic here)."""
        s = require(request)
        p = ps.get(project_id)
        if p is None:
            return HTMLResponse("", status_code=404)
        resp = render(request, "_project_live.html", s, p=p, can_edit=s.user.has_role("operator"), local=_local,
                      **live_ctx(project_id))
        resp.headers["Cache-Control"] = "no-store"
        return resp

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
            back = "?tab=parts"
            if pf_id is not None:
                f = ps._file(pf_id)
                if ps.part(f["part_id"])["project_id"] != project_id:
                    raise ProjectError(Msg("project.err.file_not_found"))
                # Back to the same row, or to its part when the row is gone (operator 2026-12-08)
                back = f"?tab=parts#part-{f['part_id']}" if action == "remove" else f"?tab=parts#file-{pf_id}"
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
                    return back_to(project_id, Msg("flash.project_approved_unused"), back)
            elif action == "remove" and pf_id:
                ps.remove_file(pf_id, user)
            elif action == "archive":
                part_id = _int(form.get("part")) or 0
                if ps.part(part_id)["project_id"] != project_id:
                    raise ProjectError(Msg("project.err.part_not_found"))
                ps.add_from_archive(part_id, _int(form.get("file_id")) or 0, str(form.get("material", "")), user)
                back = f"?tab=parts#part-{part_id}"
            else:
                return JSONResponse({"detail": "bad request"}, status_code=400)
        except ProjectError as exc:
            return failed(request, project_id, exc)
        return back_to(project_id, Msg("flash.project_saved"), back)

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

    def _nozzle(value: Any) -> float:
        """A nozzle from a form: a number, else the printer type is unknown (not an internal error; review N2)."""
        try:
            n = float(str(value or "").strip().replace(",", "."))
        except ValueError:
            raise ProjectError(Msg("project.err.type_not_in_project")) from None
        if not 0 < n < 5:
            raise ProjectError(Msg("project.err.type_not_in_project"))
        return n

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
                ps.reslice(part_id, str(form.get("key", "")), _nozzle(form.get("nozzle")), user)
                msg = Msg("flash.project_sliced", n=1)
            elif action == "process":
                # Print quality, Adjust and Advanced (docs/features/projects.md, "Slicer settings"). The part's one
                # profile for all types from before 1.0.12 becomes the types' own under Advanced when saved.
                from app.domain import quality as pq  # noqa: PLC0415
                per_type: Dict[Any, str] = {}
                for i in range(200):
                    if f"tkey_{i}" not in form:
                        break
                    per_type[(str(form[f"tkey_{i}"]), _nozzle(form.get(f"tnoz_{i}")))] = str(form.get(f"tproc_{i}", ""))
                try:
                    adjust = pq.adjust_from_form(form)
                except pq.AdjustError as exc:
                    raise ProjectError(Msg("quality.err.adjust", field=tr.t(f"quality.adj.{exc}", lang_of(request))))
                n = ps.set_slicer(part_id, user, intent=str(form.get("quality", "")), adjust=adjust, profile="",
                                  per_type=per_type if "tkey_0" in form else None)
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

    # --- choosing printers (operator 2026-12-08): the dialog's data and one Save --------------------------
    def layout() -> List[tuple]:
        rows_on = racks.rows_on()
        return [(r.id, r.row_id if rows_on else None) for r in racks.list()]

    def picker(project_id: Optional[int], lang: str) -> Dict[str, Any]:
        rows_on = racks.rows_on()
        row_names = {r.id: r.name for r in racks.rows()} if rows_on else {}
        rack_list = [{"id": r.id, "name": r.name, "row": r.row_id if rows_on else None} for r in racks.list()]
        rows = []
        for r in rack_list:
            if r["row"] and r["row"] not in [x["id"] for x in rows]:
                rows.append({"id": r["row"], "name": tr.t("project.scope.row", lang) + " " + row_names.get(r["row"], "")})
        printers = sorted(ps.picker_printers(project_id), key=lambda x: x["name"].lower())
        return {"rows": rows, "racks": rack_list, "printers": printers}

    @app.get("/api/projects/{project_id}/archive")
    async def api_archive_files(request: Request, project_id: int) -> JSONResponse:
        """Files in the archive that a part can take (feedback #36): ?part=<id>&q=<name>. The 50 newest that
        match; each says whether it can be used and, if not, why."""
        require(request, "operator")
        qp = request.query_params
        try:
            pt = ps.part(_int(qp.get("part")) or 0)
            if pt["project_id"] != project_id:
                raise ProjectError(Msg("project.err.part_not_found"))
        except ProjectError:
            return JSONResponse({"ok": False}, status_code=404)
        lang = lang_of(request)
        sl = ps._slicing()
        slicing_on = bool(sl is not None and sl.enabled)
        on_part = {f["file_id"] for f in ps.files(pt["id"]) if f["state"] != "retired"} | {pt.get("source_file_id")}
        out = []
        q = str(qp.get("q", ""))[:100].strip().lower()
        # The database picks the files by extension and name, newest first, and stops at 50 (Kvalitet P1): it is
        # asked on every keystroke. SQLite lowers only A–Z, so a search with other letters (æ, ø, å, ї …) is
        # matched here instead, still among the files with the right extensions only.
        where = " OR ".join(["original_name LIKE ?"] * len(ARCHIVE_PICK_EXTS))
        args: List[Any] = ["%" + e for e in ARCHIVE_PICK_EXTS]
        sql = f"SELECT * FROM files WHERE deleted_at IS NULL AND ({where})"  # noqa: S608 (only placeholders)
        if q and q.isascii():
            sql += " AND instr(lower(original_name), ?) > 0"
            args.append(q)
        sql += " ORDER BY id DESC" + (" LIMIT 50" if not q or q.isascii() else "")
        for row in jobs.archive.db.all(sql, args):
            f = jobs.archive._decode(row)
            if q and q not in f["original_name"].lower():
                continue
            prof = f.get("profile") or {}
            source = prof.get("format") == "source"
            why = None
            if f["id"] in on_part:
                why = "project.arch.on_part"
            elif source and not slicing_on:
                why = "project.arch.needs_slicing"
            elif not source and not (prof.get("printer_key") and prof.get("nozzle")):
                why = "project.err.file_no_type"
            folder = jobs.archive.folder(f["folder_id"]) if f.get("folder_id") else None
            out.append({"id": f["id"], "name": f["original_name"], "source": source,
                        "type": "" if source else type_label(prof.get("printer_key"), prof.get("nozzle")),
                        "folder": tr.text(Msg("files.root"), lang) if folder is None else folder["name"],
                        "date": str(f.get("created_at") or "")[:10], "why": tr.t(why, lang) if why else ""})
            if len(out) >= 50:
                break
        return JSONResponse({"ok": True, "files": out})

    @app.get("/api/projects/picker")
    async def api_picker(request: Request) -> JSONResponse:
        """?project=<id> for a project, nothing for the pool."""
        require(request, "operator")
        pid = _int(request.query_params.get("project"))
        if pid is not None and ps.get(pid) is None:
            return JSONResponse({"ok": False}, status_code=404)
        lang = lang_of(request)
        data = picker(pid, lang)
        # What is saved now, so the dialog keeps a ticked row as a row and shows entries that cover no printer.
        data["allocs"] = [{k: a[k] for k in ("id", "scope", "ref", "name", "printers")} for a in alloc_rows(pid, lang)]
        # Whether any part has an approved file: without one, "Only with an approved file" is off and says why.
        data["approved"] = bool(pid is not None and any(ps.approved_files(pt["id"]) for pt in ps.parts(pid)))
        if pid is not None:
            data["pool"] = picker(None, lang)["printers"]  # the same printers, as the pool has them
            data["pool_allocs"] = [{k: a[k] for k in ("id", "scope", "ref", "name", "printers")}
                                   for a in alloc_rows(None, lang)]
        return JSONResponse(data, headers={"Cache-Control": "no-store"})

    @app.post("/api/projects/choose")
    async def api_choose(request: Request) -> JSONResponse:
        """{"project": id | null, "reserved": part | null, "pool": part | null}; a part is {"printers": [id, …],
        "rows": [row ticked as a whole, …], "drop": [allocation id, …]}. Both are saved in one transaction."""
        s, body = await json_of(request)
        lang = lang_of(request)
        pid = _int(body.get("project")) if body.get("project") is not None else None

        def part(x: Any) -> Optional[Dict[str, Any]]:
            if not isinstance(x, dict):
                return None
            return {"printers": [str(v) for v in (x.get("printers") or [])][:5000],
                    "rows": [str(v) for v in (x.get("rows") or [])][:500],
                    "drop": [v for v in (x.get("drop") or []) if isinstance(v, int)][:5000]}
        reserved, pool = part(body.get("reserved")) if pid is not None else None, part(body.get("pool"))
        before = {x for a in ps.allocations(pid) for x in ps.printers_of(a)} | ps.pool()
        try:
            r = ps.choose_all(pid, reserved, pool, layout(), s.user.username)
        except ProjectError as exc:
            return JSONResponse({"ok": False, "message": tr.text(exc.msg, lang)}, status_code=409)
        after = {x for a in ps.allocations(pid) for x in ps.printers_of(a)} | ps.pool()
        for x in before | after:
            if x in manager.configs:
                refresh(x)
        return set_flash(JSONResponse({"ok": True, **r}), Msg("project.pick.saved", n=r["printers"]))

    @app.post("/api/projects/clear")
    async def api_clear(request: Request) -> JSONResponse:
        """{"printer": id, "verdict": "accepted" | "rejected" | null}. null = Ready for projects."""
        s, body = await json_of(request)
        lang = lang_of(request)
        pid = str(body.get("printer", ""))
        verdict = body.get("verdict")
        try:
            c = body.get("confirm")
            r = ps.clear(pid, verdict if verdict in ("accepted", "rejected") else None, s.user.username,
                         confirm=c if c in ("stopped", "end_unseen") else None)
        except NeedsConfirm as exc:
            # The page asks this one question, and sends again with "confirm": <kind> (review N5).
            return JSONResponse({"ok": False, "confirm": tr.text(exc.msg, lang), "kind": exc.kind,
                                 "confirm_ok": tr.t("project.confirm.ok", lang)}, status_code=409)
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
            one = "_one" if r["verdict"] == "accepted" and r["parts"] == 1 else ""
            text = tr.t(f"project.cleared.{r['verdict']}{one}", lang, name=name, n=r["parts"])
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
        text = tr.t("project.undo.done_one" if done == 1 else "project.undo.done", lang, n=done) + \
            (" " + tr.t("project.undo.late", lang, n=late) if late else "")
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
