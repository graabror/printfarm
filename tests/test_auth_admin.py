"""Login, roles, CSRF and manual registration of printers."""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from app.adapters.registry import AdapterFactory
from app.domain.manager import StatusManager
from app.web.app import SESSION_COOKIE, create_app
from tests.conftest import ADMIN_PW, VIEWER_PW, Services, csrf_of, login


@pytest.fixture
def setup(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    manager = StatusManager([], AdapterFactory(svc.repo))
    client = TestClient(create_app(manager, svc.auth, svc.repo, start_manager=False))
    return svc, manager, client


BAMBU = {"vendor": "bambu", "name": "P1S verksted", "model": "P1S", "host": "192.168.50.20",
         "serial": "TESTSERIAL00001", "access_code": "ABCD1234"}
PRUSA = {"vendor": "prusa", "name": "CORE One", "model": "CORE One", "host": "192.168.50.21",
         "username": "maker", "password": "hemmelig-prusa-pw"}


def test_pages_require_login(setup):
    _, _, c = setup
    with c:
        assert c.get("/", follow_redirects=False).headers["location"] == "/login"
        assert c.get("/api/printers").status_code == 401
        assert c.get("/events").status_code == 401
        assert c.get("/admin/printers", follow_redirects=False).status_code == 303


def test_login_sets_hardened_cookie_and_logout_requires_csrf(setup):
    _, _, c = setup
    with c:
        r = login(c)
        assert r.status_code == 303
        cookie = r.headers["set-cookie"]
        assert SESSION_COOKIE in cookie and "HttpOnly" in cookie and "SameSite=strict" in cookie
        assert c.get("/").status_code == 200
        assert c.post("/logout", data={"csrf": "feil"}).status_code == 403
        assert c.get("/").status_code == 200
        c.post("/logout", data={"csrf": csrf_of(c.get("/").text)})
        assert c.get("/", follow_redirects=False).status_code == 303


def test_wrong_password_and_lockout(setup):
    _, _, c = setup
    with c:
        for _ in range(5):
            assert login(c, password="feil-passord-x").status_code == 401
        r = login(c, password=ADMIN_PW)
        assert r.status_code == 429  # locked even with the right password


def test_login_without_csrf_cookie_is_rejected(setup):
    _, _, c = setup
    with c:
        r = c.post("/login", data={"username": "admin", "password": ADMIN_PW, "csrf": "x"})
        assert r.status_code == 400


def test_viewer_cannot_administer(setup):
    _, _, c = setup
    with c:
        login(c, "leser", VIEWER_PW)
        assert c.get("/").status_code == 200
        assert c.get("/admin/printers").status_code == 403
        assert c.post("/admin/printers", data={**BAMBU, "csrf": "x"}).status_code == 403


def test_register_bambu_secret_encrypted_and_never_rendered(setup, tmp_path):
    svc, manager, c = setup
    with c:
        login(c)
        form = c.get("/admin/printers/new?vendor=bambu")
        r = c.post("/admin/printers", data={**BAMBU, "csrf": csrf_of(form.text)}, follow_redirects=False)
        assert r.status_code == 303
        (row,) = svc.repo.list()
        assert row["transport"] == "bambu_lan" and row["serial"] == "TESTSERIAL00001"
        assert svc.repo.secret(row["id"]) == {"access_code": "ABCD1234"}
        assert row["id"] in manager.configs
        listing = c.get("/admin/printers").text
        edit = c.get(f"/admin/printers/{row['id']}/edit").text
        status = c.get("/").text
    for page in (listing, edit, status):
        assert "ABCD1234" not in page
    assert "TESTSERIAL00001" not in listing  # maskert
    raw = (tmp_path / "db.sqlite3").read_bytes() + (tmp_path / "db.sqlite3-wal").read_bytes()
    assert b"ABCD1234" not in raw


def test_edit_without_secret_keeps_secret(setup):
    svc, _, c = setup
    with c:
        login(c)
        c.post("/admin/printers", data={**PRUSA, "csrf": csrf_of(c.get("/").text)})
        (row,) = svc.repo.list()
        edit = {**PRUSA, "name": "CORE One B", "username": "", "password": "", "csrf": csrf_of(c.get("/").text)}
        assert c.post(f"/admin/printers/{row['id']}", data=edit, follow_redirects=False).status_code == 303
        assert svc.repo.get(row["id"])["name"] == "CORE One B"
        assert svc.repo.secret(row["id"]) == {"username": "maker", "password": "hemmelig-prusa-pw"}


@pytest.mark.parametrize("bad,msg", [
    ({"host": "http://192.168.1.2/"}, "Invalid IP"),
    ({"host": "printer;rm -rf"}, "Invalid IP"),
    ({"serial": "kort"}, "serial number"),
    ({"access_code": "123"}, "access code"),
    ({"model": "CORE One"}, "model does not match"),
])
def test_validation_errors_do_not_echo_secret(setup, bad, msg):
    svc, _, c = setup
    with c:
        login(c)
        r = c.post("/admin/printers", data={**BAMBU, **bad, "csrf": csrf_of(c.get("/").text)})
    assert r.status_code == 400 and msg in r.text
    assert "ABCD1234" not in r.text
    assert svc.repo.list() == []


def test_delete_and_toggle_update_manager(setup):
    svc, manager, c = setup
    with c:
        login(c)
        c.post("/admin/printers", data={**PRUSA, "csrf": csrf_of(c.get("/").text)})
        (row,) = svc.repo.list()
        pid = row["id"]
        csrf = csrf_of(c.get("/").text)
        c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "archive", "pid": pid})
        assert pid not in manager.configs
        c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "restore", "pid": pid})
        assert pid in manager.configs
        page = c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "delete", "pid": pid}).text
        key = re.search(r'name="delete_key" value="([0-9a-f]+)"', page).group(1)
        c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "delete_confirmed", "delete_key": key})
        assert pid not in manager.configs and svc.repo.list() == []
        assert not svc.repo.has_secret(pid)


