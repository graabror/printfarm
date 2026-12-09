"""#29/#30/#31 (operator 2026-12-09): one short line on every card size with the nozzle diameter and the loaded
material, and the Status filter by material and nozzle (docs/features/tiles-and-control.md). Simulated only.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from app.adapters.bambu.codec import BambuStatusParser

from app.i18n import Translator
from app.web.tiles import tile as build_tile

ROOT = Path(__file__).resolve().parents[1]
WALL_JS = (ROOT / "app" / "web" / "static" / "js" / "wall.js").read_text(encoding="utf-8")
INDEX = (ROOT / "app" / "web" / "templates" / "index.html").read_text(encoding="utf-8")
CSS = (ROOT / "app" / "web" / "static" / "css" / "app.css").read_text(encoding="utf-8")

FIELDS = ("state", "raw_state", "progress_pct", "remaining_s", "job_name", "errors", "firmware", "nozzle_diameter",
          "wifi_dbm", "layer", "layer_total", "stage", "nozzle_temp", "nozzle_target", "bed_temp", "bed_target",
          "chamber_temp", "filament", "trays", "nozzles", "fans", "lights", "speed_level", "speed_pct", "tray_k",
          "ams_units")


def _tile(fields, lang="en"):
    v = {"id": "p1", "name": "P1", "vendor": "bambu", "model": "P1S", "simulated": True, "connection": "CONNECTED",
         "freshness": "FRESH", "last_contact_age_s": 1, "fields": {}}
    for k in FIELDS:
        v["fields"][k] = {"known": k in fields, "value": fields.get(k)}
    return build_tile(v, Translator(), lang)


AMS = ({"source": "ams:0", "type": "PLA", "color": "#e5e5e5"}, {"source": "ams:1", "type": "PETG-CF", "color": "#d9822b"},
       {"source": "ams:2", "type": None, "color": None})


def test_one_feeder_gives_nozzle_material_and_colour():
    t = _tile({"state": "IDLE", "nozzle_diameter": 0.4,
               "filament": {"source": "external", "type": "PETG", "color": "#1f6feb"}})
    k = t["kit"]
    assert (k["nozzle"], k["nozzles"], k["material"], k["color"], k["feeder"], k["ams"]) == \
        ("0.4", ["0.4"], "PETG", "#1f6feb", "External spool", None)
    assert t["materials"] == ["PETG"]


def test_an_ams_shows_the_tray_in_use_and_offers_every_loaded_material():
    t = _tile({"state": "PRINTING", "nozzle_diameter": 0.6, "ams_units": 1, "trays": AMS,
               "filament": {"source": "ams:1", "type": "PETG-CF", "color": "#d9822b"}})
    assert t["kit"]["material"] == "PETG-CF" and t["kit"]["nozzle"] == "0.6" and t["kit"]["ams"] is None
    assert t["kit"]["feeder"] == "AMS 1, slot 2"
    assert t["materials"] == ["PETG-CF", "PLA"]  # an empty tray is not a material
    # M1: the card can name the tray that matches a material filter, in full (L/XL) and short (S/M)
    assert t["kit"]["trays"][0] == {"m": "PLA", "c": "#e5e5e5", "f": "AMS 1, slot 1", "s": "AMS", "ams": True,
                                    "active": False}
    assert [x["active"] for x in t["kit"]["trays"]] == [False, True]


def test_an_ams_without_a_tray_in_use_says_ams_and_on_l_and_xl_what_it_holds():
    t = _tile({"state": "IDLE", "nozzle_diameter": 0.4, "ams_units": 1, "trays": AMS, "filament": None})
    assert t["kit"]["material"] is None and t["kit"]["ams"] == "AMS" and t["kit"]["color"] is None
    assert t["kit"]["ams_list"] == "AMS: PLA, PETG-CF"
    t = _tile({"state": "IDLE", "ams_units": 2, "trays": AMS, "filament": None})
    assert t["kit"]["ams"] == "2 AMS" and t["kit"]["ams_list"] == "2 AMS: PLA, PETG-CF" and t["kit"]["nozzle"] is None


def test_a_bambu_without_ams_shows_its_one_loaded_spool_when_none_is_in_use():
    """L1: tray_now 255 when idle gives no filament in use, but the external spool is still reported."""
    spool = ({"source": "external", "type": "PLA", "color": "#ffffff"},)
    t = _tile({"state": "IDLE", "nozzle_diameter": 0.4, "ams_units": 0, "trays": spool, "filament": None})
    assert (t["kit"]["material"], t["kit"]["color"], t["kit"]["feeder"]) == ("PLA", "#ffffff", "External spool")
    # Not with an AMS (then it says AMS), and not with two loaded trays (which one is unknown)
    assert _tile({"state": "IDLE", "ams_units": 1, "trays": spool, "filament": None})["kit"]["material"] is None
    two = spool + ({"source": "external:1", "type": "PETG", "color": None},)
    assert _tile({"state": "IDLE", "trays": two, "filament": None})["kit"]["material"] is None


def test_two_nozzles_of_different_sizes_show_both_and_the_filter_takes_either():
    """L2: H2D/H2C. The size per nozzle comes from device.nozzle in the codec."""
    nz = ({"id": 0, "temp": 25.0, "target": 0.0, "active": True, "diameter": 0.4},
          {"id": 1, "temp": 25.0, "target": 0.0, "active": False, "diameter": 0.6})
    t = _tile({"state": "IDLE", "nozzle_diameter": 0.4, "nozzles": nz})
    assert t["kit"]["nozzle"] == "0.4/0.6" and t["kit"]["nozzles"] == ["0.4", "0.6"]
    same = tuple(dict(n, diameter=0.4) for n in nz)
    assert _tile({"state": "IDLE", "nozzle_diameter": 0.4, "nozzles": same})["kit"]["nozzle"] == "0.4"


def test_the_codec_reads_the_size_of_the_nozzle_each_extruder_holds():
    msg = json.loads((ROOT / "tests" / "fixtures" / "bambu" / "real" / "h2c_01.01.05.00_push_full.json").read_text())
    p = BambuStatusParser("H2C")
    v = p.parse(msg if "print" in msg else {"print": msg}).values
    assert [n.get("diameter") for n in v["nozzles"]] == [0.8, 0.8]  # the recording: two 0.8 nozzles held
    dev = copy.deepcopy((msg.get("print") or msg)["device"])
    dev["nozzle"]["info"][1]["diameter"] = 0.6  # the right extruder holds nozzle id 1
    v = p.parse({"print": {"device": dev}}).values
    assert [n.get("diameter") for n in v["nozzles"]] == [0.8, 0.6]


def test_material_names_are_folded_by_case():
    trays = ({"source": "ams:0", "type": "PLA", "color": None}, {"source": "ams:1", "type": "pla ", "color": None},
             {"source": "ams:2", "type": "PETG", "color": None})
    t = _tile({"state": "IDLE", "ams_units": 1, "trays": trays, "filament": None})
    assert t["materials"] == ["PETG", "PLA"] and t["kit"]["ams_list"] == "AMS: PLA, PETG"
    assert "var key = m.toLowerCase();" in WALL_JS  # one option across printers, as most of them spell it


def test_unknown_parts_are_left_out_never_a_question_mark():
    t = _tile({"state": "IDLE"})
    k = t["kit"]
    assert (k["nozzle"], k["nozzles"], k["material"], k["color"], k["ams"], k["trays"]) == (None, [], None, None, None, [])
    assert t["materials"] == []
    t = _tile({"state": "IDLE", "nozzle_diameter": None, "filament": {"source": "single", "type": "", "color": "#000"}})
    assert t["kit"]["nozzle"] is None and t["kit"]["material"] is None and t["kit"]["color"] is None
    assert "?" not in str(t["kit"])


def test_the_card_says_why_it_matches_a_material_filter():
    # M1: S/M put the matching tray in place of the material, L/XL after it; compared case folded
    assert 'return x.m.toLowerCase() === matFilter;' in WALL_JS
    assert 't("tile.kit.match_short", { material: hit.m, where: hit.s })' in WALL_JS
    assert 't("tile.kit.match", { material: hit.m, feeder: hit.f })' in WALL_JS
    assert 'body[data-size="L"] .tile .kit .kit-s, body[data-size="XL"] .tile .kit .kit-s { display: none; }' in CSS
    # N4: nothing matches → the filters that are on, and a button that clears them
    assert 't("wall.no_match_which", { filters: on.join(", ") })' in WALL_JS
    assert 'if (e.target.closest("[data-clear-all]")) { clearFilters(true); return; }' in WALL_JS


def test_the_line_is_drawn_on_every_size_with_dec_and_without_doubling_on_l_and_xl():
    # Under the model in the name block, which every size shows (S shows the name only, the line under it)
    assert "esc(p.model) + \"</span>\" + kitLine(p)" in WALL_JS
    assert ".tile .name .kit { display: flex;" in CSS
    assert "window.pfDec(k.nozzle)" in WALL_JS  # the decimal comma in Norwegian and Ukrainian
    # The filament and nozzle rows of the L/XL list only when the line has none of them
    assert '(k.material || k.ams ? "" : "<dt>" + esc(t("tile.filament"))' in WALL_JS
    assert '(k.nozzle ? "" : \'<dt class="xl">\' + esc(t("tile.nozzle_size"))' in WALL_JS
    # A long material name is cut with an ellipsis, the whole line is in the title and in the card's label
    assert ".tile .kit-mt { flex: 0 1 auto; min-width: 2em; max-width: 12em; overflow: hidden; text-overflow: ellipsis; }" in CSS
    assert "parts.push(kitText(p));" in WALL_JS


def test_the_status_filter_has_material_and_nozzle_behind_the_same_button():
    assert 'id="matSel"' in INDEX and 'id="nozSel"' in INDEX
    assert INDEX.index('id="matSel"') < INDEX.index('id="filterClear"')  # inside the filter menu
    assert "(matFilter ? 1 : 0) + (nozFilter ? 1 : 0)" in WALL_JS  # counted on the button
    assert "(p.materials || []).some(function (m) { return m.toLowerCase() === matFilter; })" in WALL_JS
    assert "((p.kit || {}).nozzles || []).indexOf(nozFilter) < 0" in WALL_JS
    assert 'matFilter = ""; nozFilter = ""' in WALL_JS  # "Clear filters" clears them too
    assert '$filterPop.addEventListener("toggle"' in WALL_JS  # built again from what the printers report now


def test_the_nozzle_filter_says_that_jobs_check_the_main_nozzle_only():
    """Review 2026-12-09: the filter matches either nozzle; the send checks are unchanged (main nozzle only)."""
    assert 'aria-describedby="nozHelp"' in INDEX and "t('wall.nozzle_two_help')" in INDEX
    assert 'document.getElementById("nozHelp").hidden = !twoNoz;' in WALL_JS
