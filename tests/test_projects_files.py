"""Projects: files and approval: parts per plate from the file, slice jobs, profiles, file names and how a difference
between printer types is shown."""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app.db import Database
from app.domain.archive import Archive, plain_name
from app.domain.slicing import SlicerClient, SlicerConfig
from app.domain.status import PrintState
from app.features import Features
from app.files.settings import read_settings
from tests.fakes import files
from tests.test_background_queue import Farm
from tests.test_projects import _stl, _with_slicing


# --- from test_projects_polish.py: Five fixes from the operator's walk-through of Projects in the simulator (2026-12-08): the labels of the new
ROOT = Path(__file__).resolve().parents[1]


def _app(tmp_path):
    from fastapi.testclient import TestClient

    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.web.app import create_app
    from tests.conftest import FAST, Services
    from tests.test_web_jobs import PRUSA

    svc = Services(str(tmp_path / "db.sqlite3"))
    svc.auth.create_user("ola", "operatør-passord-1", "operator")
    factory = AdapterFactory()
    manager = StatusManager([PRUSA], factory, backoff=FAST, watchdog_interval_s=0.05)
    factory.controls["core"].set_initial(state=PrintState.IDLE, nozzle_diameter=0.4, errors=[], job_name=None)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    Features(svc.db).set("projects", True, "admin")
    return TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs)), jobs


def test_only_valid_percent_encoding_is_decoded_and_a_plus_stays():
    """A4 as the operator decided (2026-12-08): "La navnet være"."""
    assert plain_name("3DBenchy+by+Someone+-+CC0+1.0+Universal.gcode.3mf") == \
        "3DBenchy+by+Someone+-+CC0+1.0+Universal.gcode.3mf"
    assert plain_name("M3+M4+bolt.3mf") == "M3+M4+bolt.3mf"
    assert plain_name("PLA+PETG+TPU.stl") == "PLA+PETG+TPU.stl"
    assert plain_name("a+++.stl") == "a+++.stl"
    assert plain_name("a%20b.stl") == "a b.stl"
    assert plain_name("Bracket%20v2+M3.stl") == "Bracket v2+M3.stl"  # the "+" stays
    assert plain_name("100%ABS.3mf") == "100%ABS.3mf"  # %AB is no UTF-8 on its own
    assert plain_name("100%.stl") == "100%.stl" and plain_name("50%25.stl") == "50%.stl"
    assert plain_name("x%E2%80%AEltsx.3mf") == "x%E2%80%AEltsx.3mf"  # U+202E would turn the text around
    assert plain_name("a%00b.stl") == "a%00b.stl" and plain_name("a%EF%BF%BDb.stl") == "a%EF%BF%BDb.stl"
    assert plain_name("evil%2F..%2Fname.stl") == "evil%2F..%2Fname.stl"  # never a path


def test_names_are_decoded_when_stored_and_never_changed_at_a_start(tmp_path):
    db = Database(str(tmp_path / "db.sqlite3"))
    a = Archive(db, tmp_path / "files", max_file_bytes=10 << 20)
    fid = a.add(files.bgcode(tmp_path / "x.bgcode"), "Bracket%20for%20the%20rail.bgcode", "ola")
    assert a.get(fid)["original_name"] == "Bracket for the rail.bgcode"
    # A name already stored is never changed at a start (quality review H1)
    db.execute("UPDATE files SET original_name = ? WHERE id = ?", ("Old%20name.bgcode", fid))
    Archive(db, tmp_path / "files", max_file_bytes=10 << 20)  # the next start
    assert a.get(fid)["original_name"] == "Old%20name.bgcode"


