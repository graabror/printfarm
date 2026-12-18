"""Entry point: ``uvicorn app.main:app``.

Environment variables:
- ``PRINTFARM_DATA_DIR``: database, key file (default ``./data``).
- ``PRINTFARM_SECRET_KEY_FILE``: an alternative location of the encryption key (for example a Docker secret).
- ``PRINTFARM_SIM_FLEET``: an optional file with simulated printers (``config/sim-fleet.json``).
- ``PRINTFARM_COOKIE_SECURE``: ``1`` when the app is served over HTTPS.
- ``PRINTFARM_REQUIRE_LOGIN``: ``off`` (default), ``remote`` (only from outside) or ``all``.
- ``PRINTFARM_LOCAL_NETS``: local networks (CIDR, comma-separated) for ``remote``. Default: private addresses.
"""
from __future__ import annotations

import hashlib
import logging

from app.adapters.registry import AdapterFactory, load_fleet
from app.hms import HmsCatalog
from app.i18n import Translator
from app.racks import RackRepo
from app.web.access import AccessPolicy, set_remote_access
from app.adapters.sim.demo_files import seed_archive
from app.adapters.sim.scenarios import SCENARIOS
from app.auth import AuthService
from app.config import Settings, load_settings
from app.db import Database
from app.domain.jobs import JobService, JobServiceConfig
from app.domain.manager import StatusManager
from app.printers import PrinterRepo
from app.secretbox import SecretBox, install_log_redaction, load_or_create_key
from app import build_id
from app import upgrade
from app.backup import Backups, apply_pending
from app.web.app import create_app

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # do not log every reading (every 2 s)
install_log_redaction()


EXIT_SCHEMA_TOO_NEW = 78


def open_services(settings: Settings):
    db = Database(settings.db_path)
    box = SecretBox(load_or_create_key(settings.key_file))
    return db, PrinterRepo(db, box), AuthService(db, settings.session_ttl_s)


def csrf_secret(settings: Settings) -> bytes:
    """A stable secret for CSRF without login, derived from the encryption key (survives a restart)."""
    return hashlib.sha256(b"printfarm-csrf:" + load_or_create_key(settings.key_file)).digest()


def access_at_start(settings: Settings, db) -> None:
    """Who gets in, settled before the app starts (2026-12-18). A database made now belongs to a new installation:
    only the local network gets in, so access from outside is saved off (a farm from before keeps what it had: on,
    when nothing was saved). PRINTFARM_REMOTE_NETS is no longer read: every private address is inside, a VPN's too."""
    if getattr(db, "created", False):
        set_remote_access(db, False, "system")
    if settings.remote_nets:
        logging.getLogger("app.access").warning(
            "PRINTFARM_REMOTE_NETS is no longer used and is ignored: every private address counts as the local network")


def build_app(settings: Settings = None):
    settings = settings or load_settings()
    # A restore that has been checked and unpacked is swapped in before the database is opened
    # (app/backup.py).
    restored = apply_pending(settings.data_dir, settings.db_path, settings.key_file, settings.require_login)
    if restored:
        logging.getLogger("app.backup").warning("Restored from backup (%s)", restored.get("source_created_at"))
        if restored.get("login_mode"):  # the backup's choice was less strict, and was not used (app/backup.py)
            lm = restored["login_mode"]
            logging.getLogger("app.backup").warning("Who must log in stays %s; the backup had %s", lm["kept"], lm["backup"])
        if restored.get("access"):
            logging.getLogger("app.backup").warning("Kept from before the restore, the backup was less strict: %s",
                                                    restored["access"])
    # Safe updates (step 6): block against downgrades and a copy before migration.
    try:
        upgrade.prepare(settings.data_dir, settings.db_path, settings.key_file, build_id())
    except upgrade.SchemaTooNew as exc:
        logging.getLogger("app.upgrade").critical("%s", exc)
        # 78 (EX_CONFIG): systemd does not restart in a loop (RestartPreventExitStatus in the service file).
        raise SystemExit(EXIT_SCHEMA_TOO_NEW) from None
    db, repo, auth = open_services(settings)
    if restored and restored.get("login_mode"):
        auth.audit("system", "login_mode_kept_on_restore", None,
                   f"kept {restored['login_mode']['kept']}, backup had {restored['login_mode']['backup']}")
    if restored and restored.get("access"):
        auth.audit("system", "access_kept_on_restore", None,
                   ", ".join(f"{k}={v}" for k, v in restored["access"].items()))
    upgrade.record(db, build_id())
    access_at_start(settings, db)
    factory = AdapterFactory(repo)

    printers = repo.enabled_configs()
    sims = load_fleet(settings.sim_fleet) if settings.sim_fleet else []
    printers += sims

    def on_firmware(pid: str, fw: str) -> None:
        if repo.get(pid) is not None:
            repo.record_firmware(pid, fw)

    def on_seen(pid: str, at) -> None:
        repo.record_seen(pid, at)

    manager = StatusManager(printers, factory, on_firmware=on_firmware, on_seen=on_seen)
    manager.seed_seen(repo.seen_all())

    background = []
    for cfg in sims:
        if cfg.scenario:
            scenario, ctl = SCENARIOS[cfg.scenario], factory.controls[cfg.id]
            background.append(lambda s=scenario, c=ctl: s(c))
    jobs = JobService(db, manager, JobServiceConfig(files_dir=settings.data_dir / "files"), audit=auth.audit)
    if settings.sim_fleet:  # the demo's files in an archive that has never had any (app/adapters/sim/demo_files.py)
        seed_archive(jobs.archive, settings.sim_fleet)
    access = AccessPolicy(auth, mode=settings.require_login,
                          local_nets=settings.local_nets.split(",") if settings.local_nets else None,
                          csrf_secret=csrf_secret(settings), trust_forwarded=settings.trust_forwarded,
                          trusted_proxies=settings.trusted_proxies.split(",") if settings.trusted_proxies else None,
                          allowed_hosts=settings.allowed_hosts.split(",") if settings.allowed_hosts else None)
    return create_app(manager, auth, repo, cookie_secure=settings.cookie_secure, background=background, jobs=jobs,
                      access=access, translator=Translator(db), racks=RackRepo(db), hms=HmsCatalog(db),
                      backups=Backups(settings.data_dir, settings.db_path, settings.key_file, build_id()),
                      freeze_gc=True)


app = build_app()
