"""Move to trash says which job or project keeps a file (feedback #45)."""
from __future__ import annotations

import pytest

from app.domain.archive import ArchiveError
from app.features import Features
from tests.conftest import csrf_of, login
from tests.fakes import files
from tests.test_jobs import Env
from tests.test_milestone_c import _file
from tests.test_web_jobs import web  # noqa: F401  (fixture)


def _project(jobs, file_id, name="Order <7>"):
    """A draft project with one part that uses the file."""
    Features(jobs.db).set("projects", True, "ola")
    pid = jobs.projects.create(name, user="ola")
    part = jobs.projects.add_part(pid, "Lid", 1, "ola")
    jobs.projects.add_file(part, file_id, "ola", move=False)
    return pid


@pytest.mark.anyio
async def test_holders_are_the_jobs_and_projects_that_are_not_finished(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        ar = e.svc.archive
        a = _file(e, "Lid.gcode.3mf")
        assert ar.holders(a) == []
        jid = e.svc.create_from_file("p1s", a, "ola")
        assert ar.holders(a) == [{"kind": "job", "id": jid, "name": ""}]
        e.svc.cancel(jid, "ola")
        assert ar.holders(a) == []
        pid = _project(e.svc, a)
        assert ar.holders(a) == [{"kind": "project", "id": pid, "name": "Order <7>"}]
        with pytest.raises(ArchiveError):
            ar.delete(a, "ola")
        assert ar.bulk([a], "delete", "ola") == (0, 1) and ar.trash() == []
        Features(e.svc.db).set("projects", False, "ola")  # switched off: the project cannot be opened to let it go
        ar.delete(a, "ola")
        assert [f["id"] for f in ar.trash()] == [a]


def test_the_page_names_the_file_and_links_to_what_uses_it(web):
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/en")
        a = jobs.archive.add(files.bgcode(tmp / "a.bgcode"), "a<b>.bgcode", "ola")
        b = jobs.archive.add(files.bgcode(tmp / "b.bgcode", filament="ASA"), "free.bgcode", "ola")
        assert a != b
        pid = _project(jobs, a)
        page = c.get("/files").text
        r = c.post("/files/bulk", data={"csrf": csrf_of(page), "ids": [str(a), str(b)], "action": "delete"}).text
        box = r.split('files-kept" role="alert"')[1].split("</div>")[0]
        assert "Moved to the trash: 1." in box and "1 file was not moved" in box
        assert "a&lt;b&gt;.bgcode" in box and f'href="/projects/{pid}">Project Order &lt;7&gt;</a>' in box
        assert "replace the file there with another and approve it" in box and "discard it" not in box  # only what helps here
        assert "free.bgcode" not in box and jobs.archive.get(b)["deleted_at"] and not jobs.archive.get(a)["deleted_at"]
        # The file's own page and the panel show the same link beside the button that is off.
        for url in (f"/files/{a}", f"/files/{a}/panel"):
            own = c.get(url).text
            assert 'disabled aria-describedby="heldBy"' in own and f'href="/projects/{pid}"' in own.split('id="heldBy"')[1]
        # A file that is gone already is not said to be in use.
        r = c.post("/files/bulk", data={"csrf": csrf_of(r), "ids": [str(b)], "action": "delete"}).text
        assert "files-kept" not in r and "0 done, 1 skipped (no longer there)." in r


def test_the_message_stays_in_the_list_view(web):
    """With the list remembered, files.js sent the answer on to GET /files/bulk: an error page in place of the message."""
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        a = jobs.archive.add(files.bgcode(tmp / "a.bgcode"), "a.bgcode", "ola")
        _project(jobs, a)
        page = c.get("/files?view=list").text
        assert 'action="/files/bulk?view=list"' in page and "data-view-auto" in c.get("/files").text
        data = {"csrf": csrf_of(page), "ids": [str(a)], "action": "delete"}
        r = c.post("/files/bulk?view=list", data=data).text
        assert "files-kept" in r and "files-table" in r and "data-view-auto" not in r
        assert "data-view-auto" not in c.post("/files/bulk", data=data).text


@pytest.mark.anyio
async def test_a_parts_source_file_stays_until_it_is_replaced_or_the_project_ends(clock, tmp_path):
    """Quality review 2026-12-16, M1: only the files to print counted, not the source a part is sliced from."""
    async with Env(clock, tmp_path) as e:
        ar, ps = e.svc.archive, e.svc.projects
        Features(e.svc.db).set("projects", True, "ola")
        src = [ar.add(_stl(e.tmp / f"{n}.stl", n), f"{n}.stl", "ola") for n in ("old", "new")]
        set_source = "UPDATE project_parts SET source_file_id = ? WHERE id = ?"  # as ps.set_source, without the slicer
        pid = ps.create("Order", user="ola")
        part = ps.add_part(pid, "Lid", 1, "ola")
        e.svc.db.execute(set_source, (src[0], part))
        assert ar.bulk([src[0]], "delete", "ola") == (0, 1)
        assert ar.holders(src[0]) == [{"kind": "project", "id": pid, "name": "Order"}]
        e.svc.db.execute(set_source, (src[1], part))
        assert ar.holders(src[0]) == [] and ar.bulk([src[0]], "delete", "ola") == (1, 0)
        for state, held in (("active", True), ("paused", True), ("done", False), ("cancelled", False)):
            e.svc.db.execute("UPDATE projects SET state = ? WHERE id = ?", (state, pid))
            assert bool(ar.holders(src[1])) is held, state


def _stl(path, name):
    path.write_text(f"solid {name}\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 1 0\nendloop\nendfacet\nendsolid {name}\n")
    return path


def test_an_emptied_file_is_gone_and_holds_nothing_back(web):
    """Its row stays in the database (an emptied file keeps its number), and a project may still point at it."""
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/en")
        old = jobs.archive.add(files.bgcode(tmp / "a.bgcode"), "a.bgcode", "ola")
        _project(jobs, old)
        jobs.db.execute("UPDATE files SET deleted_at = '2026-12-01T00:00:00+00:00' WHERE id = ?", (old,))
        assert jobs.archive.purge("ola") == 1
        page = c.get("/files").text
        r = c.post("/files/bulk", data={"csrf": csrf_of(page), "ids": [str(old)], "action": "delete"}).text
        assert "files-kept" not in r and "0 done, 1 skipped (no longer there)." in r
        assert c.get(f"/files/{old}").status_code == 404
        # The same content uploaded again is a new file, which the project does not hold.
        new = jobs.archive.add(files.bgcode(tmp / "a.bgcode"), "a.bgcode", "ola")
        assert new != old and jobs.archive.holders(new) == []
        assert jobs.archive.bulk([new], "delete", "ola") == (1, 0)
