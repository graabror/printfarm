"""XL, option A "L in two columns" (operator 2026-12-10): L's stripe, chip and calm content, the temperature line as
the graph's legend, no graph box before data, every AMS on a row, speed, light, fans and firmware, the job's time
line, and "Cancel print…" in a neutral frame."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.domain.status import Connection, StatusDelta
from tests.conftest import login
from app.domain.eventlog import EventLog
from tests.conftest import make_manager
from tests.test_eventlog import _log
from tests.test_web import build

WEB = Path(__file__).resolve().parents[1] / "app" / "web"
WALL = (WEB / "static" / "js" / "wall.js").read_text(encoding="utf-8")
CSS = (WEB / "static" / "css" / "app.css").read_text(encoding="utf-8")
EN = json.loads((WEB / "i18n" / "en.json").read_text(encoding="utf-8"))


def test_the_app_knows_when_a_print_it_saw_begin_started(clock, services):
    m, p, ev = _log(clock, services)
    ev.observe()
    assert ev.started("p1s") is None  # idle
    p.update(StatusDelta(state="PRINTING", job_name="benchy.gcode"))
    ev.observe()
    begun = ev.started("p1s")
    assert begun is not None
    p.update(StatusDelta(state="PAUSED"))
    ev.observe()
    p.update(StatusDelta(state="PRINTING"))
    ev.observe()
    assert ev.started("p1s") == begun  # paused and back is the same print
    p.update(StatusDelta(state="FINISHED"))
    ev.observe()
    assert ev.started("p1s") is None


def test_a_print_running_when_the_app_starts_has_no_start_time(clock, services):
    m, p, ev = _log(clock, services)
    p.update(StatusDelta(state="PRINTING", job_name="benchy.gcode"))
    ev.observe()  # the first reading is the baseline: the app did not see it begin
    assert ev.started("p1s") is None


def test_tiles_carry_the_start_time(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        tiles = c.get("/api/wall").json()["tiles"]
    assert tiles and all("started_ts" in t for t in tiles)


def test_xl_has_the_chip_and_l_s_calm_content():
    assert 'var chip = ["M", "L", "XL"].indexOf(size) < 0 ? "" :' in WALL
    assert 'body:is([data-size="L"], [data-size="XL"]) #racks .rack { background: var(--rack-bg); border-color: transparent; }' in CSS
    assert 'body:is([data-size="L"], [data-size="XL"]) #racks .tile .ttemp { display: flex;' in CSS


def test_the_temperature_line_is_the_graph_s_legend_and_the_graph_waits_without_a_box():
    assert "var temps = p.temps || [], bed = temps.length - 1, lead = 0, leg = size === \"XL\" && chartHas(p.id);" in WALL
    assert 'body[data-size="XL"] #racks .t-chart .pd-legend { display: none; }' in CSS
    assert "(chartHas(p.id) ? chartHtml(p.id) : \"\")" in WALL  # no sentence before data
    assert "#racks .t-chart:empty { display: none; }" in CSS
    for k in (1, 2, 3):
        assert f'body[data-size="XL"] #racks .tile .ttemp i.s{k} {{ background: var(--series-{k}); }}' in CSS


def test_every_ams_has_a_row_on_xl():
    assert 'if (size === "XL" && more > 0) {' in WALL
    assert EN["tile.spool.unit"] == "AMS {n}"


def test_speed_light_fans_and_firmware_on_xl():
    assert "tempChart(p) + tuneLines(p)" in WALL
    assert 'esc(t("detail.speed"))' in WALL and 't("tuning.light." + (p.light_on ? "on" : "off"))' in WALL
    assert 'esc(t("detail.fans")) + ": "' in WALL  # with the first fan, so the word never stands alone on a line
    assert 'p.d.firmware !== t("ui.unknown")' in WALL  # an unknown firmware is not shown
    assert EN["tile.fw"] == "Firmware {v}"


def test_the_time_line_is_counted_locally_and_left_out_when_unknown():
    assert 'if (size === "XL") detail += timeLine(p);' in WALL
    assert "&& p.started_ts)" in WALL and 'p.cls === "idle" && p.since_ts' in WALL
    assert 'document.querySelectorAll("[data-dur-from]")' in WALL
    assert EN["tile.started"] == "Started {time}" and EN["tile.gone"] == "{dur} gone" and EN["tile.free_for"] == "Free for {dur}"


def test_cancel_print_is_red_text_in_a_neutral_frame():
    assert 'body[data-size="XL"] #racks .tile-wrap .card-stop { border-color: var(--line); }' in CSS
    assert 'esc(t("control.action.stop") + "…")' in WALL  # still asks first


def test_the_browser_gets_the_duration_words():
    # Found on screen: the time line read "dur.m gone" since the browser had no "dur." texts
    from app.web.app import JS_I18N_PREFIXES
    assert "dur." in JS_I18N_PREFIXES


def test_xl_s_muted_line_stands_under_the_spools_not_in_the_footer():
    # Operator 2026-12-11: the footer cut "Firmware" to "Firmwa"; the left column has room, and the line may wrap there
    assert "jobRow + extra + sp + metaLine(p) + '</div><div class=\"t-col\">'" in WALL
    assert 'var foot = wifiMark(p) + (err ? "" : footWarn(p));' in WALL
    assert 'body[data-size="XL"] .t-col .t-meta { flex-wrap: wrap; white-space: normal; }' in CSS
    assert ".t-meta > span { min-width: 0; overflow: hidden; text-overflow: ellipsis; }" in CSS  # L: "…", not a cut word


def test_a_printer_out_of_reach_at_start_up_that_comes_back_printing_has_no_start_time(clock, services):
    # Kvalitet L1 on XL: it did not begin when it came back
    m, _ = make_manager(clock)
    p = m.sink_for("p1s")
    ev = EventLog(services.auth.db, m)
    m.snapshot("p1s").set_connection(Connection.DISCONNECTED, None)
    ev.observe()  # first reading: out of reach
    p.session_started()
    p.update(StatusDelta(state="PRINTING", job_name="benchy.gcode", errors=[]))
    ev.observe()
    assert ev.started("p1s") is None


def test_xl_on_a_phone_has_nothing_in_the_footer_to_cut():
    # Kvalitet N2: the footer cut the line to "0.4 · F"; since 2026-12-11 the kit and the muted line are elsewhere
    assert ".t-foot .t-meta" not in CSS and ".t-foot .kit" not in CSS
