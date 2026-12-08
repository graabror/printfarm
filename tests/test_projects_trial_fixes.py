"""Fixes from the hand trial of Projects in the simulator (2026-12-08), after the operator's OK."""
from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from app.domain.slicing import SlicerClient, SlicerConfig
from app.features import Features
from tests.fakes import files
from tests.test_background_queue import Farm

ROOT = Path(__file__).resolve().parents[1]
anyio = pytest.mark.anyio


@anyio
async def test_profile_lists_are_not_kept_empty_and_are_asked_again_after_five_minutes():
    """1: a slicer that had no profiles at the first ask must not leave the app without them until a restart."""
    answers = [[], ["A @BBL X1C"], ["A @BBL X1C", "B @BBL X1C"]]
    calls = []

    def handler(request):
        calls.append(request.url.params.get("kind"))
        return httpx.Response(200, json={"names": answers[min(len(calls) - 1, 2)]})

    now = [1000.0]
    c = SlicerClient(SlicerConfig("http://slicer", "k"), transport=httpx.MockTransport(handler), clock=lambda: now[0])
    assert await c.profiles("process") == []
    assert await c.profiles("process") == ["A @BBL X1C"]  # the empty answer was not kept
    assert await c.profiles("process") == ["A @BBL X1C"] and len(calls) == 2  # kept now
    now[0] += 301
    assert await c.profiles("process") == ["A @BBL X1C", "B @BBL X1C"] and len(calls) == 3


@anyio
async def test_a_new_version_with_as_many_objects_keeps_parts_per_plate(clock, tmp_path):
    """2: a re-slice keeps the count the operator gave, when the plate has as many objects as before."""
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        Features(e.db).set("projects", True, "admin")
        pid = ps.create("Brackets", user="ola")
        part = ps.add_part(pid, "Bracket", 8, "ola")

        def add(name, objects, layer):  # another layer height: another file, as after a re-slice
            path = files.bgcode(tmp_path / name, objects=objects, settings={"layer_height": layer})
            return ps.add_file(part, e.svc.archive.add(path, name, "ola"), "ola")

        v1 = add("v1.bgcode", 4, "0.2")
        ps.set_per_plate(v1, 3, "ola")  # the operator's own count: one of four is a test piece
        ps.approve(v1, "ola")
        v2 = add("v2.bgcode", 4, "0.12")
        assert ps._file(v2)["parts_per_plate"] == 3
        v3 = add("v3.bgcode", 6, "0.16")  # another layout: the file's own count
        assert ps._file(v3)["parts_per_plate"] == 6


def test_page_texts_and_scripts():
    """3 the coverage of a part with an approved file and a new one waiting, 4 other makers' profiles last,
    5 the Undo button goes when its time is up, 6 the profile list has the whole row, 7 the Mac note."""
    import json
    tpl = (ROOT / "app/web/templates/project.html").read_text(encoding="utf-8")
    web = (ROOT / "app/web/projects_web.py").read_text(encoding="utf-8")
    common = (ROOT / "app/web/static/js/common.js").read_text(encoding="utf-8")
    conf = (ROOT / "docs/operations/configuration.md").read_text(encoding="utf-8")
    assert "t('project.cov.st.approved_new') if c.state == 'awaiting' and c.approved" in tpl
    for lang in ("en", "nb", "uk"):
        d = json.loads((ROOT / "app/web/i18n" / f"{lang}.json").read_text(encoding="utf-8"))
        assert d["project.cov.st.approved_new"] and d["project.proc.other_makers"]
    assert '"bambu": ("@bbl",), "prusa": ("@prusa",)' in web and "project.proc.other_makers" in tpl
    assert "if (mine.parentNode) mine.remove();" in common
    assert '<label class="wide">{{ t(\'project.proc.profile\') }}' in tpl
    assert "packed (`.opc`)" in conf
