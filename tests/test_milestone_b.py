"""Milestone B: model profiles, read only per printer, monitoring after the start and loaded filament."""
from __future__ import annotations

import asyncio
import dataclasses

import pytest

from app import models
from app.domain import jobs as J
from app.domain.jobs import JobError
from app.files.profile import OK, UNKNOWN, check, read_profile
from tests.conftest import raises_key, wait_until
from tests.fakes import files
from tests.test_jobs import BAMBU, Env

pytestmark = pytest.mark.anyio


# --- modellprofiler -------------------------------------------------------------
@pytest.mark.parametrize("model,key", [("P1S", "C12"), ("P2S", "N7"), ("X1C", "BL-P001"), ("H2S", "O1S")])
def test_bambu_model_keys_from_real_files(tmp_path, model, key):
    """The keys are read from the operator's sliced files (Bambu Studio 02.09.01.70, 2026-11-23)."""
    p = files.bambu_3mf(tmp_path / "a.gcode.3mf", model_id=key)
    assert check(read_profile(p, p.name), vendor="bambu", model=model, printer_nozzle=0.6).status == OK
    other = "C12" if key != "C12" else "N7"
    p2 = files.bambu_3mf(tmp_path / "b.gcode.3mf", model_id=other)
    assert check(read_profile(p2, p2.name), vendor="bambu", model=model, printer_nozzle=0.6).status != OK


def test_model_without_confirmed_key_stays_unknown(tmp_path):
    assert models.file_key("Ukjent modell") is None
    p = files.bambu_3mf(tmp_path / "a.gcode.3mf", model_id="O1C")
    assert check(read_profile(p, p.name), vendor="bambu", model="Ukjent modell", printer_nozzle=0.6).status == UNKNOWN


# --- support level per model (operator 2026-11-24) --------------------------------------
def test_support_levels():
    for m in ("P1S", "P2S", "H2S", "CORE One", "CORE One L"):
        assert models.profile(m).support == models.TESTED, m
    for m in ("X1C", "X1", "X1E", "P1P", "A1", "A1 mini"):
        p = models.profile(m)
        assert p.support == models.ASSUMED and p.nozzles == 1 and p.file_key and p.start_url == models.SDCARD, m
    for m in ("A2L", "H3C"):
        assert models.read_only_model(m), m
    # H2D, H2D Pro and X2D: assumed like the H2C since 2026-12-22 (operator), no print tried on a printer
    for m in ("H2D", "H2D Pro", "X2D"):
        p = models.profile(m)
        assert p.support == models.ASSUMED and p.start_url == models.FTP_ROOT and not models.read_only_model(m), m
    # H2C: assumed since 2026-12-11 (two extruders, checked per side; docs/features/two-extruders.md)
    h2c = models.profile("H2C")
    assert h2c.support == models.ASSUMED and h2c.start_url == models.FTP_ROOT and not models.read_only_model("H2C")
    for m in ("H2C", "H2D", "H2D Pro", "X2D"):
        assert models.profile(m).nozzles == 2, m


def test_file_keys_are_unique():
    keys = [p.file_key for p in models.PROFILES if p.file_key]
    assert len(keys) == len(set(keys))
    assert models.display_model("XL") == "Prusa XL"


def test_read_only_model_is_read_only_even_if_not_set(services):
    from app.printers import PrinterInput
    repo = services.repo
    pid = repo.create(PrinterInput(name="A2L", vendor="bambu", model="A2L", host="10.0.0.8", serial="01S00A000000002",
                                   access_code="abcd1234", read_only=False))
    assert repo.to_config(repo.get(pid)).read_only is True
    pid2 = repo.create(PrinterInput(name="A1", vendor="bambu", model="A1", host="10.0.0.7", serial="01S00A000000003",
                                    access_code="abcd1234", read_only=False))
    assert repo.to_config(repo.get(pid2)).read_only is False


def test_every_selectable_model_has_a_profile():
    from app.printers import MODELS
    for vendor, names in MODELS.items():
        for name in names:
            assert models.profile(name).vendor == vendor


