"""H2C: starts on the left, on the right and on both sides (docs/features/two-extruders.md).

The file says which extruder prints each filament; the printer reports its nozzles per side, its rack and which
side each feeder is on. The start uses Bambu Studio's mapping and, for the right extruder, the printer's own
nozzle mapping first. Recordings and values from the test printer, 2026-12-11.
"""
from __future__ import annotations

import dataclasses
import json
import zipfile
from pathlib import Path

import pytest

from app.adapters.base import PrinterConfig, RemoteFile, StartRejected, StartSpec
from app.adapters.bambu.codec import (
    BambuStatusParser,
    command_echo,
    feeder_mapping,
    mapping_covers,
    needs_nozzle_mapping,
    nozzle_mapping_request,
    project_file,
)
from app.adapters.sim.scenarios import H2C_INVENTORY, H2C_NOZZLES, H2C_TRAYS
from app.db import Database
from app.domain import extruders
from app.domain import jobs as J
from app.domain import slots as S
from app.domain.jobs import JobError, JobService, JobServiceConfig
from app.domain.status import PrintState
from app.files.profile import MISMATCH, OK, UNKNOWN, read_profile
from app.printers import PrinterInput, ValidationError
from tests.conftest import keys_of, make_manager, raises_key, wait_until

FIX = Path(__file__).parent / "fixtures" / "bambu" / "real"


