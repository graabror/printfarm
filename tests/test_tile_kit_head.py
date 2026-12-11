"""Feedback 2026-12-11 (operator, 1.0.19): the state chip on a tinted tile, and the tile fit check.
What only a browser can show is in BROWSER_ONLY in tests/test_design.py; scripts/tile_fit.js measures it on screen."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = (ROOT / "app/web/static/css/app.css").read_text(encoding="utf-8")
FIT = (ROOT / "scripts/tile_fit.js").read_text(encoding="utf-8")


def _tokens(block):
    return dict(re.findall(r"--([a-z-]+):\s*(#[0-9a-f]{6}|\d+%)", block))


def _lum(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _mix(a, b, s):
    ha = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    hb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join("%02x" % round(x * s + y * (1 - s)) for x, y in zip(ha, hb))


def _ratio(a, b):
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_the_chip_text_holds_4_5_to_1_on_its_box_on_a_tinted_tile():
    """The box is the tile's 7 % tint with --chip-mix more of the state colour, light and dark, from app.css itself."""
    light = _tokens(CSS.split(":root {", 1)[1].split("}", 1)[0])
    dark = _tokens(CSS.split(':root[data-theme="dark"] {', 1)[1].split("}", 1)[0])
    for tok in (light, dark):
        mix = int(tok["chip-mix"].rstrip("%")) / 100
        for state in ("print", "pause", "done", "error"):
            c = tok[state]
            box = _mix(c, _mix(c, tok["tile-bg"], 0.07), mix)
            assert _ratio(c, box) >= 4.5, (state, tok["tile-bg"], round(_ratio(c, box), 2))


def test_the_tile_fit_script_sends_and_stores_nothing():
    assert "fetch(" not in FIT and "XMLHttpRequest" not in FIT and "localStorage" not in FIT and "sessionStorage" not in FIT