# --- read only ------------------------------------------------------------------
async def test_read_only_printer_never_gets_files_or_start(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        uploaded = await e.uploaded_job("p1s")
        pending = e.new_job("p1s")
        await e.m.upsert(dataclasses.replace(BAMBU, read_only=True))
        await wait_until(lambda: e.m.view("p1s")["fields"]["state"]["known"])
        assert e.m.view("p1s")["read_only"] is True
        with raises_key(JobError, "job.block.read_only"):
            e.new_job("p1s")
        with raises_key(JobError, "job.block.read_only"):
            e.svc.begin_transfer(pending, "operatør")
        with raises_key(JobError, "job.block.read_only"):
            await e.svc.request_start(uploaded, "operatør", plate_confirmed=True)
        ctl = e.ctl("p1s")
        assert ctl.start_requests == []
        assert len(ctl.files) == 1  # only the file from before the printer was set to read only


def test_read_only_is_stored_imported_and_kept_on_edit(services):
    from app.printers import PrinterInput
    repo = services.repo
    pid = repo.create(PrinterInput(name="X1C prod", vendor="bambu", model="X1C", host="10.0.0.9",
                                   serial="01S00A000000001", access_code="abcd1234", read_only=True))
    assert repo.to_config(repo.get(pid)).read_only is True
    repo.update(pid, PrinterInput(name="X1C prod 2", vendor="bambu", model="X1C", host="10.0.0.9",
                                  serial="01S00A000000001"))  # read_only=None: uendret
    assert repo.to_config(repo.get(pid)).read_only is True
    repo.update(pid, PrinterInput(name="X1C prod 2", vendor="bambu", model="X1C", host="10.0.0.9",
                                  serial="01S00A000000001", read_only=False))
    assert repo.to_config(repo.get(pid)).read_only is False


# --- recording and anonymisation -----------------------------------------------------
def test_anonymizer_removes_identity_but_keeps_technical_values():
    from app.adapters.bambu.anonymize import SERIAL_PLACEHOLDER, Anonymizer
    serial = "01P00A123456789"
    msg = {"print": {"command": "push_status", "gcode_state": "RUNNING", "subtask_name": "kunde_ordre_77",
                     "gcode_file": "/sdcard/kunde.gcode.3mf", "task_id": "12345", "project_id": 987,
                     "nozzle_temper": 219.5, "hms": [{"attr": 117440512, "code": 196609}],
                     "ipcam": {"rtsp_url": "rtsps://172.16.9.9/streaming/live/1"},
                     "net": {"info": [{"ip": "172.16.9.9"}]},
                     "ams": {"ams": [{"id": "0", "tray": [{"tray_uuid": "ABCDEF", "tray_type": "PETG"}]}]},
                     "note": f"device/{serial}/report"},
           "info": {"command": "get_version", "module": [{"name": "ota", "sn": serial, "sw_ver": "01.10.00.00"}]}}
    out = Anonymizer(serial).value(msg)
    text = str(out)
    assert serial not in text and "172.16.9.9" not in text and "kunde" not in text
    p = out["print"]
    assert p["gcode_state"] == "RUNNING" and p["nozzle_temper"] == 219.5 and p["hms"] == msg["print"]["hms"]
    assert p["project_id"] == 0 and p["task_id"] == "0" and p["ipcam"]["rtsp_url"] == ""
    assert p["ams"]["ams"][0]["tray"][0] == {"tray_uuid": "0" * 32, "tray_type": "PETG"}
    assert p["note"] == f"device/{SERIAL_PLACEHOLDER}/report"
    assert out["info"]["module"][0] == {"name": "ota", "sn": SERIAL_PLACEHOLDER, "sw_ver": "01.10.00.00"}
    packed = Anonymizer(serial).value({"print": {"net": {"info": [{"ip": 2852297482, "mask": 16777215, "mac": "AA:BB"}]}}})
    assert packed["print"]["net"]["info"][0] == {"ip": 0, "mask": 0, "mac": "00:00:00:00:00:00"}  # IP packed as a number


async def test_capture_only_reads_and_stops(tmp_path):
    import importlib.util
    from pathlib import Path

    from tests.fakes.bambu import FakeBambuPrinter
    spec = importlib.util.spec_from_file_location(
        "capture_bambu", Path(__file__).resolve().parent.parent / "scripts" / "capture_bambu.py")
    cap = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cap)
    printer = FakeBambuPrinter(tmp_path)
    await printer.start()

    class Repo:
        def secret(self, pid):
            return {"access_code": printer.access_code}

        def fingerprint(self, pid):
            return None

    try:
        row = {"id": "x", "host": printer.host, "serial": printer.serial}
        msgs = await cap.capture(Repo(), row, 0.5)
    finally:
        await printer.stop()
    commands = [r["payload"].get("pushing", r["payload"].get("info", {})).get("command") for r in printer.requests]
    assert sorted(commands) == ["get_version", "pushall"]  # no other commands
    assert any("print" in m["msg"] for m in msgs) and any("info" in m["msg"] for m in msgs)
    s = cap.summarize(msgs)
    assert s["messages"] == len(msgs) and s["modules"]


