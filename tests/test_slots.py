"""Multi-filament F2 (docs/features/multi-filament.md): each filament in the file is mapped to a slot on the
printer.
"""
from __future__ import annotations

import pytest

from app.adapters.bambu.codec import project_file
from app.domain import jobs as J
from app.domain import slots as S
from app.domain.jobs import JobError
from tests.conftest import raises_key, wait_until
from tests.test_jobs import Env

TRAYS = [
    {"source": "ams:0", "type": "PETG", "color": "#161616"},
    {"source": "ams:1", "type": "ASA", "color": "#f72323"},
    {"source": "ams:2", "type": "PLA", "color": "#ffffff"},
    {"source": "ams:3", "type": "PETG", "color": "#8a8a8a"},
    {"source": "external", "type": "PETG", "color": "#1f6feb"},
]
BLACK_PETG = {"id": 1, "type": "PETG", "color": "#141414", "used_g": 40.0}
RED_ASA = {"id": 2, "type": "ASA", "color": "#f52020", "used_g": 10.0}


def _by_id(rows):
    return {r.filament: r for r in rows}


# --- koblingen -----------------------------------------------------------------------------------
def test_exact_match_on_material_and_colour():
    rows = _by_id(S.plan([BLACK_PETG, RED_ASA], TRAYS))
    assert (rows[1].source, rows[1].match) == ("ams:0", S.EXACT)
    assert (rows[2].source, rows[2].match) == ("ams:1", S.EXACT)
    assert S.all_exact(list(rows.values())) and not S.needs_confirm(list(rows.values()))


def test_same_material_twice_takes_the_nearest_colour_each():
    grey = {"id": 3, "type": "PETG", "color": "#8c8c8c", "used_g": 5.0}
    rows = _by_id(S.plan([grey, BLACK_PETG], TRAYS))
    assert rows[1].source == "ams:0" and rows[3].source == "ams:3"


def test_far_colour_is_a_warning_and_missing_material_is_none():
    white_petg = {"id": 1, "type": "PETG", "color": "#ffffff", "used_g": 1.0}
    tpu = {"id": 2, "type": "TPU", "color": "#000000", "used_g": 1.0}
    rows = _by_id(S.plan([white_petg, tpu], TRAYS))
    assert rows[1].match == S.COLOR_OFF and rows[1] in S.needs_confirm(list(rows.values()))
    assert rows[2].source is None and rows[2].match == S.NONE and S.missing(list(rows.values())) == [rows[2]]


def test_unknown_colour_goes_after_known_ones():
    trays = [{"source": "ams:0", "type": "PETG", "color": None}, {"source": "ams:1", "type": "PETG", "color": "#151515"}]
    rows = S.plan([BLACK_PETG], trays)
    assert rows[0].source == "ams:1" and rows[0].match == S.EXACT
    rows = S.plan([{"id": 1, "type": "PETG", "color": None}], trays[:1])
    assert rows[0].match == S.COLOR_UNKNOWN


def test_manual_choice_wins_and_must_be_confirmed():
    rows = _by_id(S.plan([BLACK_PETG, RED_ASA], TRAYS, manual={2: "ams:2"}, user="ola"))
    assert (rows[2].source, rows[2].match, rows[2].by) == ("ams:2", S.MATERIAL_OFF, "ola")
    assert rows[1].source == "ams:0"
    assert S.needs_confirm(list(rows.values())) == [rows[2]] and not S.all_exact(list(rows.values()))


def test_each_slot_is_used_once():
    two_black = [BLACK_PETG, {"id": 2, "type": "PETG", "color": "#141414"}]
    rows = S.plan(two_black, TRAYS[:1])
    assert [r.source for r in rows] == ["ams:0", None]


def test_has_ams_trusts_the_printer_then_the_trays():
    assert S.has_ams(1, []) and not S.has_ams(0, TRAYS)
    assert S.has_ams(None, TRAYS) and not S.has_ams(None, [{"source": "external", "type": "PETG"}])


def test_changed_trays_are_found():
    rows = S.plan([BLACK_PETG, RED_ASA], TRAYS)
    assert S.changed(rows, TRAYS) == []
    swapped = [dict(t, color="#00ff00") if t["source"] == "ams:1" else t for t in TRAYS]
    assert [r.filament for r in S.changed(rows, swapped)] == [2]