# --- a file sliced for H2C --------------------------------------------------------------------------
def h2c_3mf(path: Path, filaments, *, nozzles: str = "0.4,0.4", gcode: bytes = b"; h2c\nG28\n") -> Path:
    """A ``.gcode.3mf`` with the plate metadata Bambu Studio 02.09.01.70 writes for H2C. ``filaments``:
    (type, colour, side, nozzle, flow, group) per filament in the project; ``side`` None = not on the plate.
    """
    maps = " ".join("1" if f[2] == "left" else "2" for f in filaments)
    tags = "".join(
        f'<filament id="{i}" tray_info_idx="GFL99" type="{t}" color="{c}" used_g="{"5.0" if side else "0"}" '
        f'group_id="{g}" nozzle_diameter="{n:.2f}" volume_type="{v}"/>'
        for i, (t, c, side, n, v, g) in enumerate(filaments, start=1))
    si = ('<?xml version="1.0" encoding="UTF-8"?><config><plate><metadata key="index" value="1"/>'
          '<metadata key="printer_model_id" value="O1C2"/>'
          f'<metadata key="nozzle_diameters" value="{nozzles}"/><metadata key="prediction" value="600"/>'
          f'<metadata key="filament_maps" value="{maps}"/>{tags}</plate></config>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Metadata/slice_info.config", si)
        z.writestr("Metadata/plate_1.gcode", gcode)
        z.writestr("3D/3dmodel.model", "<model/>")
    return path


LEFT_PLA = ("PLA", "#F0D020", "left", 0.4, "Standard", 0)
RIGHT_PLA = ("PLA", "#FFFFFF", "right", 0.4, "Standard", 1)
RIGHT_PETG = ("PETG", "#D9822B", "right", 0.4, "Standard", 2)


def test_the_file_gives_each_filament_its_side_nozzle_and_flow(tmp_path):
    p = h2c_3mf(tmp_path / "a.gcode.3mf", [RIGHT_PLA, LEFT_PLA, ("ASA", "#000000", None, 0.4, "Standard", 3)])
    prof = read_profile(p, p.name)
    assert [(f["id"], f["side"], f["nozzle"], f["volume"], f["cate"], f["group"]) for f in prof.filaments] == [
        (1, "right", 0.4, "Standard", "GFL99", 1), (2, "left", 0.4, "Standard", "GFL99", 0)]
    assert S.sided(prof.to_dict()) and prof.nozzle == 0.4


def test_a_one_nozzle_file_has_no_sides(tmp_path):
    p = h2c_3mf(tmp_path / "b.gcode.3mf", [LEFT_PLA], nozzles="0.4")
    assert "side" not in read_profile(p, p.name).filaments[0]


# --- what the printer reports (recording 2026-11-23) -----------------------------------------------
def test_codec_gives_sides_rack_and_ignores_the_top_level_nozzle():
    msg = json.loads((FIX / "h2c_01.01.05.00_push_full.json").read_text())
    v = BambuStatusParser("H2C").parse(msg).values
    sides = {t["source"]: t.get("side") for t in v["trays"]}
    assert sides["external:254"] == "left" and sides["external:255"] == "right"
    assert {sides[f"ams:{n}"] for n in range(4)} == {"right"}  # AMS info "1003": bits 8–11 = 0, the right
    assert [n["side"] for n in v["nozzles"]] == ["right", "left"]
    assert [n["pos"] for n in v["nozzle_inventory"]][:2] == [0, 1]
    assert any(n["pos"] >= 16 for n in v["nozzle_inventory"])
    p1s = BambuStatusParser("P1S").parse(msg).values
    assert "nozzle_inventory" not in p1s and all("side" not in t for t in p1s["trays"])


def test_top_level_nozzle_is_not_read_on_two_extruders():
    v = BambuStatusParser("H2C").parse({"print": {"nozzle_diameter": "0.8"}})
    assert v is None or "nozzle_diameter" not in v.values


# --- the mapping in the start command --------------------------------------------------------------
def test_external_spool_in_bambu_studios_form():
    """Verified on H2C 2026-12-11: the left spool as -1 with ams_mapping2 254 (the empty mapping held the print
    in stage 4 with 07FF_C006). H2S gets the same form with its one spool, 255 (operator 2026-12-11).
    """
    assert feeder_mapping("external:254", "H2C") == {"use_ams": False, "ams_mapping": [-1],
                                                     "ams_mapping2": [{"ams_id": 254, "slot_id": 0}]}
    assert feeder_mapping("external:255", "H2C")["ams_mapping2"] == [{"ams_id": 255, "slot_id": 0}]
    assert feeder_mapping("external", "H2S") == {"use_ams": False, "ams_mapping": [-1],
                                                 "ams_mapping2": [{"ams_id": 255, "slot_id": 0}]}
    assert feeder_mapping("ams:6", "H2S")["ams_mapping2"] == [{"ams_id": 1, "slot_id": 2}]
    assert feeder_mapping("external", "P2S") == {"use_ams": False, "ams_mapping": []}  # unchanged
    with pytest.raises(ValueError):
        feeder_mapping("external:254", "P2S")


def test_mixed_start_matches_the_verified_one():
    """The five-filament start of 2026-12-11: left from spool 254, the right from AMS 1."""
    fils = [{"id": n, "type": "PLA", "color": c, "side": s} for n, c, s in (
        (1, "#ff8000", "right"), (2, "#ffff80", "left"), (3, "#ffffff", "right"), (4, "#0080c0", "right"),
        (5, "#000000", "right"))]
    trays = [{"source": f"ams:{n}", "type": "PLA", "color": c, "side": "right"}
             for n, c in ((0, "#000000"), (1, "#0080c0"), (2, "#ffffff"), (3, "#ff8000"))]
    trays.append({"source": "external:254", "type": "PLA", "color": "#ffff80", "side": "left"})
    rows = S.plan(fils, trays)
    p = project_file("1", name="a.gcode.3mf", subtask_name="a", plate_param="Metadata/plate_1.gcode", md5="x",
                     feeder="ams:0", slots=rows, model="H2C")["print"]
    assert p["use_ams"] is True and p["ams_mapping"] == [3, -1, 2, 1, 0]
    assert p["ams_mapping2"] == [{"ams_id": 0, "slot_id": 3}, {"ams_id": 254, "slot_id": 0},
                                 {"ams_id": 0, "slot_id": 2}, {"ams_id": 0, "slot_id": 1}, {"ams_id": 0, "slot_id": 0}]


def test_a_filament_is_only_fed_from_its_own_side():
    left_asa = {"id": 1, "type": "ASA", "color": "#8a8a8a", "side": "left"}
    rows = S.plan([left_asa], H2C_TRAYS)  # ASA only on external 255, the right
    assert rows[0].source is None
    msgs = S.wrong_side(rows, H2C_TRAYS)
    assert keys_of(msgs) == ["slot.wrong_side"]
    # By hand on the wrong side: not taken either
    assert S.plan([left_asa], H2C_TRAYS, manual={1: "external:255"})[0].source is None
    # Same material on both sides: the right side wins for a right filament
    right_pla = {"id": 1, "type": "PLA", "color": "#f0d020", "side": "right"}
    assert S.plan([right_pla], H2C_TRAYS)[0].source.startswith("ams:")


# --- the nozzle per side ----------------------------------------------------------------------------
def test_nozzle_check_per_side():
    left = {"side": "left", "nozzle": 0.4, "volume": "Standard"}
    assert extruders.check_sides([left], H2C_NOZZLES, H2C_INVENTORY) == ([], [])
    mm, unk = extruders.check_sides([dict(left, nozzle=0.6)], H2C_NOZZLES, H2C_INVENTORY)
    assert keys_of(mm) == ["file.chk.nozzle_side"] and not unk  # the rack does not serve the left
    # Right: 0.6 High Flow sits in the rack, the printer swaps
    assert extruders.check_sides([{"side": "right", "nozzle": 0.6, "volume": "High Flow"}], H2C_NOZZLES,
                                 H2C_INVENTORY) == ([], [])
    assert keys_of(extruders.check_sides([{"side": "right", "nozzle": 0.8, "volume": "Standard"}], H2C_NOZZLES,
                                         H2C_INVENTORY)[0]) == ["file.chk.nozzle_side"]
    # Flow type off: a warning only
    mm, unk = extruders.check_sides([dict(left, volume="High Flow")], H2C_NOZZLES, H2C_INVENTORY)
    assert not mm and keys_of(unk) == ["file.chk.flow_side"]
    # Not reported: unknown
    assert keys_of(extruders.check_sides([left], None, None)[1]) == ["file.chk.nozzle_side_unknown"]


# --- get_auto_nozzle_mapping ------------------------------------------------------------------------
FILS = ({"id": 1, "type": "PLA", "color": "#ff8000", "side": "right", "nozzle": 0.4, "volume": "Standard",
         "cate": "GFA00", "group": 4},
        {"id": 2, "type": "PLA", "color": "#ffff80", "side": "left", "nozzle": 0.4, "volume": "Standard",
         "cate": "GFA00", "group": 0})


def test_nozzle_mapping_request_has_studios_fields():
    req = nozzle_mapping_request("s1", filaments=FILS, sources={1: "ams:3", 2: "external:254"},
                                 inventory=H2C_INVENTORY)["print"]
    assert req["command"] == "get_auto_nozzle_mapping" and req["sequence_id"] == "s1"
    assert len(req["ams_mapping"]) == 33 and req["ams_mapping"][:3] == [0xFFFF, 3, 254 << 8]
    assert req["fila_info"][0] == {"id": 1, "direction": 2, "group": 4, "nozzle_d": "0.40", "nozzle_v": "Standard",
                                   "cate": "GFA00", "color": "FF8000FF"}
    assert req["fila_info"][1]["direction"] == 1
    assert [n["pos"] for n in req["nozzle_info"]] == [0, 1, 16, 18]
    assert req["nozzle_info"][3]["nozzle_d"] == "0.60" and req["nozzle_info"][3]["nozzle_v"] == "High Flow"
    assert needs_nozzle_mapping("H2C", FILS) and not needs_nozzle_mapping("H2C", FILS[1:])
    assert not needs_nozzle_mapping("H2D", FILS)


def test_nozzle_mapping_reply_as_recorded():
    reply = {"print": {"command": "get_auto_nozzle_mapping", "errno": 0, "mapping": [16, 1, 17, 16, 17] + [-1] * 27,
                       "result": "success", "sequence_id": "s1", "type": "auto"}}
    e = command_echo(reply)
    assert e["result"] == "success" and e["mapping"][:2] == [16, 1]
    assert mapping_covers(e["mapping"], FILS) and not mapping_covers([16, -1], FILS)
    # A copy of the request without a result does not settle it
    assert command_echo({"print": {"command": "get_auto_nozzle_mapping", "sequence_id": "s1"}})["pending"]


# --- the feeder setting -----------------------------------------------------------------------------
def test_left_and_right_spool_only_on_two_extruders():
    base = dict(name="x", vendor="bambu", host="10.0.0.9", serial="SERIAL0001", access_code="ABCD1234")
    PrinterInput(**base, model="H2C", feeder="external:254").validate(require_secret=True)
    with raises_key(ValidationError, "printer.err.feeder_side"):
        PrinterInput(**base, model="P2S", feeder="external:254").validate(require_secret=True)


# --- the job against a simulated H2C ----------------------------------------------------------------
H2C = PrinterConfig(id="h2c", name="H2C", vendor="bambu", model="H2C", transport="sim", stale_after_s=30,
                    feeder="external:254")
IDLE_H2C = dict(state=PrintState.IDLE, errors=[], job_name=None, nozzle_diameter=0.4, trays=H2C_TRAYS,
                ams_units=1, nozzles=H2C_NOZZLES, nozzle_inventory=H2C_INVENTORY)


class Env:
    def __init__(self, clock, tmp_path):
        self.tmp = tmp_path
        self.m, self.f = make_manager(clock, [H2C])
        self.ctl = self.f.controls["h2c"]
        self.ctl.set_initial(**IDLE_H2C)
        self.db = Database(str(tmp_path / "db.sqlite3"))
        self.svc = JobService(self.db, self.m, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.01,
                                                                not_started_min_reads=3), audit=lambda *a: None)

    async def __aenter__(self):
        await self.m.start()
        await self.svc.start()
        await wait_until(lambda: self.m.snapshot("h2c").get("nozzle_inventory").known)
        return self

    async def __aexit__(self, *exc):
        await self.svc.stop()
        await self.m.stop()

    def created(self, filaments, name="h2c"):
        p = h2c_3mf(self.tmp / f"{name}.gcode.3mf", filaments)
        return self.svc.create("h2c", p, f"{name}.gcode.3mf", None, "operatør")

    async def uploaded(self, filaments, name="h2c"):
        jid = self.created(filaments, name)
        self.svc.begin_transfer(jid, "operatør")
        await wait_until(lambda: self.svc.get(jid)["state"] in (J.UPLOADED, J.VALIDATED, J.REJECTED), msg="overført")
        return jid


