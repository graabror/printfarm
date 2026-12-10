"""Projects, phase 1 (docs/features/projects.md, design docs/design/projects.md): parts with a target count, a
ready printer pulls one plate, one tap clears it with a verdict, the count is read from the plates.

All against simulated printers.
"""
from __future__ import annotations

import pytest

from app.domain import jobs as J
from app.domain import projects as P
from app.domain.status import PrintState
from app.features import Features
from tests.conftest import VIEWER_PW, wait_until
from tests.fakes import files
from tests.test_background_queue import Farm

anyio = pytest.mark.anyio


@pytest.fixture(autouse=True)
def _no_undo_wait(monkeypatch):
    monkeypatch.setattr(P, "UNDO_S", 0.0)
    monkeypatch.setattr(P, "UNDO_GRACE_S", 0.5)  # an Undo right after still counts; the grace: test_projects_clearing


def _project(e, *, target=4, per_plate=2, name="Brackets", reference="PO-1", priority="medium", printers=("p1",),
             pool=False):
    ps = e.svc.projects
    Features(e.db).set("projects", True, "admin")
    pid = ps.create(name, reference=reference, priority=priority, user="ola")
    part = ps.add_part(pid, "Bracket", target, "ola")
    pf = ps.add_file(part, e.file(), "ola")
    ps.set_per_plate(pf, per_plate, "ola")
    ps.approve(pf, "ola")
    for p in printers:
        ps.allocate(None if pool else pid, "printer", p, "ola")
    ps.activate(pid, "ola")
    return pid, part, pf


def _plate_jobs(e, printer):
    """The printer's jobs from sends, the oldest first."""
    return sorted((j for j in e.jobs() if j["printer_id"] == printer), key=lambda j: j["id"])


async def _print_one(e, printer, outcome=PrintState.FINISHED):
    """The plate on the printer starts and ends."""
    await wait_until(lambda: _plate_jobs(e, printer) and _plate_jobs(e, printer)[-1]["state"] == J.START_OBSERVED,
                     msg="started")
    jid = _plate_jobs(e, printer)[-1]["id"]
    e.f.controls[printer].push(state=outcome, job_name=e.m.view(printer)["fields"]["job_name"]["value"])
    await wait_until(lambda: e.svc.get(jid)["outcome"] is not None, msg="ended")
    e.svc.projects.tick()
    return jid


