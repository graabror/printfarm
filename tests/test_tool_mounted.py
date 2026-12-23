"""A laser or cutter module mounted (H2D, X2D; gap G10, operator 2026-12-22): no job is started on that printer.

The X2D recording of 2026-12-11 has ``device.ext_tool`` with mount 0 and an empty type (nothing mounted).
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from app.adapters.bambu.codec import BambuStatusParser
from app.domain.status import PrintState
from tests.conftest import wait_until
from tests.test_jobs import Env

REAL = Path(__file__).parent / "fixtures" / "bambu" / "real"


def _x2d() -> dict:
    return json.loads((REAL / "x2d_01.02.00.00_push_full.json").read_text(encoding="utf-8"))["print"]


def test_the_recording_has_no_tool_mounted_and_a_mounted_one_is_read():
    p = _x2d()
    assert BambuStatusParser("X2D").parse({"print": p}).values["tool_mounted"] is False
    laser = copy.deepcopy(p)
    laser["device"]["ext_tool"]["mount"] = 1
    assert BambuStatusParser("X2D").parse({"print": laser}).values["tool_mounted"] is True
    typed = copy.deepcopy(p)  # the H2C's own head reports mount_3d 1 and type "F000": not a laser
    typed["device"]["ext_tool"].update(mount_3d=1, type="F000")
    assert BambuStatusParser("H2D").parse({"print": typed}).values["tool_mounted"] is False
    assert "tool_mounted" not in BambuStatusParser("H2C").parse({"print": laser}).values  # only H2D, H2D Pro, X2D
    bare = copy.deepcopy(p)
    del bare["device"]["ext_tool"]
    assert "tool_mounted" not in BambuStatusParser("X2D").parse({"print": bare}).values


@pytest.mark.anyio
async def test_a_mounted_tool_blocks_the_start_even_when_forced(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded_job("p1s")
        e.ctl("p1s").push(state=PrintState.IDLE, tool_mounted=True)
        await wait_until(lambda: e.m.view("p1s")["fields"]["tool_mounted"]["value"] is True)
        assert "job.block.tool_mounted" in [m.key for m in e.svc.start_blockers(e.svc.get(jid))]
        assert "job.block.tool_mounted" in [m.key for m in e.svc.availability_blockers("p1s", ignore_errors=True)]
        e.ctl("p1s").push(tool_mounted=False)
        await wait_until(lambda: e.m.view("p1s")["fields"]["tool_mounted"]["value"] is False)
        assert "job.block.tool_mounted" not in [m.key for m in e.svc.start_blockers(e.svc.get(jid))]


def test_the_tile_warns_and_counts_under_attention():
    from app.i18n import default_translator
    from app.web.tiles import classify, tile
    from app.domain.status import STATUS_FIELDS as FIELDS
    tr = default_translator()
    fields = {k: {"known": False, "value": None} for k in FIELDS}
    fields["state"] = {"known": True, "value": "IDLE"}
    fields["tool_mounted"] = {"known": True, "value": True}
    view = {"id": "p", "name": "P", "vendor": "bambu", "model": "X2D", "simulated": False, "connection": "CONNECTED",
            "freshness": "FRESH", "fields": fields, "last_contact_age_s": 0}
    assert "attn.tool_mounted" in classify(view)["reasons"]
    texts = [i["text"] for i in tile(view, tr, "en")["errors"]]
    assert any("laser or cutter" in t for t in texts), texts


@pytest.mark.parametrize("path", sorted(REAL.glob("*_push_*.json")), ids=lambda p: p.name)
def test_no_real_recording_reports_a_mounted_tool(path):
    """Kvalitet H1 (2026-12-22): every H2C recording has ext_tool mount_3d 1 and type "F000", also while printing. No
    recording of any model may block a start."""
    data = json.loads(path.read_text(encoding="utf-8"))
    model = path.name.split("_")[0].upper()
    for m in {model, "H2D", "X2D"}:
        assert BambuStatusParser(m).parse(data).values.get("tool_mounted") in (None, False), (path.name, m)