def test_cannot_disable_self_or_last_admin(setup):
    svc, _, c = setup
    with c:
        login(c)
        admin = next(u for u in svc.auth.users() if u.username == "admin")
        r = c.post(f"/admin/users/{admin.id}/toggle", data={"csrf": csrf_of(c.get("/").text)})
        assert r.history[0].status_code == 303 and r.url.path == "/admin/users" and "cannot disable yourself" in r.text


def test_create_user_and_audit_log(setup):
    svc, _, c = setup
    with c:
        login(c)
        r = c.post("/admin/users", data={"username": "operator1", "password": "operator-pw-123", "role": "operator",
                                         "csrf": csrf_of(c.get("/").text)}, follow_redirects=False)
        assert r.status_code == 303
        r = c.post("/admin/users", data={"username": "kort", "password": "kort", "role": "operator",
                                         "csrf": csrf_of(c.get("/").text)})
        assert r.status_code == 400 and "at least 10" in r.text
    actions = [row["action"] for row in svc.db.all("SELECT action FROM audit_log")]
    assert "login" in actions and "user_created" in actions


def test_cli_import_printers_creates_then_updates(tmp_path, monkeypatch, capsys):
    import json as _json

    from app import cli
    from app.config import load_settings
    from app.db import Database
    from app.printers import PrinterRepo
    from app.secretbox import SecretBox, load_or_create_key

    monkeypatch.setenv("PRINTFARM_DATA_DIR", str(tmp_path / "data"))
    f = tmp_path / "p.json"
    f.write_text(_json.dumps({"printers": [
        {"name": "P1S", "vendor": "bambu", "model": "P1S", "host": "192.0.2.10",
         "serial": "TESTSERIAL00001", "access_code": "abcd1234"},
        {"name": "L", "vendor": "prusa", "model": "CORE One L", "host": "192.0.2.11",
         "username": "maker", "password": "pw-en", "_password_alt": "pw-to"},
        {"name": "Av", "vendor": "bambu", "model": "P2S", "host": "192.0.2.12",
         "serial": "TESTSERIAL00002", "access_code": "efgh5678", "enabled": False},
    ]}))
    assert cli.main(["import-printers", str(f)]) == 0
    assert cli.main(["import-printers", str(f), "--password-alt"]) == 0
    out = capsys.readouterr().out
    assert "abcd1234" not in out and "pw-" not in out
    s = load_settings()
    repo = PrinterRepo(Database(s.db_path), SecretBox(load_or_create_key(s.key_file)))
    rows = {r["vendor"]: r for r in repo.list() if r["name"] != "Av"}
    assert len(repo.list()) == 3
    assert [r["enabled"] for r in repo.list() if r["name"] == "Av"] == [0]  # added disabled
    assert repo.secret(rows["prusa"]["id"])["password"] == "pw-to"
    assert repo.secret(rows["bambu"]["id"]) == {"access_code": "abcd1234"}


