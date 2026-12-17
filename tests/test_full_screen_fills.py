"""Full screen's boards and tiles fill the screen (feedback #48)."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FS = (ROOT / "app/web/static/js/fullscreen.js").read_text()
needs_js = pytest.mark.skipif(shutil.which("osascript") is None, reason="no JavaScript engine here")


def _between(a, b):
    return FS[FS.index(a):FS.index(b, FS.index(a))]


def _run(js):
    out = subprocess.run(["osascript", "-l", "JavaScript", "-e", js], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _pack(*boards):
    js = "var ROWS = { low: 1, mid: 3, high: 6 };\n" + _between("  function packBoard(boxes) {", "  // The same places on the screen")
    data = [[{"w": w, "h": h} for w, h in b] for b in boards]
    return _run(js + f"JSON.stringify({json.dumps(data)}.map(packBoard))")


def _filled(places):
    """How much of the board is taken; no two boxes may overlap or stand outside it."""
    cells = [(x, y) for p in places for x in range(p["x"], p["x"] + p["w"]) for y in range(p["y"], p["y"] + p["h"])]
    assert len(cells) == len(set(cells)) and all(0 <= x < 12 and y >= 0 for x, y in cells)
    return len(cells) / (12 * max(p["y"] + p["h"] for p in places))


@needs_js
def test_boxes_side_by_side_share_the_whole_row():
    default, one, two, three, uneven = _pack(
        [(3, "low"), (1, "low"), (4, "high")], [(1, "mid")], [(1, "low"), (1, "low")],
        [(1, "mid")] * 3, [(1, "low"), (2, "low")])
    assert [(p["x"], p["y"], p["w"], p["h"]) for p in default] == [(0, 0, 9, 1), (9, 0, 3, 1), (0, 1, 12, 6)]  # as before
    assert [p["w"] for p in one] == [12] and [p["w"] for p in two] == [6, 6]
    assert [p["w"] for p in three] == [4, 4, 4] and [p["w"] for p in uneven] == [4, 8]


@needs_js
def test_boards_of_mixed_boxes_are_filled_without_overlap():
    """A place that no single box can grow into may stay empty (a few boards in a hundred), never more."""
    import random  # noqa: PLC0415
    rnd = random.Random(48)
    boards = [[(rnd.randint(1, 4), rnd.choice(["low", "mid", "high"])) for _ in range(rnd.randint(1, 24))] for _ in range(300)]
    got = [_filled(p) for p in _pack(*boards)]
    assert sum(x == 1 for x in got) >= 270 and min(got) > 0.8
    # a low box beside a medium one takes the room under it
    [[mid, low]] = _pack([(2, "mid"), (2, "low")])
    assert (mid["w"], mid["h"], low["w"], low["h"]) == (6, 3, 6, 3)


@needs_js
def test_the_tiles_fill_the_box_and_keep_their_text():
    js = "var TW = 13, TH = 8.8, G = 0.4, LBL = 1.5, BX = 1, BY = 0.6;\n" + \
        _between("  function blockSize(", "  function printersPanel(o) {")
    cases = [([16] * 6, 1679, 804), ([16, 3, 9], 1679, 804), ([4], 1679, 804), ([1], 2500, 300), ([20] * 50, 1900, 950)]
    got = _run(js + f"""JSON.stringify({json.dumps(cases)}.map(function (x) {{
      var bs = x[0].map(function (n) {{ return {{ title: "R", list: new Array(n) }}; }});
      var b = bestFit(bs, x[1], x[2], TH), f = Math.max(2, b.f * 0.98), s = stretch(bs, b.c, x[1], x[2], TH, f);
      return {{ f: f, c: b.c, h: s.h, w: s.w }}; }}))""")
    for (racks, w, h), g in zip(cases, got):
        f = g["f"]
        assert len(g["w"]) == len(racks)
        assert 8.8 * f - 0.01 <= g["h"] <= 2 * 8.8 * f + 0.01
        assert all(13 * f - 0.01 <= x <= 2 * 13 * f + 0.01 for x in g["w"])
    six = got[0]  # six racks of 16, as in the demo fleet: the tiles cover far more than the 0.75 they did
    assert sum(16 * x * six["h"] for x in six["w"]) / (1679 * 804) > 0.85


def test_the_editor_shows_the_board_in_the_screens_shape():
    css = (ROOT / "app/web/static/css/app.css").read_text()
    assert 'setProperty("--ratio", (screen.width >= 768 ? screen.width / screen.height : 16 / 9).toFixed(4));' in FS
    assert "aspect-ratio: var(--ratio, 1.7778);" in css
    assert FS.count("layBoard($grid);") == 2 and "if (wrap) { layBoard(host);" in FS  # the same places in both, also while dragging


@needs_js
def test_a_drag_held_still_moves_a_box_once():
    """Quality review 2026-12-16, L1: each move lays the board out again, and the box then under the pointer moved it back."""
    js = "var DRAG_STEP = 8;\n" + next(x for x in FS.splitlines() if x.strip().startswith("function movedEnough("))
    js += "\nJSON.stringify([[null, 5, 5], [{x: 5, y: 5}, 5, 5], [{x: 5, y: 5}, 12, 12], [{x: 5, y: 5}, 13, 5], [{x: 5, y: 5}, 5, -3]]"
    assert _run(js + ".map(function (a) { return movedEnough(a[0], a[1], a[2]); }))") == [True, False, False, True, True]
    over = _between('  $grid.addEventListener("dragover"', '  $grid.addEventListener("drop"')
    assert over.index("!movedEnough(movedAt, e.clientX, e.clientY)) return;") < over.index("movedAt = {") < over.index("insertBefore")
    assert "dragBox = b; movedAt = null;" in FS


@needs_js
def test_a_tile_with_progress_and_an_error_has_room_for_every_line():
    """Quality review 2026-12-16: the lines were squeezed, and the state and job were cut in half."""
    wall = (ROOT / "app/web/static/js/wall.js").read_text()
    tile = wall[wall.index("  function fsTile(p) {"):wall.index("  window.pfStatus = {")]
    stubs = """var esc = String, label = function (p) { return p.id; }, when = String, errShort = function (e) { return e.text; },
      printing = function (p) { return p.cls === "print" || p.cls === "pause"; }, stateLine = function () { return "State"; },
      stateText = stateLine, tileLabel = stateLine, kitDot = function () { return "<i></i>"; };
    function cls(c, progress, error) {
      return fsTile({ id: "a", cls: c, d: { job: "job", progress: "5 %" }, progress_value: progress, kit: { material: "PETG" },
        errors: error ? [{ text: "Long" }] : [] }).split('"')[1];
    }
    """
    got = _run(stubs + tile + """JSON.stringify([cls("print", 5, true), cls("pause", 5, true), cls("print", 5, false),
      cls("pause", null, true), cls("idle", null, true)])""")
    assert got == ["fs-tile c-print tight", "fs-tile c-pause tight", "fs-tile c-print", "fs-tile c-pause", "fs-tile c-idle"]
    css = (ROOT / "app/web/static/css/app.css").read_text()
    assert ".fs-tile > * { flex: none; }" in css  # no line shrinks
    assert ".fs-tile.tight .fs-err { display: block; white-space: nowrap; text-overflow: ellipsis; }" in css
    # Seven lines in the least tile, 8.8em high: name, state, job, bar, time, error and material, and six gaps
    assert ".fs-tile.tight { gap: 0.1em; padding-block: 0.35em; line-height: 1.15; }" in css
    assert 1.15 * (1.15 + 1 + 0.9 + 1 + 0.9 + 0.85) + 0.35 + 6 * 0.1 + 2 * 0.35 < 8.8 - 0.2


@needs_js
def test_the_finish_time_is_whole_and_the_time_left_gives_way():
    """2026-12-16: "12 h 48 min" pushed the finish time out of the tile. A number and its unit are one word, so the line
    ends after whole units, and the zero-width space lets even the first one go to the hidden second line."""
    wall = (ROOT / "app/web/static/js/wall.js").read_text()
    tile = wall[wall.index("  function fsTile(p) {"):wall.index("  window.pfStatus = {")]
    clock = wall[wall.index("  function hhmm(ts) {"):wall.index("  // The last contact of a printer without a connection")]
    js = """var esc = String, t = function (k, v) { return k + (v ? " " + v.time : ""); }, printing = function () { return true; };
    var stateLine = function () { return "State"; }, stateText = stateLine, tileLabel = stateLine, label = stateLine, kitDot = stateLine, errShort = stateLine;
    function line(left, days) {
      var d = new Date(); d.setDate(d.getDate() + days); d.setHours(20, 48, 0, 0);
      var h = fsTile({ id: "a", cls: "print", d: { progress: "5 %", remaining: left }, remaining_known: true, progress_value: 5, eta_ts: d / 1000 });
      return [h.split('class="left">')[1].split("<")[0], h.split('class="eta">')[1].split("<")[0]];
    }
    JSON.stringify([line("12 h 48 min", 0), line("48 min", 1), line("12 \u0433\u043e\u0434 48 \u0445\u0432", 1), when(new Date().setDate(new Date().getDate() + 1) / 1000)])"""
    today, tomorrow, uk, elsewhere = _run(clock + tile + js)
    assert today == ["\u200b12\u00a0h 48\u00a0min", "20:48"]
    assert tomorrow[0] == "\u200b48\u00a0min" and tomorrow[1].startswith("time.day_") and tomorrow[1].endswith(" 20:48")
    assert uk[0] == "\u200b12\u00a0\u0433\u043e\u0434 48\u00a0\u0445\u0432"
    assert elsewhere.startswith("time.tomorrow ")  # only the narrow tile says the weekday
    css = (ROOT / "app/web/static/css/app.css").read_text()
    assert ".fs-tile .left { min-width: 0; height: 1.15em; line-height: 1.15; overflow: hidden; white-space: normal; }" in css
    assert ".fs-tile .eta { flex: none;" in css and ".fs-tile .pct { flex: none;" in css
