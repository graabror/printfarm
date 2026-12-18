"""The Settings round of 1.0.16 (operator 2026-12-09): Statistics as a feature that collects nothing while off and
is deleted after a question, Settings › Statistics, Notifications as one feature, the setup wizard on About and setup,
sections that fold with a sub-menu, and the Slicing page."""
from __future__ import annotations

import re
import time

from fastapi.testclient import TestClient

from app.domain.stats import PrintStats
from app.features import Features
from tests.conftest import csrf_of, login
from tests.test_web import build


def _iso(t: float) -> str:
    from datetime import datetime, timezone
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")


def _print(db, ended: float, pid: str = "p1s") -> None:
    db.execute("INSERT INTO prints (printer_id, printer_name, model, job_name, started_at, ended_at, outcome, "
               "error_codes, source) VALUES (?,?,?,?,?,?,?,?,?)",
               (pid, pid, "P1S", "x", _iso(ended - 600), _iso(ended), "FINISHED", "[]", "live"))


def _count(db) -> int:
    return db.one("SELECT COUNT(*) AS n FROM prints")["n"]


def _save(c, **on):
    page = c.get("/admin/features").text
    return c.post("/admin/features", data={"csrf": csrf_of(page), **{k: "1" for k, v in on.items() if v}},
                  follow_redirects=False)


class _Views:
    def __init__(self) -> None:
        self.state = "IDLE"

    def views(self):
        k = lambda v: {"known": True, "value": v}
        return [{"id": "p1s", "name": "1-01", "model": "P1S", "connection": "CONNECTED",
                 "fields": {"state": k(self.state), "errors": k([]), "job_name": k("kube")}}]

    briefs = views  # the short view the statistics read since the performance round


def test_statistics_off_collects_nothing(services):
    f = Features(services.db)
    mgr = _Views()
    st = PrintStats(services.db, mgr, on=lambda: f.on("stats"))
    for state in ("IDLE", "PRINTING", "FINISHED"):
        mgr.state = state
        st.observe()
    assert _count(services.db) == 0  # off in a new installation
    f.set("stats", True, "admin")
    st.started("admin")
    for state in ("IDLE", "PRINTING", "FINISHED"):
        mgr.state = state
        st.observe()
    assert _count(services.db) == 1
    # A print that started while it was off is not counted when it ends after it is switched on
    f.set("stats", False, "admin")
    mgr.state = "PRINTING"
    st.observe()
    f.set("stats", True, "admin")
    mgr.state = "FINISHED"
    st.observe()
    assert _count(services.db) == 1