def test_new_password_in_form_reconnects_immediately(tmp_path):
    """Operator test A4: the right password in the form is used at once, without a restart."""
    svc = Services(str(tmp_path / "db.sqlite3"))
    real, built = AdapterFactory(svc.repo), []

    def spy(cfg):
        built.append(svc.repo.secret(cfg.id)["password"])
        return real(cfg)

    manager = StatusManager([], spy)
    c = TestClient(create_app(manager, svc.auth, svc.repo, start_manager=False))
    with c:
        login(c)
        c.post("/admin/printers", data={**PRUSA, "password": "feilfeil123", "csrf": csrf_of(c.get("/").text)})
        (row,) = svc.repo.list()
        edit = {**PRUSA, "csrf": csrf_of(c.get("/").text)}
        assert c.post(f"/admin/printers/{row['id']}", data=edit, follow_redirects=False).status_code == 303
    assert built == ["feilfeil123", "hemmelig-prusa-pw"]


def _bambu_with_fingerprint(svc, c):
    c.post("/admin/printers", data={**BAMBU, "csrf": csrf_of(c.get("/").text)})
    (row,) = svc.repo.list()
    svc.repo.set_fingerprint(row["id"], "AA:BB")
    return row["id"]


def test_accept_cert_hidden_and_refused_without_mismatch(setup):
    """A mis-click must not be able to turn off the certificate check when the certificate is unchanged."""
    svc, _, c = setup
    with c:
        login(c)
        pid = _bambu_with_fingerprint(svc, c)
        page = c.get("/admin/printers").text
        assert "accept-cert" not in page
        r = c.post(f"/admin/printers/{pid}/accept-cert", data={"csrf": csrf_of(page)})
        assert r.status_code == 409
    assert svc.repo.fingerprint(pid) == "AA:BB"


def test_accept_cert_shown_and_resets_on_mismatch(setup):
    from app.domain.status import Connection
    svc, manager, c = setup
    with c:
        login(c)
        pid = _bambu_with_fingerprint(svc, c)
        manager._snapshots[pid].set_connection(Connection.CERT_MISMATCH, "endret")
        page = c.get("/admin/printers").text
        assert f"/admin/printers/{pid}/accept-cert" in page
        r = c.post(f"/admin/printers/{pid}/accept-cert", data={"csrf": csrf_of(page)}, follow_redirects=False)
        assert r.status_code == 303
    assert svc.repo.fingerprint(pid) is None


