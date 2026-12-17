"""The floor map fills the window (feedback #44)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SRC = (Path(__file__).resolve().parents[1] / "app/web/static/js/wall.js").read_text()


def test_the_scale_that_is_worked_out_is_the_one_drawn():
    """Full screen worked out a scale above 1 and reserved the height for it, but drew the map at 1:1."""
    assert 'fl.style.transform = scale !== 1 ? "scale(" + scale + ")" : "";' in SRC
    assert "floorScale(w, h, wrap.clientWidth, fitH, room, floorEdit)" in SRC


def test_the_map_grows_to_the_window_and_never_shrinks_for_the_height():
    if shutil.which("osascript") is None:
        pytest.skip("no JavaScript engine here")
    fn = re.search(r"  function floorScale\(.*?\n  }\n", SRC, re.S).group(0)
    # width, height of the map, width of the page, Full screen's height, the window's height left, editing
    cases = [(500, 800, 2500, 0, 960, False),   # grows to the height
             (1000, 200, 2500, 0, 960, False),  # grows to the width
             (100, 50, 2500, 0, 960, False),    # at most four times
             (500, 2000, 2500, 0, 960, False),  # taller than the window: 1:1, the page scrolls
             (1000, 500, 360, 0, 600, False),   # a phone: shrinks to the width
             (500, 800, 2500, 0, 960, True),    # editing: 1:1
             (500, 800, 2500, 1000, 0, False),  # Full screen: up
             (500, 800, 2500, 400, 0, False)]   # Full screen: down
    js = fn + f"JSON.stringify({json.dumps(cases)}.map(function (c) {{ return floorScale.apply(null, c); }}))"
    out = subprocess.run(["osascript", "-l", "JavaScript", "-e", js], capture_output=True, text=True, timeout=30)
    assert json.loads(out.stdout) == pytest.approx([1.2, 2.5, 4, 1, 0.36, 1, 1.25, 0.5])
