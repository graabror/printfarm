"""The setup code: the first administrator made in the browser with a code from the machine (app/setup_code.py,
docs/design/first-run-and-settings.md 2a)."""
from __future__ import annotations

import os
import re
import stat

import pytest

from fastapi.testclient import TestClient

from app import setup_code
from app.adapters.registry import AdapterFactory
from app.auth import AuthService
from app.db import Database
from app.domain.manager import StatusManager
from app.printers import PrinterRepo
from app.web.access import AccessPolicy
from app.web.app import create_app


def test_the_code_is_made_once_kept_private_and_removed_when_not_needed(tmp_path):
    code = setup_code.current(tmp_path, True)
    assert code and len(code) == setup_code.LENGTH and set(code) <= set(setup_code.ALPHABET)
    assert setup_code.current(tmp_path, True) == code  # the same until it is used
    assert stat.S_IMODE(os.stat(setup_code.path(tmp_path)).st_mode) == 0o600
    assert setup_code.matches(tmp_path, setup_code.show(code).lower())  # dashes and case do not matter
    assert setup_code.show(code).count("-") == 2
    other = code[:-1] + ("Y" if code[-1] == "X" else "X")
    assert not setup_code.matches(tmp_path, "") and not setup_code.matches(tmp_path, other)
    assert setup_code.current(tmp_path, False) is None and not setup_code.path(tmp_path).exists()
    assert not setup_code.matches(tmp_path, code)  # no file, no code


def test_the_command_prints_the_code_only_while_there_is_no_administrator(tmp_path, monkeypatch, capsys):
    from app import cli
    monkeypatch.setenv("PRINTFARM_DATA_DIR", str(tmp_path))
    assert cli.main(["setup-code"]) == 0
    out = capsys.readouterr().out
    code = setup_code.current(tmp_path, True)
    assert setup_code.show(code) in out and "works once" in out
    db = Database(str(tmp_path / "printfarm.sqlite3"))
    AuthService(db).create_user("boss", "a-long-password", "admin")
    assert cli.main(["setup-code"]) == 1
    assert "administrator already" in capsys.readouterr().out and not setup_code.path(tmp_path).exists()


def test_claims_left_by_a_crash_are_cleaned_up(tmp_path):
    """Security final check, nit 1."""
    code = setup_code.current(tmp_path, True)
    assert setup_code.claim(tmp_path, code) not in (None, setup_code.BUSY)  # then the app stops
    assert list(tmp_path.glob("setup-code.claim-*"))
    assert setup_code.current(tmp_path, True) != code and not list(tmp_path.glob("setup-code.claim-*"))
    setup_code.claim(tmp_path, setup_code.current(tmp_path, True))
    setup_code.remove(tmp_path)
    assert not list(tmp_path.glob("setup-code*"))


def test_a_damaged_file_gives_a_new_code(tmp_path):
    setup_code.path(tmp_path).write_text("short\n")
    code = setup_code.current(tmp_path, True)
    assert code and len(code) == setup_code.LENGTH


def _app(tmp_path, client=("testclient", 50000), mode=None):
    """The test client's address is no IP address, so it counts as outside: the setup code is needed. A local
    address (172.16.x) is a device on the local network."""
    db = Database(str(tmp_path / "db.sqlite3"))  # the data folder is the database's folder
    auth, repo = AuthService(db), PrinterRepo(db, None)
    extra = {"access": AccessPolicy(auth, mode=mode)} if mode else {}
    return auth, TestClient(create_app(StatusManager([], AdapterFactory(repo)), auth, repo, start_manager=False,
                                       **extra), client=client)