def test_a_changed_certificate_is_accepted_from_attention_and_the_printers_settings(setup):
    """Attention led to the printer's settings, where a changed certificate could not be accepted (operator
    2026-12-09). Now the same button, warning and confirmation are under Attention and on the settings page, it comes
    back to where it was pressed. An operator may accept it too; a viewer sees who can."""
    from app.domain.status import Connection
    svc, manager, c = setup
    svc.auth.create_user("ola", "operator-password", "operator")
    with c:
        login(c)
        pid = _bambu_with_fingerprint(svc, c)
        edit = c.get(f"/admin/printers/{pid}/edit").text
        assert "Certificate: <span" in edit and "accept-cert" not in edit  # unchanged: the state, no button
        manager._snapshots[pid].set_connection(Connection.CERT_MISMATCH, "changed")
        manager.refresh(pid)  # as the connection does when it changes (pages read the tiles the stream keeps)
        for page, back in (("/attention", "attention"), (f"/admin/printers/{pid}/edit", "edit")):
            html = c.get(page).text
            form = re.search(r'<form method="post" action="/admin/printers/%s/accept-cert"[^>]*>(.*?)</form>' % pid,
                             html, re.S)
            assert form and 'data-confirm="Accept a new certificate' in form.group(0)
            assert f'name="back" value="{back}"' in form.group(1)
            assert "a firmware update, a reset or a new board" in html
        r = c.post(f"/admin/printers/{pid}/accept-cert", data={"csrf": csrf_of(html), "back": "edit"},
                   follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == f"/admin/printers/{pid}/edit"
        assert svc.repo.fingerprint(pid) is None
        assert "printer_cert_reset" in [row["action"] for row in svc.db.all("SELECT action FROM audit_log")]
        assert "New certificate accepted for P1S verksted." in c.get(r.headers["location"]).text
        # From Attention it comes back to Attention; an unknown "back" goes to the printers list
        svc.repo.set_fingerprint(pid, "CC:DD")
        manager._snapshots[pid].set_connection(Connection.CERT_MISMATCH, "changed")
        tok = csrf_of(c.get("/attention").text)
        assert c.post(f"/admin/printers/{pid}/accept-cert", data={"csrf": tok, "back": "attention"},
                      follow_redirects=False).headers["location"] == "/attention"
        manager._snapshots[pid].set_connection(Connection.CERT_MISMATCH, "changed")
        assert c.post(f"/admin/printers/{pid}/accept-cert", data={"csrf": tok, "back": "https://example.org"},
                      follow_redirects=False).headers["location"] == "/admin/printers"
        # An operator may accept it too (operator 2026-12-09); the log says who
        svc.repo.set_fingerprint(pid, "EE:FF")
        manager._snapshots[pid].set_connection(Connection.CERT_MISMATCH, "changed")
        c.post("/logout", data={"csrf": csrf_of(c.get("/").text)})
        login(c, "ola", "operator-password")
        for page in ("/attention", f"/admin/printers/{pid}/edit"):
            html = c.get(page).text
            assert f"/admin/printers/{pid}/accept-cert" in html and "can accept it." not in html
        r = c.post(f"/admin/printers/{pid}/accept-cert", data={"csrf": csrf_of(html), "back": "attention"},
                   follow_redirects=False)
        assert r.status_code == 303 and svc.repo.fingerprint(pid) is None
        who = svc.db.all("SELECT actor FROM audit_log WHERE action = 'printer_cert_reset' ORDER BY id")
        assert who[-1]["actor"] == "ola"
        # A viewer cannot: the note says who can, and the POST is refused
        svc.repo.set_fingerprint(pid, "11:22")
        manager._snapshots[pid].set_connection(Connection.CERT_MISMATCH, "changed")
        c.post("/logout", data={"csrf": csrf_of(c.get("/").text)})
        login(c, "leser", VIEWER_PW)
        html = c.get("/attention").text
        assert "An operator or an administrator can accept it." in html and "accept-cert" not in html
        assert c.post(f"/admin/printers/{pid}/accept-cert", data={"csrf": csrf_of(html)},
                      follow_redirects=False).status_code == 403
        assert svc.repo.fingerprint(pid) == "11:22"


def test_bambu_feeder_defaults_to_external_spool(setup):
    svc, _, c = setup
    with c:
        login(c)
        c.post("/admin/printers", data={**BAMBU, "csrf": csrf_of(c.get("/").text)})
        (row,) = svc.repo.list()
        assert svc.repo.to_config(row).feeder == "external"
        edit = f"/admin/printers/{row['id']}/edit"  # the feeder is on the Edit page, not in the list (2026-12-18)
        assert "External spool" in c.get(edit).text
        c.get("/lang/uk")
        assert "Зовнішня котушка" in c.get(edit).text
        c.post(f"/admin/printers/{row['id']}", data={**BAMBU, "access_code": "", "feeder": "ams:2",
                                                      "csrf": csrf_of(c.get("/").text)})
        assert svc.repo.to_config(svc.repo.get(row["id"])).feeder == "ams:2"


def test_read_only_model_is_shown_locked_in_admin(setup):
    svc, _, c = setup
    with c:
        login(c)
        form = c.get("/admin/printers/new?vendor=bambu")
        c.post("/admin/printers", data={**BAMBU, "model": "A2L", "csrf": csrf_of(form.text)})
        (row,) = svc.repo.list()
        edit = c.get(f"/admin/printers/{row['id']}/edit").text
        listing = c.get("/admin/printers").text
    assert 'name="read_only" value="1" checked disabled' in edit
    assert 'type="hidden" name="read_only"' not in edit  # not set on the printer, only locked by the model
    assert "A2L" in listing and "chip busy" in listing


def test_saving_read_only_model_keeps_own_flag(setup):
    svc, _, c = setup
    with c:
        login(c)
        form = c.get("/admin/printers/new?vendor=bambu")
        c.post("/admin/printers", data={**BAMBU, "model": "A2L", "read_only": "1", "csrf": csrf_of(form.text)})
        (row,) = svc.repo.list()
        edit = c.get(f"/admin/printers/{row['id']}/edit").text
        assert 'type="hidden" name="read_only" value="1"' in edit
        data = {**BAMBU, "model": "A2L", "read_only": "1", "csrf": csrf_of(edit)}  # as the browser sends it
        assert c.post(f"/admin/printers/{row['id']}", data=data, follow_redirects=False).status_code == 303
        assert svc.repo.get(row["id"])["read_only"] == 1


def test_admin_sets_a_new_password_for_a_user_and_the_user_is_logged_out(setup):
    """Settings › Users, "Set a new password": only an administrator, the old password stops working, and the
    user's sessions end.
    """
    svc, manager, admin = setup
    user = TestClient(create_app(manager, svc.auth, svc.repo, start_manager=False))
    u = svc.auth.create_user("ola", "the-old-password", "operator")
    with admin, user:
        assert login(admin).status_code == 303
        assert login(user, "ola", "the-old-password").status_code == 303
        assert user.get("/", follow_redirects=False).status_code == 200
        page = admin.get("/admin/users").text
        assert "Set a new password" in page
        # an operator cannot do it
        r = user.post(f"/admin/users/{u.id}/password", data={"csrf": csrf_of(user.get("/").text), "password": "x" * 12},
                      follow_redirects=False)
        assert r.status_code in (403, 404)
        # too short is refused and changes nothing
        r = admin.post(f"/admin/users/{u.id}/password", data={"csrf": csrf_of(page), "password": "short"})
        assert r.status_code == 400 and "at least 10" in r.text
        assert user.get("/", follow_redirects=False).status_code == 200
        r = admin.post(f"/admin/users/{u.id}/password", data={"csrf": csrf_of(page), "password": "the-new-password"},
                       follow_redirects=False)
        assert r.status_code == 303
        assert "ola has a new password" in admin.get(r.headers["location"]).text
        assert user.get("/", follow_redirects=False).status_code != 200  # logged out everywhere
        assert login(user, "ola", "the-old-password").status_code != 303
        assert login(user, "ola", "the-new-password").status_code == 303
    assert "password_reset" in [row["action"] for row in svc.db.all("SELECT action FROM audit_log")]


def test_operator_can_change_a_printers_settings_but_not_add_or_delete(setup):
    """Operator 2026-12-07: the gear in the printer panel is for operators too, and they may change everything
    on the printer's page. Adding, deleting and turning off a printer stay with the administrator."""
    svc, manager, admin = setup
    user = TestClient(create_app(manager, svc.auth, svc.repo, start_manager=False))
    svc.auth.create_user("kari", "operator-password", "operator")
    with admin, user:
        login(admin)
        form = admin.get("/admin/printers/new?vendor=bambu")
        admin.post("/admin/printers", data={**BAMBU, "csrf": csrf_of(form.text)})
        (row,) = svc.repo.list()
        pid = row["id"]
        assert login(user, "kari", "operator-password").status_code == 303
        edit = user.get(f"/admin/printers/{pid}/edit")
        assert edit.status_code == 200 and "ABCD1234" not in edit.text  # the secret is never shown
        assert 'href="/"' in edit.text.split('class="actions"')[-1]      # cancel goes back to the wall
        csrf = csrf_of(edit.text)
        r = user.post(f"/admin/printers/{pid}", data={**BAMBU, "serial": "TESTSERIAL00002", "access_code": "", "csrf": csrf},
                      follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/"
        assert svc.repo.get(pid)["serial"] == "TESTSERIAL00002"
        assert svc.repo.secret(pid) == {"access_code": "ABCD1234"}       # an empty field keeps the secret
        for path, data in (("/admin/printers/bulk", {"action": "archive", "pid": pid}),
                           ("/admin/printers/bulk", {"action": "delete", "pid": pid}), ("/admin/printers", BAMBU)):
            assert user.post(path, data={**data, "csrf": csrf}, follow_redirects=False).status_code in (403, 404), path
        assert user.get("/admin/printers", follow_redirects=False).status_code in (403, 404)
        assert len(svc.repo.list()) == 1


def test_bambu_serial_of_another_length_is_saved_with_a_warning(setup):
    """Operator 2026-12-07: a serial number with one character missing was accepted without a word. Bambu Lab
    uses 15 characters; another length is saved, and the page says so."""
    svc, manager, c = setup
    with c:
        login(c)
        form = c.get("/admin/printers/new?vendor=bambu")
        r = c.post("/admin/printers", data={**BAMBU, "serial": "TESTSERIAL0001", "csrf": csrf_of(form.text)},
                   follow_redirects=False)
        (row,) = svc.repo.list()
        assert r.status_code == 303 and r.headers["location"] == f"/admin/printers/{row['id']}/edit"
        page = c.get(r.headers["location"]).text
        assert "Saved with 14 characters. A Bambu Lab serial number has 15" in page
        r = c.post(f"/admin/printers/{row['id']}", data={**BAMBU, "access_code": "", "csrf": csrf_of(page)},
                   follow_redirects=False)                    # BAMBU has 15 characters
        assert r.headers["location"] == "/admin/printers"
        assert "A Bambu Lab serial number has" not in c.get(f"/admin/printers/{row['id']}/edit").text
        form = c.get("/admin/printers/new?vendor=prusa")
        c.post("/admin/printers", data={**PRUSA, "csrf": csrf_of(form.text)})
        prusa = next(x for x in svc.repo.list() if x["vendor"] == "prusa")
        assert "A Bambu Lab serial number has" not in c.get(f"/admin/printers/{prusa['id']}/edit").text


def test_archive_moves_the_printer_to_its_own_part_and_export_needs_a_tick(setup):
    svc, manager, c = setup
    with c:
        login(c)
        c.post("/admin/printers", data={**BAMBU, "csrf": csrf_of(c.get("/").text)})
        (row,) = svc.repo.list()
        page = c.get("/admin/printers").text
        assert "Archive" in page and 'data-state="archived" aria-pressed' not in page
        c.post("/admin/printers/bulk", data={"csrf": csrf_of(page), "action": "archive", "pid": row["id"]})
        page = c.get("/admin/printers").text
        assert row["id"] not in manager.configs
        assert 'data-state="archived" aria-pressed="false">Archived <b>1</b>' in page
        assert "All printers are archived." in page and "Restore" in page
        r = c.post("/admin/printers/export", data={"csrf": csrf_of(page)})
        assert r.status_code == 400 and "Tick at least one printer" in r.text
        # A refused export keeps the ticks (printers.js then shows the archived ones when one of them is ticked).
        r = c.post("/admin/printers/export", data={"csrf": csrf_of(page), "pid": row["id"],
                                                   "passphrase": "lang-frase-123", "passphrase2": "annen-frase-123"})
        assert r.status_code == 400 and f'value="{row["id"]}" form="bulkPrinters"' in r.text
        assert re.search(r'value="%s"[^>]* checked>' % re.escape(row["id"]), r.text)
        assert "1 selected" in r.text
        assert '<details class="export-box" id="exportBox" open>' in r.text  # the passphrase fields stay in sight
        r = c.post("/admin/printers/export", data={"csrf": csrf_of(page), "pid": row["id"],
                                                   "passphrase": "lang-frase-123", "passphrase2": "lang-frase-123"})
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    data = r.json()
    assert [p["name"] for p in data["printers"]] == ["P1S verksted"] and data["secrets"]["count"] == 1
    assert "ABCD1234" not in r.text and data["users"] == []


def test_language_switch_on_a_page_answering_a_form_goes_back_to_the_form(setup):
    """An error after a POST is shown at the POST address, which cannot be opened again: the switch returns to
    the page the form was on (the referrer, from this site only), or to the page the form belongs to."""
    svc, _, c = setup
    svc.db.execute("INSERT INTO settings (key, value, updated_at) VALUES ('ui.lang_switch', 'en,uk', '2026-12-08')")
    with c:
        login(c)
        page = c.get("/admin/printers?x=1").text
        assert 'href="/lang/uk?next=/admin/printers?x=1"' in page
        r = c.post("/admin/printers/export", data={"csrf": csrf_of(page)},
                   headers={"referer": "http://testserver/admin/printers"})
        assert r.status_code == 400 and 'href="/lang/uk?next=/admin/printers"' in r.text
        r = c.post("/admin/printers/export", data={"csrf": csrf_of(page)},
                   headers={"referer": "https://elsewhere.example/admin/printers"})
        assert 'href="/lang/uk?next=/admin/printers"' in r.text and "elsewhere" not in r.text
        r = c.post("/admin/printers/export", data={"csrf": csrf_of(page)})
        assert 'href="/lang/uk?next=/admin/printers"' in r.text


def test_language_switch_after_an_error_on_a_printer_works_for_an_operator(setup):
    """Quality review 2026-12-16: it led to the list of printers, which only administrators may open."""
    svc, _, c = setup
    svc.db.execute("INSERT INTO settings (key, value, updated_at) VALUES ('ui.lang_switch', 'en,uk', '2026-12-08')")
    svc.auth.create_user("ola", "operator-password", "operator")
    with c:
        login(c)
        c.post("/admin/printers", data={**BAMBU, "csrf": csrf_of(c.get("/admin/printers/new?vendor=bambu").text)})
        pid = svc.db.one("SELECT id FROM printers")["id"]
        c.cookies.clear()
        login(c, "ola", "operator-password")
        page = c.get(f"/admin/printers/{pid}/edit").text
        r = c.post(f"/admin/printers/{pid}", data={**BAMBU, "name": "", "access_code": "", "csrf": csrf_of(page)})
        assert r.status_code == 400
        to = re.search(r'href="(/lang/uk[^"]*)"', r.text).group(1)
        assert to == f"/lang/uk?next=/admin/printers/{pid}/edit"
        assert c.get(to, follow_redirects=True).status_code == 200


def _address_rows(svc):
    return [dict(r) for r in svc.db.all(
        "SELECT actor, target, detail FROM audit_log WHERE action = 'printer_address_changed'")]


@pytest.mark.parametrize("data", [BAMBU, PRUSA])
def test_a_new_address_without_the_code_drops_the_stored_code(setup, data):
    """Security review 2026-12-10: a printer moved to another address must not take its code along, or anyone allowed
    to edit it could point it at their own machine and receive the code."""
    svc, _, c = setup
    with c:
        login(c)
        c.post("/admin/printers", data={**data, "csrf": csrf_of(c.get("/").text)})
        (row,) = svc.repo.list()
        svc.repo.set_fingerprint(row["id"], "AA:BB")
        edit = {**data, "host": "192.168.50.99:8443", "access_code": "", "username": "", "password": "",
                "csrf": csrf_of(c.get("/").text)}
        assert c.post(f"/admin/printers/{row['id']}", data=edit, follow_redirects=False).status_code == 303
        assert svc.repo.get(row["id"])["host"] == "192.168.50.99:8443"
        assert not svc.repo.has_secret(row["id"]) and svc.repo.fingerprint(row["id"]) is None
        # shown as needing its code, on the Edit page where the list's Details went (2026-12-18)
        assert "<dd>missing</dd>" in c.get(f"/admin/printers/{row['id']}/edit").text
    (audit_row,) = _address_rows(svc)
    assert audit_row["actor"] == "admin" and audit_row["target"] == row["id"]
    assert audit_row["detail"] == f"{data['host']} -> 192.168.50.99:8443; stored code removed"


def test_a_new_address_with_the_code_stores_the_new_code(setup):
    svc, _, c = setup
    with c:
        login(c)
        c.post("/admin/printers", data={**BAMBU, "csrf": csrf_of(c.get("/").text)})
        (row,) = svc.repo.list()
        edit = {**BAMBU, "host": "192.168.50.98", "access_code": "WXYZ9876", "csrf": csrf_of(c.get("/").text)}
        assert c.post(f"/admin/printers/{row['id']}", data=edit, follow_redirects=False).status_code == 303
    assert svc.repo.secret(row["id"]) == {"access_code": "WXYZ9876"}
    (audit_row,) = _address_rows(svc)
    assert audit_row["detail"] == "192.168.50.20 -> 192.168.50.98"
    assert "ABCD1234" not in str(audit_row) and "WXYZ9876" not in str(audit_row)


def test_the_same_address_keeps_the_code_and_writes_no_address_line(setup):
    svc, _, c = setup
    with c:
        login(c)
        c.post("/admin/printers", data={**BAMBU, "csrf": csrf_of(c.get("/").text)})
        (row,) = svc.repo.list()
        edit = {**BAMBU, "name": "Renamed", "access_code": "", "csrf": csrf_of(c.get("/").text)}
        assert c.post(f"/admin/printers/{row['id']}", data=edit, follow_redirects=False).status_code == 303
    assert svc.repo.secret(row["id"]) == {"access_code": "ABCD1234"} and _address_rows(svc) == []


def test_an_operator_may_edit_a_printer_but_not_its_address(setup):
    svc, _, c = setup
    svc.auth.create_user("ola", "operator-password", "operator")
    with c:
        login(c)
        c.post("/admin/printers", data={**BAMBU, "csrf": csrf_of(c.get("/").text)})
    (row,) = svc.repo.list()
    op = TestClient(c.app)
    with op:
        login(op, "ola", "operator-password")
        page = op.get(f"/admin/printers/{row['id']}/edit").text
        assert re.search(r'<input name="host"[^>]*readonly', page)
        assert "Only an administrator can change the address." in page
        csrf = csrf_of(page)
        moved = {**BAMBU, "host": "192.168.50.99", "access_code": "", "csrf": csrf}
        assert op.post(f"/admin/printers/{row['id']}", data=moved, follow_redirects=False).status_code == 403
        renamed = {**BAMBU, "name": "Renamed by operator", "access_code": "", "csrf": csrf}
        assert op.post(f"/admin/printers/{row['id']}", data=renamed, follow_redirects=False).status_code == 303
    after = svc.repo.get(row["id"])
    assert after["host"] == "192.168.50.20" and after["name"] == "Renamed by operator"
    assert svc.repo.secret(row["id"]) == {"access_code": "ABCD1234"} and _address_rows(svc) == []
