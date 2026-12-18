"""Who gets in: the two questions on Settings › Remote access and in the setup (operator 2026-12-18), and what is
left of the VPN ranges (nothing)."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import backup, main, setup_io
from app.adapters.registry import AdapterFactory
from app.config import Settings
from app.db import Database
from app.domain.manager import StatusManager
from app.web import app as web
from app.web.access import (LOGIN_MODE_KEY, VPN_NETS_KEY, AccessPolicy, docker_hides_addresses, login_mode_for,
                            remote_access_on, set_remote_access)
from app.web.app import create_app
from tests.conftest import ADMIN_PW, Services, csrf_of, login

LAN, VPN, NET = "10.20.1.5", "10.99.0.7", "203.0.113.9"
RANGE = "10.99.0.0/24"


def farm(svc, mode="remote"):
    """The app and its access rules; ``at(ip)`` gives a browser at that address."""
    access = AccessPolicy(svc.auth, mode=mode)
    app = create_app(StatusManager([], AdapterFactory(svc.repo)), svc.auth, svc.repo, start_manager=False, access=access)
    return access, lambda ip, **kw: TestClient(app, client=(ip, 50000), **kw)


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path / "db.sqlite3"))


def save(c, outside, local, pw="", nxt="/admin/remote", page="/admin/remote", form="2", **kw):
    """``outside``: "1" (On), "0" (Off) or None (no answer); ``local``: "open" (No login), "login" or None."""
    data = {"csrf": csrf_of(c.get(page).text), "access": form, "next": nxt, "password": pw}
    data.update({"outside": outside} if outside is not None else {})
    data.update({"local": local} if local is not None else {})
    return c.post("/admin/remote", data=data, **kw)


def chosen(page):
    """The answers the page has ticked: (outside, local)."""
    def one(name):
        m = re.search(rf'name="{name}" value="([^"]+)"[^>]* checked', page)
        return m.group(1) if m else None
    return one("outside"), one("local")


def result(page):
    """The two lines under the questions: (local network, outside), with their colour."""
    return tuple(re.search(rf'<span class="chip (\w+)"[^>]*id="accessResult{w}">([^<]+)</span>', page).groups()
                 for w in ("Local", "Outside"))


def reach(at, ip):
    """What a browser with no login meets: "in", "login" or "refused"."""
    r = at(ip).get("/admin/remote", follow_redirects=False)
    return {200: "in", 303: "login", 403: "refused"}[r.status_code]


OPEN, LOGIN, BLOCKED = ("busy", "No login, full access"), ("ok", "Login required"), ("bad", "Blocked")


def test_the_modes_the_answers_are_saved_as():
    assert [login_mode_for(o, l) for o, l in ((False, False), (False, True), (True, False), (True, True))] == \
        ["off", "all", "remote", "all"]


# --- an existing installation keeps its access ---------------------------------------------------------------
@pytest.mark.parametrize("mode, on, shown, local, outside", [
    ("off", False, ("0", "open"), "in", "refused"),
    ("remote", False, ("0", "open"), "in", "refused"),
    ("remote", True, ("1", "open"), "in", "login"),
    ("all", False, ("0", "login"), "login", "refused"),
    ("all", True, ("1", "login"), "login", "login"),
])
@pytest.mark.parametrize("saved", [True, False])
def test_every_earlier_combination_is_shown_and_keeps_its_access(svc, mode, on, shown, local, outside, saved):
    set_remote_access(svc.db, on, "t")
    if saved:
        svc.db.execute("INSERT INTO settings (key, value, updated_at) VALUES (?, ?, 'x')", (LOGIN_MODE_KEY, mode))
    access, at = farm(svc, mode="remote" if saved else mode)
    with at(LAN) as c:
        assert (reach(at, LAN), reach(at, NET)) == (local, outside)
        login(c)
        page = c.get("/admin/remote").text
        assert chosen(page) == shown and "older choice" not in page
        assert result(page) == ((LOGIN if local == "login" else OPEN), (LOGIN if on else BLOCKED))
        assert save(c, *shown).status_code == 200  # saved as it stands: nobody gets in who did not before
        assert remote_access_on(svc.db) is on and (access.mode == "all") is (local == "login")
        assert (reach(at, LAN), reach(at, NET)) == (local, outside)
        assert "older choice" not in c.get("/attention").text


# --- the two questions -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("outside, local, mode, here, away", [
    ("0", "open", "off", "in", "refused"),
    ("0", "login", "all", "login", "refused"),
    ("1", "open", "remote", "in", "login"),
    ("1", "login", "all", "login", "login"),
])
def test_each_combination_is_saved_and_read_back(svc, outside, local, mode, here, away):
    set_remote_access(svc.db, False, "t")
    access, at = farm(svc, mode="all")
    with at(LAN) as c:
        login(c)
        assert save(c, outside, local, pw=ADMIN_PW).status_code == 200
        assert (access.mode, remote_access_on(svc.db)) == (mode, outside == "1")
        page = c.get("/admin/remote").text
        assert chosen(page) == (outside, local)
        assert result(page) == ((LOGIN if local == "login" else OPEN), (LOGIN if outside == "1" else BLOCKED))
        step5 = c.get("/setup?step=5").text
        assert f"Local network: {(LOGIN if local == 'login' else OPEN)[1]}" in step5
        assert f"Outside: {(LOGIN if outside == '1' else BLOCKED)[1]}" in step5
    assert (reach(at, LAN), reach(at, NET)) == (here, away)
    access, at = farm(svc, mode="off")  # after a restart: the saved answers win over the environment
    assert access.mode == mode and remote_access_on(svc.db) is (outside == "1")
    assert (reach(at, LAN), reach(at, NET)) == (here, away)


def test_a_form_made_by_hand_never_lets_those_outside_in_without_a_login(svc):
    """Access from outside on is never saved with "off", whatever is sent, and not after a restart either."""
    set_remote_access(svc.db, False, "t")
    access, at = farm(svc, mode="off")
    with at(LAN) as c:
        for extra in ({}, {"mode": "off"}, {"login_mode": "off"}):
            r = c.post("/admin/remote", data={"csrf": csrf_of(c.get("/admin/remote").text), "access": "2",
                                              "outside": "1", "local": "open", **extra})
            assert r.status_code == 200 and access.mode == "remote" and remote_access_on(svc.db)
            assert reach(at, NET) == "login"
    _, at = farm(svc, mode="off")
    assert reach(at, NET) == "login"


@pytest.mark.parametrize("outside, local", [(None, None), (None, "open"), ("1", None), ("0", None), ("0", "junk"),
                                            ("2", "open")])
def test_an_answer_missing_or_unknown_saves_nothing(svc, outside, local):
    access, at = farm(svc, mode="all")
    with at(LAN) as c:
        login(c)
        r = save(c, outside, local, pw=ADMIN_PW)
        assert r.status_code == 400 and "Choose an answer to both questions" in r.text
        assert access.mode == "all" and remote_access_on(svc.db)


def test_less_strict_needs_the_password_and_stricter_does_not(svc):
    access, at = farm(svc)
    with at(LAN) as c:
        login(c)
        save(c, "1", "login")
        assert access.mode == "all"
        for pw in ("", "wrong"):
            r = save(c, "1", "open", pw=pw)
            assert r.status_code == 400 and "type your password" in r.text
            assert access.mode == "all" and remote_access_on(svc.db)  # nothing of it was saved
            assert chosen(r.text) == ("1", "open")  # what was chosen is still there
        save(c, "0", "login")  # closing outside: stricter, no password
        assert access.mode == "all" and not remote_access_on(svc.db)
        save(c, "0", "open", pw=ADMIN_PW)
        assert access.mode == "off"


def test_closing_refuses_those_already_logged_in(svc):
    _, at = farm(svc, mode="all")
    with at(LAN) as here, at(NET) as away:
        login(away)
        page = away.get("/admin/remote").text
        assert "You are outside yourself" in page and "data-shut-out=" in page
        login(here)
        assert "data-shut-out=" not in here.get("/admin/remote").text
        save(here, "0", "login")
        assert away.get("/").status_code == 403


def test_without_an_administrator_nothing_that_needs_a_login_can_be_chosen(svc):
    set_remote_access(svc.db, False, "t")
    svc.db.execute("UPDATE users SET active = 0 WHERE role = 'admin'")
    access, at = farm(svc)
    with at(LAN) as c:
        page = c.get("/admin/remote").text
        assert re.search(r'value="login" *disabled', page) and re.search(r'value="1" *disabled', page)
        for choice in (("1", "open"), ("0", "login")):
            r = save(c, *choice)
            assert r.status_code == 400 and "Make an administrator first" in r.text
        assert access.mode == "remote" and not remote_access_on(svc.db)


def test_an_old_page_and_a_foreign_next_change_nothing_unexpected(svc):
    set_remote_access(svc.db, False, "t")
    access, at = farm(svc, mode="off")
    with at(LAN) as c:
        token = csrf_of(c.get("/admin/remote").text)
        for old in ({"on": "1"}, {"access": "1", "outside": "1"}, {"access": "1", "outside": "1", "local": "1"}, {}):
            r = c.post("/admin/remote", data={"csrf": token, **old})
            assert "from before an update" in r.text
            assert not remote_access_on(svc.db) and access.mode == "off"
        r = save(c, "0", "open", nxt="https://evil.example/", follow_redirects=False)
        assert r.headers["location"] == "/admin/remote"
        assert c.post("/admin/remote", data={"access": "2", "outside": "1", "local": "open"}).status_code == 403
        assert not remote_access_on(svc.db)


def test_the_login_form_from_before_the_update_gets_an_answer(svc):
    access, at = farm(svc)
    with at(LAN) as c:
        r = c.post("/admin/login-mode", data={"csrf": csrf_of(c.get("/admin/remote").text), "mode": "all"})
        assert r.status_code == 200 and "from before an update" in r.text and access.mode == "remote"


def test_only_an_administrator_can_save(svc):
    from tests.conftest import VIEWER_PW
    access, at = farm(svc, mode="all")
    with at(LAN) as c:
        login(c, "leser", VIEWER_PW)
        r = c.post("/admin/remote", data={"csrf": csrf_of(c.get("/").text), "access": "2", "outside": "0",
                                          "local": "open"})
        assert r.status_code == 403 and access.mode == "all" and remote_access_on(svc.db)


def test_the_setup_has_the_same_questions_and_says_where_to_change_them(svc):
    set_remote_access(svc.db, False, "t")
    access, at = farm(svc, mode="off")
    with at(LAN) as c:
        page = c.get("/setup?step=2").text
        assert chosen(page) == ("0", "open")
        assert "Access from outside the local network" in page and "On the local network" in page
        assert "You can change this later under Settings › Remote access." in page
        assert "VPN" not in page.split('id="accessForm"')[1]
        remote = c.get("/admin/remote").text
        assert "You can change this later" not in remote and "<h3>Access</h3>" in remote
        r = save(c, "1", "open", nxt="/setup?step=2", page="/setup?step=2", follow_redirects=False)
        assert r.headers["location"] == "/setup?step=2" and access.mode == "remote" and remote_access_on(svc.db)


# --- no VPN any more ---------------------------------------------------------------------------------------------
def test_a_saved_vpn_range_is_deleted_at_start_and_its_devices_are_inside(svc):
    set_remote_access(svc.db, False, "t")
    svc.db.execute("INSERT INTO settings (key, value, updated_at) VALUES (?, ?, 'x')", (VPN_NETS_KEY, RANGE))
    access, at = farm(svc, mode="off")
    assert svc.db.one("SELECT 1 FROM settings WHERE key = ?", (VPN_NETS_KEY,)) is None
    assert not access.is_remote(VPN) and reach(at, VPN) == "in"
    with at(LAN) as c:
        assert "VPN ranges set in an earlier version were removed" in c.get("/log").text
        page = c.get("/admin/remote").text
        assert "Using a VPN?" not in page and 'name="vpn"' not in page and "VPN" not in page.split('id="accessForm"')[1].split("</form>")[0]
        # a form from 1.0.21 that still sends a range: the range is not read
        c.post("/admin/remote", data={"csrf": csrf_of(page), "access": "2", "outside": "0", "local": "open",
                                      "vpn": RANGE})
    assert svc.db.one("SELECT 1 FROM settings WHERE key = ?", (VPN_NETS_KEY,)) is None


def test_printfarm_remote_nets_is_ignored_with_one_line_in_the_log(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("PRINTFARM_REMOTE_NETS", RANGE)
    from app.config import load_settings
    settings = load_settings()
    db = Database(str(tmp_path / "x.sqlite3"))
    with caplog.at_level(logging.WARNING, logger="app.access"):
        main.access_at_start(settings, db)
    assert [r.getMessage() for r in caplog.records if r.name == "app.access"] == [
        "PRINTFARM_REMOTE_NETS is no longer used and is ignored: every private address counts as the local network"]
    with pytest.raises(TypeError):
        AccessPolicy(Services().auth, remote_nets=[RANGE])  # the policy has no such list any more
    assert not AccessPolicy(Services().auth).is_remote(VPN) and AccessPolicy(Services().auth).is_remote(NET)


def test_a_new_database_starts_with_only_the_local_network(tmp_path):
    """A new installation: No, straight in. A farm from before, with nothing saved, keeps access from outside on."""
    settings = Settings(data_dir=tmp_path, sim_fleet=None, cookie_secure=False)
    new = Database(str(tmp_path / "new.sqlite3"))
    main.access_at_start(settings, new)
    assert not remote_access_on(new) and new.one("SELECT 1 FROM settings WHERE key = 'remote_access.forced_off'") is None
    old = Database(str(tmp_path / "new.sqlite3"))  # opened again: no longer new
    set_remote_access(old, True, "t")
    old.execute("DELETE FROM settings WHERE key = 'remote_access'")
    main.access_at_start(settings, old)
    assert remote_access_on(old)


# --- the gate and what stays as before ------------------------------------------------------------------------
def test_from_outside_the_gate_refuses_everything_before_login_when_closed(svc):
    set_remote_access(svc.db, False, "t")
    _, at = farm(svc, mode="all")
    with at(NET) as c:
        for path in ("/", "/login", "/admin/remote", "/api/printers"):
            assert c.get(path, follow_redirects=False).status_code == 403, path
        assert c.post("/login", data={"username": "admin", "password": ADMIN_PW}).status_code == 403


def test_turned_off_at_start_up_says_what_to_do_first(svc):
    for admin, words in ((True, "turn on access from outside below"), (False, "make an administrator first")):
        svc.db.execute("UPDATE users SET active = ? WHERE role = 'admin'", (int(admin),))
        _, at = farm(svc, mode="off")
        with at(LAN) as c:
            assert words in c.get("/admin/remote").text


# --- what the app cannot know ----------------------------------------------------------------------------------------
def test_docker_desktop_is_said_until_everyone_logs_in(svc, tmp_path, monkeypatch):
    (tmp_path / "proc").mkdir()
    (tmp_path / "proc" / "version").write_text("Linux version 6.10.14-linuxkit")
    assert not docker_hides_addresses(str(tmp_path))
    (tmp_path / ".dockerenv").touch()
    assert docker_hides_addresses(str(tmp_path))
    monkeypatch.setattr(web, "docker_hides_addresses", lambda: True)
    set_remote_access(svc.db, False, "t")
    _, at = farm(svc, mode="off")
    with at(LAN) as c:
        assert "may not see where people come from" in c.get("/admin/remote").text
        save(c, "0", "login")
        login(c)
        assert "may not see where people come from" not in c.get("/admin/remote").text


# --- a restore and an import ----------------------------------------------------------------------------------------------
def _restore(tmp_path, live, old):
    """``live`` is replaced by ``old`` the way a restore does it; None is a machine with no database yet."""
    data = tmp_path / "data"
    pending = data / backup.PENDING
    pending.mkdir(parents=True)
    for svc, dest in ((live, data / "db.sqlite3"), (old, pending / "printfarm.sqlite3")):
        if svc is not None:
            svc.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            shutil.copy(svc.db.path if hasattr(svc.db, "path") else svc.path, dest)
    (pending / "restore.json").write_text('{"sections": []}')
    info = backup.apply_pending(data, data / "db.sqlite3", data / "secret.key", "remote")
    rows = dict(sqlite3.connect(data / "db.sqlite3").execute("SELECT key, value FROM settings"))
    return info, rows


def _svc(tmp_path, name, on=None):
    svc = Services(str(tmp_path / name))
    svc.path = str(tmp_path / name)
    if on is not None:
        set_remote_access(svc.db, on, "t")
    return svc


@pytest.mark.parametrize("in_backup", [True, None])
def test_a_restore_never_opens_access(tmp_path, in_backup):
    info, rows = _restore(tmp_path, _svc(tmp_path, "live", False), _svc(tmp_path, "old", in_backup))
    assert rows["remote_access"] == "off" and info["access"] == {"remote_access": "off"}


@pytest.mark.parametrize("key", ["remote_access", LOGIN_MODE_KEY])
def test_a_restore_that_cannot_keep_the_access_leaves_the_database_in_use(tmp_path, key):
    """Kvalitet, M1: a failed write (a full disk) deleted the restored database at the next start."""
    live, old = _svc(tmp_path, "live", False), _svc(tmp_path, "old", True)
    AccessPolicy(live.auth).save_mode("all", "t")
    AccessPolicy(old.auth).save_mode("remote", "t")
    for event in ("INSERT", "UPDATE"):
        old.db.execute(f"CREATE TRIGGER full_{event} BEFORE {event} ON settings WHEN NEW.key = '{key}' "
                       "BEGIN SELECT RAISE(ABORT, 'disk full'); END")
    data = tmp_path / "data"
    with pytest.raises(sqlite3.Error):
        _restore(tmp_path, live, old)

    def rows():
        con = sqlite3.connect(data / "db.sqlite3")
        try:
            return dict(con.execute("SELECT key, value FROM settings"))
        finally:
            con.close()

    def start():
        return backup.apply_pending(data, data / "db.sqlite3", data / "secret.key", "remote")

    before = rows()
    assert before["remote_access"] == "off" and before[LOGIN_MODE_KEY] == "all"
    with pytest.raises(sqlite3.Error):  # the next start, still full
        start()
    assert rows() == before
    con = sqlite3.connect(data / backup.PENDING / "printfarm.sqlite3")
    con.executescript("DROP TRIGGER full_INSERT; DROP TRIGGER full_UPDATE")
    con.close()
    assert start() is not None  # there is room again: the restore goes through, with the stricter access
    after = rows()
    assert after["remote_access"] == "off" and after[LOGIN_MODE_KEY] == "all"
    assert start() is None


class Stopped(BaseException):
    """The machine stopped: nothing in the code may catch it."""


def _staged(tmp_path, name, sections=("files", "history"), unpacked=("files", "feedback")):
    """A farm in use and a checked, unpacked backup beside it, with another key and other files."""
    root = tmp_path / name
    data = root / "data"
    pending = data / backup.PENDING
    pending.mkdir(parents=True)
    for svc, dest in ((_svc(root, "live", False), data / "db.sqlite3"),
                      (_svc(root, "old", True), pending / "printfarm.sqlite3")):
        AccessPolicy(svc.auth).save_mode("all" if dest.parent == data else "remote", "t")
        svc.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        shutil.copy(svc.path, dest)
        (dest.parent / "secret.key").write_text("in use" if dest.parent == data else "restored")
    for folder in ("files", "feedback"):
        (data / folder / "sub").mkdir(parents=True)
        (data / folder / "sub" / "now.txt").write_text("in use")
    for folder in unpacked:
        (pending / folder / "sub").mkdir(parents=True)
        (pending / folder / "sub" / "then.txt").write_text("restored")
    (pending / "restore.json").write_text(json.dumps({"sections": list(sections)}))
    return data


def _start(data):
    return backup.apply_pending(data, data / "db.sqlite3", data / "secret.key", "remote")


def _outcome(data):
    con = sqlite3.connect(data / "db.sqlite3")
    try:
        rows = dict(con.execute("SELECT key, value FROM settings"))
    finally:
        con.close()
    files = {str(f.relative_to(data)): f.read_text() for d in ("files", "feedback") for f in (data / d).rglob("*.txt")}
    return {"rows": {k: rows.get(k) for k in ("remote_access", LOGIN_MODE_KEY)}, "files": files,
            "key": (data / "secret.key").read_text(), "pending": [f.name for f in (data / backup.PENDING).glob("*")],
            "left": sorted(f.name for f in data.glob("secret.key.*"))}


def _stop_at(monkeypatch, n):
    """Every step that changes the disk counts twice: the machine stops just before it, or just after. A folder that
    is being deleted stops half-way too."""
    count = {"n": 0}

    def tick():
        count["n"] += 1
        if count["n"] == n:
            raise Stopped

    def wrap(owner, name):
        real = getattr(owner, name)

        def step(*a, **kw):
            tick()
            if owner is shutil and name == "rmtree":
                for f in sorted(p for p in Path(a[0]).rglob("*") if p.is_file())[:1]:
                    os.remove(f)
                tick()
            out = real(*a, **kw)
            tick()
            return out
        monkeypatch.setattr(owner, name, step)

    for owner, name in ((shutil, "move"), (shutil, "rmtree"), (os, "replace"), (Path, "unlink"), (Path, "mkdir"),
                        (Path, "write_text"), (backup, "_write_settings")):
        wrap(owner, name)
    return count


@pytest.mark.parametrize("sections, unpacked", [
    (("files", "history"), ("files", "feedback")), (("files", "history"), ()), (("files",), ("files",)), ((), ()),
])
def test_a_restore_stopped_anywhere_ends_the_same_at_the_next_start(tmp_path, monkeypatch, sections, unpacked):
    """Kvalitet, M2 and N5: after a stop at the end, the next start deleted the files that had just been restored."""
    whole = _staged(tmp_path, "whole", sections, unpacked)
    info = _start(whole)
    want = _outcome(whole)
    kept = {"login_mode": {"kept": "all", "backup": "remote"}, "access": {"remote_access": "off"}}
    assert {k: info[k] for k in kept} == kept
    assert want["rows"] == {"remote_access": "off", LOGIN_MODE_KEY: "all"}
    assert want["key"] == "restored" and want["pending"] == [] and want["left"] == []
    for section, folder in backup.RESTORED_FOLDERS:
        there = {k: v for k, v in want["files"].items() if k.startswith(folder)}
        assert there == ({f"{folder}/sub/now.txt": "in use"} if section not in sections
                         else {f"{folder}/sub/then.txt": "restored"} if folder in unpacked else {})
    n = 0
    while True:
        n += 1
        data = _staged(tmp_path, f"stop{n}", sections, unpacked)
        with monkeypatch.context() as m:
            count = _stop_at(m, n)
            try:
                _start(data)
                break  # n is past the last step
            except Stopped:
                pass
            # and a second stop, at the same count, on the way through again
            count["n"] = 0
            try:
                _start(data)
            except Stopped:
                pass
        _start(data)
        assert _outcome(data) == want, f"stopped at step {n}"
        notes = [json.loads(f.read_text()) for f in (data / "backups").glob("restored-*.json")]
        assert notes and all({k: x[k] for k in kept} == kept for x in notes), f"stopped at step {n}"
    assert n > 20 and count["n"] == n - 1


def test_a_restore_may_make_it_stricter_and_a_new_machine_takes_the_backup(tmp_path):
    info, rows = _restore(tmp_path, _svc(tmp_path, "live", True), _svc(tmp_path, "old", False))
    assert rows["remote_access"] == "off" and "access" not in info
    (tmp_path / "new").mkdir()
    info, rows = _restore(tmp_path / "new", None, _svc(tmp_path, "old2", True))
    assert rows["remote_access"] == "on" and "access" not in info


def test_an_import_never_opens_access_and_never_carries_a_vpn_range(tmp_path):
    old = _svc(tmp_path, "old", True)
    here = _svc(tmp_path, "here", False)
    data = setup_io.parse(json.dumps(setup_io.export(old.db, old.repo.box)).encode())
    data["settings"] += [{"key": VPN_NETS_KEY, "value": RANGE}]  # a file from 1.0.21, or made by hand
    setup_io.apply(here.db, here.repo.box, data, user="t")
    assert not remote_access_on(here.db)
    assert here.db.one("SELECT 1 FROM settings WHERE key = ?", (VPN_NETS_KEY,)) is None


# --- a new farm makes its administrator first, whatever the answers (operator 2026-12-18) --------------------------
@pytest.mark.parametrize("mode, on", [("off", False), ("all", False), ("remote", True), ("all", True)])
@pytest.mark.parametrize("where", ["env", "db"])
def test_a_new_farm_makes_the_administrator_before_anything_else(tmp_path, mode, on, where):
    """Each of the four combinations, from printfarm.env or saved in the database before the start: a device on the
    local network cannot use the app, nor change who gets in, before there is an administrator, and the access step
    of the setup comes only after that."""
    db = Database(str(tmp_path / "new.sqlite3"))
    from app.auth import AuthService
    from app.printers import PrinterRepo
    auth, repo = AuthService(db), PrinterRepo(db, None)
    main.access_at_start(Settings(data_dir=tmp_path, sim_fleet=None, cookie_secure=False), db)
    set_remote_access(db, on, "t")
    access = AccessPolicy(auth, mode=mode if where == "env" else "off")
    if where == "db":
        access.save_mode(mode, "t")
    app = create_app(StatusManager([], AdapterFactory(repo)), auth, repo, start_manager=False, access=access)
    first = "/login" if mode == "all" else "/setup/admin"  # with Login required the login page makes the first account
    with TestClient(app, client=(LAN, 50000)) as c:
        assert not auth.has_users() and remote_access_on(db) is on and access.mode == mode
        for path in ("/", "/setup", "/setup?step=2", "/admin/remote", "/settings"):
            r = c.get(path, follow_redirects=False)
            assert r.status_code == 303 and r.headers["location"].startswith(first), (path, r.headers["location"])
        page = c.get(first).text
        r = c.post("/admin/remote", data={"csrf": csrf_of(page), "access": "2", "outside": "0", "local": "open"},
                   follow_redirects=False)
        assert r.status_code in (303, 403) and r.headers.get("location", first).startswith(("/setup/admin", "/login"))
        assert access.mode == mode and remote_access_on(db) is on and not auth.has_users()  # nothing changed
        form = {"csrf": csrf_of(page), "username": "boss", "password": "a-long-password",
                "password2": "a-long-password"}
        r = c.post("/login/first-admin" if mode == "all" else "/setup/admin", data=form, follow_redirects=False)
        assert r.status_code == 303 and auth.active_admins() == 1
        step2 = c.get("/setup?step=2")
        assert step2.status_code == 200 and "Access from outside the local network" in step2.text
        assert access.mode == mode and remote_access_on(db) is on
