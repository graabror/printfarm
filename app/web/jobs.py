"""Web routes for jobs: upload a file, transfer, confirm the plate and start, resolve an unresolved outcome.

Reading requires "viewer" access; actions require "operator". All POSTs have a CSRF token. All texts go
through the translator (messages are stored as keys and translated when shown).
"""
from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.datastructures import UploadFile

from app.web.flash import set_flash
from app.auth import csrf_ok
from app.domain import jobs as J
from app.domain.jobs import DISCARD_FAILED_AFTER_H, JobError, JobService, feeder_msg
from app.i18n import Msg, Translator
from app.web.tiles import feeder_text

TRANSIENT = (J.UPLOADING, J.START_REQUESTED, J.START_ACKED, J.START_UNCERTAIN)


def job_state_class(state: str) -> str:
    if state == J.START_OBSERVED:
        return "ok"
    if state in (J.REJECTED, J.UPLOAD_FAILED, J.START_REJECTED, J.START_UNCERTAIN):
        return "bad"
    if state in (J.UPLOADING, J.START_REQUESTED, J.START_ACKED):
        return "busy"
    return "neutral"


def register(
    app: FastAPI,
    *,
    jobs: JobService,
    require: Callable[..., Any],
    render: Callable[..., HTMLResponse],
    forbidden: Callable[[], Exception],
    tr: Translator,
    lang_of: Callable[[Request], str],
    tile_for: Callable[[Dict[str, Any], str], Dict[str, Any]],
    audit: Callable[..., None],
    err_text: Callable[[Exception, str], str],
    error_text: Optional[Callable[..., Optional[str]]] = None,
) -> None:
    manager = jobs.manager

    def printers_for_jobs():
        out = []
        for v in manager.views():
            cfg = manager.configs[v["id"]]
            caps = manager.adapters[v["id"]].capabilities()
            if caps.upload and caps.start and not cfg.read_only:
                out.append({"id": cfg.id, "name": cfg.name, "model": cfg.model, "vendor": cfg.vendor,
                            "simulated": v["simulated"], "formats": ", ".join(caps.file_formats)})
        return out

    def job_view(job: Dict[str, Any], lang: str) -> Dict[str, Any]:
        cfg = manager.configs.get(job["printer_id"])
        t = lambda k, **p: tr.t(k, lang, **p)  # noqa: E731
        return {
            **job,
            "ended": bool(job.get("outcome")) or job["state"] in (J.CANCELLED, J.REJECTED),
            # The previous print on the printer stopped without finishing: mentioned at the start.
            "last_stopped": jobs.requests.stopped(job["printer_id"]),
            "state_label": t(f"job.outcome.{job['outcome']}") if job.get("outcome") else t(f"job.state.{job['state']}"),
            "state_class": ({"FINISHED": "ok", "FAILED": "bad", "CANCELLED": "bad"}.get(job["outcome"], "neutral")
                            if job.get("outcome") else job_state_class(job["state"])),
            "detail_text": tr.text(job["detail"], lang),
            "reasons_text": [tr.text(r, lang) for r in job["verdict_reasons"]],
            **feeder_view(job, cfg, lang),
            "slot_lines": slot_lines(job, cfg, lang),
            "printer_tile": tile_for(manager.view(job["printer_id"]), lang) if cfg else None,
            "thumb": jobs.thumbnail_url(job),
            "vendor_bambu": bool(cfg and cfg.vendor == "bambu"),
            "note_text": tr.text(job["note"], lang) if job.get("note") else None,
            "why_text": (tr.text(why, lang) if (why := jobs.why(job)) is not None  # the printer's reason
                         else tr.t("jobs.expired", lang) if job.get("return_reason") == "expired" else None),
            "note_errors": note_errors(job.get("note"), lang, pid=job["printer_id"]),
            "queue": queue_view(job, lang),
            "state_bad": job_state_class(job["state"]) == "bad",  # the state itself (not the outcome) is an error
            **lifecycle(job, lang),
            "note_earlier": note_errors(job.get("note"), lang, "earlier", pid=job["printer_id"]),
        }

    def feeder_view(job: Dict[str, Any], cfg: Any, lang: str) -> Dict[str, Any]:
        """The feeder: the one that was used (after the start), otherwise the one the app would choose now."""
        t = lambda k, **p: tr.t(k, lang, **p)  # noqa: E731
        if job.get("feeder"):
            return {"feeder_label": tr.text(feeder_msg(job["feeder"]), lang), "feeder_auto": False,
                    "feeder_known_material": None, "feeder_blocker": None}
        if cfg is None:
            return {"feeder_label": t("ui.unknown"), "feeder_auto": False, "feeder_known_material": None,
                    "feeder_blocker": None}
        plan = jobs.feeder_plan(job)
        label = tr.text(feeder_msg(plan.feeder), lang) if plan.feeder else t("ui.unknown")
        return {"feeder_label": label, "feeder_auto": plan.auto, "feeder_known_material": plan.material,
                "feeder_blocker": tr.text(plan.blocker, lang) if plan.blocker else None}

    def slot_lines(job: Dict[str, Any], cfg: Any, lang: str) -> List[Dict[str, Any]]:
        """Multi-filament: which slot each filament goes to. The stored mapping after the start, otherwise the
        one the app would choose now.
                ``by`` is shown with the who filter in the template (device name instead of internal id).
        """
        rows = job.get("slots")
        if not rows and cfg is not None and not job.get("feeder"):
            rows = [r.to_json() for r in jobs.feeder_plan(job).slots]
        out = []
        for r in rows or []:
            feeder = tr.text(feeder_msg(r["source"]), lang) if r.get("source") else tr.t("slot.none", lang)
            line = tr.t("job.slot_row", lang, n=r["filament"], material=r.get("type") or "?", feeder=feeder)
            if r.get("source") and r.get("match") not in ("exact", None):
                line += " · " + tr.t(f"slot.{r['match']}", lang)
            out.append({"text": line, "by": r["by"] if r.get("by") and r["by"] != "auto" else None})
        return out

    OUTCOME_CLASS = {"FINISHED": "ok", "FAILED": "bad", "CANCELLED": "bad", "UNKNOWN": "neutral"}

    def live_progress(job: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Progress from the printer while our job is printing (the marker is in the name), otherwise None."""
        if job["state"] != J.START_OBSERVED or job.get("outcome") or job["printer_id"] not in manager.configs:
            return None
        f = manager.view(job["printer_id"])["fields"]
        name = f["job_name"]
        if not (name["known"] and isinstance(name["value"], str) and job["marker"] in name["value"]):
            return None
        pct, rem = f["progress_pct"], f["remaining_s"]
        return {"pct": pct["value"] if pct["known"] else None, "remaining_s": rem["value"] if rem["known"] else None,
                "state": f["state"]["value"] if f["state"]["known"] else None}

    def lifecycle(job: Dict[str, Any], lang: str) -> Dict[str, Any]:
        """The life cycle at the top of the job page: check → transferred → started → printing → outcome."""
        t = lambda k, **p: tr.t(k, lang, **p)  # noqa: E731
        first: Dict[str, str] = {}
        for e in jobs.events(job["id"]):
            first.setdefault(e["state"], e["at"])
        st, outcome = job["state"], job.get("outcome")
        live = live_progress(job)
        started = st == J.START_OBSERVED
        steps = [
            {"label": t("job.step.checked") if st != J.REJECTED else t("job.step.rejected"),
             "at": first.get(J.VALIDATED) or first.get(J.REJECTED), "done": True, "bad": st == J.REJECTED},
            {"label": t("job.step.transferred"), "at": first.get(J.UPLOADED),
             "done": J.UPLOADED in first, "bad": st == J.UPLOAD_FAILED},
            {"label": t("job.step.started"), "at": first.get(J.START_OBSERVED), "done": started,
             "bad": st in (J.START_REJECTED, J.NOT_STARTED)},
            {"label": (t("job.step.printing_pct", pct=round(live["pct"])) if live and live["pct"] is not None
                       else t("job.step.printing")),
             "at": None, "done": started and bool(outcome), "bad": False},
            {"label": t(f"job.outcome.{outcome}") if outcome else t("job.step.outcome"),
             "at": job.get("ended_at"), "done": bool(outcome), "bad": outcome in ("FAILED", "CANCELLED")},
        ]
        current = next((i for i, s in enumerate(steps) if not s["done"]), len(steps))
        if st in (J.CANCELLED,):
            current = -1
        headline = job_view_headline(job, live, t)
        return {"steps": steps, "current": current, "live": live, "headline": headline,
                "headline_class": OUTCOME_CLASS.get(outcome or "", job_state_class(st)) if outcome else
                ("busy" if live else job_state_class(st))}

    def job_view_headline(job: Dict[str, Any], live: Optional[Dict[str, Any]], t: Callable[..., str]) -> str:
        if job.get("outcome"):
            return t(f"job.outcome.{job['outcome']}")
        if live is not None:
            if live["state"] == "PAUSED":
                return t("job.headline.paused")
            return t("job.headline.printing")
        return t(f"job.state.{job['state']}")

    def queue_view(job: Dict[str, Any], lang: str) -> Optional[Dict[str, Any]]:
        if not job.get("queued_at"):
            return None
        q = jobs.queue_plan().get(job["id"]) or {}
        eta = q.get("eta_s")
        return {"position": q.get("position"), "total": q.get("total"),
                "eta_min": max(1, round(eta / 60)) if eta else (0 if eta == 0 else None),
                "reason": tr.text(q["reason"], lang) if q.get("reason") is not None else None,
                "by": job.get("queued_by"), "circuit": q.get("circuit")}

    WATCH = ("VALIDATED", "UPLOADED", "START_REJECTED", "NOT_STARTED")  # waiting for the operator

    def readiness_sig(job: Dict[str, Any], lang: str) -> str:
        """A short fingerprint of the feeder and start blocks. If it changes, the job page reloads itself."""
        if job["state"] == J.START_OBSERVED and not job.get("outcome"):
            live = live_progress(job)  # reload the page for every 5 % and when the outcome arrives
            return "run-" + (str(int((live["pct"] or 0) // 5)) + str(live["state"]) if live else "x")
        if job["state"] not in WATCH:
            return ""
        cfg = manager.configs.get(job["printer_id"])
        fv = feeder_view(job, cfg, lang)
        blob = json.dumps([fv, [tr.text(b, lang) for b in jobs.start_blockers(job)]], sort_keys=True, default=str)
        return hashlib.sha256(blob.encode()).hexdigest()[:16]

    def note_errors(note: Any, lang: str, key: str = "codes", pid: Optional[str] = None) -> list:
        """The error codes in the note, with text from imported error codes where it exists."""
        codes = (getattr(note, "params", None) or {}).get(key) or ""
        out = []
        for code in str(codes).split():
            text = error_text(code, lang, pid) if error_text else None
            out.append({"code": code, "text": text})
        return out

    async def checked_form(request: Request, s: Any) -> Dict[str, str]:
        form = await request.form()
        data = {k: str(v) for k, v in form.items()}
        if not csrf_ok(s.csrf, data.get("csrf")):
            raise forbidden()
        return data

    def page(request: Request, s: Any, job_id: int, error: Optional[str] = None, status_code: int = 200) -> HTMLResponse:
        job = jobs.get(job_id)
        if job is None:
            return HTMLResponse("Not found", status_code=404)
        lang = lang_of(request)
        events = [{**e, "detail_text": tr.text(e["detail"], lang)} for e in jobs.events(job_id)]
        # A plate of a project: its verdict, and Accepted / Rejected to correct it (docs/features/projects.md).
        plate = jobs.projects.plate_of_job(job_id) if jobs.projects.enabled() else None
        return render(request, "job.html", s, status_code=status_code, job=job_view(job, lang),
                      events=events, blockers=[tr.text(b, lang) for b in jobs.start_blockers(job)],
                      transient=job["state"] in TRANSIENT, sig=readiness_sig(job, lang), error=error, plate=plate,
                      holds_printer=jobs.holds_printer(job))

    PAGE = 50

    def list_page(request: Request, s: Any, error: Optional[str] = None, selected: Optional[str] = None,
                  status_code: int = 200) -> HTMLResponse:
        lang = lang_of(request)
        qp = request.query_params
        reqs = jobs.requests.open()
        tab = qp.get("tab", "active")
        tab = tab if tab in ("waiting", "active", "finished", "hidden") else "active"
        printer = qp.get("printer", "") if qp.get("printer", "") in manager.configs else ""
        outcome = qp.get("outcome", "")
        query = qp.get("q", "")[:100]
        try:
            page = max(1, min(int(qp.get("page", "1")), 1000))
        except ValueError:
            page = 1
        rows = jobs.browse(tab, printer=printer if tab != "active" else "", outcome=outcome if tab != "active" else "",
                           q=query if tab != "active" else "", limit=PAGE + 1, offset=(page - 1) * PAGE)
        choices = sorted(((pid, c.name) for pid, c in manager.configs.items()), key=lambda x: x[1].lower())
        counts = {**jobs.tab_counts(), "waiting": len(reqs)}
        waiting = [{**r, "file": jobs.archive.get(r["file_id"]), "target": request_target(r, lang),
                    "now": tr.text(jobs.requests.request_status.get(r["id"]), lang)} for r in reqs] if tab == "waiting" else []
        return render(request, "jobs.html", s, status_code=status_code, waiting=waiting,
                      jobs=[job_view(j, lang) for j in rows[:PAGE]], more=len(rows) > PAGE, page=page,
                      tab=tab, printer=printer, outcome=outcome, query=query, counts=counts,
                      printer_choices=choices, auto_days=jobs.HIDE_AFTER_DAYS, discard_h=DISCARD_FAILED_AFTER_H,
                      discardable={j["id"] for j in rows[:PAGE] if jobs.failed_to_get_going(j) and not jobs.holds_printer(j)}
                      if tab == "active" else set(),
                      holding={j["id"] for j in rows[:PAGE] if tab == "active" and jobs.holds_printer(j)},
                      printers=printers_for_jobs(), error=error, selected=selected)

    def request_target(r: Dict[str, Any], lang: str) -> str:
        """"CORE One 07" or "Any P1S · Rack 1"."""
        if r["kind"] == "printer":
            cfg = manager.configs.get(r["printers"][0]) if r["printers"] else None
            return cfg.name if cfg else (r["printers"][0] if r["printers"] else "?")
        names = getattr(jobs.requests, "rack_name", lambda x: x)
        where = ", ".join(names(x) for x in r["racks"])
        head = tr.t("requests.any_model", lang, model=r["model"]) if r.get("model") else tr.t("requests.any", lang)
        return head + (f" · {where}" if where else "")

    def _back(form: Any, default: str = "/jobs") -> str:
        back = str(form.get("back") or default)
        return back if back.startswith("/jobs") and "//" not in back else default

    @app.post("/jobs/{job_id}/again")
    async def job_again(request: Request, job_id: int) -> Response:
        s = require(request, "operator")
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        # The background queue (docs/features/queue-and-start.md): "Print again" becomes a request with the same file and
        # target.
        job = jobs.get(job_id)
        try:
            if job is None:
                raise JobError(Msg("job.err.not_found"))
            if not (job.get("outcome") or job["state"] in ("CANCELLED", "REJECTED")):
                raise JobError(Msg("job.err.again_not_ended"))
            if not job.get("file_id"):
                raise JobError(Msg("job.err.again_no_file"))
            jobs.requests.again(job_id, s.user.username)
        except Exception as exc:  # noqa: BLE001  JobError and RequestError have translatable messages
            msgs = getattr(exc, "messages", None)
            if not msgs:
                raise
            return set_flash(RedirectResponse(f"/jobs/{job_id}", status_code=303),
                             Msg("flash.print_again_failed", reason=tr.t(msgs[0].key, lang_of(request))))
        jobs.requests.tick()
        return set_flash(RedirectResponse("/jobs?tab=waiting", status_code=303), Msg("flash.print_again", n=job_id))

    @app.post("/jobs/hide")
    async def jobs_hide(request: Request) -> Response:
        s = require(request, "operator")
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        ids = [int(v) for v in form.getlist("ids") if str(v).isdigit()]
        n = jobs.hide(ids, s.user.username)
        return set_flash(RedirectResponse(_back(form), status_code=303), Msg("flash.jobs_hidden", n=n))

    @app.post("/jobs/discard")
    async def jobs_discard(request: Request) -> Response:
        """Discard several jobs from Active (feedback #35). A job that holds its printer is kept."""
        s = require(request, "operator")
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        ids = [int(v) for v in form.getlist("ids") if str(v).isdigit()]
        n, kept = jobs.discard_many(ids, s.user.username)
        msg = Msg("flash.jobs_discarded_kept", n=n, kept=kept) if kept else Msg("flash.jobs_discarded", n=n)
        return set_flash(RedirectResponse(_back(form, "/jobs?tab=active"), status_code=303), msg)

    @app.post("/jobs/unhide")
    async def jobs_unhide(request: Request) -> Response:
        s = require(request, "operator")
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        ids = [int(v) for v in form.getlist("ids") if str(v).isdigit()]
        n = jobs.unhide(ids, s.user.username)
        return set_flash(RedirectResponse(_back(form, "/jobs?tab=hidden"), status_code=303), Msg("flash.jobs_unhidden", n=n))

    @app.post("/jobs/hide-older")
    async def jobs_hide_older(request: Request) -> Response:
        s = require(request, "operator")
        data = await checked_form(request, s)
        try:
            days = max(0.0, min(float(data.get("days", "7")), 3650.0))
        except ValueError:
            days = float(jobs.HIDE_AFTER_DAYS)
        n = jobs.hide_older(days, s.user.username)
        return set_flash(RedirectResponse("/jobs?tab=finished", status_code=303), Msg("flash.jobs_hidden", n=n))

    @app.post("/jobs/delete-hidden")
    async def jobs_delete_hidden(request: Request) -> Response:
        s = require(request, "admin")
        data = await checked_form(request, s)
        try:
            days = max(0.0, min(float(data.get("days", "90")), 3650.0))
        except ValueError:
            days = 90.0
        n = jobs.delete_hidden(days, s.user.username)
        return set_flash(RedirectResponse("/jobs?tab=hidden", status_code=303), Msg("flash.jobs_deleted", n=n))

    @app.get("/jobs", response_class=HTMLResponse)
    async def jobs_list(request: Request) -> HTMLResponse:
        s = require(request)
        return list_page(request, s, selected=request.query_params.get("printer"))

    @app.post("/jobs")
    async def jobs_create(request: Request) -> Response:
        s = require(request, "operator")
        lang = lang_of(request)
        limit = jobs.cfg.max_file_bytes
        try:
            if int(request.headers.get("content-length", "0")) > limit + 1024 * 1024:
                return HTMLResponse(tr.t("job.err.too_large", lang), status_code=413)
        except ValueError:
            return HTMLResponse("Bad request", status_code=400)
        form = await request.form(max_files=1, max_fields=10)
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        upload = form.get("file")
        pid, material = str(form.get("printer_id", "")), (str(form.get("material", "")) or None)
        error = None
        if not isinstance(upload, UploadFile) or not upload.filename:
            error = tr.t("jobs.err.choose_file", lang)
        else:
            tmpdir = Path(tempfile.mkdtemp(prefix="pf-upload-", dir=str(jobs.cfg.files_dir)))
            tmp = tmpdir / "fil"
            try:
                with open(tmp, "wb") as out:
                    shutil.copyfileobj(upload.file, out, 1024 * 1024)
                job_id = jobs.create(pid, tmp, upload.filename, material, s.user.username)
                return RedirectResponse(f"/jobs/{job_id}", status_code=303)
            except JobError as exc:
                error = err_text(exc, lang)
            finally:
                await upload.close()
                shutil.rmtree(tmpdir, ignore_errors=True)
        return list_page(request, s, error=error, selected=pid, status_code=400)

    @app.get("/jobs/{job_id}", response_class=HTMLResponse)
    async def job_page(request: Request, job_id: int) -> HTMLResponse:
        s = require(request)
        return page(request, s, job_id)

    @app.get("/jobs/{job_id}/thumb.png")
    async def job_thumb(request: Request, job_id: int) -> Response:
        require(request)
        job = jobs.get(job_id)
        path = jobs.thumbnail_path(job) if job else None
        if path is None:
            return Response(status_code=404)
        return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/api/jobs/{job_id}")
    async def job_api(request: Request, job_id: int) -> JSONResponse:
        require(request)
        job = jobs.get(job_id)
        if job is None:
            return JSONResponse({"detail": "not found"}, status_code=404)
        lang = lang_of(request)
        return JSONResponse({"id": job["id"], "state": job["state"], "state_label": tr.t(f"job.state.{job['state']}", lang),
                             "detail": tr.text(job["detail"], lang), "updated_at": job["updated_at"],
                             "sig": readiness_sig(job, lang)})

    async def action(request: Request, job_id: int, fn: Callable[[Dict[str, str], str], Any],
                     done: Optional[Callable[[], Optional[Msg]]] = None) -> Response:
        s = require(request, "operator")
        data = await checked_form(request, s)
        try:
            result = fn(data, s.user.username)
            if hasattr(result, "__await__"):
                await result
        except JobError as exc:
            return page(request, s, job_id, error=err_text(exc, lang_of(request)), status_code=409)
        resp = RedirectResponse(f"/jobs/{job_id}", status_code=303)
        msg = done() if done else None
        return set_flash(resp, msg) if msg else resp

    def started_msg(job_id: int) -> Msg:
        job = jobs.get(job_id) or {}
        if job.get("queued_at"):
            q = jobs.queue_info(job.get("printer_id", "")) or {}
            eta = q.get("eta_s")
            return Msg("flash.job_queued_eta", min=max(1, round(eta / 60))) if eta else Msg("flash.job_queued")
        return Msg("flash.job_start_sent")

    @app.post("/jobs/{job_id}/transfer")
    async def job_transfer(request: Request, job_id: int) -> Response:
        return await action(request, job_id, lambda d, u: jobs.begin_transfer(job_id, u),
                            lambda: Msg("flash.job_transfer"))

    @app.post("/jobs/{job_id}/start")
    async def job_start(request: Request, job_id: int) -> Response:
        return await action(request, job_id, lambda d, u: jobs.start_or_queue(
            job_id, u, plate_confirmed=True), lambda: started_msg(job_id))  # bekreftes i dialogen (docs/features/queue-and-start.md)

    @app.post("/jobs/{job_id}/force")
    async def job_force(request: Request, job_id: int) -> Response:
        return await action(request, job_id, lambda d, u: jobs.force_start(job_id, u), lambda: Msg("flash.job_forced"))

    @app.post("/jobs/{job_id}/unqueue")
    async def job_unqueue(request: Request, job_id: int) -> Response:
        return await action(request, job_id, lambda d, u: jobs.unqueue(job_id, u), lambda: Msg("flash.job_unqueued"))

    @app.post("/jobs/{job_id}/resolve")
    async def job_resolve(request: Request, job_id: int) -> Response:
        return await action(request, job_id, lambda d, u: jobs.resolve(job_id, u, d.get("outcome", "")))

    @app.post("/jobs/{job_id}/cancel")
    async def job_cancel(request: Request, job_id: int) -> Response:
        released = []

        def discard(d: Any, u: str) -> None:
            # A job that holds its printer releases it in the same step, logged as a release (operator 2026-12-10,
            # Kvalitet M2): discarding it must not lift the hold without it being said.
            job = jobs.get(job_id)
            if job is not None and jobs.holds_printer(job):
                rq = getattr(jobs, "requests", None)
                (rq.release if rq is not None else jobs.release)(job["printer_id"], u)
                released.append(job_id)
            jobs.cancel(job_id, u)
        return await action(request, job_id, discard,
                            lambda: Msg("flash.job_discarded_released" if released else "flash.job_discarded"))
