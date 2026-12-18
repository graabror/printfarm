"""Milestone C, part 1: file archive, file first, and files already on the printer."""
from __future__ import annotations

from pathlib import Path

import asyncio

import pytest

from app.adapters.base import PrinterConfig
from app.adapters.prusalink.adapter import PrusaLinkAdapter
from app.domain import jobs as J
from app.domain.archive import ArchiveError
from app.domain.status import PrintState
from tests.conftest import raises_key, wait_until
from tests.fakes import files
from tests.fakes.prusalink import FakePrusaLink
from tests.test_jobs import Env

pytestmark = pytest.mark.anyio


def _file(e, name="Lokk.gcode.3mf", **kw):
    src = e.tmp / f"in_{len(e.svc.archive.files(None))}_{name}"
    files.bambu_3mf(src, **kw)
    return e.svc.archive.add(src, name, "operatør")


# --- arkiv -----------------------------------------------------------------------
async def test_same_content_is_stored_once_and_reused(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        src = files.bambu_3mf(tmp_path / "a.gcode.3mf")
        copy = tmp_path / "b.gcode.3mf"
        copy.write_bytes(src.read_bytes())
        a = e.svc.archive.add(src, "a.gcode.3mf", "operatør")
        b = e.svc.archive.add(copy, "annet navn.gcode.3mf", "operatør")
        assert a == b and len(e.svc.archive.files(None)) == 1
        j1 = e.svc.create_from_file("p1s", a, "operatør")
        j2 = e.svc.create_from_file("p1s", a, "operatør")
        r1, r2 = e.svc.get(j1), e.svc.get(j2)
        assert r1["stored_path"] == r2["stored_path"] and r1["file_id"] == r2["file_id"] == a
        sha8 = e.svc.archive.get(a)["sha256"][:8]
        assert r1["remote_name"] == r2["remote_name"] == f"a_pf{sha8}.gcode.3mf"
        assert r1["marker"] == r2["marker"] == f"pf{sha8}" and r1["job_key"] != r2["job_key"]


async def test_folders_and_file_management(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        ar = e.svc.archive
        top = ar.create_folder("Kunder", None, "ola")
        sub = ar.create_folder("Ordre 7", top, "ola")
        with raises_key(ArchiveError, "folder.err.exists"):
            ar.create_folder("kunder", None, "ola")
        fid = _file(e)
        ar.move(fid, sub, "ola")
        assert [f["id"] for f in ar.files(sub)] == [fid] and ar.files(None) == []
        assert [x["name"] for x in ar.path(sub)] == ["Kunder", "Ordre 7"]
        with raises_key(ArchiveError, "folder.err.not_empty"):
            ar.delete_folder(top, "ola")
        with raises_key(ArchiveError, "file.err.keep_extension"):
            ar.rename(fid, "lokk.bgcode", "ola")
        ar.rename(fid, "Lokk v2.gcode.3mf", "ola")
        jid = e.svc.create_from_file("p1s", fid, "ola")
        with raises_key(ArchiveError, "file.err.in_use"):
            ar.delete(fid, "ola")
        e.svc.cancel(jid, "ola")
        ar.delete(fid, "ola")  # papirkurven
        assert ar.files(sub) == [] and [f["id"] for f in ar.trash()] == [fid]
        ar.restore(fid, "ola")
        assert [f["id"] for f in ar.files(sub)] == [fid]
        ar.delete(fid, "ola")
        assert ar.purge("ola", older_than_days=30) == 0  # nylig slettet
        assert ar.purge("ola") == 1
        assert ar.get(fid) is None and e.svc.get(jid)["file_id"] is None
        ar.delete_folder(sub, "ola")
        ar.delete_folder(top, "ola")


async def test_old_jobs_are_adopted_into_the_archive(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = e.new_job("p1s")
        e.db.execute("DELETE FROM files")  # as before the archive existed
        assert e.svc.get(jid)["file_id"] is None
        assert e.svc.archive.adopt_jobs() == 1
        f = e.svc.archive.get(e.svc.get(jid)["file_id"])
        assert f["sha256"] == e.svc.get(jid)["sha256"]


async def test_fit_shows_only_printers_the_file_fits(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        fid = _file(e)  # P1S file, 0.6 mm
        f = e.svc.archive.get(fid)
        assert e.svc.fit("p1s", f).status == "OK"
        assert e.svc.fit("core", f).status != "OK"


# --- the file is already on the printer ------------------------------------------------
async def test_second_transfer_of_same_file_sends_nothing(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        fid = _file(e)
        j1 = e.svc.create_from_file("p1s", fid, "operatør")
        e.svc.begin_transfer(j1, "operatør")
        await wait_until(lambda: e.state(j1) == J.UPLOADED)
        j2 = e.svc.create_from_file("p1s", fid, "operatør")
        e.svc.begin_transfer(j2, "operatør")
        await wait_until(lambda: e.state(j2) == J.UPLOADED)
        assert len(e.ctl("p1s").files) == 1
        assert e.svc.events(j2)[-1]["detail"].startswith('{"k": "job.ev.already_on_printer"')
        assert e.svc.events(j1)[-1]["detail"].startswith('{"k": "job.ev.uploaded"')


async def test_finished_print_of_same_file_is_not_taken_as_new_start(clock, tmp_path):
    """Bambu keeps the name after FINISH. That name must not confirm a new start of the same file."""
    async with Env(clock, tmp_path, window=60) as e:
        fid = _file(e)
        j1 = e.svc.create_from_file("p1s", fid, "operatør")
        e.svc.begin_transfer(j1, "operatør")
        await wait_until(lambda: e.state(j1) == J.UPLOADED)
        await e.svc.request_start(j1, "operatør", plate_confirmed=True)
        await wait_until(lambda: e.state(j1) == J.START_OBSERVED)
        name = e.m.view("p1s")["fields"]["job_name"]["value"]
        e.ctl("p1s").push(state=PrintState.FINISHED, raw_state="FINISH", job_name=name)
        await wait_until(lambda: e.m.view("p1s")["fields"]["state"]["value"] == "FINISHED")

        j2 = e.svc.create_from_file("p1s", fid, "operatør")
        e.svc.begin_transfer(j2, "operatør")
        await wait_until(lambda: e.state(j2) == J.UPLOADED)
        e.ctl("p1s").start_mode = "lost_idle"  # the request does not arrive; the printer stays as before
        await e.svc.request_start(j2, "operatør", plate_confirmed=True)
        for _ in range(4):
            clock.advance(5)
            e.ctl("p1s").push(state=PrintState.FINISHED, job_name=name)
            await asyncio.sleep(0.03)
        assert e.state(j2) == J.START_UNCERTAIN  # not "observed" by the old status
        clock.advance(60)
        for _ in range(3):
            e.ctl("p1s").push(state=PrintState.FINISHED, job_name=name)
            await asyncio.sleep(0.03)
        await wait_until(lambda: e.state(j2) == J.NOT_STARTED, msg="ikke startet")

        e.ctl("p1s").start_mode = "ok"  # a new start of the same file: PRINTING with the same name counts
        await e.svc.request_start(j2, "operatør", plate_confirmed=True)
        await wait_until(lambda: e.state(j2) == J.START_OBSERVED)


async def test_prusalink_checks_before_sending(tmp_path):
    fake = FakePrusaLink()
    cfg = PrinterConfig(id="core", name="CORE One", vendor="prusa", model="CORE One", transport="prusalink",
                        stale_after_s=10, host="anon-coreone.local")
    a = PrusaLinkAdapter(cfg, fake.username, fake.password, transport=fake.transport())
    src = tmp_path / "a.bgcode"
    src.write_bytes(b"x" * 3000)
    first = await a.upload(str(src), "x_pf1a2b3c4d.bgcode")
    puts_before = sum(1 for r in fake.requests if r.startswith("/api/v1/files/"))
    second = await a.upload(str(src), "x_pf1a2b3c4d.bgcode")
    assert (first.existed, second.existed) == (False, True)
    # Only one GET the second time, no new PUT with the whole file.
    assert sum(1 for r in fake.requests if r.startswith("/api/v1/files/")) == puts_before + 1


# --- nettsidene ------------------------------------------------------------------------
from tests.test_web_jobs import web  # noqa: E402,F401  (fixture)


def test_file_first_flow_in_browser(web):
    from tests.conftest import csrf_of, login
    svc, factory, jobs, c, tmp = web
    with c:
        import time
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")
        end = time.time() + 3  # the nozzle must have been read before the file can be checked against the printer
        while time.time() < end and not c.get("/api/printers").json()[0]["fields"]["nozzle_diameter"]["known"]:
            time.sleep(0.05)
        p = files.bgcode(tmp / "x.bgcode")
        page = c.get("/files")
        r = c.post("/files", data={"csrf": csrf_of(page.text)},
                   files={"file": ("brikke.bgcode", p.read_bytes(), "application/octet-stream")},
                   follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/files/")
        fid = int(r.headers["location"].rsplit("/", 1)[1])
        detail = c.get(f"/files/{fid}").text
        assert f'data-print-files="{fid}"' in detail and "Друкувати" in detail and "brikke.bgcode" in detail
        printers = [v["id"] for v in jobs.manager.views()]
        fitting = [pid for pid in printers if jobs.fit(pid, jobs.archive.get(fid)).status == "OK"]
        assert fitting
        r = c.post(f"/files/{fid}/jobs", data={"csrf": csrf_of(detail), "printer_id": fitting[0]},
                   follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/jobs/")
        page = c.get("/files")
        c.post("/folders", data={"csrf": csrf_of(page.text), "name": "Kunder"})
        assert "Kunder" in c.get("/files").text


# --- Bambuddy-inspired: search, sorting, multi-select, trash, model names ---------------------
def test_model_key_is_shown_as_printer_name():
    from app.models import display_model
    assert display_model("O1S") == "Bambu Lab H2S" and display_model("COREONE") == "Prusa CORE One"
    assert display_model("XYZ") == "XYZ" and display_model(None) == "?"


async def test_search_sort_bulk_and_trash(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        ar = e.svc.archive
        a = _file(e, "Lokk.gcode.3mf")
        b = _file(e, "Bunn.gcode.3mf", filaments=["ASA"])
        c = _file(e, "Hank.gcode.3mf", filaments=["PLA"])
        sub = ar.create_folder("Ordre", None, "ola")
        ar.move(c, sub, "ola")
        assert {f["id"] for f in ar.search(None)} == {a, b}  # only the root without a search
        assert [f["id"] for f in ar.search(None, q="hank")] == [c]  # the search covers all folders
        assert [f["id"] for f in ar.search(None, material="asa")] == [b]
        assert [f["original_name"] for f in ar.search(None, sort="name", desc=False)] == ["Bunn.gcode.3mf", "Lokk.gcode.3mf"]
        jid = e.svc.create_from_file("p1s", a, "ola")  # i bruk
        done, skipped = ar.bulk([a, b], "delete", "ola")
        assert (done, skipped) == (1, 1) and [f["id"] for f in ar.trash()] == [b]
        assert ar.bulk([a], "move", "ola", sub) == (1, 0) and {f["id"] for f in ar.files(sub)} == {a, c}
        st = ar.stats()
        assert (st["files"], st["folders"], st["trash"]) == (2, 1, 1)
        # The same content uploaded again takes the file out of the trash
        src = e.tmp / "igjen.gcode.3mf"
        src.write_bytes(Path(ar.get(b)["stored_path"]).read_bytes())
        assert ar.add(src, "Bunn.gcode.3mf", "ola") == b and ar.trash() == []
        e.svc.cancel(jid, "ola")


async def test_archive_filters_nozzle_and_print_time(clock, tmp_path):
    """Beta report #11 (2026-11-27): filter on nozzle and print time."""
    async with Env(clock, tmp_path) as e:
        ar = e.svc.archive
        a = _file(e, "Bred.gcode.3mf")
        d = _file(e, "Smal.gcode.3mf", nozzle="0.4")
        assert [f["id"] for f in ar.search(None, nozzle="0.4")] == [d] and ar.facets()["nozzles"] == ["0.4", "0.6"]
        assert {f["id"] for f in ar.search(None, nozzle="x")} == {a, d}  # an invalid value = no filter
        assert ar.search(None, time="long") == []


def test_archive_page_tree_grid_and_bulk(web):
    from tests.conftest import csrf_of, login
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")
        fid = jobs.archive.add(files.bgcode(tmp / "y.bgcode"), "brikke.bgcode", "ola")
        page = c.get("/files")
        assert "Prusa CORE One" in page.text and 'class="file-card"' in page.text and "Кошик" in page.text
        assert "Prusa CORE One" in c.get(f"/files/{fid}").text
        lst = c.get("/files?view=list").text
        assert '<table class="table files-table">' in lst and 'class="file-mini"' in lst and 'name="nozzle"' in lst
        assert "data-view-auto" in c.get("/files").text and "data-view-auto" not in lst  # valget huskes i nettleseren
        r = c.post("/files/bulk", data={"csrf": csrf_of(page.text), "ids": [str(fid)], "action": "delete"},
                   follow_redirects=False)
        assert r.status_code == 303
        trash = c.get("/files/trash")
        assert "brikke.bgcode" in trash.text
        c.post(f"/files/{fid}/restore", data={"csrf": csrf_of(trash.text)})
        assert "brikke.bgcode" in c.get("/files?q=brikke").text



def test_file_panel_in_the_archive(web):
    """The file panel (operator 2026-12-01): a click on a file opens the panel; actions from there go back to
        the archive with the panel open (/files?file=…), and the file page still exists.
    """
    from tests.conftest import csrf_of, login
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")
        fid = jobs.archive.add(files.bgcode(tmp / "y.bgcode"), "brikke.bgcode", "ola")
        archive = c.get("/files").text
        assert 'id="fileDrawer"' in archive and "/static/js/files.js" in archive
        panel = c.get(f"/files/{fid}/panel")
        assert panel.status_code == 200 and "<html" not in panel.text  # only the content
        p = panel.text
        assert 'id="fpTitle"' in p and "brikke.bgcode" in p and "data-fp-close" in p
        assert "Перейменувати" in p and ">Більше<" in p and f'href="/files/{fid}">Відкрити повну сторінку' in p
        assert p.count('name="panel" value="1"') >= 3  # name, move and delete
        assert c.get("/files/99999/panel").status_code == 404
        assert c.get(f"/files/{fid}").status_code == 200  # the whole page is still there
        r = c.post(f"/files/{fid}/rename", data={"csrf": csrf_of(archive), "name": "brikke2.bgcode", "panel": "1"},
                   follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == f"/files?file={fid}"
        r = c.post(f"/files/{fid}/rename", data={"csrf": csrf_of(archive), "name": "brikke3.bgcode"},
                   follow_redirects=False)
        assert r.headers["location"] == f"/files/{fid}"  # from the file page: as before
        r = c.post(f"/files/{fid}/delete", data={"csrf": csrf_of(archive), "panel": "1"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/files"  # slettet: panelet lukkes
        assert c.get(f"/files/{fid}/panel").status_code == 404

# --- part 2: start scheduler, start queue and multi-start ----------------------------------------
from app.domain.scheduler import GroupRule, StartRules, StartScheduler  # noqa: E402


def _sched(e, rules, racks=None):
    s = StartScheduler(e.db, e.m, rack_of=lambda pid: (racks or {}).get(pid))
    s.rules = rules
    return s


async def test_batch_window_n_per_x_minutes(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        s = _sched(e, StartRules(batch_on=True, batch_n=2, batch_gap_min=2))
        assert s.check("p1s") is None
        s.record("p1s")
        assert s.check("core") is None
        s.record("core")
        w = s.check("p1s")
        assert w is not None and w.reason.key == "sched.wait.batch" and w.at == pytest.approx(clock() + 120)
        clock.advance(119)
        assert s.check("p1s") is not None
        clock.advance(1)
        assert s.check("p1s") is None  # the oldest is now 2 min old


async def test_rack_rule_counts_only_its_rack(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        rules = StartRules(batch_on=False, groups={"A": GroupRule(True, 1, 5)})
        s = _sched(e, rules, racks={"p1s": "A", "core": "B"})
        s.record("p1s")
        assert s.check("p1s").reason.key == "sched.wait.group"
        assert s.check("core") is None  # another rack, no rule


async def test_heating_rule_and_unknown_counts_as_heating(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        s = _sched(e, StartRules(batch_on=False, heat_on=True, heat_n=1))
        s.record("p1s")
        e.ctl("p1s").push(state=PrintState.PREPARING)
        await wait_until(lambda: e.m.view("p1s")["fields"]["state"]["value"] == "PREPARING")
        assert s.heating() == ["p1s"] and s.check("core").reason.key == "sched.wait.heating"
        e.ctl("p1s").push(state=PrintState.PRINTING, nozzle_temp=219.0, nozzle_target=220.0,
                          bed_temp=60.0, bed_target=60.0)
        await wait_until(lambda: e.m.view("p1s")["fields"]["state"]["value"] == "PRINTING")
        assert s.heating() == [] and s.check("core") is None
        e.ctl("p1s").drop(reachable=False)  # an unknown status counts as heating
        await wait_until(lambda: e.m.view("p1s")["connection"] != "CONNECTED")
        assert s.heating() == ["p1s"]


async def test_second_start_waits_in_queue_until_rules_allow(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        e.svc.scheduler.rules = StartRules(batch_on=True, batch_n=1, batch_gap_min=2)
        j1 = await e.uploaded_job("p1s")
        j2 = await e.uploaded_job("core")
        await e.svc.start_or_queue(j1, "ola", plate_confirmed=True)
        await wait_until(lambda: e.state(j1) == J.START_OBSERVED)
        await e.svc.start_or_queue(j2, "ola", plate_confirmed=True)
        assert e.state(j2) == J.UPLOADED and e.svc.get(j2)["queued_at"]
        plan = e.svc.queue_plan()[j2]
        assert plan["position"] == 1 and 100 < plan["eta_s"] <= 120
        await asyncio.sleep(0.1)
        assert e.ctl("core").start_requests == []  # not yet
        clock.advance(121)
        e.ctl("core").push(state=PrintState.IDLE)  # fresh status after the clock moved
        await wait_until(lambda: e.state(j2) == J.START_OBSERVED, msg="start fra køen")
        assert e.svc.get(j2)["queued_at"] is None
        assert any('"job.ev.queued"' in ev["detail"] for ev in e.svc.events(j2) if ev["detail"])


async def test_queued_start_is_dropped_if_printer_becomes_busy(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        e.svc.scheduler.rules = StartRules(batch_on=True, batch_n=1, batch_gap_min=10)
        e.svc.scheduler.record("p1s")  # another start just now: the queue must wait
        jid = await e.uploaded_job("core")
        await e.svc.start_or_queue(jid, "ola", plate_confirmed=True)
        assert e.svc.get(jid)["queued_at"]
        e.ctl("core").push(state=PrintState.PRINTING, job_name="noe annet")  # started on the screen
        await wait_until(lambda: e.svc.get(jid)["queued_at"] is None, msg="tatt ut av køen")
        assert e.ctl("core").start_requests == []
        assert '"job.ev.unqueued_busy"' in e.svc.events(jid)[-1]["detail"]


async def test_operation_transfers_all_then_confirm_queues_staggered(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        e.svc.scheduler.rules = StartRules(batch_on=True, batch_n=5, batch_gap_min=2)
        fid = _file(e)  # P1S file: does not fit the CORE One
        op, job_ids, skipped = e.svc.create_operation(fid, ["p1s", "core"], "ola")
        assert len(job_ids) == 1 and skipped[0][0] == "core"
        await wait_until(lambda: e.state(job_ids[0]) == J.UPLOADED)
        assert e.ctl("p1s").start_requests == []  # a transfer is not a start
        assert e.svc.confirm_operation(op, "ola") == 1
        await wait_until(lambda: e.state(job_ids[0]) == J.START_OBSERVED)
        e.svc.cancel_operation(op, "ola")
        assert e.svc.operation(op)["cancelled_at"]


def test_start_rules_admin_and_operation_page(web):
    from tests.conftest import csrf_of, login
    svc, factory, jobs, c, tmp = web
    with c:
        login(c)
        c.get("/lang/uk")
        page = c.get("/admin/start-rules")
        assert page.status_code == 200 and "Правила запуску" in page.text
        r = c.post("/admin/start-rules", data={"csrf": csrf_of(page.text), "batch_on": "1", "batch_n": "4",
                                              "batch_gap_min": "1,5", "heat_n": "3", "max_uploads": "2"})
        assert r.status_code == 200 and "Збережено." in r.text
        assert (jobs.scheduler.rules.batch_n, jobs.scheduler.rules.batch_gap_min) == (4, 1.5)
        assert jobs.scheduler.rules.heat_on is False
        bad = c.post("/admin/start-rules", data={"csrf": csrf_of(page.text), "batch_n": "0", "batch_gap_min": "2",
                                                "heat_n": "3", "max_uploads": "2"})
        assert bad.status_code == 400


def test_operation_page_asks_for_printers_per_round_and_gap(web):
    """Multi-start: the fields are shown only when several printers are to be started. The choice is stored on
    the operation.
    """
    import time
    from tests.conftest import csrf_of, login
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")
        fid = jobs.archive.add(files.bgcode(tmp / "s.bgcode"), "brikke.bgcode", "ola")
        end = time.time() + 3
        while time.time() < end and jobs.availability_blockers("core"):
            time.sleep(0.05)
        detail = c.get(f"/files/{fid}").text
        r = c.post(f"/files/{fid}/operations", data={"csrf": csrf_of(detail), "printer_ids": "core"},
                   follow_redirects=False)
        op_url = r.headers["location"]
        end = time.time() + 5
        while time.time() < end and "Запустити на CORE One" not in c.get(op_url).text:
            time.sleep(0.05)
        page = c.get(op_url).text
        assert 'name="batch_n"' not in page  # one printer: nothing to stagger
        r = c.post(f"{op_url}/confirm", data={"csrf": csrf_of(page), "plate_confirmed": "yes",
                                              "batch_n": "2", "batch_gap_min": "7,5"}, follow_redirects=False)
        assert r.status_code == 303
        op = jobs.operation(int(op_url.rsplit("/", 1)[1]))
        assert (op["batch_n"], op["batch_gap_min"]) == (2, 7.5)


# --- part 3: outcome, queue with automatic start, holds and forced start --------------------------
from app.domain.status import PrinterError  # noqa: E402


def _name(e, pid="p1s"):
    return e.m.view(pid)["fields"]["job_name"]["value"]


async def _finish(e, jid, pid="p1s", state=PrintState.FINISHED, errors=None):
    e.ctl(pid).push(state=state, job_name=_name(e, pid), errors=errors or [])
    await wait_until(lambda: e.svc.get(jid)["outcome"] is not None, msg="utfall")
    return e.svc.get(jid)["outcome"]


async def test_outcome_is_followed_and_pause_is_logged(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded_job("p1s")
        await e.svc.request_start(jid, "ola", plate_confirmed=True)
        await wait_until(lambda: e.state(jid) == J.START_OBSERVED)
        name = _name(e)
        e.ctl("p1s").push(state=PrintState.PAUSED, job_name=name)
        await wait_until(lambda: any('"job.ev.paused"' in (ev["detail"] or "") for ev in e.svc.events(jid)))
        e.ctl("p1s").push(state=PrintState.PRINTING, job_name=name)
        await wait_until(lambda: any('"job.ev.resumed"' in (ev["detail"] or "") for ev in e.svc.events(jid)))
        assert await _finish(e, jid) == "FINISHED"
        assert e.svc.hold_reason("p1s") is None


async def test_bambu_cancel_code_gives_cancelled_and_hold(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded_job("p1s")
        await e.svc.request_start(jid, "ola", plate_confirmed=True)
        await wait_until(lambda: e.state(jid) == J.START_OBSERVED)
        out = await _finish(e, jid, state=PrintState.FAILED,
                            errors=[PrinterError("PRINT_ERROR_0300_400C", None, "error")])
        assert out == "CANCELLED"
        assert e.svc.hold_reason("p1s").key == "hold.outcome_cancelled"
        e.svc.release("p1s", "kari")
        assert e.svc.hold_reason("p1s") is None


def _req(e, *, copies=1):
    """One send to a P1S (docs/features/queue-and-start.md)."""
    return e.svc.requests.create(_file(e), user="ola", copies=copies, printer="p1s")


def _ps(e, pid="p1s"):
    return e.svc.requests.printer_status.get(pid)


async def test_auto_queue_holds_after_start_that_did_not_happen(clock, tmp_path):
    """Review 2026-11-24: an unresolved start → NOT_STARTED gave a new job and a new start again and again."""
    async with Env(clock, tmp_path, window=5.0) as e:
        e.ctl("p1s").start_mode = "lost_idle"  # not acknowledged, and the printer stays idle
        _req(e, copies=1)
        await wait_until(lambda: any(j["state"] == J.START_UNCERTAIN for j in e.svc.list()), msg="uavklart")
        for _ in range(16):
            clock.advance(2)
            e.ctl("p1s").push(state=PrintState.IDLE)
            await asyncio.sleep(0.05)
        assert [j["state"] for j in e.svc.list()] == [J.NOT_STARTED]  # no new jobs
        assert e.svc.hold_reason("p1s").key == "hold.not_started"
        await wait_until(lambda: _ps(e) is not None and _ps(e).message.key == "hold.not_started")
        assert _ps(e).release and _ps(e).force and not _ps(e).ok
        e.ctl("p1s").start_mode = "ok"
        e.svc.requests.release("p1s", "kari")  # the operator has checked the printer
        await wait_until(lambda: any(j["state"] == J.START_OBSERVED for j in e.svc.list()), msg="ny start etter frigiving")


async def test_auto_queue_holds_after_rejected_start(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        e.ctl("p1s").start_mode = "busy"  # the printer rejects the start
        rid = _req(e, copies=1)
        await wait_until(lambda: any(j["state"] == J.START_REJECTED for j in e.svc.list()), msg="avvist")
        for _ in range(10):
            clock.advance(2)
            await asyncio.sleep(0.05)
        assert len(e.svc.list()) == 1 and e.svc.hold_reason("p1s").key == "hold.start_rejected"
        assert _ps(e).message.key == "hold.start_rejected"
        assert e.svc.requests.get(rid)["owed"] == 1  # the copy is still owed


async def test_failed_print_ends_the_send_without_a_new_one(clock, tmp_path):
    """K3 (docs/features/queue-and-start.md): the send is finished when the job has started. A failed print gives no new job and no
    hold
        on Attention, because nothing is waiting for the printer.
    """
    async with Env(clock, tmp_path) as e:
        rid = _req(e)
        await wait_until(lambda: any(j["state"] == J.START_OBSERVED for j in e.svc.list()))
        jid = e.svc.list()[0]["id"]
        assert await _finish(e, jid, state=PrintState.FAILED) == "FAILED"
        for _ in range(5):
            clock.advance(2)
            await asyncio.sleep(0.05)
        assert len(e.svc.list()) == 1 and e.svc.requests.get(rid)["owed"] == 0
        assert e.svc.requests.wall_hold("p1s") is None


async def test_foreign_finished_print_gives_a_warning_not_a_hold(clock, tmp_path):
    """K1: a finished job from outside does not hold the queue. The one who sends gets the warning that the part
    may be on the plate.
    """
    async with Env(clock, tmp_path) as e:
        e.ctl("p1s").push(state=PrintState.FINISHED, job_name="noe_fra_studio")
        await wait_until(lambda: e.m.view("p1s")["fields"]["state"]["value"] == "FINISHED")
        f = e.svc.archive.get(_file(e))
        assert [m.key for m in e.svc.requests.warnings("p1s", f)] == ["send.warn.finished"]
        e.svc.requests.send(f["id"], ["p1s"], user="ola")
        await wait_until(lambda: any(j["state"] == J.START_OBSERVED for j in e.svc.list()), msg="startet")


async def test_rejected_start_holds_and_can_be_forced(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        e.ctl("p1s").start_mode = "busy"
        rid = _req(e)
        await wait_until(lambda: _ps(e) is not None and _ps(e).message.key == "hold.start_rejected", msg="hold")
        e.ctl("p1s").start_mode = "ok"
        e.svc.scheduler.rules = StartRules(batch_on=True, batch_n=1, batch_gap_min=60)  # startregel ville ventet
        jid = e.svc.requests.force("p1s", "kari")
        await wait_until(lambda: e.state(jid) == J.START_OBSERVED, msg="tvunget start")
        assert e.svc.get(jid)["force_by"] is None  # the force counted for this one dispatch
        assert ("kari", "request_forced", str(rid), f"p1s job {jid}") in e.audit  # who forced it is in the log
        e.svc.requests.tick()
        assert e.svc.requests.get(rid)["owed"] == 0 and e.svc.requests.wall_hold("p1s") is None


async def test_foreign_cancelled_print_does_not_hold(clock, tmp_path):
    """Operator 2026-11-27: a job from outside that was cancelled does not hold the queue again."""
    async with Env(clock, tmp_path) as e:
        e.ctl("p1s").push(state=PrintState.FAILED, job_name="noe_fra_studio")
        await wait_until(lambda: e.m.view("p1s")["fields"]["state"]["value"] == "FAILED")
        assert [m.key for m in e.svc.requests.warnings("p1s", e.svc.archive.get(_file(e)))] == ["send.warn.stopped"]
        _req(e, copies=1)
        await wait_until(lambda: any(j["state"] == J.START_OBSERVED for j in e.svc.list()), msg="start etter avbrudd")


def test_request_pages(web):
    """Send to printer → request → Jobs › Waiting. The Queues page no longer exists (goes to Waiting)."""
    from tests.conftest import csrf_of, login
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")
        fid = jobs.archive.add(files.bgcode(tmp / "q.bgcode"), "brikke.bgcode", "ola")
        page = c.get(f"/files/{fid}")
        assert f'data-print-files="{fid}"' in page.text and 'id="printDlg"' in page.text
        r = c.post("/requests", data={"csrf": csrf_of(page.text), "file_id": str(fid), "mode": "any",
                                      "model": "CORE One", "copies": "3"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == f"/files/{fid}"  # K4: one copy per printer
        jobs.manager.adapters["core"]  # noqa: B018  CORE One exists in the setup
        jobs.requests.create(fid, user="ola", printer="core")
        w = c.get("/jobs?tab=waiting").text
        assert "brikke.bgcode" in w and "з 1 запущено" in w
        assert c.get("/queues", follow_redirects=False).headers["location"] == "/jobs?tab=waiting"
        assert 'href="/queues"' not in w  # the menu item is gone
        assert 'id="waiting" data-live' in w and 'id="jobTabs"' in w  # selvoppdaterende (files.js)
        rid = jobs.requests.open()[0]["id"]
        # A queue action returns to the waiting list: browsers send no Referer here, and that must not mean Status.
        m = c.post(f"/requests/{rid}/move", data={"csrf": csrf_of(w), "dir": "down"}, follow_redirects=False)
        assert m.status_code == 303 and m.headers["location"] == "/jobs?tab=waiting"
        m = c.post(f"/requests/{rid}/move", data={"csrf": csrf_of(w), "dir": "up"}, follow_redirects=False,
                   headers={"referer": "http://testserver/files/3"})
        assert m.headers["location"] == "/files/3"
        c.post(f"/requests/{rid}/cancel", data={"csrf": csrf_of(w)})
        assert jobs.requests.get(rid)["cancelled_at"]


def test_job_page_shows_lifecycle_outcome_and_local_times(web):
    """UI assessment item 2: life cycle at the top, the outcome instead of "start confirmed", technical details
    collapsed.
    """
    from tests.conftest import login
    from tests.test_web_jobs import upload
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")
        jid = int(upload(c, tmp).headers["location"].rsplit("/", 1)[1])
        page = c.get(f"/jobs/{jid}").text
        assert 'class="timeline"' in page and "Файл перевірено" in page and "<details" in page
        assert 'data-local="datetime"' in page
        jobs.db.execute("UPDATE jobs SET state = 'START_OBSERVED', outcome = 'FINISHED', ended_at = ? WHERE id = ?",
                        ("2026-11-24T10:06:00+00:00", jid))
        page = c.get(f"/jobs/{jid}").text
        assert 'job-headline ok">Завершено' in page
        assert "Завершено" in c.get("/jobs?tab=finished").text  # finished jobs are under "Finished"


def test_trash_shows_confirmation_with_undo(web):
    """UI assessment item 8: "Move to the trash" without a dialog, with a confirmation and "Undo"."""
    from tests.conftest import csrf_of, login
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")
        fid = jobs.archive.add(files.bgcode(tmp / "z.bgcode"), "lokk.bgcode", "ola")
        page = c.get(f"/files/{fid}")
        assert "data-confirm" not in page.text.split(f'action="/files/{fid}/delete"')[1].split(">")[0]
        after = c.post(f"/files/{fid}/delete", data={"csrf": csrf_of(page.text)})  # follows the redirect
        assert "«lokk.bgcode» переміщено в кошик" in after.text and 'value="restore"' in after.text
        assert 'role="status"' in after.text
        assert "переміщено в кошик" not in c.get("/files").text  # shown once
        undone = c.post("/files/bulk", data={"csrf": csrf_of(after.text), "action": "restore", "ids": [str(fid)]})
        assert not jobs.archive.get(fid).get("deleted_at")
        assert "Відновлено: 1" in undone.text


def test_flash_cookie_cannot_inject_text_or_actions(web):
    svc, factory, jobs, c, tmp = web
    from tests.conftest import login
    with c:
        login(c, "ola", "operatør-passord-1")
        c.cookies.set("pf_flash", '{"m":{"k":"job.ev.forced","p":{"user":"x"}},"u":[1]}')
        assert 'id="toast"' not in c.get("/files").text  # only keys that begin with flash.
        c.cookies.set("pf_flash", '{"m":{"k":"flash.saved","p":{}},"u":["1; drop"]}')
        assert 'id="toast"' not in c.get("/files").text  # ugyldige filnumre forkastes


async def test_job_list_tabs_hide_and_delete(clock, tmp_path):
    """Clean-up: finished jobs can be hidden (kept) and shown again; hidden ones can be deleted by the
    administrator.
    """
    async with Env(clock, tmp_path) as e:
        done = await e.uploaded_job("p1s")
        await e.svc.request_start(done, "ola", plate_confirmed=True)
        await wait_until(lambda: e.state(done) == J.START_OBSERVED)
        assert await _finish(e, done) == "FINISHED"
        active = await e.uploaded_job("core")
        assert [j["id"] for j in e.svc.browse("active")] == [active]
        assert [j["id"] for j in e.svc.browse("finished")] == [done]
        assert e.svc.hide([active], "ola") == 0  # jobs in progress are never hidden
        assert e.svc.hide([done], "ola") == 1 and e.svc.tab_counts() == {"active": 1, "finished": 0, "hidden": 1}
        assert e.svc.get(done)["hidden_by"] == "ola"
        assert e.svc.unhide([done], "ola") == 1 and e.svc.tab_counts()["finished"] == 1
        assert e.svc.hide_older(7, "system") == 0  # nettopp avsluttet
        e.db.execute("UPDATE jobs SET ended_at = '2026-01-01T00:00:00+00:00' WHERE id = ?", (done,))
        assert e.svc.hide_older(7, "system") == 1
        assert [j["id"] for j in e.svc.browse("hidden", outcome="FINISHED", q="Lokk")] == [done]
        assert e.svc.delete_hidden(30, "admin") == 0  # hidden now, not 30 days ago
        assert e.svc.delete_hidden(0, "admin") == 1 and e.svc.get(done) is None and e.svc.events(done) == []




def test_archive_cards_versions_and_group_actions(web):
    """The archive (docs/features/queue-and-start.md): status line, collapsible folder tree, cards with a file type badge, and
    versions as one card
        with all the files as alternatives in the print dialog.
    """
    from tests.conftest import csrf_of, login
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")
        a = jobs.archive.add(files.bgcode(tmp / "a.bgcode"), "del_core.bgcode", "ola")
        b = jobs.archive.add(files.bgcode(tmp / "b.bgcode", model="MK4S"), "del_mk4.bgcode", "ola")
        top = jobs.archive.create_folder("Kunder", None, "ola")
        jobs.archive.create_folder("Ola", top, "ola")
        page = c.get("/files?view=grid").text
        assert 'class="panel files-statbar"' in page and 'id="folderTree"' in page and 'class="tree-tog"' in page
        assert '<span class="file-badge">BGCODE</span>' in page and 'id="bulkPrint"' in page
        r = c.post("/files/bulk", data={"csrf": csrf_of(page), "action": "group", "ids": [str(a), str(b)]})
        assert "Згруповано як версії" in r.text
        page = c.get("/files?view=grid").text
        card = page.split("class=\"file-card\"")[1].split("</article>")[0]
        assert page.count('class="file-card"') == 1 and "Версій: 2" in card and f'data-print-files="{a},{b}"' in card
        assert f'data-print-files="{a},{b}"' in c.get(f"/files/{b}").text
        c.post("/files/bulk", data={"csrf": csrf_of(page), "action": "ungroup", "ids": [str(b)]})
        assert c.get("/files?view=grid").text.count('class="file-card"') == 2


async def test_finished_warning_without_job_name_has_no_placeholder(clock, tmp_path):
    """Physical test 2026-11-29: a CORE One on Finished does not report a job name. The warning must not say
    "(?)".
    """
    async with Env(clock, tmp_path) as e:
        e.ctl("p1s").push(state=PrintState.FINISHED, job_name="")
        await wait_until(lambda: e.m.view("p1s")["fields"]["state"]["value"] == "FINISHED")
        f = e.svc.archive.get(_file(e))
        assert [m.key for m in e.svc.requests.warnings("p1s", f)] == ["send.warn.finished_unnamed"]


def test_archive_shows_how_many_printers_are_ready(web):
    """Measured 2026-12-06: each card and each row shows how many printers can accept the file now, and the numbers
        are fetched again from /api/files/ready while the archive is open.
    """
    from tests.conftest import login
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")
        fit = jobs.archive.add(files.bgcode(tmp / "y.bgcode"), "brikke.bgcode", "ola")
        other = jobs.archive.add(files.bambu_3mf(tmp / "x.gcode.3mf", model_id="N7"), "annen.gcode.3mf", "ola")
        counts = c.get(f"/api/files/ready?ids={fit},{other},999").json()
        assert set(counts) == {str(fit), str(other)} and counts[str(other)] == 0
        assert counts[str(fit)] == 1  # the CORE One printer in the setup is idle
        page = c.get("/files").text
        assert f'data-ready-for="{fit}"' in page and "Готових: 1" in page and "Немає готових" in page
        lst = c.get("/files?view=list").text
        assert "<th>Готові</th>" in lst and f'data-ready-for="{other}"' in lst
