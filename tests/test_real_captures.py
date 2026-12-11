"""Real recordings from printers (tests/fixtures/bambu/real), approved as test samples by the operator
2026-11-24.

Recorded 2026-11-23 with scripts/capture_bambu.py (read only), anonymised, and IP as a number removed
2026-11-24. The expectations are what the operator confirmed against the screen (compat-matrix.md, milestone
B).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.adapters.bambu.codec import BambuStatusParser
from app.domain.status import PrintState

REAL = Path(__file__).parent / "fixtures" / "bambu" / "real"


def _load(name: str) -> dict:
    return json.loads((REAL / name).read_text(encoding="utf-8"))


CASES = [
    # file, model, state, nozzle, chamber, active feeder, type, slot
    ("p2s_01.01.02.00_push_full.json", "P2S", PrintState.PRINTING, 0.6, 54.0, "external", "ASA", ["external"]),
    ("p2s_01.03.00.00_push_full.json", "P2S", PrintState.FINISHED, 0.4, 30.0, "external", "PLA", ["external"]),
    ("h2s_01.03.00.00_push_full.json", "H2S", PrintState.FINISHED, 0.6, 29.0, None, None, []),
    ("h2c_01.01.05.00_push_full.json", "H2C", PrintState.PRINTING, None, 50.0, "external:254", "ASA",
     ["ams:0", "ams:1", "ams:2", "ams:3", "external:254", "external:255"]),  # the empty slots too (2026-12-11)
]


@pytest.mark.parametrize("name,model,state,nozzle,chamber,source,typ,trays", CASES)
def test_real_status_is_read_like_the_screen(name, model, state, nozzle, chamber, source, typ, trays):
    v = BambuStatusParser(model).parse(_load(name)).values
    assert v["state"] == state
    if nozzle is not None:  # H2C: two nozzles, the nozzle check per nozzle is not built yet
        assert v["nozzle_diameter"] == nozzle
    assert v["chamber_temp"] == chamber
    if source is None:
        assert not v.get("filament")  # tom ekstern spole (H2S 2026-11-23)
    else:
        assert (v["filament"]["source"], v["filament"]["type"]) == (source, typ)
    assert [t["source"] for t in v["trays"]] == trays


def test_h2s_camera_warning_is_read():
    v = BambuStatusParser("H2S").parse(_load("h2s_01.03.00.00_push_full.json")).values
    assert [(e.code, e.severity) for e in v["errors"]] == [("HMS_0500_0600_0002_0001", "warning")]


@pytest.mark.parametrize("path", sorted(REAL.glob("*.json")), ids=lambda p: p.name)
def test_real_captures_hold_no_connection_data(path):
    """No addresses, serial numbers or network names in the test samples (docs/requirements.md)."""
    text = path.read_text(encoding="utf-8")
    ips = [ip for ip in re.findall(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])", text)
           if not ip.startswith("192.0.2.") and not re.match(r"^0\d", ip)]
    assert ips == []

    def walk(o, key=""):
        if isinstance(o, dict):
            for k, x in o.items():
                yield from walk(x, k)
        elif isinstance(o, list):
            for x in o:
                yield from walk(x, key)
        else:
            yield key, o

    for key, val in walk(json.loads(text)):
        if key in ("ip", "mask", "gw") and isinstance(val, int):
            assert val == 0, key
        if key in ("sn", "dev_id"):
            assert val in ("SERIAL00000000", ""), key
        if key in ("ssid", "rtsp_url", "tutk_server", "timelapse_path"):  # the path holds the time of a print
            assert val == "", key
        if key == "mac":
            assert set(str(val)) <= set("0:"), key


@pytest.mark.parametrize("name,model,stage", [
    ("p2s_01.03.00.00_push_full.json", "P2S", -1), ("h2s_01.03.00.00_push_full.json", "H2S", -1),
    ("p2s_01.01.02.00_push_full.json", "P2S", 0), ("h2c_01.01.05.00_push_full.json", "H2C", 0),
])
def test_real_stage_is_read_and_means_no_extra_phase(name, model, stage):
    """K3: "stg_cur" is read as a number. -1 and 0 (the only ones in the recordings) give no phase text."""
    from app.web.tiles import stage_text
    v = BambuStatusParser(model).parse(_load(name)).values
    assert v["stage"] == stage
    assert stage_text(stage, "PRINTING", lambda k, **p: k) is None


def test_stage_text_only_while_printing_and_unknown_codes_are_named():
    from app.web.tiles import stage_text
    t = lambda k, **p: k + (f":{p['n']}" if p else "")  # noqa: E731
    assert stage_text(2, "PRINTING", t) == "stage.bed_heating"
    assert stage_text(1, "PREPARING", t) == "stage.bed_leveling"
    assert stage_text(2, "IDLE", t) is None and stage_text(2, None, t) is None  # only while printing
    assert stage_text(255, "PRINTING", t) is None and stage_text(None, "PRINTING", t) is None
    assert stage_text(99, "PAUSED", t) == "stage.other:99"  # an unknown number is not hidden
