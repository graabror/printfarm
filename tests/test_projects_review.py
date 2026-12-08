"""Projects: the findings of the code review of 2026-12-08 (Undo after a pull, what Undo puts back, a print the app
did not see, BUSY after a finish, a slice job shared by two parts, a non-Latin project name in the CSV name).

All against simulated printers.
"""
from __future__ import annotations

import pytest

from app.domain import projects as P
from app.domain.status import PrintState
from tests.conftest import wait_until
from tests.test_background_queue import Farm
from tests.test_projects import _plate_jobs, _print_one, _project, _stl, _with_slicing

anyio = pytest.mark.anyio


def _ready(e, pid):
    return e.db.one("SELECT * FROM printer_ready WHERE printer_id = ?", (pid,))


@anyio
async def test_nothing_is_pulled_in_the_grace_and_undo_is_refused_after_a_pull(clock, tmp_path, monkeypatch):
    monkeypatch.setattr(P, "UNDO_S", 60.0)
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _project(e)
        ps.clear("p1", None, "ola")
        # The window just ended, but a tap sent in the grace still counts: nothing is pulled yet.
        e.db.execute("UPDATE printer_ready SET undo_until = ?", (P._iso(P._now() - P.timedelta(seconds=1)),))
        e.svc.requests.tick()
        assert not _plate_jobs(e, "p1")
        e.db.execute("UPDATE printer_ready SET undo_until = '2000-01-01T00:00:00+00:00'")
        await wait_until(lambda: _plate_jobs(e, "p1"), msg="pulled")
        # Even if the flag were still in its window, a send made after the clear makes Undo too late.
        e.db.execute("INSERT OR REPLACE INTO printer_ready (printer_id, since, by, undo_until, after_job) "
                     "VALUES ('p1', '2000-01-01', 'ola', ?, 0)", (P._iso(P._now() + P.timedelta(seconds=30)),))
        with pytest.raises(P.ProjectError) as err:
            ps.undo("p1", "ola")
        assert err.value.msg.key == "project.err.undo_late"


@anyio
async def test_undo_puts_back_the_hold_and_the_failed_uploads_the_clear_released(clock, tmp_path, monkeypatch):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _project(e)
        monkeypatch.setattr(P, "UNDO_S", 0.0)
        ps.clear("p1", None, "ola")
        await wait_until(lambda: _plate_jobs(e, "p1"), msg="pulled")
        jid = await _print_one(e, "p1")
        cols = [c[1] for c in e.db.all("PRAGMA table_info(jobs)") if c[1] != "id"]
        sel = ", ".join("marker || '-copy'" if c == "marker" else c for c in cols)
        cur = e.db.execute(f"INSERT INTO jobs ({', '.join(cols)}) SELECT {sel} FROM jobs WHERE id = ?", (jid,))
        failed = int(cur.lastrowid)
        e.db.execute("UPDATE jobs SET state = 'UPLOAD_FAILED', released_by = NULL, outcome = NULL WHERE id = ?", (failed,))
        e.db.execute("INSERT INTO printer_holds (printer_id, reason, since) VALUES ('p1', 'transfer_failed', '2026-12-08')")
        monkeypatch.setattr(P, "UNDO_S", 60.0)
        ps.clear("p1", "accepted", "ola")
        assert e.db.one("SELECT 1 FROM printer_holds WHERE printer_id = 'p1'") is None
        assert e.db.one("SELECT released_by FROM jobs WHERE id = ?", (failed,))["released_by"] == "ola"
        ps.undo("p1", "ola")
        assert e.db.one("SELECT reason FROM printer_holds WHERE printer_id = 'p1'")["reason"] == "transfer_failed"
        assert e.db.one("SELECT released_by FROM jobs WHERE id = ?", (failed,))["released_by"] is None


