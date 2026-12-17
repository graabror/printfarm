"""Who gets in: the two choices and the VPN's range on Settings › Remote access and in the setup (farm-46)."""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import backup, setup_io
from app.adapters.registry import AdapterFactory
from app.domain.manager import StatusManager
from app.web import app as web
from app.web.access import (LOGIN_MODE_KEY, VPN_NETS_KEY, AccessPolicy, VpnNetsError, docker_hides_addresses,
                            parse_vpn_nets, remote_access_on, set_remote_access, suggest_vpn_net)
from app.web.app import create_app
from tests.conftest import ADMIN_PW, Services, csrf_of, login

LAN, VPN, NET = "10.20.1.5", "10.99.0.7", "203.0.113.9"
RANGE = "10.99.0.0/24"


def farm(svc, mode="remote", remote_nets=None):
    """The app and its access rules; ``at(ip)`` gives a browser at that address."""
    access = AccessPolicy(svc.auth, mode=mode, remote_nets=remote_nets)
    app = create_app(StatusManager([], AdapterFactory(svc.repo)), svc.auth, svc.repo, start_manager=False, access=access)
    return access, lambda ip, **kw: TestClient(app, client=(ip, 50000), **kw)


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path / "db.sqlite3"))


def save(c, outside, local, vpn=None, pw="", nxt="/admin/remote", page="/admin/remote", **kw):
    data = {"csrf": csrf_of(c.get(page).text), "access": "1", "next": nxt, "password": pw}
    data.update({"outside": "1"} if outside else {})
    data.update({"local": "1"} if local else {})
    data.update({"vpn": vpn} if vpn is not None else {})
    return c.post("/admin/remote", data=data, **kw)


def ticked(page):
    return tuple(bool(re.search(rf'name="{n}" value="1" checked', page)) for n in ("outside", "local"))


def reach(at, ip):
    """What a browser with no login meets: "in", "login" or "refused"."""
    r = at(ip).get("/admin/remote", follow_redirects=False)
    return {200: "in", 303: "login", 403: "refused"}[r.status_code]


