"""The Status tiles after the operator's 2026-12-09 decisions (1.0.15): one order on every size (name and model,
state, detail, nozzle and filament on the bottom line), the error itself on the tile, "Details" on an error tile,
the camera beside the main button, and the L and XL content (plate picture, temperatures, spools, connection)."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.i18n import Translator
from app.web.tiles import tile as build_tile
from tests.conftest import login
from tests.test_cards_k7_k12 import _view
from tests.test_web import build

WEB = Path(__file__).resolve().parents[1] / "app" / "web"
WALL = (WEB / "static" / "js" / "wall.js").read_text(encoding="utf-8")
CSS = (WEB / "static" / "css" / "app.css").read_text(encoding="utf-8")
EN = json.loads((WEB / "i18n" / "en.json").read_text(encoding="utf-8"))


def test_trays_carry_unit_and_slot_for_the_spools():
    v = _view({"state": "PRINTING", "filament": {"source": "ams:5", "type": "PETG", "color": "#ffffff"},
               "trays": ({"source": "ams:0", "type": "PLA", "color": "#000000"},
                         {"source": "ams:5", "type": "PETG", "color": "#ffffff"},
                         {"source": "ams:6", "type": "", "color": None},
                         {"source": "external", "type": "ASA", "color": "#ff0000"})})
    t = build_tile(v, Translator(), "en")
    got = [(x["unit"], x["slot"], x["active"], x["empty"]) for x in t["trays"]]
    assert got == [(0, 1, False, False), (1, 2, True, False), (1, 3, False, True), (None, None, False, False)]


def test_temps_carry_the_value_now_for_the_tile():
    v = _view({"state": "PRINTING", "nozzle_temp": 214.6, "nozzle_target": 220, "bed_temp": 60, "bed_target": 60})
    t = build_tile(v, Translator(), "en")
    assert [x["now"] for x in t["temps"]] == ["215 °C", "60 °C"]
    assert t["temps"][0]["value"] == "215 °C → 220 °C"  # the target stays in the title and in the panel
    v = _view({"state": "IDLE"})
    assert [x["now"] for x in build_tile(v, Translator(), "en")["temps"]] == ["unknown", "unknown"]


def test_tiles_carry_the_last_jobs_picture(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        tiles = c.get("/api/wall").json()["tiles"]
    assert tiles and all("last_thumb" in t for t in tiles)


def test_one_order_on_every_size():
    body = WALL.split("  function tileHTML(p) {", 1)[1].split("\n  }\n", 1)[0]
    assert "head + state + body" in body  # name and model, state, detail
    assert '<div class="t-bar"><div class="t-foot">' in body  # the bottom line, then the camera and the button
    assert "'<div class=\"t-acts\">' + cam + act" in body
    assert 'size === "S" ? modelLabel(p) : modelVisual(p, 34, "t-img")' in body
    assert 'size === "XL"' in body and "tempChart(p)" in body and "metaLine(p)" in body


def test_the_error_is_on_the_tile_and_the_button_says_details():
    assert EN["tile.err_line"] == "{state}: {text}" and EN["tile.err_code"] == "error {code}"
    err = WALL.split("  function errBlock(p) {", 1)[1].split("\n  }\n", 1)[0]
    assert 'errShort(e)' in err and 'title="\' + esc(full)' in err
    assert 'function errCode(c) { return String(c || "").replace(/_/g, "-"); }' in WALL
    assert 'show_cause: t("detail.details")' in WALL and 'if (a === "show_cause") openDrawer(id);' in WALL
    assert "-webkit-line-clamp: 3; line-clamp: 3;" in CSS
    assert 'body[data-size="S"] .tile .err { -webkit-line-clamp: 2; line-clamp: 2; }' in CSS


def test_paused_by_a_person_keeps_the_progress_and_says_paused_in_place_of_the_end_time():
    rows = WALL.split("  function progressRows(p) {", 1)[1].split("\n  }\n", 1)[0]
    assert 'if (p.cls === "pause") nums.push(\'<span class="eta paused">\' + esc(t("cls.pause"))' in rows
    assert EN["tile.layer"] == "layer {n}"


def test_camera_is_beside_the_button_and_not_on_s_full_screen_or_while_selecting():
    # Full screen draws tiles of its own without it (fsTile, tests/test_full_screen.py)
    assert 'function hasCam(p) { return camTiles && !selecting && p.camera && p.cls !== "off" && p.cls !== "access" && size !== "S"; }' in WALL
    assert ".tile-cam { display: inline-flex;" in CSS and "top: 6px; right: 6px" not in CSS.split(".tile-cam {", 1)[1].split("}", 1)[0]


def test_spools_and_connection_line_on_l_and_xl():
    assert EN["tile.spool.external"] == "External spool" and EN["tile.spool.more_ams"] == "+{n} AMS"
    sp = WALL.split("  function spools(p) {", 1)[1].split("\n  }\n", 1)[0]
    assert ".slice(0, 4)" in sp and 't("tile.spool.more_ams", { n: more })' in sp
    meta = WALL.split("  function metaLine(p) {", 1)[1].split("\n  }\n", 1)[0]
    assert "by.maint && p.cls !== \"maint\"" in meta and "by.hours" in meta and "wifi" not in meta
    assert "tbadges" not in CSS and "badgeRow" not in WALL


def _block(css: str, head: str) -> str:
    return css.split(head, 1)[1].split("\n}\n", 1)[0]


def test_the_name_is_one_line_with_an_ellipsis_and_its_title():
    """Phone review 2026-12-09: the name broke in the middle ("P1S_2-" / "01") and ran under the image."""
    assert ".tile .name .n { min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }" in CSS
    assert ".tile .nm1 .dot, .tile .nm1 .warnmark { flex: none; }" in CSS  # the dot stays inside the tile
    assert '<span class="n" title="\' + esc(p.name) + \'">' in WALL


def test_a_narrow_tile_keeps_everything_inside_it():
    """Phone review 2026-12-09 (two tiles per row, about 160 px): the bottom line above the buttons, the buttons inside
    the tile, and L/XL with a small picture, the temperatures as a list and the spools two by two."""
    assert ".tile-wrap { container-type: inline-size; }" in CSS
    narrow = _block(CSS, "@container (max-width: 220px) {")
    for needle in (".t-bar { flex-wrap: wrap;", ".t-foot { flex: 1 0 100%; }", ".t-acts .card-act { min-width: 0;",
                   ".t-thumb[data-px] { width: 32px; height: 32px; }", ".tile .ttemps { grid-template-columns: minmax(0, 1fr);",
                   ".tile .spools, .tile .spools.one { grid-template-columns: repeat(2, minmax(0, 1fr)); }",
                   ".tile-wrap.has-btns:has(.card-stop) > .tile"):
        assert needle in narrow, needle
    assert "@container (max-width: 420px) { .t-cols { grid-template-columns: minmax(0, 1fr); } }" in CSS


def test_s_is_only_as_tall_as_its_lines():
    """Phone review 2026-12-09: S kept the old height, with a gap above the bottom line."""
    assert 'body[data-size="S"] .tile { padding: 0.55em 0.7em calc(0.5em + 1.15em); gap: 0.3em; }' in CSS


def test_wifi_is_a_symbol_with_its_strength_and_struck_through_without_a_connection():
    """Operator 2026-12-09: the Wi-Fi symbol with one, two or three arcs in place of "Wi-Fi strong", and the same
    symbol struck through when the printer has no connection. The words stay in its title."""
    tr = Translator()
    levels = []
    for dbm in (-50, -65, -80):
        t = build_tile(_view({"state": "IDLE", "wifi_dbm": dbm}), tr, "en")
        levels.append([b for b in t["badges"] if b["kind"] == "wifi"][0]["level"])
    assert levels == [3, 2, 1]
    t = build_tile(_view({"state": "IDLE"}), tr, "en")
    assert [b for b in t["badges"] if b["kind"] == "wifi"][0]["level"] == 0
    mark = WALL.split("  function wifiMark(p) {", 1)[1].split("\n  }\n", 1)[0]
    assert "wifiIcon(w ? w.level || 0 : 0, off)" in mark and 'role="img" aria-label="' in mark
    icon = WALL.split("  function wifiIcon(level, off) {", 1)[1].split("\n  }\n", 1)[0]
    assert '(!off && i < level ? "on" : "dim")' in icon and '<path class="cut" d="M4 4l16 16"/>' in icon
    assert 'stroke="currentColor" stroke-width="1.8"' in icon and 'aria-hidden="true"' in icon
    assert ".m-wifi.m-off .cut { stroke: var(--error);" in CSS and ".m-wifi .wifi-ico .dim { opacity: 0.25; }" in CSS


def test_wifi_sits_first_on_the_bottom_line_of_every_size():
    """Operator 2026-12-09: corner B, bottom left, on S, M, L, XL and in full screen."""
    assert 'var foot = wifiMark(p) + (err ? "" : footWarn(p));' in WALL
    assert 'body[data-wall] .t-foot { display: none' not in CSS


def test_review_l1_meta_line_has_maintenance_and_an_old_contact_only_when_they_apply():
    meta = WALL.split("  function metaLine(p) {", 1)[1].split("\n  }\n", 1)[0]
    assert 'p.cls !== "off" && p.cls !== "access" && !p.stale && p.age_s > 120' in meta
    assert 'data-age="' in meta and 't("tile.contact")' in meta
    assert "errors" not in meta  # the codes stay in the panel
    # The firmware is on XL's footer only (operator 2026-12-10), so L's muted line does not have it
    assert 'if (size === "XL" && p.d.firmware' in meta


def test_review_l2_a_warning_on_a_tile_that_goes_on_is_short_yellow_text():
    warn = WALL.split("  function warnLine(p) {", 1)[1].split("\n  }\n", 1)[0]
    assert 'p.cls === "off" || p.cls === "access"' in warn and '<div class="warn-line" title="' in warn
    assert 'var warn = err ? "" : warnLine(p);' in WALL and "detail += warn;" in WALL
    assert "if (!own.length) return \"\";" in warn  # a mark alone stands beside the Wi-Fi symbol (footWarn)
    assert ".tile .warn-line { font-size: 0.75em; color: var(--pause);" in CSS
    assert "-webkit-line-clamp: 2; line-clamp: 2; }" in CSS.split(".tile .warn-line", 1)[1].split("}", 1)[0] + "}"


def test_review_l3_the_bottom_line_titles_answer_the_pointer_and_a_click_opens_the_panel():
    assert ".t-foot [title] { pointer-events: auto; }" in CSS
    assert 'if (!tile && e.target.closest(".t-foot")) tile = e.target.closest(".tile-wrap").querySelector(".tile");' in WALL


def test_review_l4_a_missing_plate_picture_is_taken_away():
    hook = WALL.split('$racks.addEventListener("error", function (e) {', 1)[1].split("}, true);", 1)[0]
    assert 'classList.contains("t-thumb")' in hook and 'row.classList.add("no-thumb");' in hook and "box.remove();" in hook
    assert " onerror=" not in WALL  # CSP: no inline handlers


def test_review_n4_the_xl_graph_is_fetched_after_drawing_not_while_making_html():
    chart = WALL.split("  function tempChart(p) {", 1)[1].split("\n  }\n", 1)[0]
    assert "setTimeout" not in chart and "fetchTemps" not in chart
    assert "chartFetch([$racks]);" in WALL and "equalizeSome(changed); chartFetch(changed);" in WALL


def test_review_n1_n2_the_last_jobs_picture_is_looked_up_once():
    src = (WEB / "app.py").read_text(encoding="utf-8")
    body = src.split("    def tile_for(view", 1)[1].split('        t["camera"]', 1)[0]
    assert body.count("job_name_of(view)") == 1
    assert 'if thumb and now_job == lp["job"]:' in body and body.count("jobs.thumbnail_url_for(") == 2


def test_no_plate_picture_gives_no_box_and_the_text_takes_the_width():
    """Operator 2026-12-09, option A: no placeholder box on L and XL."""
    img = WALL.split("  function plateImg(p, px) {", 1)[1].split("\n  }\n", 1)[0]
    assert img.rstrip().endswith(': "";') and "CUBE" not in img and "ph" not in img.split("return", 1)[1]
    assert "'<div class=\"t-job' + (pic ? \"\" : \" no-thumb\") + '\">'" in WALL
    assert ".t-job.no-thumb { grid-template-columns: minmax(0, 1fr); }" in CSS


def test_unknown_filament_says_so_on_the_spools_line():
    assert EN["tile.spool.unknown"] == "Filament unknown"
    sp = WALL.split("  function spools(p) {", 1)[1].split("\n  }\n", 1)[0]
    assert 'if (m === "–" && !ext) return \'<ul class="spools one unknown"><li class="spool-note">\' + esc(t("tile.spool.unknown"))' in sp


def test_maintenance_is_said_once_while_a_print_runs():
    meta = WALL.split("  function metaLine(p) {", 1)[1].split("\n  }\n", 1)[0]
    assert 'by.maint && p.cls !== "maint" && !printing(p)' in meta
    assert '(p.maintenance && p.cls !== "maint" ? \'<div class="queue">\' + esc(t("tile.maint_after"))' in WALL


def test_l_and_xl_name_the_material_under_the_name_beside_the_spool_list():
    """B3 (operator 2026-12-10) left the material out of L's and XL's bottom line; on 2026-12-11 the operator moved the
    kit under the name on every size and asked for the material and its dot there on L and XL too, with the spool
    list (AMS) kept as its own field."""
    js = WALL
    # Operator 2026-12-11: the kit stands under the name on every size, so L and XL name the material there too
    assert "var kit = kitLine(p);" in js and "kitLine(p, " not in js
    k = js[js.index("function kitLine(p)"):js.index("function tileHTML(p)")]
    assert "kit-noz" in k and "hit" in k
    assert "title=\"' + esc(kitText(p))" in k  # the whole kit is still in the title
