"""Emptying the trash when the history points at the files (2026-12-16): it stopped with a database error."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.auth import AuthService
from app.domain import projects as P
from app.domain.archive import ArchiveError
from app.features import Features
from tests.fakes import files
from tests.test_background_queue import Farm
from tests.test_jobs import Env
from tests.test_milestone_c import _file
from tests.test_projects import _no_undo_wait, _plate_jobs, _project  # noqa: F401 (a fixture)

pytestmark = pytest.mark.anyio


def _send(e, fid, **cols):
    cols = {"file_id": fid, "kind": "printer", "copies": 1, "sort": 1, "source": "archive", "created_by": "ola",
            "created_at": "2026-12-01T10:00:00+00:00", **cols}
    e.db.execute(f"INSERT INTO print_requests ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", tuple(cols.values()))


async def test_a_file_that_was_sent_can_be_emptied_and_the_history_stays(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        ar = e.svc.archive
        fid = _file(e)
        sha, path = ar.get(fid)["sha256"], Path(ar.get(fid)["stored_path"])
        _send(e, fid, closed_at="2026-12-01T12:00:00+00:00")
        ar.delete(fid, "ola")
        assert ar.purge("ola") == 1
        assert ar.get(fid) is None and ar.trash() == [] and ar.stats()["trash"] == 0 and not path.exists()
        assert ar.purge("ola") == 0
        assert e.db.one("SELECT file_id FROM print_requests")["file_id"] == fid
        assert e.db.all("PRAGMA foreign_key_check") == []
        with pytest.raises(ArchiveError):
            ar.restore(fid, "ola")
        new = _file(e)  # the same content again is a new file, and it can be emptied too
        assert new != fid and ar.get(new)["sha256"] == sha and Path(ar.get(new)["stored_path"]).is_file()
        _send(e, new, cancelled_at="2026-12-02T12:00:00+00:00")
        ar.delete(new, "ola")
        assert ar.purge("ola") == 1 and ar.trash() == []


@pytest.mark.parametrize("waiting", ["send", "slicing"])
async def test_a_file_something_waits_for_stays_in_the_trash(clock, tmp_path, waiting):
    async with Env(clock, tmp_path) as e:
        ar = e.svc.archive
        fid = _file(e)
        ar.delete(fid, "ola")
        if waiting == "send":
            _send(e, fid)
        else:
            e.db.execute("INSERT INTO slice_jobs (source_id, model, nozzle, material, printer_profile, filament_profile, state, "
                         "created_by, created_at, updated_at) VALUES (?, 'P1S', 0.4, 'PLA', 'a', 'b', 'queued', 'ola', 'x', 'x')", (fid,))
        assert ar.purge("ola") == 0
        assert [f["id"] for f in ar.trash()] == [fid] and Path(ar.get(fid)["stored_path"]).is_file()


async def test_the_source_of_a_sliced_file_can_be_emptied(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        ar = e.svc.archive
        source = _file(e)
        e.db.execute("INSERT INTO files (sha256, size, original_name, stored_path, profile, created_by, created_at, source_id) "
                     "VALUES ('x', 1, 'b.gcode', '/nowhere', '{}', 'ola', 'x', ?)", (source,))
        ar.delete(source, "ola")
        assert ar.purge("ola") == 1 and ar.get(source) is None


async def test_an_emptied_file_does_not_come_back_at_the_next_start(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        ar = e.svc.archive
        fid = _file(e)
        jid = e.svc.create_from_file("p1s", fid, "ola")
        e.svc.cancel(jid, "ola")
        ar.delete(fid, "ola")
        assert ar.purge("ola") == 1 and e.svc.get(jid)["file_id"] is None
        assert ar.adopt_jobs() == 0  # run at every start
        assert ar.files(None) == [] and ar.trash() == []


def _other_file(e):
    """A file with other content, for the same printer type as the project's."""
    path = e.tmp / "other.gcode.3mf"
    files.bambu_3mf(path, gcode=b"; other\nG28\n")
    return e.svc.archive.add(path, "other.gcode.3mf", "ola")