@pytest.mark.anyio
async def test_start_on_the_left_uses_spool_254_and_no_nozzle_mapping(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded([LEFT_PLA])
        await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        spec = e.ctl.start_specs[-1]
        assert [r.source for r in spec.slots] == ["external:254"]
        assert [f["side"] for f in spec.filaments] == ["left"]
        assert e.ctl.nozzle_map_requests == []
        p = project_file("1", name="a", subtask_name="a", plate_param="x", md5="x", feeder=spec.feeder,
                         slots=spec.slots, model="H2C")["print"]
        assert p["ams_mapping"] == [-1] and p["ams_mapping2"] == [{"ams_id": 254, "slot_id": 0}]


@pytest.mark.anyio
async def test_start_on_the_right_asks_for_the_nozzle_mapping(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded([RIGHT_PETG])
        await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        spec = e.ctl.start_specs[-1]
        assert [r.source for r in spec.slots] == ["ams:2"]
        assert e.ctl.nozzle_map_requests == [spec.marker] and spec.nozzle_inventory == H2C_INVENTORY


@pytest.mark.anyio
async def test_start_on_both_sides(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded([RIGHT_PLA, LEFT_PLA])
        await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        spec = e.ctl.start_specs[-1]
        assert {r.filament: r.source for r in spec.slots} == {1: "ams:0", 2: "external:254"}
        assert len(e.ctl.nozzle_map_requests) == 1


@pytest.mark.anyio
async def test_wrong_side_is_refused_with_the_reason(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded([("ASA", "#8a8a8a", "left", 0.4, "Standard", 0)])
        with raises_key(JobError, "slot.wrong_side"):
            await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        assert e.ctl.start_requests == []


@pytest.mark.anyio
async def test_wrong_nozzle_on_a_side_and_a_flow_warning(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        bad = e.svc.get(e.created([("PLA", "#F0D020", "left", 0.6, "Standard", 0)], name="bad"))
        assert bad["verdict"] == MISMATCH
        assert "file.chk.nozzle_side" in keys_of(e.svc.fit("h2c", e.svc.archive.require(bad["file_id"])).reasons)
        warn = e.svc.get(e.created([("PLA", "#F0D020", "left", 0.4, "High Flow", 0)], name="warn"))
        assert warn["verdict"] == UNKNOWN
        assert keys_of(e.svc.fit("h2c", e.svc.archive.require(warn["file_id"])).reasons) == ["file.chk.flow_side"]
        rack = e.svc.get(e.created([("PETG", "#D9822B", "right", 0.6, "High Flow", 0)], name="rack"))
        assert rack["verdict"] == OK  # the 0.6 High Flow is in the rack


@pytest.mark.anyio
async def test_refused_nozzle_mapping_and_error_state_start_nothing(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded([RIGHT_PLA])
        e.ctl.start_mode = "nozzle_map_refused"
        job = await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        assert job["state"] == J.START_REJECTED and keys_of(job["detail"]) == ["start.err.nozzle_map_failed"]
        e.ctl.start_mode = "error_state"
        job = await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        assert job["state"] == J.START_REJECTED and keys_of(job["detail"]) == ["start.err.error_state"]
        e.ctl.start_mode = "ok"
        await e.svc.request_start(jid, "operatør", plate_confirmed=True)
        await wait_until(lambda: e.svc.get(jid)["state"] == J.START_OBSERVED)


# --- the Bambu adapter against a fake H2C over MQTT -------------------------------------------------
@pytest.fixture
async def h2c_rig(tmp_path, clock):
    from tests.fakes.bambu import FakeBambuPrinter
    from tests.test_bambu_adapter import MemFP, manager_for
    printer = FakeBambuPrinter(tmp_path)
    printer.full_status = json.loads((FIX / "h2c_01.01.05.00_push_full.json").read_text())
    await printer.start()
    fp = MemFP()
    m = manager_for(printer, clock, fp, keepalive=5, model="H2C")
    await m.start()
    await wait_until(lambda: m.view("p1s")["connection"] == "CONNECTED")
    yield printer, m
    await m.stop()
    await printer.stop()


def _spec(filaments, slots=None, feeder="external:254"):
    name = "Lokk_pf1234abcd.gcode.3mf"
    return StartSpec(remote=RemoteFile("sdcard", name, name, 10), marker="pf1234abcd",
                     plate_param="Metadata/plate_1.gcode", gcode_md5="d" * 32, feeder=feeder, slots=slots,
                     filaments=tuple(filaments), nozzle_inventory=H2C_INVENTORY)


def _sent(printer, command):
    return [r["payload"]["print"] for r in printer.requests if r["payload"].get("print", {}).get("command") == command]


@pytest.mark.anyio
async def test_adapter_right_start_sends_the_printers_nozzle_mapping(h2c_rig):
    printer, m = h2c_rig
    rows = S.plan(list(FILS), H2C_TRAYS + ({"source": "ams:3", "type": "PLA", "color": "#ff8000", "side": "right"},))
    await m.adapters["p1s"].start(_spec(FILS, slots=tuple(rows), feeder=rows[0].source))
    req = _sent(printer, "get_auto_nozzle_mapping")
    assert len(req) == 1 and [f["direction"] for f in req[0]["fila_info"]] == [2, 1]
    start = _sent(printer, "project_file")[0]
    assert start["nozzle_mapping"] == printer.nozzle_mapping
    assert start["ams_mapping2"][1] == {"ams_id": 254, "slot_id": 0}


@pytest.mark.anyio
async def test_adapter_left_start_has_no_nozzle_mapping(h2c_rig):
    printer, m = h2c_rig
    await m.adapters["p1s"].start(_spec(FILS[1:2], feeder="external:254"))
    assert _sent(printer, "get_auto_nozzle_mapping") == []
    start = _sent(printer, "project_file")[0]
    assert "nozzle_mapping" not in start and start["ams_mapping"] == [-1]


@pytest.mark.anyio
async def test_adapter_refused_or_silent_mapping_sends_no_start(h2c_rig):
    printer, m = h2c_rig
    printer.nozzle_map_mode = "fail"
    with raises_key(StartRejected, "start.err.nozzle_map_failed"):
        await m.adapters["p1s"].start(_spec(FILS[:1], feeder="ams:0"))
    printer.nozzle_map_mode = "silent"
    m.adapters["p1s"].start_ack_timeout_s = 0.2
    with raises_key(StartRejected, "start.err.nozzle_map_failed"):
        await m.adapters["p1s"].start(_spec(FILS[:1], feeder="ams:0"))
    assert _sent(printer, "project_file") == []


@pytest.mark.anyio
async def test_adapter_error_state_is_explained(h2c_rig):
    printer, m = h2c_rig
    printer.project_file_mode = "error_state"
    with raises_key(StartRejected, "start.err.error_state"):
        await m.adapters["p1s"].start(_spec(FILS[1:2]))


@pytest.mark.anyio
async def test_a_file_without_sides_is_not_started_on_h2c(clock, tmp_path):
    from tests.fakes import files
    async with Env(clock, tmp_path) as e:
        p = files.bambu_3mf(tmp_path / "old.gcode.3mf", model_id="O1C2", nozzle="0.4", filaments=["PLA"])
        job = e.svc.get(e.svc.create("h2c", p, "old.gcode.3mf", None, "operatør"))
        v = e.svc.fit("h2c", e.svc.archive.require(job["file_id"]))
        assert keys_of(v.reasons) == ["file.chk.no_sides"] and not e.svc.fit_overridable(v)


# --- against the recordings from the H2C test printer (2026-12-11) ----------------------------------
def test_filament_seq_is_the_first_use_in_the_gcode(tmp_path):
    """Tool n is filament n + 1; repeats in a row count once; T1000 and up are other commands."""
    gcode = b"G28\nT1000\nT1\nT1\nG1 X1\nT0\nT2\nT0\nT2\n"
    p = h2c_3mf(tmp_path / "s.gcode.3mf", [RIGHT_PLA, LEFT_PLA, RIGHT_PETG], gcode=gcode)
    prof = read_profile(p, p.name)
    assert [(f["id"], f["first_use"]) for f in prof.filaments] == [(1, 1), (2, 0), (3, 2)]
    req = nozzle_mapping_request("s", filaments=prof.filaments, sources={}, inventory=H2C_INVENTORY)["print"]
    assert req["filament_seq"] == [-1, 1, 0, 2]


def _recorded(name):
    return json.loads((FIX / f"h2c_01.01.05.00_{name}.json").read_text())


def test_nozzle_mapping_request_equals_the_recorded_one():
    rec = _recorded("nozzle_mapping")["request"]["print"]
    fils = [{"id": f["id"], "side": "left" if f["direction"] == 1 else "right", "group": f["group"],
             "nozzle": float(f["nozzle_d"]), "volume": f["nozzle_v"], "cate": f["cate"],
             "color": "#" + f["color"][:6].lower(), "first_use": rec["filament_seq"][f["id"]]}
            for f in rec["fila_info"]]
    inv = [{"pos": n["pos"], "diameter": float(n["nozzle_d"]), "flow": n["nozzle_v"], "wear": n["wear"],
            "cate": n["cate"], "color": n["color"]} for n in rec["nozzle_info"]]
    sources = {1: "ams:3", 2: "external:254", 3: "ams:2", 4: "ams:1", 5: "ams:0"}
    ours = nozzle_mapping_request(rec["sequence_id"], filaments=fils, sources=sources, inventory=inv)["print"]
    assert ours == rec


def test_start_commands_equal_the_recorded_ones():
    """The left start with spool 254 and the five-filament start with the nozzle mapping, as sent on the test
    printer, are what the app now sends."""
    cases = {c["case"]: c["sent"]["print"] for c in _recorded("project_file")}
    left = cases["left, Studio external mapping"]
    ours = project_file(left["sequence_id"], name=left["url"][len("ftp:///"):], subtask_name=left["subtask_name"],
                        plate_param=left["param"], md5=left["md5"], feeder="external:254",
                        url_template="ftp:///{name}", model="H2C")["print"]
    assert ours == left
    both = cases["left + right, nozzle_mapping"]
    fils = [{"id": n, "type": "PLA", "color": None, "side": "left" if n == 2 else "right"} for n in range(1, 6)]
    trays = [{"source": s, "type": "PLA", "color": None, "side": "left" if s == "external:254" else "right"}
             for s in ("ams:3", "external:254", "ams:2", "ams:1", "ams:0")]
    rows = S.plan(fils, trays, manual={1: "ams:3", 2: "external:254", 3: "ams:2", 4: "ams:1", 5: "ams:0"})
    ours = project_file(both["sequence_id"], name=both["url"][len("ftp:///"):], subtask_name=both["subtask_name"],
                        plate_param=both["param"], md5=both["md5"], feeder=rows[0].source, slots=rows,
                        url_template="ftp:///{name}", model="H2C", nozzle_mapping=both["nozzle_mapping"])["print"]
    assert ours == both


# --- every other model starts as before --------------------------------------------------------------
BEFORE = {"P1S": "file:///sdcard/{name}", "P2S": "ftp:///{name}", "X1C": "file:///sdcard/{name}"}


@pytest.mark.parametrize("model", sorted(BEFORE))
def test_p1s_p2s_and_x1c_start_exactly_as_before(model):
    """The start command of 1.0.19 (before H2C support), field by field."""
    def start(**kw):
        return project_file("7", name="a_pf1.gcode.3mf", subtask_name="a_pf1", plate_param="Metadata/plate_1.gcode",
                            md5="d" * 32, url_template=BEFORE[model], model=model, **kw)["print"]
    base = {"sequence_id": "7", "command": "project_file", "param": "Metadata/plate_1.gcode",
            "url": BEFORE[model].format(name="a_pf1.gcode.3mf"), "subtask_name": "a_pf1", "md5": "d" * 32,
            "project_id": "0", "profile_id": "0", "task_id": "0", "subtask_id": "0", "bed_type": "auto",
            "timelapse": False, "bed_levelling": True, "flow_cali": False, "vibration_cali": False,
            "layer_inspect": False}
    assert start(feeder="external") == {**base, "use_ams": False, "ams_mapping": []}
    assert start(feeder="ams:6") == {**base, "use_ams": True, "ams_mapping": [6]}
    rows = [S.SlotRow(1, "PETG", None, 1.0, "ams:0", "PETG", None, S.EXACT, S.AUTO),
            S.SlotRow(3, "PETG", None, 1.0, "external", "PETG", None, S.EXACT, S.AUTO)]
    assert start(feeder="ams:0", slots=rows) == {**base, "use_ams": True, "ams_mapping": [0, -1, 254]}
    assert not needs_nozzle_mapping(model, [{"id": 1, "side": "right"}])


def test_h2s_start_changes_only_the_external_spool_and_unused_filaments():
    """H2S (operator 2026-12-11, "H2S too"): an AMS slot is sent as before plus ams_mapping2; the external spool
    is now -1 with ams_mapping2 255 (was an empty mapping, or 254 in a mixed job); an unused filament is 255/255
    in ams_mapping2 (was -1/-1)."""
    assert feeder_mapping("ams:6", "H2S") == {"use_ams": True, "ams_mapping": [6],
                                              "ams_mapping2": [{"ams_id": 1, "slot_id": 2}]}
    assert feeder_mapping("external", "H2S") == {"use_ams": False, "ams_mapping": [-1],
                                                 "ams_mapping2": [{"ams_id": 255, "slot_id": 0}]}


# --- the left and right external spools by name (review L2) -----------------------------------------
def test_the_two_external_spools_are_named_left_and_right():
    from app.i18n import Translator
    from app.printer_import import feeder_text as import_text
    from app.web.tiles import feeder_text
    t = Translator()
    en = lambda key, **kw: t.t(key, "en", **kw)  # noqa: E731
    assert feeder_text("external:254", en) == "Left external spool"
    assert feeder_text("external:255", en) == "Right external spool"
    assert t.text(J.feeder_msg("external:254"), "en") == "Left external spool"
    left_asa = {"id": 1, "type": "ASA", "color": "#8a8a8a", "side": "left"}
    [msg] = S.wrong_side(S.plan([left_asa], H2C_TRAYS), H2C_TRAYS)
    assert t.text(msg, "en").endswith("other side (Right external spool). Load it on the left side, or slice the file again.")
    assert import_text("external:254", en) == "external:254"  # the printer list reads it back as it is


def test_the_printer_form_offers_the_side_spools_only_for_two_extruders(tmp_path):
    from fastapi.testclient import TestClient

    from app.adapters.registry import AdapterFactory
    from app.domain.manager import StatusManager
    from app.web.app import create_app
    from tests.conftest import csrf_of, login
    from tests.test_auth_admin import BAMBU, Services
    svc = Services(str(tmp_path / "db.sqlite3"))
    manager = StatusManager([], AdapterFactory(svc.repo))
    c = TestClient(create_app(manager, svc.auth, svc.repo, start_manager=False))
    with c:
        login(c)
        new = c.get("/admin/printers/new?vendor=bambu").text
        assert 'value="external:254"  data-side hidden disabled>Left external spool' in new.replace("\n", "")
        assert '<option value="H2C"  data-two-extruders>' in new and '<option value="P1S" >' in new
        for model, serial in (("H2C", "TESTSERIAL00004"), ("P1S", "TESTSERIAL00005")):
            form = c.get("/admin/printers/new?vendor=bambu")
            c.post("/admin/printers", data={**BAMBU, "model": model, "name": model, "serial": serial,
                                            "csrf": csrf_of(form.text)}, follow_redirects=False)
        rows = {r["model"]: r["id"] for r in svc.repo.list()}
        h2c = c.get(f"/admin/printers/{rows['H2C']}/edit").text
        p1s = c.get(f"/admin/printers/{rows['P1S']}/edit").text
        assert 'value="external:255"  data-side>Right external spool' in h2c
        assert 'value="external:255"  data-side hidden disabled>' in p1s


def test_the_demo_fleet_has_an_h2c_with_a_file_that_fits_it(tmp_path):
    from app.adapters.sim.demo_files import archive_entries, write_demo_file
    root = Path(__file__).resolve().parents[1]
    fleet = json.loads((root / "config" / "demo-fleet.json").read_text(encoding="utf-8"))["printers"]
    assert any(p["model"] == "H2C" and p["scenario"] == "idle_h2c" for p in fleet)
    entry = next(e for e in archive_entries(root / "config" / "demo-fleet.json") if e["model"] == "H2C")
    prof = read_profile(write_demo_file(tmp_path, entry), entry["name"])
    assert [f["side"] for f in prof.filaments] == ["left", "right"]
    assert [f["first_use"] for f in prof.filaments] == [0, 1]
    mismatch, unknown = extruders.check_sides(prof.filaments, H2C_NOZZLES, H2C_INVENTORY)
    assert not mismatch and not unknown


# --- the one switch back to the old H2S form ---------------------------------------------------------
H2S_BEFORE = json.loads((Path(__file__).parent / "fixtures" / "bambu" / "h2s_starts_1_0_19.json").read_text())["starts"]


def _h2s_starts():
    rows = [S.SlotRow(1, "PETG", None, 1.0, "ams:0", "PETG", None, S.EXACT, S.AUTO),
            S.SlotRow(3, "PETG", None, 1.0, "external", "PETG", None, S.EXACT, S.AUTO)]
    rows2 = [S.SlotRow(1, "PETG", None, 1.0, "ams:5", "PETG", None, S.EXACT, S.AUTO),
             S.SlotRow(2, "PLA", None, 1.0, "ams:0", "PLA", None, S.EXACT, S.AUTO)]
    cases = {"external": dict(feeder="external"), "ams6": dict(feeder="ams:6"),
             "mixed_external": dict(feeder="ams:0", slots=rows), "two_ams": dict(feeder="ams:0", slots=rows2)}
    return {k: json.dumps(project_file("7", name="a_pf1.gcode.3mf", subtask_name="a_pf1",
                                       plate_param="Metadata/plate_1.gcode", md5="d" * 32,
                                       url_template="ftp:///{name}", model="H2S", **kw))
            for k, kw in cases.items()}


def test_taking_h2s_out_of_studio_form_models_restores_the_old_starts_byte_for_byte(monkeypatch):
    """The rollback for the H2S is one line: H2S out of STUDIO_FORM_MODELS. The four start commands then equal,
    as sent text, those the codec made before the H2C support (single feeder, AMS slot, a mixed job with the
    external spool and an unused filament, and two AMS slots)."""
    assert _h2s_starts() != H2S_BEFORE  # today H2S has Bambu Studio's form
    monkeypatch.setattr(S, "STUDIO_FORM_MODELS", S.STUDIO_FORM_MODELS - {"H2S"})
    assert _h2s_starts() == H2S_BEFORE