def _csrf(page: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', page).group(1)


def test_the_first_administrator_is_made_in_the_browser_with_the_code_and_only_then(tmp_path):
    auth, c = _app(tmp_path)
    with c:
        page = c.get("/login").text
        assert 'action="/login/first-admin"' in page and "printfarm setup-code" in page
        code = setup_code.current(tmp_path, True)
        form = {"csrf": _csrf(page), "code": "WRONG-CODE-1234", "username": "boss", "password": "a-long-password",
                "password2": "a-long-password"}
        r = c.post("/login/first-admin", data=form)
        assert r.status_code == 401 and not auth.has_users()
        page = r.text
        form.update(csrf=_csrf(page), code=setup_code.show(code), password2="another-password")
        r = c.post("/login/first-admin", data=form)
        assert r.status_code == 400 and not auth.has_users()  # the passwords differ
        form.update(csrf=_csrf(r.text), password2="a-long-password")
        r = c.post("/login/first-admin", data=form, follow_redirects=False)
        assert r.status_code == 303 and auth.active_admins() == 1
        assert not setup_code.path(tmp_path).exists()  # used once
        assert c.get("/admin/users").status_code == 200  # logged in as the new administrator
        c.cookies.clear()
        page = c.get("/login").text
        assert 'action="/login/first-admin"' not in page
        r = c.post("/login/first-admin", data={**form, "csrf": _csrf(page), "username": "second"})
        assert r.status_code == 403 and auth.active_admins() == 1


def test_guessing_the_code_is_slowed_down(tmp_path):
    auth, c = _app(tmp_path)
    with c:
        setup_code.current(tmp_path, True)
        page = c.get("/login").text
        statuses = []
        for _ in range(7):
            r = c.post("/login/first-admin", data={"csrf": _csrf(page), "code": "AAAA-AAAA-AAAA", "username": "x1",
                                                    "password": "a-long-password", "password2": "a-long-password"})
            statuses.append(r.status_code)
            page = r.text
        assert statuses[-1] == 429 and not auth.has_users()


def test_two_attempts_at_once_never_give_two_administrators(tmp_path):
    """Security review of part 3, nit 2: the code is claimed by a rename, and the check and the insert are one
    write transaction."""
    from app.auth import AuthError
    code = setup_code.current(tmp_path, True)
    first = setup_code.claim(tmp_path, code)
    assert first is not None and not setup_code.path(tmp_path).exists()
    assert setup_code.claim(tmp_path, code) == setup_code.BUSY  # the second finds no code, and is no wrong try
    assert setup_code.claim(tmp_path, "AAAA-AAAA-AAAA") is None
    db = Database(str(tmp_path / "db.sqlite3"))
    auth = AuthService(db)
    auth.create_first_admin("boss", "a-long-password")
    try:
        auth.create_first_admin("other", "a-long-password")  # e.g. printfarm create-admin at the same moment
    except AuthError as exc:
        assert exc.msg.key == "first_admin.err.exists"
    else:
        raise AssertionError("a second first administrator was made")
    assert auth.active_admins() == 1
    # a wrong code is put back at once
    code = setup_code.current(tmp_path, True)
    assert setup_code.claim(tmp_path, "AAAA-AAAA-AAAA") is None and setup_code.matches(tmp_path, code)


def test_many_wrong_codes_in_all_pause_new_tries_and_the_log_has_one_line_per_address(tmp_path):
    """Security review of part 3, nits 1 and 3; quality review: the code is not changed, so nobody on the network
    can keep changing it while the person at the machine types it. New tries wait instead."""
    auth, c = _app(tmp_path)
    with c:
        code = setup_code.current(tmp_path, True)
        page = c.get("/login").text
        auth.limiter.max_failures = 10_000  # this test is about the cap for all addresses, not the one per address
        for _ in range(50):
            r = c.post("/login/first-admin", data={"csrf": _csrf(page), "code": "AAAA-AAAA-AAAA", "username": "x1",
                                                    "password": "a-long-password", "password2": "a-long-password"})
            page = r.text
        assert "Run the line on the printfarm machine again" in page
        assert setup_code.matches(tmp_path, code)  # the same code
        for _ in range(5):  # while paused, wrong codes are not counted and do not keep the pause going
            r = c.post("/login/first-admin", data={"csrf": _csrf(page), "code": "AAAA-AAAA-AAAA", "username": "x1",
                                                    "password": "a-long-password", "password2": "a-long-password"})
            page = r.text
            assert r.status_code == 429 and "printfarm create-admin" in r.text
        lines = auth.db.all("SELECT detail FROM audit_log WHERE action = 'setup_code_failed'")
        assert len(lines) == 1
        assert len(auth.db.all("SELECT 1 FROM audit_log WHERE action = 'setup_code_paused'")) == 1
        # and the right code still goes through (security final check, LOW)
        r = c.post("/login/first-admin", data={"csrf": _csrf(page), "code": code, "username": "boss",
                                                "password": "a-long-password", "password2": "a-long-password"},
                   follow_redirects=False)
        assert r.status_code == 303 and auth.active_admins() == 1


def test_the_login_limiter_forgets_old_failures():
    from app.auth import LoginLimiter
    t = [0.0]
    lim = LoginLimiter(clock=lambda: t[0])
    lim.MAX_ENTRIES = 100
    for i in range(150):
        lim.failure("x", f"10.0.{i // 250}.{i % 250}")
        t[0] += 1.0
    assert len(lim._state) <= 100


def test_the_login_page_shows_the_line_for_how_printfarm_was_installed(tmp_path):
    from app import install_track
    assert install_track.track({"PRINTFARM_UPDATE_MODE": "pull"}) == "ghcr"
    assert install_track.track({"PRINTFARM_SUPERVISED": "1"}, tmp_path / "none") == "deb"
    (tmp_path / ".dockerenv").write_text("")
    assert install_track.track({}, tmp_path / ".dockerenv") == "docker"
    assert install_track.track({}, tmp_path / "none") == "dev"
    lines = install_track.setup_code_lines("docker")
    assert lines[0]["line"].startswith("cd /opt/printfarm-docker && sudo docker compose exec")
    assert {l["label"] for l in lines} == {"install.way.deb", "install.way.docker", "install.way.ghcr",
                                           "install.way.ghcr_win"}
    _, c = _app(tmp_path)
    with c:
        page = c.get("/login").text
        assert "sudo printfarm setup-code" in page and "Installed another way?" in page


LOCAL = ("172.16.5.9", 50000)


def test_the_first_account_needs_no_code_on_the_local_network_and_only_while_there_is_none(tmp_path):
    """Operator 2026-12-11 ("uten kode"): the first account is made in the browser without a setup code, as narrow
    as it can be: only while the farm has no account at all, only from the local network, and it is logged."""
    auth, c = _app(tmp_path, client=LOCAL)
    with c:
        page = c.get("/login").text
        assert 'name="code"' not in page and "No accounts yet" in page
        form = {"csrf": _csrf(page), "username": "boss", "password": "a-long-password", "password2": "a-long-password"}
        r = c.post("/login/first-admin", data=form, follow_redirects=False)
        assert r.status_code == 303 and auth.active_admins() == 1
        assert c.get("/admin/users").status_code == 200  # logged in as the new administrator
        rows = auth.db.all("SELECT detail FROM event_log WHERE detail LIKE '%first_account%'")
        assert rows and "boss" in rows[0]["detail"] and "172.16.5.9" in rows[0]["detail"]
        audit = auth.db.all("SELECT * FROM audit_log WHERE action = 'user_created'")
        assert audit and "first account, no code" in str(dict(audit[0]))
        # a second try, after the first account exists, is refused
        c.cookies.clear()
        page = c.get("/login").text
        assert 'action="/login/first-admin"' not in page
        r = c.post("/login/first-admin", data={**form, "csrf": _csrf(page), "username": "second"})
        assert r.status_code == 403 and auth.active_admins() == 1


def test_the_first_account_still_needs_the_code_from_outside_through_a_proxy_or_once_an_account_exists(tmp_path):
    form = {"username": "boss", "password": "a-long-password", "password2": "a-long-password"}
    # from outside (the test client's own address)
    auth, c = _app(tmp_path / "out")
    with c:
        page = c.get("/login").text
        assert 'name="code"' in page and "No accounts yet" not in page
        r = c.post("/login/first-admin", data={**form, "csrf": _csrf(page)})
        assert r.status_code == 401 and not auth.has_users()
    # through a proxy the app does not trust: the sender is unknown, so it counts as outside
    auth, c = _app(tmp_path / "proxy", client=LOCAL)
    with c:
        hdr = {"X-Forwarded-For": "203.0.113.9"}
        page = c.get("/login", headers=hdr).text
        assert 'name="code"' in page
        r = c.post("/login/first-admin", data={**form, "csrf": _csrf(page)}, headers=hdr)
        assert r.status_code == 401 and not auth.has_users()
    # an account exists, but no active administrator (it was turned off): the code, as before
    auth, c = _app(tmp_path / "users", client=LOCAL)
    auth.create_user("viewer1", "a-long-password", "viewer")
    with c:
        page = c.get("/login").text
        assert 'name="code"' in page
        r = c.post("/login/first-admin", data={**form, "csrf": _csrf(page)})
        assert r.status_code == 401 and auth.active_admins() == 0


def test_the_first_account_is_checked_again_inside_the_write():
    """Two browsers at once: the check that the farm has no account is in the same transaction as the insert."""
    import pytest
    from app.auth import AuthError
    db = Database(":memory:")
    auth = AuthService(db)
    auth.create_user("viewer1", "a-long-password", "viewer")
    with pytest.raises(AuthError) as e:
        auth.create_first_admin("boss", "a-long-password", first_account=True)
    assert e.value.msg.key == "first_admin.err.not_first"


@pytest.mark.parametrize("mode", ["remote", "off"])
def test_a_new_farm_makes_the_administrator_first_on_a_page_that_cannot_be_skipped(tmp_path, mode):
    """Operator 2026-12-18: everyone who opens a new farm makes the administrator first, whether or not the local
    network needs a login. A page of its own with no Skip; the API, the live stream and pictures work as before."""
    auth, c = _app(tmp_path, client=LOCAL, mode=mode)
    with c:
        for path in ("/", "/attention", "/log", "/setup", "/setup?step=4", "/settings"):
            r = c.get(path, follow_redirects=False)
            assert r.status_code == 303 and r.headers["location"] == "/setup/admin", path
        for path in ("/api/wall", "/healthz", "/api/printers", "/help"):
            assert c.get(path, follow_redirects=False).status_code == 200, path
        page = c.get("/setup/admin").text
        assert 'action="/setup/admin"' in page and "Before anything else" in page
        assert 'href="/lang/uk?next=/setup/admin"' in page and 'href="/lang/en?next=/setup/admin"' in page
        assert "/lang/nb" not in page  # Norwegian was dropped (2026-12-18)
        r = c.get("/lang/uk?next=/setup/admin", follow_redirects=False)  # the language is chosen before anything
        assert r.status_code == 303 and r.headers["location"] == "/setup/admin"
        c.cookies.delete("pf_lang")
        assert "/setup?step=" not in page and "firstrun-steps" not in page and "Skip to content" in page
        form = {"csrf": _csrf(page), "username": "boss", "password": "a-long-password", "password2": "a-long-passwrd"}
        r = c.post("/setup/admin", data=form, follow_redirects=False)
        assert r.status_code == 400 and "The passwords do not match." in r.text and not auth.has_users()
        r = c.post("/setup/admin", data={**form, "password2": "a-long-password"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/" and auth.active_admins() == 1
        r = c.get("/", follow_redirects=False)  # logged in, and the setup follows on a new farm
        assert r.status_code == 303 and r.headers["location"] == "/setup"
        assert "boss is the administrator" in c.get("/setup").text  # the flash survives the way there
        assert c.get("/admin/users").status_code == 200
        audit = auth.db.all("SELECT * FROM audit_log WHERE action = 'user_created'")
        assert audit and "first account, before the setup" in str(dict(audit[0]))
        assert auth.db.all("SELECT detail FROM event_log WHERE detail LIKE '%first_account%'")
        # once there is an account the page is gone, and a second try makes nobody
        assert c.get("/setup/admin", follow_redirects=False).headers["location"] == "/"
        c.post("/setup/admin", data={**form, "username": "second", "password2": "a-long-password"})
        assert [u["username"] for u in auth.db.all("SELECT username FROM users")] == ["boss"]


@pytest.mark.parametrize("state", ["existing", "done", "skipped"])
def test_a_farm_that_already_runs_without_accounts_is_left_as_it_is(tmp_path, state):
    """Operator 2026-12-18: only a new farm. One that ran before, or whose setup was done or skipped, with login off
    and no account opens as before after the update (Kvalitet: done and skipped were gated)."""
    auth, c = _app(tmp_path, client=LOCAL, mode="off")
    auth.db.execute("UPDATE settings SET value = ? WHERE key = 'firstrun.state'", (state,))
    with c:
        r = c.get("/", follow_redirects=False)
        assert r.status_code == 200
        assert c.get("/setup/admin", follow_redirects=False).headers["location"] == "/"


def test_the_administrator_page_is_never_used_from_outside(tmp_path):
    """From outside the local network there is no way in without a login; the login page asks for the code there."""
    auth, c = _app(tmp_path, mode="remote")
    with c:
        r = c.get("/setup/admin", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login"
        r = c.post("/setup/admin", data={"username": "x1", "password": "a-long-password",
                                         "password2": "a-long-password", "csrf": "x"}, follow_redirects=False)
        assert not auth.has_users() and r.headers.get("location") == "/login"
