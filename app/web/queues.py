"""The background queue on the web (docs/features/queue-and-start.md): requests from the archive and API, Release and Force
start.

The "Queues" page is replaced by the "Waiting" tab in Jobs. Old links to /queues go there.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from typing import Any, Callable, Dict, List, Optional

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from app.auth import csrf_ok
from app.domain import slots as slots_mod
from app.domain.jobs import JobError, JobService
from app.domain.requests import MAX_ANY_COUNT, RequestError
from app.i18n import Msg, Translator
from app.web.flash import set_flash

WAITING = "/jobs?tab=waiting"


def _int(v: Any, default: int) -> int:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return default


def register(
    app: FastAPI,
    *,
    jobs: JobService,
    racks: Any,
    require: Callable[..., Any],
    render: Callable[..., HTMLResponse],
    forbidden: Callable[[], Exception],
    tr: Translator,
    lang_of: Callable[[Request], str],
    err_text: Callable[[Exception, str], str],
) -> None:
    requests = jobs.requests

    def record_on() -> bool:
        """Quality records switched on (Settings › Features)? Read at each send, so a flag sent while it is off is
        dropped here (docs/features/quality-records.md)."""
        rec = getattr(app.state, "records", None)
        return rec is not None and bool(rec.feature_on())

    def rack_name(rid: str) -> str:
        r = racks.get(rid)
        return r.name if r else rid
    requests.rack_name = rack_name

    async def form_of(request: Request, s: Any) -> Any:
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        return form

    def back(request: Request, default: str) -> str:
        """The page a queue action returns to: the one it was sent from when the browser says so, else `default`.

        The app asks browsers to send no Referer, so `default` is the normal answer."""
        ref = request.headers.get("referer", "")
        if not ref:
            return default
        path = "/" + ref.split("//", 1)[-1].partition("/")[2]
        return path if path == "/" or path.startswith(("/attention", "/jobs", "/files")) else default

    # --- gamle lenker ----------------------------------------------------------------------
    @app.get("/queues")
    async def queues_moved(request: Request) -> Response:
        require(request)
        return RedirectResponse(WAITING, status_code=303)

    @app.get("/queues/{qid}")
    async def queue_moved(request: Request, qid: int) -> Response:
        require(request)
        return RedirectResponse(WAITING, status_code=303)

    # --- sending (docs/features/queue-and-start.md) -----------------------------------------------------
    def files_of(data: Dict[str, Any]) -> List[Dict[str, Any]]:
        """The file, or the alternatives (``file_ids``) from the print dialog (docs/features/queue-and-start.md)."""
        raw = data.get("file_ids") or [data.get("file_id")]
        if isinstance(raw, str):
            raw = raw.split(",")
        out = []
        for v in dict.fromkeys(_int(x, 0) for x in raw):
            f = jobs.archive.get(v)
            if f is not None and not f.get("deleted_at"):
                out.append(f)
        if not out:
            raise RequestError(Msg("file.err.not_found"))
        return out

    def plan_send(data: Dict[str, Any], user: str = "auto") -> Dict[str, Any]:
        """Which printers the file goes to, which cannot get it, and a warning for those that are not ready (K1,
        K2).
                With alternatives each printer gets the file that fits best.
        """
        files = files_of(data)
        if _int(data.get("copies"), 1) != 1:
            raise RequestError(Msg("queue.err.copies"))
        material = (data.get("material") or "").strip().upper() or None
        cfgs = jobs.manager.configs
        asked, fitting = 1, 0
        if data.get("mode") == "any":
            # Quantity (feedback #32): that many free printers now, one job each; nothing waits for the rest
            raw = data.get("count")
            # Not a number (also JSON true/false): refused, not read as 1
            asked = 1 if raw is None or raw == "" else 0 if isinstance(raw, bool) else _int(raw, 0)
            if not 1 <= asked <= MAX_ANY_COUNT:
                raise RequestError(Msg("send.err.count", max=MAX_ANY_COUNT))
            pids, fitting = requests.pick_free_many(files, asked, model=data.get("model") or None,
                                                    racks=list(data.get("racks") or []), material=material)
            if not pids:
                # Multi-filament (item 5): say which filaments are missing, not only that none is idle
                fils = ((files[0].get("profile") or {}).get("filaments") or []) if files else []
                if slots_mod.is_multi((files[0].get("profile") or {}) if files else {}):
                    raise RequestError(Msg("send.err.none_free_slots", filaments=slots_mod.join(
                        [slots_mod.describe(x) for x in fils]).to_json()))
                raise RequestError(Msg("send.err.none_free"))
        else:
            # Chosen printers: one job each, and ``count`` is not read (one send is one job per printer, K4)
            pids = list(dict.fromkeys(p for p in data.get("printers") or [] if p))
            if not pids:
                raise RequestError(Msg("op.err.no_printers"))
        blocked, ok = [], []
        # Multi-filament: the slots the operator has chosen in the print dialog, printer → {filament: slot}
        manual_all = data.get("slots") if isinstance(data.get("slots"), dict) else {}
        for pid in pids:
            name = cfgs[pid].name if pid in cfgs else pid
            f = requests.best_file(pid, files) if pid in cfgs else None
            why = requests.send_blocker(pid, f if f is not None else files[0])
            if why is not None:
                blocked.append({"name": name, "reason": why})
                continue
            fx = f or files[0]
            man = manual_all.get(pid) if isinstance(manual_all.get(pid), dict) else None
            rows = requests.slot_rows(pid, fx, man, user)
            if rows is not None and slots_mod.missing(rows):
                sides = slots_mod.wrong_side(rows, requests._trays(pid))
                blocked.append({"name": name, "reason": sides[0] if len(sides) == 1 else Msg(
                    "job.block.wrong_sides", list=slots_mod.join(sides).to_json()) if sides else Msg(
                    "job.block.slots_missing", materials=", ".join(r.type for r in slots_mod.missing(rows)))})
                continue
            ok.append({"pid": pid, "name": name, "file": fx, "warnings": requests.warnings(pid, fx, material, man),
                       "slots": [r.to_json() for r in rows] if rows else None})
        return {"file": files[0], "files": files, "ok": ok, "blocked": blocked, "material": material,
                "timelapse": data.get("timelapse") is True, "asked": asked, "fitting": fitting,
                # Quality record: only a plain true, and only while the feature is on
                "record": data.get("record") is True and record_on()}

    def short_note(plan: Dict[str, Any], sent: int) -> Optional[Msg]:
        """"Any free printer" with a quantity that found fewer: how many went and why the others did not."""
        if plan.get("asked", 1) <= 1 or sent >= plan["asked"]:
            return None
        fitting = plan.get("fitting", sent)
        key = "send.some_sent_only" if fitting <= 1 else "send.some_sent_1" if sent == 1 else "send.some_sent"
        return Msg(key, sent=sent, asked=plan["asked"], fitting=fitting)

    # Warnings where the details change by themselves (Bambu turns error codes on and off): only the kind of
    # warning counts in the key
    VOLATILE_WARNINGS = {"send.warn.errors"}

    def confirm_key(plan: Dict[str, Any]) -> str:
        """What the operator said yes to with "Send anyway": the printers that get the file, file per printer and
        the warnings.
                The confirmation applies only when the plan is the same when sending (ChatGPT review 2026-12-01, item 5).

                Printers that cannot get the file are not included: the form page sends only the others back, and a printer that moves
                between the two groups changes the list of those that get the file anyway.
        """
        shown = sorted([w["pid"], w["file"]["id"],
                        [m.key if m.key in VOLATILE_WARNINGS else m.to_json() for m in w["warnings"]]]
                       for w in plan["ok"])
        return hashlib.sha256(json.dumps(shown, sort_keys=True, default=str).encode()).hexdigest()[:20]

    def do_send(plan: Dict[str, Any], user: str, source: str = "archive") -> List[int]:
        warn = {w["pid"] for w in plan["ok"] if w["warnings"]}
        return requests.send(plan["file"]["id"], [w["pid"] for w in plan["ok"]], user=user,
                             material=plan["material"], override=warn, source=source,
                             per_printer={w["pid"]: w["file"]["id"] for w in plan["ok"]},
                             slots={w["pid"]: w["slots"] for w in plan["ok"] if w.get("slots")},
                             timelapse=bool(plan.get("timelapse")), record=bool(plan.get("record")))

    # The same road for a send that comes from OrcaSlicer on a PC (app/web/printhost.py)
    # No two sends pick the same printer (docs/features/queue-and-start.md). What guarantees it: one process
    # (``--workers 1``) with one event loop; plan_send and do_send are plain functions, so nothing else runs
    # between the pick of a free printer and the send that makes it busy (``requests.send`` writes the open
    # send at once). The lock below only keeps that true if an ``await`` is ever put between the two: it is
    # an asyncio.Lock, so it waits without blocking the loop. A second worker or a second app on the same
    # database would have no such guarantee and could pick the same printer twice.
    locks: Dict[str, asyncio.Lock] = {}

    def send_lock() -> asyncio.Lock:
        """Made in the loop that uses it (an asyncio.Lock belongs to one loop; tests start several apps)."""
        if "send" not in locks:
            locks["send"] = asyncio.Lock()
        return locks["send"]

    app.state.plan_send, app.state.do_send, app.state.send_lock = plan_send, do_send, send_lock

    def send_data(f: Any) -> Dict[str, Any]:
        return {"file_id": f.get("file_id"), "file_ids": [str(v) for v in f.getlist("file_ids")], "copies": f.get("copies", "1"), "mode": f.get("mode", "printers"),
                "printers": [str(v) for v in f.getlist("printer_ids")], "model": str(f.get("model", "")),
                "racks": [str(v) for v in f.getlist("racks")], "material": str(f.get("material", "")) or None,
                "count": f.get("count", "1")}

    @app.post("/requests")
    async def request_create(request: Request) -> Response:
        """"Send to printer": sent at once. If a printer is not ready, a warning is shown first (K1)."""
        s = require(request, "operator")
        f = await form_of(request, s)
        data = send_data(f)
        if data["mode"] != "printers":
            data["printers"] = []
        user, lang = s.user.username, lang_of(request)
        fid = _int(data["file_id"], 0)
        back_url = f"/files/{fid}" if fid else "/files"
        try:
            # The pick and the send with nothing in between (see send_lock above)
            async with send_lock():
                plan = plan_send(data, user)
                if not plan["ok"]:
                    raise RequestError(*[b["reason"] for b in plan["blocked"][:1]] or [Msg("op.err.no_printers")])
                warn = [w for w in plan["ok"] if w["warnings"]]
                key = confirm_key(plan)
                if (warn or plan["blocked"]) and f.get("confirm") != key:
                    fields = [(k, str(v)) for k, v in f.multi_items() if k not in ("csrf", "confirm", "printer_ids", "mode")]
                    fields += [("mode", "printers")] + [("printer_ids", w["pid"]) for w in plan["ok"]]
                    rows = [{"name": w["name"], "warnings": [tr.text(m, lang) for m in w["warnings"]]} for w in warn]
                    return render(request, "send_warning.html", s, rows=rows, file_id=fid, confirm=key,
                                  file_name=plan["file"].get("original_name", ""), fields=fields,
                                  blocked=[{"name": b["name"], "reason": tr.text(b["reason"], lang)} for b in plan["blocked"]],
                                  n_ok=len(plan["ok"]))
                ids = do_send(plan, user)
        except (RequestError, JobError) as exc:
            return set_flash(RedirectResponse(back_url, status_code=303),
                             Msg("flash.request_failed", reason=err_text(exc, lang)))
        return set_flash(RedirectResponse(WAITING, status_code=303),
                         short_note(plan, len(ids)) or Msg("flash.request_added", n=len(ids)))

    @app.post("/api/requests")
    async def api_request_create(request: Request) -> JSONResponse:
        """For the slicer and other tools: {file_id, printers: [...] | model, racks: [...], count, confirm}. When a
        printer is not
                ready, it answers 409 with the warning and ``confirm_key``. Send the same request again with ``confirm`` equal to that
                key. If printers, files or warnings have changed in the meantime, a new 409 comes with the new warning.
        """
        s = require(request, "operator")
        if not csrf_ok(s.csrf, request.headers.get("x-csrf-token")):
            raise forbidden()
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return JSONResponse({"ok": False, "message": "JSON"}, status_code=400)
        lang = lang_of(request)
        if not body.get("printers"):
            body["mode"] = "any"
        try:
            # The pick and the send with nothing in between (see send_lock above)
            async with send_lock():
                plan = plan_send(body, s.user.username)
                if not plan["ok"]:
                    raise RequestError(*[b["reason"] for b in plan["blocked"][:1]] or [Msg("op.err.no_printers")])
                warn = [w for w in plan["ok"] if w["warnings"]]
                key = confirm_key(plan)
                if (warn or plan["blocked"]) and body.get("confirm") != key:
                    return JSONResponse({"ok": False, "confirm": True, "confirm_key": key,
                                         "changed": bool(body.get("confirm")),
                                         "warnings": {w["pid"]: [tr.text(m, lang) for m in w["warnings"]] for w in warn},
                                         "blocked": {b["name"]: tr.text(b["reason"], lang) for b in plan["blocked"]}},
                                        status_code=409)
                ids = do_send(plan, s.user.username, source="api")
        except (RequestError, JobError) as exc:
            return JSONResponse({"ok": False, "message": err_text(exc, lang)}, status_code=409)
        note = short_note(plan, len(ids))
        return JSONResponse({"ok": True, "requests": ids, "asked": plan["asked"],
                             "note": tr.text(note, lang) if note else None})

    # --- what the app does in the background (operator 2026-11-28) ------------------------------------------
    def batch_view(b: Dict[str, Any], lang: str, plan: Dict[int, Dict[str, Any]]) -> Dict[str, Any]:
        started = stopped = 0
        live: Optional[str] = None  # what happens now with the first one that has not started
        for rid in b["requests"]:
            r = requests.get(rid)
            if r is None:
                continue
            if r["done"] > 0:
                started += 1
            elif r.get("cancelled_at"):
                stopped += 1
            else:
                ps = next((requests.printer_status.get(p) for p in r["printers"]), None)
                if ps is not None and ps.force:
                    stopped += 1
                elif live is None:
                    j = jobs.db.one("SELECT id FROM jobs WHERE request_id = ? AND outcome IS NULL ORDER BY id DESC "
                                    "LIMIT 1", (rid,))
                    q = plan.get(j["id"]) if j else None
                    if q and q.get("reason") is not None:
                        eta = q.get("eta_s")
                        live = tr.text(q["reason"], lang) + (f" · {tr.t('sched.eta', lang, min=max(1, round(eta / 60)))}"
                                                             if eta else "")
                    elif requests.request_status.get(rid) is not None:
                        live = tr.text(requests.request_status[rid], lang)
        total = len(b["requests"])
        status = live if live and started + stopped < total else \
            (tr.text(b["last"], lang) if b.get("last") else tr.t("activity.batch_sending", lang))
        return {"id": b["id"], "file": b["file"], "total": total, "started": started, "stopped": stopped,
                "done": started + stopped >= total,
                "title": tr.t("activity.batch_title", lang, file=b["file"], started=started, total=total),
                "status": status}

    @app.get("/api/activity")
    async def api_activity(request: Request) -> JSONResponse:
        """New messages about the background after ``after`` (seq). Without ``after``: only the current seq and
        batches.
        """
        require(request)
        lang = lang_of(request)
        act = jobs.activity
        after = _int(request.query_params.get("after"), -1)
        if after > act.seq:  # the app has restarted: the count began from the start
            after = -1
        plan = jobs.queue_plan()
        events = []
        for e in act.since(after) if after >= 0 else []:
            text = tr.text(e["text"], lang)
            events.append({"seq": e["seq"], "level": e["level"], "text": text, "batch": e["batch"],
                           "href": "/attention" if e["level"] == "need" else
                           (f"/jobs/{e['job_id']}" if e["job_id"] else "/jobs?tab=waiting")})
        return JSONResponse({"seq": act.seq, "events": events,
                             "batches": [batch_view(b, lang, plan) for b in act.batches()]},
                            headers={"Cache-Control": "no-store"})

    @app.get("/api/requests")
    async def api_requests(request: Request) -> JSONResponse:
        require(request)
        lang = lang_of(request)
        return JSONResponse([{"id": r["id"], "file_id": r["file_id"], "copies": r["copies"], "done": r["done"],
                              "live": r["live"], "owed": r["owed"],
                              "status": tr.text(requests.request_status.get(r["id"]), lang) or None}
                             for r in requests.open()])

    # --- endringer ---------------------------------------------------------------------------------
    async def act(request: Request, fn: Callable[[Any, str], Any], done: Optional[Msg], default: str,
                  role: Optional[str] = "operator") -> Response:
        s = require(request, role) if role else require(request)
        f = await form_of(request, s)
        target = back(request, default)
        try:
            fn(f, s.user.username)
        except RequestError as exc:
            return set_flash(RedirectResponse(target, status_code=303),
                             Msg("flash.request_failed", reason=err_text(exc, lang_of(request))))
        resp = RedirectResponse(target, status_code=303)
        return set_flash(resp, done) if done else resp

    @app.post("/requests/{rid}/cancel")
    async def request_cancel(request: Request, rid: int) -> Response:
        # Removing a waiting file needs operator access (operator 2026-12-07; before, everyone logged in could).
        return await act(request, lambda f, u: requests.cancel(rid, u), Msg("flash.request_cancelled"), WAITING)

    @app.post("/api/requests/{rid}/cancel")
    async def api_request_cancel(request: Request, rid: int) -> JSONResponse:
        """"Remove from queue" in the detail panel on the wall."""
        s = require(request, "operator")
        if not csrf_ok(s.csrf, request.headers.get("x-csrf-token")):
            raise forbidden()
        try:
            requests.cancel(rid, s.user.username)
        except RequestError as exc:
            return JSONResponse({"ok": False, "message": err_text(exc, lang_of(request))}, status_code=404)
        requests.tick()
        return JSONResponse({"ok": True, "message": tr.t("flash.request_cancelled", lang_of(request))})

    @app.post("/api/printers/{pid}/door-undo")
    async def api_door_undo(request: Request, pid: str) -> JSONResponse:
        """Undo "Cleared by the door" within its window (docs/features/door-ready.md)."""
        s = require(request, "operator")
        if not csrf_ok(s.csrf, request.headers.get("x-csrf-token")):
            raise forbidden()
        if not jobs.door.undo(pid, s.user.username):
            return JSONResponse({"ok": False, "message": tr.t("door.undo_late", lang_of(request))}, status_code=409)
        return JSONResponse({"ok": True, "message": tr.t("door.undone", lang_of(request))})

    @app.post("/requests/{rid}/move")
    async def request_move(request: Request, rid: int) -> Response:
        return await act(request, lambda f, u: requests.move(rid, 1 if f.get("dir") == "down" else -1), None, WAITING)

    @app.post("/requests/release")
    async def request_release(request: Request) -> Response:
        return await act(request, lambda f, u: requests.release(str(f.get("printer_id", "")), u),
                         Msg("flash.printer_released"), "/attention")

    @app.post("/requests/force")
    async def request_force(request: Request) -> Response:
        return await act(request, lambda f, u: requests.force(str(f.get("printer_id", "")), u),
                         Msg("flash.request_forced"), "/attention")
