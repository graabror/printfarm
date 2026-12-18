"""Control from the cards (docs/features/tiles-and-control.md): pause, resume and cancel."""
from __future__ import annotations

import re
import time

import httpx
import pytest

from app.adapters.base import ControlRejected, PrinterConfig
from app.adapters.bambu.codec import print_control
from app.adapters.prusalink.adapter import PrusaLinkAdapter
from app.domain import jobs as J
from app.domain.control import GIVE_UP_AFTER_S, WARN_AFTER_S, ControlError, PrinterControl
from app.domain.eventlog import EventLog
from app.domain.status import PrinterError, PrintState
from tests.conftest import wait_until
from tests.fakes.prusalink import FakePrusaLink
from tests.test_jobs import Env

pytestmark = pytest.mark.anyio


def _control(e):
    ev = EventLog(e.db, e.m)
    return PrinterControl(e.db, e.m, eventlog=ev, on_job_control=e.svc.operator_controlled), ev


async def _printing(e, pid="p1s"):
    jid = await e.uploaded_job(pid)
    await e.svc.request_start(jid, "ola", plate_confirmed=True)
    await wait_until(lambda: e.state(jid) == J.START_OBSERVED, msg="startet")
    return jid


def test_bambu_payloads_match_openbambuapi():
    assert print_control("s1", "pause") == {"print": {"sequence_id": "s1", "command": "pause", "param": ""}}
    assert print_control("s2", "stop")["print"]["command"] == "stop"
    with pytest.raises(ValueError):
        print_control("s3", "home")