def test_the_approval_table_marks_the_differing_cell_and_returns_to_the_row(tmp_path):
    from tests.conftest import csrf_of, login

    c, jobs = _app(tmp_path)
    with c:
        login(c, "ola", "operatør-passord-1")
        ps = jobs.projects
        pid = ps.create("Clips", user="ola")
        part = ps.add_part(pid, "Clip", 10, "ola")
        ids = []
        for nozzle, walls in (("0.4", "2"), ("0.6", "2"), ("0.25", "3")):  # three printer types
            path = files.bgcode(tmp_path / f"{nozzle}.bgcode", nozzle=nozzle, objects=4, settings={
                "layer_height": "0.2", "perimeters": walls, "fill_density": "15%", "support_material": "0"})
            ids.append(ps.add_file(part, jobs.archive.add(path, f"clip_{nozzle}.bgcode", "ola"), "ola"))
        page = c.get(f"/projects/{pid}?tab=parts").text
        tok = csrf_of(page)
        # A5: only the walls cell of the third file is marked, with the others' value; no red "differs" line
        assert page.count("proj-diff") == 1 and "the others: 2 · 15 %" in page
        assert "Differs from the others" not in page
        assert "Marked = differs from the other printer types for this part." in page
        row = re.search(r'<tr id="file-%d" tabindex="-1">(.*?)</tr>' % ids[2], page, re.S).group(1)
        assert 'class="tnum proj-diff"' in row and "3 · 15 %" in row
        # A2: Save and Approve come back to the same row; Remove to its part
        r = c.post(f"/projects/{pid}/files", data={"csrf": tok, "action": "per_plate", "file": str(ids[0]),
                                                   "per_plate": "4"}, follow_redirects=False)
        assert r.headers["location"] == f"/projects/{pid}?tab=parts#file-{ids[0]}"
        r = c.post(f"/projects/{pid}/files", data={"csrf": tok, "action": "approve", "file": str(ids[2])},
                   follow_redirects=False)
        assert r.headers["location"].endswith(f"?tab=parts#file-{ids[2]}")
        # Approved: the difference is intended, so nothing is marked any more
        page = c.get(f"/projects/{pid}?tab=parts").text
        assert "proj-diff" not in page and "Marked = " not in page
        r = c.post(f"/projects/{pid}/files", data={"csrf": tok, "action": "remove", "file": str(ids[1])},
                   follow_redirects=False)
        assert r.headers["location"] == f"/projects/{pid}?tab=parts#part-{part}"


# --- from test_projects_trial_fixes.py: Fixes from the hand trial of Projects in the simulator (2026-12-08), after the operator's OK.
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
    """3 the coverage of a part with an approved file and a new one waiting, 4 other makers' profiles behind "Show
    all profiles" (print quality, 1.0.12)."""
    tpl = (ROOT / "app/web/templates/project.html").read_text(encoding="utf-8")
    web = (ROOT / "app/web/projects_web.py").read_text(encoding="utf-8")
    assert "t('project.cov.st.approved_new') if c.state == 'awaiting' and c.approved" in tpl
    assert "type_options" in web and "quality.advanced.all" in tpl


# --- from test_projects_copy_trial.py: Findings from the trial of Projects on a copy of the production database (2026-12-08).
def test_plain_gcode_from_orcaslicer_counts_its_objects_from_the_m486_table(tmp_path):
    """OrcaSlicer writes no objects_info in .gcode for Prusa printers, only the M486 object table at the start."""
    table = "".join(f"M486 S{i}\nM486 Acube.stl_id_{i // 2}_copy_{i % 2}\n" for i in range(3))
    body = "; generated by OrcaSlicer\nM486 S-1\n" + table + "M486 S-1\nG28\n" + \
        "M486 S0\nM486 Acube.stl_id_0_copy_0\n" + "; layer_height = 0.2\n"  # a name seen twice counts once
    path = tmp_path / "c.gcode"
    path.write_text(body, encoding="utf-8")
    assert read_settings(path, "gcode")["objects"] == 3
    path.write_text("G28\n; layer_height = 0.2\n", encoding="utf-8")
    assert read_settings(path, "gcode")["objects"] is None
    # objects_info, where the slicer writes it, comes first.
    path.write_text(body + '; objects_info = {"objects":[{"name":"a"},{"name":"b"}]}\n', encoding="utf-8")
    assert read_settings(path, "gcode")["objects"] == 2


def test_a_source_with_no_printer_type_to_slice_for_says_so(tmp_path):
    """No printer of the project reports its nozzle (switched off, no contact): the drop says why nothing is
    sliced, and so does the part, instead of an empty file table."""
    from fastapi.testclient import TestClient

    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.web.app import create_app
    from tests.conftest import FAST, Services, csrf_of, login
    from tests.test_web_jobs import PRUSA

    svc = Services(str(tmp_path / "db.sqlite3"))
    svc.auth.create_user("ola", "operatør-passord-1", "operator")
    factory = AdapterFactory()
    manager = StatusManager([PRUSA], factory, backoff=FAST, watchdog_interval_s=0.05)
    factory.controls["core"].set_initial(state=PrintState.IDLE, nozzle_diameter=0.4, errors=[], job_name=None)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    c = TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs))
    with c:
        Features(svc.db).set("projects", True, "admin")
        login(c, "ola", "operatør-passord-1")
        ps = jobs.projects
        ps._slicing = lambda: SimpleNamespace(enabled=True)  # slicing on; no printer given to the project
        pid = ps.create("Clips", user="ola")
        part = ps.add_part(pid, "Clip", 10, "ola")
        assert ps.project_types(pid) == []
        tok = csrf_of(c.get(f"/projects/{pid}?tab=parts").text)
        with open(_stl(tmp_path / "b.stl"), "rb") as b:
            r = c.post(f"/projects/{pid}/drop", data={"csrf": tok, "part": str(part), "material": "PETG"},
                       files=[("file", ("clip.stl", b, "application/octet-stream"))])
        assert r.status_code == 200 and ps.part(part)["source_file_id"]
        assert r.text.count("none of the project&#39;s printers reports its nozzle") == 2  # the flash and the part
        r = c.post(f"/projects/{pid}/slice", data={"csrf": tok, "part": str(part), "action": "types"})
        assert "none of the project&#39;s printers reports its nozzle" in r.text


