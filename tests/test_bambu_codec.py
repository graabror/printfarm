"""Bambu messages: partial messages, unknown states, time units, errors and echo."""
from __future__ import annotations

from datetime import datetime, timezone

from app.adapters.bambu.codec import BambuStatusParser, pushall
from app.domain.status import PrinterSnapshot, PrintState
from tests.fakes.bambu import fixture

W = datetime(2026, 1, 1, tzinfo=timezone.utc)


def snapshot_after(*names):
    parser, snap = BambuStatusParser(), PrinterSnapshot("p")
    snap.start_session(0, W)
    for i, n in enumerate(names):
        d = parser.parse(fixture(n))
        if d is not None:
            snap.apply(d, i, W)
    return snap


def test_full_push_maps_fields_and_minutes_to_seconds():
    s = snapshot_after("p1s_push_full.json")
    assert s.get("state").value is PrintState.PRINTING
    assert s.get("raw_state").value == "RUNNING"
    assert s.get("progress_pct").value == 37.0
    assert s.get("remaining_s").value == 42 * 60  # mc_remaining_time i minutter (VERIFISER)
    assert s.get("job_name").value == "petg_testbrikke"
    assert s.get("nozzle_diameter").value == 0.4
    assert s.get("errors").value == ()


def test_partial_delta_keeps_untouched_fields():
    s = snapshot_after("p1s_push_full.json", "p1s_delta_progress.json", "p1s_delta_temps_only.json")
    assert s.get("progress_pct").value == 38.0
    assert s.get("remaining_s").value == 41 * 60
    assert s.get("state").value is PrintState.PRINTING
    assert s.get("job_name").value == "petg_testbrikke"


def test_delta_without_known_fields_leaves_unknowns_unknown():
    s = snapshot_after("p1s_delta_temps_only.json")
    for key in ("state", "progress_pct", "remaining_s", "job_name", "errors"):
        assert s.get(key).known is False, key


def test_hms_and_print_error_are_formatted_with_severity():
    s = snapshot_after("p1s_push_full.json", "p1s_delta_hms.json")
    errs = list(s.get("errors").value)
    assert errs[0].code == "PRINT_ERROR_0300_400C" and errs[0].severity == "error"
    assert errs[1].code == "HMS_0300_0100_0002_0002" and errs[1].severity == "warning"
    assert errs[2].code.startswith("HMS_0700_") and errs[2].severity == "info"
    assert s.get("state").value is PrintState.PAUSED


def test_print_error_zero_clears_but_keeps_hms():
    parser = BambuStatusParser()
    parser.parse(fixture("p1s_delta_hms.json"))
    d = parser.parse({"print": {"command": "push_status", "print_error": 0}})
    codes = [e.code for e in d.values["errors"]]
    assert all(c.startswith("HMS_") for c in codes) and len(codes) == 2


def test_unknown_state_keeps_raw_text():
    s = snapshot_after("p1s_unknown_state.json")
    assert s.get("state").value is PrintState.UNKNOWN
    assert s.get("raw_state").value == "CALIBRATING_NEW_MODE"


def test_command_echo_is_not_status():
    assert BambuStatusParser().parse(fixture("p1s_ack_project_file.json")) is None


def test_firmware_from_get_version():
    d = BambuStatusParser().parse(fixture("p1s_get_version.json"))
    assert d.values == {"firmware": "01.08.01.00"}


def test_invalid_values_are_ignored_not_crashing():
    d = BambuStatusParser().parse(fixture("p1s_invalid_values.json"))
    assert d.values == {}


def test_garbage_is_ignored():
    p = BambuStatusParser()
    for msg in (None, [], "x", {"print": "x"}, {"info": {"command": "get_version", "module": "x"}}):
        assert p.parse(msg) is None


def test_pushall_payload_shape():
    assert pushall(3) == {"pushing": {"sequence_id": "3", "command": "pushall", "version": 1, "push_target": 1}}


# --- milestone A: temperatures and feeders (structure verified against a real P1S 2026-11-23) -------------
AMS_MSG = {"print": {"command": "push_status",
    "nozzle_temper": 250.5, "nozzle_target_temper": 255, "bed_temper": 70.0, "bed_target_temper": 70, "chamber_temper": 5,
    "ams": {"tray_now": "1", "ams": [{"id": "0", "tray": [
        {"id": "0", "tray_type": "PETG", "tray_color": "000000FF"},
        {"id": "1", "tray_type": "PETG", "tray_color": "1F6FEBFF"},
        {"id": "2"}]}]},
    "vt_tray": {"id": "254", "tray_type": "PETG", "tray_color": "808080FF"}}}


