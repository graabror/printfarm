"""A project part's own process profile (docs/features/projects.md, "Slicer settings"): used as it is where it
fits, its settings carried over to the type's own profile elsewhere, and a change slices the part again.

The slicing service runs in the process with a fake slicer; the printers are simulated.
"""
from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
from pathlib import Path

import httpx
import pytest

from app.db import Database
from app.domain import projects as P
from app.domain.archive import Archive
from app.domain.slicing import SliceService, SlicerClient, SlicerConfig
from app.features import Features
from tests.fakes import files
from tests.test_background_queue import Farm
from tests.test_projects import _stl, _with_slicing
from tests.test_slicer_service import _profiles
from tests.test_slicing_app import FAKE_COPY

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "slicer"))
from printfarm_slicer.orca import transfer  # noqa: E402
from printfarm_slicer.server import create_app as slicer_app  # noqa: E402

anyio = pytest.mark.anyio
FINE_A1 = "0.12mm Fine @BBL A1"


def test_settings_carried_over_stay_within_the_nozzle():
    chosen = {"name": "x", "layer_height": "0.08", "wall_loops": "4", "sparse_infill_density": "40%",
              "outer_wall_speed": "30", "line_width": "0.62"}
    process = {"name": "y", "layer_height": "0.2", "wall_loops": "2", "sparse_infill_density": "15%",
               "outer_wall_speed": "200", "line_width": "0.42"}
    moved = transfer(chosen, process, {"min_layer_height": ["0.12"], "max_layer_height": ["0.42"]})
    assert moved == {"layer_height": "0.12", "wall_loops": "4", "sparse_infill_density": "40%"}
    # Speeds and line widths stay the type's own.
    assert process["outer_wall_speed"] == "200" and process["line_width"] == "0.42"
    assert process["layer_height"] == "0.12"


async def _run(svc, jid):
    for _ in range(60):
        await svc.tick()
        if svc.get(jid)["state"] in ("done", "failed"):
            break
        await asyncio.sleep(0.05)
    return svc.get(jid)


@anyio
async def test_a_chosen_profile_is_used_as_it_is_or_carried_over(tmp_path):
    roots = _profiles(tmp_path)
    (roots / "BBL" / "process" / f"{FINE_A1}.json").write_text(json.dumps({
        "name": FINE_A1, "inherits": "proc_base", "instantiation": "true", "layer_height": "0.12",
        "wall_loops": "4", "compatible_printers": ["Bambu Lab A1 0.4 nozzle"]}))
    result = files.bambu_3mf(tmp_path / "done.gcode.3mf", model_id="C12", nozzle="0.4", filaments=["PETG"])
    fake = tmp_path / "orca-slicer"
    fake.write_text(FAKE_COPY.replace("#!/usr/bin/env python3", "#!" + sys.executable))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    os.environ["FAKE_RESULT"] = str(result)
    os.environ["PRINTFARM_SLICER_DATADIR"] = str(tmp_path / "dd")
    sapp = slicer_app(binary=fake, profile_roots=[roots], key="k", vendors=["BBL"], user_profiles=tmp_path / "own")
    db = Database(str(tmp_path / "db.sqlite3"))
    archive = Archive(db, tmp_path / "files", max_file_bytes=10 ** 9)
    async with sapp.router.lifespan_context(sapp):
        client = SlicerClient(SlicerConfig("http://slicer", "k"), transport=httpx.ASGITransport(app=sapp))
        svc = SliceService(db, archive, client, vendor_of=lambda m: "bambu")
        src = archive.add(_stl(tmp_path / "cube.stl"), "cube.stl", "ola")
        # A profile for another printer type: the P1S's own profile, with the chosen settings carried over.
        job = await _run(svc, svc.create(src, model="P1S", nozzle=0.4, material="PETG", user="ola",
                                         process_from=FINE_A1))
        assert job["state"] == "done", job
        assert job["process_profile"] == "0.20mm Standard @BBL X1C" and job["process_from"] == FINE_A1
        info = json.loads(archive.get(job["result_id"])["slice_info"])
        assert info["process_from"] == FINE_A1 and info["transferred"] == {"layer_height": "0.12", "wall_loops": "4"}
        # A profile that fits the printer: used as it is, nothing carried over.
        job = await _run(svc, svc.create(src, model="P1S", nozzle=0.4, material="PETG", user="ola",
                                         process_from="0.20mm Standard @BBL X1C"))
        assert job["state"] == "done" and job["process_profile"] == "0.20mm Standard @BBL X1C"
        assert "process_from" not in json.loads(archive.get(job["result_id"])["slice_info"])
        # A profile the slicer does not have: a clear reason.
        job = await _run(svc, svc.create(src, model="P1S", nozzle=0.4, material="PETG", user="ola",
                                         process_from="0.28mm Gone @BBL A1"))
        assert job["state"] == "failed" and job["error"] == "process_from_missing"


