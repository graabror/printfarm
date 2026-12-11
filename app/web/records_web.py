"""Quality records in the web app (docs/features/quality-records.md).

Pages: ``/records`` (list, filters, CSV), ``/records/{id}`` (graph, photo, facts, inspection), ``/records/{id}/report``
(the stored report), ``/records/{id}/export`` (pick what goes into a report or a zip), ``/files/qualified`` (Files ›
Qualified files) and ``/settings/records`` (admin). The feature switch ``records`` hides them all
(app/features.py answers 404), and nothing here is registered as a template helper that costs anything while it
is off.

Roles (design 5): viewers see the records and export a report; operators inspect, correct and download the folder
as a zip; admins change the settings, revoke a qualification and delete a record. Every verdict, correction,
revocation, deletion and settings change is audited. The pages never show the server's folder path.
"""
from __future__ import annotations

import asyncio
import csv
import io
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import quote, urlencode

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.background import BackgroundTask

from app.auth import csrf_ok
from app.db import PerWrite
from app.domain import record_report
from app.domain.records import (DEFECTS, SETTINGS, STATES, VERDICTS, ZIP_PARTS, RecordError, RecordService,
                                 mask_serial)
from app.i18n import Msg, Translator
from app.web.flash import set_flash

# A stored report is our own file, but it is served as a page: nothing in it may run or load from elsewhere.
REPORT_CSP = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"


def _local(iso: Optional[str], seconds: bool = False) -> str:
    if not iso:
        return ""
    try:
        return datetime.fromisoformat(iso).astimezone().strftime("%Y-%m-%d %H:%M" + (":%S" if seconds else ""))
    except ValueError:
        return iso


def _cell(value: Any) -> str:
    """A CSV cell that a spreadsheet never reads as a formula."""
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        return str(value)
    v = str(value)
    return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


def _csv(rows: List[List[Any]], name: str) -> Response:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    for r in rows:
        w.writerow([_cell(c) for c in r])
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


def _report_response(html: str, name: str, download: bool) -> Response:
    disp = "attachment" if download else "inline"
    return Response(html, media_type="text/html; charset=utf-8",
                    headers={"Content-Security-Policy": REPORT_CSP, "Cache-Control": "no-store",
                             "X-Content-Type-Options": "nosniff",
                             "Content-Disposition": f'{disp}; filename="{name}"'})


def badge_for(records: RecordService) -> Callable[[Dict[str, Any]], Dict[str, Any]]:
    """For templates: the qualification badge of an archive file ({"state", "id"}). One read for a whole page (it
    is read again only after a write), and nothing at all while the feature is off: the template asks
    ``feature('records')`` first."""
    cache = PerWrite(records.db, records.qualification_map)

    def badge(f: Dict[str, Any]) -> Dict[str, Any]:
        if not f or not f.get("sha256"):
            return {"state": "", "id": None}
        try:
            return cache.get().get(f["sha256"]) or {"state": "", "id": None}
        except Exception:  # noqa: BLE001  a badge never breaks the file list
            return {"state": "", "id": None}
    return badge


