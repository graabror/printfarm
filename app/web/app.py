"""FastAPI app: status wall (SSE), jobs, racks, translations, Bambu error codes and administration.

Access goes through ``AccessPolicy`` (app/web/access.py): login is a setting, off by default on the closed
network. All user-visible texts go through ``Translator`` (app/i18n.py).
"""
from __future__ import annotations

import hashlib
import hmac
import html
from datetime import datetime

import asyncio
import logging
import os
import re
import json
import secrets
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional
from urllib.parse import quote, urlencode, urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.datastructures import UploadFile
from jinja2 import pass_context

from app.auth import ROLES, AuthError, AuthService, Session, csrf_ok, now_iso
from app.domain.hours import HoursCounter
from app.domain.printer_files import FetchError, PrinterFileFetches
from app.domain.jobs import JobService
from app.domain.projects import ProjectError
from app.domain.manager import StatusManager
from app.domain.status import Connection
from app.hms import HmsCatalog, HmsImportError, device_of
from app.i18n import DEFAULT_LANG, LANGS, Msg, Translator, pick_lang
from app.models import BY_MODEL, PROFILES, READ_ONLY, display_model, model_labels, read_only_model
from app.printers import (
    BAMBU_SERIAL_LEN,
    DEFAULT_FEEDER,
    MODELS,
    PrinterInput,
    PrinterRepo,
    ValidationError,
    feeder_choices,
)
from app.features import FEATURES, Features
from app.racks import MAX_LEVEL, RackError, RackRepo
from app.secretbox import mask_serial
from app.camera import CameraService
from app.temp_history import TempHistory
from app.web.model_icons import model_mark
from app.thumbs import JobThumbs
from app.web.access import DEVICE_COOKIE, MODES, AccessPolicy, remote_access_on, set_remote_access
from app.web.flash import COOKIE as FLASH_COOKIE, read_flash, set_flash
from app import install_track, setup_code
from app.web import addons_web, firstrun_web, notify_web, settings_menu
from app.web.tiles import feeder_text, fmt_duration, signature
from app import build_id
from app.backup import BackupError, Backups
from app.domain.control import ControlError, PrinterControl
from app.domain.notify import Notifier
from app import printer_import, setup_io, upgrade
from app import release_feed, setup_files, updates
from app.domain.feedback import ISSUES_URL, FeedbackStore, clean_client
from app.domain.maintenance import Maintenance
from app.power import KINDS as RELAY_KINDS, PowerService, RelayError
from app.firmware import LATEST as FW_LATEST, FirmwareStore, guess as fw_guess, status as fw_status
from app.domain.eventlog import SOURCES as LOG_SOURCES, EventLog
from app.domain.stats import PERIODS as STAT_PERIODS, KEEP_RANGE as STAT_KEEP_RANGE, PrintStats, compute as compute_stats
from app.web.tiles import tile as build_tile

HERE = Path(__file__).parent
KEEPALIVE_S = 15.0
ASK_TTL_S = 300  # how long the step that asks before changing one's own account can be opened
RECHECK_S = 5.0  # how often an open live stream checks that its session still holds
# The reasons Settings › Users can show after a refused change (?err=…); nothing else is shown from the address.
USERS_ERRORS = ("users.err.last_admin_keep", "users.err.last_admin", "users.err.self", "auth.err.role",
                "auth.err.not_found")
SESSION_COOKIE = "pf_session"
LOGIN_CSRF_COOKIE = "pf_login_csrf"
LANG_COOKIE = "pf_lang"
SETUP_CODE_USER = "\x00setup-code"  # the login limiter's name for guesses at the setup code (no user can have it)
LANG_SWITCH_KEY = "ui.lang_switch"
UPDATE_CHANNEL_KEY = "update.channel"
UPDATE_FEED_KEY = "update.feed"
# Texts the browser needs (the status wall is drawn in JavaScript).
JS_I18N_PREFIXES = ("wall.", "tile.", "detail.", "act.", "cls.", "attn.", "count.", "ui.", "nav.attention", "control.",
                    "attention.open_queue", "flash.maintenance_", "camera.", "time.",
                    "requests.submit", "tuning.", "printer_files.", "project.tile.")
_DEC_POINT = re.compile(r"(?<=\d)\.(?=\d)")  # the decimal point in "0.4 mm" and "P1S 0.4 mm", not a full stop in a sentence


def dec_text(v: Any, lang: str) -> str:
    """A number or a label with numbers ("Bambu Lab P1S 0.4 mm") in the language's decimal sign."""
    return str(v) if lang == "en" else _DEC_POINT.sub(",", str(v))

# Everything is loaded from our own host. CSP enforces it in the browser too.
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
    "frame-ancestors 'none'; form-action 'self'"
)


def sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}\n\n"


class NeedsLogin(Exception):
    pass


class Forbidden(Exception):
    pass


