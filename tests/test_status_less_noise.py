"""#39 (operator 2026-12-10): less noise on Status. Bambu's internal job names read "Calibration", and a warning
that many printers share is said once above the racks; the tile keeps a mark and the whole text in its title."""
from __future__ import annotations

import json
from pathlib import Path

from app.i18n import Translator
from app.web.tiles import job_title, last_print_for_tile
from app.web.tiles import tile as build_tile
from tests.test_cards_k7_k12 import _view

WEB = Path(__file__).resolve().parents[1] / "app" / "web"
WALL = (WEB / "static" / "js" / "wall.js").read_text(encoding="utf-8")
EN = json.loads((WEB / "i18n" / "en.json").read_text(encoding="utf-8"))


def _t(key, **kw):
    return Translator().t(key, "en", **kw)


def test_bambus_calibration_job_reads_calibration():
    for name in ("new_machine_auto_cali_for_user", "auto_cali_for_user_param", "/data/Metadata/auto_cali_for_user"):
        assert job_title(name, _t) == "Calibration", name
    t = build_tile(_view({"state": "FINISHED", "job_name": "new_machine_auto_cali_for_user"}), Translator(), "en")
    assert t["d"]["job"] == "Calibration"
    assert t["d"]["job_full"] == "new_machine_auto_cali_for_user"  # the printer's own name stays in the title


def test_an_own_job_keeps_its_name():
    assert job_title("bracket_auto_calibrated.3mf", _t) == "bracket_auto_calibrated"
    assert job_title("my_auto_cali_test", _t) == "my_auto_cali_test"


def test_the_last_print_says_calibration_too():
    x = last_print_for_tile({"job": "new_machine_auto_cali_for_user", "result": "FINISHED", "ts": 1}, "IDLE", "idle",
                            Translator(), "en")
    assert x["job"] == "Calibration"


def test_a_shared_warning_is_said_once_and_the_tile_keeps_a_mark():
    assert "{n}" in EN["count.shared_warn"] and "{text}" in EN["count.shared_warn"]
    assert "var SHARED_MIN = 5" in WALL
    # Only warnings are gathered: an error always stays on its own tile
    assert 'if (e.severity !== "warning" || !e.code || seen[e.code]) return;' in WALL
    assert 'var own = p.errors.filter(function (e) { return !isShared(e); });' in WALL
    # The title still has every warning, the shared one too
    assert 'var full = p.errors.map(function (e) { return errFull(e); }).join("\\n");' in WALL.split("function warnLine")[1][:900]


# --- option B on M (operator 2026-12-10): rack plane, left stripe, state chip ------------------------------------
CSS = (WEB / "static" / "css" / "app.css").read_text(encoding="utf-8")


def test_m_shows_the_state_in_a_chip_in_place_of_the_dot():
    assert 'var chip = ["M", "L", "XL"].indexOf(size) < 0 ? "" :' in WALL
    assert "'<span class=\"st-chip\">' + esc(chip) + \"</span>\"" in WALL
    # The state line does not say the chip's word again: "Finished 14:02 · 3 h" becomes "14:02 · 3 h"
    assert 'if (chip && st.indexOf(chip) === 0) st = st.slice(chip.length)' in WALL


MS = 'body:is([data-size="M"], [data-size="S"]) #racks'


def test_m_and_s_have_a_rack_plane_and_a_stripe():
    assert MS + " .rack { background: var(--rack-bg); border-color: transparent; }" in CSS
    assert "border-left: 4px solid var(--stripe);" in CSS
    assert MS + " .tile.res-ok { --res: var(--done); }" in CSS  # finished is not read as printing


def test_s_has_the_stripe_without_chip_or_dot():
    # Option A on S (operator 2026-12-10): no chip (S has no model line), the dot goes, "!" stays
    assert 'var chip = ["M", "L", "XL"].indexOf(size) < 0 ? "" :' in WALL
    assert "(warnMark(p) || (chip || size === \"S\" ? \"\" : '<i class=\"dot\"" in WALL
    # The state line takes the stripe's colour after a print, so "Finished" reads violet as on M
    assert 'body[data-size="S"] #racks .tile[class*=" res-"] .state { color: var(--stripe); }' in CSS


def _hex(v):
    v = v.lstrip("#")
    return [int(v[i:i + 2], 16) for i in (0, 2, 4)]


def _mix(fg, bg, share):
    a, b = _hex(fg), _hex(bg)
    return "#" + "".join(f"{round(x * share + y * (1 - share)):02x}" for x, y in zip(a, b))


