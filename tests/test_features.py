"""Settings › Features: parts of the app an administrator switches on or off. Off means hidden, not deleted,
except Statistics, which is deleted after a question (operator 2026-12-09). Layout B: a feature that is on and has
settings gets its own page in the Settings menu."""
from __future__ import annotations

import json
import re

from fastapi.testclient import TestClient

from app.db import Database
from app.features import BY_NAME, DEFAULTS_KEY, DEFAULTS_VERSION, FEATURES, REGISTRY, Feature, Features, SettingsPage
from tests.conftest import csrf_of, features_on, login
from tests.test_web import build
from tests.test_web_jobs import web  # noqa: F401  (fixture)

# A new installation (operator 2026-12-09): camera on the tiles on, Slicing only with a slicer, the rest off
ON_IN_A_NEW_INSTALL = {"camera_tiles"}
# What an installation from before 1.0.16 showed with nothing saved: it keeps all of it
ON_BEFORE = {"stock", "stats", "slicing", "feedback", "texts", "floor_map", "camera_tiles"}
PAGES = {"stock": "/stock", "stats": "/stats", "firmware": "/firmware", "power": "/admin/power",
         "texts": "/admin/translations", "floor_map": "/api/floor"}


def _save(c, **on):
    page = c.get("/admin/features").text
    r = c.post("/admin/features", data={"csrf": csrf_of(page), "delete_stats": "1",
                                        **{k: "1" for k, v in on.items() if v}}, follow_redirects=False)
    assert r.status_code == 303
    return r


def _menu(c, path="/settings"):
    return re.search(r'<nav class="settings-nav".*?</nav>', c.get(path).text, re.S).group(0)


def test_a_new_installation_gets_the_new_defaults(services):
    f = Features(services.db)
    assert services.db.created
    assert f.keep_what_was_on(new_install=True) == []
    assert {n for n, on in f.all().items() if on} == ON_IN_A_NEW_INSTALL
    assert f.set("stock", True, "admin") and not f.set("stock", True, "admin")  # the second changes nothing
    assert f.on("stock") and not f.on("stats")


def test_slicing_is_on_in_a_new_installation_only_with_a_slicer(services):
    there = {"v": False}
    f = Features(services.db, has_slicer=lambda: there["v"])
    assert not f.on("slicing")
    there["v"] = True
    assert f.on("slicing")
    f.set("slicing", False, "admin")  # a choice that is saved wins
    assert not f.on("slicing")


def test_an_installation_from_before_keeps_what_it_had_on(tmp_path):
    path = tmp_path / "printfarm.db"
    Database(path).close()  # made by an earlier version
    db = Database(path)
    assert not db.created
    db.execute("INSERT INTO settings (key, value, updated_at) VALUES ('feature.stock', '0', 't')")  # chosen before
    f = Features(db)
    saved = f.keep_what_was_on(new_install=db.created)
    assert "stock" not in saved and "stats" in saved
    assert {n for n, on in f.all().items() if on} == ON_BEFORE - {"stock"}
    assert db.one("SELECT value FROM settings WHERE key = 'feedback.enabled'")["value"] == "on"
    # Once only: a choice made afterwards is never overwritten at the next start
    f.set("stats", False, "admin")
    assert Features(db).keep_what_was_on(new_install=False) == [] and not Features(db).on("stats")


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
        assert 'href="/stock"' not in home and 'href="/stats"' not in home and 'id="feedbackBtn"' not in home
        for path in PAGES.values():
            assert c.get(path).status_code == 404, path
        features_on(services.db, "firmware")  # hidden (HIDDEN): only a farm that has it on gets it listed
        _save(c, stock=True, stats=True, feedback=True, firmware=True, power=True, texts=True, floor_map=True)
        home = c.get("/").text
        assert 'href="/stock"' in home and 'href="/stats"' in home and 'id="feedbackBtn"' in home
        for path in PAGES.values():
            assert c.get(path).status_code == 200, path
        _save(c, firmware=True, power=True)  # everything else unticked: off
        menu = _menu(c)
        assert 'href="/firmware"' in menu and 'href="/admin/power"' in menu and 'href="/admin/slicer"' not in menu
        for name, path in PAGES.items():
            assert c.get(path).status_code == (200 if name in ("firmware", "power") else 404), path
        assert c.get("/stock/export.csv").status_code == 404 and c.get("/admin/slicer").status_code == 404
        assert c.post("/stock/add", data={}).status_code == 404  # not only the page: every address of the feature
        assert c.get("/stockholm").status_code == 404 and c.get("/").status_code == 200  # no other address is touched
        log = [r["action"] + ":" + (r["target"] or "") for r in services.db.all("SELECT action, target FROM audit_log")]
        assert "feature_changed:stock" in log and "feature_changed:power" in log


