"""The setup (app/web/firstrun_web.py) and who must log in, chosen in the app (app/web/access.py),
docs/design/first-run-and-settings.md 2a."""
from __future__ import annotations

import re

from fastapi.testclient import TestClient

from app.adapters.registry import AdapterFactory
from app.domain.manager import StatusManager
from app.features import Features
from app.web.access import AccessPolicy
from app.web.app import create_app
from tests.conftest import ADMIN_PW, Services, login


def _client(svc, mode="all", local=False):
    access = AccessPolicy(svc.auth, mode=mode)
    app = create_app(StatusManager([], AdapterFactory(svc.repo)), svc.auth, svc.repo, start_manager=False, access=access)
    # local=True: a device on the local network (the test client's own name counts as outside)
    return (TestClient(app, client=("10.0.0.42", 50000)) if local else TestClient(app)), access


def _csrf(page: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', page).group(1)


def test_the_setup_opens_once_on_a_new_farm_and_never_after_skip(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    c, _ = _client(svc)
    with c:
        login(c)
        r = c.get("/", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/setup"
        page = c.get("/setup").text
        assert "Welcome to printfarm" in page and 'aria-current="step"' in page
        c.post("/setup/finish", data={"csrf": _csrf(page), "how": "skip"})
        assert c.get("/", follow_redirects=False).status_code == 200
        # still there under Settings, for whoever missed it
        assert re.search(r'<a href="/setup"\s*>Setup wizard</a>', c.get("/settings").text)
        assert "<h2>Setup wizard</h2>" in c.get("/setup").text
        assert c.get("/setup?step=3").status_code == 200


def test_a_running_farm_and_a_viewer_never_see_it(tmp_path):
    from app.web import firstrun_web
    from tests.conftest import VIEWER_PW
    svc = Services(str(tmp_path / "db.sqlite3"))
    admin = svc.auth.authenticate("admin", ADMIN_PW, "127.0.0.1")
    assert firstrun_web.should_open(svc.db, admin, 0)
    assert not firstrun_web.should_open(svc.db, admin, 3)  # a farm that was running before this version
    c, _ = _client(svc)
    with c:
        login(c, "leser", VIEWER_PW)
        assert c.get("/", follow_redirects=False).status_code == 200
        assert c.get("/setup").status_code == 403


def test_the_steps_save_the_name_the_language_switch_and_the_features(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    c, _ = _client(svc)
    with c:
        login(c)
        page = c.get("/setup?step=1").text
        r = c.post("/setup/1", data={"csrf": _csrf(page), "farm_name": "  North   workshop ", "langs": ["en", "uk"]},
                   follow_redirects=False)
        assert r.headers["location"] == "/setup?step=2"
        page = c.get("/setup?step=4").text
        assert ">North workshop</a></h1>" in page  # the name at the top of every page
        assert re.search(r'name="power" value="1"\s*>', page)  # off by default: not checked
        assert 'name="projects"' not in page  # no job system in this test app: not asked (Kvalitet, part 4, L2)
        c.post("/setup/4", data={"csrf": _csrf(page), "power": "1", "stock": "1", "projects": "1"})
        f = Features(svc.db)
        assert f.on("power") and f.on("stock") and not f.on("stats") and not f.on("projects")
        page = c.get("/setup?step=5").text
        assert "Farm: North workshop" in page and "Switched on: Stock, Power relays" in page
        r = c.post("/setup/finish", data={"csrf": _csrf(page), "how": "done"}, follow_redirects=False)
        assert r.headers["location"] == "/"
        settings = c.get("/settings").text
        assert 'href="/lang/uk' in settings.split("</header>")[0]  # the switch for everyone is on


def test_skipping_everything_changes_nothing(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    before = Features(svc.db).all()
    c, access = _client(svc, mode="remote")
    with c:
        login(c)
        page = c.get("/setup?step=1").text
        c.post("/setup/finish", data={"csrf": _csrf(page), "how": "skip"})
    assert Features(svc.db).all() == before and access.mode == "remote" and not access.mode_from_app


def test_who_must_log_in_is_chosen_in_the_app_and_less_strict_needs_the_password(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    c, access = _client(svc, mode="remote", local=True)
    with c:
        login(c)
        page = c.get("/admin/remote").text
        assert 'action="/admin/login-mode"' in page and "Now from the installation" in page
        # "nobody" is refused while access from outside is on (security review, MEDIUM)
        r = c.post("/admin/login-mode", data={"csrf": _csrf(page), "mode": "off", "password": ADMIN_PW,
                                              "next": "/setup?step=2"})
        assert access.mode == "remote"
        assert "cannot be chosen while access from outside is on" in r.text  # the refusal is shown, not dropped
        c.post("/admin/remote", data={"csrf": _csrf(page), "on": "0"})
        r = c.post("/admin/login-mode", data={"csrf": _csrf(page), "mode": "off", "password": "wrong", "next": "/admin/remote"})
        assert access.mode == "remote" and "log in and type your password" in r.text
        c.post("/admin/login-mode", data={"csrf": _csrf(page), "mode": "off", "password": ADMIN_PW, "next": "/admin/remote"})
        assert access.mode == "off" and access.mode_from_app
        # and access from outside cannot be turned on while nobody logs in
        r = c.post("/admin/remote", data={"csrf": _csrf(page), "on": "1"})
        assert "cannot be turned on while nobody logs in" in r.text
        from app.web.access import remote_access_on
        assert not remote_access_on(svc.db)
        r = c.post("/admin/login-mode", data={"csrf": _csrf(page), "mode": "all", "next": "https://evil.example/"},
                   follow_redirects=False)
        assert access.mode == "all" and r.headers["location"] == "/admin/remote"  # no stricter password; no open redirect
    # the choice is kept: a restart with another value in the environment still uses it
    assert AccessPolicy(svc.auth, mode="off").mode == "all"


def test_wrong_passwords_in_the_mode_form_never_lock_the_normal_login(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    c, access = _client(svc, mode="all", local=True)
    with c:
        login(c)
        page = c.get("/admin/remote").text
        for _ in range(8):
            c.post("/admin/login-mode", data={"csrf": _csrf(page), "mode": "remote", "password": "wrong",
                                              "next": "/admin/remote"})
        assert access.mode == "all"
        c.cookies.clear()
        login(c)  # the normal login still works
        assert c.get("/admin/users").status_code == 200


def test_a_start_with_nobody_logging_in_and_access_from_outside_turns_the_latter_off(tmp_path):
    """Security review, MEDIUM: e.g. PRINTFARM_REQUIRE_LOGIN=off in the environment and Remote access on."""
    from app.web.access import remote_access_on, set_remote_access
    svc = Services(str(tmp_path / "db.sqlite3"))
    set_remote_access(svc.db, True, "test")
    c, access = _client(svc, mode="off", local=True)
    assert access.mode == "off" and not remote_access_on(svc.db)
    with c:
        page = c.get("/attention").text
        assert "Access from outside was turned off at start-up" in page
        assert "Access from outside turned off at start-up" in c.get("/log").text
    # the Attention entry survives a restart (security re-review, nit 1) until someone sets Remote access
    c, access = _client(svc, mode="off", local=True)
    with c:
        page = c.get("/attention").text
        assert "Access from outside was turned off at start-up" in page
        c.post("/admin/remote", data={"csrf": _csrf(c.get("/admin/remote").text), "on": "0"})
    c, access = _client(svc, mode="off", local=True)
    with c:
        assert "Access from outside was turned off at start-up" not in c.get("/attention").text
    # the entry is shown only while nobody logs in (security final check, nit 2)
    from app.web.access import remote_access_on as _on
    set_remote_access(svc.db, True, "test")
    c, access = _client(svc, mode="off", local=True)  # forced off again
    with c:
        assert "Access from outside was turned off at start-up" in c.get("/attention").text
    c, access = _client(svc, mode="remote", local=True)
    with c:
        login(c)
        assert "Access from outside was turned off at start-up" not in c.get("/attention").text
    assert not _on(svc.db)


def test_an_import_that_changes_remote_access_is_followed_at_once(tmp_path):
    """Security re-review, nit 2: the gate follows the database after an import, not only after a restart."""
    import json
    from cryptography.fernet import Fernet
    from app import setup_io
    from app.backup import Backups
    from app.web.access import set_remote_access
    old = Services(str(tmp_path / "old.sqlite3"))
    set_remote_access(old.db, False, "test")
    exported = json.dumps(setup_io.export(old.db, old.repo.box, passphrase="lang-frase-123")).encode()
    farm = tmp_path / "farm"
    farm.mkdir()
    svc = Services(str(farm / "db.sqlite3"))
    (farm / "secret.key").write_bytes(Fernet.generate_key())
    backups = Backups(farm, farm / "db.sqlite3", farm / "secret.key", "test")
    access = AccessPolicy(svc.auth, mode="remote")
    app = create_app(StatusManager([], AdapterFactory(svc.repo)), svc.auth, svc.repo, backups=backups,
                     start_manager=False, access=access)
    outside = TestClient(app)  # the test client's own name counts as outside
    with outside:
        login(outside)
        tok = _csrf(outside.get("/admin/backup").text)
        r = outside.post("/admin/setup/check", data={"csrf": tok, "passphrase": "lang-frase-123"},
                         files={"file": ("setup.json", exported, "application/json")})
        token = re.search(r'name="token" value="([0-9a-f]+)"', r.text).group(1)
        outside.post("/admin/setup/import", data={"csrf": tok, "token": token, "passphrase": "lang-frase-123"})
        assert outside.get("/").status_code == 403  # Remote access is now off, without a restart
    assert setup_io._skip_setting("remote_access.forced_off")


def test_an_import_never_brings_a_login_choice(tmp_path):
    from app import setup_io
    assert setup_io._skip_setting("access.login_mode")


def test_a_restore_keeps_the_stricter_login_choice(tmp_path):
    """Security review, LOW: an older backup with a lower choice, or with none, keeps the current one."""
    import sqlite3
    from app import backup
    from app.db import Database
    for backup_value in ("off", None, "all"):
        live = tmp_path / f"live-{backup_value}.sqlite3"
        db = Database(str(live))
        db.execute("INSERT INTO settings (key, value, updated_at) VALUES ('access.login_mode', 'remote', 'x')")
        db.close()
        old = tmp_path / f"old-{backup_value}.sqlite3"
        odb = Database(str(old))
        if backup_value:
            odb.execute("INSERT INTO settings (key, value, updated_at) VALUES ('access.login_mode', ?, 'x')", (backup_value,))
        odb.close()
        before = backup._login_mode(live)
        live.unlink()
        old.rename(live)
        kept = backup._keep_login_mode(live, before)
        got = sqlite3.connect(str(live)).execute("SELECT value FROM settings WHERE key = 'access.login_mode'").fetchone()[0]
        if backup_value == "all":
            assert kept is None and got == "all"  # stricter in the backup: used
        else:
            assert got == "remote" and kept == {"kept": "remote", "backup": backup_value or "none"}


def test_a_restore_onto_a_farm_whose_mode_comes_from_the_environment_never_lowers_it(tmp_path):
    """Security re-review, LOW: no choice saved in the app, PRINTFARM_REQUIRE_LOGIN=all, the backup says "off"."""
    import sqlite3
    from app import backup
    from app.db import Database
    for backup_value, want, kept_want in (("off", "all", {"kept": "all", "backup": "off"}), (None, None, None)):
        live = tmp_path / f"env-{backup_value}.sqlite3"
        Database(str(live)).close()
        before = backup._login_mode(live)
        assert before is None
        live.unlink()
        odb = Database(str(live))
        if backup_value:
            odb.execute("INSERT INTO settings (key, value, updated_at) VALUES ('access.login_mode', ?, 'x')", (backup_value,))
        odb.close()
        kept = backup._keep_login_mode(live, before, "all")
        row = sqlite3.connect(str(live)).execute("SELECT value FROM settings WHERE key = 'access.login_mode'").fetchone()
        assert kept == kept_want and (row[0] if row else None) == want
    assert AccessPolicy(Services(str(tmp_path / "env-off.sqlite3")).auth, mode="all").mode == "all"


def test_a_stricter_choice_needs_an_administrator_to_log_in_with(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    svc.db.execute("UPDATE users SET active = 0 WHERE role = 'admin'")
    c, access = _client(svc, mode="off", local=True)
    with c:
        page = c.get("/setup?step=2").text  # login off: this device is an administrator without logging in
        assert "Make one first" in page
        c.post("/admin/login-mode", data={"csrf": _csrf(page), "mode": "all", "next": "/setup?step=2"})
        assert access.mode == "off"


def test_getting_started_ticks_itself_off_and_hides_for_the_farm(tmp_path):
    from tests.conftest import VIEWER_PW
    svc = Services(str(tmp_path / "db.sqlite3"))
    c, _ = _client(svc)
    with c:
        login(c)
        page = c.get("/setup").text
        c.post("/setup/finish", data={"csrf": _csrf(page), "how": "skip"})
        page = c.get("/").text
        card = page[page.index('class="panel getting-started"'):page.index("</section>", page.index("getting-started"))]
        assert 'href="/setup?step=3">Add a printer</a>' in card and 'href="/admin/users">' in card
        assert "racks" not in card  # racks are optional (Kvalitet, part 5, M1)
        assert re.search(r'<li class="done">.*?href="/admin/users"', card, re.S)  # two active users already
        c.post("/getting-started/hide", data={"csrf": _csrf(page)})
        assert 'class="panel getting-started"' not in c.get("/").text
        # running the setup again to the end brings it back (L1)
        page = c.get("/setup?step=5").text
        c.post("/setup/finish", data={"csrf": _csrf(page), "how": "done"})
        assert 'class="panel getting-started"' in c.get("/").text
        c.cookies.clear()
    c2, _ = _client(Services(str(tmp_path / "db2.sqlite3")))
    with c2:
        login(c2, "leser", VIEWER_PW)
        assert 'class="panel getting-started"' not in c2.get("/").text  # never for a viewer


def test_getting_started_is_never_on_full_screen():
    from pathlib import Path
    css = (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "css" / "app.css").read_text(encoding="utf-8")
    assert "body[data-wall] .getting-started, html[data-wall-start] .getting-started { display: none; }" in css
    theme = (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "theme.js").read_text(encoding="utf-8")
    assert 'getItem("pf-wall")' in theme and "data-wall-start" in theme  # set before the page is drawn


def test_a_farm_that_ran_before_this_version_sees_neither_the_setup_nor_getting_started(tmp_path):
    """Kvalitet, part 5, M1, and part 4, L1: printers in the database, archived ones too, mark the farm."""
    from app.printers import PrinterInput
    from app.web import firstrun_web
    svc = Services(str(tmp_path / "db.sqlite3"))
    pid = svc.repo.create(PrinterInput(name="Old", vendor="prusa", host="10.0.0.7", model="MK4S",
                                       username="maker", password="secret-pass"))
    svc.db.execute("UPDATE printers SET enabled = 0 WHERE id = ?", (pid,)) if "enabled" in \
        [r["name"] for r in svc.db.all("PRAGMA table_info(printers)")] else None
    c, _ = _client(svc)  # the manager has no printers: the archived one is only in the database
    with c:
        login(c)
        r = c.get("/", follow_redirects=False)
        assert r.status_code == 200 and 'class="panel getting-started"' not in r.text
    assert firstrun_web.setting(svc.db, firstrun_web.STATE_KEY) == "existing"
    with c:
        assert c.get("/setup?step=1").status_code == 200  # still there under Settings


def test_a_new_farm_that_restarts_in_the_middle_of_the_setup_keeps_getting_started(tmp_path):
    """Kvalitet, L3: new or existing is decided once, at the first start, and never again."""
    from app.printers import PrinterInput
    from app.web import firstrun_web
    svc = Services(str(tmp_path / "db.sqlite3"))
    c, _ = _client(svc)
    with c:
        login(c)
        assert c.get("/", follow_redirects=False).headers["location"] == "/setup"
    assert firstrun_web.setting(svc.db, firstrun_web.STATE_KEY) == "new"
    svc.repo.create(PrinterInput(name="First", vendor="prusa", host="10.0.0.7", model="MK4S",
                                 username="maker", password="secret-pass"))  # step 3
    c, _ = _client(svc)  # a restart before Done (an update, a power cut)
    with c:
        login(c)
        r = c.get("/", follow_redirects=False)
        assert r.status_code == 200 and 'class="panel getting-started"' in r.text
    assert firstrun_web.setting(svc.db, firstrun_web.STATE_KEY) == "new"


def test_simulated_printers_count_like_real_ones_at_the_first_start(tmp_path):
    """A farm whose printers are simulated (the demo, start-sim) is decided like any other: they are in the
    manager from its start, however they are loaded."""
    from app.web import firstrun_web
    from tests.conftest import P1S
    svc = Services(str(tmp_path / "db.sqlite3"))
    create_app(StatusManager([P1S], AdapterFactory(svc.repo)), svc.auth, svc.repo, start_manager=False)
    assert firstrun_web.setting(svc.db, firstrun_web.STATE_KEY) == "existing"