async def test_a_new_file_never_gets_the_approval_of_an_emptied_one(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ar, ps = e.svc.archive, e.svc.projects
        _, _, pf = _project(e)
        old = ps._file(pf)["file_id"]
        with pytest.raises(ArchiveError):  # an open project keeps its file (feedback #45)
            ar.delete(old, "ola")
        Features(e.db).set("projects", False, "ola")  # but not while Projects is switched off
        ar.delete(old, "ola")
        assert ar.purge("ola") == 1
        Features(e.db).set("projects", True, "ola")
        new = _other_file(e)
        assert new != old and ar.get(old) is None and ps.enabled()
        ps.clear("p1", None, "ola")  # ready: pulls an approved file as soon as there is one
        for _ in range(10):
            await asyncio.sleep(0.1)
            e.svc.requests.tick()
        assert _plate_jobs(e, "p1") == []


FUTURE = "2999-01-01T00:00:00+00:00"


def _as_1_0_20_left_it(e, pf, *, reuse):
    """The approved file's row is deleted, as 1.0.20 emptied the trash, and a new file may have got its id."""
    old = e.svc.projects._file(pf)["file_id"]
    e.db.execute("DELETE FROM settings WHERE key = ?", (P.REUSED_CHECK,))
    e.db.execute("DELETE FROM files WHERE id = ?", (old,))
    if reuse:
        assert _other_file(e) == old  # the danger: the new file has the approved file's id
        for table, col in (("project_files", "added_at"), ("project_files", "approved_at")):  # approved long before
            e.db.execute(f"UPDATE {table} SET {col} = '2026-01-01T00:00:00+00:00' WHERE file_id = ?", (old,))
    return old


async def _pulls(e, printer):
    e.svc.projects.clear(printer, None, "ola")
    for _ in range(10):
        await asyncio.sleep(0.1)
        e.svc.requests.tick()
    return _plate_jobs(e, printer)


@pytest.mark.parametrize("reuse", [False, True])
async def test_what_an_older_version_left_is_taken_off_the_project_at_start(clock, tmp_path, reuse):
    async with Farm(clock, tmp_path) as e:
        _, part, pf = _project(e)
        old = _as_1_0_20_left_it(e, pf, reuse=reuse)
        e.db.execute("UPDATE project_parts SET source_file_id = ? WHERE id = ?", (old, part))
    async with Farm(clock, tmp_path) as e:  # this version starts on that database
        assert e.svc.projects._file(pf)["state"] == "retired"
        assert e.svc.projects.part(part)["source_file_id"] == (old if reuse else None)  # a known limit when reused
        assert await _pulls(e, "p1") == []


async def test_a_copied_project_does_not_keep_the_approval_of_a_reused_id(clock, tmp_path):
    """Quality review M1: the copy's rows are newer than the new file, only the original shows what happened."""
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        pid, _, pf = _project(e)
        _as_1_0_20_left_it(e, pf, reuse=True)
        ps.cancel(pid, "ola")
        copies = [ps.copy(pid, "ola")]
        copies.append(ps.copy(copies[0], "ola"))  # a copy of the copy
        ps.allocate(copies[1], "printer", "p2", "ola")  # the first copy got p1 from the cancelled original
        for c in copies:
            ps.activate(c, "ola")
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        for c, printer in zip(copies, ("p1", "p2")):
            assert [f["state"] for pt in ps.parts(c) for f in ps.files(pt["id"])] == ["retired"]
            assert await _pulls(e, printer) == []


@pytest.mark.parametrize("gone", ["file", "part", "draft", "middle"])
async def test_a_copy_is_found_when_what_it_was_copied_from_is_removed(clock, tmp_path, gone):
    """Quality review of fad79170, L1: these really delete the rows the copy could be followed by."""
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        if gone != "middle":  # "middle" is found through the projects alone, the rest by the audit log
            e.svc.archive._audit = AuthService(e.db).audit
        pid, part, pf = _project(e)
        if gone == "draft":
            pid = ps.copy(pid, "ola")  # a draft in between, which can be deleted
        _as_1_0_20_left_it(e, pf, reuse=True)
        copy = ps.copy(pid, "ola")
        if gone == "middle":
            middle, copy = copy, ps.copy(copy, "ola")
            ps.remove_file(ps.files(ps.parts(middle)[0]["id"])[0]["id"], "ola")
        elif gone == "file":
            ps.remove_file(pf, "ola")
        elif gone == "part":
            ps.remove_part(part, "ola")
        else:
            ps.delete_draft(pid, "ola")
        ps.allocate(copy, "printer", "p2", "ola")
        ps.activate(copy, "ola")
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        assert [f["state"] for pt in ps.parts(copy) for f in ps.files(pt["id"])] == ["retired"]
        assert await _pulls(e, "p2") == []


async def test_a_valid_approval_stays_and_a_wrong_clock_costs_it_once_at_most(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        e.svc.archive._audit = AuthService(e.db).audit
        pid, _, pf = _project(e)
        copy = ps.copy(pid, "ola")
        e.db.execute("DELETE FROM settings WHERE key = ?", (P.REUSED_CHECK,))
        assert ps.drop_lost_files() == 0 and ps._file(pf)["state"] == "approved"
        assert [f["state"] for pt in ps.parts(copy) for f in ps.files(pt["id"])] == ["approved"]
        # Quality review L1: the file was uploaded while the clock was far ahead. Looked for once per database.
        e.db.execute("UPDATE files SET created_at = ?", (FUTURE,))
        assert ps.drop_lost_files() == 0 and ps._file(pf)["state"] == "approved"


async def test_an_approval_whose_file_was_emptied_is_removed_at_the_next_start(clock, tmp_path):
    """Quality review L2: the row stays now, so "no row" alone does not find it."""
    async with Farm(clock, tmp_path) as e:
        _, part, pf = _project(e)
        fid = e.svc.projects._file(pf)["file_id"]
        e.db.execute("UPDATE project_parts SET source_file_id = ? WHERE id = ?", (fid, part))
        e.db.execute("UPDATE files SET deleted_at = '2026-12-01T00:00:00+00:00' WHERE id = ?", (fid,))
        assert e.svc.archive.purge("ola") == 1
    async with Farm(clock, tmp_path) as e:
        assert e.svc.projects._file(pf)["state"] == "retired"
        assert e.svc.projects.part(part)["source_file_id"] is None


async def test_an_emptied_file_restored_by_an_older_version_is_hidden_again(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        ar = e.svc.archive
        fid = _file(e)
        ar.delete(fid, "ola")
        assert ar.purge("ola") == 1
        e.db.execute("UPDATE files SET deleted_at = NULL WHERE id = ?", (fid,))
        ar.hide_emptied()
        assert ar.files(None) == [] and ar.trash() == [] and ar.get(fid) is None


async def test_a_project_where_the_new_file_was_approved_itself_keeps_it(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        e.svc.archive._audit = AuthService(e.db).audit
        _, part, pf = _project(e)
        new = _as_1_0_20_left_it(e, pf, reuse=True)
        assert e.db.one("SELECT COUNT(*) AS n FROM audit_log WHERE action = 'file_added'")["n"] == 2
        ps.remove_file(pf, "ola")
        pf = ps.add_file(part, new, "ola")
        ps.set_per_plate(pf, 2, "ola")
        ps.approve(pf, "ola")
        assert ps.drop_lost_files() == 0 and ps._file(pf)["state"] == "approved"
