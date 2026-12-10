"""Kvalitet's review of feedback #35 and #36 (2026-12-10), with the operator's choices:

- M1 ("Bare mislykkede"): Discard on Active takes only jobs that failed to get going, never the start queue, jobs
  waiting for "Start now" or a plate check, or requests that wait to be sent; the server refuses them too.
- M2 ("Slipp i samme steg"): discarding the job that holds its printer on the job's page releases the printer in
  the same step, says so first, and logs it as a release.
- L1: a release releases every older attempt on the printer, so discarding the released one brings no old hold back.
- L3: a file chosen from the archive that lies in a folder stays there; one at the top moves in under the part.
- P1: the archive search lets the database pick by extension and name, also with other letters than A–Z."""
from __future__ import annotations

import pytest

from app.domain import jobs as J
from app.features import Features
from tests.conftest import csrf_of, login
from tests.fakes import files
from tests.test_discard_failed_jobs import _fail
from tests.test_jobs import Env
from tests.test_project_archive_pick import _app
from tests.test_projects import _stl
from tests.test_web_jobs import web  # noqa: F401  (fixture)


@pytest.mark.anyio
async def test_discard_many_takes_only_jobs_that_failed_to_get_going(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        failed = e.new_job("p1s")
        _fail(e, failed, J.UPLOAD_FAILED, old=False)
        failed_in_queue = e.new_job("p1s")
        _fail(e, failed_in_queue, J.UPLOAD_FAILED, old=False, queued=True)
        waiting = e.new_job("p1s")  # VALIDATED: waits to be sent
        uploaded = await e.uploaded_job("p1s")  # waits for "Start now" or a plate check
        queued = await e.uploaded_job("p1s")
        e.db.execute("UPDATE jobs SET queued_at = ? WHERE id = ?", ("2026-12-10T08:00:00+00:00", queued))
        rejected = e.new_job("p1s")
        e.db.execute("UPDATE jobs SET state = ? WHERE id = ?", (J.REJECTED, rejected))
        assert e.svc.discard_many([failed, failed_in_queue, waiting, uploaded, queued, rejected], "ola") == (1, 0)
        assert e.state(failed) == J.CANCELLED
        for jid in (failed_in_queue, waiting, uploaded, queued, rejected):
            assert e.state(jid) != J.CANCELLED


def test_active_tab_has_boxes_only_on_failed_jobs(web):  # noqa: F811
    svc, factory, jobs, c, tmp = web
    failed = jobs.create("core", files.bgcode(tmp / "a.bgcode"), "a.bgcode", "PETG", "ola")
    jobs.db.execute("UPDATE jobs SET state = ? WHERE id = ?", (J.UPLOAD_FAILED, failed))
    waiting = jobs.create("core", files.bgcode(tmp / "b.bgcode"), "b.bgcode", "PETG", "ola")  # VALIDATED
    with c:
        login(c, "ola", "operatør-passord-1")
        page = c.get("/jobs?tab=active").text
        assert f'name="ids" value="{failed}"' in page and f'name="ids" value="{waiting}"' not in page
        c.post("/jobs/discard", data={"csrf": csrf_of(page), "ids": [str(waiting)]})
        assert jobs.get(waiting)["state"] != J.CANCELLED  # the server refuses it too


@pytest.mark.anyio
async def test_a_release_releases_older_attempts_too(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        older = e.new_job("core")
        _fail(e, older, J.NOT_STARTED, old=False)  # never released
        newer = e.new_job("core")
        _fail(e, newer, J.START_REJECTED, old=False)
        e.svc.release("core", "ola")
        assert e.svc.hold_reason("core") is None
        assert e.svc.discard_many([newer], "ola") == (1, 0)
        assert e.svc.hold_reason("core") is None  # the older attempt does not hold the printer again
        assert e.svc.get(older)["released_by"] == "ola"


def test_discarding_the_job_that_holds_its_printer_releases_it(web):  # noqa: F811
    svc, factory, jobs, c, tmp = web
    held = jobs.create("core", files.bgcode(tmp / "a.bgcode"), "a.bgcode", "PETG", "ola")
    jobs.db.execute("UPDATE jobs SET state = ? WHERE id = ?", (J.START_REJECTED, held))
    other = jobs.create("core", files.bgcode(tmp / "b.bgcode"), "b.bgcode", "PETG", "ola")
    jobs.db.execute("UPDATE jobs SET state = ? WHERE id = ?", (J.UPLOAD_FAILED, other))
    assert jobs.hold_reason("core") is not None
    with c:
        login(c, "ola", "operatør-passord-1")
        plain = c.get(f"/jobs/{other}").text
        assert "Discard the job? The file on the printer" in plain and "released too" not in plain
        page = c.get(f"/jobs/{held}").text
        assert "The printer is released too" in page and "Discard job…" in page
        r = c.post(f"/jobs/{held}/cancel", data={"csrf": csrf_of(page)})
        assert jobs.get(held)["state"] == J.CANCELLED and jobs.hold_reason("core") is None
        assert "the printer is released for the queue" in r.text
        details = [str(ev["detail"]) for ev in jobs.events(held)]
        assert any("job.ev.released" in d for d in details) and "job.ev.cancelled" in details[-1]
        assert svc.db.one("SELECT 1 FROM audit_log WHERE action = 'printer_released'") is not None


def test_a_file_in_a_folder_stays_there_when_a_part_takes_it(tmp_path):
    svc, jobs, c = _app(tmp_path)
    with c:
        Features(svc.db).set("projects", True, "admin")
        login(c, "ola", "operatør-passord-1")
        ps = jobs.projects
        a = ps.create("A", user="ola")
        part_a = ps.add_part(a, "Clip", 10, "ola")
        b = ps.create("B", user="ola")
        part_b = ps.add_part(b, "Clip", 4, "ola")
        theirs = jobs.archive.add(files.bgcode(tmp_path / "a.bgcode"), "clip_core.bgcode", "ola",
                                  folder_id=ps.part_folder(part_a, "ola"))
        sorted_by_hand = jobs.archive.create_folder("Customers", None, "ola")
        kept = jobs.archive.add(files.bgcode(tmp_path / "c.bgcode", model="MK4S"), "kept.bgcode", "ola",
                                folder_id=sorted_by_hand)
        top = jobs.archive.add(files.bgcode(tmp_path / "t.bgcode", model="MK4S", used_g="7.5"), "top.bgcode", "ola")
        ps.add_from_archive(part_b, theirs, "", "ola")
        ps.add_from_archive(part_b, kept, "", "ola")
        ps.add_from_archive(part_b, top, "", "ola")
        assert jobs.archive.get(theirs)["folder_id"] == ps.part_folder(part_a, "ola")  # project A keeps its file
        assert jobs.archive.get(kept)["folder_id"] == sorted_by_hand
        assert jobs.archive.get(top)["folder_id"] == ps.part_folder(part_b, "ola")  # as an upload does
        assert {f["file_id"] for f in ps.files(part_b)} == {theirs, kept, top}
        assert "stays where it is" in c.get(f"/projects/{b}?tab=parts").text


def test_the_archive_search_lets_the_database_pick(tmp_path):
    svc, jobs, c = _app(tmp_path)
    with c:
        Features(svc.db).set("projects", True, "admin")
        login(c, "ola", "operatør-passord-1")
        ps = jobs.projects
        pid = ps.create("Clips", user="ola")
        part = ps.add_part(pid, "Clip", 10, "ola")
        upper = jobs.archive.add(_stl(tmp_path / "a.stl"), "BRACKET.STL", "ola")
        other = tmp_path / "b.stl"
        other.write_bytes(b"solid x\nendsolid x\n")  # another file than the first: the archive keeps one copy
        norsk = jobs.archive.add(other, "Ærfugl.stl", "ola")
        for i in range(55):
            jobs.archive.add(files.bgcode(tmp_path / f"x{i}.bgcode", used_g=f"{i}.5"), f"x{i}.bgcode", "ola")

        def ids(q=""):
            return [f["id"] for f in c.get(f"/api/projects/{pid}/archive", params={"part": part, "q": q}).json()["files"]]
        assert len(ids()) == 50  # newest first, at most 50
        assert ids("bracket") == [upper]  # the extension and the name in any case
        assert ids("ærfugl") == [norsk]  # letters SQLite does not lower
        assert ids("nothing-like-this") == []