def test_layout_b_a_feature_that_is_on_gets_its_page_in_the_group_of_its_task(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        menu = _menu(c)
        assert "Administration</p>" in menu and 'href="/admin/features"' in menu
        assert 'href="/settings/statistics"' not in menu and 'href="/admin/translations"' not in menu
        assert 'href="/setup"' not in menu  # the setup wizard is a button on About and setup (item 25)
        _save(c, stats=True, texts=True)
        menu = _menu(c)
        group = menu[menu.index("Administration</p>"):]
        for href in ("/admin/features", "/settings/statistics", "/settings/notify", "/admin/translations"):
            assert f'href="{href}"' in group, href
        page = c.get("/admin/features").text
        assert 'href="/settings/statistics"' in page  # the overview links to the page of a feature that is on
        assert 'href="/admin/power"' not in page


def test_adding_a_feature_is_one_entry(clock, services, monkeypatch):
    """The Start rules thread adds Power circuits this way; the menu, the gate and the page follow by themselves."""
    import app.web.settings_menu as sm
    extra = Feature("demo_feature", "admin", new=True, before=False, paths=("/admin/demo-feature",),
                    page=SettingsPage("/admin/demo-feature", "features.title"))
    monkeypatch.setattr("app.features.REGISTRY", REGISTRY + [extra])
    monkeypatch.setattr("app.web.settings_menu.REGISTRY", REGISTRY + [extra])
    monkeypatch.setitem(BY_NAME, "demo_feature", extra)
    f = Features(services.db)
    assert f.on("demo_feature") and f.for_path("/admin/demo-feature/x") == "demo_feature"
    pages = [p.href for p in sm._features("features.group.admin")]  # its group on the Features page
    assert "/admin/demo-feature" in pages


def test_what_a_feature_has_stored_is_there_when_it_comes_back(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        services.db.execute("INSERT INTO settings (key, value, updated_at) VALUES ('stock.x', '77', 't')")
        before = services.db.one("SELECT COUNT(*) AS n FROM sqlite_master")["n"]
        _save(c, stock=True)
        _save(c)  # everything off
        _save(c, stock=True)
        assert services.db.one("SELECT value FROM settings WHERE key = 'stock.x'")["value"] == "77"
        assert services.db.one("SELECT COUNT(*) AS n FROM sqlite_master")["n"] == before


def test_switching_slicing_on_without_a_slicer_shows_how_to_get_one(tmp_path):
    from tests.test_web_jobs import web as make_web
    svc, factory, jobs, c, _ = make_web.__wrapped__(tmp_path) if hasattr(make_web, "__wrapped__") else make_web(tmp_path)
    with c:
        login(c)
        page = c.get("/admin/features").text
        assert 'name="slicing" value="1" ' in page and "no slicer yet" not in page  # off: no slicer here
        _save(c, slicing=True)
        page = c.get("/admin/features").text
        assert "no slicer yet" in page and 'href="/admin/addons"' in page
        slicer = c.get("/admin/slicer").text
        assert 'href="/admin/addons"' in slicer


def test_slicing_off_closes_slicing_however_the_service_is_set_up(services):
    from app.domain.slicing import SliceService, SlicerClient, SlicerConfig
    f = Features(services.db)
    f.set("slicing", True, "admin")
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
        assert c.post("/admin/features", data={"stock": "1"}, follow_redirects=False).status_code in (303, 403)
    assert not Features(services.db).on("stock")


def test_the_floor_map_and_the_camera_on_the_tiles_follow_their_switches(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        home = c.get("/").text
        assert 'data-floor-map="0"' in home and 'data-cam-tiles="1"' in home
        assert 'data-view="map"' not in home and 'data-wall="map"' not in home
        _save(c, floor_map=True)
        home = c.get("/").text
        assert 'data-floor-map="1"' in home and 'data-cam-tiles="0"' in home and 'data-view="map"' in home


def test_off_means_hidden_says_statistics_is_the_exception():
    import app.features
    assert "Statistics" in app.features.__doc__
    import json
    from pathlib import Path
    en = json.loads((Path(__file__).parent.parent / "app" / "web" / "i18n" / "en.json").read_text("utf-8"))
    assert "keeps its data" in en["features.intro"]
    assert "deletes" in en["features.stats_help"]
    assert "add-on" in en["features.slicing_help"]


def test_every_feature_has_its_texts():
    """In English; Ukrainian comes in the translation round (scripts/release_check.py checks it)."""
    import json
    from pathlib import Path
    d = json.loads((Path(__file__).parent.parent / "app" / "web" / "i18n" / "en.json").read_text("utf-8"))
    for name in FEATURES:
        assert d.get(f"features.{name}") and d.get(f"features.{name}_help"), name
    assert "power_circuits" not in FEATURES or BY_NAME["power_circuits"].new is False


# --- a setup file from before 1.0.16 (quality review 2026-12-09, M1) ------------------------------------
def _setup_file(settings, app_version):
    import json as _json

    from app import setup_io
    return setup_io.parse(_json.dumps({"format": setup_io.FORMAT, "format_version": setup_io.FORMAT_VERSION,
                                       "app_version": app_version, "settings": settings, "printers": []}).encode())


def test_a_setup_file_from_1015_keeps_what_was_on_in_a_new_installation():
    from app import setup_io
    from tests.conftest import Services
    new = Services()
    Features(new.db).keep_what_was_on(new_install=True)
    target = {"key": "notify.shared", "value": json.dumps({"kind": "ntfy", "events": ["done"]})}
    data = _setup_file([target, {"key": "feature.projects", "value": "1"}, {"key": "feedback.enabled", "value": "off"}],
                       "1.0.15+abc123")
    preview = setup_io.preview(new.db, data)
    assert "feature.stats" in preview["sections"]["settings"]["new"]
    setup_io.apply(new.db, new.box, data, user="admin")
    got = Features(new.db).all()
    # The old defaults for what the file says nothing about, and what it says for the rest
    for f in REGISTRY:
        if f.name not in ("projects", "feedback"):
            assert got[f.name] is f.before, f.name
    assert got["stats"] and got["stock"] and got["texts"]
    assert got["projects"] is True and got["feedback"] is False


def test_a_setup_file_from_1016_is_taken_as_it_is():
    from app import setup_io
    from tests.conftest import Services
    new = Services()
    Features(new.db).keep_what_was_on(new_install=True)
    data = _setup_file([{"key": DEFAULTS_KEY, "value": DEFAULTS_VERSION}, {"key": "feature.stats", "value": "1"}],
                       "1.0.16+def456")
    setup_io.apply(new.db, new.box, data, user="admin")
    got = Features(new.db).all()
    assert got["stats"] is True and got["texts"] is False and got["stock"] is False
    # A file with the printers alone changes no feature
    setup_io.apply(new.db, new.box, _setup_file([], "1.0.14"), user="admin")
    assert Features(new.db).all() == got


def test_slicing_and_rows_addresses_answer_not_found_while_off(web):
    """Quality review 2026-12-09, L1: these three were reachable with their feature off."""
    from tests.conftest import features_on
    svc, factory, jobs, c, tmp = web
    with c:
        login(c)
        csrf = csrf_of(c.get("/files").text)
        assert c.post("/files/1/slice", data={"csrf": "x", "targets": "CORE One|0.4"}).status_code == 404
        assert c.get("/slicing/resolve?t=x").status_code == 404
        assert c.post("/admin/rows", data={"csrf": csrf, "do": "create", "name": "A"}).status_code == 404
        features_on(svc.db, "slicing", "rows")
        assert c.post("/files/1/slice", data={"csrf": "x", "targets": "CORE One|0.4"}).status_code == 403
        assert c.get("/slicing/resolve?t=x").status_code == 200
        assert c.post("/admin/rows", data={"csrf": csrf, "do": "create", "name": "A"},
                      follow_redirects=False).status_code == 303


# --- groups and hidden, unfinished features (operator 2026-12-18) ----------------------------------------
from app.features import GROUPS, HIDDEN, preview_from_env  # noqa: E402


def _listed(page):
    return re.findall(r'<input type="checkbox" name="([a-z_]+)"', page)


def _groups(page):
    return re.findall(r'<h3 id="fg-([a-z]+)">', page)


def test_the_features_page_shows_four_groups_in_order():
    assert GROUPS == ("production", "display", "printers", "admin")
    by_group = {g: [f.name for f in REGISTRY if f.group == g] for g in GROUPS}
    assert by_group == {"production": ["stock", "slicing", "projects", "slicer_link", "records"],
                        "display": ["camera_tiles", "floor_map", "rows", "stats"],
                        "printers": ["power", "power_circuits", "firmware"],
                        "admin": ["texts", "feedback"]}
    # The registry is in group order, so the Settings menu (which follows it) never mixes groups
    assert [f.group for f in REGISTRY] == sorted((f.group for f in REGISTRY), key=GROUPS.index)
    import json
    from pathlib import Path
    en = json.loads((Path(__file__).parent.parent / "app" / "web" / "i18n" / "en.json").read_text("utf-8"))
    assert all(en.get(f"features.group.{g}") for g in GROUPS) and en.get("features.preview")
    assert set(HIDDEN) == {"records", "firmware", "power_circuits"}


def test_the_page_lists_the_groups_with_their_features(web):
    svc, factory, jobs, c, tmp = web
    with c:
        login(c)
        page = c.get("/admin/features").text
        assert _groups(page) == list(GROUPS)
        assert _listed(page) == ["stock", "slicing", "projects", "slicer_link", "camera_tiles", "floor_map", "rows",
                                 "stats", "power", "texts", "feedback"]
        assert "Preview" not in page


def test_a_hidden_feature_that_is_off_is_not_offered_and_answers_not_found(web):
    svc, factory, jobs, c, tmp = web
    with c:
        login(c)
        page = c.get("/admin/features").text
        for name in HIDDEN:
            assert f'name="{name}"' not in page, name
        # A save that names them anyway changes nothing: only what the page lists is read
        r = c.post("/admin/features", data={"csrf": csrf_of(page), "records": "1", "firmware": "1",
                                            "power_circuits": "1"}, follow_redirects=False)
        assert r.status_code == 303
        assert not any(Features(svc.db).on(n) for n in HIDDEN)
        for path in ("/records", "/firmware", "/admin/power-circuits", "/settings/records"):
            assert c.get(path).status_code == 404, path
        menu = _menu(c)
        assert 'href="/firmware"' not in menu and 'href="/admin/power-circuits"' not in menu
        wizard = c.get("/setup?step=4").text
        assert 'name="firmware"' not in wizard


def test_a_hidden_feature_saved_on_keeps_working_until_it_is_switched_off(web):
    svc, factory, jobs, c, tmp = web
    with c:
        login(c)
        features_on(svc.db, "firmware", "records")
        page = c.get("/admin/features").text
        assert 'name="firmware"' in page and 'name="records"' in page and 'name="power_circuits"' not in page
        assert "Preview" not in page  # on already: no mark
        assert c.get("/firmware").status_code == 200 and c.get("/records").status_code == 200
        assert 'href="/firmware"' in _menu(c)
        assert 'name="firmware"' in c.get("/setup?step=4").text
        # Switched off on the page (records left ticked): saved off, and then it is gone from the page
        r = c.post("/admin/features", data={"csrf": csrf_of(page), "records": "1"}, follow_redirects=False)
        assert r.status_code == 303
        f = Features(svc.db)
        assert not f.on("firmware") and f.on("records")
        assert c.get("/firmware").status_code == 404
        page = c.get("/admin/features").text
        assert 'name="firmware"' not in page and 'name="records"' in page


def test_printfarm_preview_shows_a_hidden_feature_with_a_mark(tmp_path, monkeypatch):
    monkeypatch.setenv("PRINTFARM_PREVIEW", " Firmware, power_circuits ,")
    svc, factory, jobs, c, tmp = _web(tmp_path)  # made after the variable is set: the app reads it at start
    with c:
        login(c)
        page = c.get("/admin/features").text
        assert 'name="firmware"' in page and 'name="power_circuits"' in page and 'name="records"' not in page
        assert page.count('class="chip feat-preview"') == 2
        assert c.get("/firmware").status_code == 404  # shown, but still off until it is switched on
        assert c.post("/admin/features", data={"csrf": csrf_of(page), "firmware": "1"},
                      follow_redirects=False).status_code == 303
        assert c.get("/firmware").status_code == 200


def _web(tmp_path):
    """The `web` fixture of tests/test_web_jobs.py, made here so an environment variable is set before it."""
    import tests.test_web_jobs as wj
    svc = wj.Services(str(tmp_path / "db.sqlite3"))
    factory = wj.AdapterFactory()
    manager = wj.StatusManager([wj.PRUSA], factory, backoff=wj.FAST, watchdog_interval_s=0.05)
    jobs = wj.JobService(svc.db, manager, wj.JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                         audit=svc.auth.audit)
    return svc, factory, jobs, TestClient(wj.create_app(manager, svc.auth, svc.repo, jobs=jobs)), tmp_path


def test_unknown_preview_names_are_ignored_with_one_log_line(caplog):
    import logging
    with caplog.at_level(logging.WARNING, logger="app.features"):
        assert preview_from_env("records,stock,nonsense, ") == frozenset({"records"})
    lines = [r for r in caplog.records if "PRINTFARM_PREVIEW" in r.getMessage()]
    assert len(lines) == 1 and "stock, nonsense" in lines[0].getMessage()
    caplog.clear()
    assert preview_from_env("") == frozenset() and not caplog.records


def test_start_rules_points_to_power_circuits_only_when_the_features_page_offers_them(web):
    """Quality review 2026-12-18 (Low): the hint "Switch them on under Features" was a dead end while the
    feature is hidden."""
    svc, factory, jobs, c, tmp = web
    with c:
        login(c)
        page = c.get("/admin/start-rules").text
        assert "Power circuits are switched off" not in page and 'href="/admin/power-circuits"' not in page
        c.app.state.features.preview = frozenset({"power_circuits"})  # as with PRINTFARM_PREVIEW=power_circuits
        page = c.get("/admin/start-rules").text
        assert "Power circuits are switched off" in page and 'href="/admin/features"' in page
        c.app.state.features.preview = frozenset()
        features_on(svc.db, "power_circuits")  # a farm that has them on keeps the panel and its link
        page = c.get("/admin/start-rules").text
        assert "Power circuits are switched off" not in page and 'href="/admin/power-circuits"' in page


def test_an_import_from_a_farm_that_had_notifications_off_switches_no_receiver_on():
    """Quality review 2026-12-18, Low 2: with Notifications no longer a feature, an import of a file from a farm
    that had it off would store its receivers as on, and the receiver this farm already has (address kept) would
    start sending. The file's receivers are stored off, as the upgrade rule does."""
    from app import setup_io
    from app.domain.notify import NOT_A_FEATURE_KEY, SHARED, Notifier, Target
    from app.i18n import Translator
    from tests.conftest import Services
    shared = {"key": "notify.shared", "value": json.dumps({"fmt": "json", "events": ["done"], "enabled": True})}
    defaults = {"key": DEFAULTS_KEY, "value": DEFAULTS_VERSION}
    cases = (([shared, defaults, {"key": "feature.notify", "value": "0"}], "1.0.17", False),
             ([shared, defaults], "1.0.17", False),  # from 1.0.16 on, nothing saved meant off
             ([shared, defaults, {"key": "feature.notify", "value": "1"}], "1.0.17", True),
             ([shared], "1.0.15", True),  # before 1.0.16 it was on
             ([shared, defaults, {"key": "feature.notify", "value": "0"}, {"key": NOT_A_FEATURE_KEY, "value": "1"}],
              "1.0.23", True))  # made after the change: the file says itself what is on
    for settings, version, on in cases:
        farm = Services()
        n = Notifier(farm.db, Translator(farm.db), box=farm.box)
        n.save(SHARED, Target(url="http://10.1.1.1/hook", enabled=False), "admin")
        setup_io.apply(farm.db, farm.box, _setup_file(settings, version), user="admin")
        n._decoded.clear()
        got = n.load(SHARED)
        assert got.url == "http://10.1.1.1/hook" and got.enabled is on, (settings, version)
