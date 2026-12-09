"""Settings › Users: an administrator changes a user's role and deletes a user."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.adapters.registry import AdapterFactory
from app.auth import AuthError
from app.domain.hostkeys import HostKeys
from app.domain.manager import StatusManager
from app.web.app import create_app
from tests.conftest import VIEWER_PW, Services, csrf_of, login


@pytest.fixture
def setup(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    manager = StatusManager([], AdapterFactory(svc.repo))

    def client() -> TestClient:
        return TestClient(create_app(manager, svc.auth, svc.repo, start_manager=False))
    return svc, client


def uid(svc, name: str) -> int:
    return next(u.id for u in svc.auth.users() if u.username == name)


def refused(r, text: str) -> bool:
    """Sent back to the users page (a reload does not send the form again), which shows ``text``."""
    return ([h.status_code for h in r.history] == [303] and r.url.path == "/admin/users" and r.status_code == 200
            and text in r.text)


def actions(svc):
    return [(r["actor"], r["action"], r["target"], r["detail"])
            for r in svc.db.all("SELECT actor, action, target, detail FROM audit_log")]


def test_page_shows_a_role_select_and_delete_per_user(setup):
    svc, client = setup
    with client() as admin:
        login(admin)
        page = admin.get("/admin/users").text
        assert f'action="/admin/users/{uid(svc, "leser")}/role"' in page
        assert f'action="/admin/users/{uid(svc, "leser")}/delete"' in page
        assert "Delete the user leser?" in page


def test_role_change_takes_effect_and_ends_the_users_sessions(setup):
    svc, client = setup
    svc.auth.create_user("ola", "ola-password-1", "operator")
    with client() as admin, client() as ola:
        login(admin)
        assert login(ola, "ola", "ola-password-1").status_code == 303
        assert ola.get("/", follow_redirects=False).status_code == 200
        r = admin.post(f"/admin/users/{uid(svc, 'ola')}/role",
                       data={"csrf": csrf_of(admin.get("/").text), "role": "viewer"}, follow_redirects=False)
        assert r.status_code == 303
        assert next(u for u in svc.auth.users() if u.username == "ola").role == "viewer"
        assert ola.get("/", follow_redirects=False).status_code != 200  # logged out
        assert svc.db.one("SELECT COUNT(*) FROM sessions WHERE user_id = ?", (uid(svc, "ola"),))[0] == 0
        r = admin.post(f"/admin/users/{uid(svc, 'ola')}/role",
                       data={"csrf": csrf_of(admin.get("/").text), "role": "superuser"})
        assert refused(r, "Unknown role")
    assert ("admin", "user_role_changed", "ola", "operator->viewer") in actions(svc)


def test_the_last_active_admin_can_be_neither_demoted_nor_deleted(setup):
    svc, client = setup
    svc.auth.create_user("kari", "kari-password-1", "admin")
    svc.auth.set_active(uid(svc, "kari"), False)  # a disabled admin does not count
    with client() as admin:
        login(admin)
        me = uid(svc, "admin")
        csrf = csrf_of(admin.get("/").text)
        r = admin.post(f"/admin/users/{me}/role", data={"csrf": csrf, "role": "operator", "confirm_self": "1"})
        assert refused(r, "at least one active administrator")
        r = admin.post(f"/admin/users/{me}/delete", data={"csrf": csrf, "confirm_self": "1"})
        assert refused(r, "at least one active administrator")
        assert next(u for u in svc.auth.users() if u.id == me).role == "admin"
    with pytest.raises(AuthError):
        svc.auth.set_role(uid(svc, "admin"), "viewer")
    with pytest.raises(AuthError):
        svc.auth.delete_user(uid(svc, "admin"))


def test_an_admin_changes_or_deletes_themself_only_with_confirmation(setup):
    svc, client = setup
    svc.auth.create_user("kari", "kari-password-1", "admin")
    with client() as admin:
        login(admin)
        me = uid(svc, "admin")
        csrf = csrf_of(admin.get("/").text)
        # the own row's forms carry no confirmation: the server asks on a page of its own (also without JavaScript)
        page = admin.get("/admin/users").text
        assert "confirm_self" not in page
        r = admin.post(f"/admin/users/{me}/role", data={"csrf": csrf, "role": "operator"})
        assert refused(r, "You are changing your own role")
        assert 'name="confirm_self" value="1"' in r.text and 'name="role" value="operator"' in r.text
        assert f'action="/admin/users/{me}/role"' in r.text
        r = admin.post(f"/admin/users/{me}/delete", data={"csrf": csrf})
        assert refused(r, "You are deleting your own account")
        assert f'action="/admin/users/{me}/delete"' in r.text
        r = admin.post(f"/admin/users/{me}/role", data={"csrf": csrf, "role": "nonsense"})
        assert refused(r, "Unknown role")
        assert next(u for u in svc.auth.users() if u.id == me).role == "admin"
        # with the confirmation: demoted and logged out
        r = admin.post(f"/admin/users/{me}/role", data={"csrf": csrf, "role": "operator", "confirm_self": "1"},
                       follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login"
        assert admin.get("/", follow_redirects=False).status_code != 200
        login(admin)
        assert admin.get("/admin/users").status_code == 403  # an operator now
    with client() as kari:
        login(kari, "kari", "kari-password-1")
        assert "(you)" in kari.get("/admin/users").text
        r = kari.post(f"/admin/users/{uid(svc, 'kari')}/delete",
                      data={"csrf": csrf_of(kari.get("/").text), "confirm_self": "1"}, follow_redirects=False)
        # kari is the last active admin now
        assert r.status_code == 303 and r.headers["location"].startswith("/admin/users?err=")


def test_delete_removes_login_sessions_and_key_but_keeps_the_history(setup):
    svc, client = setup
    svc.auth.create_user("ola", "ola-password-1", "operator")
    keys = HostKeys(svc.db)
    assert keys.make("ola")
    admin, ola = client(), client()
    admin.app.state.feedback.add(kind="idea", text="Olas idea", page="/", app_version="x", client={}, printers=[],
                                 app_errors=[], created_by="ola")
    with admin, ola:
        login(admin)
        login(ola, "ola", "ola-password-1")
        r = admin.post(f"/admin/users/{uid(svc, 'ola')}/delete", data={"csrf": csrf_of(admin.get("/").text)},
                       follow_redirects=False)
        assert r.status_code == 303
        assert "ola" not in [u.username for u in svc.auth.users()]
        assert ola.get("/", follow_redirects=False).status_code != 200
        assert login(ola, "ola", "ola-password-1").status_code != 303
        assert keys.of("ola") is None
        # the history still names ola, and its pages still open
        assert ("ola", "login") in [(a, b) for a, b, _, _ in actions(svc)]
        page = admin.get("/feedback")
        assert page.status_code == 200 and "Olas idea" in page.text and "ola" in page.text
        # the name can be given to a new user, who gets nothing of the old one's
        svc.auth.create_user("ola", "ola-password-2", "viewer")
        assert keys.of("ola") is None
    assert ("admin", "user_deleted", "ola", "operator") in actions(svc)


@pytest.mark.parametrize("who,pw", [("leser", VIEWER_PW), ("op", "op-password-12")])
def test_a_viewer_or_operator_can_do_neither(setup, who, pw):
    svc, client = setup
    svc.auth.create_user("op", "op-password-12", "operator")
    target = uid(svc, "admin")
    with client() as c:
        login(c, who, pw)
        csrf = csrf_of(c.get("/").text)
        assert c.post(f"/admin/users/{uid(svc, who)}/role", data={"csrf": csrf, "role": "admin"},
                      follow_redirects=False).status_code == 403
        assert c.post(f"/admin/users/{target}/delete", data={"csrf": csrf}, follow_redirects=False).status_code == 403
    assert next(u for u in svc.auth.users() if u.username == who).role != "admin"
    assert target in [u.id for u in svc.auth.users()]


def test_both_need_the_csrf_token(setup):
    svc, client = setup
    with client() as admin:
        login(admin)
        leser = uid(svc, "leser")
        assert admin.post(f"/admin/users/{leser}/role", data={"csrf": "x", "role": "admin"}).status_code == 403
        assert admin.post(f"/admin/users/{leser}/delete", data={"csrf": "x"}).status_code == 403
        assert admin.post("/admin/users/9999/delete", data={"csrf": csrf_of(admin.get("/").text)}).status_code == 404
    assert next(u for u in svc.auth.users() if u.id == leser).role == "viewer"


def test_a_new_user_never_gets_a_deleted_users_id_or_notification_target(setup):
    svc, client = setup
    svc.auth.create_user("kari", "kari-password-1", "operator")
    kari = uid(svc, "kari")  # the newest user
    svc.db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?, ?, ?, ?)",
                   (f"notify.user.{kari}", '{"url": "https://hooks.example.test/kari"}', "2026-12-08T10:00:00+00:00", "kari"))
    svc.auth.delete_user(kari)
    assert svc.db.one("SELECT 1 FROM settings WHERE key = ?", (f"notify.user.{kari}",)) is None
    per = svc.auth.create_user("per", "per-password-1", "operator")
    assert per.id > kari
    with client() as c:
        login(c, "per", "per-password-1")
        assert "hooks.example.test" not in c.get("/settings").text


def test_migration_48_keeps_users_and_sessions_and_never_gives_an_id_again(tmp_path):
    import sqlite3
    from app.db import SCHEMA, Database
    path = str(tmp_path / "old.sqlite3")
    c = sqlite3.connect(path, isolation_level=None)
    c.execute("PRAGMA foreign_keys = ON")
    for i, script in enumerate(SCHEMA[:47], start=1):
        c.executescript("BEGIN;" + script + f"PRAGMA user_version = {i}; COMMIT;")
    c.execute("INSERT INTO users (username, pw_hash, role, active, created_at) VALUES "
              "('a', 'h', 'admin', 1, 't'), ('b', 'h', 'viewer', 0, 't')")
    c.execute("INSERT INTO sessions VALUES ('tok', 1, 'csrf', 9e12)")
    c.close()
    db = Database(path)
    assert [tuple(r) for r in db.all("SELECT id, username, role, active FROM users")] == [
        (1, "a", "admin", 1), (2, "b", "viewer", 0)]
    assert [tuple(r) for r in db.all("SELECT token_hash, user_id FROM sessions")] == [("tok", 1)]
    db.execute("DELETE FROM users WHERE id = 2")
    db.execute("INSERT INTO users (username, pw_hash, role, active, created_at) VALUES ('c', 'h', 'viewer', 1, 't')")
    assert db.one("SELECT id FROM users WHERE username = 'c'")[0] == 3
    assert db.all("PRAGMA foreign_key_check") == []


def test_records_by_name_do_not_pass_to_a_new_user_with_the_same_name(setup):
    """Own feedback and undo in the stock go by name; they count from when the user was made."""
    from app.domain.stock import StockError, StockRepo, parse_part
    from starlette.datastructures import FormData
    svc, client = setup
    svc.auth.create_user("ola", "ola-password-1", "operator")
    app_client = client()
    store = app_client.app.state.feedback
    store.add(kind="idea", text="The old Ola's idea", page="/", app_version="x", client={}, printers=[],
              app_errors=[], created_by="ola")
    stock = StockRepo(svc.db)
    loc = stock.add_location("Shelf")
    item, _, _ = stock.add_part("admin", parse_part(FormData([("name", "Nozzle 0.4"), ("part_no", "N04"),
                                                              ("low_below", "")])), loc, 5)
    move = stock.take_out("ola", item, loc, 1, "other")
    svc.db.execute("UPDATE feedback SET at = '2026-01-01T00:00:00+00:00'")
    svc.db.execute("UPDATE stock_moves SET at = ? WHERE id = ?", (_minutes_ago(2), move))
    svc.auth.delete_user(uid(svc, "ola"))
    svc.auth.create_user("ola", "ola-password-2", "operator")
    svc.db.execute("UPDATE users SET created_at = ? WHERE username = 'ola'", (_minutes_ago(1),))
    assert store.mine("ola", svc.auth.created_at("ola")) == []
    with app_client as c:
        login(c, "ola", "ola-password-2")
        assert "The old Ola" not in c.get("/feedback/mine").text
    with pytest.raises(StockError):
        stock.undo("ola", move, svc.auth.created_at("ola"))
    assert stock.undo("ola", move) > 0  # the same move by the same user would still be undone


def _minutes_ago(n: int) -> str:
    from datetime import datetime, timedelta, timezone
    return (datetime.now(timezone.utc) - timedelta(minutes=n)).isoformat(timespec="seconds")


async def _stream_after(setup, monkeypatch, change, wait_s: float = 5.0):
    """Open /events as ola, run ``change(svc)`` after the first snapshot, and return the events the stream sent
    until it ended by itself or ``wait_s`` passed.
    """
    import asyncio
    import app.web.app as web
    svc, client = setup
    monkeypatch.setattr(web, "RECHECK_S", 0.05)
    svc.auth.create_user("ola", "ola-password-1", "operator")
    c = client()
    login(c, "ola", "ola-password-1")
    cookies = "; ".join(f"{k}={v}" for k, v in c.cookies.items())
    events, done = [], asyncio.Event()

    async def receive():
        await done.wait()
        return {"type": "http.disconnect"}

    async def send(msg):
        if msg["type"] == "http.response.body":
            for block in msg.get("body", b"").decode().split("\n\n"):
                ev = dict(line.split(": ", 1) for line in block.split("\n") if ": " in line)
                if "event" in ev:
                    events.append(ev["event"])
                    if ev["event"] == "snapshot":
                        change(svc)
            if not msg.get("more_body", False):
                done.set()

    scope = {"type": "http", "method": "GET", "path": "/events", "raw_path": b"/events", "query_string": b"",
             "headers": [(b"cookie", cookies.encode()), (b"host", b"testserver")], "client": ("127.0.0.1", 5000),
             "server": ("testserver", 80), "scheme": "http", "http_version": "1.1", "root_path": ""}
    task = asyncio.ensure_future(c.app(scope, receive, send))
    try:
        await asyncio.wait_for(done.wait(), wait_s)
    except asyncio.TimeoutError:
        pass
    finally:
        done.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    return events


def _ola(svc) -> int:
    return uid(svc, "ola")


@pytest.mark.anyio
@pytest.mark.parametrize("change", [
    lambda svc: svc.auth.delete_user(_ola(svc)),
    lambda svc: svc.auth.set_active(_ola(svc), False),
    lambda svc: svc.auth.set_role(_ola(svc), "viewer"),
    lambda svc: svc.auth.set_password("ola", "a-new-password-1"),
    lambda svc: svc.db.execute("DELETE FROM sessions WHERE user_id = ?", (_ola(svc),)),  # logged out
], ids=["deleted", "disabled", "lower role", "new password", "logged out"])
async def test_an_open_live_stream_ends_when_the_session_is_taken_back(setup, monkeypatch, change):
    events = await _stream_after(setup, monkeypatch, change)
    assert events[0] == "snapshot" and events[-1] == "ended"


@pytest.mark.anyio
@pytest.mark.parametrize("change", [
    lambda svc: svc.auth.set_password("ola", "a-new-password-1"),
    lambda svc: svc.auth.set_active(_ola(svc), False),
], ids=["new password", "disabled"])
async def test_a_stream_past_its_12_hours_still_ends_on_a_new_password(setup, monkeypatch, change):
    """A forgotten or stolen wall-screen session: a reset after the session ran out still ends its stream."""
    import time

    def run_out_then(svc):
        later = time.time() + 13 * 3600
        svc.auth.wall = lambda: later
        svc.db.execute("DELETE FROM sessions WHERE expires_at < ?", (later,))
        change(svc)

    events = await _stream_after(setup, monkeypatch, run_out_then)
    assert events[0] == "snapshot" and events[-1] == "ended"


def test_an_expired_session_makes_no_new_request(setup):
    """With the clock 13 h on: pages, a reconnect of the live stream and a form all meet the login."""
    import time
    svc, client = setup
    with client() as c:
        login(c)
        csrf = csrf_of(c.get("/").text)
        later = time.time() + 13 * 3600
        svc.auth.wall = lambda: later
        assert c.get("/", follow_redirects=False).headers["location"] == "/login"
        assert c.get("/events").status_code == 401
        assert c.get("/admin/users", follow_redirects=False).headers["location"] == "/login"
        r = c.post("/admin/users", data={"csrf": csrf, "username": "x1", "password": "x" * 12, "role": "viewer"},
                   follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login"
    assert "x1" not in [u.username for u in svc.auth.users()]


@pytest.mark.anyio
@pytest.mark.parametrize("cleared", [False, True], ids=["row kept", "row cleared at the next login"])
async def test_an_open_live_stream_runs_on_when_the_session_only_ran_out(setup, monkeypatch, cleared):
    """A wall screen logged in with a user account keeps its stream past the 12 hours (final review 1.0.12, L1)."""
    import time

    def run_out(svc):
        later = time.time() + 13 * 3600
        svc.auth.wall = lambda: later  # 13 hours on: the session has run out
        if cleared:  # what the next login on any device does with sessions that ran out
            svc.db.execute("DELETE FROM sessions WHERE expires_at < ?", (later,))

    events = await _stream_after(setup, monkeypatch, run_out, wait_s=0.6)
    assert events == ["snapshot"]


def test_the_users_page_shows_only_known_reasons_and_its_own_confirmation(setup):
    """?err= and ?ask= come from the address: only fixed texts, and the confirmation only for one's own account."""
    svc, client = setup
    with client() as admin:
        login(admin)
        page = admin.get("/admin/users?err=users.err.last_admin_keep").text
        assert "at least one active administrator" in page
        page = admin.get("/admin/users?err=wall.title").text
        assert 'class="error"' not in page
        # a plain link never lands on the own-account step
        for q in ("ask=delete", "ask=role&role=viewer", "ask=role&role=admin", "ask=role&role=root"):
            assert "confirm_self" not in admin.get("/admin/users?" + q).text