# --- startkommandoen -----------------------------------------------------------------------------
def test_ams_mapping_has_a_value_per_filament_in_the_file():
    """Filament 2 is not used on the plate: -1. External spool: 254 (must be verified on a test printer)."""
    third = {"id": 3, "type": "PETG", "color": "#1f6feb", "used_g": 2.0}
    rows = S.plan([BLACK_PETG, third], TRAYS)
    assert [r.source for r in rows] == ["ams:0", "external"]
    assert S.ams_mapping(rows) == (True, [0, -1, 254])
    with pytest.raises(ValueError):
        S.ams_mapping(S.plan([{"id": 1, "type": "TPU"}], TRAYS))


def test_project_file_uses_the_slots():
    rows = S.plan([BLACK_PETG, RED_ASA], TRAYS)
    p = project_file("1", name="a.gcode.3mf", subtask_name="a", plate_param="Metadata/plate_1.gcode", md5="x",
                     feeder="ams:3", slots=rows)["print"]
    assert p["use_ams"] is True and p["ams_mapping"] == [0, 1]
    single = project_file("1", name="a.gcode.3mf", subtask_name="a", plate_param="Metadata/plate_1.gcode", md5="x",
                          feeder="ams:3")["print"]
    assert single["ams_mapping"] == [3]
    assert "ams_mapping2" not in p  # P1S and P2S get only ams_mapping


def test_h2s_also_gets_ams_mapping2():
    """F4 (chosen 2026-12-06): H2S gets both ams_mapping and ams_mapping2, in Bambu Studio's form (chosen
    2026-12-11, verified on H2C): the external spool is -1 in ams_mapping and 255 (the only one) in
    ams_mapping2; a filament the plate does not use is 255/255.
    """
    third = {"id": 3, "type": "PETG", "color": "#1f6feb", "used_g": 2.0}
    trays = TRAYS + [{"source": "ams:5", "type": "TPU", "color": "#ffffff"}]  # AMS 2, spor 2
    rows = S.plan([BLACK_PETG, third, {"id": 4, "type": "TPU", "color": "#fefefe", "used_g": 1.0}], trays)
    p = project_file("1", name="a.gcode.3mf", subtask_name="a", plate_param="Metadata/plate_1.gcode", md5="x",
                     feeder="ams:3", slots=rows, model="H2S")["print"]
    assert p["use_ams"] is True and p["ams_mapping"] == [0, -1, -1, 5]
    assert p["ams_mapping2"] == [{"ams_id": 0, "slot_id": 0}, {"ams_id": 255, "slot_id": 255},
                                 {"ams_id": 255, "slot_id": 0}, {"ams_id": 1, "slot_id": 1}]
    assert S.multi_supported("bambu", "H2S") and S.multi_supported("bambu", "H2C")
    assert not S.multi_supported("bambu", "A2L")


# --- the job --------------------------------------------------------------------------------------
TAGS = ['<filament id="1" type="PETG" color="#141414" used_g="40"/>',
        '<filament id="2" type="ASA" color="#f52020" used_g="10"/>']


async def _uploaded(e, tags=TAGS):
    jid = e.new_job("p1s", filament_tags=tags)
    assert e.svc.get(jid)["state"] == J.VALIDATED, e.svc.get(jid)
    e.svc.begin_transfer(jid, "operatør")
    await wait_until(lambda: e.svc.get(jid)["state"] == J.UPLOADED, msg="overført")
    return jid