def create_app(
    manager: StatusManager,
    auth: AuthService,
    repo: Optional[PrinterRepo] = None,
    *,
    cookie_secure: bool = False,
    background: Optional[List[Any]] = None,
    start_manager: bool = True,
    jobs: Optional[JobService] = None,
    access: Optional[AccessPolicy] = None,
    translator: Optional[Translator] = None,
    racks: Optional[RackRepo] = None,
    hms: Optional[HmsCatalog] = None,
    coalesce_s: float = 1.0,
    backups: Optional[Backups] = None,
    slicer: Optional[Any] = None,
    notifier: Optional[Notifier] = None,
) -> FastAPI:
    db = auth.db
    features = Features(db)
    access = access or AccessPolicy(auth, mode="all")
    tr = translator or Translator(db)
    racks = racks or RackRepo(db)
    hms = hms or HmsCatalog(db)
    # Local notifications (step 5b): address and key are encrypted with the same key as the printer secrets.
    notifier = notifier or Notifier(db, tr, box=repo.box if repo is not None else None)
    layout = {"version": 0}

    for cfg in manager.configs.values():  # simulated racks live in memory only
        if cfg.rack_id and cfg.rack_id.startswith("sim:"):
            racks.add_sim(cfg.rack_id[4:])

    eventlog = EventLog(db, manager)
    stats = PrintStats(db, manager)  # statistikk (docs/features/statistics.md)
    APP_VERSION = build_id()
    feedback_dir = (Path(db.path).parent if db.path != ":memory:" else Path(tempfile.mkdtemp())) / "feedback"
    feedback = FeedbackStore(db, feedback_dir)
    data_root = feedback_dir.parent  # the data folder: the setup code lives here (app/setup_code.py)
    farm = {"name": firstrun_web.setting(db, firstrun_web.FARM_NAME_KEY)}  # the farm's name, from the setup

    def printer_total() -> int:
        """Every printer, archived ones too (Kvalitet, part 4, L1)."""
        return max(len(repo.list()) if repo is not None else 0, len(manager.configs))  # simulated ones too

    firstrun_web.mark_existing(db, printer_total())
    camera = CameraService(manager)
    job_thumbs = JobThumbs(manager, feedback_dir.parent / "job-thumbs", on_ready=manager.republish)
    temp_history = TempHistory(manager)  # K6: the last 30 min in memory, for the graph in the panel
    # Automatic slicing (docs/features/slicing.md): client for printfarm-slicer. Off when PRINTFARM_SLICER_URL
    # is missing.
    slicing = None
    if jobs is not None:
        from app.domain.slicing import SliceService, SlicerClient, SlicerConfig
        slicing = SliceService(db, jobs.archive, slicer or SlicerClient(SlicerConfig.from_env()),
                               vendor_of=lambda m: BY_MODEL[m].vendor if m in BY_MODEL else None, audit=auth.audit,
                               feature_on=lambda: features.on("slicing"))
        from app.domain.orca_exchange import Exchange
        slicing.exchange = Exchange.from_env(jobs.archive.max_file_bytes)
        jobs.slicing = slicing
    # The archive shown in the full OrcaSlicer, and files saved there taken in (app/domain/orca_mirror.py).
    orca_mirror = None
    if slicing is not None and slicing.exchange.configured:
        from app.domain.orca_mirror import Mirror
        orca_mirror = slicing.mirror = Mirror(slicing.exchange, jobs.archive)

    async def orca_mirror_loop() -> None:
        failed = False
        while True:
            try:  # in a thread: it walks folders and may copy a large file
                await asyncio.get_running_loop().run_in_executor(None, orca_mirror.run_once)
                failed = False
            except Exception:  # noqa: BLE001  the folder belongs to another container: never stop the app for it
                if not failed:
                    logging.getLogger(__name__).warning("OrcaSlicer: the archive folder could not be updated", exc_info=True)
                failed = True
            await asyncio.sleep(5)
    maintenance = Maintenance(db, eventlog=eventlog, audit=lambda u, a, t=None, d=None: auth.audit(u, a, t, d))
    power = PowerService(db, getattr(repo, "box", None), eventlog=eventlog,
                         audit=lambda u, a, t=None, d=None: auth.audit(u, a, t, d),
                         rack_of=lambda pid: manager.configs[pid].rack_id if pid in manager.configs else None)
    firmware = FirmwareStore(db, feedback_dir.parent / "firmware", audit=lambda u, a, t=None, d=None: auth.audit(u, a, t, d))
    if jobs is not None:
        jobs.in_maintenance = maintenance.is_on
    control = PrinterControl(db, manager, audit=lambda u, a, t=None, d=None: auth.audit(u, a, t, d), eventlog=eventlog,
                             on_job_control=jobs.operator_controlled if jobs is not None else None)
    hours = HoursCounter(db, manager)
    fetches = PrinterFileFetches(manager, jobs.archive, audit=lambda u, a, t=None, d=None: auth.audit(u, a, t, d)) \
        if jobs is not None else None
    async def nightly_hide() -> None:
        """Hide finished jobs older than 7 days, every night at 03:30 (operator 2026-11-24)."""
        while True:
            now = time.time()
            lt = time.localtime(now)
            target = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 3, 30, 0, 0, 0, -1))
            if target <= now:
                target += 86400
            await asyncio.sleep(target - now)
            job_thumbs.prune()  # images of prints started outside the app (finding 40)
            try:
                gone = feedback.purge()  # acknowledged feedback older than the chosen number of days
                if gone:
                    eventlog.add("info", "app", Msg("log.ev.feedback_purged", n=gone))
            except Exception:  # noqa: BLE001
                logging.getLogger("app.feedback").warning("Deleting old feedback failed", exc_info=True)
            try:
                n = jobs.hide_older(jobs.HIDE_AFTER_DAYS, "system") if jobs is not None else 0
                if n:
                    eventlog.add("info", "app", Msg("log.ev.jobs_auto_hidden", n=n))
            except Exception:  # noqa: BLE001
                logging.getLogger("app.jobs").warning("Automatic hiding of jobs failed", exc_info=True)

    async def nightly_backup() -> None:
        """Automatic copy at 03:00 local time, without the key. The last 14 are kept (app/backup.py)."""
        while True:
            now = time.time()
            lt = time.localtime(now)
            target = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 3, 0, 0, 0, 0, -1))
            if target <= now:
                target += 86400
            await asyncio.sleep(target - now)
            try:
                # Sunday: weekly copy with the file archive. Other nights: settings and history (finding 10).
                weekly = datetime.now().weekday() == 6
                path = await asyncio.to_thread(backups.create, ("settings", "history", "files") if weekly
                                               else ("settings", "history"), kind="weekly" if weekly else "auto",
                                               live_db=db)
                eventlog.add("info", "app", Msg("log.ev.backup_auto", name=path.name))
            except Exception:  # noqa: BLE001
                logging.getLogger("app.backup").error("Automatic backup failed", exc_info=True)

    async def control_loop() -> None:
        while True:
            try:
                before = set(control.pending)
                control.tick()
                hours.tick()
                for pid in before | set(control.pending):
                    if pid in manager.configs:
                        manager.refresh(pid)  # the card shows "sent", a warning or a new state
            except Exception:  # noqa: BLE001
                logging.getLogger(__name__).warning("Follow-up of a control command failed", exc_info=True)
            await asyncio.sleep(1.0)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        tasks = []
        # Background tasks are scheduled first, so that the scenarios' setup runs before the first connection.
        for factory in background or []:
            tasks.append(asyncio.ensure_future(factory()))
        logging.getLogger("app").addHandler(eventlog.handler)
        tasks.append(asyncio.ensure_future(eventlog.run()))
        tasks.append(asyncio.ensure_future(stats.run()))
        tasks.append(asyncio.ensure_future(control_loop()))
        tasks.append(asyncio.ensure_future(temp_history.run()))
        tasks.append(asyncio.ensure_future(notifier.run(manager, tile_for)))
        if slicing is not None and slicing.client.cfg.enabled:  # the loop rests while the feature is off
            tasks.append(asyncio.ensure_future(slicing.run()))
        if orca_mirror is not None:
            tasks.append(asyncio.ensure_future(orca_mirror_loop()))
        if backups is not None:
            tasks.append(asyncio.ensure_future(nightly_backup()))
        tasks.append(asyncio.ensure_future(nightly_hide()))  # also deletion of old feedback
        tasks.append(asyncio.ensure_future(update_feed_loop()))  # does nothing until a channel is chosen
        tasks.append(asyncio.ensure_future(update_tidy()))
        if start_manager:
            await manager.start()
        if jobs is not None:
            await jobs.start()
        try:
            yield
        finally:
            if jobs is not None:
                await jobs.stop()
            if fetches is not None:
                await fetches.stop()
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            try:
                hours.save()  # telt utskriftstid siden forrige lagring
            except Exception:  # noqa: BLE001
                logging.getLogger("app").warning("The operating hours were not stored", exc_info=True)
            logging.getLogger("app").removeHandler(eventlog.handler)
            if start_manager:
                await manager.stop()

    app = FastAPI(title="Print farm", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.temp_history = temp_history
    app.state.manager = manager
    app.state.notifier = notifier
    app.state.eventlog = eventlog
    app.state.control = control
    app.state.hours = hours
    app.state.feedback = feedback
    app.state.maintenance = maintenance
    app.state.firmware = firmware
    app.state.power = power
    app.state.auth = auth
    app.state.translator = tr
    app.state.racks = racks
    app.state.access = access
    app.state.hms = hms
    templates = Jinja2Templates(directory=str(HERE / "templates"))
    templates.env.globals["HAS_JOBS"] = jobs is not None
    templates.env.globals["LANGS"] = LANGS
    templates.env.globals["LANG_SHORT"] = {"en": "EN", "nb": "NO", "uk": "УКР"}
    templates.env.globals["feeder_choices"] = feeder_choices
    templates.env.globals["read_only_model"] = read_only_model
    templates.env.globals["display_model"] = display_model
    templates.env.globals["model_mark"] = model_mark  # finding 26: the model image outside the wall too

    # B5: "device:tdSost" is the system's own name for a device without login. Shown as "this device" or
    # "device tdSost" in the user's language.
    DEVICE_RE = re.compile(r"device:([A-Za-z0-9_-]{4,16})")
    QUEUE_ACTOR_RE = re.compile(r"(?:queue|kø):(\d+)")

    @pass_context
    def who(ctx: Any, value: Any) -> str:
        text = "" if value is None else str(value)
        lang = ctx.get("lang") or "en"
        q = QUEUE_ACTOR_RE.fullmatch(text)
        if q:  # the background queue, not an internal id in one language (finding 50)
            return tr.t("who.queue", lang, id=q.group(1))
        if "device:" not in text:
            return text
        u = ctx.get("user")
        me = getattr(u, "username", None)
        return DEVICE_RE.sub(lambda m: tr.t("who.this_device" if m.group(0) == me else "who.device", lang, id=m.group(1)), text)
    templates.env.filters["who"] = who
    templates.env.filters["msg"] = Msg.parse  # a Msg stored as JSON, for m() in a template
    templates.env.globals["READ_ONLY_MODELS"] = [p.model for p in PROFILES if p.support == READ_ONLY]
    app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")
    # Pictures of printer models (app/models.py), by fixed names: the installation's own from the data folder
    # when it has them, else the ones that come with the app.
    from app import models as models_mod
    models_mod.PHOTO_DIR = None if db.path == ":memory:" else Path(db.path).parent / "printer-images"

    @app.get("/printer-images/{name}")
    async def printer_image(name: str) -> Response:
        p = models_mod.photo_file(name)
        if p is None:
            return Response(status_code=404)
        return FileResponse(p, media_type="image/png", headers={"Cache-Control": "max-age=3600",
                                                                "X-Content-Type-Options": "nosniff"})

    # --- remote access (phase 5): central on/off switch for requests from outside ------------------
    remote_state = {"on": False, "forced_off": False}
    REMOTE_FORCED_KEY = "remote_access.forced_off"  # kept, so Attention still says why after the next restart

    def set_forced_off(on: bool) -> None:
        if on:
            db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?, '1', ?, 'system') "
                       "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                       (REMOTE_FORCED_KEY, now_iso()))
        else:
            db.execute("DELETE FROM settings WHERE key = ?", (REMOTE_FORCED_KEY,))
        remote_state["forced_off"] = on

    def sync_remote_state() -> None:
        """Reads Remote access from the database: at start-up and after an import of the setup.
        Never "nobody logs in" together with access from outside: that would give the internet an administrator
        without a password (security review of the login mode, MEDIUM). Finding both (the value in printfarm.env,
        a restore, an import) keeps access from outside off and says so in the log and on Attention."""
        remote_state["on"] = remote_access_on(db)
        remote_state["forced_off"] = db.one("SELECT 1 FROM settings WHERE key = ?", (REMOTE_FORCED_KEY,)) is not None
        if access.mode == "off" and remote_state["on"]:
            set_remote_access(db, False, "system")
            remote_state["on"] = False
            set_forced_off(True)
            eventlog.add("warning", "app", Msg("log.ev.remote_forced_off"))

    sync_remote_state()

    @app.middleware("http")
    async def remote_gate(request: Request, call_next: Any) -> Any:
        if not remote_state["on"] and (access.is_remote(access.client_ip(request))
                                       or access.forwarded_unverified(request)):
            lang = pick_lang(request.cookies.get(LANG_COOKIE))
            if request.url.path.startswith("/api/") or request.url.path == "/events":
                return JSONResponse({"detail": "Remote access is off"}, status_code=403)
            title = html.escape(tr.t("remote.blocked_title", lang))  # translations can be changed in the app (finding 47)
            text = html.escape(tr.t("remote.blocked_text", lang))
            return HTMLResponse(f'<!doctype html><html lang="{lang}"><meta charset="utf-8"><title>{title}</title>'
                                f'<h1>{title}</h1><p>{text}</p></html>', status_code=403)
        return await call_next(request)

    # A feature that is switched off (Settings › Features) answers "not found" on its addresses.
    @app.middleware("http")
    async def feature_gate(request: Request, call_next: Any) -> Any:
        name = features.for_path(request.url.path)
        if name and not features.on(name):
            return PlainTextResponse("Not found", status_code=404)
        return await call_next(request)

    # The largest upload per route (review 2026-11-25, finding 46). Without Content-Length (chunked) the
    # upload is rejected, so the server never buffers an unlimited body before the limit is checked.
    file_limit = (jobs.archive.max_file_bytes if jobs is not None else 1 << 30) + (1 << 20)
    UPLOAD_LIMITS = {"/files": file_limit, "/jobs": file_limit, "/firmware/upload": 3 << 30,
                     "/admin/backup/check": 50 << 30, "/admin/setup/check": 64 << 20, "/admin/printers/import/check": 2 << 20, "/api/feedback": 25 << 20,
                     "/admin/update/upload": updates.MAX_BUNDLE + (1 << 20)}

    @app.middleware("http")
    async def upload_limits(request: Request, call_next: Any) -> Any:
        limit = UPLOAD_LIMITS.get(request.url.path) if request.method == "POST" else None
        if limit is not None and "multipart/form-data" in request.headers.get("content-type", ""):
            raw = request.headers.get("content-length")
            if raw is None or not raw.isdigit():
                return PlainTextResponse("Length required", status_code=411)
            if int(raw) > limit:
                return PlainTextResponse("Too large", status_code=413)
        return await call_next(request)

    @app.middleware("http")
    async def host_and_origin_gate(request: Request, call_next: Any) -> Any:
        """Review 2026-11-25, finding 2: reject foreign host names (DNS rebinding) and changing requests from
                another origin. With login off the network is the only access control, so this must hold.
        """
        if not access.host_allowed(request.headers.get("host", "")):
            return PlainTextResponse("Unknown host. Add it to PRINTFARM_ALLOWED_HOSTS.", status_code=400)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            site = request.headers.get("sec-fetch-site")
            if site == "cross-site" or (origin and origin != "null"
                                        and origin.split("//", 1)[-1].lower() != request.headers.get("host", "").lower()):
                return PlainTextResponse("Cross-origin request refused.", status_code=403)
        return await call_next(request)

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        new_device = getattr(request.state, "new_device", None)
        if new_device:
            response.set_cookie(DEVICE_COOKIE, new_device, max_age=10 * 365 * 86400, httponly=True,
                                samesite="lax", secure=cookie_secure)
        if request.url.path.startswith("/static"):
            # Revalidate with ETag, so new versions are used without a forced reload.
            response.headers["Cache-Control"] = "no-cache"
        elif request.url.path != "/events":
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(NeedsLogin)
    async def _needs_login(request: Request, _exc: NeedsLogin) -> Response:
        if request.url.path.startswith("/api/") or request.url.path == "/events":
            return JSONResponse({"detail": "Login required"}, status_code=401)
        return RedirectResponse("/login", status_code=303)

    @app.exception_handler(Forbidden)
    async def _forbidden(request: Request, _exc: Forbidden) -> Response:
        return HTMLResponse("Forbidden", status_code=403)

    # --- hjelpere -----------------------------------------------------------
    def lang_of(request: Request) -> str:
        return pick_lang(request.cookies.get(LANG_COOKIE))

    def require(request: Request, role: str = "viewer") -> Session:
        ident = access.identify(request, SESSION_COOKIE)
        request.state.ident = ident
        if ident.session is None:
            raise NeedsLogin()
        if not ident.session.user.has_role(role):
            raise Forbidden()
        return ident.session

    def audit(request: Request, s: Session, action: str, target: Optional[str] = None,
              detail: Optional[str] = None) -> None:
        ident = getattr(request.state, "ident", None)
        auth.audit(s.user.username, action, target, detail,
                   device=ident.device if ident else None, origin=ident.origin if ident else None)

    async def form_with_csrf(request: Request, s: Session) -> Dict[str, str]:
        form = await request.form()
        data = {k: str(v) for k, v in form.items()}
        if not csrf_ok(s.csrf, data.get("csrf")):
            raise Forbidden()
        return data

    def err_text(exc: Exception, lang: str) -> str:
        msgs = getattr(exc, "messages", None)
        if msgs:
            return " ".join(tr.text(m, lang) for m in msgs)
        msg = getattr(exc, "msg", None)
        return tr.text(msg, lang) if msg is not None else str(exc)

    attn_cache: Dict[str, Any] = {"at": 0.0, "n": 0}

    def attention_count() -> int:
        if time.monotonic() - attn_cache["at"] > 2.0:
            attn_cache["n"] = sum(1 for v in manager.views() if tile_for(v, DEFAULT_LANG)["attention"])
            attn_cache["at"] = time.monotonic()
        return attn_cache["n"]

    def here_of(request: Request) -> str:
        """Where the language switch comes back to. A page shown as the answer to a form (an error after a POST)
        has an address that cannot be opened again, so it goes back to the page the form was on (the referrer,
        from this site only), or to the start page."""
        url = request.url
        if request.method not in ("GET", "HEAD"):
            ref = urlsplit(request.headers.get("referer") or "")
            if ref.netloc != url.netloc or not ref.path.startswith("/"):
                return "/"
            url = ref
        return quote(str(url.path) + (("?" + url.query) if url.query else ""), safe="/?=&")

    def render(request: Request, name: str, s: Optional[Session], status_code: int = 200, **ctx: Any) -> HTMLResponse:
        lang = lang_of(request)
        ident = getattr(request.state, "ident", None)
        base = {
            "session": s, "user": s.user if s else None, "csrf": s.csrf if s else "",
            "anonymous": bool(ident and ident.anonymous), "login_mode": access.mode, "lang": lang,
            "t": lambda key, **p: tr.t(key, lang, **p),
            "m": lambda msg: tr.text(msg, lang),
            "role_label": lambda role: tr.t(f"role.{role}", lang),
            "feeder_text": lambda src: feeder_text(src, lambda k, **p: tr.t(k, lang, **p)),
            # A duration in the page's language: "1 h 5 min", "40 min" (never "0 h 40 min"; design review M6).
            "dur": lambda sec: fmt_duration(sec, lambda k, **p: tr.t(k, lang, **p)),
            # A decimal number with the language's sign: "1.5" in English, "1,5" in Norwegian and Ukrainian.
            "dec": lambda v: dec_text(v, lang),  # only a point between digits
            "attention_count": attention_count() if s else 0,
            "app_version": APP_VERSION,
            "feedback_new": feedback.counts()["new"] if s and s.user.has_role("operator") else 0,
            "feedback_on": feedback.enabled(),
            "feature": features.on,
            "farm_name": farm["name"],
            # The Settings menu for this person (app/web/settings_menu.py).
            "settings_menu": lambda u, path: settings_menu.menu(u, features.on, jobs is not None, path),
            "server_now": int(time.time()),  # the machine's clock, for the check against the browser's
            "lang_switch": lang_switch(),
            "flash": flash_ctx(request, lang),
            "here": here_of(request),
        }
        resp = templates.TemplateResponse(request, name, {**base, **ctx}, status_code=status_code)
        if base["flash"] is not None or request.cookies.get(FLASH_COOKIE):
            resp.delete_cookie(FLASH_COOKIE, path="/")  # shown once
        return resp

    def flash_ctx(request: Request, lang: str) -> Optional[Dict[str, Any]]:
        f = read_flash(request)
        if f is None:
            return None
        return {"text": tr.text(f["msg"], lang), "undo_restore": f["undo_restore"], "undo_stock": f["undo_stock"]}

    # --- language ----------------------------------------------------------------
    def lang_switch() -> list:
        """The languages in the switch at the top of every page, or [] when it is off (the default). One setting
        for the installation, chosen by an administrator under Settings › General: a site where most read
        English and some read another language gets one click instead of a trip to the settings."""
        r = db.one("SELECT value FROM settings WHERE key = ?", (LANG_SWITCH_KEY,))
        codes = [c for c in (r["value"] if r else "").split(",") if c in LANGS]
        return codes if len(codes) >= 2 else []

    @app.post("/settings/lang-switch")
    async def lang_switch_save(request: Request) -> Response:
        s = require(request, "admin")
        await form_with_csrf(request, s)
        picked = {str(v) for v in (await request.form()).getlist("langs")}
        codes = [c for c in LANGS if c in picked]
        if len(codes) < 2:
            codes = []  # one language is no choice: the switch is off
        db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
                   "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
                   "updated_by = excluded.updated_by", (LANG_SWITCH_KEY, ",".join(codes), now_iso(), s.user.username))
        audit(request, s, "lang_switch", None, ",".join(codes) or "off")
        return set_flash(RedirectResponse("/settings#language", status_code=303), Msg("flash.saved"))

    @app.get("/lang/{code}")
    async def set_lang(request: Request, code: str, next: str = "/") -> Response:
        target = next if next.startswith("/") and not next.startswith("//") else "/"
        resp = RedirectResponse(target, status_code=303)
        if code in LANGS:
            resp.set_cookie(LANG_COOKIE, code, max_age=10 * 365 * 86400, samesite="lax", secure=cookie_secure)
        return resp

    # --- innlogging ---------------------------------------------------------
    @app.get("/login", response_class=HTMLResponse)
    async def login_form(request: Request) -> Response:
        if auth.session(request.cookies.get(SESSION_COOKIE)):
            return RedirectResponse("/", status_code=303)
        token = secrets.token_urlsafe(24)
        resp = render(request, "login.html", None, login_csrf=token, first_admin=first_admin_needed(), error=None,
                      code_lines=install_track.setup_code_lines(install_track.track()))
        resp.set_cookie(LOGIN_CSRF_COOKIE, token, httponly=True, samesite="strict", secure=cookie_secure, max_age=900)
        return resp

    def first_admin_needed() -> bool:
        """True while the farm has no active administrator. The setup code is then made in the data folder, for
        `printfarm setup-code` to print; once there is one, the code is removed."""
        needed = auth.active_admins() == 0
        try:
            setup_code.current(data_root, needed)
        except OSError:  # a read-only data folder: the form still shows, and the CLI way still works
            pass
        return needed

    # Wrong setup codes: a cap for all addresses together, besides the login limiter per address, and one line in the
    # log per address per window rather than one per try (security review of part 3, nits 1 and 3). At the cap new
    # tries wait SETUP_LOCK_S; the code itself stays, so nobody on the network can keep changing it while the
    # person at the machine types it (quality review).
    SETUP_TRIES_MAX = 50
    SETUP_LOCK_S = 900.0
    SETUP_LOG_WINDOW_S = 600.0
    setup_tries: Dict[str, Any] = {"n": 0, "logged": {}, "until": 0.0}

    def setup_locked() -> bool:
        if setup_tries["until"] and time.monotonic() >= setup_tries["until"]:
            setup_tries.update(n=0, until=0.0)
        return bool(setup_tries["until"])

    def setup_failed(ip: str) -> None:
        auth.limiter.failure(SETUP_CODE_USER, ip)
        setup_tries["n"] += 1
        now = time.monotonic()
        logged = setup_tries["logged"]
        if now - logged.get(ip, -SETUP_LOG_WINDOW_S - 1) > SETUP_LOG_WINDOW_S:
            if len(logged) > 1000:
                logged.clear()
            logged[ip] = now
            auth.audit(None, "setup_code_failed", detail=ip)
            eventlog.add("warning", "app", Msg("log.ev.setup_code_failed", ip=ip))
        if setup_tries["n"] >= SETUP_TRIES_MAX and not setup_tries["until"]:
            setup_tries["until"] = now + SETUP_LOCK_S
            auth.audit(None, "setup_code_paused", detail=str(SETUP_TRIES_MAX))
            eventlog.add("warning", "app", Msg("log.ev.setup_code_paused", n=SETUP_TRIES_MAX,
                                               minutes=int(SETUP_LOCK_S // 60)))

    @app.post("/login/first-admin", response_class=HTMLResponse)
    async def first_admin(request: Request) -> Response:
        """The first administrator, made in the browser with the setup code from the printfarm machine
        (docs/design/first-run-and-settings.md, 2a). Only while there is no active administrator."""
        form = await request.form()
        cookie_token = request.cookies.get(LOGIN_CSRF_COOKIE, "")
        lang = lang_of(request)
        ip = access.client_ip(request)
        username = str(form.get("username", "")).strip()[:64]
        password, password2 = str(form.get("password", "")), str(form.get("password2", ""))
        error, status = None, 200
        if not cookie_token or not csrf_ok(cookie_token, str(form.get("csrf", ""))):
            error, status = tr.t("login.err.expired", lang), 400
        elif auth.active_admins() > 0:
            error, status = tr.t("first_admin.err.exists", lang), 403
        elif auth.limiter.blocked(SETUP_CODE_USER, ip):
            error, status = tr.t("auth.err.locked", lang), 429
        elif password != password2:
            error, status = tr.t("first_admin.err.repeat", lang), 400
        else:
            # While new tries wait, the code is still checked: the right one goes through, and a wrong one is not
            # counted, so nobody on the network can keep the pause going (security final check, LOW).
            paused = setup_locked()
            claimed = setup_code.claim(data_root, str(form.get("code", ""))[:40])
            if claimed == setup_code.BUSY:
                error, status = tr.t("first_admin.err.busy", lang), 409
            elif claimed is None and paused:
                error, status = tr.t("first_admin.err.paused", lang, minutes=int(SETUP_LOCK_S // 60)), 429
            elif claimed is None:
                setup_failed(ip)
                error, status = tr.t("first_admin.err.code", lang), 401
            else:
                try:
                    user = auth.create_first_admin(username, password)
                except AuthError as exc:
                    setup_code.restore(claimed)
                    error = err_text(exc, lang)
                    status = 403 if exc.msg.key == "first_admin.err.exists" else 400
                else:
                    claimed.unlink(missing_ok=True)
                    auth.limiter.success(SETUP_CODE_USER, ip)
                    setup_tries["n"] = 0
                    auth.audit(user.username, "user_created", user.username, "admin (setup code)")
                    eventlog.add("info", "app", Msg("log.ev.first_admin", user=user.username, ip=ip))
                    session_token = auth.start_session(user)
                    resp = RedirectResponse("/", status_code=303)
                    resp.set_cookie(SESSION_COOKIE, session_token, httponly=True, samesite="strict",
                                    secure=cookie_secure, max_age=auth.session_ttl_s)
                    resp.delete_cookie(LOGIN_CSRF_COOKIE)
                    return resp
        token = secrets.token_urlsafe(24)
        resp = render(request, "login.html", None, status_code=status, login_csrf=token,
                      first_admin=first_admin_needed(), error=None, fa_error=error, fa_username=username,
                      code_lines=install_track.setup_code_lines(install_track.track()))
        resp.set_cookie(LOGIN_CSRF_COOKIE, token, httponly=True, samesite="strict", secure=cookie_secure, max_age=900)
        return resp

    @app.post("/login", response_class=HTMLResponse)
    async def login(request: Request) -> Response:
        form = await request.form()
        username, password = str(form.get("username", "")), str(form.get("password", ""))
        cookie_token = request.cookies.get(LOGIN_CSRF_COOKIE, "")
        token = secrets.token_urlsafe(24)
        lang = lang_of(request)
        ip = access.client_ip(request)
        error, status = None, 200
        if not cookie_token or not csrf_ok(cookie_token, str(form.get("csrf", ""))):
            error, status = tr.t("login.err.expired", lang), 400
        else:
            try:
                user = auth.authenticate(username, password, ip)
            except AuthError as exc:
                error = err_text(exc, lang)
                status = 429 if exc.msg.key == "auth.err.locked" else 401
                auth.audit(username[:64] or None, "login_failed", detail=ip)
                if access.is_remote(ip):
                    eventlog.add("warning", "app", Msg("log.ev.remote_login_failed", user=username[:64], ip=ip))
            else:
                session_token = auth.start_session(user)
                auth.audit(user.username, "login", detail=ip)
                if access.is_remote(ip):
                    eventlog.add("info", "app", Msg("log.ev.remote_login", user=user.username, ip=ip))
                resp = RedirectResponse("/", status_code=303)
                resp.set_cookie(SESSION_COOKIE, session_token, httponly=True, samesite="strict",
                                secure=cookie_secure, max_age=auth.session_ttl_s)
                resp.delete_cookie(LOGIN_CSRF_COOKIE)
                return resp
        resp = render(request, "login.html", None, status_code=status, login_csrf=token,
                      first_admin=first_admin_needed(), error=error, username=username,
                      code_lines=install_track.setup_code_lines(install_track.track()))
        resp.set_cookie(LOGIN_CSRF_COOKIE, token, httponly=True, samesite="strict", secure=cookie_secure, max_age=900)
        return resp

    @app.post("/logout")
    async def logout(request: Request) -> Response:
        s = require(request)
        await form_with_csrf(request, s)
        auth.end_session(request.cookies.get(SESSION_COOKIE))
        audit(request, s, "logout")
        resp = RedirectResponse("/login" if access.mode == "all" else "/", status_code=303)
        resp.delete_cookie(SESSION_COOKIE)
        return resp

    # --- statusvegg -------------------------------------------------------------
    WHY_SHORT = {"queue.st.printing": "tile.why.printing"}

    label_cache: Dict[str, Any] = {"key": None, "labels": {}}

    def farm_labels() -> Dict[str, str]:
        """The model labels for the models in the farm now, so two that would share one are told apart."""
        key = tuple(sorted({v["model"] or "" for v in manager.views()}))
        if key != label_cache["key"]:
            label_cache.update(key=key, labels=model_labels(key))
        return label_cache["labels"]

    last_thumbs: Dict[str, Any] = {}  # printer → (job name, image address) of the newest job with an image

    def job_name_of(view: Dict[str, Any]) -> Optional[str]:
        f = view["fields"].get("job_name") or {}
        return str(f["value"]) if f.get("known") and f.get("value") else None

    def tile_for(view: Dict[str, Any], lang: str) -> Dict[str, Any]:
        pid = view["id"]
        uncertain = False
        thumb = None
        active = None
        if jobs is not None:
            active = jobs.active_start(pid)
            uncertain = bool(active and active["state"] == "START_UNCERTAIN")
            job_name = view["fields"]["job_name"]
            if job_name["known"] and job_name["value"]:
                thumb = jobs.thumbnail_url_for(pid, job_name["value"])
        if thumb is None:  # started outside the app: the image is fetched from the printer (K1)
            thumb = job_thumbs.url_for(view)
        rk = racks.get(view.get("rack_id"))
        t = build_tile(view, tr, lang, hms=hms, rack=rk.to_dict() if rk else None, start_uncertain=uncertain,
                       maintenance=maintenance.is_on(pid), hours=hours.get(pid), device=hms_device(pid))
        t["thumb"] = thumb
        t["model_short"] = farm_labels().get(view["model"] or "", t["model_short"])
        t["since_ts"] = eventlog.since(pid, t["state_code"])  # "Finished 14:02"
        t["last_print"] = eventlog.last_print(pid)  # "Last: <job> · finished 14:02" on an idle L tile (1.0.14)
        # 1.0.15: the idle L and XL tile shows the last job's picture. Only an image the app already has: the
        # archive's, or the one fetched while that job was on the printer (kept in memory, so gone after a restart).
        now_job = job_name_of(view)
        if thumb and now_job:
            last_thumbs[pid] = (now_job, thumb)
        t["last_thumb"] = None
        lp = t["last_print"]
        if lp and lp.get("job"):
            if thumb and now_job == lp["job"]:  # the same job is still on the printer: its picture is known already
                t["last_thumb"] = thumb
            elif jobs is not None:
                t["last_thumb"] = jobs.thumbnail_url_for(pid, lp["job"])
            seen = last_thumbs.get(pid)
            if t["last_thumb"] is None and seen and seen[0] == lp["job"]:
                t["last_thumb"] = seen[1]
        t["camera"] = camera.available(pid)
        t["queue_text"] = None
        t["hold_text"] = None
        t["hold_queue"] = None
        t["next_text"] = None
        t["job_id"] = active["id"] if jobs is not None and active else None
        if jobs is not None:
            q = jobs.queue_info(pid)
            if q:
                t["queue_text"] = queue_text(q, lang)
            nxt = jobs.requests.next_for(pid)
            t["next_request"] = None
            if nxt is not None:
                t["next_text"] = tr.t("tile.next", lang, file=nxt["file"])
                # Beta report #18: why the file is waiting, short on the card and in full in the detail panel.
                why = nxt["why"]
                t["next_request"] = nxt["request_id"]
                t["next_file"] = nxt["file"]
                t["next_any"] = nxt["kind"] != "printer"
                t["next_why"] = tr.text(why, lang) if why is not None else None
                short = WHY_SHORT.get(why.key, "tile.why.other") if why is not None else None
                t["next_why_short"] = tr.t(short, lang, **(why.params or {})) if short else None
            hold = jobs.requests.hold_for(pid)
            if hold is not None:
                t["hold_queue"] = True  # the background queue holds the printer: Release or Force start in Attention
                # Short reason for the action line, the whole message in the detail panel.
                short = "attn.wait_signal" if hold.key == "queue.st.wait_signal" else "attn.queue_hold"
                t["attention"] = True
                t["attention_text"] = t["attention_text"] + [tr.t(short, lang)]
                t["attention_keys"] = t.get("attention_keys", []) + [short]
                t["hold_text"] = tr.text(hold, lang)
            t["project"] = project_tile(pid, lang)
        t["door_text"] = None
        t["door_undo"] = False
        if jobs is not None:
            dc = jobs.door.cleared(pid)  # docs/features/door-ready.md
            if dc is not None and t["state_code"] in ("FINISHED", "FAILED", "STOPPED"):
                t["door_text"] = tr.t("tile.door_cleared", lang, time=dc.get("closed", ""))
                t["door_undo"] = jobs.door.undo_open(pid)
        add_actions(t, pid, lang)
        return t

    def project_tile(pid: str, lang: str) -> Optional[Dict[str, Any]]:
        """Projects on the tile (docs/features/projects.md): the badge, the clear buttons, Ready for projects,
        Try again, and why a ready printer did not pull a plate."""
        if not jobs.projects.enabled():
            return None
        pt = jobs.projects.tiles.get(pid)
        if not pt:
            return None
        out = {k: v for k, v in pt.items() if k not in ("why", "stop")}
        b = pt.get("badge")
        if b:
            out["badge_text"] = (tr.t("project.badge", lang, project=b["project"], good=b["good"], target=b["target"])
                                 if b.get("project") else tr.t("project.badge_pool", lang))
        if pt.get("why") is not None:
            out["why"] = tr.text(pt["why"], lang)
        if pt.get("uncertain") and pt.get("clear"):  # finished, but maybe another print (review L6, 2026-12-09)
            out["stop_text"] = tr.t("project.tile.finish_unseen", lang, part=pt["clear"]["part"])
        if pt.get("stop_unseen"):  # the stopped print's end was not seen (review L4, 2026-12-09)
            out["stop_text"] = tr.t("project.tile.end_unseen", lang)
        if pt.get("stop") is not None:  # the printer stopped the print (operator 2026-12-09)
            out["stop_text"] = tr.t("project.tile.stopped", lang, reason=tr.text(pt["stop"], lang))
        return out

    def waiting_job(pid: str) -> Optional[int]:
        if jobs is None:
            return None
        r = db.one("SELECT id FROM jobs WHERE printer_id = ? AND state = 'UPLOADED' AND outcome IS NULL "
                   "AND queued_at IS NULL ORDER BY id DESC LIMIT 1", (pid,))
        return r["id"] if r else None

    def files_supported(pid: str) -> bool:
        a = manager.adapters.get(pid)
        return bool(a is not None and a.capabilities().extra.get("files"))

    def add_actions(t: Dict[str, Any], pid: str, lang: str) -> None:
        """Control (docs/features/tiles-and-control.md): what the panel can do, and at most one safe action on the card."""
        avail = control.available(pid)
        pend = control.pending_text(pid)
        t["control"] = avail
        t["control_confirm"] = {a: control.needs_confirm(pid, a) for a in avail}
        t["control_pending"] = tr.text(pend, lang) if pend else None
        t["tuning"] = control.tuning_available(pid)  # K9: light and speed in the panel
        t["files"] = bool(t.get("conn") == "CONNECTED" and files_supported(pid))  # K11
        t["app_job"] = bool(avail and control.is_app_job(pid))
        t["start_job"] = waiting_job(pid) if t["cls"] == "idle" and not t["read_only"] else None
        paused_error = t["state_code"] == "PAUSED" and bool(t["errors"])
        card = None
        if pend:
            card = None
        elif t.get("door_undo") and not t["read_only"]:
            card = "door_undo"  # 30 s after the door cleared the plate (docs/features/door-ready.md)
        elif "pause" in avail:
            card = "pause"
        elif "resume" in avail and not paused_error:
            card = "resume"
        elif paused_error or t.get("hold_queue") or t["cls"] == "error":
            card = "show_cause"
        elif t["start_job"]:
            card = "start"
        elif jobs is not None and t["cls"] == "idle" and not t["read_only"] and not t["maintenance"] \
                and not t.get("next_text"):
            card = "print"  # K13: an idle printer with nothing waiting. "Print" opens the archive for this printer
        pj = t.get("project") or {}
        if not pend and not t["read_only"] and pj:
            # Projects: clearing the plate comes before everything but Pause and Resume on a running print.
            if pj.get("clear") and card not in ("pause", "resume"):
                card = "plate"
            elif pj.get("can_ready") and card in (None, "print"):
                card = "projects_ready"
            elif pj.get("blocked") and card in (None, "print"):
                card = "try_again"
        t["card_action"] = card

    def queue_text(q: Dict[str, Any], lang: str) -> str:
        """"Waiting to start (2 of 7) · in about 4 min" or with the reason when the time is unknown."""
        head = tr.t("sched.queued", lang, pos=q.get("position", "?"), total=q.get("total", "?"))
        eta = q.get("eta_s")
        if eta is not None and eta > 0:
            return head + " · " + tr.t("sched.eta", lang, min=max(1, round(eta / 60)))
        if q.get("reason") is not None:
            return head + " · " + tr.text(q["reason"], lang)
        return head

    def snapshot(lang: str) -> Dict[str, Any]:
        return {"racks": [r.to_dict() for r in racks.list()],
                "rows": [w.to_dict() for w in racks.rows()] if racks.rows_on() else [],
                "colour": racks.colour_mode(),
                "tiles": [tile_for(v, lang) for v in manager.views()], "now": time.time(), "health": manager.health(),
                "build": APP_VERSION}

    def i18n_bundle(lang: str) -> Dict[str, str]:
        return tr.bundle(lang, JS_I18N_PREFIXES)

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request) -> Response:
        s = require(request)
        if firstrun_web.should_open(db, s.user, printer_total()):
            return RedirectResponse("/setup", status_code=303)  # a new farm: the setup, once
        lang = lang_of(request)
        can_admin = s.user.has_role("admin")
        start = firstrun_web.checklist(db, manager.configs, jobs is not None) if can_admin else None
        return render(request, "index.html", s, bundle=i18n_bundle(lang), getting_started=start,
                      can_operate=s.user.has_role("operator"), can_admin=can_admin)

    @app.get("/api/wall")
    async def api_wall(request: Request) -> JSONResponse:
        require(request)
        return JSONResponse(snapshot(lang_of(request)))

    @app.get("/api/printers")
    async def api_printers(request: Request) -> JSONResponse:
        require(request)
        lang = lang_of(request)
        return JSONResponse([{**tile_for(v, lang), "fields": v["fields"], "connection": v["connection"],
                              "freshness": v["freshness"], "session": v["session"]} for v in manager.views()])

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        """For Docker and systemd: 503 when the monitoring of the printers has stalled (watchdog, step 5b).
                ``starting`` is the number of printers where the app is busy with a transfer or start. The installation from
                USB stick (packaging/usb) waits until it is 0, so an update never interrupts a start.
        """
        h = manager.health()
        return JSONResponse({"status": "ok" if h["ok"] else "stalled", "starting": len(update_blockers())},
                            status_code=200 if h["ok"] else 503)

    @app.get("/events")
    async def events(request: Request) -> StreamingResponse:
        s = require(request)
        lang = lang_of(request)
        sub = manager.subscribe_latest()

        def still_allowed() -> bool:
            """A stream opened with a login ends when that session is taken back: the user was deleted, disabled,
            given a lower role or a new password, or logged out. Not when it only ran out (12 h after login): a
            wall screen keeps running until its next reconnect. A device without login (login off) has no session.
            """
            return not s.token_hash or not auth.revoked(s)

        async def stream() -> AsyncIterator[str]:
            seen_layout = layout["version"]
            last_tick = checked = time.monotonic()
            try:
                yield "retry: 3000\n\n"
                snap = snapshot(lang)
                sigs = {t["id"]: signature(t) for t in snap["tiles"]}
                yield sse("snapshot", snap)
                while True:
                    if await request.is_disconnected():
                        break
                    if time.monotonic() - checked >= RECHECK_S:
                        checked = time.monotonic()
                        if not still_allowed():
                            yield sse("ended", {})  # the page reloads and meets the login
                            break
                    try:
                        await asyncio.wait_for(sub.event.wait(), timeout=min(RECHECK_S, KEEPALIVE_S))
                    except asyncio.TimeoutError:
                        if time.monotonic() - last_tick >= KEEPALIVE_S:
                            last_tick = time.monotonic()
                            yield sse("tick", {"now": time.time(), "health": manager.health(), "build": APP_VERSION})
                        continue
                    await asyncio.sleep(coalesce_s)  # merge updates within the window
                    items = sub.take()
                    if layout["version"] != seen_layout or any(i.get("layout") for i in items):
                        seen_layout = layout["version"]
                        snap = snapshot(lang)
                        sigs = {t["id"]: signature(t) for t in snap["tiles"]}
                        yield sse("snapshot", snap)
                        continue
                    changed, removed = [], []
                    for v in items:
                        if v.get("removed"):
                            removed.append(v["id"])
                            sigs.pop(v["id"], None)
                            continue
                        if v["id"] not in manager.configs:
                            continue
                        tl = tile_for(v, lang)
                        sg = signature(tl)
                        if sigs.get(tl["id"]) != sg:
                            sigs[tl["id"]] = sg
                            changed.append(tl)
                    if changed or removed:
                        yield sse("update", {"tiles": changed, "removed": removed, "now": time.time(),
                                             "health": manager.health()})
            finally:
                manager.unsubscribe_latest(sub)

        return StreamingResponse(
            stream(), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def hms_device(pid: Optional[str]) -> Optional[str]:
        """The model key for Bambu's error texts (the first three characters of the serial number)."""
        cfg = manager.configs.get(pid or "")
        return device_of(cfg.serial) if cfg is not None and cfg.vendor == "bambu" else None

    def reason_error_text(lang: str, code: str = "", pid: Optional[str] = None, message: str = "",
                          **_: Any) -> Optional[str]:
        """The printer's reason for a stop: the error code's text, otherwise the printer's own message, without
        the last full stop (docs/design/start-failure-reason.md). None falls back to "error {code}".
        """
        text = hms.text(code, lang, tr, device=hms_device(pid)) if hms is not None and code else None
        text = text or message
        return " ".join(text.split()).rstrip(".") if text else None

    tr.dynamic["reason.error"] = reason_error_text

    # --- feedback (roadmap: before the user beta, item 3) ---------------------------------
    def printer_summary(pid: str) -> Optional[Dict[str, Any]]:
        """The printer's state as the page showed it. Never the address, serial number or access code."""
        if pid not in manager.configs:
            return None
        t = tile_for(manager.view(pid), "en")
        return {"name": t["name"], "model": t["model"], "vendor": t["vendor"], "state": t["state_code"],
                "class": t["cls"], "connection": t["conn"], "fresh": t["fresh"], "progress": t["progress_value"],
                "attention": t["attention_text"], "errors": [{"code": e["code"], "text": e["text"]} for e in t["errors"]],
                "read_only": t["read_only"], "simulated": t["simulated"]}

    def who_of(request: Request, s: Session) -> str:
        """Who a report is from: the user name, or the device when login is off."""
        ident = getattr(request.state, "ident", None)
        return s.user.username if not (ident and ident.anonymous) else f"device:{ident.device}" if ident else s.user.username

    def since_of(request: Request, s: Session) -> Optional[str]:
        """From when a logged-in user's own records count (see AuthService.created_at); None for a device."""
        ident = getattr(request.state, "ident", None)
        return None if ident and ident.anonymous else auth.created_at(s.user.username)

    @app.post("/api/feedback")
    async def feedback_send(request: Request) -> JSONResponse:
        s = require(request)
        if not csrf_ok(s.csrf, request.headers.get("x-csrf-token")):
            raise Forbidden()
        if not feedback.enabled():
            return JSONResponse({"detail": "Feedback is turned off"}, status_code=404)
        form = await request.form()
        try:
            ids = json.loads(str(form.get("printers") or "[]"))
            client = json.loads(str(form.get("client") or "{}"))
        except ValueError:
            ids, client = [], {}
        ids = [str(i) for i in ids[:50]] if isinstance(ids, list) else []
        printers = [p for p in (printer_summary(i) for i in dict.fromkeys(ids)) if p]
        recent = await asyncio.to_thread(eventlog.query, level="warning", limit=20)
        errors = [{"at": r["at"], "level": r["level"], "source": r["source"],
                   "printer": (manager.configs[r["printer_id"]].name if r["printer_id"] in manager.configs else None),
                   "text": tr.text(r["detail"], "en") if r["detail"] else ""}
                  for r in recent]
        shot = form.get("screenshot")
        data = await shot.read() if isinstance(shot, UploadFile) else None
        text = str(form.get("text") or "")
        if not text.strip():
            return JSONResponse({"ok": False, "message": tr.t("feedback.err.empty", lang_of(request))}, status_code=400)
        who = who_of(request, s)
        fid = feedback.add(kind=str(form.get("kind") or "other"), text=text, page=str(form.get("page") or "")[:300],
                           app_version=APP_VERSION, client=clean_client(client), printers=printers, app_errors=errors,
                           created_by=who, screenshot=data)
        audit(request, s, "feedback_sent", str(fid))
        return JSONResponse({"ok": True, "message": tr.t("feedback.sent", lang_of(request), id=fid)})

    @app.get("/feedback", response_class=HTMLResponse)
    async def feedback_page(request: Request) -> HTMLResponse:
        s = require(request, "operator")
        status = request.query_params.get("status", "new")
        status = status if status in ("new", "done", "all") else "new"
        return render(request, "feedback.html", s, items=feedback.list("" if status == "all" else status),
                      counts=feedback.counts(), status=status, keep_days=feedback.keep_days(),
                      issues_url=ISSUES_URL)

    @app.get("/feedback/mine", response_class=HTMLResponse)
    async def feedback_mine(request: Request) -> HTMLResponse:
        """Own feedback with acknowledgement, and export for those who are not online."""
        s = require(request)
        from datetime import datetime, timedelta
        keep = feedback.keep_days()
        items = feedback.mine(who_of(request, s), since_of(request, s))
        for f in items:
            f["delete_on"] = ((datetime.fromisoformat(f["exported_at"]) + timedelta(days=keep)).date().isoformat()
                              if f.get("exported_at") and f.get("status") == "done" else None)
        return render(request, "feedback_mine.html", s, items=items, keep_days=keep)

    @app.post("/feedback/mine/export")
    async def feedback_mine_export(request: Request) -> Response:
        s = require(request)
        await form_with_csrf(request, s)
        items = feedback.mine(who_of(request, s), since_of(request, s))
        if not items:
            return set_flash(RedirectResponse("/feedback/mine", status_code=303), Msg("flash.feedback_nothing"))
        data = feedback.export_zip([f["id"] for f in items], APP_VERSION, receipt="self")
        audit(request, s, "feedback_exported_own", str(len(items)))
        name = "printfarm-mine-tilbakemeldinger-" + time.strftime("%Y%m%d-%H%M") + ".zip"
        return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.post("/feedback/enabled")
    async def feedback_enabled(request: Request) -> Response:
        """The Feedback button on or off for this installation. Administrators only."""
        s = require(request, "admin")
        data = await form_with_csrf(request, s)
        on = data.get("on") == "1"
        feedback.set_enabled(on, s.user.username)
        audit(request, s, "feedback_enabled", None, "on" if on else "off")
        return set_flash(RedirectResponse("/feedback", status_code=303), Msg("flash.saved"))

    # --- the notice at the first start-up (version 1.0): fire hazard, and what the app is not --------------
    @app.post("/feedback/keep")
    async def feedback_keep(request: Request) -> Response:
        s = require(request, "admin")
        data = await form_with_csrf(request, s)
        try:
            days = int(str(data.get("days", "")).strip())
        except ValueError:
            days = feedback.keep_days()
        feedback.set_keep_days(days, s.user.username)
        audit(request, s, "feedback_keep_days", None, str(feedback.keep_days()))
        return set_flash(RedirectResponse("/feedback", status_code=303), Msg("flash.feedback_keep", n=feedback.keep_days()))

    @app.get("/feedback/{fid}/screenshot.png")
    async def feedback_shot(request: Request, fid: int) -> Response:
        require(request, "operator")
        p = feedback.screenshot_path(fid)
        if p is None:
            return Response(status_code=404)
        kind = "image/jpeg" if p.suffix == ".jpg" else "image/png"
        return Response(p.read_bytes(), media_type=kind, headers={"Cache-Control": "private, max-age=3600"})

    @app.post("/feedback/{fid}/done")
    async def feedback_done(request: Request, fid: int) -> Response:
        s = require(request, "operator")
        form = await form_with_csrf(request, s)
        done = form.get("done", "1") == "1"
        feedback.mark_done(fid, s.user.username, done)
        audit(request, s, "feedback_done" if done else "feedback_reopened", str(fid))
        return set_flash(RedirectResponse(f"/feedback?status={form.get('back') or 'new'}", status_code=303),
                         Msg("flash.feedback_done" if done else "flash.feedback_reopened"))

    @app.post("/feedback/export")
    async def feedback_export(request: Request) -> Response:
        s = require(request, "operator")
        form = await form_with_csrf(request, s)
        scope = form.get("scope", "new")
        items = feedback.list("" if scope == "all" else "new")
        if not items:
            return set_flash(RedirectResponse("/feedback", status_code=303), Msg("flash.feedback_nothing"))
        data = feedback.export_zip([f["id"] for f in items], APP_VERSION)
        audit(request, s, "feedback_exported", str(len(items)))
        name = "printfarm-feedback-" + time.strftime("%Y%m%d-%H%M") + ".zip"
        return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})

    # --- backup and restore (app/backup.py) -------------------------------------
    def require_backups() -> Backups:
        if backups is None:
            raise Forbidden()
        return backups

    def backup_page(request: Request, s: Session, *, error: Optional[str] = None, check: Optional[Dict[str, Any]] = None,
                    token: str = "", staged: Optional[str] = None, status_code: int = 200,
                    extra: Optional[Dict[str, Any]] = None) -> HTMLResponse:
        b = require_backups()
        here = datetime.now().astimezone()  # "older than" and "made before" count in the machine's time (review N1)
        return render(request, "admin_backup.html", s, items=b.list(), error=error, check=check, token=token,
                      machine_time=here.strftime("%Y-%m-%d %H:%M"), machine_zone=here.strftime("%Z (UTC%z)"),
                      staged=staged, supervised=os.environ.get("PRINTFARM_SUPERVISED") == "1", status_code=status_code,
                      upgrade_copies=upgrade.copies(b.data_dir), **(extra or {}))

    def backup_cutoff(form: Any) -> Optional[datetime]:
        """"Older than N days" or "made before a date" (Settings › Backup); None when neither, or both, is given."""
        from datetime import timedelta
        days, before = str(form.get("days") or "").strip(), str(form.get("before") or "").strip()
        if bool(days) == bool(before):
            return None
        try:
            if days:
                n = int(days)
                return datetime.now() - timedelta(days=n) if 1 <= n <= 36500 else None
            return datetime.strptime(before, "%Y-%m-%d")
        except ValueError:
            return None

    def mb(n: int, lang: str) -> str:
        return dec_text(f"{n / 1048576:.1f}", lang)

    @app.get("/admin/backup", response_class=HTMLResponse)
    async def admin_backup(request: Request) -> HTMLResponse:
        """``?delete=<name>`` asks before deleting one copy; ``?days=`` or ``?before=`` shows which older copies would
        go. Both only show: nothing is deleted without the POST that follows (operator 2026-12-09)."""
        s = require(request, "admin")
        b = require_backups()
        q = request.query_params
        if q.get("delete"):
            item = next((i for i in b.list() if i["name"] == q["delete"]), None)
            if item is None:
                return backup_page(request, s, error=tr.t("backup.err.gone", lang_of(request)), status_code=404)
            return backup_page(request, s, extra={"ask_delete": item})
        if "days" in q or "before" in q:
            cutoff = backup_cutoff(q)
            if cutoff is None:
                return backup_page(request, s, error=tr.t("backup.err.cutoff", lang_of(request)), status_code=400)
            return backup_page(request, s, extra={"prune": b.older_than(cutoff), "prune_days": q.get("days", ""),
                                                  "prune_before": q.get("before", "")})
        return backup_page(request, s)

    @app.post("/admin/backup/delete")
    async def admin_backup_delete(request: Request) -> Response:
        """Delete one copy, after the page has said what it is (newest, with a key). Administrators only."""
        s = require(request, "admin")
        b = require_backups()
        form = await form_with_csrf(request, s)
        name = form.get("name", "")
        item = next((i for i in b.list() if i["name"] == name), None)
        if item is None:
            return backup_page(request, s, error=tr.t("backup.err.gone", lang_of(request)), status_code=404)
        freed = await asyncio.to_thread(b.delete, name)
        audit(request, s, "backup_deleted", name, ",".join([str(freed)] + (["newest"] if item["newest"] else [])
                                                          + (["key"] if item.get("key") else [])))
        return set_flash(RedirectResponse("/admin/backup", status_code=303),
                         Msg("flash.backup_deleted", name=name, size=mb(freed, lang_of(request))))

    @app.post("/admin/backup/delete-old")
    async def admin_backup_delete_old(request: Request) -> Response:
        """Delete the copies older than an age or a date. The newest copy always stays; copies with a key only when
        ticked. The selection is made again here, from the same rule the preview showed."""
        s = require(request, "admin")
        b = require_backups()
        form = await form_with_csrf(request, s)
        # The cutoff and the copies the preview showed (quality review L1): a copy that grew old, or a newest copy
        # that stopped being the newest, between the preview and this press is not deleted unseen.
        try:
            cutoff = datetime.fromisoformat(form.get("cutoff", ""))
        except ValueError:
            cutoff = None
        shown = set((await request.form()).getlist("shown"))
        if cutoff is None or not shown:
            return backup_page(request, s, error=tr.t("backup.err.cutoff", lang_of(request)), status_code=400)
        plan = b.older_than(cutoff, with_key=form.get("with_key") == "1")
        freed, gone = 0, []
        for i in [x for x in plan["delete"] if x["name"] in shown]:
            try:
                freed += await asyncio.to_thread(b.delete, i["name"])
                gone.append(i["name"])
            except (BackupError, OSError):
                pass  # removed meanwhile (the nightly clean-up)
        audit(request, s, "backups_deleted", cutoff.strftime("%Y-%m-%d %H:%M"),
              f"{len(gone)} copies, {freed} bytes" + (", with key" if form.get("with_key") == "1" else ""))
        return set_flash(RedirectResponse("/admin/backup", status_code=303),
                         Msg("flash.backups_deleted", n=len(gone), size=mb(freed, lang_of(request))))

    @app.post("/admin/backup/create")
    async def admin_backup_create(request: Request) -> Response:
        s = require(request, "admin")
        b = require_backups()
        form = await form_with_csrf(request, s)
        sections = ["settings"] + [x for x in ("history", "files") if form.get(x) == "1"]
        p1, p2 = form.get("passphrase", ""), form.get("passphrase2", "")
        if p1 != p2:
            return backup_page(request, s, error=tr.t("backup.err.mismatch", lang_of(request)), status_code=400)
        if p1 and len(p1) < 10:
            return backup_page(request, s, error=tr.t("backup.err.short", lang_of(request)), status_code=400)
        path = await asyncio.to_thread(b.create, sections, passphrase=p1 or None, kind="manual", live_db=db)
        audit(request, s, "backup_created", path.name, ",".join(sections) + (",key" if p1 else ""))
        return set_flash(RedirectResponse("/admin/backup", status_code=303), Msg("flash.backup_created", name=path.name))

    @app.get("/admin/backup/download/{name}")
    async def admin_backup_download(request: Request, name: str) -> Response:
        s = require(request, "admin")
        p = require_backups().path(name)
        if p is None:
            return Response(status_code=404)
        audit(request, s, "backup_downloaded", name)
        return FileResponse(p, media_type="application/zip", filename=name)

    @app.post("/admin/backup/check", response_class=HTMLResponse)
    async def admin_backup_check(request: Request) -> HTMLResponse:
        s = require(request, "admin")
        b = require_backups()
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise Forbidden()
        up = form.get("file")
        if not isinstance(up, UploadFile):
            return backup_page(request, s, error=tr.t("backup.err.not_zip", lang_of(request)), status_code=400)
        token = secrets.token_hex(8)
        b.folder.mkdir(parents=True, exist_ok=True)
        dest = b.folder / f"incoming-{token}.upload"
        with open(dest, "wb") as out:
            while chunk := await up.read(1 << 20):
                out.write(chunk)
        try:
            info = await asyncio.to_thread(b.inspect, dest, str(form.get("passphrase") or "") or None)
        except BackupError as exc:
            dest.unlink(missing_ok=True)
            return backup_page(request, s, error=tr.t(str(exc), lang_of(request)), status_code=400)
        info.pop("_key", None)
        audit(request, s, "backup_checked", info.get("created_at"))
        return backup_page(request, s, check=info, token=token)

    @app.post("/admin/backup/restore", response_class=HTMLResponse)
    async def admin_backup_restore(request: Request) -> HTMLResponse:
        s = require(request, "admin")
        b = require_backups()
        form = await form_with_csrf(request, s)
        token = form.get("token", "")
        src = b.folder / f"incoming-{token}.upload"
        if not token.isalnum() or not src.is_file():
            return backup_page(request, s, error=tr.t("backup.err.expired", lang_of(request)), status_code=400)
        try:
            safety = await asyncio.to_thread(b.stage, src, form.get("passphrase") or None, live_db=db)
        except BackupError as exc:
            return backup_page(request, s, error=tr.t(str(exc), lang_of(request)), status_code=400)
        src.unlink(missing_ok=True)
        audit(request, s, "backup_restore_staged", safety.name)
        if os.environ.get("PRINTFARM_SUPERVISED") == "1":
            # Under Docker (restart: unless-stopped) the app is started again, and the swap is made before the
            # database is opened.
            asyncio.get_event_loop().call_later(1.5, os._exit, 0)
        return backup_page(request, s, staged=safety.name)

    # --- export and import of the setup (step 6, app/setup_io.py) --------------------------------
    def setup_err(request: Request, s: Session, key: str, status_code: int = 400) -> HTMLResponse:
        return backup_page(request, s, error=tr.t(key, lang_of(request)), status_code=status_code)

    @app.post("/admin/setup/export")
    async def admin_setup_export(request: Request) -> Response:
        s = require(request, "admin")
        if repo is None:
            raise Forbidden()
        form = await form_with_csrf(request, s)
        p1, p2 = form.get("passphrase", ""), form.get("passphrase2", "")
        if p1 != p2:
            return setup_err(request, s, "backup.err.mismatch")
        try:
            data = setup_io.export(db, repo.box, passphrase=p1 or None, app_version=APP_VERSION)
        except setup_io.SetupError as exc:
            return setup_err(request, s, exc.key)
        audit(request, s, "setup_exported", None, f"{len(data['printers'])} printers" + (", secrets" if p1 else ""))
        name = "printfarm-oppsett-" + datetime.now().strftime("%Y%m%d-%H%M") + ".json"
        return Response(json.dumps(data, ensure_ascii=False, indent=1), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})

    @app.post("/admin/setup/check", response_class=HTMLResponse)
    async def admin_setup_check(request: Request) -> HTMLResponse:
        s = require(request, "admin")
        b = require_backups()
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise Forbidden()
        up = form.get("file")
        if not isinstance(up, UploadFile):
            return setup_err(request, s, "setup.err.not_json")
        raw = await up.read()
        try:
            data = setup_io.parse(raw)
        except setup_io.SetupError as exc:
            return setup_err(request, s, exc.key)
        phrase = str(form.get("passphrase") or "") or None
        info = setup_io.preview(db, data, phrase)
        if info["secrets"] == "wrong":
            return setup_err(request, s, "setup.err.phrase_wrong")
        token = secrets.token_hex(8)
        b.folder.mkdir(parents=True, exist_ok=True)
        (b.folder / f"incoming-setup-{token}.upload").write_bytes(raw)
        audit(request, s, "setup_checked", None, data.get("exported_at"))
        return backup_page(request, s, extra={"setup_check": info, "setup_token": token})

    @app.post("/admin/setup/import", response_class=HTMLResponse)
    async def admin_setup_import(request: Request) -> Response:
        s = require(request, "admin")
        b = require_backups()
        if repo is None:
            raise Forbidden()
        form = await form_with_csrf(request, s)
        token = form.get("token", "")
        src = b.folder / f"incoming-setup-{token}.upload"
        if not token.isalnum() or not src.is_file():
            return setup_err(request, s, "backup.err.expired")
        try:
            data = setup_io.parse(src.read_bytes())
            # A copy first, so the import can be undone with a restore (operator 2026-11-25).
            safety = await asyncio.to_thread(b.create, ["settings", "history"], kind="preimport", live_db=db)
            result = setup_io.apply(db, repo.box, data, passphrase=form.get("passphrase") or None,
                                    user=s.user.username)
        except setup_io.SetupError as exc:
            return setup_err(request, s, exc.key)
        except BackupError as exc:
            return setup_err(request, s, str(exc))
        src.unlink(missing_ok=True)
        for pid in result["printer_ids"]:
            await apply_to_manager(pid)
        sync_placements()
        tr.reload_overrides()
        hms.reload()
        sync_remote_state()  # an import may change Remote access
        if jobs is not None:
            from app.domain.scheduler import load_rules
            jobs.scheduler.rules = load_rules(db)
        n = {k: len(v["new"]) + len(v["changed"]) for k, v in result["sections"].items()}
        audit(request, s, "setup_imported", safety.name, json.dumps(n))
        return set_flash(RedirectResponse("/admin/backup", status_code=303),
                         Msg("flash.setup_imported", printers=n["printers"], racks=n["racks"], settings=n["settings"],
                             users=n["users"], name=safety.name))

    # --- firmware (P6): overview, approved version and local files -----------------------------
    def firmware_page(request: Request, s: Session, error: Optional[str] = None, status_code: int = 200) -> HTMLResponse:
        approved = firmware.approved()
        files = firmware.files()
        models: Dict[str, Dict[str, Any]] = {}
        for v in manager.views():
            cfg = manager.configs[v["id"]]
            f = v["fields"].get("firmware") or {}
            cur = f.get("value") if f.get("known") else None
            last_seen = None
            if not cur:
                # Not connected now: the latest version the printer reported (printer_firmware), marked as
                # last seen.
                r = db.one("SELECT firmware, last_seen FROM printer_firmware WHERE printer_id = ? ORDER BY last_seen DESC LIMIT 1",
                           (cfg.id,))
                if r:
                    cur, last_seen = r["firmware"], r["last_seen"]
            appr = (approved.get(cfg.model) or {}).get("version")
            m = models.setdefault(cfg.model, {"model": cfg.model, "vendor": cfg.vendor, "printers": [],
                                              "latest": FW_LATEST.get(cfg.model), "approved": approved.get(cfg.model),
                                              "files": [x for x in files if x["model"] == cfg.model]})
            m["printers"].append({"id": cfg.id, "name": cfg.name, "current": cur, "status": fw_status(cur, appr),
                                  "read_only": cfg.read_only, "last_seen": last_seen})
        for m in models.values():
            m["printers"].sort(key=lambda p: p["name"].lower())
            for x in m["files"]:
                x["missing"] = not firmware.path(x).is_file()
        known_models = sorted(set(list(models) + list(FW_LATEST)))
        return render(request, "admin_firmware.html", s, models=sorted(models.values(), key=lambda m: m["model"]),
                      known_models=known_models, orphan_files=[x for x in files if x["model"] not in models],
                      error=error, status_code=status_code)

    @app.get("/firmware", response_class=HTMLResponse)
    async def firmware_get(request: Request) -> HTMLResponse:
        s = require(request, "operator")
        return firmware_page(request, s)

    @app.post("/firmware/upload")
    async def firmware_upload(request: Request) -> Response:
        s = require(request, "operator")
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise Forbidden()
        up = form.get("file")
        lang = lang_of(request)
        if not isinstance(up, UploadFile) or not up.filename:
            return firmware_page(request, s, error=tr.t("firmware.err.choose", lang), status_code=400)
        g = fw_guess(up.filename)
        model = str(form.get("model") or g["model"] or "").strip()
        version = str(form.get("version") or g["version"] or "").strip()
        if not model or not version:
            return firmware_page(request, s, error=tr.t("firmware.err.model_version", lang), status_code=400)
        firmware.folder.mkdir(parents=True, exist_ok=True)
        tmp = firmware.folder / f".upload-{secrets.token_hex(6)}"
        with open(tmp, "wb") as out:
            while chunk := await up.read(1 << 20):
                out.write(chunk)
        try:
            await asyncio.to_thread(firmware.add, tmp, up.filename, model, version, s.user.username)
        except ValueError as exc:
            tmp.unlink(missing_ok=True)
            return firmware_page(request, s, error=tr.t(str(exc), lang), status_code=400)
        return set_flash(RedirectResponse("/firmware", status_code=303), Msg("flash.firmware_uploaded", model=model, version=version))

    @app.get("/firmware/{fid}/download")
    async def firmware_download(request: Request, fid: int) -> Response:
        s = require(request, "operator")
        f = firmware.get(fid)
        if f is None or not firmware.path(f).is_file():
            return Response(status_code=404)
        audit(request, s, "firmware_downloaded", f["model"], f["version"])
        return FileResponse(firmware.path(f), filename=f["name"], media_type="application/octet-stream")

    @app.post("/firmware/{fid}/delete")
    async def firmware_delete(request: Request, fid: int) -> Response:
        s = require(request, "admin")
        await form_with_csrf(request, s)
        firmware.delete(fid, s.user.username)
        return set_flash(RedirectResponse("/firmware", status_code=303), Msg("flash.firmware_deleted"))

    @app.post("/firmware/approve")
    async def firmware_approve(request: Request) -> Response:
        s = require(request, "admin")
        form = await form_with_csrf(request, s)
        model = form.get("model", "")
        if not model:
            return firmware_page(request, s, status_code=400)
        firmware.approve(model, form.get("version", ""), s.user.username)
        return set_flash(RedirectResponse("/firmware", status_code=303),
                         Msg("flash.firmware_approved", model=model, version=form.get("version") or "–"))

    # --- attention: what needs a person, on its own page ------------------------------------
    def attention_sig(tiles: List[Dict[str, Any]]) -> str:
        """The same as attention.js computes: if the list changes, the page is reloaded."""
        return ";".join(sorted(t["id"] + ":" + "|".join(t["attention_text"]) for t in tiles if t["attention"]))

    @app.get("/attention", response_class=HTMLResponse)
    async def attention_page(request: Request) -> HTMLResponse:
        s = require(request)
        lang = lang_of(request)
        tiles = [t for t in (tile_for(v, lang) for v in manager.views()) if t["attention"]]
        tiles.sort(key=lambda t: t["name"].lower())
        groups: Dict[str, List[Dict[str, Any]]] = {}
        fold_keys: Dict[str, str] = {}  # each group's reason key (attn.*), the key its fold is remembered by
        for t in tiles:
            why = t["attention_text"][0] if t["attention_text"] else tr.t("count.attention", lang)
            groups.setdefault(why, []).append(t)
            keys = t.get("attention_keys") or []
            fold_keys.setdefault(why, keys[0] if keys else "count.attention")
        rk = {r.id: r.name for r in racks.list()}
        sig = attention_sig(tiles)
        plates, project_lines = [], []
        if jobs is not None and jobs.projects.enabled():
            plates = jobs.projects.waiting_to_be_cleared()  # Waiting to be cleared (docs/features/projects.md)
            # The printer types in a line ("P1S 0.4 mm") in the language's decimal sign, where the text is made for a person
            project_lines = [{"text": tr.text(Msg(m.key, **{k: (dec_text(v, lang) if k == "types" else v)
                                                             for k, v in m.params.items()}), lang), "href": href}
                             for m, href in jobs.projects.attention_items()]
        app_lines = []  # about the app itself, not a printer
        if remote_state["forced_off"] and access.mode == "off" and s.user.has_role("admin"):  # gone once someone logs in
            app_lines.append({"text": tr.t("attention.remote_forced_off", lang), "href": "/admin/remote"})
        return render(request, "attention.html", s, groups=list(groups.items()), fold_keys=fold_keys, total=len(tiles),  # the same number as the badge in the menu (design review L8)
                      rack_names=rk, sig=sig, can_operate=s.user.has_role("operator"),
                      cleared=request.query_params.get("cleared"), plates=plates, project_lines=project_lines,
                      app_lines=app_lines)

    # --- power relays (P4b, administrator only) ---------------------------------------------
    async def relay_rows() -> List[Dict[str, Any]]:
        out = []
        for r in power.list():
            row = {k: r[k] for k in ("id", "name", "kind", "host", "channel", "printer_id", "rack_id")}
            row["target"] = (manager.configs[r["printer_id"]].name if r["printer_id"] in manager.configs
                             else (racks.get(r["rack_id"]).name if r["rack_id"] and racks.get(r["rack_id"]) else "?"))
            try:
                row["status"] = await power.adapter(r).status(int(r["channel"]))
            except RelayError as exc:
                row["error"] = str(exc)
            out.append(row)
        return out

    async def power_page(request: Request, s: Session, error: Optional[str] = None, status_code: int = 200,
                         force_rid: Optional[int] = None) -> HTMLResponse:
        printers = sorted(((p, c.name) for p, c in manager.configs.items()), key=lambda x: x[1].lower())
        return render(request, "admin_power.html", s, relays=await relay_rows(), kinds=RELAY_KINDS, printers=printers,
                      rack_list=[r.to_dict() for r in racks.list()], error=error, status_code=status_code,
                      force_rid=force_rid)

    def printing_behind(rid: int) -> List[str]:
        """The printers behind the relay that are printing (or preparing or paused) now."""
        relay = power.get(rid) or {}
        out = []
        for pid, cfg in manager.configs.items():
            if pid != relay.get("printer_id") and not (relay.get("rack_id") and cfg.rack_id == relay.get("rack_id")):
                continue
            st = manager.snapshot(pid).get("state")
            if st.known and getattr(st.value, "value", st.value) in ("PREPARING", "PRINTING", "PAUSED"):
                out.append(cfg.name)
        return out

    @app.get("/admin/power", response_class=HTMLResponse)
    async def admin_power(request: Request) -> HTMLResponse:
        return await power_page(request, require(request, "admin"))

    @app.post("/admin/power")
    async def admin_power_add(request: Request) -> Response:
        s = require(request, "admin")
        f = await form_with_csrf(request, s)
        target = f.get("target", "")
        try:
            power.add(name=f.get("name", ""), kind=f.get("kind", ""), host=f.get("host", ""),
                      channel=int(f.get("channel") or 0),
                      printer_id=target[2:] if target.startswith("p:") else None,
                      rack_id=target[2:] if target.startswith("r:") else None,
                      password=f.get("password") or None, user=s.user.username)
        except ValueError as exc:
            return await power_page(request, s, error=tr.t(str(exc), lang_of(request)), status_code=400)
        return set_flash(RedirectResponse("/admin/power", status_code=303), Msg("flash.saved"))

    @app.post("/admin/power/{rid}/switch")
    async def admin_power_switch(request: Request, rid: int) -> Response:
        s = require(request, "admin")
        f = await form_with_csrf(request, s)
        on = f.get("on") == "1"
        busy = [] if on else printing_behind(rid)
        if busy and f.get("force") != "1":
            # A block on the server, not only the dialog in the browser (review 2026-11-25, finding 19): a
            # print in progress is not stopped by a mis-click. The second confirmation sends force=1.
            return await power_page(request, s, error=tr.t("power.err.printing", lang_of(request),
                                                           printers=", ".join(busy)),
                                    status_code=409, force_rid=rid)
        try:
            await power.switch(rid, on, s.user.username)
        except RelayError as exc:
            return await power_page(request, s, error=tr.t(str(exc), lang_of(request)), status_code=409)
        return set_flash(RedirectResponse("/admin/power", status_code=303), Msg("flash.relay_on" if on else "flash.relay_off"))

    @app.post("/admin/power/{rid}/delete")
    async def admin_power_delete(request: Request, rid: int) -> Response:
        s = require(request, "admin")
        await form_with_csrf(request, s)
        power.delete(rid, s.user.username)
        return set_flash(RedirectResponse("/admin/power", status_code=303), Msg("flash.relay_deleted"))

    # --- kamera (fase 5) ----------------------------------------------------------------------
    @app.get("/api/printers/{pid}/temps")
    async def printer_temps(request: Request, pid: str) -> JSONResponse:
        """K6: the temperatures of the last 30 minutes (nozzle, bed, chamber; null = unknown)."""
        require(request)
        if pid not in manager.configs:
            return JSONResponse({"error": "not found"}, status_code=404)
        return JSONResponse(temp_history.series(pid), headers={"Cache-Control": "no-store"})

    @app.get("/api/printers/{pid}/job-thumb.png")
    async def printer_job_thumb(request: Request, pid: str) -> Response:
        require(request)
        k = request.query_params.get("k", "")
        if pid not in manager.configs or not re.fullmatch(r"[0-9a-f]{24}", k):
            return Response(status_code=404)
        p = job_thumbs.path(k)
        if not p.exists():
            return Response(status_code=404)
        return FileResponse(p, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/api/printers/{pid}/camera")
    async def printer_camera(request: Request, pid: str) -> Response:
        """One still image. Cached for up to 10 s, so several views share one fetch."""
        require(request)
        if pid not in manager.configs:
            return JSONResponse({"detail": "not found"}, status_code=404)
        snap = await camera.snapshot(pid)
        at = time.strftime("%H:%M:%S", time.localtime(snap.at))
        if snap.error or snap.data is None:
            return JSONResponse({"error": snap.error, "text": tr.t(snap.error or "camera.err.unreachable",
                                                                  lang_of(request)), "at": at}, status_code=503)
        return Response(snap.data, media_type=snap.mime, headers={"X-Captured-At": at})

    # --- remote access -----------------------------------------------------------------------
    async def remote_page(request: Request, s: Session) -> HTMLResponse:
        rows = db.all("SELECT at, actor, action, detail FROM audit_log WHERE action IN ('login', 'login_failed') "
                      "ORDER BY id DESC LIMIT 1000")
        logins = [dict(r) for r in rows if r["detail"] and access.is_remote(r["detail"])][:50]
        ident = getattr(request.state, "ident", None)
        return render(request, "admin_remote.html", s, remote_on=remote_state["on"], mode=access.mode,
                      local_nets=[str(n) for n in access.nets], remote_nets=[str(n) for n in access.remote_nets],
                      trust_forwarded=access.trust_forwarded, logins=logins,
                      here_remote=bool(ident and ident.remote), here_ip=access.client_ip(request),
                      has_admin=auth.active_admins() > 0, mode_from_app=access.mode_from_app)

    @app.get("/admin/remote", response_class=HTMLResponse)
    async def admin_remote(request: Request) -> HTMLResponse:
        return await remote_page(request, require(request, "admin"))

    @app.post("/admin/remote")
    async def admin_remote_set(request: Request) -> Response:
        s = require(request, "admin")
        f = await form_with_csrf(request, s)
        on = f.get("on") == "1"
        if on and access.mode == "off":  # never with "nobody logs in" (see remote_state above)
            return set_flash(RedirectResponse("/admin/remote", status_code=303), Msg("flash.remote_login_off"))
        set_remote_access(db, on, s.user.username)
        set_forced_off(False)  # someone has handled it
        remote_state["on"] = on
        audit(request, s, "remote_access", None, "on" if on else "off")
        eventlog.add("warning" if not on else "info", "app",
                     Msg("log.ev.remote_on" if on else "log.ev.remote_off", user=s.user.username))
        return set_flash(RedirectResponse("/admin/remote", status_code=303), Msg("flash.saved"))

    LOGIN_MODE_NEXT = ("/admin/remote", "/setup?step=2")
    LOGIN_MODE_LIMIT = "\x00login-mode:"  # the limiter's name for password tries in this form

    @app.post("/admin/login-mode")
    async def admin_login_mode(request: Request) -> Response:
        """Who must log in, chosen in the app (docs/design/first-run-and-settings.md, 2a). A stricter choice needs an
        administrator who can log in afterwards; a less strict one needs the person's own password again."""
        s = require(request, "admin")
        f = await form_with_csrf(request, s)
        nxt = str(f.get("next", ""))
        nxt = nxt if nxt in LOGIN_MODE_NEXT else "/admin/remote"
        back = RedirectResponse(nxt, status_code=303)
        new = str(f.get("mode", ""))
        if new not in MODES:
            return set_flash(back, Msg("flash.loginmode_choose"))
        old = access.mode
        if new == old:
            return set_flash(back, Msg("flash.saved"))
        ident = getattr(request.state, "ident", None)
        if new == "off" and remote_state["on"]:  # never with access from outside (see remote_state above)
            return set_flash(back, Msg("flash.loginmode_remote_on"))
        if MODES.index(new) > MODES.index(old):
            if auth.active_admins() == 0:
                return set_flash(back, Msg("flash.loginmode_no_admin"))
        else:
            if ident is None or ident.anonymous:
                return set_flash(back, Msg("flash.loginmode_password"))
            # Its own counter, so wrong passwords here never lock the person's normal login (security review, nit).
            ip = access.client_ip(request)
            key = LOGIN_MODE_LIMIT + s.user.username
            if auth.limiter.blocked(key, ip):
                return set_flash(back, Msg("flash.loginmode_locked"))
            if not auth.verify_password(s.user.username, str(f.get("password", ""))):
                auth.limiter.failure(key, ip)
                return set_flash(back, Msg("flash.loginmode_password"))
            auth.limiter.success(key, ip)
        access.save_mode(new, s.user.username)
        if new != "off":
            set_forced_off(False)  # someone chose who logs in: the Attention entry has done its job
        audit(request, s, "login_mode", None, f"{old} -> {new}")
        eventlog.add("warning" if MODES.index(new) < MODES.index(old) else "info", "app",
                     Msg("log.ev.login_mode", user=s.user.username, old=old, new=new))
        return set_flash(back, Msg("flash.saved"))

    @app.post("/api/printers/{pid}/maintenance")
    async def printer_maintenance(request: Request, pid: str) -> JSONResponse:
        """"To maintenance" off or on (P1). The body: {"on": true|false}."""
        s = require(request, "operator")
        if not csrf_ok(s.csrf, request.headers.get("x-csrf-token")):
            raise Forbidden()
        if pid not in manager.configs:
            return JSONResponse({"detail": "not found"}, status_code=404)
        try:
            on = bool((await request.json()).get("on"))
        except (ValueError, AttributeError):
            return JSONResponse({"detail": "bad request"}, status_code=400)
        maintenance.set(pid, on, s.user.username)
        manager.refresh(pid)
        attn_cache["at"] = 0.0
        lang = lang_of(request)
        name = manager.configs[pid].name
        return JSONResponse({"ok": True, "message": tr.t("flash.maintenance_on" if on else "flash.maintenance_off", lang, name=name)})

    @app.post("/api/printers/{pid}/control")
    async def printer_control(request: Request, pid: str) -> JSONResponse:
        """Pause, resume or cancel. The body: {"action": "pause|resume|stop", "confirmed": bool}."""
        s = require(request, "operator")
        if not csrf_ok(s.csrf, request.headers.get("x-csrf-token")):
            raise Forbidden()
        lang = lang_of(request)
        try:
            body = await request.json()
        except ValueError:
            body = {}
        action = str((body or {}).get("action", ""))
        try:
            msg = await control.request(pid, action, s.user.username, confirmed=bool((body or {}).get("confirmed")))
        except ControlError as exc:
            if pid in manager.configs:
                manager.refresh(pid)
            return JSONResponse({"ok": False, "message": tr.text(exc.message, lang)}, status_code=409)
        manager.refresh(pid)
        attn_cache["at"] = 0.0
        return JSONResponse({"ok": True, "message": tr.text(msg, lang)})

    @app.post("/api/printers/{pid}/tuning")
    async def printer_tuning(request: Request, pid: str) -> JSONResponse:
        """K9: chamber light and speed. The body: {"kind": "light", "value": true} or {"kind": "speed", "value":
        3}.
        """
        s = require(request, "operator")
        if not csrf_ok(s.csrf, request.headers.get("x-csrf-token")):
            raise Forbidden()
        lang = lang_of(request)
        try:
            body = await request.json()
        except ValueError:
            body = {}
        body = body if isinstance(body, dict) else {}
        try:
            msg = await control.request_tuning(pid, str(body.get("kind", "")), body.get("value"), s.user.username)
        except ControlError as exc:
            if pid in manager.configs:
                manager.refresh(pid)
            return JSONResponse({"ok": False, "message": tr.text(exc.message, lang)}, status_code=409)
        manager.refresh(pid)
        return JSONResponse({"ok": True, "message": tr.text(msg, lang)})

    # --- K11: files on the printer -----------------------------------------------------------------
    @app.get("/api/printers/{pid}/files")
    async def printer_files(request: Request, pid: str) -> JSONResponse:
        """The file list on the printer. Read only, also for read-only printers."""
        require(request)
        lang = lang_of(request)
        if pid not in manager.configs or not files_supported(pid):
            return JSONResponse({"error": tr.t("printer_files.err.unsupported", lang)}, status_code=404)
        try:
            files = await asyncio.wait_for(manager.adapters[pid].list_files(), 30)
        except Exception as exc:  # noqa: BLE001  shown as text in the panel
            logging.getLogger(__name__).info("The file list from %s was not fetched (%s)", pid, type(exc).__name__)
            return JSONResponse({"error": tr.t("printer_files.err.read", lang)}, status_code=503)
        can_print = (jobs is not None and not manager.configs[pid].read_only)
        return JSONResponse({"files": files[:500], "more": max(0, len(files) - 500), "can_print": can_print},
                            headers={"Cache-Control": "no-store"})

    @app.post("/api/printers/{pid}/files/fetch")
    async def printer_file_fetch(request: Request, pid: str) -> JSONResponse:
        """"Print" on a file on the printer: fetch it to the archive in the background. The body: {"name",
        "display"}.
                The panel follows the progress and opens the file in the archive with the printer chosen when it has been fetched.
        """
        s = require(request, "operator")
        if not csrf_ok(s.csrf, request.headers.get("x-csrf-token")):
            raise Forbidden()
        lang = lang_of(request)
        if fetches is None:
            return JSONResponse({"ok": False, "message": tr.t("printer_files.err.unsupported", lang)}, status_code=409)
        try:
            body = await request.json()
        except ValueError:
            body = {}
        body = body if isinstance(body, dict) else {}
        try:
            f = fetches.start(pid, str(body.get("name", ""))[:300], str(body.get("display", "") or "")[:300],
                              s.user.username)
        except FetchError as exc:
            return JSONResponse({"ok": False, "message": tr.text(exc.msg, lang)}, status_code=409)
        return JSONResponse({"ok": True, "fetch": f.to_dict(lambda m: tr.text(m, lang))})

    @app.get("/api/printers/{pid}/files/fetch")
    async def printer_file_fetch_status(request: Request, pid: str) -> JSONResponse:
        """The latest fetch for the printer: progress, finished (with file id) or error."""
        require(request)
        lang = lang_of(request)
        f = fetches.for_printer(pid) if fetches is not None else None
        return JSONResponse({"fetch": f.to_dict(lambda m: tr.text(m, lang)) if f else None},
                            headers={"Cache-Control": "no-store"})

    # --- actions on selected printers (step 5b) -------------------------------------------
    BULK_ACTIONS = ("pause", "resume", "maintenance_on", "maintenance_off", "release", "accept", "reject")
    BULK_MAX = 2000

    def bulk_applies(pid: str, action: str) -> bool:
        """Does the action apply to this printer now? The others are skipped (no error)."""
        if action == "pause":
            return "pause" in control.available(pid)
        if action == "resume":  # resume after an error must be confirmed on each printer
            return "resume" in control.available(pid) and not control.needs_confirm(pid, "resume")
        if action == "maintenance_on":
            return not maintenance.is_on(pid)
        if action == "maintenance_off":
            return maintenance.is_on(pid)
        if action == "release":
            return jobs is not None and jobs.requests.hold_for(pid) is not None
        if action in ("accept", "reject"):  # a plate waits to be cleared (docs/features/projects.md)
            # Not on a printer that stopped during a print: it is cleared one by one, with a confirmation
            # (operator 2026-12-09); the message says how many were skipped for that.
            return jobs is not None and jobs.projects.enabled() and jobs.projects.waiting_plate(pid) is not None \
                and jobs.projects.halted(pid) is None
        return False

    @app.post("/api/printers/bulk")
    async def printers_bulk(request: Request) -> JSONResponse:
        """One action on many printers. The body: {"action": ..., "ids": [...]}. Answers with the number done,
                the number skipped because the action did not apply, and which failed with the reason.
        """
        s = require(request, "operator")
        if not csrf_ok(s.csrf, request.headers.get("x-csrf-token")):
            raise Forbidden()
        lang = lang_of(request)
        try:
            body = await request.json()
            action = str(body.get("action", ""))
            ids = [str(x) for x in body.get("ids", [])]
        except (ValueError, AttributeError, TypeError):
            return JSONResponse({"detail": "bad request"}, status_code=400)
        if action not in BULK_ACTIONS or not ids or len(ids) > BULK_MAX:
            return JSONResponse({"detail": "bad request"}, status_code=400)
        ids = [pid for pid in dict.fromkeys(ids) if pid in manager.configs]
        user = s.user.username
        todo = [pid for pid in ids if bulk_applies(pid, action)]
        failed: List[Dict[str, str]] = []
        cleared: List[str] = []  # plates cleared: Undo takes them all back
        done = 0
        gate = asyncio.Semaphore(8)  # pause and resume go to the printers: at most eight at a time

        async def one(pid: str) -> None:
            nonlocal done
            name = manager.configs[pid].name
            try:
                if action in ("pause", "resume"):
                    async with gate:
                        await control.request(pid, action, user, confirmed=action == "resume")
                elif action in ("maintenance_on", "maintenance_off"):
                    maintenance.set(pid, action == "maintenance_on", user)
                elif action == "release":
                    jobs.requests.release(pid, user)
                elif action in ("accept", "reject"):
                    jobs.projects.clear(pid, "accepted" if action == "accept" else "rejected", user)
                    cleared.append(pid)
                done += 1
            except ControlError as exc:
                failed.append({"id": pid, "name": name, "reason": tr.text(exc.message, lang)})
            except ProjectError as exc:
                failed.append({"id": pid, "name": name, "reason": tr.text(exc.msg, lang)})
            except Exception:  # noqa: BLE001 – one printer must not stop the rest
                logging.getLogger(__name__).warning("Action %s failed for %s", action, pid, exc_info=True)
                failed.append({"id": pid, "name": name, "reason": tr.t("bulk.err.internal", lang)})
            finally:
                manager.refresh(pid)

        await asyncio.gather(*(one(pid) for pid in todo))
        attn_cache["at"] = 0.0
        audit(request, s, "bulk_" + action, None, f"{done} of {len(ids)} printers")
        skipped = len(ids) - len(todo)
        one = "_one" if done == 1 and action in ("accept", "reject") else ""
        parts = [tr.t("bulk.done." + action + one, lang, n=done)]
        # Printers that stopped during a print are named on their own, not counted twice (review N1).
        todo_set = set(todo)
        stopped = sum(1 for pid in ids if pid not in todo_set and action in ("accept", "reject") and jobs is not None
                      and pid in manager.configs and jobs.projects.enabled() and jobs.projects.halted(pid) is not None
                      and (jobs.projects.waiting_plate(pid) or jobs.projects.stopped_plate(pid)))
        if skipped - stopped:
            parts.append(tr.t("bulk.skipped", lang, n=skipped - stopped))
        if stopped:
            parts.append(tr.t("bulk.skipped_stopped", lang, n=stopped))
        if failed:
            parts.append(tr.t("bulk.failed", lang, list="; ".join(f["name"] + ": " + f["reason"] for f in failed[:5]))
                         + (" …" if len(failed) > 5 else ""))
        return JSONResponse({"ok": not failed, "done": done, "skipped": skipped, "failed": failed,
                             "message": " ".join(parts), "undo": cleared})

    @app.post("/attention/control")
    async def attention_control(request: Request) -> Response:
        s = require(request, "operator")
        form = await form_with_csrf(request, s)
        pid, action = str(form.get("printer_id", "")), str(form.get("action", ""))
        try:
            msg = await control.request(pid, action, s.user.username, confirmed=form.get("confirmed") == "1")
        except ControlError as exc:
            msg = exc.message
        if pid in manager.configs:
            manager.refresh(pid)
        attn_cache["at"] = 0.0
        return set_flash(RedirectResponse("/attention", status_code=303), msg) if msg.key.startswith("flash.") else \
            set_flash(RedirectResponse("/attention", status_code=303), Msg("flash.control_failed", reason=tr.text(msg, lang_of(request))))

    # --- administrasjon: skrivere ------------------------------------------
    def require_repo() -> PrinterRepo:
        if repo is None:
            raise Forbidden()
        return repo

    def bump_layout() -> None:
        layout["version"] += 1
        manager.poke()

    def sync_placements() -> None:
        if repo is not None:
            manager.update_placements({r["id"]: (r.get("rack_id"), r.get("position"), r.get("short_name"), r.get("level"))
                                       for r in repo.list()})
        bump_layout()

    def printer_rows(lang: str) -> List[Dict[str, Any]]:
        if repo is None:
            return []
        rack_list = racks.list()
        rack_names = {r.id: r.name for r in rack_list}
        rack_rows = {r.id: r.row_id for r in rack_list}
        rack_order = {r.id: i for i, r in enumerate(rack_list)}
        seen = repo.seen_all()
        t = lambda k, **p: tr.t(k, lang, **p)  # noqa: E731
        rows = []
        for r in repo.list():
            view = manager.view(r["id"]) if r["id"] in manager.configs else None
            last = view.get("last_seen_ts") if view else None
            if last is None and r["id"] in seen:
                last = seen[r["id"]].timestamp()
            conn = view["connection"] if view else ""
            rid = r.get("rack_id")
            rows.append({
                **r,
                "serial_masked": mask_serial(r["serial"] or ""),
                "has_secret": repo.has_secret(r["id"]),
                "feeder_label": feeder_text(r.get("feeder") or DEFAULT_FEEDER[r["vendor"]], t),
                "firmware": repo.firmware_history(r["id"]),
                "live": build_tile(view, tr, lang) if view else None,
                "rack_name": rack_names.get(rid),
                "row_id": rack_rows.get(rid),
                # For the sort and the filter on the page (printers.js): rack order, level, place; then the state.
                "rack_sort": "%04d.%03d.%03d" % (rack_order.get(rid, 9999), r.get("level") or 0, r.get("position") or 999),
                "seen_ts": int(last) if last else 0,
                "state": ("archived" if not r["enabled"] else "ok" if conn == "CONNECTED"
                          else "look" if conn in ("CERT_MISMATCH", "AUTH_FAILED") else "off"),
            })
        return rows

    def input_from(data: Dict[str, str], vendor: str) -> PrinterInput:
        stale = data.get("stale_after_s", "").strip()
        try:
            stale_v = float(stale) if stale else None
        except ValueError:
            raise ValidationError(Msg("printer.err.stale_range"))
        return PrinterInput(
            name=data.get("name", ""), vendor=vendor, model=data.get("model", ""),
            host=data.get("host", ""), serial=data.get("serial"),
            access_code=data.get("access_code") or None,
            username=data.get("username") or None, password=data.get("password") or None,
            feeder=data.get("feeder") or None,
            stale_after_s=stale_v,
            read_only=data.get("read_only") == "1",
        )

    def placement_from(data: Dict[str, str]) -> tuple:
        pos = (data.get("position") or "").strip()
        lvl = (data.get("level") or "").strip()
        try:
            position = int(pos) if pos else None
        except ValueError:
            raise RackError(Msg("rack.err.position"))
        try:
            level = int(lvl) if lvl else None
        except ValueError:
            raise RackError(Msg("rack.err.level"))
        return (data.get("rack_id") or None, position, data.get("short_name"), level)

    async def apply_to_manager(pid: str) -> None:
        r = require_repo()
        row = r.get(pid)
        if row is None or not row["enabled"]:
            if pid in manager.configs:
                await manager.remove(pid)
            return
        await manager.upsert(r.to_config(row))

    def serial_odd(vendor: str, serial: Any) -> bool:
        """A Bambu Lab serial number has 15 characters. Another length is allowed, but worth a warning: with a
        wrong serial number the printer accepts the login and never sends status."""
        s = str(serial or "").strip()
        return vendor == "bambu" and bool(s) and len(s) != BAMBU_SERIAL_LEN

    def form_ctx(printer: Dict[str, Any]) -> Dict[str, Any]:
        s = str(printer.get("serial") or "").strip()
        door = None
        if jobs is not None and printer.get("id") and printer.get("model"):
            from app.domain.door import offered
            if offered(str(printer["model"])):  # docs/features/door-ready.md
                door = {"choice": jobs.door.choice(str(printer["id"])),
                        "model_on": str(printer["model"]) in jobs.door.settings.models}
        return {"door": door, "printer": printer, "racks": [r for r in racks.list() if not r.simulated],
                "serial_warn": ({"n": len(s), "want": BAMBU_SERIAL_LEN}
                                if serial_odd(str(printer.get("vendor") or ""), s) else None)}

    def printers_page(request: Request, s: Session, *, error: Optional[str] = None, status_code: int = 200,
                      chosen: Optional[List[str]] = None, confirm_delete: Optional[List[Dict[str, Any]]] = None,
                      export_open: bool = False, delete_key: str = "") -> HTMLResponse:
        rows = printer_rows(lang_of(request))
        return render(request, "admin_printers.html", s, printers=[r for r in rows if r["enabled"]],
                      archived=[r for r in rows if not r["enabled"]], error=error, status_code=status_code,
                      chosen=set(chosen or ()), confirm_delete=confirm_delete or [], export_open=export_open, delete_key=delete_key,
                      racks=[k for k in racks.list() if not k.simulated],
                      rack_rows=racks.rows() if racks.rows_on() else [])

    @app.get("/admin/printers", response_class=HTMLResponse)
    async def admin_printers(request: Request) -> HTMLResponse:
        s = require(request, "admin")
        require_repo()
        return printers_page(request, s)

    @app.post("/admin/printers/export")
    async def export_printers(request: Request) -> Response:
        """The chosen printers with their connection data, for another farm (Import on Settings › Backup)."""
        s = require(request, "admin")
        r = require_repo()
        form = await form_with_csrf(request, s)
        chosen = [str(v) for v in (await request.form()).getlist("pid")]  # several boxes: not in the dict
        return await export_chosen(request, s, r, form, chosen)

    async def export_chosen(request: Request, s: Session, r: Any, form: Dict[str, str], chosen: List[str]) -> Response:
        p1, p2 = form.get("passphrase", ""), form.get("passphrase2", "")
        err = None
        if not chosen:
            err = "printers.export_none"
        elif p1 != p2:
            err = "backup.err.mismatch"
        if err is None:
            try:
                data = setup_io.export(db, r.box, passphrase=p1 or None, app_version=APP_VERSION, printer_ids=chosen)
            except setup_io.SetupError as exc:
                err = exc.key
        if err is not None:
            # The ticks stay, so a mistyped passphrase does not mean finding every printer again.
            return printers_page(request, s, error=tr.t(err, lang_of(request)), status_code=400, chosen=chosen,
                                 export_open=True)
        audit(request, s, "printers_exported", None,
              f"{len(data['printers'])} printers" + (", secrets" if p1 else ""))
        name = "printfarm-printers-" + datetime.now().strftime("%Y%m%d-%H%M") + ".json"
        return Response(json.dumps(data, ensure_ascii=False, indent=1), media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})

    # The delete step on Settings › Printers: the confirmation page gets a one-time key bound to this session and
    # to exactly the printers it showed. delete_confirmed spends the key; without it nothing is deleted.
    pending_deletes: Dict[str, Dict[str, Any]] = {}
    DELETE_TTL_S = 10 * 60
    PRINTING_STATES = ("PRINTING", "PREPARING", "PAUSED")

    def printer_busy(pid: str) -> bool:
        if pid not in manager.configs:
            return False
        f = manager.view(pid)["fields"]["state"]
        return bool(f["known"]) and f["value"] in PRINTING_STATES

    def prune_deletes() -> None:
        now = time.monotonic()
        for k in [k for k, v in pending_deletes.items() if v["until"] < now]:
            pending_deletes.pop(k, None)

    def confirm_delete_page(request: Request, s: Session, r: Any, ids: List[str], *,
                            error: Optional[str] = None) -> HTMLResponse:
        """The delete confirmation with a new one-time key for exactly these printers."""
        prune_deletes()
        for k in [k for k, v in pending_deletes.items() if v["session"] == s.token_hash]:
            pending_deletes.pop(k, None)  # one confirmation at a time per session
        shown = [{"id": pid, "name": r.get(pid)["name"], "printing": printer_busy(pid)} for pid in ids]
        key = secrets.token_hex(16)
        pending_deletes[key] = {"session": s.token_hash, "ids": list(ids), "until": time.monotonic() + DELETE_TTL_S,
                                "printing": {p["id"] for p in shown if p["printing"]}}
        return printers_page(request, s, chosen=ids, confirm_delete=shown, delete_key=key, error=error,
                             status_code=409 if error else 200)

    @app.post("/admin/printers/bulk")
    async def bulk_printers(request: Request) -> Response:
        """Settings › Printers: one selection for archive, restore, move to a rack, export and delete (feedback #33).

        Delete is two steps: the first shows how many and which and gives a one-time key; the second
        (``delete_confirmed``) deletes only the printers the key was given for. Nothing is deleted on the first
        post, nor on a second one without the key."""
        s = require(request, "admin")
        r = require_repo()
        form = await form_with_csrf(request, s)
        multi = await request.form()
        action = form.get("action", "")
        chosen = [str(v) for v in multi.getlist("pid") if r.get(str(v)) is not None]
        lang = lang_of(request)
        if action == "export":
            return await export_chosen(request, s, r, form, chosen)
        if action == "delete_confirmed":
            prune_deletes()
            item = pending_deletes.pop(form.get("delete_key", ""), None)
            if item is None or item["session"] != s.token_hash:
                return printers_page(request, s, error=tr.t("printers.delete_expired", lang), status_code=400)
            ids = [pid for pid in item["ids"] if r.get(pid) is not None]
            # A printer that started printing after the confirmation was shown: nothing is deleted; the
            # confirmation comes again with the mark and a new key.
            if any(printer_busy(pid) and pid not in item["printing"] for pid in ids):
                return confirm_delete_page(request, s, r, ids, error=tr.t("printers.delete_now_printing", lang))
            for pid in ids:
                r.delete(pid)
                audit(request, s, "printer_deleted", pid)
                if pid in manager.configs:
                    await manager.remove(pid)
            return set_flash(RedirectResponse("/admin/printers", status_code=303),
                             Msg("flash.printers_deleted", n=len(ids)))
        if not chosen:
            return printers_page(request, s, error=tr.t("printers.pick_none", lang), status_code=400)
        if action == "delete":
            return confirm_delete_page(request, s, r, chosen)
        if action in ("archive", "restore"):
            on = action == "restore"
            for pid in chosen:
                if bool(r.get(pid)["enabled"]) != on:
                    r.set_enabled(pid, on)
                    audit(request, s, "printer_restored" if on else "printer_archived", pid)
                    await apply_to_manager(pid)
            return RedirectResponse("/admin/printers", status_code=303)
        if action == "move":
            rack_id = form.get("rack_id") or None
            # The rack is checked before any printer is moved; should one placement still fail, the placements
            # are synced anyway, so Status never shows a half-done move out of step with the database.
            if rack_id and (rack_id.startswith("sim:") or racks.get(rack_id) is None):
                return printers_page(request, s, error=tr.t("rack.err.not_found", lang), status_code=400,
                                     chosen=chosen)
            moved = 0
            try:
                for pid in chosen:
                    row = r.get(pid)
                    if rack_id != row.get("rack_id"):
                        racks.place(pid, rack_id, None, row.get("short_name"), None)
                        audit(request, s, "printer_placed", pid, f"{rack_id or '-'}:-:-")
                    moved += 1
            except RackError as exc:
                why = err_text(exc, lang)
                msg = tr.t("printers.move_partial", lang, k=moved, n=len(chosen), why=why) if moved else why
                return printers_page(request, s, error=msg, status_code=400, chosen=chosen)
            finally:
                sync_placements()
            return RedirectResponse("/admin/printers", status_code=303)
        return printers_page(request, s, error=tr.t("printers.unknown_action", lang), status_code=400)

    # --- bulk import of printers from a template (app/printer_import.py) ------------------------------
    # The checked file waits here between the check and the save: in memory only, with the access codes and
    # passwords sealed, for one user and 15 minutes. Nothing of the file is written to disk.
    pending_imports: Dict[str, Dict[str, Any]] = {}
    IMPORT_TTL_S = 15 * 60

    def import_rows_view(rows: List[printer_import.Row], lang: str) -> List[Dict[str, Any]]:
        t = lambda k, **p: tr.t(k, lang, **p)  # noqa: E731
        out = []
        for r in rows:
            what = [tr.text(m, lang) for m in r.errors]
            if r.status in ("new", "update"):
                if r.status == "update":
                    what = [t("pimport.changes", cols=", ".join(
                        t("pimport.secret") if c == "secret" else t(f"pimport.col.{c}") for c in r.changes))]
                else:
                    what = [f"{t('vendor.' + r.vendor)} {r.model}"]
                if r.new_rack:
                    what.append(t("pimport.rack_new", name=r.new_rack))
            out.append({"line": r.line, "name": r.name or "–", "status": r.status, "what": what})
        return out

    def import_shown(rows: List[printer_import.Row]) -> List[Any]:
        """What the check page showed, to see at the save whether the plan is still the same."""
        return [(r.line, r.status, tuple(r.changes), tuple(m.key for m in r.errors)) for r in rows]

    def import_page(request: Request, s: Session, *, error: Optional[str] = None, status_code: int = 200,
                    rows: Optional[List[printer_import.Row]] = None, token: str = "",
                    skipped: Optional[List[int]] = None) -> HTMLResponse:
        lang = lang_of(request)
        # Errors first, then New and Update; Unchanged is folded away (with 500 printers it is most of the list).
        order = {"error": 0, "new": 1, "update": 2, "same": 3}
        view = import_rows_view(sorted(rows, key=lambda r: (order[r.status], r.line)), lang) if rows is not None else None
        return render(request, "admin_printers_import.html", s, error=error, status_code=status_code,
                      rows=[r for r in view if r["status"] != "same"] if view is not None else None,
                      same_rows=[r for r in view if r["status"] == "same"] if view is not None else [],
                      skipped=skipped or [],
                      n=printer_import.counts(rows or []), token=token, max_rows=printer_import.MAX_ROWS,
                      backups_on=backups is not None)

    @app.get("/admin/printers/import", response_class=HTMLResponse)
    async def printers_import(request: Request) -> HTMLResponse:
        s = require(request, "admin")
        require_repo()
        return import_page(request, s)

    @app.get("/admin/printers/import/template")
    async def printers_import_template(request: Request, format: str = "xlsx", mine: str = "") -> Response:
        s = require(request, "admin")
        r = require_repo()
        lang = lang_of(request)
        t = lambda k, **p: tr.t(k, lang, **p)  # noqa: E731
        with_mine = mine == "1"
        if with_mine:  # addresses and serial numbers, never access codes or passwords
            audit(request, s, "printers_template", None, f"{len(r.list())} printers")
        stamp = datetime.now().strftime("%Y%m%d-%H%M")
        name = f"printfarm-printers-{'list-' + stamp if with_mine else 'template'}"
        if format == "csv":
            body = printer_import.template_csv(t, lang, r if with_mine else None, racks if with_mine else None)
            return Response(body, media_type="text/csv; charset=utf-8",
                            headers={"Content-Disposition": f'attachment; filename="{name}.csv"',
                                     "Cache-Control": "no-store"})
        body = printer_import.template_xlsx(t, r if with_mine else None, racks if with_mine else None)
        return Response(body, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"',
                                 "Cache-Control": "no-store"})

    @app.post("/admin/printers/import/check", response_class=HTMLResponse)
    async def printers_import_check(request: Request) -> HTMLResponse:
        s = require(request, "admin")
        r = require_repo()
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise Forbidden()
        up = form.get("file")
        lang = lang_of(request)
        if not isinstance(up, UploadFile):
            return import_page(request, s, error=tr.t("pimport.err.format", lang), status_code=400)
        raw = await up.read(printer_import.MAX_BYTES + 1)
        try:
            table = printer_import.read_table(raw)
        except printer_import.FileError as exc:
            return import_page(request, s, error=tr.text(exc.msg, lang), status_code=400)
        finally:
            del raw
        rows = printer_import.plan(r, racks, table)
        skipped = list(table.skipped)
        now = time.monotonic()
        for k in [k for k, v in pending_imports.items() if v["until"] < now or v["user"] == s.user.username]:
            pending_imports.pop(k, None)  # expired, or this user's earlier check: one at a time
        token = secrets.token_hex(16)
        pending_imports[token] = {"user": s.user.username, "until": now + IMPORT_TTL_S, "skipped": skipped,
                                  "table": printer_import.seal_table(table, r.box), "shown": import_shown(rows)}
        del table
        n = printer_import.counts(rows)
        audit(request, s, "printers_import_checked", None, json.dumps(n))
        return import_page(request, s, rows=rows, token=token, skipped=skipped)

    @app.post("/admin/printers/import/save", response_class=HTMLResponse)
    async def printers_import_save(request: Request) -> Response:
        s = require(request, "admin")
        r = require_repo()
        form = await form_with_csrf(request, s)
        lang = lang_of(request)
        item = pending_imports.get(form.get("token", ""))
        if item is None or item["user"] != s.user.username or item["until"] < time.monotonic():
            pending_imports.pop(form.get("token", ""), None)
            return import_page(request, s, error=tr.t("backup.err.expired", lang), status_code=400)
        pending_imports.pop(form.get("token", ""), None)
        # Planned again: the printers may have changed since the check.
        rows = printer_import.plan(r, racks, printer_import.open_table(item["table"], r.box))
        if import_shown(rows) != item["shown"]:
            # The printers changed after the check: show the new result and save only after another look.
            token = secrets.token_hex(16)
            pending_imports[token] = {**item, "until": time.monotonic() + IMPORT_TTL_S, "shown": import_shown(rows)}
            return import_page(request, s, error=tr.t("pimport.err.changed", lang), status_code=409, rows=rows,
                               token=token, skipped=item["skipped"])
        n = printer_import.counts(rows)
        if not n["new"] and not n["update"]:
            return set_flash(RedirectResponse("/admin/printers", status_code=303), Msg("flash.printers_import_none"))
        safety = None
        if backups is not None:  # a copy first, so the import can be undone with a restore
            try:
                safety = await asyncio.to_thread(backups.create, ["settings", "history"], kind="preimport", live_db=db)
            except BackupError as exc:
                return import_page(request, s, error=str(exc), status_code=500)
        try:
            result = printer_import.apply(db, r, racks, rows)
        except (ValidationError, RackError) as exc:
            return import_page(request, s, error=err_text(exc, lang), status_code=400)
        for pid in result["created"]:
            audit(request, s, "printer_created", pid, "import")
        for pid in result["updated"]:
            audit(request, s, "printer_updated", pid, "import")
        audit(request, s, "printers_imported", safety.name if safety else None, json.dumps(n))
        for pid in result["created"] + result["updated"]:
            await apply_to_manager(pid)
        sync_placements()
        msg = Msg("flash.printers_imported", new=len(result["created"]), updated=len(result["updated"]),
                  skipped=n["error"])
        return set_flash(RedirectResponse("/admin/printers", status_code=303), msg)

    # --- selvoppdatering (app/updates.py, steg 10) -----------------------------------------------------
    data_root = Path(db.path).parent if db.path != ":memory:" else Path(tempfile.mkdtemp())
    update_store = updates.UpdateStore(data_root)
    app.state.updates = update_store

    if jobs is not None:
        jobs.hold_for_update = lambda: update_store.request() is not None  # the queue waits until the new version runs

    def update_blockers() -> List[str]:
        """Printers where the app is busy with a transfer or start. Prints in progress continue on
                the printer while the app restarts, so they do not block (operator 2026-11-26).
        """
        if jobs is None:
            return []
        return [cfg.name for pid, cfg in manager.configs.items() if cfg.transport != "sim" and jobs.active_start(pid)]

    def printing_now() -> int:
        n = 0
        for pid, cfg in manager.configs.items():
            st = manager.snapshot(pid).get("state")
            if cfg.transport != "sim" and st is not None and st.known and \
                    getattr(st.value, "value", st.value) in ("PREPARING", "PRINTING", "PAUSED"):
                n += 1
        return n

    # Set up from ghcr.io (compose.ghcr.yaml): updated with docker compose pull, not with packages
    # (docs/operations/ghcr.md)
    pull_mode = os.environ.get("PRINTFARM_UPDATE_MODE", "").strip().lower() == "pull"

    def refuse_in_pull_mode(request: Request, s: Session) -> Optional[HTMLResponse]:
        if not pull_mode:
            return None
        return update_page(request, s, error=tr.t("update.err.pull_mode", lang_of(request)), status_code=409)

    def update_page(request: Request, s: Session, *, error: Optional[str] = None, notice: Optional[str] = None,
                    found: Optional[List[Dict[str, Any]]] = None, status_code: int = 200) -> HTMLResponse:
        lang = lang_of(request)
        if not pull_mode:
            stale = update_store.drop_stale()
            if stale:
                audit(request, s, "update_request_dropped", stale)
                notice = notice or tr.t("update.stale_dropped", lang, version=stale)
        cands = [] if pull_mode else update_store.candidates()
        for c in cands:
            for k in ("why_not", "error"):
                if isinstance(c.get(k), Msg):
                    c[k] = tr.text(c[k], lang)
        for f in found or []:
            if isinstance(f.get("error"), Msg):
                f["error"] = tr.text(f["error"], lang)
        fv = feed_view()
        if isinstance(fv["error"], dict):
            fv["error"] = tr.t(str(fv["error"].get("key")), lang, **(fv["error"].get("params") or {}))
        if fv["at"] is not None:
            fv["at"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(fv["at"]))
        return render(request, "admin_update.html", s, status_code=status_code, here_info=updates.installed(),
                      candidates=cands, request_info=update_store.request(), helper=update_store.status(),
                      blockers=update_blockers(), printing=printing_now(), error=error, notice=notice, found=found,
                      usb=bool(update_store.usb_dirs), pull_mode=pull_mode,
                      old=0 if pull_mode else len(update_store.old()), channel=update_channel(),
                      channels=release_feed.CHANNELS, feed=fv)

    # --- update channels (app/release_feed.py): off until an administrator chooses one -----------------
    feed = release_feed.Feed()
    app.state.release_feed = feed

    def setting(key: str) -> str:
        r = db.one("SELECT value FROM settings WHERE key = ?", (key,))
        return str(r["value"]) if r else ""

    def save_setting(key: str, value: str, by: str) -> None:
        db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
                   "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
                   "updated_by = excluded.updated_by", (key, value, now_iso(), by))

    def update_channel() -> str:
        c = setting(UPDATE_CHANNEL_KEY)
        return c if c in release_feed.CHANNELS else "off"

    def feed_state() -> Dict[str, Any]:
        return release_feed.load_state(setting(UPDATE_FEED_KEY))

    def feed_view() -> Dict[str, Any]:
        """What the last check found, without a version that has been installed since."""
        st = feed_state()
        new = st.get("new") if isinstance(st.get("new"), dict) else None
        if new and updates.version_cmp(str(new.get("version") or ""), updates.installed()["version"]) <= 0:
            new = None
        have = {c.get("version") for c in update_store.candidates()} if new and not pull_mode else set()
        at = st.get("at")
        return {"new": new, "error": st.get("error"), "at": at if isinstance(at, (int, float)) else None,
                "have": bool(new and new.get("version") in have),
                "can_download": bool(new and new.get("asset") and not pull_mode)}

    async def feed_check(by: str) -> Dict[str, Any]:
        """Ask for the list of releases now and remember the answer. The request runs in a thread."""
        channel = update_channel()
        st: Dict[str, Any] = {"at": time.time(), "channel": channel}
        try:
            st["new"] = await asyncio.to_thread(feed.check, channel)
        except release_feed.FeedError as exc:
            st["error"] = {"key": exc.msg.key, "params": exc.msg.params}
        save_setting(UPDATE_FEED_KEY, json.dumps(st), by)
        return st

    async def update_feed_loop() -> None:
        """Once a day while a channel is on. Off (the default) means the app never asks."""
        await asyncio.sleep(120)
        while True:
            try:
                last = feed_state().get("at")
                if update_channel() != "off" and not (isinstance(last, (int, float)) and time.time() - last < 86400):
                    await feed_check("system")
            except Exception:  # noqa: BLE001  looking for a version must never disturb the app
                logging.getLogger(__name__).warning("Update channel: the check failed", exc_info=True)
            await asyncio.sleep(1800)

    @app.post("/admin/update/channel", response_class=HTMLResponse)
    async def admin_update_channel(request: Request) -> Response:
        s = require(request, "admin")
        data = await form_with_csrf(request, s)
        channel = data.get("channel", "")
        if channel not in release_feed.CHANNELS:
            return update_page(request, s, error=tr.t("update.feed.err.channel", lang_of(request)), status_code=400)
        save_setting(UPDATE_CHANNEL_KEY, channel, s.user.username)
        audit(request, s, "update_channel", None, channel)
        if channel == "off":
            save_setting(UPDATE_FEED_KEY, "{}", s.user.username)  # nothing from the net is shown while it is off
        else:
            await feed_check(s.user.username)
        return RedirectResponse("/admin/update", status_code=303)

    @app.post("/admin/update/check", response_class=HTMLResponse)
    async def admin_update_check(request: Request) -> Response:
        s = require(request, "admin")
        await form_with_csrf(request, s)
        if update_channel() == "off":
            return update_page(request, s, error=tr.t("update.feed.err.off", lang_of(request)), status_code=409)
        await feed_check(s.user.username)
        return RedirectResponse("/admin/update", status_code=303)

    @app.post("/admin/update/download", response_class=HTMLResponse)
    async def admin_update_download(request: Request) -> Response:
        s = require(request, "admin")
        await form_with_csrf(request, s)
        if (refused := refuse_in_pull_mode(request, s)) is not None:
            return refused
        lang = lang_of(request)
        new = feed_view()["new"] if update_channel() != "off" else None
        if not new or not new.get("asset"):
            return update_page(request, s, error=tr.t("update.feed.err.none", lang), status_code=409)
        update_store.root.mkdir(parents=True, exist_ok=True)
        tmp = update_store.root / f"upload-{secrets.token_hex(6)}.tar"
        try:
            await asyncio.to_thread(feed.download, new["asset"], tmp)
            info = await asyncio.to_thread(update_store.add, tmp)  # the signature is checked here, as for an upload
            await warm_candidates()
        except (release_feed.FeedError, updates.UpdateError) as exc:
            return update_page(request, s, error=tr.text(exc.msg, lang), status_code=502)
        finally:
            tmp.unlink(missing_ok=True)
        audit(request, s, "update_downloaded", info["version"], f"{info['kind']} {info['arch']}")
        return update_page(request, s, notice=tr.t("update.added", lang, version=info["version"]))

    async def warm_candidates() -> None:
        """Check new packages in a separate thread, so the rest of the app answers meanwhile (measured 2026-12-01).
        """
        if not pull_mode:
            await asyncio.to_thread(update_store.candidates)

    @app.get("/admin/update", response_class=HTMLResponse)
    async def admin_update(request: Request) -> HTMLResponse:
        s = require(request, "admin")
        await warm_candidates()
        return update_page(request, s)

    @app.post("/admin/update/upload", response_class=HTMLResponse)
    async def admin_update_upload(request: Request) -> Response:
        s = require(request, "admin")
        if (refused := refuse_in_pull_mode(request, s)) is not None:
            return refused
        form = await request.form()
        if not csrf_ok(s.csrf, str(form.get("csrf") or "")):
            raise Forbidden()
        up = form.get("bundle")
        if not isinstance(up, UploadFile) or not up.filename:
            return update_page(request, s, error=tr.t("update.err.no_file", lang_of(request)), status_code=400)
        update_store.root.mkdir(parents=True, exist_ok=True)
        tmp = update_store.root / f"upload-{secrets.token_hex(6)}.tar"
        try:
            with open(tmp, "wb") as f:
                while chunk := await up.read(1 << 20):
                    f.write(chunk)
            info = await asyncio.to_thread(update_store.add, tmp)
            await warm_candidates()
        except updates.UpdateError as exc:
            return update_page(request, s, error=tr.text(exc.msg, lang_of(request)), status_code=400)
        finally:
            tmp.unlink(missing_ok=True)
        audit(request, s, "update_uploaded", info["version"], f"{info['kind']} {info['arch']}")
        return update_page(request, s, notice=tr.t("update.added", lang_of(request), version=info["version"]))

    @app.post("/admin/update/usb", response_class=HTMLResponse)
    async def admin_update_usb(request: Request) -> Response:
        s = require(request, "admin")
        await form_with_csrf(request, s)
        if (refused := refuse_in_pull_mode(request, s)) is not None:
            return refused
        found = await asyncio.to_thread(update_store.scan_usb)
        await warm_candidates()
        audit(request, s, "update_usb_scan", None, str(len(found)))
        return update_page(request, s, found=found,
                           notice=None if found else tr.t("update.usb_none", lang_of(request)))

    @app.post("/admin/update/install", response_class=HTMLResponse)
    async def admin_update_install(request: Request) -> Response:
        s = require(request, "admin")
        data = await form_with_csrf(request, s)
        if (refused := refuse_in_pull_mode(request, s)) is not None:
            return refused
        lang = lang_of(request)
        name = data.get("file", "")
        await warm_candidates()
        cand = next((c for c in update_store.candidates() if c.get("file") == name and "version" in c), None)
        if cand is None:
            return update_page(request, s, error=tr.t("update.err.missing", lang), status_code=400)
        if cand.get("why_not") is not None:
            return update_page(request, s, error=tr.text(cand["why_not"], lang), status_code=400)
        busy = update_blockers()
        if busy:
            return update_page(request, s, error=tr.t("update.err.busy", lang, names=", ".join(busy)), status_code=409)
        try:
            copy = await asyncio.to_thread(require_backups().create, ["settings", "history"], kind="preupdate",
                                           live_db=db)
            update_store.approve(name, s.user.username, str(Path(copy).relative_to(data_root)), cand)
        except (BackupError, updates.UpdateError) as exc:
            msg = exc.msg if isinstance(exc, updates.UpdateError) else Msg(str(exc))
            return update_page(request, s, error=tr.text(msg, lang), status_code=400)
        audit(request, s, "update_approved", cand["version"], name)
        return update_page(request, s, notice=tr.t("update.approved", lang, version=cand["version"]))

    @app.post("/admin/update/cancel", response_class=HTMLResponse)
    async def admin_update_cancel(request: Request) -> Response:
        s = require(request, "admin")
        await form_with_csrf(request, s)
        req = update_store.request()
        helper = update_store.status() or {}
        if req and not (helper.get("state") == "running" and helper.get("version") == req.get("version")):
            update_store.cancel()
            audit(request, s, "update_cancelled", req.get("version"))
        return RedirectResponse("/admin/update", status_code=303)

    @app.post("/admin/update/dismiss", response_class=HTMLResponse)
    async def admin_update_dismiss(request: Request) -> Response:
        """Close the helper's last message (failed, rolled back or not needed): it stays in the log."""
        s = require(request, "admin")
        await form_with_csrf(request, s)
        helper = update_store.status() or {}
        if update_store.dismiss_status():
            audit(request, s, "update_status_closed", helper.get("version"), helper.get("state"))
        return RedirectResponse("/admin/update", status_code=303)

    @app.post("/admin/update/remove", response_class=HTMLResponse)
    async def admin_update_remove(request: Request) -> Response:
        s = require(request, "admin")
        data = await form_with_csrf(request, s)
        update_store.remove(data.get("file", ""))
        audit(request, s, "update_removed", data.get("file"))
        return RedirectResponse("/admin/update", status_code=303)

    @app.post("/admin/update/remove-old", response_class=HTMLResponse)
    async def admin_update_remove_old(request: Request) -> Response:
        s = require(request, "admin")
        await form_with_csrf(request, s)
        n = await asyncio.to_thread(update_store.remove_old)
        audit(request, s, "update_removed_old", None, str(n))
        return update_page(request, s, notice=tr.t("update.removed_old", lang_of(request), n=n))

    async def update_tidy() -> None:
        """At start-up: update files that are not newer than what now runs are of no use, so the store does not
        grow by one file per update. Not in development, where the files are somebody's test material."""
        try:
            if updates.installed()["kind"] != "dev" and not pull_mode:
                stale = update_store.drop_stale()  # first, so its file is old too and goes with the rest
                if stale:
                    eventlog.add("info", "app", Msg("log.ev.update_stale", version=stale))
                n = await asyncio.to_thread(update_store.remove_old)
                if n:
                    eventlog.add("info", "app", Msg("log.ev.update_tidy", n=n))
        except Exception:  # noqa: BLE001  tidying must never stop the app from starting
            logging.getLogger(__name__).warning("Update store: the old files could not be removed", exc_info=True)

    # --- setup of new printers (app/setup_files.py): recipe for Bambu, ini file for USB for Prusa ---------
    @app.get("/admin/printers/setup", response_class=HTMLResponse)
    async def printer_setup(request: Request) -> HTMLResponse:
        s = require(request, "admin")
        return render(request, "admin_printer_setup.html", s, form={"link": "eth", "ip_mode": "dhcp"}, error=None)

    @app.post("/admin/printers/setup/prusa.ini", response_class=HTMLResponse)
    async def printer_setup_ini(request: Request) -> Response:
        s = require(request, "admin")
        data = await form_with_csrf(request, s)
        try:
            body = setup_files.prusa_ini(setup_files.from_form(data))
        except setup_files.SetupFileError as exc:
            safe = {k: v for k, v in data.items() if k not in ("psk", "csrf")}
            return render(request, "admin_printer_setup.html", s, status_code=400, form=safe,
                          error=tr.text(exc.msg, lang_of(request)))
        audit(request, s, "setup_file_prusa", data.get("hostname") or None, data.get("link"))
        return Response(body.encode("utf-8"), media_type="text/plain; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{setup_files.FILENAME}"',
                                 "Cache-Control": "no-store"})

    @app.get("/admin/printers/new", response_class=HTMLResponse)
    async def new_printer(request: Request, vendor: str = "bambu") -> HTMLResponse:
        s = require(request, "admin")
        require_repo()
        if vendor not in MODELS:
            vendor = "bambu"
        return render(request, "printer_form.html", s, vendor=vendor, models=MODELS[vendor],
                      editing=False, error=None, **form_ctx({}))

    @app.post("/admin/printers", response_class=HTMLResponse)
    async def create_printer(request: Request) -> Response:
        s = require(request, "admin")
        r = require_repo()
        data = await form_with_csrf(request, s)
        vendor = data.get("vendor", "")
        if vendor not in MODELS:
            raise Forbidden()
        try:
            placement = placement_from(data)
            pid = r.create(input_from(data, vendor))
            try:
                racks.place(pid, *placement)
            except RackError:
                r.delete(pid)
                raise
        except (ValidationError, RackError) as exc:
            safe = {k: v for k, v in data.items() if k not in ("access_code", "password", "csrf")}
            return render(request, "printer_form.html", s, status_code=400, vendor=vendor, models=MODELS[vendor],
                          editing=False, error=err_text(exc, lang_of(request)), **form_ctx(safe))
        audit(request, s, "printer_created", pid)
        await apply_to_manager(pid)
        bump_layout()
        if serial_odd(vendor, data.get("serial")):
            return RedirectResponse(f"/admin/printers/{pid}/edit", status_code=303)  # saved; the page shows the warning
        return RedirectResponse("/admin/printers", status_code=303)

    def base_hours_from(data: Dict[str, Any]) -> Optional[float]:
        """K12: operating hours the printer had before the app began counting. An empty field = unknown."""
        raw = str(data.get("base_hours", "")).strip().replace(",", ".").replace(" ", "")
        if not raw:
            return None
        try:
            v = float(raw)
        except ValueError:
            raise ValidationError(Msg("printer.err.base_hours")) from None
        if not 0 <= v <= 1_000_000:
            raise ValidationError(Msg("printer.err.base_hours"))
        return round(v, 1)

    def cert_ctx(pid: str) -> Dict[str, Any]:
        """A printer's stored certificate, and whether the printer now shows another one."""
        changed = pid in manager.configs and manager.view(pid)["connection"] == Connection.CERT_MISMATCH.value
        return {"pid": pid, "cert_fp": require_repo().fingerprint(pid), "cert_changed": changed}

    @app.get("/admin/printers/{pid}/edit", response_class=HTMLResponse)
    async def edit_printer(request: Request, pid: str) -> HTMLResponse:
        # Operators may change a printer's settings too (operator 2026-12-07), and accept a new certificate
        # (2026-12-09). Adding, deleting and turning off stay with the administrator.
        s = require(request, "operator")
        row = require_repo().get(pid)
        if row is None:
            return HTMLResponse("Not found", status_code=404)
        return render(request, "printer_form.html", s, vendor=row["vendor"], models=MODELS[row["vendor"]],
                      editing=True, error=None, hours_info=hours.get(pid), **form_ctx(row), **cert_ctx(pid))

    @app.post("/admin/printers/{pid}", response_class=HTMLResponse)
    async def update_printer(request: Request, pid: str) -> Response:
        s = require(request, "operator")
        r = require_repo()
        data = await form_with_csrf(request, s)
        row = r.get(pid)
        if row is None:
            return HTMLResponse("Not found", status_code=404)
        try:
            placement = placement_from(data)
            base_hours = base_hours_from(data)
            r.update(pid, input_from(data, row["vendor"]))
            racks.place(pid, *placement)
        except (ValidationError, RackError) as exc:
            safe = {**row, **{k: v for k, v in data.items() if k not in ("access_code", "password", "csrf")}}
            return render(request, "printer_form.html", s, status_code=400, vendor=row["vendor"],
                          models=MODELS[row["vendor"]], editing=True, error=err_text(exc, lang_of(request)),
                          hours_info=hours.get(pid), **form_ctx(safe))
        if jobs is not None and data.get("door") in ("model", "on", "off") and data["door"] != jobs.door.choice(pid):
            from app.domain.door import offered
            if offered(str(row["model"])):
                jobs.door.set_printer(pid, data["door"], s.user.username)
        if "base_hours" in data and base_hours != hours.get(pid)["base_h"]:
            hours.set_base(pid, base_hours)
            audit(request, s, "printer_hours_base", pid, "-" if base_hours is None else f"{base_hours:g}")
        audit(request, s, "printer_updated", pid,
              "secret changed" if data.get("access_code") or data.get("password") else None)
        await apply_to_manager(pid)
        bump_layout()
        if serial_odd(row["vendor"], data.get("serial")):
            return RedirectResponse(f"/admin/printers/{pid}/edit", status_code=303)  # saved; the page shows the warning
        return RedirectResponse("/admin/printers" if s.user.has_role("admin") else "/", status_code=303)

    @app.post("/admin/printers/{pid}/accept-cert")
    async def accept_cert(request: Request, pid: str) -> Response:
        # Operators may accept a changed certificate too (operator 2026-12-09): they stand by the printers. The
        # confirmation and the audit line (who) stay.
        s = require(request, "operator")
        r = require_repo()
        data = await form_with_csrf(request, s)
        # Only on an actual mismatch: otherwise a mis-click would turn off the certificate check until the
        # next connection.
        if pid not in manager.configs or manager.view(pid)["connection"] != Connection.CERT_MISMATCH.value:
            return HTMLResponse("The certificate has not changed. Nothing to approve.", status_code=409)
        old = r.fingerprint(pid)
        r.set_fingerprint(pid, None)  # a new certificate is stored at the next connection
        audit(request, s, "printer_cert_reset", pid, f"previous: {old}")
        await apply_to_manager(pid)
        # Back to where the button was pressed: Attention, the printer's settings, or the printers list
        back = {"attention": "/attention", "edit": f"/admin/printers/{quote(pid, safe='')}/edit"}.get(
            data.get("back", ""), "/admin/printers")
        return set_flash(RedirectResponse(back, status_code=303),
                         Msg("flash.cert_accepted", name=manager.configs[pid].name))

    # --- administrasjon: reoler -----------------------------------------------
    def rack_page(request: Request, s: Session, error: Optional[str] = None, status_code: int = 200) -> HTMLResponse:
        rows = repo.list() if repo is not None else []
        members: Dict[Optional[str], List[Dict[str, Any]]] = {}
        for p in sorted(rows, key=lambda x: (x.get("position") or 10 ** 6, x["name"].lower())):
            members.setdefault(p.get("rack_id"), []).append(p)
        # Each rack as rows, the top level first: an empty row above for a new level, every level down to 1
        # (also one nobody stands on, so a printer can be put there), and last the printers without a level.
        real = [r for r in racks.list() if not r.simulated]
        shelves: Dict[str, List[Dict[str, Any]]] = {}
        for rid in [r.id for r in real]:
            ps = members.get(rid, [])
            top = max([(p.get("level") or 0) for p in ps], default=0)
            out = [{"level": top + 1, "new": True, "printers": []}] if top < MAX_LEVEL else []
            out += [{"level": n, "new": False, "printers": [p for p in ps if p.get("level") == n]}
                    for n in range(top, 0, -1)]
            loose = [p for p in ps if not p.get("level")]
            if loose or not top:
                out.append({"level": None, "new": False, "printers": loose})
            shelves[rid] = out
        # Rows of racks (optional, Settings › Features): each row with its racks in order, and the racks in
        # no row. The simulator's racks are listed too, so rows can be tried without real printers.
        every = racks.list()
        return render(request, "admin_racks.html", s, status_code=status_code,
                      racks=real, members=members, shelves=shelves,
                      unplaced=members.get(None, []), error=error, rows_on=racks.rows_on(),
                      colour_mode=racks.colour_mode(),
                      rows=[{"id": w.id, "name": w.name, "racks": [r for r in every if r.row_id == w.id]}
                            for w in racks.rows()],
                      no_row=[r for r in every if not r.row_id], no_racks_at_all=not every)

    def rack_form(data: Dict[str, str]) -> tuple:
        cols = (data.get("cols") or "").strip()
        try:
            c = int(cols) if cols else None
        except ValueError:
            raise RackError(Msg("rack.err.cols"))
        return data.get("name", ""), c, False  # "requires Plate cleared" has been removed (docs/features/queue-and-start.md, K1)

    # --- innstillinger (felles side; administrasjon i sidekolonnen) -----------------------------
    @app.get("/settings", response_class=HTMLResponse)
    async def settings_page(request: Request) -> HTMLResponse:
        s = require(request)
        ident = getattr(request.state, "ident", None)
        nf = None if (ident is not None and ident.anonymous) else \
            notify_web.form_ctx(notifier, str(s.user.id), tr, lang_of(request))
        return render(request, "settings.html", s, racks=[r.to_dict() for r in racks.list()], nf=nf)

    search_index: Dict[str, Any] = {}  # language -> (texts version, texts, settings_menu index)

    @app.get("/settings/search")
    async def settings_search(request: Request, q: str = "") -> JSONResponse:
        """The search box above the Settings menu: the pages this person may see whose name or texts hold every
        word of the query, in the person's language."""
        s = require(request)
        lang = lang_of(request)
        cached = search_index.get(lang)
        if cached is None or cached[0] != tr.version:  # built once per language, again when a text changes
            texts = tr.bundle(lang)
            cached = search_index[lang] = (tr.version, texts, settings_menu.build_index(texts))
        hits = settings_menu.search(q[:80], cached[1], s.user, features.on, jobs is not None, index=cached[2])
        return JSONResponse({"hits": hits})

    addons_web.register(app, jobs=jobs, require=require, render=render, features=features)
    firstrun_web.register(app, db=db, require=require, render=render, features=features, auth=auth, access=access,
                          printers=lambda: sorted(c.name for c in manager.configs.values()),
                          lang_switch=lang_switch, lang_switch_key=LANG_SWITCH_KEY, form_with_csrf=form_with_csrf,
                          audit=audit, farm=farm, has_jobs=jobs is not None)

    # --- projects (docs/features/projects.md) ------------------------------------------------------------------
    if jobs is not None:
        from app.web import projects_web
        projects_web.register(app, jobs=jobs, manager=manager, racks=racks, require=require, render=render,
                              forbidden=Forbidden, tr=tr, lang_of=lang_of, refresh=manager.refresh)

    # --- stock (docs/features/stock.md, L1) -------------------------------------------------------------------
    from app.web import stock_web
    stock_web.register(app, db=db, require=require, render=render, forbidden=Forbidden, tr=tr, lang_of=lang_of,
                       audit=audit, models=lambda: sorted({c.model for c in manager.configs.values() if c.model}))

    notify_web.register(app, notifier=notifier, require=require, render=render, forbidden=Forbidden, tr=tr,
                        lang_of=lang_of, audit=audit,
                        settings_ctx=lambda request, s: {"racks": [r.to_dict() for r in racks.list()]})

    # --- log: printer changes, job events and app errors -------------------------------------
    @app.get("/help", response_class=HTMLResponse)
    async def help_page(request: Request) -> HTMLResponse:
        """Help: the user guide from the app package, readable without internet (operator 2026-12-07). The link
        is in the top bar of every page, and the guide opens at the section about the page the person came from.
        """
        s = require(request)
        from urllib.parse import urlsplit
        from app.web import helpdoc
        lang = lang_of(request)
        body, toc = helpdoc.guide(lang)  # in the device's language when the guide is translated (scripts/translations.py)
        came_from = urlsplit(request.headers.get("referer", "")).path
        start = "" if came_from.startswith(("/help", "/about")) or not came_from else helpdoc.section_for(came_from)
        return render(request, "help.html", s, guide=body, toc=toc, start=start,
                      translated=helpdoc.translation(lang) is not None)

    @app.get("/about", response_class=HTMLResponse)
    async def about_page(request: Request) -> HTMLResponse:
        """Settings › About: the version, the licence and the "created by" screen (operator 2026-12-07)."""
        s = require(request)
        return render(request, "about.html", s, source_url=ISSUES_URL.rsplit("/", 1)[0])

    LOG_PAGE = 100

    @app.get("/log", response_class=HTMLResponse)
    async def log_page(request: Request, level: str = "", source: str = "", printer: str = "",
                       page: int = 1) -> HTMLResponse:
        s = require(request)
        lang = lang_of(request)
        level = level if level in ("warning", "error") else ""
        source = source if source in LOG_SOURCES else ""
        printer = printer if printer in manager.configs else ""
        page = max(1, min(page, 1000))
        eventlog.flush()
        # Outside the event loop, so a large log does not stop the status wall (finding 34).
        rows = await asyncio.to_thread(eventlog.query, level=level, source=source, printer=printer,
                                       limit=LOG_PAGE + 1, offset=(page - 1) * LOG_PAGE)
        more = len(rows) > LOG_PAGE
        entries = []
        for r in rows[:LOG_PAGE]:
            cfg = manager.configs.get(r["printer_id"] or "")
            text = tr.text(r["detail"], lang) if r["detail"] else ""
            code = r["code"] if r["source"] == "printer" else None
            parsed = Msg.parse(r["detail"]) if r["detail"] else None
            if isinstance(parsed, Msg) and parsed.key in ("log.ev.error_code", "log.ev.error_cleared"):
                # Text from imported error codes (or the printer's own message); the code is shown once next
                # to it.
                known = hms.text(code or "", lang, tr, device=hms_device(r["printer_id"])) or parsed.params.get("message") or ""
                if parsed.key == "log.ev.error_code":
                    text = known or tr.t("log.ev.error_code_unknown", lang)
                else:
                    text = tr.t("log.ev.error_cleared_text", lang, text=known) if known else tr.t("log.ev.error_cleared_plain", lang)
            elif code and code in text:
                code = None  # the code is already in the text
            if r["source"] == "job" and not text:
                text = tr.t(f"job.state.{r['state']}", lang)
            entries.append({**r, "text": text, "printer_name": cfg.name if cfg else (r["printer_id"] or ""),
                            "code": code})
        printers = sorted(((pid, c.name) for pid, c in manager.configs.items()), key=lambda x: x[1].lower())
        return render(request, "log.html", s, entries=entries, level=level, source=source, printer=printer,
                      page=page, more=more, printers=printers)

    # --- floor plan (operator 2026-12-01) ------------------------------------------------------
    # The map of the farm is stored as one setting: the racks' places (grid units) and angle, and text labels.
    FLOOR_KEY = "floor.layout"

    def floor_layout() -> Dict[str, Any]:
        r = db.one("SELECT value FROM settings WHERE key = ?", (FLOOR_KEY,))
        try:
            d = json.loads(r["value"]) if r else {}
        except (TypeError, ValueError):
            d = {}
        return {"racks": d.get("racks") or {}, "labels": d.get("labels") or []}

    def clean_floor(body: Any) -> Dict[str, Any]:
        def n(v: Any) -> int:
            return max(0, min(400, int(v)))
        known = {r.id for r in racks.list()}
        out_r = {}
        for rid, v in ((body or {}).get("racks") or {}).items():
            if rid in known and isinstance(v, dict):
                out_r[rid] = {"x": n(v.get("x", 0)), "y": n(v.get("y", 0)), "rot": 90 if int(v.get("rot", 0)) == 90 else 0}
        out_l = []
        for v in ((body or {}).get("labels") or [])[:50]:
            text = str((v or {}).get("text", "")).strip()[:40]
            if text:
                out_l.append({"text": text, "x": n(v.get("x", 0)), "y": n(v.get("y", 0))})
        return {"racks": out_r, "labels": out_l}

    @app.get("/api/floor")
    async def api_floor(request: Request) -> JSONResponse:
        s = require(request)
        return JSONResponse({**floor_layout(), "can_edit": s.user.has_role("admin")}, headers={"Cache-Control": "no-store"})

    @app.post("/api/floor")
    async def api_floor_save(request: Request) -> JSONResponse:
        s = require(request, "admin")
        if not csrf_ok(s.csrf, request.headers.get("x-csrf-token")):
            raise Forbidden()
        try:
            layout = clean_floor(await request.json())
        except (ValueError, TypeError, AttributeError):
            return JSONResponse({"ok": False}, status_code=400)
        db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) ON CONFLICT(key) DO UPDATE "
                   "SET value = excluded.value, updated_at = excluded.updated_at, updated_by = excluded.updated_by",
                   (FLOOR_KEY, json.dumps(layout, ensure_ascii=False), now_iso(), s.user.username))
        audit(request, s, "floor_saved", None, f"{len(layout['racks'])} reoler, {len(layout['labels'])} merker")
        return JSONResponse({"ok": True, **layout})

    # --- statistics (operator 2026-11-30) ------------------------------------------------------
    @app.get("/stats", response_class=HTMLResponse)
    async def stats_page(request: Request, p: str = "7d", saved: str = "", purged: str = "") -> HTMLResponse:
        s = require(request)
        lang = lang_of(request)
        period = p if p in STAT_PERIODS else "7d"
        # From the printer table, so also disabled printers are listed with a name (not id)
        names = {r["id"]: (r["name"], r["model"]) for r in db.all("SELECT id, name, model FROM printers")}
        names.update({pid: (c.name, c.model) for pid, c in manager.configs.items()})

        def text_for(code: str, pid: Optional[str]) -> Optional[str]:
            return hms.text(code, lang, tr, device=hms_device(pid)) if hms is not None and code else None
        data = await asyncio.to_thread(compute_stats, db, period, time.time(), text_for=text_for,
                                       purged=stats.purged_at(), printer_names=names)
        return render(request, "stats.html", s, st=data, periods=list(STAT_PERIODS), keep_days=stats.keep_days(),
                      keep_range=STAT_KEEP_RANGE, saved=bool(saved), purged=bool(purged))

    @app.post("/stats/keep")
    async def stats_keep(request: Request) -> Response:
        s = require(request, "admin")
        f = await form_with_csrf(request, s)
        try:
            n = stats.set_keep_days(int(f.get("days", "")), s.user.username)
        except ValueError:
            return RedirectResponse("/stats", status_code=303)
        audit(request, s, "stats_keep_days", None, str(n))
        return RedirectResponse("/stats?saved=1#stats-admin", status_code=303)

    @app.post("/stats/purge")
    async def stats_purge(request: Request) -> Response:
        s = require(request, "admin")
        await form_with_csrf(request, s)
        n = stats.purge_all(s.user.username)
        audit(request, s, "stats_purged", None, str(n))
        return RedirectResponse("/stats?purged=1#stats-admin", status_code=303)

    # --- start rules (milestone C, part 2) ------------------------------------------------------
    def start_rules_page(request: Request, s: Session, error: Optional[str] = None, saved: bool = False,
                         status_code: int = 200) -> HTMLResponse:
        rules = jobs.scheduler.rules
        rack_rows = [{"id": r.id, "name": r.name, "rule": rules.groups.get(r.id)} for r in racks.list() if not r.simulated]
        from app.adapters.bambu.codec import DOOR_MODELS
        door_models = [{"model": m, "on": m in jobs.door.settings.models} for m in sorted(DOOR_MODELS)]
        return render(request, "admin_start_rules.html", s, status_code=status_code, rules=rules, racks=rack_rows,
                      heating=jobs.scheduler.heating(), error=error, saved=saved, door_models=door_models)

    @app.get("/admin/start-rules", response_class=HTMLResponse)
    async def admin_start_rules(request: Request) -> HTMLResponse:
        s = require(request, "admin")
        if jobs is None:
            return HTMLResponse("Not found", status_code=404)
        return start_rules_page(request, s)

    @app.post("/admin/start-rules", response_class=HTMLResponse)
    async def save_start_rules(request: Request) -> Response:
        s = require(request, "admin")
        if jobs is None:
            return HTMLResponse("Not found", status_code=404)
        data = await form_with_csrf(request, s)
        lang = lang_of(request)
        from app.domain.scheduler import GroupRule, StartRules
        try:
            def num(key: str, lo: float, hi: float, cast=int):
                v = cast(data.get(key, "").replace(",", "."))
                if not lo <= v <= hi:
                    raise ValueError(key)
                return v
            rules = StartRules(
                batch_on=data.get("batch_on") == "1", batch_n=num("batch_n", 1, 500),
                batch_gap_min=num("batch_gap_min", 0, 240, float),
                heat_on=data.get("heat_on") == "1", heat_n=num("heat_n", 1, 500),
                max_uploads=num("max_uploads", 1, 32),
                transfer_tries=num("transfer_tries", 1, 20) if data.get("transfer_tries") else jobs.scheduler.rules.transfer_tries,
                send_expire_min=(num("send_expire_min", 0, 10080, float) if data.get("send_expire_min")
                                 else jobs.scheduler.rules.send_expire_min),
                door_open_min_s=(num("door_open_min_s", 1, 600, float) if data.get("door_open_min_s")
                                 else jobs.scheduler.rules.door_open_min_s))
            for r in racks.list():
                if r.simulated:
                    continue
                if data.get(f"g_{r.id}_on") == "1" or data.get(f"g_{r.id}_n"):
                    rules.groups[r.id] = GroupRule(data.get(f"g_{r.id}_on") == "1", num(f"g_{r.id}_n", 1, 500),
                                                   num(f"g_{r.id}_gap", 0, 240, float))
        except (ValueError, TypeError):
            return start_rules_page(request, s, error=tr.t("rules.err.number", lang), status_code=400)
        jobs.scheduler.set_rules(rules, s.user.username)
        audit(request, s, "start_rules_changed", None, json.dumps(rules.to_dict())[:500])
        from app.adapters.bambu.codec import DOOR_MODELS
        for m in sorted(DOOR_MODELS):  # the door as the ready signal, per printer type (operator 2026-12-08)
            on = data.get(f"door_{m}") == "1"
            if on != (m in jobs.door.settings.models):
                jobs.door.set_model(m, on, s.user.username)
        return start_rules_page(request, s, saved=True)

    @app.get("/admin/racks", response_class=HTMLResponse)
    async def admin_racks(request: Request) -> HTMLResponse:
        s = require(request, "admin")
        return rack_page(request, s)

    @app.post("/admin/racks", response_class=HTMLResponse)
    async def create_rack(request: Request) -> Response:
        s = require(request, "admin")
        data = await form_with_csrf(request, s)
        try:
            rid = racks.create(*rack_form(data))
        except RackError as exc:
            return rack_page(request, s, err_text(exc, lang_of(request)), 400)
        audit(request, s, "rack_created", rid)
        sync_placements()
        return RedirectResponse(f"/admin/racks#rack-{rid}", status_code=303)

    @app.post("/admin/racks/{rid}", response_class=HTMLResponse)
    async def update_rack(request: Request, rid: str) -> Response:
        s = require(request, "admin")
        data = await form_with_csrf(request, s)
        try:
            racks.update(rid, *rack_form(data))
        except RackError as exc:
            return rack_page(request, s, err_text(exc, lang_of(request)), 400)
        audit(request, s, "rack_updated", rid)
        sync_placements()
        return RedirectResponse(f"/admin/racks#rack-{rid}", status_code=303)

    @app.post("/admin/racks/{rid}/move")
    async def move_rack(request: Request, rid: str) -> Response:
        s = require(request, "admin")
        data = await form_with_csrf(request, s)
        try:
            racks.move(rid, -1 if data.get("dir") == "up" else 1)
        except RackError as exc:
            return rack_page(request, s, err_text(exc, lang_of(request)), 400)
        sync_placements()
        return RedirectResponse(f"/admin/racks#rack-{rid}", status_code=303)

    # --- a colour per row or rack (1.0.14, feedback #34) ----------------------------------------
    @app.post("/admin/racks-colour", response_class=HTMLResponse)
    async def set_rack_colour(request: Request) -> Response:
        s = require(request, "admin")
        data = await form_with_csrf(request, s)
        try:
            racks.set_colour_mode(data.get("mode", ""), s.user.username)
        except RackError as exc:
            return rack_page(request, s, err_text(exc, lang_of(request)), 400)
        audit(request, s, "rack_colour_changed", "", data.get("mode", ""))
        bump_layout()
        return RedirectResponse("/admin/racks#colour", status_code=303)

    # --- rows of racks (optional, Settings › Features) ------------------------------------------
    @app.post("/admin/rows", response_class=HTMLResponse)
    async def change_rows(request: Request) -> Response:
        """One address for every change to rows: ``do`` says which."""
        s = require(request, "admin")
        data = await form_with_csrf(request, s)
        do, row_id, rack_id = data.get("do", ""), data.get("row", ""), data.get("rack", "")
        try:
            if do == "create":
                row_id = racks.create_row(data.get("name", ""))
            elif do == "rename":
                racks.rename_row(row_id, data.get("name", ""))
            elif do == "delete":
                racks.delete_row(row_id)
            elif do in ("up", "down"):
                racks.move_row(row_id, -1 if do == "up" else 1)
            elif do == "put":
                racks.set_row(rack_id, row_id or None)
            elif do in ("left", "right"):
                racks.move_in_row(rack_id, -1 if do == "left" else 1)
            else:
                return HTMLResponse("Unknown change", status_code=400)
        except RackError as exc:
            return rack_page(request, s, err_text(exc, lang_of(request)), 400)
        audit(request, s, "rack_rows_changed", row_id or rack_id, do)
        bump_layout()
        # Back where the change was made (the page is long with many racks)
        where = f"rack-{rack_id}" if rack_id else f"row-{row_id}" if do != "delete" else "rows"
        return RedirectResponse(f"/admin/racks#{where}", status_code=303)

    # --- features that can be switched off (operator 2026-12-07) --------------------------------
    @app.get("/admin/features", response_class=HTMLResponse)
    async def features_page(request: Request, saved: str = "") -> HTMLResponse:
        s = require(request, "admin")
        return render(request, "admin_features.html", s, names=list(FEATURES), state=features.all(), saved=bool(saved))

    @app.post("/admin/features")
    async def save_features(request: Request) -> Response:
        """The form sends every box: one that is not ticked is switched off."""
        s = require(request, "admin")
        data = await form_with_csrf(request, s)
        for name in FEATURES:
            on = data.get(name) == "1"
            if features.set(name, on, s.user.username):
                audit(request, s, "feature_changed", name, "on" if on else "off")
                if name == "rows":
                    bump_layout()
        return RedirectResponse("/admin/features?saved=1", status_code=303)

    @app.post("/admin/racks/{rid}/delete")
    async def delete_rack(request: Request, rid: str) -> Response:
        s = require(request, "admin")
        await form_with_csrf(request, s)
        try:
            racks.delete(rid)
        except RackError as exc:
            return rack_page(request, s, err_text(exc, lang_of(request)), 400)
        audit(request, s, "rack_deleted", rid)
        sync_placements()
        return RedirectResponse("/admin/racks", status_code=303)

    @app.post("/admin/printers/{pid}/place")
    async def place_printer(request: Request, pid: str) -> Response:
        """Drag and drop: move the printer to a rack and place. JSON (fetch) or form."""
        s = require(request, "admin")
        r = require_repo()
        is_json = request.headers.get("content-type", "").startswith("application/json")
        if is_json:
            if not csrf_ok(s.csrf, request.headers.get("x-csrf-token")):
                raise Forbidden()
            body = await request.json()
            data = {k: ("" if v is None else str(v)) for k, v in (body or {}).items()}
        else:
            data = await form_with_csrf(request, s)
        row = r.get(pid)
        if row is None:
            return JSONResponse({"detail": "not found"}, status_code=404)
        try:
            rack_id, position, _, level = placement_from(data)
            racks.place(pid, rack_id, position, data["short_name"] if "short_name" in data else row.get("short_name"),
                        level)
        except RackError as exc:
            if is_json:
                return JSONResponse({"detail": err_text(exc, lang_of(request))}, status_code=400)
            return rack_page(request, s, err_text(exc, lang_of(request)), 400)
        audit(request, s, "printer_placed", pid, f"{rack_id or '-'}:{level or '-'}:{position or '-'}")
        sync_placements()
        if is_json:
            return JSONResponse({"ok": True})
        return RedirectResponse("/admin/racks", status_code=303)

    # --- administrasjon: brukere -------------------------------------------
    @app.get("/admin/users", response_class=HTMLResponse)
    async def admin_users(request: Request) -> HTMLResponse:
        s = require(request, "admin")
        q = request.query_params
        lang = lang_of(request)
        done = next((u.username for u in auth.users() if str(u.id) == q.get("pw")), None)
        # a refused change comes back here as a fixed text key, so a reload does not send the form again
        error = tr.t(q["err"], lang) if q.get("err") in USERS_ERRORS else None
        ask = None  # the step that asks an administrator who changes or deletes their own account
        if q.get("ask") and not ask_ok(s, q.get("ask", ""), q.get("role", ""), q.get("at", ""), q.get("t", "")):
            pass  # a link, an old address or a changed one: no step (the change itself still needs the form)
        elif q.get("ask") == "delete":
            ask = {"action": f"/admin/users/{s.user.id}/delete", "text": tr.t("users.delete_self_confirm", lang),
                   "role": None, "ok": tr.t("act.delete", lang)}
        elif q.get("ask") == "role" and q.get("role") in ROLES and q["role"] != s.user.role:
            ask = {"action": f"/admin/users/{s.user.id}/role", "text": tr.t("users.role_self_confirm", lang),
                   "role": q["role"], "ok": tr.t("act.save", lang)}
        return render(request, "admin_users.html", s, users=auth.users(), roles=ROLES, error=error, pw_done=done,
                      confirm=ask)

    @app.post("/admin/users", response_class=HTMLResponse)
    async def create_user(request: Request) -> Response:
        s = require(request, "admin")
        data = await form_with_csrf(request, s)
        try:
            u = auth.create_user(data.get("username", ""), data.get("password", ""), data.get("role", ""))
        except AuthError as exc:
            return render(request, "admin_users.html", s, status_code=400, users=auth.users(), roles=ROLES,
                          error=err_text(exc, lang_of(request)))
        audit(request, s, "user_created", u.username, u.role)
        return RedirectResponse("/admin/users", status_code=303)

    @app.post("/admin/users/{uid}/toggle", response_class=HTMLResponse)
    async def toggle_user(request: Request, uid: int) -> Response:
        s = require(request, "admin")
        await form_with_csrf(request, s)
        target = next((u for u in auth.users() if u.id == uid), None)
        if target is None:
            return HTMLResponse("Not found", status_code=404)
        if target.id == s.user.id:
            return users_error("users.err.self")
        if target.active and target.role == "admin" and auth.active_admins() <= 1:
            return users_error("users.err.last_admin")
        auth.set_active(uid, not target.active)
        audit(request, s, "user_disabled" if target.active else "user_enabled", target.username)
        return RedirectResponse("/admin/users", status_code=303)

    @app.post("/admin/users/{uid}/password", response_class=HTMLResponse)
    async def set_user_password(request: Request, uid: int) -> Response:
        """An administrator sets a new password for a user. Every session of that user is ended."""
        s = require(request, "admin")
        data = await form_with_csrf(request, s)
        target = next((u for u in auth.users() if u.id == uid), None)
        if target is None:
            return HTMLResponse("Not found", status_code=404)
        try:
            auth.set_password(target.username, data.get("password", ""))
        except AuthError as exc:
            return render(request, "admin_users.html", s, status_code=400, users=auth.users(), roles=ROLES,
                          error=err_text(exc, lang_of(request)))
        audit(request, s, "password_reset", target.username)
        return RedirectResponse("/admin/users?pw=" + str(target.id), status_code=303)

    def users_error(key: str) -> Response:
        """Back to the users page with the reason, as a fixed text key (USERS_ERRORS)."""
        return RedirectResponse("/admin/users?err=" + (key if key in USERS_ERRORS else "auth.err.not_found"),
                                status_code=303)

    def ask_token(s: Session, ask: str, role: str, at: str) -> str:
        """Binds the own-account step to this session and a moment: keyed with the session's CSRF secret, which
        a link from elsewhere cannot know.
        """
        return hmac.new(s.csrf.encode("utf-8"), f"ask:{ask}:{role}:{at}".encode("utf-8"),
                        hashlib.sha256).hexdigest()[:32]

    def ask_ok(s: Session, ask: str, role: str, at: str, token: str) -> bool:
        try:
            age = time.time() - int(at)
        except ValueError:
            return False
        # Compared as bytes: compare_digest raises on a str with characters outside ASCII (as the form token once did).
        return 0 <= age <= ASK_TTL_S and hmac.compare_digest(ask_token(s, ask, role, at).encode("utf-8"),
                                                              (token or "").encode("utf-8"))

    def confirm_self(s: Session, ask: str, role: str = "") -> Response:
        """The step that asks an administrator who changes or deletes their own account: the users page shows
        it, and the form on it posts again with ``confirm_self``. From the server, so it asks also without
        JavaScript.
        """
        at = str(int(time.time()))
        query = urlencode({"ask": ask, **({"role": role} if role else {}), "at": at,
                           "t": ask_token(s, ask, role, at)})
        return RedirectResponse("/admin/users?" + query, status_code=303)

    def signed_out(request: Request) -> Response:
        """After an administrator changed or removed their own account: their sessions are gone."""
        resp = RedirectResponse("/login" if access.mode == "all" else "/", status_code=303)
        resp.delete_cookie(SESSION_COOKIE)
        return resp

    @app.post("/admin/users/{uid}/role", response_class=HTMLResponse)
    async def set_user_role(request: Request, uid: int) -> Response:
        """An administrator gives a user another role. The user's sessions end, so the new role holds at once.
        Taking one's own administrator role needs ``confirm_self``; the last active administrator keeps theirs.
        """
        s = require(request, "admin")
        data = await form_with_csrf(request, s)
        target = next((u for u in auth.users() if u.id == uid), None)
        if target is None:
            return HTMLResponse("Not found", status_code=404)
        role = data.get("role", "")
        if target.id == s.user.id and role != target.role and data.get("confirm_self") != "1":
            if role not in ROLES:
                return users_error("auth.err.role")
            return confirm_self(s, "role", role)
        try:
            changed = auth.set_role(uid, role)
        except AuthError as exc:
            return users_error(exc.msg.key)
        if not changed:
            return RedirectResponse("/admin/users", status_code=303)
        audit(request, s, "user_role_changed", target.username, f"{target.role}->{role}")
        if target.id == s.user.id:
            return signed_out(request)
        return RedirectResponse("/admin/users", status_code=303)

    @app.post("/admin/users/{uid}/delete", response_class=HTMLResponse)
    async def delete_user(request: Request, uid: int) -> Response:
        """An administrator removes a user: login, sessions and slicer-link key go; the history keeps the name.
        Removing oneself needs ``confirm_self``; the last active administrator cannot be removed.
        """
        s = require(request, "admin")
        data = await form_with_csrf(request, s)
        target = next((u for u in auth.users() if u.id == uid), None)
        if target is None:
            return HTMLResponse("Not found", status_code=404)
        if target.id == s.user.id and data.get("confirm_self") != "1":
            return confirm_self(s, "delete")
        try:
            auth.delete_user(uid)
        except AuthError as exc:
            return users_error(exc.msg.key)
        audit(request, s, "user_deleted", target.username, target.role)
        if target.id == s.user.id:
            return signed_out(request)
        return RedirectResponse("/admin/users", status_code=303)

    # --- administrasjon: tekster -------------------------------------------------
    @app.get("/admin/translations", response_class=HTMLResponse)
    async def admin_translations(request: Request, tl: str = "nb", show: str = "all", q: str = "",
                                 page: int = 1) -> HTMLResponse:
        s = require(request, "admin")
        tl = tl if tl in LANGS else "nb"
        entries = tr.entries(tl)
        if show == "missing":
            entries = [e for e in entries if e["missing"]]
        elif show == "overridden":
            entries = [e for e in entries if e["override"] is not None]
        if q.strip():
            needle = q.strip().lower()
            entries = [e for e in entries if any(needle in (x or "").lower()
                                                 for x in (e["key"], e["en"], e["default"], e["override"]))]
        per = 50
        pages = max(1, (len(entries) + per - 1) // per)
        page = max(1, min(page, pages))
        return render(request, "admin_translations.html", s, tl=tl, show=show, q=q, page=page, pages=pages,
                      total=len(entries), entries=entries[(page - 1) * per: page * per],
                      missing_count=len(tr.missing(tl)))

    @app.post("/admin/translations")
    async def save_translation(request: Request) -> Response:
        s = require(request, "admin")
        data = await form_with_csrf(request, s)
        lang_code, key = data.get("tl", ""), data.get("key", "")
        if lang_code not in LANGS or (key not in set(tr.keys()) and not key.startswith("hms.")):
            return HTMLResponse("Unknown language or key", status_code=400)
        text = data.get("text", "")
        tr.set_override(lang_code, key, text[:2000] if text.strip() else None, s.user.username, now_iso())
        audit(request, s, "translation_overridden" if text.strip() else "translation_reset", f"{lang_code}:{key}")
        bump_layout()
        back = data.get("back", "")
        return RedirectResponse(back if back.startswith("/admin/") else "/admin/translations", status_code=303)

    # --- administrasjon: Bambu-feilkoder ------------------------------------------
    def hms_page(request: Request, s: Session, *, error: Optional[str] = None, result: Optional[Dict] = None,
                 status_code: int = 200, code: str = "") -> HTMLResponse:
        lang = lang_of(request)
        found = None
        if code.strip():
            c = code.strip().upper()
            found = {"code": c, "en": hms.text(c, "en", any_device=True), "text": hms.text(c, lang, tr, any_device=True),
                     "override": tr.raw(f"hms.{c}", lang) if lang != "en" else None}
        farm: Dict[str, set] = {}
        for c in manager.configs.values():
            d = device_of(c.serial) if c.vendor == "bambu" else None
            if d:
                farm.setdefault(d, set()).add(c.model)
        have = set(hms.devices())
        models = [{"device": d, "models": ", ".join(sorted(m)), "ok": d in have} for d, m in sorted(farm.items())]
        if found is not None:
            found["per_model"] = [{"device": m["device"], "models": m["models"],
                                   "text": hms.text(found["code"], lang, tr, device=m["device"])} for m in models]
        return render(request, "admin_hms.html", s, status_code=status_code, count=hms.count(),
                      last=hms.last_import(), error=error, result=result, code=code, found=found,
                      models=models, legacy=hms.legacy())

    @app.get("/admin/hms", response_class=HTMLResponse)
    async def admin_hms(request: Request, code: str = "") -> HTMLResponse:
        s = require(request, "admin")
        return hms_page(request, s, code=code)

    @app.post("/admin/hms", response_class=HTMLResponse)
    async def import_hms(request: Request) -> Response:
        s = require(request, "admin")
        form = await request.form(max_files=40, max_fields=10)
        if not csrf_ok(s.csrf, str(form.get("csrf", ""))):
            raise Forbidden()
        lang = lang_of(request)
        try:
            uploads = [f for f in form.getlist("files") if isinstance(f, UploadFile) and f.filename]
            folder = str(form.get("folder", "")).strip()
            if uploads:
                files = [(f.filename, await f.read()) for f in uploads]
                result = hms.import_files(files, s.user.username, "upload")
            elif folder:
                result = hms.import_dir(folder, s.user.username)
            else:
                return hms_page(request, s, error=tr.t("hms.err.nothing", lang), status_code=400)
        except HmsImportError as exc:
            return hms_page(request, s, error=tr.t("hms.err.import", lang, reason=str(exc)), status_code=400)
        audit(request, s, "hms_imported", None, f"{result['files']} files, {result['codes']} codes")
        bump_layout()
        return hms_page(request, s, result=result)

    if jobs is not None:
        from app.web import jobs as job_routes
        job_routes.register(app, jobs=jobs, require=require, render=render, forbidden=Forbidden, tr=tr,
                            lang_of=lang_of, tile_for=tile_for, audit=audit, err_text=err_text,
                            error_text=lambda code, lang, pid=None: hms.text(code, lang, tr, device=hms_device(pid))
                            if hms is not None else None)
        jobs.requests.rack_order = lambda: [r.id for r in racks.list()]

        def rack_rows() -> List[Dict[str, Any]]:
            if not racks.rows_on():
                return []
            every = racks.list()
            return [{"id": w.id, "name": w.name, "racks": [r.id for r in every if r.row_id == w.id]}
                    for w in racks.rows()]
        jobs.requests.rack_rows = rack_rows
        from app.web import queues as queue_routes
        queue_routes.register(app, jobs=jobs, racks=racks, require=require, render=render, forbidden=Forbidden, tr=tr,
                              lang_of=lang_of, err_text=err_text)
        from app.web import printhost
        printhost.register(app, db=db, jobs=jobs, auth=auth, access=access, require=require, render=render,
                           audit=audit, tr=tr, lang_of=lang_of, err_text=err_text, forbidden=Forbidden,
                           scheme_of=lambda request: "https" if cookie_secure else request.url.scheme,
                           box=repo.box if repo is not None else None)
        from app.web import files as file_routes
        file_routes.register(app, jobs=jobs, require=require, render=render, forbidden=Forbidden, tr=tr,
                             lang_of=lang_of, err_text=err_text)
        from app.web import slicing_admin
        slicing_admin.register(app, jobs=jobs, require=require, render=render, forbidden=Forbidden, tr=tr,
                               lang_of=lang_of)

    # The OrcaSlicer gate (docs/design/orca-gui.md): tickets for "Open OrcaSlicer". Off without its key.
    from app.web import orca as orca_routes
    app.state.orca_tickets = orca_routes.register(app, auth=auth, access=access, require=require, audit=audit)

    return app