@anyio
async def test_an_old_slicing_service_that_ignores_the_choice_fails_clearly(tmp_path):
    db = Database(str(tmp_path / "db.sqlite3"))
    archive = Archive(db, tmp_path / "files", max_file_bytes=10 ** 9)
    names = {"machine": ["Bambu Lab P1S 0.4 nozzle"], "process": ["0.20mm Standard @BBL X1C"],
             "filament": ["Bambu PLA Basic @BBL X1C"]}
    sent = {}

    async def handler(request):
        if request.url.path == "/profiles":
            return httpx.Response(200, json={"names": names[request.url.params["kind"]], "user": []})
        if request.method == "POST":
            sent["body"] = (await request.aread()).decode("latin-1")
            return httpx.Response(202, json={"id": "r1"})
        return httpx.Response(200, json={"state": "done", "result_name": "x.gcode.3mf", "info": {}})
    client = SlicerClient(SlicerConfig("http://slicer", "k"), transport=httpx.MockTransport(handler))
    svc = SliceService(db, archive, client, vendor_of=lambda m: "bambu")
    src = archive.add(_stl(tmp_path / "cube.stl"), "cube.stl", "ola")
    jid = svc.create(src, model="P1S", nozzle=0.4, material="PLA", user="ola", process_from=FINE_A1)
    await svc.tick()
    assert "process_from" in sent["body"] and FINE_A1 in sent["body"]
    await svc.tick()
    job = svc.get(jid)
    assert job["state"] == "failed" and job["error"] == "slicer_too_old" and job["result_id"] is None


def test_a_chosen_profile_wins_over_a_source_3mf_and_is_its_own_job(tmp_path):
    import zipfile
    db = Database(str(tmp_path / "db.sqlite3"))
    archive = Archive(db, tmp_path / "files", max_file_bytes=10 ** 9)
    sl = SliceService(db, archive, SlicerClient(SlicerConfig("http://slicer", "k"),
                                                transport=httpx.MockTransport(lambda r: httpx.Response(503))),
                      vendor_of=lambda m: "bambu")
    p = tmp_path / "lid.3mf"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("3D/3dmodel.model", "<model/>")
        z.writestr("Metadata/project_settings.config", json.dumps({"printer_model": "Bambu Lab P1S",
                                                                   "layer_height": "0.16"}))
    src = archive.add(p, "lid.3mf", "ola")
    plain = sl.create(src, model="P1S", nozzle=0.4, material="PLA", user="ola")
    chosen = sl.create(src, model="P1S", nozzle=0.4, material="PLA", user="ola", process_from=FINE_A1)
    assert sl.get(plain)["keep_project"] == 1  # no choice: the 3MF's own settings, as before
    assert chosen != plain and sl.get(chosen)["keep_project"] == 0 and sl.get(chosen)["process_from"] == FINE_A1
    assert sl.create(src, model="P1S", nozzle=0.4, material="PLA", user="ola", process_from=FINE_A1) == chosen


def _done(e, tmp_path, job_id, name, layer="0.2"):
    res = e.svc.archive.add(files.bambu_3mf(tmp_path / name, objects=2, settings={
        "layer_height": layer, "wall_loops": "2", "sparse_infill_density": "15%", "enable_support": "0"}),
        name, "slicer")
    e.db.execute("UPDATE slice_jobs SET state = 'done', result_id = ? WHERE id = ?", (res, job_id))
    return res


