"""Real recordings from a Bambu Lab X2D, 2026-12-11 (tests/fixtures/bambu/real/x2d_01.02.00.00_*).

Read-only: recorded with scripts/capture_bambu.py over a VPN, with the printer bound to a Bambu account (not in
LAN Only Mode), idle after a finished print. Anonymised; the connection-data check in test_real_captures.py covers
these files too. Bambu Studio's files give the X2D the H2C's numbering (0 = right, the auxiliary; 1 = left, the main); not seen
at the printer (docs/compat-matrix.md).
"""
from __future__ import annotations

import json
from pathlib import Path

from app.adapters.bambu.codec import BambuStatusParser, command_echo
from app.domain.status import PrintState

REAL = Path(__file__).parent / "fixtures" / "bambu" / "real"


def _load(name: str):
    return json.loads((REAL / name).read_text(encoding="utf-8"))


def _print() -> dict:
    return _load("x2d_01.02.00.00_push_full.json")["print"]


def test_x2d_get_version_names_the_model_firmware_and_modules():
    modules = {m["name"]: m for m in _load("x2d_01.02.00.00_get_version.json")["info"]["module"]}
    assert modules["ota"]["product_name"] == "Bambu Lab X2D"
    assert modules["ota"]["sw_ver"] == "01.02.00.00"
    # Two AMS 2 Pro, an AMS HT, the filament switch and the buffer made for the X2
    assert [modules[k]["product_name"] for k in ("n3f/0", "n3f/1", "n3s/128")] == [
        "AMS 2 Pro (1)", "AMS 2 Pro (2)", "AMS HT (1)"]
    assert modules["fs"]["product_name"] == "Filament Track Switch"


def test_x2d_has_two_fixed_nozzles_and_no_rack():
    nozzle = _print()["device"]["nozzle"]
    assert sorted(n["id"] for n in nozzle["info"]) == [0, 1]
    assert nozzle["exist"] == 3  # bits 0 and 1 only: no rack places 16-21 as on the H2C
    assert _print()["device"].get("holder") is None
    # New flow-type codes: HH05 (High Flow) and HS05 (Standard)
    assert sorted(n["type"] for n in nozzle["info"]) == ["HH05", "HS05"]


def test_x2d_top_level_nozzle_is_extruder_0():
    p = _print()
    by_id = {n["id"]: n for n in p["device"]["nozzle"]["info"]}
    assert (p["nozzle_diameter"], p["nozzle_type"]) == ("0.4", by_id[0]["type"])


def test_x2d_ams_units_sit_behind_the_filament_switch():
    """Bits 8-11 of ``info`` are 0xE on every unit: the filament switch feeds both extruders, so no unit has a
    side of its own (unlike an H2C's AMS)."""
    units = _print()["ams"]["ams"]
    assert [u["id"] for u in units] == ["0", "1", "128"]
    assert {(int(u["info"], 16) >> 8) & 0xF for u in units} == {0xE}


def test_x2d_reports_both_external_spools():
    assert [s["id"] for s in _print()["vir_slot"]] == ["254", "255"]


def test_x2d_idle_status_is_read():
    v = BambuStatusParser("X2D").parse({"print": _print()}).values
    assert v["state"] == PrintState.FINISHED
    assert [(n["id"], n["diameter"]) for n in v["nozzles"]] == [(0, 0.4), (1, 0.4)]
    assert v["ams_units"] == 3
    assert v["lights"]["chamber"] is True
    # The chamber temperature is sent only in device.ctc
    assert "chamber_temper" not in _print() and _print()["device"]["ctc"]["info"]["temp"] == 24


def test_x2d_takes_the_light_command_while_bound_to_the_account():
    """The chamber light off and on again over LAN, with the printer bound to a Bambu account: echo
    ``success`` in about 0.1 s, and ``lights_report`` followed within about 2.5 s (2026-12-11)."""
    echoes = [command_echo(r["echo"]) for r in _load("x2d_01.02.00.00_echoes.json")]
    assert [(e["command"], e["result"]) for e in echoes] == [("ledctrl", "success")] * 2


def test_x2d_chamber_temperature_is_read_from_ctc():
    """The X2D sends the chamber temperature only in device.ctc.info.temp ((target << 16) | actual), as the H2S, H2C,
    P2S and X1C recordings do: it is read from there (X2D test, operator 2026-12-11)."""
    v = BambuStatusParser("X2D").parse({"print": _print()}).values
    assert v["chamber_temp"] == 24.0


def test_every_recording_with_a_chamber_reads_it_from_ctc():
    for name, model, want in (("h2s_01.03.00.00", "H2S", 29.0), ("h2c_01.01.05.00", "H2C", 50.0),
                              ("p2s_01.03.00.00", "P2S", 30.0), ("x1c_01.11.02.00", "X1C", 27.0)):
        p = _load(f"{name}_push_full.json")["print"]
        assert "chamber_temper" not in p
        assert BambuStatusParser(model).parse({"print": p}).values["chamber_temp"] == want, name