# --- monitoring after the start (backlog item 2) -------------------------------------
async def _observed_job(e, pid="p1s"):
    jid = await e.uploaded_job(pid)
    await e.svc.request_start(jid, "operatør", plate_confirmed=True)
    await wait_until(lambda: e.state(jid) == J.START_OBSERVED, msg="observert")
    return jid


async def test_pause_after_start_gives_note_with_printer_errors(clock, tmp_path):
    from app.domain.status import PrinterError, PrintState
    async with Env(clock, tmp_path) as e:
        jid = await _observed_job(e)
        name = e.m.view("p1s")["fields"]["job_name"]["value"]
        e.ctl("p1s").push(state=PrintState.PAUSED, job_name=name,
                          errors=[PrinterError("HMS_0700_6000_0002_0001", None, "error")])
        await wait_until(lambda: e.svc.get(jid)["note"] is not None, msg="merknad")
        job = e.svc.get(jid)
        assert job["state"] == J.START_OBSERVED  # a note, not a new state
        assert job["note"].key == "job.note.stopped" and job["note"].params["codes"] == "HMS_0700_6000_0002_0001"
        assert e.svc.events(jid)[-1]["state"] == J.START_OBSERVED


async def test_codes_from_before_start_are_kept_apart(clock, tmp_path):
    from app.domain.status import PrinterError, PrintState
    warn = PrinterError("HMS_0500_0600_0002_0001", None, "warning")  # for example the camera, was there before the start
    new = PrinterError("HMS_0700_6000_0002_0001", None, "error")
    async with Env(clock, tmp_path) as e:
        e.ctl("p1s").push(errors=[warn])
        await wait_until(lambda: e.m.view("p1s")["fields"]["errors"]["value"], msg="advarsel")
        jid = await _observed_job(e)
        name = e.m.view("p1s")["fields"]["job_name"]["value"]
        e.ctl("p1s").push(state=PrintState.PAUSED, job_name=name, errors=[warn, new])
        await wait_until(lambda: e.svc.get(jid)["note"] is not None, msg="merknad")
        p = e.svc.get(jid)["note"].params
        assert (p["codes"], p["earlier"]) == ("HMS_0700_6000_0002_0001", "HMS_0500_0600_0002_0001")


async def test_normal_print_and_other_jobs_give_no_note(clock, tmp_path):
    from app.domain.status import PrintState
    async with Env(clock, tmp_path) as e:
        jid = await _observed_job(e)
        e.ctl("p1s").push(state=PrintState.PRINTING, progress_pct=10.0)
        e.ctl("p1s").push(state=PrintState.FINISHED)
        await wait_until(lambda: jid not in e.svc._after, msg="ferdig")
        e.ctl("p1s").push(state=PrintState.PAUSED, job_name="noen_andre")  # after the window/a new job
        e.svc.reconcile()
        assert e.svc.get(jid)["note"] is None


async def test_watch_window_ends(clock, tmp_path):
    from app.domain.status import PrintState
    async with Env(clock, tmp_path) as e:
        e.svc.cfg.watch_after_start_s = 5
        jid = await _observed_job(e)
        clock.advance(6)
        e.svc.reconcile()
        assert jid not in e.svc._after
        name = e.m.view("p1s")["fields"]["job_name"]["value"]
        e.ctl("p1s").push(state=PrintState.PAUSED, job_name=name)
        e.svc.reconcile()
        assert e.svc.get(jid)["note"] is None


async def test_not_started_records_possible_cause(clock, tmp_path):
    from app.domain.status import PrinterError
    async with Env(clock, tmp_path, window=0.0) as e:
        jid = await e.uploaded_job("p1s")
        ctl = e.ctl("p1s")
        ctl.start_mode = "lost_idle"  # no answer, and the printer stays idle
        await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        for i in range(4):  # new, fresh readings with a warning
            ctl.push(errors=[PrinterError("HMS_0300_0100_0001_0007", None, "warning")], bed_temp=20.0 + i)
            await asyncio.sleep(0.03)
        await wait_until(lambda: e.state(jid) == J.NOT_STARTED, msg="ikke startet")
        note = e.svc.get(jid)["note"]
        assert note.key == "job.note.possible_cause" and "HMS_0300_0100_0001_0007" in note.params["codes"]


