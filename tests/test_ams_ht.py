"""AMS HT (X2D test, operator 2026-12-11): a unit with id 128-135 and one slot is ``ams:512``-``ams:540``, can be
chosen as a feeder, is named "AMS HT 1" and reaches the start command as Bambu Studio counts it, on every Bambu
model (app/domain/feeders.py)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.adapters.bambu.codec import BambuStatusParser, feeder_mapping
from app.domain import feeders
from app.domain.jobs import feeder_msg, startable_feeder
from app.domain.slots import SlotRow, ams_mapping, ams_mapping2
from app.printer_import import feeder_text, feeder_value as parse_feeder
from app.printers import FEEDER_RE, feeder_choices

REAL = Path(__file__).parent / "fixtures" / "bambu" / "real"


def _x2d() -> dict:
    return json.loads((REAL / "x2d_01.02.00.00_push_full.json").read_text(encoding="utf-8"))


def test_the_x2d_recordings_ams_ht_is_read_as_its_own_slot():
    v = BambuStatusParser("X2D").parse(_x2d()).values
    by = {t["source"]: t for t in v["trays"]}
    assert "ams:512" in by and by["ams:512"]["type"] == "ASA"
    assert sorted(s for s in by if s.startswith("ams:")) == sorted([f"ams:{n}" for n in range(8)] + ["ams:512"])


@pytest.mark.parametrize("model", ["P1S", "X1C", "P2S", "H2S", "H2C", "X2D"])
def test_an_ams_ht_is_read_on_every_bambu_model(model):
    msg = {"print": {"ams": {"ams": [{"id": "129", "tray": [{"id": "0", "tray_type": "PA", "tray_color": "000000FF"}]},
                                     {"id": "200", "tray": [{"id": "0", "tray_type": "PLA"}]}],
                             "tray_now": "129"}}}
    v = BambuStatusParser(model).parse(msg).values
    srcs = {t["source"] for t in v["trays"]}
    assert "ams:516" in srcs and not any(s == "ams:800" for s in srcs)  # an unknown unit id is left out
    assert v["filament"]["source"] == "ams:516"  # tray_now counts an AMS HT by its unit id


def test_the_keys_and_the_printers_own_numbers():
    assert feeders.source(0, 3) == "ams:3" and feeders.source(3, 3) == "ams:15"
    assert feeders.source(128, 0) == "ams:512" and feeders.source(135, 0) == "ams:540"
    assert feeders.source(128, 1) is None and feeders.source(4, 0) is None and feeders.source(136, 0) is None
    assert feeders.unit_slot("ams:512") == (128, 0) and feeders.unit_slot("ams:513") is None
    assert feeders.tray_id("ams:7") == 7 and feeders.tray_id("ams:512") == 128
    assert feeders.from_tray_id(128) == "ams:512" and feeders.from_tray_id(254) is None


def test_an_ams_ht_can_be_chosen_named_and_imported():
    assert FEEDER_RE.match("ams:512") and FEEDER_RE.match("ams:540") and not FEEDER_RE.match("ams:513")
    assert ("ams:512", "AMS HT 1") in feeder_choices("bambu")
    assert startable_feeder("ams:516")
    assert feeder_msg("ams:512").key == "feeder.ams_ht" and feeder_msg("ams:512").params == {"n": 1}
    assert feeder_text("ams:516", lambda k, **p: k) == "AMS HT 2"
    assert parse_feeder("AMS HT 2") == "ams:516" and parse_feeder("AMS 1-2") == "ams:1"


def _row(n, src):
    return SlotRow(filament=n, type="PLA", color=None, source=src, tray_type="PLA", tray_color=None,
                   used_g=None, match="exact", by="auto", side=None)


def test_the_start_command_gets_the_ams_ht():
    rows = [_row(1, "ams:2"), _row(2, "ams:512")]
    assert ams_mapping(rows, "H2C") == (True, [2, 128])
    assert ams_mapping2(rows, "H2C") == [{"ams_id": 0, "slot_id": 2}, {"ams_id": 128, "slot_id": 0}]
    assert feeder_mapping("ams:512", "H2C") == {"use_ams": True, "ams_mapping": [128],
                                                "ams_mapping2": [{"ams_id": 128, "slot_id": 0}]}
    assert feeder_mapping("ams:512", "P1S") == {"use_ams": True, "ams_mapping": [128]}
