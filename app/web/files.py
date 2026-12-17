"""Web pages for the file archive (milestone C, part 1): folders, upload and "file first, then printer"."""
from __future__ import annotations

import asyncio
import json

import shutil
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.datastructures import UploadFile

from app.web.flash import set_flash
from app.auth import csrf_ok
from app.domain.archive import PROJECTS_FOLDER, TIME_SPANS, ArchiveError, is_projects_folder
from app.domain.requests import MAX_ANY_COUNT
from app.domain.jobs import CANCELLABLE as J_CANCELLABLE, QUEUEABLE as J_QUEUEABLE, JobError, JobService, feeder_msg, startable_feeder
from app.web.jobs import TRANSIENT as J_TRANSIENT
from app.files.profile import OK
from app.domain import slots as slots_mod
from app.domain.slicing import MATERIALS, SlicingError, variant_name
from app.domain.orca_exchange import project_name
from app.web.orca import open_link
from app.i18n import Msg, Translator
from app.models import display_model

KEPT_FILES, KEPT_HOLDERS = 10, 3  # files, and jobs or projects per file, named when some could not go in the trash
RUNNING_LIST = ("PREPARING", "PRINTING", "PAUSED", "BUSY")


def human_size(n: Optional[int]) -> str:
    if n is None:
        return "?"
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"


