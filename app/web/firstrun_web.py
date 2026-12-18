"""The setup: five steps an administrator meets on a new farm (docs/design/first-run-and-settings.md, 2a).

Every step only writes settings that exist elsewhere in the app too, and every step can be skipped: someone who
skips them all has the app exactly as without the setup. It opens by itself once, for an administrator, on a farm
with no printers and no saved answer; "Run the setup wizard again" on Settings › About and setup opens it at any
time, starting from the settings as they are now.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.auth import now_iso
from app.i18n import LANGS, Msg
from app.web.flash import set_flash

# Decided once, at the first start of this version: "new" (no printer, simulated ones counted, and no job) or
# "existing" (it was running before, so neither the setup nor Getting started comes up by itself). Then "done" or
# "skipped" when the setup is finished or skipped. Nothing saved counts as "new".
STATE_KEY = "firstrun.state"
FARM_NAME_KEY = "farm.name"
FARM_NAME_MAX = 40
STEPS = 5
STEP_TITLES = ("firstrun.step1", "firstrun.step2", "firstrun.step3", "firstrun.step4", "firstrun.step5")
# Step 4: one question per feature, in the order a newcomer thinks of them (app/features.py has the defaults).
# Feedback (on by default) and Slicing (an add-on, Settings › Add-ons) are left out on purpose.
QUESTIONS = ("projects", "stock", "stats", "rows", "slicer_link", "power", "firmware")
NEEDS_JOBS = ("projects", "slicer_link")  # as in the Settings menu: without the job system these do nothing


def setting(db: Any, key: str) -> str:
    r = db.one("SELECT value FROM settings WHERE key = ?", (key,))
    return r["value"] if r else ""


def save(db: Any, key: str, value: str, user: str) -> None:
    db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
               "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
               "updated_by = excluded.updated_by", (key, value, now_iso(), user))


def mark_existing(db: Any, printers: int) -> None:
    """At start-up, once: a farm with printers (archived and simulated ones too) or jobs was running before this
    version, and is marked "existing", so neither the setup nor Getting started comes up after the update
    (Kvalitet, part 5, M1). Any other farm is marked "new" and is never decided again, so a new farm that adds
    printers in the setup and restarts before Done keeps its card (Kvalitet, L3). Settings › Setup still opens
    the setup."""
    if setting(db, STATE_KEY):
        return
    jobs = db.one("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'jobs'") is not None \
        and db.one("SELECT 1 FROM jobs LIMIT 1") is not None
    save(db, STATE_KEY, "existing" if printers or jobs else "new", "system")


def should_open(db: Any, user: Any, printers: int) -> bool:
    """True the first time an administrator opens a new farm: no answer saved and no printer yet, archived ones
    counted (Kvalitet, part 4, L1)."""
    return user is not None and user.has_role("admin") and printers == 0 and setting(db, STATE_KEY) in ("", "new")


HIDDEN_KEY = "getting_started.hidden"


def checklist(db: Any, configs: Any, has_jobs: bool) -> Optional[List[Dict[str, Any]]]:
    """Getting started on Status (2b): a few lines that tick themselves off, or None when all are done, an
    administrator has hidden the card, or the farm was running before this version. The checks read data that is
    there anyway. Racks are optional, so they are not on the list."""
    if setting(db, HIDDEN_KEY) or setting(db, STATE_KEY) == "existing":
        return None
    lines = [{"key": "printer", "href": "/setup?step=3", "done": len(configs) > 0}]
    if has_jobs:
        printed = db.one("SELECT 1 FROM jobs WHERE outcome = 'FINISHED' LIMIT 1") is not None
        lines.append({"key": "print", "href": "/files", "done": printed})
    users = db.one("SELECT COUNT(*) AS n FROM users WHERE active = 1")["n"]
    lines.append({"key": "people", "href": "/admin/users", "done": users > 1})
    return None if all(x["done"] for x in lines) else lines


def register(app: Any, *, db: Any, require: Callable, render: Callable, features: Any,
             auth: Any, access: Any, printers: Callable[[], List[str]], lang_switch: Callable[[], List[str]],
             lang_switch_key: str, form_with_csrf: Callable, audit: Callable, farm: Dict[str, str],
             has_jobs: bool, access_ctx: Callable[[Request], Dict[str, Any]],
             stats_started: Callable[[str], None] = lambda user: None) -> None:

    def step_of(raw: str) -> int:
        try:
            return min(max(int(raw), 1), STEPS)
        except ValueError:
            return 1

    def asked_now() -> List[str]:
        """The features step asks what the Features page lists: a hidden feature only while it is on or previewed."""
        return [q for q in QUESTIONS if (has_jobs or q not in NEEDS_JOBS) and features.listed(q)]

    @app.get("/setup", response_class=HTMLResponse)
    async def setup_page(request: Request, step: str = "1") -> HTMLResponse:
        s = require(request, "admin")
        n = step_of(step)
        ident = getattr(request.state, "ident", None)
        names = printers()
        return render(request, "firstrun.html", s, step=n, steps=STEPS, step_titles=STEP_TITLES, farm_name=farm.get("name", ""),
                      switch=lang_switch(), langs=LANGS, printers=names[:12], printer_count=len(names),
                      questions=[(q, features.on(q)) for q in asked_now()],
                      acc=access_ctx(request), admins=auth.active_admins(),
                      anonymous=bool(ident and ident.anonymous), slicing_on=features.on("slicing"),
                      has_jobs=has_jobs, state=setting(db, STATE_KEY))

    @app.post("/setup/1")
    async def setup_welcome(request: Request) -> Response:
        s = require(request, "admin")
        f = await form_with_csrf(request, s)
        name = " ".join(f.get("farm_name", "").split())[:FARM_NAME_MAX]
        save(db, FARM_NAME_KEY, name, s.user.username)
        farm["name"] = name
        picked = {str(v) for v in (await request.form()).getlist("langs")}
        codes = [c for c in LANGS if c in picked]
        save(db, lang_switch_key, ",".join(codes) if len(codes) >= 2 else "", s.user.username)
        audit(request, s, "setup_welcome", None, name or "-")
        return RedirectResponse("/setup?step=2", status_code=303)

    @app.post("/setup/4")
    async def setup_features(request: Request) -> Response:
        s = require(request, "admin")
        f = await form_with_csrf(request, s)
        asked = asked_now()
        # Switching Statistics off deletes every statistic, so that is done under Settings › Features, which asks
        # first; here it is only switched on (operator 2026-12-09).
        if features.on("stats"):
            asked = [q for q in asked if q != "stats"]
        changed = [q for q in asked if features.set(q, f.get(q) == "1", s.user.username)]
        if "stats" in changed:
            stats_started(s.user.username)
        if changed:
            audit(request, s, "features", None, ",".join(changed))
        return RedirectResponse("/setup?step=5", status_code=303)

    @app.post("/getting-started/hide")
    async def getting_started_hide(request: Request) -> Response:
        """Hide the Getting started card on Status for the whole farm (it can come back from Settings › Setup)."""
        s = require(request, "admin")
        await form_with_csrf(request, s)
        save(db, HIDDEN_KEY, "1", s.user.username)
        audit(request, s, "getting_started_hidden")
        return RedirectResponse("/", status_code=303)

    @app.post("/setup/finish")
    async def setup_finish(request: Request) -> Response:
        """Done (from step 5) or Skip all (from any step). Either way the setup no longer opens by itself."""
        s = require(request, "admin")
        f = await form_with_csrf(request, s)
        done = f.get("how") == "done"
        if done or setting(db, STATE_KEY) != "done":
            save(db, STATE_KEY, "done" if done else "skipped", s.user.username)
        if done:  # Getting started comes back after the setup is run again (Kvalitet, part 5, L1)
            db.execute("DELETE FROM settings WHERE key = ?", (HIDDEN_KEY,))
        audit(request, s, "setup_done" if done else "setup_skipped")
        resp = RedirectResponse("/", status_code=303)
        return set_flash(resp, Msg("firstrun.flash_done")) if done else resp