def test_switching_statistics_off_asks_first_then_deletes_them_all(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        assert _save(c, stats=True).status_code == 303
        for i in range(3):
            _print(services.db, time.time() - i * 3600)
        r = _save(c)  # Statistics unticked: the page asks, nothing is saved yet
        assert r.status_code == 200 and "Switch Statistics off?" in r.text and "(3 prints)" in r.text
        assert Features(services.db).on("stats") and _count(services.db) == 3
        r = c.post("/admin/features", data={"csrf": csrf_of(r.text), "delete_stats": "1"}, follow_redirects=False)
        assert r.status_code == 303 and not Features(services.db).on("stats") and _count(services.db) == 0
        log = [r["action"] for r in services.db.all("SELECT action FROM audit_log")]
        assert "stats_purged" in log
        # Switched on again, it counts from now: nothing is rebuilt from the log
        assert _save(c, stats=True).status_code == 303
        assert services.db.one("SELECT 1 FROM settings WHERE key = 'stats.backfilled'")
        assert c.get("/stats").status_code == 200


def test_statistics_settings_keep_and_delete_older_after_a_question(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        assert c.get("/settings/statistics").status_code == 404  # the feature is off
        _save(c, stats=True)
        page = c.get("/settings/statistics").text
        assert 'id="keep"' in page and 'id="delete"' in page and "Delete all" not in page
        now = time.time()
        _print(services.db, now - 40 * 86400)
        _print(services.db, now - 35 * 86400)
        _print(services.db, now - 2 * 86400)
        r = c.post("/settings/statistics/keep", data={"csrf": csrf_of(page), "days": "120"}, follow_redirects=False)
        assert r.status_code == 303
        assert services.db.one("SELECT value FROM settings WHERE key = 'stats.keep_days'")["value"] == "120"
        r = c.post("/settings/statistics/delete-older", data={"csrf": csrf_of(page), "days": "30"})
        assert r.status_code == 200 and "This deletes 2 prints" in r.text and _count(services.db) == 3
        r = c.post("/settings/statistics/delete-older", data={"csrf": csrf_of(page), "days": "30", "confirm": "1"},
                   follow_redirects=False)
        assert r.status_code == 303 and "deleted=2" in r.headers["location"] and _count(services.db) == 1
        r = c.post("/settings/statistics/delete-older", data={"csrf": csrf_of(page), "days": "30"})
        assert "Nothing was deleted" in r.text
        assert c.post("/settings/statistics/delete-older", data={"csrf": "x", "days": "1", "confirm": "1"}).status_code == 403
        assert _count(services.db) == 1
        # The Statistics page links here; the storage form is no longer on it
        stats = c.get("/stats").text
        assert 'href="/settings/statistics"' in stats and "/stats/purge" not in stats


def test_statistics_settings_are_for_administrators(clock, services):
    m, f, app = build(clock, services)
    Features(services.db).set("stats", True, "admin")
    with TestClient(app) as c:
        login(c, "leser", "viewer-passord-123")
        assert c.get("/settings/statistics", follow_redirects=False).status_code in (303, 403)
        assert c.post("/settings/statistics/delete-older", data={"days": "1", "confirm": "1"},
                      follow_redirects=False).status_code in (303, 403)


def test_notifications_are_one_page_and_always_there(clock, services):
    """A normal setting since 2026-12-18 (operator), not a feature: under Administration, never "not found"."""
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        assert 'id="notify"' not in c.get("/settings").text  # no longer on General
        assert 'name="notify"' not in c.get("/admin/features").text
        page = c.get("/settings/notify").text
        assert 'id="mine"' in page and 'id="shared"' in page  # both sections, for an administrator
        assert 'action="/settings/notify"' in page and 'action="/admin/notify"' in page
        r = c.get("/admin/notify", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/settings/notify#shared"
        r = c.post("/admin/notify", data={"csrf": csrf_of(page), "url": "ftp://x", "fmt": "json"})
        assert r.status_code == 400 and 'id="shared"' in r.text
        r = c.post("/settings/notify", data={"csrf": csrf_of(page), "url": "", "fmt": "json"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/settings/notify#mine"


def _receivers(db):
    import json
    return {r["key"]: json.loads(r["value"]).get("enabled", True)
            for r in db.all("SELECT key, value FROM settings WHERE key LIKE 'notify.%'")}


def test_a_farm_that_had_notifications_off_keeps_its_receivers_quiet(services):
    """Operator 2026-12-18: once Notifications is no longer a feature, a farm that had it off must not start
    sending. Off is a saved "0", or nothing saved on an installation from 1.0.16 on; nothing saved on an older one
    means it was on. The rule runs once, and never decrypts a receiver."""
    from app.domain.notify import SHARED, Notifier, Target, retire_notify_feature
    from app.i18n import Translator
    from tests.conftest import Services

    def farm(feature, defaults):
        svc = Services()
        n = Notifier(svc.db, Translator(svc.db), box=svc.box)
        n.save(SHARED, Target(url="http://10.1.1.1/hook"), "admin")
        n.save("1", Target(url="http://ntfy.lan/a", fmt="ntfy", enabled=False), "admin")
        if feature is not None:
            svc.db.execute("INSERT INTO settings (key, value, updated_at) VALUES ('feature.notify', ?, 't')", (feature,))
        if defaults:
            svc.db.execute("INSERT INTO settings (key, value, updated_at) VALUES ('features.defaults', '1.0.16', 't')")
        svc.box.open = lambda b: (_ for _ in ()).throw(AssertionError("decrypted"))
        return svc

    for feature, defaults, off in (("0", True, 1), (None, True, 1), ("1", True, 0), (None, False, 0)):
        svc = farm(feature, defaults)
        assert retire_notify_feature(svc.db) == off, (feature, defaults)
        assert _receivers(svc.db)["notify.shared"] is (off == 0) and _receivers(svc.db)["notify.user.1"] is False
        svc.db.execute("UPDATE settings SET value = '1' WHERE key = 'feature.notify'")
        assert retire_notify_feature(svc.db) == 0  # once only


def test_the_rule_runs_at_start_before_the_features_defaults(tmp_path):
    """An installation from before 1.0.16 that had saved nothing had Notifications on: it must stay on, even
    though the features' defaults are saved at the same start."""
    from app.adapters.registry import AdapterFactory
    from app.db import Database
    from app.domain.manager import StatusManager
    from app.domain.notify import SHARED_KEY
    from app.web.app import create_app
    from tests.conftest import Services
    path = str(tmp_path / "printfarm.db")
    Database(path).close()  # made by an earlier version
    svc = Services(path)
    svc.db.execute("INSERT INTO settings (key, value, updated_at) VALUES (?, ?, 't')",
                   (SHARED_KEY, '{"fmt": "json", "url": "http://10.1.1.1/h", "enabled": true}'))
    assert not svc.db.created
    create_app(StatusManager([], AdapterFactory(svc.repo)), svc.auth, svc.repo, start_manager=False)
    assert _receivers(svc.db)["notify.shared"] is True
    assert svc.db.one("SELECT 1 FROM settings WHERE key = 'features.defaults'")


def test_the_setup_wizard_is_a_button_on_about_and_setup(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        page = c.get("/about").text
        assert "About and setup" in page and 'action="/setup"' in page
        assert "Run the setup wizard again" in page and "What you have set up is kept" in page
        assert 'data-confirm="' in page
        menu = re.search(r'<nav class="settings-nav".*?</nav>', page, re.S).group(0)
        assert 'href="/setup"' not in menu
        assert c.get("/setup").status_code == 200
    with TestClient(app) as c:
        login(c, "leser", "viewer-passord-123")
        assert 'action="/setup"' not in c.get("/about").text


def test_the_wizard_never_switches_statistics_off(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        Features(services.db).set("stats", True, "admin")
        page = c.get("/setup?step=4").text
        assert 'id="fr-stats-off"' in page
        c.post("/setup/4", data={"csrf": csrf_of(page)}, follow_redirects=False)
        assert Features(services.db).on("stats")


def test_texts_show_the_english_text_first_and_the_key_second(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        _save(c, texts=True)
        page = c.get("/admin/translations?q=photo_alt").text
        row = re.search(r"<tbody>.*?</tbody>", page, re.S).group(0)
        assert row.index("The creator, in green alien sunglasses") < row.index("about.photo_alt")
        assert '<td><code>about.photo_alt</code></td>' not in row


def test_the_sections_of_a_settings_page_fold(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        _save(c, stats=True, notify=True)
        for path in ("/settings/statistics", "/settings/notify"):
            page = c.get(path).text
            assert len(re.findall(r'<details class="panel narrow fold-sec" id="\w+" data-section open>', page)) == 2, path