def register(app: FastAPI, *, records: RecordService, jobs: Any, require: Callable[..., Any],
             render: Callable[..., HTMLResponse], forbidden: Callable[[], Exception], tr: Translator,
             lang_of: Callable[[Request], str], form_with_csrf: Callable[..., Any]) -> None:
    manager = jobs.manager

    def err(exc: RecordError, lang: str) -> str:
        return tr.t(exc.key, lang, **exc.params)

    def printers() -> List[List[str]]:
        seen = {r["printer_id"]: r["printer_name"] for r in records.db.all(
            "SELECT DISTINCT printer_id, printer_name FROM quality_records")}
        for pid, cfg in manager.configs.items():
            seen.setdefault(pid, cfg.name)
        return sorted([[k, v] for k, v in seen.items()], key=lambda x: x[1].lower())

    def csv_url(path: str, request: Request) -> str:
        q = [(k, v) for k, v in request.query_params.multi_items() if k != "format"] + [("format", "csv")]
        return path + "?" + urlencode(q)

    # --- list ---------------------------------------------------------------------------------------
    @app.get("/records", response_class=HTMLResponse)
    async def records_list(request: Request) -> Response:
        s = require(request)
        qp = request.query_params
        printer, verdict, state = qp.get("printer", ""), qp.get("verdict", ""), qp.get("state", "")
        model = qp.get("model", "")
        since, until = qp.get("from", ""), qp.get("to", "")

        def day(v: str, add: int = 0) -> str:
            try:
                d = datetime.strptime(v, "%Y-%m-%d") + timedelta(days=add)
            except ValueError:
                return ""
            return d.astimezone().astimezone(timezone.utc).isoformat(timespec="seconds")  # armed_at is stored in UTC

        rows = records.list(printer=printer, verdict=verdict, state=state, model=model, since=day(since),
                            until=day(until, 1))
        if qp.get("format") == "csv":
            out = [["id", "folder", "printer", "model", "file", "sha256", "material", "nozzle", "plate", "state",
                    "outcome", "verdict", "defects", "note", "lot", "inspected_by", "inspected_at", "armed_at",
                    "started_at", "ended_at", "qualified", "revoked_reason"]]
            for r in rows:
                out.append([r["id"], r["folder"], r["printer_name"], r["model"], r["file_name"], r["file_sha256"],
                            r["material"], r["nozzle"], r["plate_type"], r["state"], r["outcome"], r["verdict"],
                            ",".join(r["defects"]), r["note"], r["lot"], r["verdict_by"], _local(r["verdict_at"], True),
                            _local(r["armed_at"], True), _local(r["started_at"], True), _local(r["ended_at"], True),
                            "yes" if r["verdict"] == "approved" and not r["revoked_at"] else "no", r["revoke_reason"]])
            return _csv(out, "quality-records.csv")
        models = sorted({r["model"] for r in records.db.all("SELECT DISTINCT model FROM quality_records")})
        return render(request, "records.html", s, rows=rows, printers=printers(), models=models,
                      f={"printer": printer, "verdict": verdict, "state": state, "model": model, "from": since,
                         "to": until}, verdicts=VERDICTS, states=STATES, local=_local,
                      csv_url=csv_url("/records", request), free=records.free_bytes())

    # --- one record ----------------------------------------------------------------------------------
    @app.get("/records/{rid}", response_class=HTMLResponse)
    async def record_page(request: Request, rid: int) -> Response:
        s = require(request)
        rec = records.get(rid)
        if rec is None:
            return HTMLResponse("Not found", status_code=404)
        lang = lang_of(request)
        t = lambda k, **p: tr.t(k, lang, **p)  # noqa: E731
        events = [{"time": e.get("time"), "text": record_report.event_text(t, e)}
                  for e in records.events(rec, last=200)]
        data = records.data(rec)
        p0 = data.get("printer_at_start") or {}
        job = jobs.get(rec["job_id"]) if rec["job_id"] else None
        return render(request, "record.html", s, rec=rec, data=data, events=events, photos=records.photos(rec),
                      reports=records.reports(rec), history=records.history(rid), defects=DEFECTS, verdicts=VERDICTS,
                      local=_local, can_inspect=s.user.has_role("operator"), is_admin=s.user.has_role("admin"),
                      serial=mask_serial(p0.get("serial")), sums_ok=records.sums_ok(rec), job=job,
                      default_verdict=records.default_verdict(rec),
                      warnings=[record_report.warning_text(t, w) for w in rec["warnings"]],
                      qual=records.qualification(rec["file_sha256"], rec["model"]),
                      error=request.query_params.get("error", ""))

    @app.get("/api/records/{rid}/series")
    async def record_series(request: Request, rid: int) -> Response:
        require(request)
        rec = records.get(rid)
        if rec is None:
            return JSONResponse({"detail": "not found"}, status_code=404)
        return JSONResponse({**records.series(rec), "state": rec["state"]}, headers={"Cache-Control": "no-store"})

    @app.get("/records/{rid}/photo/{name}")
    async def record_photo(request: Request, rid: int, name: str) -> Response:
        require(request)
        rec = records.get(rid)
        types = record_report.PHOTO_TYPES
        if rec is None or "/" in name or "\\" in name or name.startswith(".") or Path(name).suffix not in types:
            return Response(status_code=404)
        p = records.folder(rec) / "photos" / name
        if not p.is_file():
            return Response(status_code=404)
        # SVG from the simulator: shown as an image, never as a page (CSP keeps scripts out either way)
        return FileResponse(p, media_type=types[Path(name).suffix],
                            headers={"Cache-Control": "private, max-age=60",
                                     "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})

    # --- the report and the export ---------------------------------------------------------------------
    @app.get("/records/{rid}/report")
    async def record_report_page(request: Request, rid: int) -> Response:
        """A stored report (``?v=n``, else the newest). Before the inspection: the record as it is now, marked as a
        preview and not stored."""
        require(request)
        rec = records.get(rid)
        if rec is None:
            return Response(status_code=404)
        v = request.query_params.get("v", "")
        download = request.query_params.get("download") == "1"
        p = records.report_path(rec, int(v)) if v.isdigit() else records.latest_report(rec)
        if p is not None:
            return _report_response(p.read_text(encoding="utf-8"), f"QA-report-{rid}-{p.stem.rsplit('-', 1)[-1]}.html",
                                    download)
        if v:
            return Response(status_code=404)
        html = await asyncio.to_thread(records.preview_report, rid)
        return _report_response(html, f"QA-report-{rid}-preview.html", download)

    @app.get("/records/{rid}/export", response_class=HTMLResponse)
    async def record_export(request: Request, rid: int) -> Response:
        s = require(request)
        rec = records.get(rid)
        if rec is None:
            return HTMLResponse("Not found", status_code=404)
        return render(request, "record_export.html", s, rec=rec, parts=record_report.PARTS,
                      ticked=records.export_defaults(), versions=records.reports(rec), zip_parts=ZIP_PARTS,
                      can_zip=s.user.has_role("operator"))

    @app.get("/records/{rid}/export/report")
    async def record_export_report(request: Request, rid: int) -> Response:
        """The chosen parts of a stored version (an extract that says so), or of the preview before the inspection."""
        require(request)
        rec = records.get(rid)
        if rec is None:
            return Response(status_code=404)
        parts = record_report.parse_parts(request.query_params.getlist("part"))
        download = request.query_params.get("download") == "1"
        versions = records.reports(rec)
        v = request.query_params.get("v", "")
        if not versions:
            html = await asyncio.to_thread(records.preview_report, rid, parts)
            return _report_response(html, f"QA-report-{rid}-preview.html", download)
        n = int(v) if v.isdigit() else versions[-1]
        html = await asyncio.to_thread(records.export_report, rid, n, parts)
        if html is None:
            return Response(status_code=404)
        return _report_response(html, f"QA-report-{rid}-v{n}-extract.html", download)

    @app.get("/records/{rid}/folder.zip")
    async def record_zip(request: Request, rid: int) -> Response:
        """The folder, or the chosen sub-folders of it. Operators only: it holds the exact file and the raw data."""
        require(request, "operator")
        rec = records.get(rid)
        if rec is None:
            return Response(status_code=404)
        chosen = request.query_params.getlist("part")
        parts = [p for p in ZIP_PARTS if p in chosen] if chosen or request.query_params.get("pick") else None
        fd, name = tempfile.mkstemp(suffix=".zip")
        tmp = Path(name)
        os.close(fd)
        await asyncio.to_thread(records.zip_folder, rec, tmp, parts)
        return FileResponse(tmp, media_type="application/zip", filename=Path(rec["folder"]).name + ".zip",
                            background=BackgroundTask(lambda: tmp.unlink(missing_ok=True)))

    # --- inspection ------------------------------------------------------------------------------------
    def _verdict_args(data: Dict[str, Any]) -> Dict[str, Any]:
        defects = data.get("defects")
        if isinstance(defects, str):
            defects = [d for d in defects.split(",") if d]
        if not isinstance(defects, list):
            defects = []
        return {"defects": [str(d) for d in defects], "note": str(data.get("note") or ""),
                "lot": str(data.get("lot") or ""), "plate_type": str(data.get("plate_type") or "")}

    @app.post("/records/{rid}/verdict")
    async def record_verdict_form(request: Request, rid: int) -> Response:
        s = require(request, "operator")
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        data: Dict[str, Any] = {k: str(v) for k, v in form.items()}
        data["defects"] = [str(v) for v in form.getlist("defects")]
        lang = lang_of(request)
        try:
            await asyncio.to_thread(records.verdict, rid, data.get("verdict", ""), s.user.username,
                                    **_verdict_args(data))
        except RecordError as exc:
            if exc.key == "record.err.not_found":
                return HTMLResponse("Not found", status_code=404)
            return RedirectResponse(f"/records/{rid}?error={quote(err(exc, lang))}#inspect", status_code=303)
        return set_flash(RedirectResponse(f"/records/{rid}", status_code=303), Msg("record.flash.saved"))

    @app.post("/api/records/{rid}/verdict")
    async def record_verdict_api(request: Request, rid: int) -> Response:
        """{verdict, defects: [...], note, lot, plate_type}. Header X-CSRF-Token."""
        s = require(request, "operator")
        if not csrf_ok(s.csrf, request.headers.get("x-csrf-token")):
            raise forbidden()
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return JSONResponse({"ok": False, "message": "JSON"}, status_code=400)
        try:
            rec = await asyncio.to_thread(records.verdict, rid, str(body.get("verdict", "")), s.user.username,
                                          **_verdict_args(body))
        except RecordError as exc:
            status = 404 if exc.key == "record.err.not_found" else 409
            return JSONResponse({"ok": False, "key": exc.key, "message": err(exc, lang_of(request))}, status_code=status)
        return JSONResponse({"ok": True, "verdict": rec["verdict"], "report_version": rec["report_version"]})

    @app.post("/records/{rid}/revoke")
    async def record_revoke(request: Request, rid: int) -> Response:
        s = require(request, "admin")
        data = await form_with_csrf(request, s)
        try:
            records.revoke(rid, s.user.username, data.get("reason", ""))
        except RecordError as exc:
            return RedirectResponse(f"/records/{rid}?error={quote(err(exc, lang_of(request)))}", status_code=303)
        return set_flash(RedirectResponse(f"/records/{rid}", status_code=303), Msg("record.flash.revoked"))

    @app.post("/records/{rid}/delete")
    async def record_delete(request: Request, rid: int) -> Response:
        s = require(request, "admin")
        await form_with_csrf(request, s)
        try:
            records.delete(rid, s.user.username)
        except RecordError as exc:
            return RedirectResponse(f"/records/{rid}?error={quote(err(exc, lang_of(request)))}", status_code=303)
        return set_flash(RedirectResponse("/records", status_code=303), Msg("record.flash.deleted"))

    # --- Files › Qualified files -------------------------------------------------------------------------
    @app.get("/files/qualified", response_class=HTMLResponse)
    async def qualified_files(request: Request) -> Response:
        s = require(request)
        qp = request.query_params
        model, material, q = qp.get("model", ""), qp.get("material", ""), qp.get("q", "")
        folder = int(qp["folder"]) if qp.get("folder", "").isdigit() else None
        rows = records.qualified_files(model=model, material=material, folder=folder, q=q)
        folders: Dict[Any, str] = {r["id"]: r["name"] for r in records.db.all("SELECT id, name FROM folders")}
        if qp.get("format") == "csv":
            out = [["file", "sha256", "folder", "model", "nozzle", "material", "plate", "qualified_at", "qualified_by",
                    "record", "record_folder", "report"]]
            for r in rows:
                f = r.get("file") or {}
                out.append([r["file_name"], r["file_sha256"], folders.get(f.get("folder_id"), ""), r["model"],
                            r["nozzle"], r["material"], r["plate_type"], _local(r["verdict_at"], True), r["verdict_by"],
                            r["id"], r["folder"], f"/records/{r['id']}/report"])
            return _csv(out, "qualified-files.csv")
        all_rows = records.qualified_files()
        return render(request, "files_qualified.html", s, rows=rows, folders=folders, local=_local,
                      models=sorted({r["model"] for r in all_rows}),
                      materials=sorted({r["material"] for r in all_rows if r["material"]}),
                      f={"model": model, "material": material, "q": q, "folder": folder},
                      csv_url=csv_url("/files/qualified", request))

    # --- Settings › Quality records ------------------------------------------------------------------------
    @app.get("/settings/records", response_class=HTMLResponse)
    async def records_settings(request: Request) -> Response:
        s = require(request, "admin")
        return render(request, "admin_records.html", s, st=records.settings(), limits=SETTINGS,
                      parts=record_report.PARTS, ticked=records.export_defaults(), free=records.free_bytes(),
                      error=request.query_params.get("error", ""), saved=request.query_params.get("saved"))

    @app.post("/settings/records")
    async def records_settings_save(request: Request) -> Response:
        s = require(request, "admin")
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        values: Dict[str, Any] = {k: str(form.get(k, "")) for k in SETTINGS}
        values["serial_full"] = form.get("serial_full", "") == "1"
        values["export_parts"] = ",".join(record_report.parse_parts(str(v) for v in form.getlist("part")))
        try:
            records.save_settings(values, s.user.username)
        except RecordError as exc:
            return RedirectResponse(f"/settings/records?error={quote(err(exc, lang_of(request)))}", status_code=303)
        return RedirectResponse("/settings/records?saved=1", status_code=303)
