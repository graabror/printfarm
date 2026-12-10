"""Feedback #36: a part takes a file that is already in the archive ("Choose from the archive")."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.adapters.registry import AdapterFactory
from app.domain.jobs import JobService, JobServiceConfig
from app.domain.manager import StatusManager
from app.domain.status import PrintState
from app.features import Features
from app.web.app import create_app
from tests.conftest import FAST, Services, csrf_of, login
from tests.fakes import files
from tests.test_projects import _stl
from tests.test_web_jobs import PRUSA


def _app(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    svc.auth.create_user("ola", "operatør-passord-1", "operator")
    svc.auth.create_user("vera", "seer-passord-12", "viewer")
    factory = AdapterFactory()
    manager = StatusManager([PRUSA], factory, backoff=FAST, watchdog_interval_s=0.05)
    factory.controls["core"].set_initial(state=PrintState.IDLE, nozzle_diameter=0.4, errors=[], job_name=None)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    return svc, jobs, TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs))


def test_a_part_takes_a_sliced_file_from_the_archive(tmp_path):
    svc, jobs, c = _app(tmp_path)
    with c:
        Features(svc.db).set("projects", True, "admin")
        login(c, "ola", "operatør-passord-1")
        ps = jobs.projects
        pid = ps.create("Clips", user="ola")
        part = ps.add_part(pid, "Clip", 10, "ola")
        other = ps.add_part(pid, "Lid", 4, "ola")
        g = jobs.archive.add(files.bgcode(tmp_path / "a.bgcode"), "clip_core.bgcode", "ola")
        src = jobs.archive.add(_stl(tmp_path / "b.stl"), "clip.stl", "ola")
        sub = jobs.archive.create_folder("Customers", None, "ola")
        deep = jobs.archive.add(files.bgcode(tmp_path / "c.bgcode", model="MK4S"), "deep_lid.bgcode", "ola", folder_id=sub)

        page = c.get(f"/projects/{pid}?tab=parts").text
        assert 'id="archDlg"' in page and f'data-archive-pick="{part}"' in page and "project_archive.js" in page

        d = c.get(f"/api/projects/{pid}/archive", params={"part": part}).json()
        by = {f["id"]: f for f in d["files"]}
        assert {g, src, deep} <= set(by)  # files from every folder, not only the top one
        assert by[deep]["folder"] == "Customers" and by[g]["type"] and not by[g]["why"]
        assert by[src]["source"] and "automatic slicing" in by[src]["why"]  # no slicer here
        assert [f["id"] for f in c.get(f"/api/projects/{pid}/archive", params={"part": part, "q": "DEEP"}).json()["files"]] == [deep]
        assert c.get(f"/api/projects/{pid}/archive", params={"part": 9999}).status_code == 404

        tok = csrf_of(page)
        r = c.post(f"/projects/{pid}/files", data={"csrf": tok, "action": "archive", "part": str(part), "file_id": str(g)},
                   follow_redirects=False)
        assert r.status_code == 303 and f"#part-{part}" in r.headers["location"]
        assert [f["name"] for f in ps.files(part)] == ["clip_core.bgcode"]
        assert jobs.archive.get(g)["folder_id"] == ps.part_folder(part, "ola")  # it moved in under the part
        again = c.get(f"/api/projects/{pid}/archive", params={"part": part}).json()["files"]
        assert next(f for f in again if f["id"] == g)["why"] == "Already on this part."
        # A part of another project cannot be named through this project.
        pid2 = ps.create("Other", user="ola")
        part2 = ps.add_part(pid2, "X", 1, "ola")
        c.post(f"/projects/{pid}/files", data={"csrf": tok, "action": "archive", "part": str(part2), "file_id": str(deep)})
        assert ps.files(part2) == [] and ps.files(other) == []


def test_only_an_operator_lists_the_archive_for_a_part(tmp_path):
    svc, jobs, c = _app(tmp_path)
    with c:
        Features(svc.db).set("projects", True, "admin")
        ps = jobs.projects
        pid = ps.create("Clips", user="ola")
        part = ps.add_part(pid, "Clip", 10, "ola")
        assert c.get(f"/api/projects/{pid}/archive", params={"part": part}, follow_redirects=False).status_code in (303, 401, 403)
        login(c, "vera", "seer-passord-12")
        assert c.get(f"/api/projects/{pid}/archive", params={"part": part}, follow_redirects=False).status_code in (303, 401, 403)