@anyio
async def test_a_ready_printer_pulls_a_plate_and_one_tap_counts_it(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        pid, part, pf = _project(e)
        assert e.svc.requests.tick() == 0 and e.jobs() == []  # not ready: nothing is pulled
        assert ps.tiles["p1"]["can_ready"]
        ps.clear("p1", None, "ola")  # Ready for projects
        await wait_until(lambda: _plate_jobs(e, "p1"), msg="pulled")
        assert ps.counts([part])[part] == {"good": 0, "progress": 2, "adjusted": 0}
        jid = await _print_one(e, "p1")
        assert ps.waiting_plate("p1").job_id == jid and ps.tiles["p1"]["clear"]["parts"] == 2
        assert [x["printer_id"] for x in ps.waiting_to_be_cleared()] == ["p1"]
        r = ps.clear("p1", "accepted", "ola")
        assert (r["verdict"], r["parts"]) == ("accepted", 2)
        assert ps.counts([part])[part]["good"] == 2
        assert ps._file(pf)["locked_at"]  # locked after the first Accepted plate
        await wait_until(lambda: len(_plate_jobs(e, "p1")) == 2, msg="next plate")
        await _print_one(e, "p1")
        ps.clear("p1", "accepted", "ola")
        assert ps.get(pid)["state"] == "done"
        e.svc.requests.tick()
        assert len(_plate_jobs(e, "p1")) == 2  # done: nothing more is pulled


@anyio
async def test_a_failed_print_is_rejected_by_itself_and_three_in_a_row_block_the_printer(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _, part, _ = _project(e, target=10)
        ps.clear("p1", None, "ola")
        for n in range(3):
            await wait_until(lambda: len(_plate_jobs(e, "p1")) == n + 1, msg=f"plate {n + 1}")
            await _print_one(e, "p1", PrintState.FAILED if n == 0 else PrintState.FINISHED)
            assert ps.waiting_plate("p1").auto_rejected is (n == 0)
            r = ps.clear("p1", "accepted" if n == 0 else "rejected", "ola")
            assert r["verdict"] == "rejected"  # a failed print stays Rejected, whatever was tapped
        assert (part, "p1") in ps.blocked()
        e.svc.requests.tick()
        assert len(_plate_jobs(e, "p1")) == 3 and ps.tiles["p1"]["blocked"]["part"] == "Bracket"
        ps.try_again(part, "p1", "ola")
        await wait_until(lambda: len(_plate_jobs(e, "p1")) == 4, msg="pulled again after Try again")


@anyio
async def test_undo_puts_the_plate_back_and_correction_on_the_job_page_changes_the_count(clock, tmp_path,
                                                                                          monkeypatch):
    monkeypatch.setattr(P, "UNDO_S", 60.0)
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _, part, pf = _project(e)
        ps.clear("p1", None, "ola")
        ps.db.execute("UPDATE printer_ready SET undo_until = '2000-01-01T00:00:00+00:00'")
        await wait_until(lambda: _plate_jobs(e, "p1"), msg="pulled")
        jid = await _print_one(e, "p1")
        ps.clear("p1", "accepted", "ola")
        assert ps.counts([part])[part]["good"] == 2 and ps._file(pf)["locked_at"]
        e.svc.requests.tick()
        assert len(_plate_jobs(e, "p1")) == 1  # within the undo window: nothing is pulled
        ps.undo("p1", "ola")
        assert ps.counts([part])[part]["good"] == 0 and ps.waiting_plate("p1").job_id == jid
        assert not ps._file(pf)["locked_at"]
        ps.clear("p1", "rejected", "ola")
        ps.correct(jid, "accepted", "kari")
        assert ps.counts([part])[part]["good"] == 2 and ps.plate_of_job(jid)["corrected_by"] == "kari"
        ps.adjust(part, -1, "one broke in the box", "kari")
        assert ps.counts([part])[part]["good"] == 1


@anyio
async def test_higher_priority_first_and_dedicated_printers_are_kept_from_ordinary_sends(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        low, low_part, _ = _project(e, name="Low", reference="", priority="low", printers=("p2",), pool=True)
        ps.clear("p2", None, "ola")
        await wait_until(lambda: _plate_jobs(e, "p2"), msg="low started")
        assert ps.get(low)["started_at"]
        high = ps.create("High", priority="high", user="ola")
        hp = ps.add_part(high, "Spare", 2, "ola")
        f = ps.add_file(hp, e.file(), "ola")
        ps.set_per_plate(f, 1, "ola")
        ps.approve(f, "ola")
        with pytest.raises(P.NeedsOrder):
            ps.activate(high, "ola")
        ps.activate(high, "ola", order="jump")
        ps.allocate(high, "printer", "p1", "ola")
        assert e.svc.requests.candidates({"kind": "model", "model": None, "racks": [], "printers": []}) == ["p3", "p1", "p2"]
        e.svc.requests.tick()
        assert "p1" not in e.svc.requests.candidates({"kind": "model", "model": None, "racks": [], "printers": []})
        assert [m.key for m in e.svc.requests.warnings("p1", e.svc.archive.get(e.file()))][-1] == "send.warn.dedicated"
        with pytest.raises(P.ProjectError):
            ps.allocate(low, "printer", "p1", "ola")  # one project per printer
        # p2 is in the pool: every active project, the high one first.
        assert [p["name"] for p in ps.projects_for("p2")] == ["High", "Low"]


@anyio
async def test_project_files_live_in_the_archive_under_projects_reference_part(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        a = e.svc.archive
        fid = e.file()
        pid = ps.create("Brackets", reference="PO-7/2", user="ola")
        part = ps.add_part(pid, "Bracket", 4, "ola")
        ps.add_file(part, fid, "ola")
        path = [f["name"] for f in a.path(a.get(fid)["folder_id"])]
        assert path == ["projects", "PO-7-2", "Bracket"]
        assert a.get(fid)["original_name"] == "Lokk.gcode.3mf"  # the name stays
        ps.update(pid, name="Brackets", reference="PO-8", note="", priority="medium", user="ola")
        ps.update_part(part, "Bracket left", 4, "ola")
        assert [f["name"] for f in a.path(a.get(fid)["folder_id"])] == ["projects", "PO-8", "Bracket left"]
        copy = ps.copy(pid, "ola")
        cpart = ps.parts(copy)[0]["id"]
        assert ps.files(cpart)[0]["file_id"] == fid and a.get(fid)["folder_id"] == ps.parts(pid)[0]["folder_id"]
        assert a.folder(ps.part_folder(cpart, "ola"))["name"] == "Bracket left"
        assert ps.get(copy)["name"] == "Brackets (2)" and ps.get(copy)["reference"] == ""  # a new order
        assert a.folder(ps.project_folder(copy, "ola"))["name"] == "Brackets (2)"
        assert ps.get(ps.copy(pid, "ola"))["name"] == "Brackets (3)"


def test_the_feature_is_off_by_default(tmp_path):
    from app.db import Database
    assert Features(Database(str(tmp_path / "db.sqlite3"))).on("projects") is False


def test_the_pages_work_for_an_operator_and_are_hidden_when_switched_off(tmp_path, monkeypatch):
    """The Projects pages, a project from draft to active, and the Attention list, through the web app."""
    monkeypatch.setattr(P, "UNDO_S", 60.0)  # the Undo below comes within its window, not by the grace
    from fastapi.testclient import TestClient

    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.web.app import create_app
    from tests.conftest import FAST, Services, csrf_of, login
    from tests.fakes import files
    from app.adapters.registry import AdapterFactory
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
        login(c, "ola", "operatør-passord-1")
        assert c.get("/projects").status_code == 404  # off by default
        Features(svc.db).set("projects", True, "admin")
        page = c.get("/projects")
        assert page.status_code == 200 and 'href="/projects"' in page.text
        tok = csrf_of(page.text)
        r = c.post("/projects/new", data={"csrf": tok, "name": "Brackets", "reference": "PO-9", "priority": "high"},
                   follow_redirects=False)
        pid = int(r.headers["location"].rsplit("/", 1)[1])
        c.post(f"/projects/{pid}/parts", data={"csrf": tok, "action": "add", "name": "Bracket", "target": "10"})
        part = jobs.projects.parts(pid)[0]["id"]
        with open(files.bgcode(tmp_path / "b.bgcode"), "rb") as f:
            c.post(f"/projects/{pid}/upload", data={"csrf": tok, "part": str(part)},
                   files={"file": ("bracket.bgcode", f, "application/octet-stream")})
        pf = jobs.projects.files(part)[0]
        assert pf["type"].endswith("0.4 mm") and pf["state"] == "awaiting"
        # A draft opened without ?tab (as after Create and Copy) opens on Parts and files with its approval table.
        draft = c.get(f"/projects/{pid}").text
        assert 'href="/files/%d">bracket.bgcode</a>' % pf["file_id"] in draft and 'data-label=' in draft
        c.post(f"/projects/{pid}/files", data={"csrf": tok, "action": "approve", "file": str(pf["id"]), "per_plate": "3"})
        c.post(f"/projects/{pid}/printers", data={"csrf": tok, "sel": "printer|core"})
        c.post(f"/projects/{pid}/state", data={"csrf": tok, "action": "activate"})
        assert jobs.projects.get(pid)["state"] == "active"
        page = c.get(f"/projects/{pid}").text
        assert "PO-9" in page and 'aria-current="page">Overview' in page and "0 of 10" in page
        assert "bracket.bgcode" in c.get(f"/projects/{pid}?tab=parts").text
        for tab in ("printers", "plates"):
            assert c.get(f"/projects/{pid}?tab={tab}").status_code == 200
        assert c.get("/attention").status_code == 200
        assert c.get(f"/projects/{pid}/plates.csv").status_code == 200
        assert c.get(f"/projects/{pid}/plates.csv?verdict=accepted&part={part}").status_code == 200
        assert c.get(f"/projects/{pid}?tab=plates&verdict=open&printer=core").status_code == 200
        assert c.get("/api/projects/wall").json()["projects"][0]["name"] == "Brackets"
        assert "projwall.js" in c.get("/").text  # Active projects, a panel of Full screen
        h = {"x-csrf-token": tok}
        assert c.post("/api/projects/clear", json={"printer": "core", "verdict": None}, headers=h).json()["ok"] is True
        u = c.post("/api/projects/undo", json={"ids": ["core"]}, headers=h).json()
        assert u["ok"] is True and u["message"] == "Undone: 1 plate is waiting again."  # not "1 undone."
        c.cookies.clear()
        login(c, "leser", VIEWER_PW)
        assert c.get(f"/projects/{pid}").status_code == 200  # a viewer sees the progress
        assert c.post("/api/projects/clear", json={"printer": "core"}, headers={"x-csrf-token": csrf_of(
            c.get("/projects").text)}).status_code == 403


@anyio
async def test_the_door_and_the_tap_release_the_printer_the_same_way(clock, tmp_path):
    """A release made before the tap (by the door) comes back when the tap is undone."""
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _project(e)
        ps.clear("p1", None, "ola")
        await wait_until(lambda: _plate_jobs(e, "p1"), msg="pulled")
        jid = await _print_one(e, "p1", PrintState.FAILED)
        e.db.execute("UPDATE jobs SET released_by = 'door' WHERE id = ?", (jid,))  # the door released it first
        ps.clear("p1", "rejected", "ola")
        assert e.svc.get(jid)["released_by"] == "ola"
        ps.db.execute("UPDATE printer_ready SET undo_until = '2999-01-01T00:00:00+00:00'")
        ps.undo("p1", "ola")
        assert e.svc.get(jid)["released_by"] == "door"  # the door's release is not taken back


@anyio
async def test_a_restart_on_the_printer_counts_the_finished_plate_and_follows_the_new_one(clock, tmp_path):
    """A and B (operator 2026-12-08): the plate nobody cleared is Accepted as assumed, and the same file started
    again on the printer's screen becomes a plate of its own, in progress at once."""
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _, part, pf = _project(e, target=10)
        ps.clear("p1", None, "ola")
        await wait_until(lambda: _plate_jobs(e, "p1"), msg="pulled")
        jid = await _print_one(e, "p1")
        name = e.m.view("p1")["fields"]["job_name"]["value"]
        e.f.controls["p1"].push(state=PrintState.PRINTING, job_name=name)  # started again on the printer
        await wait_until(lambda: e.m.view("p1")["fields"]["state"]["value"] == "PRINTING", msg="printing")
        ps.tick()
        old = ps.plate_of_job(jid)
        assert (old["verdict"], old["verdict_auto"], old["cleared_by"]) == ("accepted", 1, "system")
        new = [p for p in ps.plates(ps.part(part)["project_id"]) if p["job_id"] != jid]
        assert len(new) == 1 and new[0]["started_at"] and new[0]["verdict"] is None
        assert ps.counts([part])[part] == {"good": 2, "progress": 2, "adjusted": 0}
        ps.tick()
        assert len(ps.plates(ps.part(part)["project_id"])) == 2  # adopted once
        e.f.controls["p1"].push(state=PrintState.FINISHED, job_name=name)
        await wait_until(lambda: e.svc.get(new[0]["job_id"])["outcome"] == "FINISHED", msg="adopted ended")
        ps.tick()
        assert ps.waiting_plate("p1").job_id == new[0]["job_id"]
        ps.clear("p1", "accepted", "ola")
        assert ps.counts([part])[part]["good"] == 4


@anyio
async def test_a_restart_with_another_file_assumes_accepted_but_adopts_nothing(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        pid, part, _ = _project(e, target=10)
        ps.clear("p1", None, "ola")
        await wait_until(lambda: _plate_jobs(e, "p1"), msg="pulled")
        jid = await _print_one(e, "p1", PrintState.FAILED)
        e.f.controls["p1"].push(state=PrintState.PRINTING, job_name="something_else.gcode.3mf")
        await wait_until(lambda: e.m.view("p1")["fields"]["state"]["value"] == "PRINTING", msg="printing")
        ps.tick()
        assert ps.plate_of_job(jid)["verdict"] == "rejected"  # a failed print stays Rejected
        assert len(ps.plates(pid)) == 1 and ps.counts([part])[part]["good"] == 0


@anyio
async def test_the_overview_reads_its_numbers_from_the_plates(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        pid, part, _ = _project(e, target=10)
        ps.clear("p1", None, "ola")
        for n, (outcome, verdict) in enumerate(((PrintState.FINISHED, "accepted"), (PrintState.FAILED, None),
                                                 (PrintState.FINISHED, "rejected"))):
            await wait_until(lambda: len(_plate_jobs(e, "p1")) == n + 1, msg=f"plate {n + 1}")
            await _print_one(e, "p1", outcome)
            ps.clear("p1", verdict, "ola")
        await wait_until(lambda: len(_plate_jobs(e, "p1")) == 4, msg="plate 4")
        ov = ps.overview(pid)
        assert (ov["target"], ov["good"], ov["progress"], ov["left"]) == (10, 2, 2, 6)
        assert (ov["plates_judged"], ov["plates_rejected"], ov["plates_auto"], ov["rejected_pct"]) == (3, 2, 1, 67)
        assert ov["last24"] == 2 and ov["per_day"][-1] == {"date": ov["per_day"][-1]["date"], "accepted": 2,
                                                            "rejected": 4, "today": True}
        assert ov["worst_printers"][0]["printer_id"] == "p1" and ov["worst_printers"][0]["rejected"] == 2
        assert ov["parts"][0]["rejected_pct"] == 67 and ov["reserved"] == 1
        assert ov["now"]["printing"] + ov["now"]["idle"] + ov["now"]["to_clear"] >= 1


# --- phase 2: a source file, automatic slicing and the approval table ---------------------------------------
def _with_slicing(e):
    import httpx

    from app.domain.slicing import SlicerClient, SlicerConfig, SliceService

    def down(request):
        raise httpx.ConnectError("down")
    e.svc.slicing = SliceService(e.db, e.svc.archive, SlicerClient(SlicerConfig("http://slicer", "k"),
                                                                      transport=httpx.MockTransport(down)),
                                 vendor_of=lambda m: "bambu", audit=lambda *a: None)
    return e.svc.slicing


def _stl(path):
    import struct
    path.write_bytes(b"\0" * 80 + struct.pack("<I", 0))
    return path


@anyio
async def test_a_source_file_is_sliced_for_the_project_types_and_the_result_awaits_approval(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        sl = _with_slicing(e)
        Features(e.db).set("projects", True, "admin")
        pid = ps.create("Brackets", reference="PO-2", user="ola")
        part = ps.add_part(pid, "Bracket", 8, "ola")
        ps.allocate(None, "printer", "p1", "ola")
        ps.allocate(None, "printer", "p2", "ola")
        with pytest.raises(P.ProjectError):  # finished G-code is not a source: it covers its own type only
            ps.upload_source(part, files.bgcode(tmp_path / "x.bgcode"), "x.bgcode", "PETG", "ola")
        ps.upload_source(part, _stl(tmp_path / "bracket.stl"), "bracket.stl", "PETG", "ola")
        [cov] = ps.coverage(part)  # p1 and p2 are one type
        assert cov["state"] == "slicing" and len(cov["printers"]) == 2 and ps.part(part)["material"] == "PETG"
        assert ps.slice_types(part, "ola") == 0  # no second slicing while one is under way
        job = cov["job"]
        res = e.svc.archive.add(files.bambu_3mf(tmp_path / "r.gcode.3mf", objects=4, settings={
            "layer_height": "0.2", "wall_loops": "2", "sparse_infill_density": "15%", "enable_support": "0"}),
            "bracket_P1S.gcode.3mf", "slicer")
        e.db.execute("UPDATE slice_jobs SET state = 'done', result_id = ? WHERE id = ?", (res, job["id"]))
        ps.tick()
        [cov] = ps.coverage(part)
        assert cov["state"] == "awaiting" and cov["awaiting"]["parts_per_plate"] == 4  # from the file's objects
        [row] = ps.approval_rows(part)
        assert row["origin"] == "sliced" and row["settings"]["walls"] == 2 and row["alike"]
        assert ps.approve_all_alike(part, "ola") == 1 and ps.coverage(part)[0]["state"] == "approved"
        folder = [f["name"] for f in e.svc.archive.path(e.svc.archive.get(res)["folder_id"])]
        assert folder == ["projects", "PO-2", "Bracket"]
        # A sliced file of another type with another layer height: flagged, and not approved by "all alike".
        other = ps.add_file(part, e.svc.archive.add(files.bgcode(tmp_path / "o.bgcode", settings={
            "layer_height": "0.3", "perimeters": "2", "fill_density": "15%", "support_material": "0"}, objects=4),
            "bracket_core.bgcode", "ola"), "ola")
        rows = {r["id"]: r for r in ps.approval_rows(part)}
        assert rows[other]["diff"] == {"layer_height"}
        assert ps.approve_all_alike(part, "ola") == 0
        del sl


def test_a_source_3mf_keeps_its_own_settings_for_the_same_brand(tmp_path):
    """Operator 2026-12-08: the slicer settings follow the source file where it can."""
    import json
    import zipfile

    import httpx

    from app.db import Database
    from app.domain.archive import Archive
    from app.domain.slicing import SlicerClient, SlicerConfig, SliceService
    db = Database(str(tmp_path / "db.sqlite3"))
    archive = Archive(db, tmp_path / "files", max_file_bytes=10 ** 9)
    sl = SliceService(db, archive, SlicerClient(SlicerConfig("http://slicer", "k"),
                                                transport=httpx.MockTransport(lambda r: httpx.Response(503))),
                      vendor_of=lambda m: "bambu" if m.startswith("P") else "prusa")

    def project(name, cfg):
        p = tmp_path / name
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("3D/3dmodel.model", "<model/>")
            if cfg is not None:
                z.writestr("Metadata/project_settings.config", json.dumps(cfg))
        return archive.get(archive.add(p, name, "ola"))

    bambu = project("lid.3mf", {"printer_model": "Bambu Lab P1S", "layer_height": "0.16", "wall_loops": "3"})
    plain = project("plain.3mf", None)
    assert sl._keep_project(bambu, "P1S") is True  # same brand: the project's own process settings
    assert sl._keep_project(bambu, "CORE One") is False  # another brand: the printer's own profile
    assert sl._keep_project(plain, "P1S") is False  # no settings in the file


def test_several_files_dropped_on_a_part_are_sorted_by_kind(tmp_path):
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
        pid = ps.create("Clips", user="ola")
        part = ps.add_part(pid, "Clip", 10, "ola")
        tok = csrf_of(c.get(f"/projects/{pid}?tab=parts").text)
        with open(files.bgcode(tmp_path / "a.bgcode"), "rb") as a, open(_stl(tmp_path / "b.stl"), "rb") as b:
            r = c.post(f"/projects/{pid}/drop", data={"csrf": tok, "part": str(part), "material": "PETG"},
                       files=[("file", ("clip_core.bgcode", a, "application/octet-stream")),
                              ("file", ("clip.stl", b, "application/octet-stream"))])
        assert r.status_code == 200
        assert [f["name"] for f in ps.files(part)] == ["clip_core.bgcode"]  # the G-code is added for its type
        assert ps.part(part)["source_file_id"] is None  # no slicer here: the source is refused with the reason
        page = c.get(f"/projects/{pid}?tab=parts").text
        assert "data-drop-submit" in page and "Drag files here" in page


@anyio
async def test_the_forecast_the_plate_filters_and_the_wall_band(clock, tmp_path):
    """Phase 3: earliest = every printer busy with the fastest file; at today's pace = the last 24 hours."""
    from datetime import datetime, timezone
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        pid, part, _ = _project(e, target=10)  # p1 reserved, 2 parts per plate, the file says 600 s
        fc = ps.forecast(pid)
        left = (datetime.fromisoformat(fc["earliest"]) - datetime.now(timezone.utc)).total_seconds()
        assert 2990 <= left <= 3010 and fc["pace"] is None  # 10 parts at 2 per 600 s; no pace yet
        ps.clear("p1", None, "ola")
        await wait_until(lambda: _plate_jobs(e, "p1"), msg="pulled")
        await _print_one(e, "p1")
        ps.clear("p1", "accepted", "ola")
        fc = ps.forecast(pid)
        pace = (datetime.fromisoformat(fc["pace"]) - datetime.now(timezone.utc)).total_seconds()
        assert abs(pace - 8 / (2 / 86400)) < 60  # 8 left at 2 a day
        assert [p["verdict"] for p in ps.plates(pid, verdict="accepted")] == ["accepted"]
        assert ps.plates(pid, verdict="rejected") == [] and ps.plates(pid, printer="p2") == []
        c = ps.card(pid)
        assert (c["name"], c["good"], c["target"], c["pct_good"]) == ("Brackets", 2, 10, 20.0) and c["done_about"]