@anyio
async def test_changing_the_profile_slices_again_and_the_approved_file_keeps_working(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _with_slicing(e)
        Features(e.db).set("projects", True, "admin")
        pid = ps.create("Brackets", reference="PO-3", user="ola")
        part = ps.add_part(pid, "Bracket", 8, "ola")
        ps.allocate(None, "printer", "p1", "ola")
        ps.upload_source(part, _stl(tmp_path / "bracket.stl"), "bracket.stl", "PETG", "ola")
        [cov] = ps.coverage(part)
        assert cov["job"]["process_from"] is None  # nothing chosen: the defaults, as before
        _done(e, tmp_path, cov["job"]["id"], "v1.gcode.3mf")
        ps.tick()
        assert ps.approve_all_alike(part, "ola") == 1
        v1 = ps.coverage(part)[0]["approved"]

        assert ps.set_process(part, "0.20mm Strength @BBL X1C", "ola") == 1
        assert ps.set_process(part, "0.20mm Strength @BBL X1C", "ola") == 0  # unchanged: nothing to do
        [cov] = ps.coverage(part)
        first = cov["job"]
        assert cov["state"] == "slicing" and first["process_from"] == "0.20mm Strength @BBL X1C"
        assert ps.approved_files(part)[0]["id"] == v1["id"]  # works until the new version is approved

        # Changed again before the first one is done: the first result is not used.
        assert ps.set_process(part, FINE_A1, "ola") == 1
        second = ps.coverage(part)[0]["job"]
        _done(e, tmp_path, first["id"], "v2.gcode.3mf")
        ps.tick()
        assert ps.coverage(part)[0]["state"] == "slicing"
        assert not [f for f in ps.files(part) if f["state"] == "awaiting"]
        _done(e, tmp_path, second["id"], "v3.gcode.3mf", layer="0.12")
        ps.tick()
        [cov] = ps.coverage(part)
        assert cov["state"] == "awaiting" and cov["approved"]["id"] == v1["id"]
        [row] = [r for r in ps.approval_rows(part) if r["state"] == "awaiting"]
        assert row["process_from"] == FINE_A1 and row["diff"] == {"layer_height"}

        # Back to the defaults: sliced again without a chosen profile.
        assert ps.set_process(part, "", "ola") == 1
        assert ps.part(part)["process_profile"] is None and ps.coverage(part)[0]["job"]["process_from"] is None
        with pytest.raises(P.ProjectError):
            ps.set_process(part, "bad\nname", "ola")


def test_the_part_page_folds_the_slicer_settings_away_and_saves_a_choice(tmp_path):
    from fastapi.testclient import TestClient

    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.domain.status import PrintState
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
    names = {"machine": ["Prusa CORE One 0.4 nozzle"], "process": ["0.20mm SPEED @COREONE 0.4",
                                                                   "0.15mm STRUCTURAL @COREONE 0.4"]}

    def handler(request):
        return httpx.Response(200, json={"names": names.get(request.url.params["kind"], []), "user": []})
    slicer = SlicerClient(SlicerConfig("http://slicer", "k"), transport=httpx.MockTransport(handler))
    c = TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs, slicer=slicer))
    with c:
        Features(svc.db).set("projects", True, "admin")
        Features(svc.db).set("slicing", True, "admin")
        login(c, "ola", "operatør-passord-1")
        ps = jobs.projects
        pid = ps.create("Clips", user="ola")
        part = ps.add_part(pid, "Clip", 10, "ola")
        ps.allocate(None, "printer", "core", "ola")
        page = c.get(f"/projects/{pid}?tab=parts").text
        assert '<details class="proj-slicer" >' in page  # closed by default
        assert "Print quality: Default" in page and 'name="quality" value="strong"' in page
        # Advanced lists only the CORE One's own profiles, and the slicer's choice per intent is shown.
        assert "0.15mm STRUCTURAL @COREONE 0.4" in page and 'data-q-strong="0.15mm STRUCTURAL' not in page
        core = ps.coverage(part)[0]
        r = c.post(f"/projects/{pid}/slice", data={"csrf": csrf_of(page), "part": str(part), "action": "process",
                                                   "quality": "strong", "adj_wall_loops": "5",
                                                   "tkey_0": core["key"], "tnoz_0": str(core["nozzle"]), "tproc_0": ""})
        assert r.status_code == 200
        pt = ps.part(part)
        assert pt["quality"] == "strong" and json.loads(pt["adjust"]) == {"wall_loops": 5}
        assert pt["process_profile"] is None and ps.type_processes(part) == {}
        page = c.get(f"/projects/{pid}?tab=parts").text
        assert "Print quality: Strong · 1 changed" in page and 'name="adj_wall_loops" min="1" max="20" value="5"' in page
        r = c.post(f"/projects/{pid}/slice", data={
            "csrf": csrf_of(page), "part": str(part), "action": "process", "quality": "strong", "adj_wall_loops": "5",
            "tkey_0": core["key"], "tnoz_0": str(core["nozzle"]), "tproc_0": "0.20mm SPEED @COREONE 0.4"})
        assert r.status_code == 200 and list(ps.type_processes(part).values()) == ["0.20mm SPEED @COREONE 0.4"]
        page = c.get(f"/projects/{pid}?tab=parts").text
        assert "own profile on some types" in page and 'value="0.20mm SPEED @COREONE 0.4" selected' in page
        r = c.post(f"/projects/{pid}/slice", data={"csrf": csrf_of(page), "part": str(part), "action": "process",
                                                   "quality": "strong", "adj_wall_loops": "99"})
        assert "Check the value: Walls." in r.text and json.loads(ps.part(part)["adjust"]) == {"wall_loops": 5}
        # Review N1, L2 and N2: walls with a decimal, a layer height too thick for the 0.4 nozzle, and a nozzle that
        # is not a number are refused with a message, and nothing is changed.
        for data, text in (({"adj_wall_loops": "2.7"}, "Check the value: Walls."),
                           ({"adj_layer_height": "0.9"}, "Layer height must be 0.08–0.3 mm for the nozzles in use."),
                           ({"tkey_0": core["key"], "tnoz_0": "abc", "tproc_0": ""},
                            "No printer of that type works for the project.")):
            r = c.post(f"/projects/{pid}/slice", data={"csrf": csrf_of(page), "part": str(part), "action": "process",
                                                       "quality": "fast", **data})
            assert r.status_code == 200 and text in r.text and ps.part(part)["quality"] == "strong", (data, r.status_code)
        r = c.post(f"/projects/{pid}/slice", data={"csrf": csrf_of(page), "part": str(part), "action": "process",
                                                   "quality": "strong", "adj_wall_loops": "5", "adj_layer_height": "0.2"})
        assert json.loads(ps.part(part)["adjust"]) == {"layer_height": 0.2, "wall_loops": 5}
        r = c.post(f"/projects/{pid}/slice", data={"csrf": csrf_of(page), "part": str(part), "action": "process",
                                                   "quality": "strong", "adj_wall_loops": "5"})
        r = c.post(f"/projects/{pid}/state", data={"csrf": csrf_of(page), "action": "copy", "with_slicer": "1"})
        new = max(x["id"] for x in ps.list())
        copied = ps.parts(new)[0]
        assert copied["quality"] == "strong" and json.loads(copied["adjust"]) == {"wall_loops": 5}
        assert list(ps.type_processes(copied["id"]).values()) == ["0.20mm SPEED @COREONE 0.4"]
        assert copied["material"] is None