# --- an existing installation keeps its access ---------------------------------------------------------------
@pytest.mark.parametrize("mode, on, shown, local, outside", [
    ("off", False, (False, False), "in", "refused"),
    ("remote", False, (False, False), "in", "refused"),
    ("remote", True, (True, False), "in", "login"),
    ("all", False, (False, True), "login", "refused"),
    ("all", True, (True, True), "login", "login"),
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
        assert ticked(c.get("/admin/remote").text) == shown
        save(c, *shown, vpn="")  # saved as it stands: nothing changes
        assert access.mode == mode and remote_access_on(svc.db) is on
        assert (reach(at, LAN), reach(at, NET)) == (local, outside)


# --- the two choices ---------------------------------------------------------------------------------------------
def test_nobody_logs_in_is_never_together_with_access_from_outside(svc):
    access, at = farm(svc, mode="off")
    with at(LAN) as c:
        save(c, True, False)
        assert access.mode == "remote" and remote_access_on(svc.db)
        assert (reach(at, LAN), reach(at, NET)) == ("in", "login")
    access, at = farm(svc, mode="off")  # after a restart too: the saved choice wins over the environment
    assert remote_access_on(svc.db) and (reach(at, LAN), reach(at, NET)) == ("in", "login")


def test_less_strict_needs_the_password_and_stricter_does_not(svc):
    access, at = farm(svc)
    with at(LAN) as c:
        login(c)
        save(c, True, True)
        assert access.mode == "all"
        for pw in ("", "wrong"):
            r = save(c, False, False, pw=pw)
            assert r.status_code == 400 and "type your password" in r.text
            assert access.mode == "all" and remote_access_on(svc.db)  # nothing of it was saved
            assert ticked(r.text) == (False, False)  # what was chosen is still there
        save(c, True, False, pw=ADMIN_PW)
        assert access.mode == "remote" and access.mode_from_app
        save(c, False, False)
        assert not remote_access_on(svc.db) and reach(at, NET) == "refused"
    assert AccessPolicy(svc.auth, mode="all").mode == "remote"  # kept after a restart


def test_closing_refuses_those_already_logged_in(svc):
    _, at = farm(svc)
    with at(LAN) as here, at(NET) as away:
        login(away)
        page = away.get("/admin/remote").text
        assert "You are outside yourself" in page and "data-shut-out=" in page
        assert "data-shut-out=" not in here.get("/admin/remote").text
        save(here, False, False)
        assert away.get("/").status_code == 403


def test_without_an_administrator_nothing_that_needs_a_login_can_be_chosen(svc):
    set_remote_access(svc.db, False, "t")
    svc.db.execute("UPDATE users SET active = 0 WHERE role = 'admin'")
    access, at = farm(svc)
    with at(LAN) as c:
        assert c.get("/admin/remote").text.count("disabled aria-describedby=") == 2
        for choice in ((True, False), (False, True)):
            r = save(c, *choice)
            assert r.status_code == 400 and "Make an administrator first" in r.text
        assert access.mode == "remote" and not remote_access_on(svc.db)


def test_an_old_page_and_a_foreign_next_change_nothing_unexpected(svc):
    _, at = farm(svc)
    with at(LAN) as c:
        token = csrf_of(c.get("/admin/remote").text)
        for old in ({"on": "1"}, {"on": "0"}, {}):
            c.post("/admin/remote", data={"csrf": token, **old})
            assert remote_access_on(svc.db)
        r = save(c, True, False, nxt="https://evil.example/", follow_redirects=False)
        assert r.headers["location"] == "/admin/remote"
        assert c.post("/admin/remote", data={"access": "1"}).status_code == 403  # no CSRF token
        assert remote_access_on(svc.db)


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
        r = c.post("/admin/remote", data={"csrf": csrf_of(c.get("/").text), "access": "1"})
        assert r.status_code == 403 and access.mode == "all" and remote_access_on(svc.db)


def test_the_setup_has_the_same_choices_and_leaves_the_vpn_alone(svc):
    access, at = farm(svc)
    access.save_vpn_nets(parse_vpn_nets(RANGE), "t")
    with at(LAN) as c:
        page = c.get("/setup?step=2").text
        assert ticked(page) == (True, False) and 'name="vpn"' not in page
        r = save(c, False, False, nxt="/setup?step=2", page="/setup?step=2", follow_redirects=False)
        assert r.headers["location"] == "/setup?step=2" and not remote_access_on(svc.db)
        assert [str(n) for n in access.vpn_nets] == [RANGE]
        assert "From outside: nobody gets in" in c.get("/setup?step=5").text


# --- the VPN -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("on, after", [(True, "login"), (False, "refused")])
def test_a_vpn_range_makes_its_devices_count_as_outside(svc, on, after):
    set_remote_access(svc.db, on, "t")
    access, at = farm(svc)
    with at(LAN) as c:
        assert "Its devices normally count as local and go straight in as administrator" in c.get("/admin/remote").text
        assert reach(at, VPN) == "in"  # as intended (the operator, 2026-12-16)
        save(c, on, False, vpn=f" {VPN}/24 ; 10.98.0.0/24")
        assert reach(at, VPN) == after and reach(at, LAN) == "in"
        assert f"Counts as outside: {RANGE}, 10.98.0.0/24" in c.get("/admin/remote").text
    access, at = farm(svc)
    assert reach(at, VPN) == after  # after a restart


def test_removing_or_narrowing_a_range_needs_the_password(svc):
    access, at = farm(svc)
    access.save_vpn_nets(parse_vpn_nets(RANGE), "t")
    with at(LAN) as c:
        for vpn in ("", "10.99.0.0/25", "10.98.0.0/24"):
            assert save(c, True, False, vpn=vpn).status_code == 400  # not logged in: refused
        login(c)
        assert save(c, True, False, vpn="").status_code == 400
        assert [str(n) for n in access.vpn_nets] == [RANGE]
        save(c, True, False, vpn="10.99.0.0/16")  # wider takes in the old one
        assert [str(n) for n in access.vpn_nets] == ["10.99.0.0/16"]
        save(c, True, False, vpn="", pw=ADMIN_PW)
        assert access.vpn_nets == [] and reach(at, VPN) == "in"


def test_the_environments_ranges_always_count_and_are_shown(svc):
    access, at = farm(svc, remote_nets=["10.98.0.0/24"])
    with at(LAN) as c:
        save(c, True, False, vpn=RANGE)
        page = c.get("/admin/remote").text
        assert "always used as well: 10.98.0.0/24" in page and f'name="vpn" value="{RANGE}"' in page
        assert reach(at, VPN) == reach(at, "10.98.0.7") == "login"
        login(c)
        save(c, True, False, vpn="", pw=ADMIN_PW)
        assert reach(at, "10.98.0.7") == "login"


def test_a_range_that_would_shut_the_person_out_is_refused(svc):
    set_remote_access(svc.db, False, "t")
    access, at = farm(svc)
    with at(LAN) as c:
        r = save(c, False, False, vpn="10.20.1.0/24")
        assert r.status_code == 400 and "you would be shut out" in r.text and 'value="10.20.1.0/24"' in r.text
        assert access.vpn_nets == [] and reach(at, LAN) == "in"
        save(c, True, False, vpn="10.20.1.0/24")  # with outside open they can log in
        assert reach(at, LAN) == "login"


@pytest.mark.parametrize("text, key", [
    ("fe80::1%<b>", "bad"), ("::ffff:0:0/95", "bad"), (" ".join(["10.99.0.1"] * 101), "many"),
    ("my vpn", "bad"), ("10.99.0.0/33", "bad"), ("::ffff:10.99.0.0/120", "bad"), ("<b>", "bad"),
    ("0.0.0.0/0", "wide"), ("::/0", "wide"), ("127.0.0.0/8", "machine"), ("127.0.0.1", "machine"), ("::1", "machine"),
    (" ".join(f"10.99.{i}.0/24" for i in range(21)), "many"),
])
def test_what_is_not_a_vpn_range_is_refused(svc, text, key):
    with pytest.raises(VpnNetsError) as exc:
        parse_vpn_nets(text)
    assert exc.value.key == f"access.vpn_err.{key}"
    access, at = farm(svc)
    with at(LAN) as c:
        r = save(c, False, False, vpn=text)
        assert r.status_code == 400 and 'id="vpn-err"' in r.text and "<b>”" not in r.text
        assert access.vpn_nets == [] and remote_access_on(svc.db)  # nothing else was saved either


def test_a_very_long_text_is_refused_before_it_is_read(monkeypatch):
    """Kvalitet, L1: 20 000 addresses held the event loop for 26 s."""
    from app.web import access
    monkeypatch.setattr(access.ipaddress, "ip_network", lambda *a, **k: pytest.fail("read"))
    with pytest.raises(VpnNetsError) as exc:
        parse_vpn_nets(" ".join(f"10.{i >> 8}.{i & 255}.1" for i in range(20000)))
    assert exc.value.key == "access.vpn_err.many"


def test_in_docker_the_machines_own_browser_is_never_shut_out(svc, monkeypatch):
    """Kvalitet, L2: on Docker on Linux it comes from the gateway of the container's network, not from 127.0.0.1."""
    monkeypatch.setattr(web, "docker_gateway", lambda: "172.18.0.1")
    set_remote_access(svc.db, False, "t")
    access, at = farm(svc)
    with at(LAN) as c:
        r = save(c, False, False, vpn="172.16.0.0/12")
        assert r.status_code == 400 and "covers the printfarm machine itself" in r.text
        assert access.vpn_nets == [] and reach(at, "172.18.0.1") == "in"
        assert save(c, False, False, vpn="172.19.0.0/16").status_code == 200


def test_a_range_taken_away_without_a_password_is_shown(svc):
    access, at = farm(svc)
    access.save_vpn_nets(parse_vpn_nets(RANGE), "t")
    with at(LAN) as c:
        login(c)
        assert 'id="vpn" open' not in c.get("/admin/remote").text
        assert 'id="vpn" open' in save(c, True, False, vpn="").text


def test_the_slicer_link_is_mentioned_only_when_it_is_on(svc):
    from app.features import Features
    for on in (False, True):
        Features(svc.db).set("slicer_link", on, "t")
        _, at = farm(svc)
        with at(LAN) as c:
            assert ("OrcaSlicer on a device in this range" in c.get("/admin/remote").text) is on


def test_turned_off_at_start_up_says_what_to_do_first(svc):
    for admin, words in ((True, "Tick “Let people in"), (False, "make an administrator first")):
        svc.db.execute("UPDATE users SET active = ? WHERE role = 'admin'", (int(admin),))
        _, at = farm(svc, mode="off")
        with at(LAN) as c:
            assert words in c.get("/admin/remote").text


def test_a_damaged_range_never_takes_the_others_away(svc):
    svc.db.execute("INSERT INTO settings (key, value, updated_at) VALUES (?, ?, 'x')", (VPN_NETS_KEY, f"junk,{RANGE}"))
    assert [str(n) for n in AccessPolicy(svc.auth).vpn_nets] == [RANGE]


def test_the_suggested_range():
    assert suggest_vpn_net(VPN) == suggest_vpn_net(f"::ffff:{VPN}") == RANGE
    assert suggest_vpn_net("fd00:1234::9") == "fd00:1234::/64"
    assert suggest_vpn_net("127.0.0.1") == suggest_vpn_net("?") == ""


# --- what the app cannot know ----------------------------------------------------------------------------------------
def test_docker_desktop_is_said_until_everyone_logs_in(svc, tmp_path, monkeypatch):
    (tmp_path / "proc").mkdir()
    (tmp_path / "proc" / "version").write_text("Linux version 6.10.14-linuxkit")
    assert not docker_hides_addresses(str(tmp_path))
    (tmp_path / ".dockerenv").touch()
    assert docker_hides_addresses(str(tmp_path))
    monkeypatch.setattr(web, "docker_hides_addresses", lambda: True)
    _, at = farm(svc)
    with at(LAN) as c:
        assert "may not see where people come from" in c.get("/admin/remote").text
        save(c, True, True)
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


def _svc(tmp_path, name, on=None, vpn=""):
    svc = Services(str(tmp_path / name))
    svc.path = str(tmp_path / name)
    if on is not None:
        set_remote_access(svc.db, on, "t")
    if vpn:
        AccessPolicy(svc.auth).save_vpn_nets(parse_vpn_nets(vpn), "t")
    return svc


@pytest.mark.parametrize("in_backup", [True, None])
def test_a_restore_never_opens_access_or_forgets_a_vpn(tmp_path, in_backup):
    info, rows = _restore(tmp_path, _svc(tmp_path, "live", False, RANGE), _svc(tmp_path, "old", in_backup, "10.98.0.0/24"))
    assert rows["remote_access"] == "off" and rows[VPN_NETS_KEY] == f"10.98.0.0/24,{RANGE}"
    assert info["access"] == {"remote_access": "off", VPN_NETS_KEY: f"10.98.0.0/24,{RANGE}"}


@pytest.mark.parametrize("key", ["remote_access", VPN_NETS_KEY, LOGIN_MODE_KEY])
def test_a_restore_that_cannot_keep_the_access_leaves_the_database_in_use(tmp_path, key):
    """Kvalitet, M1: a failed write (a full disk) deleted the restored database at the next start."""
    live, old = _svc(tmp_path, "live", False, RANGE), _svc(tmp_path, "old", True)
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
    assert before["remote_access"] == "off" and before[VPN_NETS_KEY] == RANGE and before[LOGIN_MODE_KEY] == "all"
    with pytest.raises(sqlite3.Error):  # the next start, still full
        start()
    assert rows() == before
    con = sqlite3.connect(data / backup.PENDING / "printfarm.sqlite3")
    con.executescript("DROP TRIGGER full_INSERT; DROP TRIGGER full_UPDATE")
    con.close()
    assert start() is not None  # there is room again: the restore goes through, with the stricter access
    after = rows()
    assert after["remote_access"] == "off" and after[VPN_NETS_KEY] == RANGE and after[LOGIN_MODE_KEY] == "all"
    assert start() is None


class Stopped(BaseException):
    """The machine stopped: nothing in the code may catch it."""


def _staged(tmp_path, name, sections=("files", "history"), unpacked=("files", "feedback")):
    """A farm in use and a checked, unpacked backup beside it, with another key and other files."""
    root = tmp_path / name
    data = root / "data"
    pending = data / backup.PENDING
    pending.mkdir(parents=True)
    for svc, dest in ((_svc(root, "live", False, RANGE), data / "db.sqlite3"),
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
    return {"rows": {k: rows.get(k) for k in ("remote_access", VPN_NETS_KEY, LOGIN_MODE_KEY)}, "files": files,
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
    kept = {"login_mode": {"kept": "all", "backup": "remote"}, "access": {"remote_access": "off", VPN_NETS_KEY: RANGE}}
    assert {k: info[k] for k in kept} == kept
    assert want["rows"] == {"remote_access": "off", VPN_NETS_KEY: RANGE, LOGIN_MODE_KEY: "all"}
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
    info, rows = _restore(tmp_path, _svc(tmp_path, "live", True), _svc(tmp_path, "old", False, RANGE))
    assert rows["remote_access"] == "off" and rows[VPN_NETS_KEY] == RANGE and "access" not in info
    (tmp_path / "new").mkdir()
    info, rows = _restore(tmp_path / "new", None, _svc(tmp_path, "old2", True, RANGE))
    assert rows["remote_access"] == "on" and rows[VPN_NETS_KEY] == RANGE and "access" not in info


def test_an_import_never_opens_access_and_never_carries_the_vpn(tmp_path):
    old = _svc(tmp_path, "old", True, RANGE)
    here = _svc(tmp_path, "here", False, "10.98.0.0/24")
    data = setup_io.parse(json.dumps(setup_io.export(old.db, old.repo.box)).encode())
    assert VPN_NETS_KEY not in {s["key"] for s in data["settings"]}
    data["settings"] += [{"key": VPN_NETS_KEY, "value": ""}]  # a file made by hand
    setup_io.apply(here.db, here.repo.box, data, user="t")
    assert not remote_access_on(here.db)
    assert [str(n) for n in AccessPolicy(here.auth).vpn_nets] == ["10.98.0.0/24"]
