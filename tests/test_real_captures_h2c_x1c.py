"""Real recordings from an H2C and an X1-Carbon, 2026-12-11 (tests/fixtures/bambu/real).

Recorded with scripts/capture_bambu.py and stand-alone test scripts on the two test printers, anonymised. The
expectations are what the operator confirmed at the printer the same day (docs/compat-matrix.md). The
connection-data check in test_real_captures.py covers these files too.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.adapters.bambu.codec import BambuStatusParser, command_echo
from app.domain.status import PrintState

REAL = Path(__file__).parent / "fixtures" / "bambu" / "real"


def _load(name: str):
    return json.loads((REAL / name).read_text(encoding="utf-8"))


def _values(name: str, model: str) -> dict:
    return BambuStatusParser(model).parse(_load(name)).values


def test_x1c_idle_is_read_like_the_screen():
    v = _values("x1c_01.11.02.00_push_full.json", "X1C")
    assert v["state"] == PrintState.IDLE
    assert v["nozzle_diameter"] == 0.4
    assert v["chamber_temp"] == 27.0  # from device.ctc: firmware 01.11 sends no chamber_temper
    assert [t["source"] for t in v["trays"]] == ["external"]  # no AMS
    assert v["ams_units"] == 0
    assert v["lights"] == {"chamber": True}


def test_x1c_get_version_names_the_model_and_firmware():
    ota = next(m for m in _load("x1c_01.11.02.00_get_version.json")["info"]["module"] if m["name"] == "ota")
    assert ota["sw_ver"] == "01.11.02.00"


def test_h2c_top_level_nozzle_is_not_the_mounted_nozzles():
    """The operator confirmed 0.4 standard in both extruders; the top-level fields still say 0.8 high flow. The
    nozzle check for an H2C must use the nozzle per extruder, never ``nozzle_diameter``.
    """
    p = _load("h2c_01.01.05.00_push_finish.json")["print"]
    assert (p["nozzle_diameter"], p["nozzle_type"]) == ("0.8", "HH01-0.8")
    v = BambuStatusParser("H2C").parse({"print": p}).values
    assert [(n["id"], n["diameter"]) for n in v["nozzles"]] == [(0, 0.4), (1, 0.4)]
    assert v["state"] == PrintState.FINISHED


def test_h2c_rack_nozzles_are_reported_beside_the_mounted_ones():
    infos = _load("h2c_01.01.05.00_push_finish.json")["print"]["device"]["nozzle"]["info"]
    ids = sorted(n["id"] for n in infos)
    assert 0 in ids and 1 in ids
    assert [i for i in ids if i >= 16]  # the rack (Vortek), id 16 and up


@pytest.mark.parametrize("name,model,stage,slug", [
    # 74 is named after Bambu Studio's stage list since 2026-12-11. 54 stays unnamed: Bambu Studio calls it
    # waiting for the bed, but the X1C screen said "Homing toolhead" (review M1)
    ("x1c_01.11.02.00_push_printing.json", "X1C", 54, "other:54"),
    ("h2c_01.01.05.00_push_printing.json", "H2C", 74, "bed_object_check"),
])
def test_stage_numbers_from_the_recordings_have_names(name, model, stage, slug):
    from app.web.tiles import stage_text
    v = _values(name, model)
    assert v["state"] == PrintState.PRINTING
    assert v["stage"] == stage
    t = lambda k, **p: k + (f":{p['n']}" if p else "")  # noqa: E731
    assert stage_text(stage, "PRINTING", t) == f"stage.{slug}"


def test_x1c_unload_prompt_is_a_print_error():
    v = _values("x1c_01.11.02.00_push_unload_prompt.json", "X1C")
    assert [e.code for e in v["errors"]] == ["PRINT_ERROR_07FF_C003", "HMS_07FF_2000_0002_0004"]


@pytest.mark.parametrize("name", ["x1c_01.11.02.00_echoes.json", "h2c_01.01.05.00_echoes.json"])
def test_echoes_from_both_models(name):
    """Light: "success" per light (two on H2C). Pause and resume while idle: "FAIL", "ERROR STATE" in capitals.
    During a print speed, pause, resume and stop: "SUCCESS". The app reads the result in lower case.
    """
    got = [(e["sent"], command_echo(e["echo"])["result"], command_echo(e["echo"])["reason"]) for e in _load(name)]
    assert ("pause", "fail", "ERROR STATE") in got and ("resume", "fail", "ERROR STATE") in got
    for sent in ("speed 3", "speed 2", "stop"):
        assert (sent, "success", "SUCCESS") in got
    lights = [r for s, r, _ in got if s.startswith("light")]
    assert lights and set(lights) == {"success"}
    assert len(lights) == (4 if name.startswith("h2c") else 2)


def test_h2c_auto_nozzle_mapping_reply_gives_a_position_per_filament():
    """get_auto_nozzle_mapping (format as Bambu Studio sends it, V0) for five PLA: filament 2 on the left, 1, 3, 4
    and 5 on the right with four nozzle groups. The printer answered with one position per filament (0-based):
    1 = left, 16 and 17 = rack places R1 and R2 (17 is the home of the hotend then in the right extruder), -1 unused.
    """
    d = _load("h2c_01.01.05.00_nozzle_mapping.json")
    req, rep = d["request"]["print"], d["reply"]["print"]
    assert req["command"] == rep["command"] == "get_auto_nozzle_mapping"
    assert rep["sequence_id"] == req["sequence_id"]
    assert (rep["result"], rep["errno"], rep["type"]) == ("success", 0, "auto")
    assert rep["mapping"][:5] == [16, 1, 17, 16, 17]
    assert set(rep["mapping"][5:]) == {-1} and len(rep["mapping"]) == 32
    assert [f["direction"] for f in req["fila_info"]] == [2, 1, 2, 2, 2]  # 1 = left, 2 = right


def test_h2c_project_file_needs_the_external_spool_mapping():
    starts = {s["case"]: s for s in _load("h2c_01.01.05.00_project_file.json")}
    app = starts["left, app mapping (held in stage 4)"]["sent"]["print"]
    assert (app["use_ams"], app["ams_mapping"]) == (False, []) and "ams_mapping2" not in app
    studio = starts["left, Studio external mapping"]
    assert studio["sent"]["print"]["ams_mapping"] == [-1]
    assert studio["sent"]["print"]["ams_mapping2"] == [{"ams_id": 254, "slot_id": 0}]
    assert command_echo(studio["echo"])["result"] == "success"
    busy = starts["left, refused while loading (ams_status 263)"]
    assert (command_echo(busy["echo"])["result"], command_echo(busy["echo"])["reason"]) == ("fail", "ERROR STATE")
    both = starts["left + right, nozzle_mapping"]
    assert both["sent"]["print"]["nozzle_mapping"][:5] == [16, 1, 17, 16, 17]
    assert command_echo(both["echo"])["result"] == "success"


def test_h2c_hotend_swap_is_seen_in_the_rack_bits_while_the_extruder_ids_stay():
    """A swap on the right extruder during the preparation: the rack bit of the hotend being fetched clears, the
    extruder's own bit (0) clears while it is empty; ``hnow`` stays 0 (it names the extruder, not the hotend).
    """
    frames = _load("h2c_01.01.05.00_hotend_swap.json")
    exist = []
    for f in frames:
        e = f["print"]["device"]["nozzle"]["exist"]
        if not exist or exist[-1] != e:
            exist.append(e)
    assert [hex(e) for e in exist] == ["0x1e0003", "0x1f0002", "0x1d0003"]
    assert {i["hnow"] for f in frames for i in f["print"]["device"]["extruder"]["info"]} == {0, 1}
    assert {f["print"]["device"]["holder"]["stat"] for f in frames} >= {0, 6, 8, 10}
    for f in frames:  # the codec keeps reading both extruders through the swap
        v = BambuStatusParser("H2C").parse({"print": f["print"]}).values
        assert [n["id"] for n in v["nozzles"]] == [0, 1]