@pytest.mark.anyio
async def test_start_sends_the_full_mapping_and_stores_it(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        e.ctl("p1s").push(trays=TRAYS, ams_units=1)
        await wait_until(lambda: e.m.snapshot("p1s").get("trays").known)
        jid = await _uploaded(e)
        await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        spec = e.ctl("p1s").start_specs[-1]
        assert [r.source for r in spec.slots] == ["ams:0", "ams:1"]
        stored = e.svc.get(jid)["slots"]
        assert [r["source"] for r in stored] == ["ams:0", "ams:1"]
        ev = [x["detail"] for x in e.svc.events(jid) if "job.ev.slot" in str(x["detail"])]
        assert len(ev) == 2  # F3: hele koblingen i jobbloggen


@pytest.mark.anyio
async def test_start_stops_when_a_material_is_missing(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        e.ctl("p1s").push(trays=[t for t in TRAYS if t["type"] != "ASA"], ams_units=1)
        await wait_until(lambda: e.m.snapshot("p1s").get("trays").known)
        jid = await _uploaded(e)
        with raises_key(JobError, "job.block.slots_missing"):
            await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        assert e.ctl("p1s").start_requests == []


@pytest.mark.anyio
async def test_start_stops_when_a_chosen_slot_has_changed(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        e.ctl("p1s").push(trays=TRAYS, ams_units=1)
        await wait_until(lambda: e.m.snapshot("p1s").get("trays").known)
        jid = await _uploaded(e)
        rows = S.plan(e.svc.get(jid)["profile"]["filaments"], TRAYS)
        import json
        e.db.execute("UPDATE jobs SET slots=? WHERE id=?", (json.dumps([r.to_json() for r in rows]), jid))
        e.ctl("p1s").push(trays=[dict(t, type="PLA") if t["source"] == "ams:1" else t for t in TRAYS])
        await wait_until(lambda: (e.m.snapshot("p1s").get("trays").value or [{}])[1].get("type") == "PLA")
        with raises_key(JobError, "job.block.slots_changed"):
            await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        assert e.ctl("p1s").start_requests == []


# --- the print dialog → job ---------------------------------------------------------------------
@pytest.fixture
def web_ams(tmp_path):
    import dataclasses

    from fastapi.testclient import TestClient

    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.domain.status import PrintState
    from app.web.app import create_app
    from tests.conftest import FAST, P1S, Services
    svc = Services(str(tmp_path / "db.sqlite3"))
    svc.auth.create_user("ola", "operatør-passord-1", "operator")
    factory = AdapterFactory()
    manager = StatusManager([dataclasses.replace(P1S, feeder="ams:0")], factory, backoff=FAST,
                            watchdog_interval_s=0.05)
    factory.controls["p1s"].set_initial(state=PrintState.IDLE, nozzle_diameter=0.6, errors=[], job_name=None,
                                        trays=TRAYS, ams_units=1)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    return factory, jobs, TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs)), tmp_path


def test_print_window_offers_slots_and_a_changed_slot_must_be_confirmed(web_ams):
    import time

    from tests.conftest import login
    from tests.fakes import files
    factory, jobs, c, tmp = web_ams
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")
        p = files.bambu_3mf(tmp / "to.gcode.3mf", filament_tags=TAGS)
        fid = jobs.archive.add(p, "to.gcode.3mf", "ola")
        end = time.time() + 5
        while time.time() < end:
            d = c.get(f"/api/print-options?files={fid}").json()
            pr = d["printers"][0]
            if pr.get("slots"):
                break
            time.sleep(0.05)
        assert [s["source"] for s in pr["slots"]] == ["ams:0", "ams:1"] and len(pr["trays"]) == 5
        assert len(d["files"][0]["filaments"]) == 2

        def post(**kw):
            return c.post("/api/requests", json={"file_ids": [fid], "printers": ["p1s"], **kw},
                          headers={"X-CSRF-Token": d["csrf"]})
        # The operator moves ASA to the black PETG on the external spool: must be confirmed
        first = post(slots={"p1s": {"2": "external"}})
        assert first.status_code == 409 and first.json()["confirm"]
        ok = post(slots={"p1s": {"2": "external"}}, confirm=first.json()["confirm_key"])
        assert ok.status_code == 200 and ok.json()["ok"], ok.json()
        end = time.time() + 5
        while time.time() < end and not factory.controls["p1s"].start_specs:
            time.sleep(0.05)
        spec = factory.controls["p1s"].start_specs[-1]
        assert [(r.source, r.by) for r in spec.slots] == [("ams:0", "auto"), ("external", "ola")]
        job = jobs.list()[0]
        page = c.get(f"/jobs/{job['id']}").text
        assert "Філамент 2 (ASA)" in page and "вибрано (ola)" in page


# --- F3: the queue and "any" -------------------------------------------------------------
def test_filaments_are_described_with_colour_names():
    from app.i18n import Translator
    tr = Translator()
    msg = S.join([S.describe(BLACK_PETG), S.describe(RED_ASA), S.describe({"type": "tpu", "color": None})])
    assert tr.text(msg, "uk") == "PETG чорний, ASA червоний і TPU"
    assert tr.text(msg, "en") == "black PETG, red ASA and TPU"


@pytest.mark.anyio
async def test_queue_says_why_it_waits_when_a_slot_changed(clock, tmp_path):
    from tests.fakes import files
    async with Env(clock, tmp_path) as e:
        e.ctl("p1s").push(trays=TRAYS, ams_units=1)
        await wait_until(lambda: e.m.snapshot("p1s").get("trays").known)
        p = files.bambu_3mf(tmp_path / "to.gcode.3mf", filament_tags=TAGS)
        f = e.svc.archive.add(p, "to.gcode.3mf", "ola")
        rows = S.plan(e.svc.archive.get(f)["profile"]["filaments"], TRAYS)
        e.ctl("p1s").push(trays=[dict(t, color="#00ff00") if t["source"] == "ams:1" else t for t in TRAYS])
        await wait_until(lambda: (e.m.snapshot("p1s").get("trays").value or [{}])[1].get("color") == "#00ff00")
        e.svc.requests.send(f, ["p1s"], user="ola", slots={"p1s": [r.to_json() for r in rows]})
        e.svc.requests.tick()
        assert e.svc.requests.printer_status["p1s"].message.key == "job.block.slots_changed"
        assert not [j for j in e.svc.list() if j.get("request_id")]


def test_any_free_printer_names_the_missing_filaments(web_ams):
    import time

    from tests.conftest import login
    from tests.fakes import files
    factory, jobs, c, tmp = web_ams
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")
        factory.controls["p1s"].push(trays=[t for t in TRAYS if t["type"] != "ASA"])
        fid = jobs.archive.add(files.bambu_3mf(tmp / "to.gcode.3mf", filament_tags=TAGS), "to.gcode.3mf", "ola")
        end = time.time() + 5
        while time.time() < end and len(jobs.manager.snapshot("p1s").get("trays").value or []) != 4:
            time.sleep(0.05)
        csrf = c.get(f"/api/print-options?files={fid}").json()["csrf"]
        r = c.post("/api/requests", json={"file_ids": [fid], "mode": "any", "model": "P1S"},
                   headers={"X-CSRF-Token": csrf})
        assert r.status_code >= 400 and "PETG чорний і ASA червоний" in r.text, r.text


# --- an empty slot is never chosen (quality review 2026-12-11: the printer reports empty slots too) ----------
EMPTY = {"source": "ams:1", "type": None, "color": None}
SIM_EMPTY = {"source": "ams:3", "type": "", "color": ""}  # how the simulator reports one


def test_a_filament_without_a_type_gets_no_empty_slot():
    no_type = {"id": 1, "type": "", "color": None, "used_g": 5.0}
    rows = S.plan([no_type], [{"source": "ams:0", "type": "PLA", "color": "#ffffff"}, EMPTY, SIM_EMPTY])
    assert rows[0].source is None and S.missing(rows) == rows


def test_an_empty_slot_chosen_by_hand_is_not_taken():
    rows = _by_id(S.plan([BLACK_PETG], [*TRAYS[:1], EMPTY], manual={1: "ams:1"}, user="ola"))
    assert rows[1].source == "ams:0" and rows[1].by == S.AUTO  # the hand choice is dropped, the spool found
    rows = _by_id(S.plan([RED_ASA], [EMPTY], manual={2: "ams:1"}, user="ola"))
    assert rows[2].source is None


def test_the_print_window_offers_no_empty_slot(web_ams):
    import time

    from tests.conftest import login
    from tests.fakes import files
    factory, jobs, c, tmp = web_ams
    factory.controls["p1s"].set_initial(trays=[*TRAYS[:3], {"source": "ams:3", "type": None, "color": None}, TRAYS[4]])
    with c:
        login(c, "ola", "operatør-passord-1")
        p = files.bambu_3mf(tmp / "to.gcode.3mf", filament_tags=TAGS)
        fid = jobs.archive.add(p, "to.gcode.3mf", "ola")
        end = time.time() + 5
        while time.time() < end:
            pr = c.get(f"/api/print-options?files={fid}").json()["printers"][0]
            if pr.get("trays"):
                break
            time.sleep(0.05)
        assert [t["source"] for t in pr["trays"]] == ["ams:0", "ams:1", "ams:2", "external"]


def test_h2d_and_x2d_start_like_the_h2c():
    """Operator 2026-12-22: H2D, H2D Pro and X2D are treated like the H2C: multi-filament on, a slot per side, and
    Bambu Studio's start form (not tried on a printer). The X2D's AMS behind the filament switch reports no side
    and may feed either extruder.
    """
    for m in ("H2D", "H2D Pro", "X2D"):
        assert S.multi_supported("bambu", m) and m in S.SIDED_MODELS and m in S.STUDIO_FORM_MODELS, m
    assert S.side_fits({"side": "left"}, {"side": None}) and S.side_fits({"side": "right"}, {"side": None})
    rows = S.plan([BLACK_PETG], TRAYS)
    p = project_file("1", name="a.gcode.3mf", subtask_name="a", plate_param="Metadata/plate_1.gcode", md5="x",
                     feeder="ams:3", slots=rows, model="X2D")["print"]
    assert p["ams_mapping2"] == [{"ams_id": 0, "slot_id": 0}]