@anyio
async def test_a_print_the_app_did_not_see_takes_the_ready_flag_away(clock, tmp_path, monkeypatch):
    monkeypatch.setattr(P, "UNDO_S", 60.0)
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _project(e)
        ps.clear("p1", None, "ola")
        assert _ready(e, "p1")["ended_job"] == ""  # no ended job on the printer at the clear
        ps.tick()
        assert _ready(e, "p1") is not None
        # Started and finished from the printer's screen while the app was away: a finished job is all it sees.
        e.f.controls["p1"].push(state=PrintState.FINISHED, job_name="from_the_screen.gcode.3mf")
        await wait_until(lambda: e.m.view("p1")["fields"]["state"]["value"] == "FINISHED", msg="finished")
        ps.tick()
        assert _ready(e, "p1") is None and not _plate_jobs(e, "p1")


@anyio
async def test_the_same_ended_job_keeps_the_ready_flag(clock, tmp_path, monkeypatch):
    monkeypatch.setattr(P, "UNDO_S", 60.0)
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _project(e)
        e.f.controls["p1"].push(state=PrintState.FINISHED, job_name="old.gcode.3mf")
        await wait_until(lambda: e.m.view("p1")["fields"]["state"]["value"] == "FINISHED", msg="finished")
        ps.clear("p1", None, "ola")
        assert _ready(e, "p1")["ended_job"] == "old"
        ps.tick()
        assert _ready(e, "p1") is not None


@anyio
async def test_busy_right_after_the_clear_keeps_the_ready_flag(clock, tmp_path, monkeypatch):
    monkeypatch.setattr(P, "UNDO_S", 60.0)
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _project(e)
        ps.clear("p1", None, "ola")
        e.f.controls["p1"].push(state=PrintState.BUSY)  # the bed moves after the removal is confirmed on the screen
        await wait_until(lambda: e.m.view("p1")["fields"]["state"]["value"] == "BUSY", msg="busy")
        ps.tick()
        assert _ready(e, "p1") is not None
        e.f.controls["p1"].push(state=PrintState.PRINTING, job_name="another.gcode.3mf")
        await wait_until(lambda: e.m.view("p1")["fields"]["state"]["value"] == "PRINTING", msg="printing")
        ps.tick()
        assert _ready(e, "p1") is None


@anyio
async def test_busy_after_a_finish_does_not_clear_the_plate(clock, tmp_path, monkeypatch):
    monkeypatch.setattr(P, "UNDO_S", 0.0)
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        _project(e)
        ps.clear("p1", None, "ola")
        await wait_until(lambda: _plate_jobs(e, "p1"), msg="pulled")
        jid = await _print_one(e, "p1")
        name = e.m.view("p1")["fields"]["job_name"]["value"]
        e.f.controls["p1"].push(state=PrintState.BUSY, job_name=name)  # unloading filament after the finish
        await wait_until(lambda: e.m.view("p1")["fields"]["state"]["value"] == "BUSY", msg="busy")
        ps.tick()
        assert len(_plate_jobs(e, "p1")) == 1  # not taken for a print started again
        assert ps.plate_of_job(jid)["cleared_at"] is None and ps.plate_of_job(jid)["verdict"] is None
        e.f.controls["p1"].push(state=PrintState.PRINTING, job_name="another.gcode.3mf")
        await wait_until(lambda: e.m.view("p1")["fields"]["state"]["value"] == "PRINTING", msg="printing")
        ps.tick()
        plate = ps.plate_of_job(jid)
        assert (plate["verdict"], plate["verdict_auto"], plate["cleared_by"]) == ("accepted", 1, "system")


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


def test_the_csv_of_a_project_with_a_cyrillic_name_downloads(tmp_path):
    from fastapi.testclient import TestClient

    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.features import Features
    from app.web.app import create_app
    from tests.conftest import FAST, Services, login
    from tests.test_web_jobs import PRUSA

    svc = Services(str(tmp_path / "db.sqlite3"))
    svc.auth.create_user("ola", "operatør-passord-1", "operator")
    factory = AdapterFactory()
    manager = StatusManager([PRUSA], factory, backoff=FAST, watchdog_interval_s=0.05)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    c = TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs))
    with c:
        Features(svc.db).set("projects", True, "admin")
        login(c, "ola", "operatør-passord-1")
        pid = jobs.projects.create("Кріплення", user="ola")
        r = c.get(f"/projects/{pid}/plates.csv")
        assert r.status_code == 200
        cd = r.headers["content-disposition"]
        assert 'filename="plates-' in cd and "filename*=UTF-8''plates-%D0%9A" in cd
