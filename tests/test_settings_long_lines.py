"""Reading settings from an uploaded G-code must not hang on a long line (security review 2026-12-08).

The old patterns backtracked quadratically: a 64k-character line took seconds, a 512 KB one minutes, and the
regular expression held the whole app while it ran.
"""
from __future__ import annotations

import time

from app.files.settings import read_settings


def _gcode(tmp_path, body: str):
    p = tmp_path / "part.gcode"
    p.write_text(body, encoding="utf-8")
    return p


def test_settings_and_the_m486_count_are_still_read(tmp_path):
    p = _gcode(tmp_path, "; layer_height = 0.2\n; wall_loops = 3\nM486 S0\nM486 AcubeA\nM486 S1\nM486 AcubeB\nG1 X1\n")
    s = read_settings(p, "gcode")
    assert s["layer_height"] == 0.2
    assert s["objects"] == 2


def test_a_long_line_does_not_hold_the_app(tmp_path):
    long = "x" * 150_000  # three such lines stay inside the 512 KB head that is read
    body = (f"M486 A{long} \n; {long}\n; {'a' * 150_000} = 1\n; layer_height = 0.2\nM486 Apart\n")
    p = _gcode(tmp_path, body)
    start = time.monotonic()
    s = read_settings(p, "gcode")
    assert time.monotonic() - start < 1.0
    assert s["layer_height"] == 0.2
    assert s["objects"] == 1