def test_temperatures_and_active_ams_tray():
    p = BambuStatusParser("P1S")
    d = p.parse(AMS_MSG).values
    assert (d["nozzle_temp"], d["nozzle_target"], d["bed_temp"], d["bed_target"]) == (250.5, 255.0, 70.0, 70.0)
    assert d["filament"] == {"source": "ams:1", "type": "PETG", "color": "#1f6feb"}
    assert {t["source"] for t in d["trays"]} == {"ams:0", "ams:1", "ams:2", "external"}  # the empty slot 2 too (2026-12-11)


def test_p1s_chamber_value_is_ignored_but_x1c_keeps_it():
    assert "chamber_temp" not in BambuStatusParser("P1S").parse(AMS_MSG).values
    assert BambuStatusParser("X1C").parse(AMS_MSG).values["chamber_temp"] == 5.0


def test_external_spool_and_no_active_tray():
    p = BambuStatusParser("P1S")
    p.parse(AMS_MSG)
    ext = p.parse({"print": {"ams": {"tray_now": "254"}}}).values
    assert ext["filament"] == {"source": "external", "type": "PETG", "color": "#808080"}
    none = p.parse({"print": {"ams": {"tray_now": "255"}}}).values
    assert none["filament"] is None


def test_partial_tray_update_merges():
    p = BambuStatusParser("P1S")
    p.parse(AMS_MSG)
    d = p.parse({"print": {"ams": {"ams": [{"id": "0", "tray": [{"id": "1", "tray_color": "FF0000FF"}]}]}}}).values
    t = {x["source"]: x for x in d["trays"]}
    assert t["ams:1"] == {"source": "ams:1", "type": "PETG", "color": "#ff0000"}  # type beholdt
    assert t["ams:0"]["color"] == "#000000"


class _Fields(dict):
    """The fields a parser gave, the rest not known (as the manager hands them to the tile)."""
    def __missing__(self, key):
        return {"known": False, "value": None}


def test_an_empty_ams_slot_is_kept_and_the_tile_draws_it_empty():
    # Quality review 2026-12-11: an empty slot was dropped, so a four-slot AMS showed three spools.
    from app.i18n import Translator
    from app.web.tiles import tile
    p = BambuStatusParser("H2S")
    d = p.parse({"print": {"ams": {"tray_now": "0", "ams": [{"id": "0", "tray": [
        {"id": "0", "tray_type": "PLA", "tray_color": "FFFFFFFF"},
        {"id": "1", "tray_type": "", "tray_color": "00000000"},  # H2S without a spool
        {"id": "2", "tray_type": "PETG", "tray_color": "1F6FEBFF"},
        {"id": "3"}]}]}}}).values  # P1S without a spool: the id alone
    t = {x["source"]: x for x in d["trays"]}
    assert sorted(t) == ["ams:0", "ams:1", "ams:2", "ams:3"]
    assert t["ams:1"] == {"source": "ams:1", "type": None, "color": None} and t["ams:3"]["type"] is None
    # A spool taken out later leaves an empty slot, not a gap
    d = p.parse({"print": {"ams": {"ams": [{"id": "0", "tray": [{"id": "2", "tray_type": "", "tray_color": "00000000"}]}]}}}).values
    assert [x["source"] for x in d["trays"]] == ["ams:0", "ams:1", "ams:2", "ams:3"]
    view = {"id": "p", "name": "P", "vendor": "bambu", "model": "H2S", "simulated": False, "connection": "CONNECTED",
            "freshness": "FRESH", "last_contact_age_s": 1,
            "fields": _Fields({k: {"known": True, "value": v} for k, v in {**d, "state": PrintState.IDLE}.items()})}
    spools = [x for x in tile(view, Translator(), "en")["trays"] if x["unit"] is not None]
    assert [(x["slot"], x["empty"]) for x in spools] == [(1, False), (2, True), (3, True), (4, True)]
    # The external spool still only when something is on it
    d = p.parse({"print": {"vt_tray": {"id": "254", "tray_type": "", "tray_color": "00000000"}}}).values
    assert "external" not in {x["source"] for x in d["trays"]}


def test_bad_temperature_values_are_ignored():
    d = BambuStatusParser("P1S").parse({"print": {"nozzle_temper": "varm", "bed_temper": None, "bed_target_temper": 1e9}}).values
    assert not any(k in d for k in ("nozzle_temp", "bed_temp", "bed_target"))