def test_the_own_account_step_opens_only_from_the_form(setup, monkeypatch):
    """The step is bound to the session and a moment by a token in the address (final review, N1)."""
    import time
    from urllib.parse import parse_qs, urlsplit
    svc, client = setup
    svc.auth.create_user("kari", "kari-password-1", "admin")
    me = uid(svc, "admin")
    with client() as admin, client() as kari:
        login(admin)
        r = admin.post(f"/admin/users/{me}/delete", data={"csrf": csrf_of(admin.get("/").text)},
                       follow_redirects=False)
        where = r.headers["location"]
        q = {k: v[0] for k, v in parse_qs(urlsplit(where).query).items()}
        assert q["ask"] == "delete" and q["t"] and q["at"]
        page = admin.get(where).text
        assert f'action="/admin/users/{me}/delete"' in page and 'name="confirm_self"' in page
        # another session (another administrator) cannot use the address
        login(kari, "kari", "kari-password-1")
        assert "confirm_self" not in kari.get(where).text
        # a changed address is refused: another step, another time, another token
        assert "confirm_self" not in admin.get(where.replace("ask=delete", "ask=role&role=viewer")).text
        assert "confirm_self" not in admin.get(where.replace(f"at={q['at']}", f"at={int(q['at']) + 1}")).text
        assert "confirm_self" not in admin.get(where.replace(f"t={q['t']}", "t=" + "0" * 32)).text
        # a token with characters outside ASCII is refused like any wrong one, not an internal error
        odd = admin.get(where.replace(f"t={q['t']}", "t=%C3%A6%C3%B8%C3%A5"))
        assert odd.status_code == 200 and "confirm_self" not in odd.text
        # and it lasts five minutes
        real = time.time
        monkeypatch.setattr(time, "time", lambda: real() + 301)
        assert "confirm_self" not in admin.get(where).text
        monkeypatch.setattr(time, "time", real)
        # the role step works the same way
        r = admin.post(f"/admin/users/{me}/role", data={"csrf": csrf_of(admin.get("/").text), "role": "viewer"},
                       follow_redirects=False)
        page = admin.get(r.headers["location"]).text
        assert 'name="confirm_self"' in page and 'name="role" value="viewer"' in page


def test_row_buttons_name_the_user(setup):
    svc, client = setup
    with client() as admin:
        login(admin)
        page = admin.get("/admin/users").text
    assert 'aria-label="Save the role of leser"' in page
    assert 'aria-label="Disable leser"' in page and 'aria-label="Delete leser"' in page
