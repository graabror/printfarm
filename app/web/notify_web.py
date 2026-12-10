"""Settings › Notifications (step 5b; one feature since 2026-12-09): an own recipient per user and, for an
administrator, the shared recipient, on one page. "Save and test" saves and sends a test notification, and the answer is shown at once.
"""
from __future__ import annotations

import dataclasses
import time
from typing import Any, Callable, Dict, Optional

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.auth import csrf_ok
from app.domain.notify import EVENTS, FORMATS, SHARED, Notifier, Target, check_url
from app.i18n import LANGS, Msg, Translator
from app.web.flash import set_flash


def last_text(notifier: Notifier, who: str, tr: Translator, lang: str) -> Optional[Dict[str, Any]]:
    last = notifier.last.get(who)
    if not last:
        return None
    hhmm = time.strftime("%H:%M", time.localtime(last["at"]))
    return {"ok": last["ok"], "text": tr.t("notify.last", lang, time=hhmm, result=tr.text(last["msg"], lang))}


def form_ctx(notifier: Notifier, who: str, tr: Translator, lang: str, *, target: Optional[Target] = None,
             error: str = "") -> Dict[str, Any]:
    t = target or notifier.load(who)
    if target is None and not t.url:
        t = dataclasses.replace(t, lang=lang)  # new recipient: messages in the user's language
    return {"target": t, "has_token": bool(t.token), "error": error, "last": last_text(notifier, who, tr, lang),
            "events": [(k, tr.t("notify.ev." + k, lang)) for k in EVENTS],
            "formats": [(k, tr.t("notify.fmt." + k, lang)) for k in FORMATS]}


def register(app: FastAPI, *, notifier: Notifier, require: Callable[..., Any], render: Callable[..., HTMLResponse],
             forbidden: Callable[[], Exception], tr: Translator, lang_of: Callable[[Request], str],
             audit: Callable[..., None]) -> None:

    async def read(request: Request, s: Any, who: str) -> tuple:
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise forbidden()
        old = notifier.load(who)
        fmt = str(form.get("fmt", "json"))
        lang = str(form.get("lang", lang_of(request)))
        token = str(form.get("token", "")).strip()
        if form.get("token_clear") == "1":
            token = ""
        elif not token:
            token = old.token  # empty field = keep the stored key
        t = Target(url=str(form.get("url", "")).strip(), fmt=fmt if fmt in FORMATS else "json", token=token,
                   events=tuple(e for e in form.getlist("events") if e in EVENTS),
                   lang=lang if lang in LANGS else lang_of(request), enabled=form.get("enabled") == "1")
        return t, str(form.get("op", "save"))

    async def handle(request: Request, s: Any, who: str, back: str,
                     page: Callable[[Request, Any, Target, str], HTMLResponse]) -> Response:
        lang = lang_of(request)
        t, op = await read(request, s, who)
        if op == "delete":
            notifier.delete(who)
            audit(request, s, "notify_deleted", who)
            return set_flash(RedirectResponse(back, status_code=303), Msg("flash.notify_deleted"))
        err = check_url(t.url, t.fmt) if (t.url or op == "test") else None
        if err is not None:
            return page(request, s, t, tr.text(err, lang))
        notifier.save(who, t, s.user.username)
        audit(request, s, "notify_saved", who)
        if op != "test":
            return set_flash(RedirectResponse(back, status_code=303), Msg("flash.notify_saved"))
        ok, msg = await notifier.test(who, t)
        flash = Msg("flash.notify_test_ok", result=tr.text(msg, lang)) if ok else \
            Msg("flash.notify_test_failed", result=tr.text(msg, lang))
        return set_flash(RedirectResponse(back, status_code=303), flash)  # the answer is also shown in the form

    # --- one page for both (operator 2026-12-09, items 15 and 23): Settings › Notifications, a feature -------
    def page(request: Request, s: Any, *, mine: Optional[Target] = None, shared: Optional[Target] = None,
             error_mine: str = "", error_shared: str = "") -> HTMLResponse:
        lang = lang_of(request)
        ident = getattr(request.state, "ident", None)
        own = not (ident is not None and ident.anonymous)  # device access without a user has no own recipient
        return render(request, "settings_notify.html", s, status_code=400 if (error_mine or error_shared) else 200,
                      nf_mine=form_ctx(notifier, str(s.user.id), tr, lang, target=mine, error=error_mine) if own else None,
                      nf_shared=form_ctx(notifier, SHARED, tr, lang, target=shared, error=error_shared)
                      if s.user.has_role("admin") else None)

    @app.get("/settings/notify", response_class=HTMLResponse)
    async def notify_page(request: Request) -> HTMLResponse:
        # Operators and up: "Save and test" makes the server call an address inside the network and shows the
        # outcome, which a viewer could use to map the network (review 2026-12-07).
        return page(request, require(request, "operator"))

    @app.get("/admin/notify")
    async def admin_notify(request: Request) -> Response:
        require(request, "admin")
        return RedirectResponse("/settings/notify#shared", status_code=303)  # the old address

    @app.post("/admin/notify")
    async def admin_notify_save(request: Request) -> Response:
        s = require(request, "admin")
        return await handle(request, s, SHARED, "/settings/notify#shared",
                            lambda rq, ss, t, e: page(rq, ss, shared=t, error_shared=e))

    @app.post("/settings/notify")
    async def user_notify_save(request: Request) -> Response:
        s = require(request, "operator")
        ident = getattr(request.state, "ident", None)
        if ident is not None and ident.anonymous:
            raise forbidden()  # device access without a user has no own recipient
        return await handle(request, s, str(s.user.id), "/settings/notify#mine",
                            lambda rq, ss, t, e: page(rq, ss, mine=t, error_mine=e))