def human_time(s: Optional[float]) -> str:
    if not s:
        return ""
    m = int(s // 60)
    return f"{m // 60}h {m % 60:02d}m" if m >= 60 else f"{m}m"


def _int(v: Any) -> Optional[int]:
    try:
        return int(str(v)) if v not in (None, "") else None
    except ValueError:
        return None


def _num(v: Any) -> Optional[float]:
    try:
        return float(str(v).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None


def register(
    app: FastAPI,
    *,
    jobs: JobService,
    require: Callable[..., Any],
    render: Callable[..., HTMLResponse],
    forbidden: Callable[[], Exception],
    tr: Translator,
    lang_of: Callable[[Request], str],
    err_text: Callable[[Exception, str], str],
) -> None:
    archive = jobs.archive
    manager = jobs.manager

    async def checked_form(request: Request, s: Any) -> Dict[str, str]:
        form = await request.form()
        data = {k: str(v) for k, v in form.items()}
        if not csrf_ok(s.csrf, data.get("csrf")):
            raise forbidden()
        return data

    def file_view(f: Dict[str, Any], lang: str) -> Dict[str, Any]:
        p = f["profile"]
        return {
            **f,
            "materials": ", ".join(p.get("materials") or []) or tr.t("ui.unknown", lang),
            "nozzle": p.get("nozzle"),
            "printer_key": p.get("printer_key"),
            "model_name": display_model(p.get("printer_key")),
            "size_text": human_size(f["size"]),
            # The file type badge on the card (GCODE.3MF, BGCODE, STL …), from the name
            "type_label": (lambda n: "GCODE.3MF" if n.endswith(".gcode.3mf") else n.rsplit(".", 1)[-1].upper()
                           if "." in n else "?")(str(f.get("original_name", "")).lower()),
            "time_text": human_time(p.get("estimated_s")),
            "profile_error_text": tr.text(f["profile_error"], lang) if f.get("profile_error") else None,
            "thumb": f"/files/{f['id']}/thumb.png" if f.get("thumb_path") and Path(f["thumb_path"]).exists() else None,
        }

    def printer_choices(f: Dict[str, Any], lang: str) -> List[Dict[str, Any]]:
        """All printers, with whether the file fits. Only those that fit and accept files can be chosen."""
        out = []
        for v in manager.views():
            cfg = manager.configs[v["id"]]
            caps = manager.adapters[v["id"]].capabilities()
            reasons: List[str] = []
            keys: List[str] = []  # the reasons as keys, for the combined line when none fits
            if cfg.read_only:
                reasons.append(tr.t("job.block.read_only", lang))
            elif jobs.in_maintenance(cfg.id):
                reasons.append(tr.t("job.block.maintenance", lang))
            elif not (caps.upload and caps.start):
                reasons.append(tr.t("files.no_upload", lang))
            else:
                verdict = jobs.fit(cfg.id, f)
                if verdict.status != OK:
                    reasons.extend(tr.text(r, lang) for r in verdict.reasons)
                    keys = [getattr(r, "key", "") for r in verdict.reasons]
            # The file fits, but the printer is busy or without contact: shown, but cannot be chosen.
            busy = [tr.text(m, lang) for m in jobs.availability_blockers(cfg.id)] if not reasons else []
            # Beta report #13 (operator 2026-11-27): the actual state at each printer, not only "Idle".
            # Finished and Failed can be chosen (the plate is confirmed before the start); one that is
            # printing cannot.
            fl = v["fields"]
            st = fl["state"]["value"] if fl["state"]["known"] else None
            pct = fl.get("progress_pct", {})
            rem = fl.get("remaining_s", {})
            eta = None
            if st in RUNNING_LIST and rem.get("known") and rem.get("value") is not None:
                eta = (datetime.now(timezone.utc) + timedelta(seconds=float(rem["value"]))).isoformat(timespec="minutes")
            state_text = tr.t(f"state.{st}", lang) if st else tr.t("ui.unknown", lang)
            if st in RUNNING_LIST and pct.get("known") and pct.get("value") is not None:
                state_text += f" {float(pct['value']):.0f} %"
            out.append({"id": cfg.id, "name": cfg.name, "model": cfg.model, "simulated": v["simulated"],
                        "fits": not reasons, "ready": not reasons and not busy, "busy": busy, "reasons": reasons, "keys": keys,
                        "nozzle": _nozzle_of(cfg.id), "read_only": cfg.read_only, "state": st,
                        "state_text": state_text, "eta": eta, "running": st in RUNNING_LIST,
                        "plate": st in ("FINISHED", "FAILED", "STOPPED")})
        return sorted(out, key=lambda x: (not x["ready"], not x["fits"], x["name"].lower()))

    def no_fit_summary(fv: Dict[str, Any], printers: List[Dict[str, Any]], lang: str) -> Optional[str]:
        """One line when no printer fits for the same reason (2026-11-30: a file sliced for P1P, the farm has
        none),
                instead of the reason only being repeated for each printer.
        """
        if any(p["fits"] for p in printers):
            return None
        checked = [p for p in printers if p["keys"]]
        if not checked:
            return None
        # No printer of the file's model: the Bambu printers of other models say "model", Prusa says "file
        # type"
        if all({"file.chk.model", "file.chk.format"} & set(p["keys"]) for p in checked) and \
                any("file.chk.model" in p["keys"] for p in checked):
            models = ", ".join(sorted({p["model"] for p in checked}))
            return tr.t("files.no_fit.model", lang, file_model=fv["model_name"], models=models)
        if all("file.chk.nozzle" in p["keys"] for p in checked) and fv.get("nozzle"):
            return tr.t("files.no_fit.nozzle", lang, model=fv["model_name"], nozzle=f"{fv['nozzle']:g}")
        return None

    RESLICE_FIXES = {"file.chk.model", "file.chk.format", "file.chk.nozzle"}

    def notfit_groups(printers: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """"Does not fit" grouped per model and nozzle (operator 2026-12-03: the action first, not 56 lines).
                ``reslice`` is true when a new slicing for the model and nozzle solves everything that is wrong (wrong model, file type or
                nozzle). Otherwise the reason is shown once for the group.
        """
        groups: Dict[Any, Dict[str, Any]] = {}
        for p in printers:
            if p["fits"]:
                continue
            reslice = bool(p["keys"]) and set(p["keys"]) <= RESLICE_FIXES and not p["read_only"] and bool(p["nozzle"])
            k = (p["model"], p["nozzle"], reslice, tuple(p["reasons"]) if not reslice else ())
            g = groups.setdefault(k, {"model": p["model"], "nozzle": p["nozzle"], "reslice": reslice,
                                      "target": f"{p['model']}|{p['nozzle']:g}" if reslice else None,
                                      "reason": " ".join(p["reasons"]), "n": 0})
            g["n"] += 1
        return sorted(groups.values(), key=lambda g: (not g["reslice"], -g["n"], g["model"].lower()))

    def send_targets(f: Dict[str, Any]) -> Dict[str, Any]:
        """Models and racks with printers the file fits ("any idle")."""
        models, rack_ids = set(), []
        is_source = (f.get("profile") or {}).get("format") == "source"  # sliced per printer: all fit
        for v in manager.views():
            cfg = manager.configs[v["id"]]
            if cfg.read_only or (not is_source and jobs.fit(cfg.id, f).status != OK):
                continue
            models.add(cfg.model)
            if cfg.rack_id and cfg.rack_id not in rack_ids:
                rack_ids.append(cfg.rack_id)
        name = getattr(jobs.requests, "rack_name", lambda x: x)
        return {"send_models": sorted(models), "send_racks": [{"id": r, "name": name(r)} for r in rack_ids]}

    def ready_counts(rows: List[Dict[str, Any]]) -> Dict[int, int]:
        """How many printers can accept each file now (measured 2026-12-06: the night operator opened the print
        dialog
                for file after file just to see if anything was idle). The same rule as "ready" on the file page: the file (or one of
                the versions) fits, and the printer accepts files and is idle and connected. Finished and Failed count.
        """
        free = []
        for v in manager.views():
            cfg = manager.configs[v["id"]]
            caps = manager.adapters[v["id"]].capabilities()
            if cfg.read_only or jobs.in_maintenance(cfg.id) or not (caps.upload and caps.start):
                continue
            if not jobs.availability_blockers(cfg.id):
                free.append(cfg.id)
        out: Dict[int, int] = {}
        for r in rows:
            versions = [f for f in (archive.get(i) for i in r["version_ids"]) if f is not None]
            out[r["id"]] = sum(1 for pid in free if any(jobs.fit(pid, f).status == OK for f in versions))
        return out

    def send_to(request: Request) -> Optional[Dict[str, Any]]:
        """The printer the operator came from ("Print on this …" in the printer panel), from ?printer=<id>."""
        pid = request.query_params.get("printer", "")[:100]
        cfg = manager.configs.get(pid) if pid else None
        return {"id": cfg.id, "name": cfg.name, "model": cfg.model} if cfg else None

    def archive_page(request: Request, s: Any, folder_id: Optional[int], error: Optional[str] = None,
                     status_code: int = 200, notice: Optional[str] = None,
                     kept: Optional[Dict[str, Any]] = None) -> HTMLResponse:
        lang = lang_of(request)
        qp = request.query_params
        if folder_id is not None and archive.folder(folder_id) is None:
            folder_id = None
        flt = {"q": qp.get("q", "")[:100], "model": qp.get("model", "")[:20], "material": qp.get("material", "")[:20],
               "sort": qp.get("sort", "date"), "order": "asc" if qp.get("order") == "asc" else "desc",
               "view": qp.get("view") if qp.get("view") in ("list", "grid") else "",
               "nozzle": qp.get("nozzle", "")[:6], "time": qp.get("time", "") if qp.get("time") in TIME_SPANS else ""}
        # Without a choice in the address: the browser remembers the choice (files.js), and a wide screen gets
        # a list (#11, 2026-11-27).
        searching = bool(flt["q"] or flt["model"] or flt["material"] or flt["nozzle"] or flt["time"])
        found = archive.search(folder_id, q=flt["q"], model_key=flt["model"], material=flt["material"],
                               sort=flt["sort"], desc=flt["order"] == "desc", nozzle=flt["nozzle"], time=flt["time"])
        target = send_to(request)
        if target:  # only files that fit the printer
            found = [f for f in found if jobs.fit(target["id"], f).status == OK]
        # Versions (docs/features/queue-and-start.md): the files in a group are shown as one card (the first in the list),
        # with all as alternatives when printing.
        shown, head = [], {}
        for f in found:
            g = f.get("group_id")
            if g and g in head:
                continue  # shown on the card of the first file in the group
            row = {**file_view(f, lang), "prints": f["prints"], "version_ids": [f["id"]]}
            if g:
                head[g] = row
                row["version_ids"] = [v["id"] for v in archive.versions(f["id"])]
            shown.append(row)
        counts = ready_counts([r for r in shown if not r.get("profile_error")])
        for r in shown:
            r["ready_n"] = counts.get(r["id"])
        st = archive.stats()
        st["size_text"], st["free_text"] = human_size(st["size"]), human_size(st["free"])
        facets = archive.facets()
        sl = getattr(jobs, "slicing", None)
        lang = lang_of(request)
        return render(request, "files.html", s, status_code=status_code, folder_id=folder_id,
                      slice_gui_url=open_link(sl.db) if sl is not None and sl.feature_on() else "",
                      orca_mirror=bool(sl is not None and getattr(sl, "mirror", None) is not None),
                      crumbs=labelled(archive.path(folder_id), lang),
                      folders=[] if searching else labelled(archive.folders(folder_id), lang),
                      tree=labelled(archive.tree(), lang), all_folders=labelled_paths(archive.all_folders(), lang),
                      stats=st, flt=flt, searching=searching,
                      model_choices=[{"key": k, "name": display_model(k)} for k in facets["models"]],
                      material_choices=facets["materials"], nozzle_choices=facets["nozzles"],
                      files=shown,
                      error=error, notice=notice, kept=kept, send_to=target)

    # The projects folder stays "projects" on disk; the app shows it translated and it cannot be renamed (item 7).
    def labelled(rows: List[Dict[str, Any]], lang: str) -> List[Dict[str, Any]]:
        return [{**r, "name": tr.t("files.projects_root", lang), "fixed": True} if is_projects_folder(r) else r
                for r in rows]

    def labelled_paths(rows: List[Dict[str, Any]], lang: str) -> List[Dict[str, Any]]:
        out = []
        for r in rows:
            first, sep, rest = r["path"].partition(" / ")
            if first.lower() == PROJECTS_FOLDER:
                r = {**r, "path": tr.t("files.projects_root", lang) + sep + rest}
            out.append(r)
        return out

    def back(folder_id: Optional[int]) -> RedirectResponse:
        return RedirectResponse("/files" + (f"?folder={folder_id}" if folder_id is not None else ""), status_code=303)

    @app.get("/files", response_class=HTMLResponse)
    async def files_list(request: Request) -> HTMLResponse:
        s = require(request)
        return archive_page(request, s, _int(request.query_params.get("folder")))

    # --- trash and multi-select (before /files/{file_id}) -----------------------------------
    @app.get("/files/trash", response_class=HTMLResponse)
    async def files_trash(request: Request) -> HTMLResponse:
        s = require(request)
        lang = lang_of(request)
        return render(request, "files_trash.html", s, files=[file_view(f, lang) for f in archive.trash()])

    @app.post("/files/trash/purge")
    async def files_purge(request: Request) -> Response:
        s = require(request, "operator")
        data = await checked_form(request, s)
        archive.purge(s.user.username, _int(data.get("days")))
        return set_flash(RedirectResponse("/files/trash", status_code=303), Msg("flash.trash_emptied"))

    @app.post("/files/bulk")
    async def files_bulk(request: Request) -> Response:
        s = require(request, "operator")
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        lang = lang_of(request)
        ids = [i for i in (_int(v) for v in form.getlist("ids")) if i is not None]
        action = str(form.get("action", ""))
        here = _int(form.get("here"))
        if not ids:
            return archive_page(request, s, here, error=tr.t("files.err.none_selected", lang), status_code=400)
        try:
            if action in ("group", "ungroup"):
                n = archive.group(ids, s.user.username) if action == "group" else archive.ungroup(ids, s.user.username)
                return set_flash(back(here), Msg("flash.grouped" if action == "group" else "flash.ungrouped", n=n))
            done, skipped = archive.bulk(ids, action, s.user.username, _int(form.get("folder_id")))
        except ArchiveError as exc:
            return archive_page(request, s, here, error=err_text(exc, lang), status_code=409)
        if skipped:
            # Which files stayed and what uses them, with links (feedback #45). The rest are no longer there.
            stayed: List[Dict[str, Any]] = []
            kinds: set = set()
            for fid in dict.fromkeys(ids) if action == "delete" else ():
                f = archive.get(fid)
                if f is not None and not f.get("deleted_at"):
                    by = archive.holders(fid)
                    kinds |= {h["kind"] for h in by}
                    stayed.append({"id": fid, "name": f["original_name"], "by": by[:KEPT_HOLDERS], "more": len(by) - KEPT_HOLDERS})
            if stayed:
                return archive_page(request, s, here, kept={"done": done, "files": stayed[:KEPT_FILES],
                                                            "n": len(stayed), "kinds": sorted(kinds), "more": len(stayed) - KEPT_FILES})
            return archive_page(request, s, here, notice=tr.t("files.bulk_gone", lang, done=done, skipped=skipped))
        if action == "delete":
            return set_flash(back(here), Msg("flash.trashed_n", n=done), undo_restore=ids)
        if action == "restore":
            return set_flash(back(here), Msg("flash.restored_n", n=done))
        folder = archive.folder(_int(form.get("folder_id")) or -1) if action == "move" else None
        return set_flash(back(here), Msg("flash.moved_n", n=done, folder=folder["name"] if folder else tr.t("files.root", lang)))

    @app.post("/files")
    async def files_upload(request: Request) -> Response:
        s = require(request, "operator")
        lang = lang_of(request)
        limit = archive.max_file_bytes
        try:
            if int(request.headers.get("content-length", "0")) > limit + 1024 * 1024:
                return HTMLResponse(tr.t("job.err.too_large", lang), status_code=413)
        except ValueError:
            return HTMLResponse("Bad request", status_code=400)
        form = await request.form(max_files=1, max_fields=10)
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        folder_id = _int(form.get("folder_id"))
        upload = form.get("file")
        if not isinstance(upload, UploadFile) or not upload.filename:
            return archive_page(request, s, folder_id, error=tr.t("jobs.err.choose_file", lang), status_code=400)
        tmpdir = Path(tempfile.mkdtemp(prefix="pf-upload-", dir=str(archive.files_dir)))
        try:
            tmp = tmpdir / "fil"

            def receive() -> int:
                # Copying, SHA-256, profile and thumbnail can take seconds for large files: in a thread, so
                # the status wall and the other printers do not wait (review 2026-11-25, finding 38). The size
                # is checked along the way, also when the client does not give the length (finding 46).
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
                return archive.add(tmp, upload.filename, s.user.username, folder_id)

            file_id = await asyncio.to_thread(receive)
        except ArchiveError as exc:
            return archive_page(request, s, folder_id, error=err_text(exc, lang), status_code=400)
        finally:
            await upload.close()
            shutil.rmtree(tmpdir, ignore_errors=True)
        pid = str(form.get("printer", ""))[:100]
        suffix = f"?printer={quote(pid, safe='')}" if pid in manager.configs else ""
        return RedirectResponse(f"/files/{file_id}{suffix}", status_code=303)

    def _nozzle_of(pid: str) -> Optional[float]:
        v = manager.snapshot(pid).get("nozzle_diameter")
        return float(v.value) if v.known and v.value else None

    def slice_targets() -> List[Dict[str, Any]]:
        """Models and nozzles in the farm (read-only ones left out). Unknown nozzle: 0.4 mm as a suggestion.
        """
        by: Dict[Tuple[str, str], set] = {}
        for pid, cfg in manager.configs.items():
            if cfg.read_only:
                continue
            v = manager.snapshot(pid).get("nozzle_diameter")
            by.setdefault((cfg.vendor, cfg.model), set()).add(float(v.value) if v.known and v.value else None)
        out = []
        for (vendor, model), nzs in sorted(by.items(), key=lambda x: (x[0][0], x[0][1])):
            for n in sorted(x for x in nzs if x) or [0.4]:
                out.append({"key": f"{model}|{n:g}", "model": model, "nozzle": n, "vendor": vendor})
        return out

    def src_ok(source_id: int) -> Optional[Dict[str, Any]]:
        src = archive.get(source_id)
        return src if src is not None and not src.get("deleted_at") and Path(src["stored_path"]).is_file() else None

    # Files waiting in the exchange folder, checked against a failed slice job (docs/design/orca-gui.md, B2).
    # The check copies the file out first, so the result is remembered until the file changes.
    exchange_checked: Dict[Any, Optional[Msg]] = {}
    EXCHANGE_CHECK_MAX = 300 * 1024 * 1024

    def exchange_files(sl: Any, job: Dict[str, Any], lang: str) -> List[Dict[str, Any]]:
        ex = getattr(sl, "exchange", None)
        if ex is None or not ex.configured:
            return []
        out = []
        for item in ex.incoming():
            key = (item.key, job["id"])
            if key not in exchange_checked and item.size <= EXCHANGE_CHECK_MAX:
                tmpdir = Path(tempfile.mkdtemp(prefix="pf-exchange-", dir=str(archive.files_dir)))
                try:
                    got = ex.copy_out(item.name, tmpdir / "fil")
                    if got is None or got.key != item.key:
                        continue  # gone or still being written
                    if len(exchange_checked) > 500:
                        exchange_checked.clear()
                    exchange_checked[key] = sl.manual_problem(job, tmpdir / "fil", item.name)
                finally:
                    shutil.rmtree(tmpdir, ignore_errors=True)
            problem = exchange_checked.get(key)
            out.append({"name": item.name, "size": human_size(item.size),
                        "problem": tr.text(problem, lang) if problem is not None else None})
        return out

    def slice_view(lang: str, f: Dict[str, Any]) -> Dict[str, Any]:
        sl = getattr(jobs, "slicing", None)
        if sl is None:
            return {"slice_enabled": False}
        rows = []
        newest_failed = {j["id"] for j in sl.failed_recent()} if getattr(sl, "exchange", None) is not None \
            and sl.exchange.configured else set()
        for j in sl.for_source(f["id"]):
            err = fix = None
            if j["state"] == "failed":
                err = tr.t(f"slice.err.{j['error']}", lang) if tr.raw(f"slice.err.{j['error']}", lang) else \
                    tr.t("slice.err.slicer_failed", lang)
                # One concrete next step per error (docs/design/manual-slicing.md, C2). Unknown code: the
                # general one.
                code = j["error"] if tr.raw(f"slice.err.{j['error']}", lang) else "slicer_failed"
                fix = tr.t(f"slice.fix.{code}", lang) if tr.raw(f"slice.fix.{code}", lang) else None
            label = tr.t("slice.state.manual", lang, user=j["manual_by"]) if j.get("manual_by") else \
                tr.t(f"slice.state.{j['state']}", lang)
            extra: Dict[str, Any] = {}
            if j["state"] == "failed":
                # Open in OrcaSlicer (manual-slicing.md, A1): the slicer's project, otherwise the fallback with
                # the source file and the names of the profiles the app chose (unknown when it got no further).
                extra = {"has_project": sl.project_for(j["id"]) is not None,
                         "profiles_text": tr.t("slice.project.profiles", lang, printer=j["printer_profile"] or "–",
                                               process=j["process_profile"] or "–", filament=j["filament_profile"] or "–")
                         if j["printer_profile"] else tr.t("slice.project.no_profiles", lang),
                         "has_source": bool(src_ok(j["source_id"]))}
                if j["id"] in newest_failed:
                    extra["exchange_on"] = True
                    extra["exchange_name"] = project_name(j["id"], f.get("original_name") or "model", j["model"],
                                                          j["nozzle"], j["material"]) if extra["has_project"] else None
                    extra["exchange_files"] = exchange_files(sl, j, lang)
            rows.append({**j, "state_label": label, "error_text": err, "fix_text": fix, **extra})
        src = archive.get(f["source_id"]) if f.get("source_id") else None
        info = None
        if f.get("slice_info"):
            try:
                info = json.loads(f["slice_info"])
            except ValueError:
                info = None
        return {"slice_enabled": sl.enabled, "slice_jobs": rows, "slice_busy": any(r["state"] in ("queued", "sent", "slicing") for r in rows),
                "slice_targets": slice_targets(), "slice_materials": MATERIALS,
                "slice_variants": [v for v in sl.variants(f["id"]) if v],
                "slice_source": src, "slice_info": info, "slice_gui_url": open_link(sl.db) if sl.feature_on() else "",
                "reslice_source": (sl.source_for(f) or {}).get("id") if f["profile"].get("format") != "source" else None,
                "slice_problem": tr.text(sl.last_error, lang) if sl.last_error else None}

    def file_ctx(request: Request, f: Dict[str, Any]) -> Dict[str, Any]:
        """What the file page and the file panel show (the panel: operator 2026-12-01)."""
        file_id = f["id"]
        lang = lang_of(request)
        jobs_for_file = [j for j in jobs.list(200) if j.get("file_id") == file_id][:20]
        fv = file_view(f, lang)
        choices = printer_choices(f, lang)
        return dict(f=fv, **slice_view(lang, f),
                    printers=choices, notfit=notfit_groups(choices), no_fit_summary=no_fit_summary(fv, choices, lang),
                    folders=labelled_paths(archive.all_folders(), lang), crumbs=labelled(archive.path(f["folder_id"]), lang), holders=archive.holders(file_id),
                    file_jobs=[{**j, "state_label": tr.t(f"job.state.{j['state']}", lang)} for j in jobs_for_file],
                    send_to=send_to(request), **send_targets(f),
                    version_ids=[v["id"] for v in archive.versions(file_id)],
                    versions=[file_view(v, lang) for v in archive.versions(file_id) if v["id"] != file_id])

    def file_page(request: Request, s: Any, file_id: int, error: Optional[str] = None,
                  status_code: int = 200) -> HTMLResponse:
        f = archive.get(file_id)
        if f is None:
            return HTMLResponse("Not found", status_code=404)
        return render(request, "file.html", s, status_code=status_code, error=error, **file_ctx(request, f))

    @app.get("/files/{file_id}/panel", response_class=HTMLResponse)
    async def file_panel(request: Request, file_id: int) -> HTMLResponse:
        """The file panel in the archive (like the printer panel on the status wall). Only the content; files.js
        inserts it.
        """
        s = require(request)
        f = archive.get(file_id)
        if f is None or f.get("deleted_at"):
            return HTMLResponse("Not found", status_code=404)
        return render(request, "_file_panel.html", s, **file_ctx(request, f))

    @app.post("/files/{file_id}/slice")
    async def file_slice(request: Request, file_id: int) -> Response:
        """Slice the source file for the chosen models and nozzles (docs/features/slicing.md, case 1)."""
        s = require(request, "operator")
        sl = getattr(jobs, "slicing", None)
        if sl is not None and not sl.feature_on():  # Slicing switched off: as its other addresses (quality review L1)
            return HTMLResponse("Not found", status_code=404)
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        lang = lang_of(request)
        targets = [str(v) for v in form.getlist("targets")]
        if sl is None or not targets:
            return file_page(request, s, file_id, error=tr.t("slice.err.pick_target", lang), status_code=400)
        from app.domain import quality as pq  # noqa: PLC0415
        intent = pq.clean_intent(form.get("quality"))
        try:
            adjust = pq.adjust_from_form(form)
        except pq.AdjustError as exc:
            return file_page(request, s, file_id, error=tr.t("quality.err.adjust", lang,
                                                             field=tr.t(f"quality.adj.{exc}", lang)), status_code=400)
        try:
            pq.check_layer(adjust, [float(t.partition("|")[2] or 0.4) for t in targets])
        except pq.LayerError as exc:
            from app.domain.projects import layer_msg  # noqa: PLC0415
            return file_page(request, s, file_id, error=tr.text(layer_msg(exc), lang), status_code=400)
        except ValueError:
            return file_page(request, s, file_id, error=tr.t("slice.err.pick_target", lang), status_code=400)
        keep = True if form.get("keep_project") == "1" and not intent and not adjust else None
        try:
            for t in targets:
                model, _, nz = t.partition("|")
                sl.create(file_id, model=model, nozzle=float(nz or 0.4), material=str(form.get("material", "PLA")).upper().split("-")[0],
                          user=s.user.username, keep_project=keep, intent=intent, adjust=adjust)
        except (SlicingError, ValueError) as exc:
            msg = exc.msg if isinstance(exc, SlicingError) else Msg("slice.err.model")
            return file_page(request, s, file_id, error=tr.text(msg, lang), status_code=400)
        target = f"/files/{file_id}"
        if form.get("panel") == "1":  # from the file panel: back to the archive with the panel open
            folder = (archive.get(file_id) or {}).get("folder_id")
            target = "/files?" + (f"folder={folder}&" if folder is not None else "") + f"file={file_id}"
        return set_flash(RedirectResponse(target, status_code=303), Msg("flash.slice_started", n=len(targets)))

    @app.get("/slicing/resolve")
    async def slicing_resolve(request: Request) -> JSONResponse:
        """What each print quality resolves to for the ticked models and nozzles (the slice form on a file).
        Only the farm's own types (``slice_targets``); at most 30."""
        import httpx  # noqa: PLC0415

        from app.web.quality_web import type_options  # noqa: PLC0415
        require(request, "operator")
        sl = getattr(jobs, "slicing", None)
        known = {x["key"]: x for x in slice_targets()}
        wanted = [known[k] for k in dict.fromkeys(request.query_params.getlist("t")) if k in known][:30]
        if sl is None or not sl.enabled or not wanted:
            return JSONResponse({"types": []})
        lang = lang_of(request)
        types = [{"label": f"{x['model']} {x['nozzle']:g}", "key": x["key"], "model": x["model"], "nozzle": x["nozzle"]}
                 for x in wanted]
        try:
            out = await asyncio.wait_for(type_options(sl, types, lambda k, **kw: tr.t(k, lang, **kw)), 8)
        except (httpx.HTTPError, asyncio.TimeoutError):
            return JSONResponse({"types": [], "unreachable": True})
        return JSONResponse({"types": [{"label": o["label"], "res": o["res"], "default_text": o["default_text"]}
                                       for o in out]})

    @app.get("/slice-jobs/{jid}/project")
    async def slice_project(request: Request, jid: int) -> Response:
        """Download the OrcaSlicer project for a failed slice job (manual-slicing.md, A1). Operators only."""
        require(request, "operator")
        sl = getattr(jobs, "slicing", None)
        job = sl.get(jid) if sl is not None else None
        path = sl.project_for(jid) if job is not None else None
        if job is None or path is None:
            return HTMLResponse("Not found", status_code=404)
        src = archive.get(job["source_id"]) or {}
        name = variant_name(src.get("original_name") or "model", job["model"], job["nozzle"], job["material"], "project.3mf")
        return FileResponse(path, filename=name, media_type="application/octet-stream")

    @app.get("/slice-jobs/{jid}/source")
    async def slice_source(request: Request, jid: int) -> Response:
        """The fallback without a project: the source file of the slice job, to open in your own slicer."""
        require(request, "operator")
        sl = getattr(jobs, "slicing", None)
        job = sl.get(jid) if sl is not None else None
        src = src_ok(job["source_id"]) if job is not None else None
        if src is None:
            return HTMLResponse("Not found", status_code=404)
        return FileResponse(src["stored_path"], filename=src["original_name"], media_type="application/octet-stream")

    @app.post("/slice-jobs/{jid}/manual")
    async def slice_manual(request: Request, jid: int) -> Response:
        """A file sliced by hand for a failed slice job (docs/design/manual-slicing.md, A2–A3). Operators
        only. The queue then finds the variant and goes on; nothing is sent or started here.
        """
        s = require(request, "operator")
        lang = lang_of(request)
        sl = getattr(jobs, "slicing", None)
        job = sl.get(jid) if sl is not None else None
        if job is None:
            return HTMLResponse("Not found", status_code=404)
        limit = archive.max_file_bytes
        try:
            if int(request.headers.get("content-length", "0")) > limit + 1024 * 1024:
                return HTMLResponse(tr.t("job.err.too_large", lang), status_code=413)
        except ValueError:
            return HTMLResponse("Bad request", status_code=400)
        form = await request.form(max_files=1, max_fields=10)
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        upload = form.get("file")
        if not isinstance(upload, UploadFile) or not upload.filename:
            return file_page(request, s, job["source_id"], error=tr.t("jobs.err.choose_file", lang), status_code=400)
        tmpdir = Path(tempfile.mkdtemp(prefix="pf-upload-", dir=str(archive.files_dir)))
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
                return sl.attach_manual(jid, tmp, upload.filename, s.user.username)

            fid = await asyncio.to_thread(receive)
        except SlicingError as exc:
            return file_page(request, s, job["source_id"], error=tr.text(exc.msg, lang), status_code=400)
        except ArchiveError as exc:
            return file_page(request, s, job["source_id"], error=err_text(exc, lang), status_code=400)
        finally:
            await upload.close()
            shutil.rmtree(tmpdir, ignore_errors=True)
        return set_flash(RedirectResponse(f"/files/{fid}", status_code=303), Msg("flash.slice_manual"))

    @app.post("/slice-jobs/{jid}/exchange")
    async def slice_exchange(request: Request, jid: int) -> Response:
        """"Use this file": a file a person exported from the full OrcaSlicer to the exchange folder becomes the
        variant of a failed slice job (docs/design/orca-gui.md, B2). The same check and the same code as an
        upload, with the operator's name on it. Operators only; nothing is sent or started here.
        """
        s = require(request, "operator")
        lang = lang_of(request)
        sl = getattr(jobs, "slicing", None)
        job = sl.get(jid) if sl is not None else None
        ex = getattr(sl, "exchange", None)
        if job is None or ex is None or not ex.configured:
            return HTMLResponse("Not found", status_code=404)
        form = await request.form(max_fields=5)
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        name = str(form.get("name", ""))[:300]
        tmpdir = Path(tempfile.mkdtemp(prefix="pf-exchange-", dir=str(archive.files_dir)))
        try:
            def take() -> Optional[int]:
                if ex.copy_out(name, tmpdir / "fil") is None:
                    return None
                return sl.attach_manual(jid, tmpdir / "fil", name, s.user.username)

            fid = await asyncio.to_thread(take)
        except SlicingError as exc:
            return file_page(request, s, job["source_id"], error=tr.text(exc.msg, lang), status_code=400)
        except ArchiveError as exc:
            return file_page(request, s, job["source_id"], error=err_text(exc, lang), status_code=400)
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
        if fid is None:
            return file_page(request, s, job["source_id"], error=tr.t("slice.exchange.err.gone", lang), status_code=400)
        ex.remove_incoming(name)  # it is in the archive now
        return set_flash(RedirectResponse(f"/files/{fid}", status_code=303), Msg("flash.slice_manual"))

    @app.get("/files/{file_id}", response_class=HTMLResponse)
    async def file_detail(request: Request, file_id: int) -> HTMLResponse:
        s = require(request)
        return file_page(request, s, file_id)

    # --- utskriftsvinduet (docs/features/queue-and-start.md) ------------------------------------------
    def loaded_material(pid: str) -> Optional[str]:
        snap = manager.snapshot(pid)
        trays = snap.get("trays")
        types = sorted({str(t.get("type")).upper() for t in (trays.value or ()) if t.get("type")}) if trays.known else []
        if types:
            return ", ".join(types)
        fil = snap.get("filament")
        return str(fil.value.get("type")).upper() if fil.known and fil.value and fil.value.get("type") else None

    @app.get("/api/files/ready")
    async def files_ready(request: Request) -> JSONResponse:
        """The number of ready printers per file, for the open file archive (updated every 15 seconds)."""
        require(request)
        ids = [i for i in (_int(x) for x in request.query_params.get("ids", "").split(",")[:500]) if i]
        rows = []
        for i in dict.fromkeys(ids):
            f = archive.get(i)
            if f is None or f.get("deleted_at") or f.get("profile_error"):
                continue
            g = f.get("group_id")
            rows.append({"id": i, "version_ids": [v["id"] for v in archive.versions(i)] if g else [i]})
        return JSONResponse({str(k): v for k, v in ready_counts(rows).items()})

    @app.get("/api/print-options")
    async def print_options(request: Request) -> JSONResponse:
        """What the print dialog needs: the files (alternatives), printers with status and which file each gets,
                models and racks for "any", and materials for override.
        """
        s = require(request, "operator")
        lang = lang_of(request)
        reqs = jobs.requests
        ids = [i for i in (_int(x) for x in request.query_params.get("files", "").split(",")) if i]
        files = [f for f in (archive.get(i) for i in dict.fromkeys(ids)) if f is not None and not f.get("deleted_at")]
        if not files:
            return JSONResponse({"detail": "not found"}, status_code=404)
        printers, models = [], {}
        for v in manager.views():
            pid = v["id"]
            cfg = manager.configs[pid]
            f = reqs.best_file(pid, files)
            fl = v["fields"]
            st = fl["state"]["value"] if fl["state"]["known"] else None
            text = tr.t(f"state.{st}", lang) if st else tr.t("ui.unknown", lang)
            pct = fl.get("progress_pct", {})
            if st in RUNNING_LIST and pct.get("known") and pct.get("value") is not None:
                text += f" {float(pct['value']):.0f} %"
            row = {"id": pid, "name": cfg.name, "model": cfg.model, "nozzle": _nozzle_of(pid),
                   "material": loaded_material(pid), "rack": reqs.rack_name(cfg.rack_id) if cfg.rack_id else None,
                   "rack_id": cfg.rack_id or None, "vendor": cfg.vendor,
                   "state": text, "fits": f is not None, "file_id": f["id"] if f else None,
                   "file": f["original_name"] if f else None, "warnings": [], "reason": None}
            if f is None:
                row["status"] = "other"  # another model or nozzle: hidden until "Show all"
            elif v["connection"] != "CONNECTED":
                row["status"] = "offline"
            else:
                why = reqs.send_blocker(pid, f)
                if why is not None:
                    row["status"] = "busy" if st in RUNNING_LIST else "blocked"
                    row["reason"] = tr.text(why, lang)
                else:
                    row["warnings"] = [tr.text(m, lang) for m in reqs.warnings(pid, f)]
                    row["status"] = "warn" if row["warnings"] else "ready"
                    rows = reqs.slot_rows(pid, f)
                    if rows is not None:  # multi-filament: the suggestion and the slots the operator can choose between
                        snap = manager.snapshot(pid)
                        trs = snap.get("trays")
                        row["slots"] = [{**r.to_json(), "label": tr.text(feeder_msg(r.source), lang) if r.source else None,
                                         "why": tr.t(f"slot.{r.match}", lang)} for r in rows]
                        row["trays"] = [{"source": t["source"], "label": tr.text(feeder_msg(t["source"]), lang),
                                         "type": t.get("type"), "color": t.get("color"), "side": t.get("side")}
                                        for t in (trs.value or ()) if trs.known and t.get("source")
                                        and startable_feeder(str(t["source"])) and slots_mod.loaded(t)]
            if f is not None:
                models[cfg.model] = models.get(cfg.model, 0) + 1
                # The queue slices again for the printer when it is sent: the card says so (operator
                # 2026-12-03)
                if f["profile"].get("format") == "source" or reqs._reslice_possible(pid, f):
                    noz = row["nozzle"]
                    row["slice"] = tr.t("print.slice_note", lang,
                                        target=f"{cfg.model} {noz:g} mm" if noz else cfg.model)
            printers.append(row)
        order = {"ready": 0, "warn": 1, "busy": 2, "blocked": 3, "offline": 4, "other": 5}
        printers.sort(key=lambda r: (order[r["status"]], r["name"].lower()))
        racks = sorted({(manager.configs[p["id"]].rack_id, p["rack"]) for p in printers if p["rack"] and p["fits"]},
                       key=lambda x: str(x[1]).lower())
        mats = sorted({m for f in files for m in (f["profile"].get("materials") or [])} | set(MATERIALS))
        return JSONResponse({
            "files": [{"id": f["id"], "name": f["original_name"], "model": file_view(f, lang)["model_name"],
                       "nozzle": f["profile"].get("nozzle"), "materials": f["profile"].get("materials") or [],
                       "filaments": f["profile"].get("filaments") or [],
                       "time": human_time(f["profile"].get("estimated_s")),
                       "source": f["profile"].get("format") == "source",
                       "thumb": file_view(f, lang)["thumb"]} for f in files],
            "printers": printers, "models": sorted(models), "racks": [{"id": r[0], "name": r[1]} for r in racks],
            "materials": mats, "csrf": s.csrf,
            # The highest quantity for "Any free printer" the server takes (the dialog also caps by printers that fit)
            "max_count": MAX_ANY_COUNT,
            # The wall's order of racks, for the rack headings in the dialog; and whether the choice to record
            # a timelapse has anything to act on (Bambu only).
            "rack_order": reqs.rack_order(),
            # Rows of racks, when they are in use (Settings › Features): the rows that have a printer here
            "rows": [w for w in getattr(reqs, "rack_rows", lambda: [])()
                     if any(manager.configs[p["id"]].rack_id in w["racks"] for p in printers)],
            "timelapse": any(p["vendor"] == "bambu" and p["fits"] for p in printers),
            # Quality record (docs/features/quality-records.md): the check box and the file's state per printer type
            "record": record_options(files, sorted(models), lang)}, headers={"Cache-Control": "no-store"})

    def record_options(files: List[Dict[str, Any]], models: List[str], lang: str) -> Optional[Dict[str, Any]]:
        """None while the feature is off: the dialog then has no check box and nothing is read."""
        rec = getattr(app.state, "records", None)
        if rec is None or not files or not rec.feature_on():
            return None
        lines = []
        for model in models or [""]:
            q = rec.qualification(files[0]["sha256"], model or None)
            text = tr.t(f"record.qual.{q['state']}", lang, date=(q["at"] or "")[:10])
            lines.append({"text": f"{model}: {text}" if model else text,
                          "href": f"/records/{q['record']['id']}" if q["record"] else None})
        return {"label": tr.t("record.dialog.label", lang), "report": tr.t("record.dialog.report", lang),
                "lines": lines}

    @app.get("/files/{file_id}/thumb.png")
    async def file_thumb(request: Request, file_id: int) -> Response:
        require(request)
        f = archive.get(file_id)
        if f is None or not f.get("thumb_path") or not Path(f["thumb_path"]).exists():
            return Response(status_code=404)
        return FileResponse(f["thumb_path"], media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

    @app.post("/files/{file_id}/operations")
    async def file_new_operation(request: Request, file_id: int) -> Response:
        s = require(request, "operator")
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        pids = [str(v) for v in form.getlist("printer_ids")]
        try:
            op_id, _, _ = jobs.create_operation(file_id, pids, s.user.username, str(form.get("plate_mode", "group")))
        except JobError as exc:
            return file_page(request, s, file_id, error=err_text(exc, lang_of(request)), status_code=409)
        return RedirectResponse(f"/operations/{op_id}", status_code=303)

    def op_page(request: Request, s: Any, op_id: int, error: Optional[str] = None, status_code: int = 200) -> HTMLResponse:
        op = jobs.operation(op_id)
        if op is None:
            return HTMLResponse("Not found", status_code=404)
        lang = lang_of(request)
        plan = jobs.queue_plan()
        rows = []
        for j in jobs.operation_jobs(op_id):
            q = plan.get(j["id"])
            eta = q.get("eta_s") if q else None
            rows.append({**j, "last_stopped": jobs.requests.stopped(j["printer_id"]),
                         "state_label": tr.t(f"job.state.{j['state']}", lang),
                         "detail_text": tr.text(j["detail"], lang),
                         "queue_pos": q.get("position") if q else None,
                         "eta_min": (max(1, round(eta / 60)) if eta else 0) if eta is not None else None,
                         "wait": tr.text(q["reason"], lang) if q and q.get("reason") is not None else None,
                         "confirmable": j["state"] in J_QUEUEABLE and not j.get("queued_at")})
        for r in rows:  # the plate can only be confirmed for printers that are idle and connected now (A1)
            r["not_ready"] = [tr.text(m, lang) for m in jobs.availability_blockers(r["printer_id"], own_job=r["id"])] \
                if r["confirmable"] else []
        f = archive.get(op["file_id"]) if op.get("file_id") else None
        busy = any(r["state"] in J_TRANSIENT or r.get("queued_at") for r in rows)
        confirmable = [r for r in rows if r["confirmable"] and not r["not_ready"]]
        rules = jobs.scheduler.rules
        names = rows[0]["printer_name"] if len(rows) == 1 else None
        fname = f["original_name"] if f else "?"
        heading = tr.t("op.heading_one", lang, file=fname, printer=names) if names else \
            tr.t("op.heading_many", lang, file=fname, n=len(rows))
        return render(request, "operation.html", s, status_code=status_code, op=op, rows=rows,
                      f=file_view(f, lang) if f else None, busy=busy, error=error, heading=heading,
                      confirmable=confirmable, waiting=[r for r in rows if r["not_ready"]],
                      batch_n=op.get("batch_n") or (rules.batch_n if rules.batch_on else max(1, len(confirmable))),
                      batch_gap=f"{(op['batch_gap_min'] if op.get('batch_gap_min') is not None else (rules.batch_gap_min if rules.batch_on else 0)):g}",
                      can_cancel=any(r["state"] in J_CANCELLABLE or r.get("queued_at") for r in rows))

    @app.get("/operations/{op_id}", response_class=HTMLResponse)
    async def operation_detail(request: Request, op_id: int) -> HTMLResponse:
        s = require(request)
        return op_page(request, s, op_id)

    @app.post("/operations/{op_id}/confirm")
    async def operation_confirm(request: Request, op_id: int) -> Response:
        s = require(request, "operator")
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        lang = lang_of(request)
        ids = [i for i in (_int(v) for v in form.getlist("job_ids")) if i is not None] or None
        batch = None  # multi-start: starts per round and minutes between the rounds (replaces the batch rule)
        bn, bgap = _int(form.get("batch_n")), _num(form.get("batch_gap_min"))
        if bn is not None and bgap is not None:
            batch = (max(1, bn), max(0.0, bgap))
        try:
            jobs.confirm_operation(op_id, s.user.username, ids, batch)
        except JobError as exc:
            return op_page(request, s, op_id, error=err_text(exc, lang), status_code=409)
        return RedirectResponse(f"/operations/{op_id}", status_code=303)

    @app.post("/operations/{op_id}/cancel")
    async def operation_cancel(request: Request, op_id: int) -> Response:
        s = require(request, "operator")
        await checked_form(request, s)
        try:
            jobs.cancel_operation(op_id, s.user.username)
        except JobError as exc:
            return op_page(request, s, op_id, error=err_text(exc, lang_of(request)), status_code=409)
        return RedirectResponse(f"/operations/{op_id}", status_code=303)

    @app.post("/files/{file_id}/jobs")
    async def file_new_job(request: Request, file_id: int) -> Response:
        s = require(request, "operator")
        data = await checked_form(request, s)
        try:
            job_id = jobs.create_from_file(data.get("printer_id", ""), file_id, s.user.username)
        except JobError as exc:
            return file_page(request, s, file_id, error=err_text(exc, lang_of(request)), status_code=409)
        return RedirectResponse(f"/jobs/{job_id}", status_code=303)

    async def file_action(request: Request, file_id: int, fn: Callable[[Dict[str, str], str], Any],
                          to_folder: bool = False, done: Optional[Callable[[Dict[str, str]], Msg]] = None,
                          undo: bool = False) -> Response:
        s = require(request, "operator")
        data = await checked_form(request, s)
        f = archive.get(file_id)
        try:
            fn(data, s.user.username)
        except ArchiveError as exc:
            return file_page(request, s, file_id, error=err_text(exc, lang_of(request)), status_code=409)
        if data.get("panel") == "1":  # from the file panel in the archive: back there, with the panel open (not after deletion)
            folder = (archive.get(file_id) or f or {}).get("folder_id")
            q = [f"folder={folder}"] if folder is not None else []
            if not to_folder:
                q.append(f"file={file_id}")
            resp = RedirectResponse("/files" + ("?" + "&".join(q) if q else ""), status_code=303)
        else:
            resp = back(f["folder_id"] if f else None) if to_folder else RedirectResponse(f"/files/{file_id}", status_code=303)
        return set_flash(resp, done(data), undo_restore=[file_id] if undo else None) if done else resp

    @app.post("/files/{file_id}/move")
    async def file_move(request: Request, file_id: int) -> Response:
        def moved(d: Dict[str, str]) -> Msg:
            folder = archive.folder(_int(d.get("folder_id")) or -1)
            if folder is not None:
                folder = labelled([folder], lang_of(request))[0]
            return Msg("flash.moved", folder=folder["name"] if folder else tr.t("files.root", lang_of(request)))
        return await file_action(request, file_id, lambda d, u: archive.move(file_id, _int(d.get("folder_id")), u),
                                 done=moved)

    @app.post("/files/{file_id}/rename")
    async def file_rename(request: Request, file_id: int) -> Response:
        return await file_action(request, file_id, lambda d, u: archive.rename(file_id, d.get("name", ""), u),
                                 done=lambda d: Msg("flash.renamed"))

    @app.post("/files/{file_id}/delete")
    async def file_delete(request: Request, file_id: int) -> Response:
        return await file_action(request, file_id, lambda d, u: archive.delete(file_id, u), to_folder=True,
                                 done=lambda d: Msg("flash.trashed", name=(archive.get(file_id) or {}).get("original_name", "")),
                                 undo=True)

    @app.post("/files/{file_id}/restore")
    async def file_restore(request: Request, file_id: int) -> Response:
        s = require(request, "operator")
        await checked_form(request, s)
        try:
            archive.restore(file_id, s.user.username)
        except ArchiveError:
            return RedirectResponse("/files/trash", status_code=303)
        return set_flash(RedirectResponse("/files/trash", status_code=303), Msg("flash.restored_n", n=1))

    async def folder_action(request: Request, fn: Callable[[Dict[str, str], str], Any],
                            return_to: Callable[[Dict[str, str]], Optional[int]], done: Optional[Msg] = None) -> Response:
        s = require(request, "operator")
        data = await checked_form(request, s)
        try:
            fn(data, s.user.username)
        except ArchiveError as exc:
            return archive_page(request, s, return_to(data), error=err_text(exc, lang_of(request)), status_code=409)
        return set_flash(back(return_to(data)), done) if done else back(return_to(data))

    @app.post("/folders")
    async def folder_create(request: Request) -> Response:
        return await folder_action(
            request, lambda d, u: archive.create_folder(d.get("name", ""), _int(d.get("parent_id")), u),
            lambda d: _int(d.get("parent_id")), Msg("flash.folder_created"))

    @app.post("/folders/{folder_id}/rename")
    async def folder_rename(request: Request, folder_id: int) -> Response:
        return await folder_action(request, lambda d, u: archive.rename_folder(folder_id, d.get("name", ""), u),
                                   lambda d: folder_id, Msg("flash.folder_renamed"))

    @app.post("/folders/{folder_id}/delete")
    async def folder_delete(request: Request, folder_id: int) -> Response:
        parent = (archive.folder(folder_id) or {}).get("parent_id")
        return await folder_action(request, lambda d, u: archive.delete_folder(folder_id, u), lambda d: parent,
                                   Msg("flash.folder_deleted"))