async def test_pause_resume_and_available_actions(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        c, ev = _control(e)
        assert c.available("p1s") == []  # idle: nothing to control
        await _printing(e)
        assert c.available("p1s") == ["pause", "stop"]
        assert c.needs_confirm("p1s", "stop") and not c.needs_confirm("p1s", "pause")
        msg = await c.request("p1s", "pause", "ola")
        assert msg.key == "flash.control_pause" and e.ctl("p1s").control_requests == ["pause"]
        assert c.available("p1s") == ["stop"]  # one request at a time, but Cancel waits for nothing (D1)
        with pytest.raises(ControlError) as err:
            await c.request("p1s", "pause", "ola")
        assert err.value.message.key == "control.err.pending"
        await wait_until(lambda: c._state("p1s") == "PAUSED")
        c.tick()
        assert "p1s" not in c.pending and c.available("p1s") == ["resume", "stop"]
        assert not any('"job.note.stopped"' in (x["detail"] or "") for x in e.svc.events(e.svc.list()[0]["id"]))
        await c.request("p1s", "resume", "ola")
        await wait_until(lambda: c._state("p1s") == "PRINTING")
        c.tick()
        assert [r["detail"] for r in ev.query(source="printer")][0].count("control_confirmed") == 1


async def test_stop_needs_confirmation_and_becomes_cancelled(clock, tmp_path):
    """P2S and H2S report FAILED on a cancel. Cancelled from the app must still become CANCELLED."""
    async with Env(clock, tmp_path) as e:
        c, _ = _control(e)
        jid = await _printing(e)
        with pytest.raises(ControlError) as err:
            await c.request("p1s", "stop", "ola")
        assert err.value.message.key == "control.err.confirm" and e.ctl("p1s").control_requests == []
        await c.request("p1s", "stop", "ola", confirmed=True)
        await wait_until(lambda: e.svc.get(jid)["outcome"] is not None, msg="utfall")
        job = e.svc.get(jid)
        assert job["outcome"] == "CANCELLED" and job["stop_requested_by"] == "ola"
        assert any('"job.ev.control_stop"' in (x["detail"] or "") for x in e.svc.events(jid))


async def test_resume_after_printer_paused_with_error_needs_confirmation(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        c, _ = _control(e)
        await _printing(e)
        e.ctl("p1s").push(state=PrintState.PAUSED, errors=[PrinterError("0300_8003", "Spaghetti", "error")])
        await wait_until(lambda: c._state("p1s") == "PAUSED")
        assert c.needs_confirm("p1s", "resume")
        with pytest.raises(ControlError):
            await c.request("p1s", "resume", "ola")
        await c.request("p1s", "resume", "ola", confirmed=True)


async def test_a_note_the_app_knows_is_no_fault_does_not_need_a_confirmation(clock, tmp_path):
    """HMS 0070 (LAN-only liveview was off at start-up) is a note: a paused P2S that has only it resumes like any
    pause, also from the bulk action (operator 2026-12-11, review L1). A real error beside it still asks."""
    async with Env(clock, tmp_path) as e:
        c, _ = _control(e)
        await _printing(e)
        e.ctl("p1s").push(state=PrintState.PAUSED, errors=[PrinterError("HMS_0500_0600_0002_0070", None, "warning")])
        await wait_until(lambda: c._state("p1s") == "PAUSED")
        assert not c.needs_confirm("p1s", "resume")
        e.ctl("p1s").push(state=PrintState.PAUSED, errors=[PrinterError("HMS_0500_0600_0002_0070", None, "warning"),
                                                            PrinterError("0300_8003", "Spaghetti", "error")])
        await wait_until(lambda: len(e.m.snapshot("p1s").get("errors").value or []) == 2)
        assert c.needs_confirm("p1s", "resume")


async def test_rejected_and_unconfirmed_commands(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        c, ev = _control(e)
        jid = await _printing(e)
        e.ctl("p1s").control_mode = "reject"
        with pytest.raises(ControlError) as err:
            await c.request("p1s", "stop", "ola", confirmed=True)
        assert err.value.message.key == "control.err.rejected" and "p1s" not in c.pending
        assert e.svc.get(jid)["stop_requested_by"] is None  # rejected: not marked as cancelled
        e.ctl("p1s").control_mode = "ignore"  # kvitterer, men ingenting skjer
        await c.request("p1s", "pause", "ola")
        clock.advance(WARN_AFTER_S + 1)
        c.tick()
        assert c.pending["p1s"].warned and c.pending_text("p1s").key == "control.not_confirmed.pause"
        clock.advance(GIVE_UP_AFTER_S)
        c.tick()
        assert "p1s" not in c.pending  # gives up, never sends again
        assert e.ctl("p1s").control_requests == ["stop", "pause"]
        levels = [r["level"] for r in ev.query(source="printer") if "control" in r["detail"]]
        assert levels.count("warning") >= 2


async def test_read_only_printer_has_no_controls(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        c, _ = _control(e)
        await _printing(e)
        cfg = e.m.configs["p1s"]
        e.m.configs["p1s"] = PrinterConfig(**{**cfg.__dict__, "read_only": True})
        assert c.available("p1s") == []
        with pytest.raises(ControlError):
            await c.request("p1s", "pause", "ola")


# --- PrusaLink ------------------------------------------------------------------------------
class ControlFake(FakePrusaLink):
    def __init__(self) -> None:
        super().__init__()
        self.job = {"id": 42, "state": "PRINTING", "file": {"name": "BRIKKE~1.BGC", "display_name": "brikke_pf1.bgcode"}}
        self.calls = []

    def handle(self, req: httpx.Request) -> httpx.Response:
        if req.url.path.startswith("/api/v1/job/") and self._auth_ok(req):
            self.calls.append((req.method, req.url.path))
            return httpx.Response(409 if self.job is None or self.job["state"] == "FINISHED" else 204)
        return super().handle(req)


def _prusa(fake):
    cfg = PrinterConfig(id="core", name="CORE One", vendor="prusa", model="CORE One", transport="prusalink",
                        stale_after_s=10, host="10.0.0.2")
    return PrusaLinkAdapter(cfg, "maker", "testpassord", transport=fake.transport())


async def test_prusalink_control_uses_current_job_id():
    fake = ControlFake()
    a = _prusa(fake)
    await a.send_control("pause", "brikke_pf1.bgcode")
    await a.send_control("resume", "brikke_pf1.bgcode")
    await a.send_control("stop", "brikke_pf1.bgcode")
    assert fake.calls == [("PUT", "/api/v1/job/42/pause"), ("PUT", "/api/v1/job/42/resume"), ("DELETE", "/api/v1/job/42")]
    with pytest.raises(ControlRejected):
        await a.send_control("stop", "en_annen_jobb.bgcode")  # the printer shows something else: nothing is sent
    assert len(fake.calls) == 3
    fake.job["state"] = "FINISHED"
    with pytest.raises(ControlRejected):
        await a.send_control("pause", "brikke_pf1.bgcode")  # 409
    fake.job = None
    with pytest.raises(ControlRejected):
        await a.send_control("pause", None)  # 204 on /api/v1/job: no job


# --- web: actions on the card and the endpoint ----------------------------------------------
from tests.test_web_jobs import web  # noqa: E402,F401  (fixture)


def test_tile_actions_and_endpoint(web):
    from tests.conftest import csrf_of, login
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")
        factory.controls["core"].push(state=PrintState.PRINTING, job_name="noe_fra_skjermen.bgcode", progress_pct=12.0)
        deadline = time.time() + 3
        tile = None
        while time.time() < deadline:
            tile = {t["id"]: t for t in c.get("/api/wall").json()["tiles"]}["core"]
            if tile["state_code"] == "PRINTING":
                break
        assert tile["card_action"] == "pause" and tile["control"] == ["pause", "stop"]
        assert tile["control_confirm"] == {"pause": False, "stop": True} and tile["app_job"] is False
        token = csrf_of(c.get("/").text)
        r = c.post("/api/printers/core/control", json={"action": "stop"}, headers={"X-CSRF-Token": token})
        assert r.status_code == 409 and "потрібно підтвердити" in r.json()["message"]
        r = c.post("/api/printers/core/control", json={"action": "pause"}, headers={"X-CSRF-Token": token})
        assert r.status_code == 200 and r.json()["message"] == "Паузу надіслано на CORE One"
        assert c.post("/api/printers/core/control", json={"action": "pause"}).status_code == 403  # CSRF
        assert r.json()["ok"] is True


def test_pause_with_warning_needs_attention():
    """The printer paused itself with a warning (for example a filament runout): waits for a person."""
    from app.web.tiles import classify
    f = lambda v: {"known": True, "value": v}  # noqa: E731
    view = {"connection": "CONNECTED", "freshness": "FRESH",
            "fields": {"state": f("PAUSED"), "errors": f([{"code": "X", "severity": "warning"}])}}
    c = classify(view)
    assert (c["cls"], c["attention"], c["reasons"]) == ("pause", True, ["attn.paused_error"])
    view["fields"]["errors"] = f([])
    assert classify(view)["attention"] is False  # paused by the operator


def test_two_nozzle_temperatures_from_h2c_capture():
    """H2C: one temperature per nozzle from device.extruder.info, packed as (target << 16) | actual."""
    import json as _json
    from pathlib import Path
    from app.adapters.bambu.codec import BambuStatusParser
    msg = _json.loads((Path(__file__).parent / "fixtures/bambu/real/h2c_01.01.05.00_push_full.json").read_text())
    d = BambuStatusParser("H2C").parse(msg)
    assert d.values["nozzles"] == (
        {"id": 0, "temp": 72.0, "target": 25.0, "active": False, "diameter": 0.8, "flow": "High Flow", "side": "right"},
        {"id": 1, "temp": 260.0, "target": 260.0, "active": True, "diameter": 0.8, "flow": "High Flow", "side": "left"})
    assert d.values["nozzle_diameter"] == 0.8  # both mounted nozzles agree
    assert "nozzles" not in (BambuStatusParser("P1S").parse(msg).values)  # one nozzle: not set


def test_panel_fields_unnamed_job_and_heating_arrow():
    from app.i18n import Translator
    from app.web.tiles import tile
    from app.db import Database
    import tempfile, os
    f = lambda v: {"known": True, "value": v}  # noqa: E731
    fields = {k: {"known": False, "value": None} for k in (
        "state", "raw_state", "progress_pct", "remaining_s", "job_name", "errors", "firmware", "nozzle_diameter",
        "nozzle_temp", "nozzle_target", "bed_temp", "bed_target", "chamber_temp", "filament", "trays", "nozzles")}
    fields.update(state=f("PRINTING"), job_name=f(""), progress_pct=f(43.0), errors=f([]), bed_temp=f(100.0),
                  bed_target=f(100.0), nozzles=f(({"id": 0, "temp": 66.0, "target": 25.0, "active": False},
                                                  {"id": 1, "temp": 260.0, "target": 260.0, "active": True})))
    view = {"id": "h2c", "name": "H2C", "vendor": "bambu", "model": "H2C", "simulated": False, "connection": "CONNECTED",
            "freshness": "FRESH", "fields": fields, "last_contact_age_s": 0}
    tr = Translator(Database(os.path.join(tempfile.mkdtemp(), "t.sqlite3")))
    t = tile(view, tr, "en")
    assert t["d"]["job"] == "Job name not reported"  # not "no job" while it is printing
    assert [(x["label"], x["value"], x["active"]) for x in t["temps"]] == [
        ("Nozzle 1", "66 °C → 25 °C", False), ("Nozzle 2", "260 °C", True), ("Bed", "100 °C", False)]



def test_card_badges_k2_text_and_unknown():
    """K2: label line with text (not only colour). Unknown is shown as unknown; error and maintenance only when
    they apply.
    """
    from app.i18n import Translator
    from app.web.tiles import tile
    from app.db import Database
    import tempfile, os
    f = lambda v: {"known": True, "value": v}  # noqa: E731
    u = {"known": False, "value": None}
    keys = ("state", "raw_state", "progress_pct", "remaining_s", "job_name", "errors", "firmware", "nozzle_diameter",
            "nozzle_temp", "nozzle_target", "bed_temp", "bed_target", "chamber_temp", "filament", "trays", "nozzles",
            "wifi_dbm")
    tr = Translator(Database(os.path.join(tempfile.mkdtemp(), "t.sqlite3")))

    def badges(conn="CONNECTED", maintenance=False, **vals):
        fields = {k: dict(u) for k in keys}
        fields.update(state=f("IDLE"), **{k: f(v) for k, v in vals.items()})
        view = {"id": "p", "name": "P", "vendor": "bambu", "model": "P1S", "simulated": False, "connection": conn,
                "freshness": "FRESH", "fields": fields, "last_contact_age_s": 0}
        return [(b["kind"], b["tone"], b["text"]) for b in tile(view, tr, "uk", maintenance=maintenance)["badges"]]

    # Since 1.0.16 only what the tile's bottom line reads (improvement 8): connection, Wi-Fi, maintenance, hours.
    assert badges(errors=[], firmware="01.09.00.00", wifi_dbm=-52) == [
        ("conn", "ok", "Підключено"), ("wifi", "ok", "Wi-Fi сильний")]
    got = badges(wifi_dbm=-78, errors=[{"code": "0300_4000", "message": "Dyse tett", "severity": "error"}],
                 maintenance=True)
    assert got == [("conn", "ok", "Підключено"), ("wifi", "bad", "Wi-Fi слабкий"), ("maint", "warn", "На обслуговуванні")]
    assert [b[0] for b in badges()] == ["conn", "wifi"]  # unknown errors and firmware: no badge
    off = badges(conn="DISCONNECTED")
    assert off[0][1] == "bad" and ("wifi", "unknown", "Wi-Fi невідомо") in off

async def test_leftover_cancel_code_does_not_block_new_start(clock, tmp_path):
    """P2S keeps PRINT_ERROR_0300_400C after a cancel. It does not block a new start; other errors do."""
    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded_job("p1s")
        e.ctl("p1s").push(state=PrintState.FAILED, job_name="gammel",
                          errors=[PrinterError("PRINT_ERROR_0300_400C", "The task was canceled.", "error")])
        await wait_until(lambda: e.m.view("p1s")["fields"]["state"]["value"] == "FAILED")
        assert "job.block.errors" not in [m.key for m in e.svc.start_blockers(e.svc.get(jid))]
        e.ctl("p1s").push(errors=[PrinterError("PRINT_ERROR_0300_400C", "x", "error"),
                                  PrinterError("HMS_0300_0100_0001_0003", "Varmeseng", "error")])
        await wait_until(lambda: len(e.m.view("p1s")["fields"]["errors"]["value"]) == 2)
        assert "job.block.errors" in [m.key for m in e.svc.start_blockers(e.svc.get(jid))]


def test_form_family_for_model_pictures():
    from app.models import form_family
    assert form_family("bambu", "P2S") == "enclosed" and form_family("bambu", "H2C") == "enclosed"
    assert form_family("bambu", "A1 mini") == "bedslinger" and form_family("bambu", "P1P") == "open"
    assert form_family("prusa", "CORE One L") == "prusa-enclosed" and form_family("prusa", "MK4S") == "bedslinger"
    assert form_family("bambu", "Ny modell") == "enclosed"  # a new model: the family's image automatically


# --- P1: to maintenance ---------------------------------------------------------------------
async def test_maintenance_blocks_new_starts_and_queue(clock, tmp_path):
    from app.domain.maintenance import Maintenance
    async with Env(clock, tmp_path) as e:
        mt = Maintenance(e.db)
        e.svc.in_maintenance = mt.is_on
        jid = await e.uploaded_job("p1s")
        assert mt.set("p1s", True, "ola") and not mt.set("p1s", True, "ola")  # one click, no double change
        assert "job.block.maintenance" in [m.key for m in e.svc.start_blockers(e.svc.get(jid))]
        from tests.fakes import files as ff
        fid = e.svc.archive.add(ff.bambu_3mf(e.tmp / "vedl.gcode.3mf"), "Lokk.gcode.3mf", "ola")
        e.svc.requests.create(fid, user="ola", printer="p1s")
        e.svc.requests.tick()
        assert e.svc.requests.printer_status["p1s"].message.key == "job.block.maintenance"
        assert not e.svc.requests.printer_status["p1s"].force  # no override
        mt.set("p1s", False, "ola")
        assert "job.block.maintenance" not in [m.key for m in e.svc.start_blockers(e.svc.get(jid))]
        assert Maintenance(e.db).is_on("p1s") is False  # stored, also after a restart


def test_maintenance_tile_is_calm_even_when_disconnected():
    from app.web.tiles import classify
    f = lambda v: {"known": True, "value": v}  # noqa: E731
    off = {"connection": "DISCONNECTED", "freshness": "STALE", "fields": {"state": {"known": False, "value": None},
                                                                          "errors": f([])}}
    assert classify(off)["attention"] is True  # without maintenance: "No contact" on Attention
    c = classify(off, maintenance=True)
    assert (c["cls"], c["attention"]) == ("maint", False)
    printing = {"connection": "CONNECTED", "freshness": "FRESH", "fields": {"state": f("PRINTING"), "errors": f([])}}
    assert classify(printing, maintenance=True)["cls"] == "print"  # a print in progress continues and is shown as before


def test_maintenance_toggle_endpoint(web):
    from tests.conftest import csrf_of, login
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")
        token = re.search(r'data-csrf="([^"]+)"', c.get("/").text).group(1)
        assert c.post("/api/printers/core/maintenance", json={"on": True}).status_code == 403  # CSRF
        r = c.post("/api/printers/core/maintenance", json={"on": True}, headers={"X-CSRF-Token": token})
        assert r.status_code == 200 and "переведено на обслуговування" in r.json()["message"]
        tile = {t["id"]: t for t in c.get("/api/wall").json()["tiles"]}["core"]
        assert tile["maintenance"] is True and tile["cls"] == "maint" and not tile["attention"]
        assert any("maintenance_on" in (row["detail"] or "") for row in c.app.state.eventlog.query(source="printer"))
        c.post("/api/printers/core/maintenance", json={"on": False}, headers={"X-CSRF-Token": token})
        assert {t["id"]: t for t in c.get("/api/wall").json()["tiles"]}["core"]["maintenance"] is False


def test_enclosed_bambu_models_use_the_operator_photos(tmp_path, monkeypatch):
    """Operator 2026-11-25: the H2 series, the other enclosed Bambu models and CORE One are shown with an image.
    Otherwise a drawing.
    """
    from pathlib import Path
    from app import models
    from app.models import model_photo
    monkeypatch.setattr(models, "PHOTO_DIR", tmp_path)
    monkeypatch.setattr(models, "PHOTO_RECHECK_S", 0)  # a picture put in the folder counts at once here (app: 30 s)
    built_in = models.BUILT_IN_PHOTO_DIR
    monkeypatch.setattr(models, "BUILT_IN_PHOTO_DIR", None)
    # With no picture of the installation's own and none with the app: drawings.
    assert model_photo("bambu", "H2D") is None and model_photo("prusa", "CORE One") is None
    for name in models.PHOTO_NAMES:
        (tmp_path / name).write_bytes(b"\x89PNG" + b"0" * 100)
    assert model_photo("bambu", "H2D") == model_photo("bambu", "H2S") == "/printer-images/bambu-h2.png"
    assert model_photo("bambu", "P1S") == model_photo("bambu", "X1C") == "/printer-images/bambu-enclosed.png"
    assert model_photo("bambu", "A1") is None and model_photo("bambu", "P1P") is None
    assert model_photo("prusa", "CORE One") == model_photo("prusa", "CORE One L") == "/printer-images/prusa-core-one.png"
    assert model_photo("prusa", "MK4S") == model_photo("prusa", "MK4") == "/printer-images/prusa-mk4.png"
    assert model_photo("prusa", "XL") == "/printer-images/prusa-xl.png"
    assert model_photo("prusa", "XL 2T") == model_photo("prusa", "XL 5T") == "/printer-images/prusa-xl-multi.png"
    assert model_photo("prusa", "MINI+") is None
    # Too large, a link, or another name: not shown and not served
    (tmp_path / "bambu-h2.png").write_bytes(b"0" * (models.PHOTO_MAX_BYTES + 1))
    (tmp_path / "prusa-core-one.png").unlink()
    (tmp_path / "prusa-core-one.png").symlink_to(tmp_path / "bambu-enclosed.png")
    assert model_photo("bambu", "H2D") is None and model_photo("prusa", "CORE One") is None
    assert models.photo_file("../secret.key") is None and models.photo_file("other.png") is None
    # Changed again 2026-12-07: the app comes with a picture by each name, and the installation's own wins
    monkeypatch.setattr(models, "BUILT_IN_PHOTO_DIR", built_in)
    for name in models.PHOTO_NAMES:
        assert (built_in / name).is_file() and models.photo_file(name) is not None, name
    assert models.photo_file("bambu-h2.png") == built_in / "bambu-h2.png"  # the own one is too large
    assert models.photo_file("bambu-enclosed.png") == tmp_path / "bambu-enclosed.png"


async def test_a_waiting_light_or_speed_change_or_pause_never_hides_cancel(clock, tmp_path):
    """D1 (operator 2026-12-10): a light or speed change waits on its own and hides nothing; while a pause waits,
    Cancel is still offered; a cancel that is not sent leaves the pause waiting; a cancel sent is not sent twice."""
    async with Env(clock, tmp_path) as e:
        c, _ = _control(e)
        jid = await _printing(e)
        e.ctl("p1s").control_mode = "ignore"  # the printer acknowledges and nothing happens
        e.ctl("p1s").push(lights={"chamber": True}, speed_level=2, speed_pct=100)
        await wait_until(lambda: c.tuning_available("p1s") == ["light", "speed"], msg="light and speed")
        await c.request_tuning("p1s", "light", not c.tuning_state("p1s")["light"], "ola")
        assert "p1s" in c.tuning_pending and c.tuning_pending_text("p1s").key == "control.sent.light"
        assert c.available("p1s") == ["pause", "stop"] and c.pending_text("p1s") is None
        assert c.tuning_available("p1s") == []  # the next light or speed change waits for this one
        with pytest.raises(ControlError) as err:
            await c.request_tuning("p1s", "speed", 4, "ola")
        assert err.value.message.key == "control.err.pending"
        await c.request("p1s", "pause", "ola")
        assert c.available("p1s") == ["stop"]
        with pytest.raises(ControlError):
            await c.request("p1s", "resume", "ola")
        e.ctl("p1s").control_mode = "reject"
        with pytest.raises(ControlError):
            await c.request("p1s", "stop", "ola", confirmed=True)
        assert c.pending["p1s"].action == "pause"  # left waiting as it was
        e.ctl("p1s").control_mode = "ok"
        await c.request("p1s", "stop", "ola", confirmed=True)
        assert c.pending["p1s"].action == "stop" and c.available("p1s") == []
        with pytest.raises(ControlError) as err:
            await c.request("p1s", "stop", "ola", confirmed=True)
        assert err.value.message.key == "control.err.pending"
        await wait_until(lambda: e.svc.get(jid)["outcome"] is not None, msg="utfall")
        assert e.svc.get(jid)["outcome"] == "CANCELLED"
        assert e.ctl("p1s").control_requests == ["pause", "stop", "stop"]
        clock.advance(GIVE_UP_AFTER_S + 1)
        c.tick()
        assert c.waiting() == set()


def test_the_panel_tells_a_waiting_light_or_speed_change_and_the_card_keeps_its_action():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    app_py = (root / "app" / "web" / "app.py").read_text(encoding="utf-8")
    assert 't["tuning_pending"] = tr.text(tpend, lang) if tpend else None' in app_py
    assert "before = control.waiting()" in app_py and "before | control.waiting():" in app_py
    js = (root / "app" / "web" / "static" / "js" / "wall.js").read_text(encoding="utf-8")
    assert "if (p.tuning_pending) acts.push(" in js and "!p.control_pending && !p.tuning_pending" in js
    # the card's action is not replaced by a waiting light or speed change
    assert "tuning_pending" not in js[js.index("function cardAction(p)"):js.index("var a = p.card_action;")]


@pytest.mark.parametrize("late", ["rejected", "uncertain"])
async def test_a_pause_answered_late_never_touches_the_cancel_sent_after_it(clock, tmp_path, late):
    """Kvalitet on D1 (M1): a pause whose send waits for a slow printer, a cancel sent meanwhile, and then the
    pause refused or unanswered. The cancel stays followed and is not offered twice."""
    import anyio
    from app.adapters.base import ControlUncertain
    from app.i18n import Msg
    async with Env(clock, tmp_path) as e:
        c, _ = _control(e)
        await _printing(e)
        gate = anyio.Event()
        sent = []

        async def slow(action, job_name=None):
            sent.append(action)
            if action == "pause":
                await gate.wait()
                if late == "rejected":
                    raise ControlRejected(Msg("control.err.rejected", reason="late"))
                raise ControlUncertain(Msg("control.err.no_ack"))
            # the cancel is acknowledged; its effect is left to the status

        e.m.adapters["p1s"].send_control = slow
        async with anyio.create_task_group() as tg:
            async def pause():
                try:
                    await c.request("p1s", "pause", "ola")
                except ControlError:
                    pass
            tg.start_soon(pause)
            await wait_until(lambda: "p1s" in c.pending, msg="pause waits")
            assert c.pending["p1s"].action == "pause" and c.available("p1s") == ["stop"]
            await c.request("p1s", "stop", "ola", confirmed=True)
            gate.set()
        stop = c.pending.get("p1s")
        assert stop is not None and stop.action == "stop" and not stop.uncertain
        assert c.available("p1s") == []
        with pytest.raises(ControlError) as err:
            await c.request("p1s", "stop", "ola", confirmed=True)
        assert err.value.message.key == "control.err.pending" and sent == ["pause", "stop"]