# --- material and automatic slot choice (2026-11-23) ----------------------------------
def _trays(*pairs):
    return tuple({"source": s, "type": t, "color": "#00ae42"} for s, t in pairs)


async def _ready(e, trays=None, filaments=("PETG",)):
    if trays is not None:
        e.ctl("p1s").push(trays=trays)
        await wait_until(lambda: e.m.view("p1s")["fields"]["trays"]["known"])
    jid = e.svc.create("p1s", files.bambu_3mf(e.tmp / f"x{len(e.svc.list())}.gcode.3mf", filaments=list(filaments)),
                       "fil.gcode.3mf", None, "operatør")
    e.svc.begin_transfer(jid, "operatør")
    await wait_until(lambda: e.state(jid) == J.UPLOADED)
    return jid


async def test_any_material_is_accepted_and_taken_from_the_file(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await _ready(e, filaments=("ASA",))
        assert e.svc.get(jid)["material"] == "ASA" and e.state(jid) == J.UPLOADED


async def test_configured_feeder_is_used_when_it_has_the_material(clock, tmp_path):
    async with Env(clock, tmp_path) as e:  # BAMBU is set to ams:0
        jid = await _ready(e, _trays(("ams:0", "PETG"), ("ams:2", "PETG")))
        plan = e.svc.feeder_plan(e.svc.get(jid))
        assert (plan.feeder, plan.auto, plan.material, plan.blocker) == ("ams:0", False, "PETG", None)
        await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        assert e.svc.get(jid)["feeder"] == "ams:0"


async def test_untested_model_uses_slot_but_material_is_not_confirmed(clock, tmp_path, monkeypatch):
    monkeypatch.setattr(J, "assumed_model", lambda model: True)
    async with Env(clock, tmp_path) as e:
        jid = await _ready(e, _trays(("ams:0", "PETG")))
        plan = e.svc.feeder_plan(e.svc.get(jid))
        assert (plan.feeder, plan.material, plan.blocker) == ("ams:0", None, None)  # the operator checks
        jid2 = await _ready(e, _trays(("ams:0", "PLA")))
        assert e.svc.feeder_plan(e.svc.get(jid2)).blocker is not None  # the block still applies


async def test_slot_with_matching_material_is_chosen_automatically(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await _ready(e, _trays(("ams:0", "PLA"), ("ams:3", "PETG"), ("external", "PETG")))
        plan = e.svc.feeder_plan(e.svc.get(jid))
        assert (plan.feeder, plan.auto) == ("ams:3", True)  # AMS before the external spool
        await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        assert e.svc.get(jid)["feeder"] == "ams:3"
        assert any(ev["detail"] and "job.ev.feeder_auto" in ev["detail"] for ev in e.svc.events(jid))


async def test_known_wrong_material_blocks_start_and_nothing_is_sent(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await _ready(e, _trays(("ams:0", "PLA"), ("external", "ASA")))
        assert "job.block.material" in [m.key for m in e.svc.start_blockers(e.svc.get(jid))]
        with raises_key(JobError, "job.block.material"):
            await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        assert e.ctl("p1s").start_requests == [] and e.state(jid) == J.UPLOADED


async def test_unknown_contents_falls_back_to_configured_feeder(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        # The printer reports only the external spool; the set feeder (ams:0) has unknown content → the
        # operator confirms
        jid = await _ready(e, _trays(("external", "PLA")))
        plan = e.svc.feeder_plan(e.svc.get(jid))
        assert (plan.feeder, plan.auto, plan.material, plan.blocker) == ("ams:0", False, None, None)
        jid2 = await _ready(e, ())  # no slots reported (like a P1S with an external spool)
        assert e.svc.feeder_plan(e.svc.get(jid2)).feeder == "ams:0"


# --- jobbsiden ------------------------------------------------------------------------
from tests.test_web_jobs import upload, web  # noqa: E402,F401  (fixture)


def test_job_page_shows_stop_note_with_codes(web):
    from app.i18n import Msg
    from tests.conftest import login
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")
        jid = int(upload(c, tmp).headers["location"].rsplit("/", 1)[1])
        jobs._set_note(jid, Msg("job.note.stopped", state=Msg("state.ATTENTION").to_json(), codes="E1 E2"))
        page = c.get(f"/jobs/{jid}").text
        assert "Запущено, але принтер зупинився (Потребує уваги): помилка E1." in page
        assert "<code>E1</code>" in page and "<code>E2</code>" in page
        assert "Зупинено" in c.get("/jobs").text
        jobs._set_note(jid, Msg("job.note.stopped", state=Msg("state.PAUSED").to_json(), codes="", earlier="E3"))
        page = c.get(f"/jobs/{jid}").text
        assert "Повідомлено ще до запуску" in page and "<code>E3</code>" in page


def test_waiting_job_page_watches_feeder_and_blockers(web):
    from tests.conftest import login
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        jid = int(upload(c, tmp).headers["location"].rsplit("/", 1)[1])
        sig = c.get(f"/api/jobs/{jid}").json()["sig"]
        assert sig and "data-poll" in c.get(f"/jobs/{jid}").text and f'data-sig="{sig}"' in c.get(f"/jobs/{jid}").text


# --- newer Bambu models: device block and vir_slot (structure from a recording 2026-11-23) --------
def _packed(target, current):
    return (target << 16) | current


def test_p2s_device_block_chamber_and_external_spool():
    from app.adapters.bambu.codec import BambuStatusParser
    par = BambuStatusParser("P2S")
    msg = {"print": {"command": "push_status", "nozzle_temper": 260.0, "bed_temper": 100.0,
                     "device": {"ctc": {"info": {"temp": 54}, "state": 0},
                                "bed": {"info": {"temp": _packed(100, 100)}},
                                "extruder": {"info": [{"id": 0, "snow": 0xFF00, "temp": _packed(260, 260)}], "state": 1}},
                     "vir_slot": [{"id": "255", "tray_type": "PETG", "tray_color": "161616FF"}],
                     "ams": {"ams": [], "tray_now": "0"}}}
    v = par.parse(msg).values
    assert v["chamber_temp"] == 54.0
    assert v["trays"] == ({"source": "external", "type": "PETG", "color": "#161616"},)
    assert v["filament"] == {"source": "external", "type": "PETG", "color": "#161616"}  # snow goes before tray_now


def test_h2c_two_external_spools_and_active_extruder():
    from app.adapters.bambu.codec import BambuStatusParser
    par = BambuStatusParser("H2C")
    msg = {"print": {"command": "push_status",
                     "device": {"ctc": {"info": {"temp": _packed(50, 48)}},
                                "extruder": {"info": [{"id": 0, "snow": 0xFFFF}, {"id": 1, "snow": 0x0001}],
                                             "state": 0x8112}},
                     "vir_slot": [{"id": "254", "tray_type": "ASA", "tray_color": "161616FF"},
                                  {"id": "255", "tray_type": "PLA", "tray_color": "898989FF"}],
                     "ams": {"ams": [{"id": "0", "tray": [{"id": "0", "state": 10},
                                                          {"id": "1", "tray_type": "PETG", "tray_color": "057748FF"}]}]}}}
    v = par.parse(msg).values
    assert v["chamber_temp"] == 48.0
    assert {t["source"] for t in v["trays"]} == {"ams:0", "ams:1", "external:254", "external:255"}  # empty slot 0 kept (2026-12-11)
    assert v["filament"]["source"] == "ams:1"  # extruder 1 is active (bits 4–7 in state), slot 1 in AMS 0


def test_empty_transparent_spool_is_not_a_spool_and_p1s_unchanged():
    from app.adapters.bambu.codec import BambuStatusParser
    v = BambuStatusParser("H2S").parse({"print": {"vir_slot": [{"id": "255", "tray_type": "", "tray_color": "00000000"}],
                                                  "device": {"extruder": {"info": [{"id": 0, "snow": 0xFF00}], "state": 1}}}}).values
    assert v["trays"] == () and v["filament"] is None
    p1s = BambuStatusParser("P1S").parse({"print": {"device": {"ctc": {"info": {"temp": 54}}}}}).values
    assert "chamber_temp" not in p1s  # the P1S has no chamber sensor



def test_start_url_per_model():
    from app.adapters.bambu.codec import project_file
    for model, url in (("P1S", "file:///sdcard/a_pf1.gcode.3mf"), ("H2S", "ftp:///a_pf1.gcode.3mf"),
                       ("P2S", "ftp:///a_pf1.gcode.3mf"), ("H2C", "ftp:///a_pf1.gcode.3mf")):
        payload = project_file("1", name="a_pf1.gcode.3mf", subtask_name="a_pf1", plate_param="Metadata/plate_1.gcode",
                               md5="d" * 32, feeder="external", url_template=models.start_url(model))
        assert payload["print"]["url"] == url, model
