"""The model a printer names itself, against the registered one (feedback 2026-12-11: a P2S had been registered
as a P1S, and nothing said so). Shown on the tile, in the panel, on the edit page and in Test connection; it blocks
nothing."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.adapters import probe as probe_mod
from app.adapters.bambu.codec import BambuStatusParser, reported_model
from app.adapters.registry import AdapterFactory
from app.domain.manager import StatusManager
from app.domain.status import StatusDelta
from app.i18n import Translator
from app.web.app import create_app
from app.web.tiles import tile as build_tile
from tests.conftest import Services, csrf_of, login
from tests.fakes.bambu import fixture
from tests.test_cards_k7_k12 import _view

BAMBU = {"vendor": "bambu", "name": "P1S verksted", "model": "P1S", "host": "192.168.50.20",
         "serial": "TESTSERIAL00001", "access_code": "ABCD1234"}


def test_the_model_comes_from_a_real_get_version():
    msg = fixture("real/p2s_01.03.00.00_get_version.json")
    assert BambuStatusParser().parse(msg).values == {"firmware": "01.03.00.00", "reported_model": "P2S"}


@pytest.mark.parametrize("name,model", [("Bambu Lab P2S", "P2S"), ("Bambu Lab H2C", "H2C"), ("Bambu Lab X1 Carbon", "X1C"),
                                        ("Bambu Lab A1 Mini", "A1 mini"), ("WTM", None), ("", None), (None, None),
                                        ("Bambu Lab Z9", None)])
def test_only_a_name_we_know_becomes_a_model(name, model):
    assert reported_model(name) == model


def _with_model(model):
    base = _view({"state": "IDLE", "errors": []})
    return {**base, "fields": {**base["fields"], "reported_model": {"known": True, "value": model}}}


def test_the_tile_warns_when_the_printer_names_another_model():
    t = build_tile(_with_model("P2S"), Translator(), "en")
    (w,) = t["errors"]
    assert w == {"code": None, "severity": "warning", "hint": None,
                 "text": "Registered as P1S, but the printer reports P2S. Change the model under Edit."}
    assert t["cls"] == "idle" and not t["attention"]  # a warning only; it blocks and flags nothing


def test_no_warning_when_the_model_agrees_or_is_unknown():
    assert build_tile(_with_model("P1S"), Translator(), "en")["errors"] == []
    assert build_tile(_view({"state": "IDLE", "errors": []}), Translator(), "en")["errors"] == []  # older views  # older views have no such field


@pytest.fixture
def farm(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    manager = StatusManager([], AdapterFactory(svc.repo))
    client = TestClient(create_app(manager, svc.auth, svc.repo, start_manager=False))
    with client:
        login(client)
        client.post("/admin/printers", data={**BAMBU, "csrf": csrf_of(client.get("/").text)})
    (row,) = svc.repo.list()
    return svc, manager, client, row


def _reports(manager, pid, model):
    snap = manager._snapshots[pid]
    snap.apply(StatusDelta(reported_model=model), 0.0, datetime.now(timezone.utc))


def test_the_edit_page_offers_the_model_the_printer_names(farm):
    _, manager, c, row = farm
    with c:
        login(c)
        assert 'id="modelUse"' not in c.get(f"/admin/printers/{row['id']}/edit").text
        _reports(manager, row["id"], "P2S")
        page = c.get(f"/admin/printers/{row['id']}/edit").text
    assert "The printer reports P2S, but it is registered as P1S." in page
    assert 'id="modelUse" data-model="P2S"' in page and "Use P2S" in page
    # the label holds only the select: the warning and the button stand after it, and describe the select
    label = page[page.index('<select name="model"') - 200:page.index("</select>")]
    assert "modelUse" not in label and 'aria-describedby="modelWarn"' in label
    assert page.index("</select>") < page.index('id="modelWarn"') < page.index('id="modelUse"')
    assert page.index("</select>") + 20 > page.index("</label>", page.index("</select>"))


def test_test_connection_names_the_model_and_warns(farm, monkeypatch):
    _, _, c, row = farm

    class Fake:
        async def run(self, sink):
            sink.session_started()
            sink.update(StatusDelta(firmware="01.03.00.00", reported_model="P2S"))
            sink.update(StatusDelta(state="IDLE"))
            await asyncio.sleep(3600)

        async def close(self):
            pass

    monkeypatch.setattr(probe_mod, "build", lambda cfg, secret, fp: Fake())
    with c:
        login(c)
        r = c.post("/admin/printers/test", data={**BAMBU, "access_code": "", "id": row["id"],
                                                 "csrf": csrf_of(c.get("/").text)}).json()
        ok = c.post("/admin/printers/test", data={**BAMBU, "model": "P2S", "access_code": "", "id": row["id"],
                                                  "csrf": csrf_of(c.get("/").text)}).json()
    assert r == {"ok": True, "warn": True, "text": "The printer answers · P2S · Firmware 01.03.00.00. "
                                                   "The printer reports P2S, but it is registered as P1S."}
    assert ok == {"ok": True, "warn": False, "text": "The printer answers · P2S · Firmware 01.03.00.00"}