# --- from test_projects_review.py: Projects: the findings of the code review of 2026-12-08 (Undo after a pull, what Undo puts back, a print the app


@anyio
async def test_two_parts_with_the_same_source_each_get_their_slice_job(clock, tmp_path):
    from app.features import Features
    from tests.fakes import files
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _with_slicing(e)
        Features(e.db).set("projects", True, "admin")
        pid = ps.create("Brackets", reference="PO-5", user="ola")
        a = ps.add_part(pid, "Left", 4, "ola")
        b = ps.add_part(pid, "Right", 4, "ola")
        ps.allocate(None, "printer", "p1", "ola")
        src = ps.upload_source(a, _stl(tmp_path / "bracket.stl"), "bracket.stl", "PETG", "ola")
        ps.set_material(b, "PETG", "ola")
        ps.set_source(b, src, "ola")
        ja, jb = ps.coverage(a)[0]["job"], ps.coverage(b)[0]["job"]
        assert ja and jb and ja["id"] != jb["id"]
        for n, job in enumerate((ja, jb)):
            res = e.svc.archive.add(files.bambu_3mf(tmp_path / f"r{n}.gcode.3mf", objects=2), f"r{n}.gcode.3mf", "slicer")
            e.db.execute("UPDATE slice_jobs SET state = 'done', result_id = ? WHERE id = ?", (res, job["id"]))
        ps.tick()
        assert ps.coverage(a)[0]["state"] == "awaiting" and ps.coverage(b)[0]["state"] == "awaiting"


def test_the_reference_help_is_tied_to_its_field_on_the_projects_page(tmp_path):
    """A1: the help for Reference stands under the row and a screen reader reads it with the field."""
    from tests.conftest import login
    c, jobs = _app(tmp_path)
    with c:
        login(c, "ola", "operatør-passord-1")
        page = c.get("/projects").text
        assert re.search(r'<input name="reference"[^>]*aria-describedby="ref-help"', page)
        assert 'id="ref-help"' in page


def test_a_very_long_encoded_name_does_not_hold_the_app():
    """Security review 2026-12-08: the old pattern took minutes on a long name of escapes."""
    import time
    name = "%41" * 200_000 + "%.gcode"
    start = time.monotonic()
    assert plain_name(name) == name
    assert plain_name("%41" * 300_000 + ".gcode") == "%41" * 300_000 + ".gcode"  # too long to decode: kept
    assert time.monotonic() - start < 1.0
    assert plain_name("a%20b.stl") == "a b.stl"




def test_printer_types_in_messages_use_the_languages_decimal_sign(tmp_path):
    """The types in "No approved file for: Prusa CORE One 0.4 mm" on Attention and on a project (final review of 1.0.12)."""
    from tests.conftest import login

    c, jobs = _app(tmp_path)
    with c:
        login(c, "ola", "operatør-passord-1")
        ps = jobs.projects
        pid = ps.create("Clips", user="ola")
        done = ps.add_part(pid, "Clip", 10, "ola")
        ps.add_part(pid, "Hook", 10, "ola")  # no file for the CORE One 0.4 mm
        f = ps.add_file(done, jobs.archive.add(files.bgcode(tmp_path / "c.bgcode", objects=2), "clip.bgcode", "ola"), "ola")
        ps.approve(f, "ola")
        ps.allocate(pid, "printer", "core", "ola")
        ps.activate(pid, "ola")
        assert "CORE One 0.4 mm" in c.get("/attention").text
        c.get("/lang/nb")
        assert "CORE One 0,4 mm" in c.get("/attention").text
        assert "CORE One 0,4 mm" in c.get(f"/projects/{pid}?tab=parts").text
        assert "CORE One 0,4 mm" in c.get(f"/projects/{pid}?tab=overview").text