@anyio
async def test_an_own_profile_per_type_wins_and_a_copy_takes_what_is_ticked(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _with_slicing(e)
        Features(e.db).set("projects", True, "admin")
        pid = ps.create("Brackets", reference="PO-4", user="ola")
        part = ps.add_part(pid, "Bracket", 8, "ola")
        ps.allocate(None, "printer", "p1", "ola")
        ps.upload_source(part, _stl(tmp_path / "bracket.stl"), "bracket.stl", "PETG", "ola")
        [cov] = ps.coverage(part)
        typ = (cov["key"], cov["nozzle"])
        assert ps.set_process(part, FINE_A1, "ola") == 1
        # Own profile for the type: sliced again with it; the part's profile stays for the other types.
        assert ps.set_process(part, FINE_A1, "ola", {typ: "0.16mm Optimal @BBL X1C"}) == 1
        assert ps.coverage(part)[0]["job"]["process_from"] == "0.16mm Optimal @BBL X1C"
        assert ps.set_process(part, "0.24mm Draft @BBL A1", "ola") == 0  # the type keeps its own profile
        assert ps.set_process(part, "0.24mm Draft @BBL A1", "ola", {typ: "0.16mm Optimal @BBL X1C"}) == 0
        # The tick taken off: the type gets the part's profile again.
        assert ps.set_process(part, "0.24mm Draft @BBL A1", "ola", {}) == 1
        assert ps.coverage(part)[0]["job"]["process_from"] == "0.24mm Draft @BBL A1"
        ps.set_process(part, "0.24mm Draft @BBL A1", "ola", {typ: "0.16mm Optimal @BBL X1C"})

        both = ps.parts(ps.copy(pid, "ola", source=True, material=True, slicer=True))[0]
        assert both["source_file_id"] == ps.part(part)["source_file_id"] and both["material"] == "PETG"
        assert both["process_profile"] == "0.24mm Draft @BBL A1"
        assert ps.type_processes(both["id"]) == {(typ[0], round(typ[1], 2)): "0.16mm Optimal @BBL X1C"}
        assert ps.coverage(both["id"])[0]["job"] is None  # nothing sliced until asked for
        only = ps.parts(ps.copy(pid, "ola", material=True))[0]
        assert only["material"] == "PETG" and only["source_file_id"] is None and only["process_profile"] is None
        assert ps.type_processes(only["id"]) == {}
