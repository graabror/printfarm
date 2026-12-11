"""Test connection on the printer form (feedback farm-42, operator 2026-12-11): tries what is in the form without
saving, says what the printer answered or why not, and keeps the rules of saving (who may test what, and a new
address never gets the stored code)."""
from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from app.adapters import probe as probe_mod
from app.adapters.base import AuthenticationError, CertificateMismatch, PrinterUnreachable
from app.adapters.registry import AdapterFactory
from app.domain.manager import StatusManager
from app.domain.status import StatusDelta
from app.web.app import create_app
from tests.conftest import VIEWER_PW, Services, csrf_of, login

BAMBU = {"vendor": "bambu", "name": "P1S verksted", "model": "P1S", "host": "192.168.50.20",
         "serial": "TESTSERIAL00001", "access_code": "ABCD1234"}


class FakeAdapter:
    """Behaves like an adapter's run(): reports, raises, or logs in and stays silent."""

    def __init__(self, mode: str = "ok") -> None:
        self.mode = mode
        self.closed = False

    async def run(self, sink) -> None:
        if self.mode == "auth":
            raise AuthenticationError("refused")
        if self.mode == "cert":
            raise CertificateMismatch("other")
        if self.mode == "unreach":
            raise PrinterUnreachable("timeout")
        sink.session_started()
        if self.mode == "ok":
            sink.update(StatusDelta(firmware="01.08.00.00"))
            sink.update(StatusDelta(state="IDLE", wifi_dbm=-58))
        await asyncio.sleep(3600)

    async def close(self) -> None:
        self.closed = True


@pytest.mark.parametrize("mode,why", [("auth", "auth"), ("cert", "cert"), ("unreach", "unreach")])
def test_probe_names_why_the_printer_did_not_answer_and_closes_the_connection(mode, why):
    a = FakeAdapter(mode)
    assert asyncio.run(probe_mod.probe(a, timeout_s=2)) == {"ok": False, "why": why}
    assert a.closed


def test_probe_returns_the_first_status_and_closes_the_connection():
    a = FakeAdapter("ok")
    res = asyncio.run(probe_mod.probe(a, timeout_s=2))
    assert res["ok"] and res["values"]["state"] == "IDLE" and res["values"]["firmware"] == "01.08.00.00"
    assert a.closed


def test_probe_says_logged_in_without_status_when_nothing_comes():
    # On a Bambu a wrong serial number gives exactly this: the login is accepted and no status ever comes
    assert asyncio.run(probe_mod.probe(FakeAdapter("silent"), timeout_s=0.2)) == {"ok": False, "why": "no_status"}


@pytest.fixture
def farm(tmp_path, monkeypatch):
    svc = Services(str(tmp_path / "db.sqlite3"))
    svc.auth.create_user("ola", "operator-password", "operator")
    client = TestClient(create_app(StatusManager([], AdapterFactory(svc.repo)), svc.auth, svc.repo,
                                   start_manager=False))
    calls = []
    mode = {"v": "ok"}

    def fake_build(cfg, secret, fingerprint):
        calls.append({"host": cfg.host, "serial": cfg.serial, "secret": dict(secret), "fp": fingerprint})
        return FakeAdapter(mode["v"])

    monkeypatch.setattr(probe_mod, "build", fake_build)
    with client:
        login(client)
        client.post("/admin/printers", data={**BAMBU, "csrf": csrf_of(client.get("/").text)})
    (row,) = svc.repo.list()
    return svc, client, row, calls, mode


def _test(client, pid, **form):
    return client.post("/admin/printers/test",
                       data={**BAMBU, "access_code": "", "id": pid, "csrf": csrf_of(client.get("/").text), **form})


def test_it_tests_the_form_with_the_stored_code_and_saves_nothing(farm):
    svc, c, row, calls, _ = farm
    with c:
        login(c)
        r = _test(c, row["id"], name="Another name", serial="TESTSERIAL00002")
    assert r.status_code == 200 and r.json()["ok"]
    assert r.json()["text"] == "The printer answers · Firmware 01.08.00.00 · Wi-Fi -58 dBm"
    assert calls == [{"host": "192.168.50.20", "serial": "TESTSERIAL00002", "secret": {"access_code": "ABCD1234"},
                      "fp": None}]
    saved = svc.repo.get(row["id"])
    assert saved["name"] == "P1S verksted" and saved["serial"] == "TESTSERIAL00001"  # nothing saved
    assert "ABCD1234" not in r.text
    assert svc.db.one("SELECT detail FROM audit_log WHERE action = 'printer_tested'")["detail"] == "ok"


def test_a_new_address_never_gets_the_stored_code(farm):
    _, c, row, calls, _ = farm
    with c:
        login(c)
        r = _test(c, row["id"], host="192.168.50.99")
        assert r.json() == {"ok": False, "text": "Enter the code too: a new address never gets the stored one."}
        assert calls == []
        r = _test(c, row["id"], host="192.168.50.99", access_code="NEWCODE1")
    assert r.json()["ok"] and calls[0]["secret"] == {"access_code": "NEWCODE1"} and calls[0]["fp"] is None


def test_an_operator_tests_a_printer_but_not_a_new_address_or_a_new_printer(farm):
    _, c, row, calls, _ = farm
    with c:
        c.cookies.clear()
        login(c, "ola", "operator-password")
        assert _test(c, row["id"]).json()["ok"]
        assert _test(c, row["id"], host="192.168.50.99", access_code="NEWCODE1").status_code == 403
        assert _test(c, "").status_code == 403
    assert len(calls) == 1


def test_a_viewer_cannot_test(farm):
    _, c, row, calls, _ = farm
    with c:
        c.cookies.clear()
        login(c, "leser", VIEWER_PW)
        assert _test(c, row["id"]).status_code == 403
    assert calls == []


def test_the_answer_says_what_to_check(farm):
    _, c, row, _, mode = farm
    with c:
        login(c)
        mode["v"] = "auth"
        assert _test(c, row["id"]).json() == {
            "ok": False, "text": "The printer refused the login: check the access code and the serial number."}
        mode["v"] = "unreach"
        assert "No answer at this address" in _test(c, row["id"]).json()["text"]


def test_the_edit_page_has_the_button_and_says_what_it_does(farm):
    _, c, row, _, _ = farm
    with c:
        login(c)
        page = c.get(f"/admin/printers/{row['id']}/edit").text
    assert 'id="connTest"' in page and "Tries what is in the form now, without saving." in page
    assert "js/printer_form.js" in page


def test_refusals_come_in_the_users_language(farm):
    _, c, row, calls, _ = farm
    with c:
        login(c)
        c.cookies.set("pf_lang", "nb")
        nf = _test(c, "nope")
        c.cookies.clear()
        login(c, "ola", "operator-password")
        c.cookies.set("pf_lang", "nb")
        moved = _test(c, row["id"], host="192.168.50.99", access_code="NEWCODE1")
    assert nf.status_code == 404 and moved.status_code == 403 and calls == []
    from app.i18n import Msg, Translator
    tr = Translator()
    assert nf.json()["text"] == tr.text(Msg("printer.err.not_found"), "nb")
    assert moved.json()["text"] == tr.text(Msg("printer.host_admin_only"), "nb")
    assert nf.json()["text"] != tr.text(Msg("printer.err.not_found"), "en")
