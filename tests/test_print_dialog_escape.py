"""The print dialog's escaping (quality review 2026-12-09, security N1)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_the_print_dialog_escapes_quotes_in_attributes():
    """Quality review 2026-12-09 (security, N1): print.js's esc() is used inside attributes (printer name, row title,
    material), so it must escape quotes too. Run in a JavaScript engine where there is one (macOS's JavaScriptCore
    through osascript), and checked in the source everywhere."""
    import shutil  # noqa: PLC0415
    import subprocess  # noqa: PLC0415
    src = (ROOT / "app/web/static/js/print.js").read_text()
    [line] = [x.strip() for x in src.splitlines() if x.strip().startswith("function esc(")]
    assert "d.innerHTML" not in line and "&quot;" in line and "&#39;" in line
    if shutil.which("osascript") is None:
        pytest.skip("no JavaScript engine here")
    js = line + "\n" + ("JSON.stringify(['<span title=\"' + esc('Rack \"A\" o\\'Neil <b>&') + '\">', "
                        "\"<i data-m='\" + esc(\"PLA' onmouseover='x\") + \"'>\", esc(null)])")
    out = subprocess.run(["osascript", "-l", "JavaScript", "-e", js], capture_output=True, text=True, timeout=30)
    a, b, empty = json.loads(out.stdout)
    assert a == '<span title="Rack &quot;A&quot; o&#39;Neil &lt;b&gt;&amp;">'
    assert b == "<i data-m='PLA&#39; onmouseover=&#39;x'>" and empty == ""