def test_the_chip_and_the_text_on_the_new_planes_can_be_read():
    from tests.test_design import DARK_MEDIA, LIGHT, contrast
    for theme in (LIGHT, {**LIGHT, **DARK_MEDIA}):
        tile, rack = theme["--tile-bg"], theme["--rack-bg"]
        for text in ("--ink", "--muted"):
            assert contrast(theme[text], tile) >= 4.5, (text, tile)
        assert contrast(theme["--rack-ink"], rack) >= 4.5  # the rack's name, in its own tone (option C, 2026-12-10)
        for state in ("--print", "--done", "--pause", "--error", "--idle"):
            chip_bg = _mix(theme[state], tile, 0.10)
            assert contrast(theme[state], chip_bg) >= 4.5, (state, theme[state], chip_bg)
        assert contrast(theme["--muted"], _mix(theme["--off"], tile, 0.10)) >= 4.5


def test_review_g2_fixes():
    # M1: a tile that shows its error or pause cause in full is not counted for the shared line
    assert 'if (p.cls === "off" || p.cls === "access" || errBlock(p)) return;' in WALL
    # L1: the screen reader hears the job as the tile says it
    assert "if (showJob && d.job) parts.push(d.job);" in WALL and "d.job_full || d.job);" not in WALL.split("function tileLabel")[1][:900]
    # L2: the chip uses the counts' words for printing, paused and idle
    assert '["print", "pause", "idle"].indexOf(p.cls) >= 0 && !result(p) && !p.start_uncertain' in WALL
    assert '? t("cls." + p.cls) : stateText(p);' in WALL
    assert 'else if (chip && st === stateText(p)) st = "";' in WALL
    # N1: the counts use the shared set worked out once per update
    assert "var sw = shared;" in WALL and "var sw = sharedWarnings();" not in WALL


def test_l_has_the_stripe_chip_and_calm_content():
    # Option B on L (operator 2026-12-10): the stripe and chip of M, temperatures as one line, spools without frames
    assert 'body:is([data-size="L"], [data-size="XL"]) #racks .rack { background: var(--rack-bg); border-color: transparent; }' in CSS
    assert 'body:is([data-size="L"], [data-size="XL"]) #racks .tile.res-ok { --res: var(--done); }' in CSS
    assert 'body:is([data-size="L"], [data-size="XL"]) #racks .tile .ttemp { display: flex; align-items: baseline; gap: 4px; padding: 0; border: 0; background: none; }' in CSS
    assert 'body:is([data-size="L"], [data-size="XL"]) #racks .tile .spool { padding: 0; border: 0;' in CSS
    assert "text-decoration: underline; text-underline-offset: 3px; }" in CSS  # the spool in use, not by colour alone
    # A narrow tile keeps its list
    narrow = CSS.split("@container (max-width: 220px) {")[1].split("\n}\n")[0]
    assert 'body:is([data-size="L"], [data-size="XL"]) #racks .tile .ttemps { display: grid; grid-template-columns: minmax(0, 1fr); }' in narrow


def test_s_says_the_counts_words():
    # Kvalitet L1 on S: the idle line says "Idle" as the counts above, not the printer's "Ready"
    assert 'var sWord = size === "S" && ["print", "pause", "idle"].indexOf(p.cls) >= 0 && !result(p) && !p.start_uncertain ? t("cls." + p.cls) : "";' in WALL
    assert "if (sWord && st.indexOf(stateText(p)) === 0) st = sWord + st.slice(stateText(p).length);" in WALL
    assert 'sWord || stateText(p)' in WALL


def test_slate_tiles_take_a_faint_state_tint_and_stay_readable():
    # Feedback 2026-12-10 ("not sure I like the tile colour"), operator's choice "C + A" at 7 %
    rule = ('body[data-size] #racks .tile:is(.c-print, .c-pause, .c-done, .c-error, .c-access, [class*=" res-"]) {\n'
            "  background: color-mix(in srgb, var(--stripe) 7%, var(--tile-bg)); }")
    assert rule in CSS
    assert CSS.index(rule) > CSS.index('body:is([data-size="L"], [data-size="XL"]) #racks .tile { background: var(--tile-bg)')
    # the chip lies on the plain tile colour, not on the tint, so the two do not add up
    assert "background: color-mix(in srgb, var(--stripe) 10%, var(--tile-bg)); }" in CSS
    from tests.test_design import DARK_MEDIA, LIGHT, contrast
    for theme in (LIGHT, {**LIGHT, **DARK_MEDIA}):
        tile, rack = theme["--tile-bg"], theme["--rack-bg"]
        assert contrast(tile, rack) >= 1.35  # the depth of option C stays
        for state in ("--print", "--done", "--pause", "--error"):
            tinted = _mix(theme[state], tile, 0.07)
            for text in ("--ink", "--muted"):
                assert contrast(theme[text], tinted) >= 4.5, (state, text, tinted)
            assert contrast(theme[state], _mix(theme[state], tile, 0.10)) >= 4.5, state
