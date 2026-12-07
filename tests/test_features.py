"""Settings › Features: parts of the app an administrator switches on or off. Off means hidden, not deleted."""
from __future__ import annotations

import re

from fastapi.testclient import TestClient

from app.features import FEATURES, Features
from tests.conftest import csrf_of, login
from tests.test_web import build

ON_BY_DEFAULT = {"stock", "stats", "slicing", "feedback"}
PAGES = {"stock": "/stock", "stats": "/stats", "firmware": "/firmware", "power": "/admin/power"}


def _save(c, **on):
    page = c.get("/admin/features").text
    r = c.post("/admin/features", data={"csrf": csrf_of(page), **{k: "1" for k, v in on.items() if v}},
               follow_redirects=False)
    assert r.status_code == 303
    return r


def test_what_an_installation_shows_today_stays_on(services):
    f = Features(services.db)
    assert {n for n, on in f.all().items() if on} == ON_BY_DEFAULT == {n for n, on in FEATURES.items() if on}
    assert f.set("stock", False, "admin") and not f.set("stock", False, "admin")  # the second changes nothing
    assert not f.on("stock") and f.on("stats")


def test_the_feedback_button_keeps_its_old_setting(services):
    services.db.execute("INSERT INTO settings (key, value, updated_at) VALUES ('feedback.enabled', 'off', 't')")
    f = Features(services.db)
    assert not f.on("feedback")
    f.set("feedback", True, "admin")
    assert services.db.one("SELECT value FROM settings WHERE key = 'feedback.enabled'")["value"] == "on"


def test_a_feature_that_is_off_is_out_of_the_menus_and_answers_not_found(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        home = c.get("/").text
        assert 'href="/stock"' in home and 'href="/stats"' in home and 'id="feedbackBtn"' in home
        assert c.get("/stock").status_code == 200 and c.get("/stats").status_code == 200
        assert c.get("/firmware").status_code == 404 and c.get("/admin/power").status_code == 404
        _save(c, firmware=True, power=True)  # everything else unticked: off
        home = c.get("/").text
        assert 'href="/stock"' not in home and 'href="/stats"' not in home and 'id="feedbackBtn"' not in home
        menu = re.search(r'<nav class="settings-nav".*?</nav>', c.get("/settings").text, re.S).group(0)
        assert 'href="/firmware"' in menu and 'href="/admin/power"' in menu and 'href="/admin/slicer"' not in menu
        for name, path in PAGES.items():
            assert c.get(path).status_code == (200 if name in ("firmware", "power") else 404), path
        assert c.get("/stock/export.csv").status_code == 404 and c.get("/admin/slicer").status_code == 404
        assert c.post("/stock/add", data={}).status_code == 404  # not only the page: every address of the feature
        assert c.get("/stockholm").status_code == 404 and c.get("/").status_code == 200  # no other address is touched
        log = [r["action"] + ":" + (r["target"] or "") for r in services.db.all("SELECT action, target FROM audit_log")]
        assert "feature_changed:stock" in log and "feature_changed:firmware" in log
        _save(c, stock=True, stats=True, slicing=True, feedback=True)
        assert c.get("/stock").status_code == 200 and c.get("/firmware").status_code == 404


def test_what_a_feature_has_stored_is_there_when_it_comes_back(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        services.db.execute("INSERT INTO settings (key, value, updated_at) VALUES ('stats.keep_days', '77', 't')")
        before = services.db.one("SELECT COUNT(*) AS n FROM sqlite_master")["n"]
        _save(c)  # everything off
        _save(c, **{n: True for n in ON_BY_DEFAULT})
        assert services.db.one("SELECT value FROM settings WHERE key = 'stats.keep_days'")["value"] == "77"
        assert services.db.one("SELECT COUNT(*) AS n FROM sqlite_master")["n"] == before


def test_slicing_off_closes_slicing_however_the_service_is_set_up(services):
    from app.domain.slicing import SliceService, SlicerClient, SlicerConfig
    f = Features(services.db)
    sl = SliceService(services.db, None, SlicerClient(SlicerConfig("http://slicer.test")), vendor_of=lambda m: None,
                      feature_on=lambda: f.on("slicing"))
    assert sl.enabled
    f.set("slicing", False, "admin")
    assert not sl.enabled
    f.set("slicing", True, "admin")
    assert sl.enabled


def test_only_an_administrator_sees_and_saves_the_page(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c, "leser", "viewer-passord-123")
        assert c.get("/admin/features", follow_redirects=False).status_code in (303, 403)
        assert c.post("/admin/features", data={}, follow_redirects=False).status_code in (303, 403)
    assert Features(services.db).on("stock")


def test_every_feature_has_its_texts():
    import json
    from pathlib import Path
    for lang in ("en", "nb", "uk"):
        d = json.loads((Path(__file__).parent.parent / "app" / "web" / "i18n" / f"{lang}.json").read_text("utf-8"))
        for name in FEATURES:
            assert d.get(f"features.{name}") and d.get(f"features.{name}_help"), (lang, name)
