"""Design review before deploy (2026-11-24), A1–A3: plate confirmation only for an idle and connected printer,
the printer follows along from the panel, and one named start confirmation.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

import pytest

from app.domain import jobs as J
from app.domain.scheduler import StartRules
from app.domain.status import PrintState
from tests.conftest import csrf_of, login, raises_key, wait_until
from tests.fakes import files
from tests.test_jobs import Env
from tests.test_web_jobs import web  # noqa: F401  (fikstur)

pytestmark = pytest.mark.anyio


def _core_file(e):
    src = files.bgcode(e.tmp / f"in_{len(e.svc.archive.files(None))}.bgcode")
    return e.svc.archive.add(src, "brikke.bgcode", "operatør")


# --- A1: confirmation only for an idle and connected printer ---------------------------------------
async def test_plate_cannot_be_confirmed_while_printer_prints(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        jid = e.new_job("core")
        e.ctl("core").push(state=PrintState.PRINTING, job_name="noe annet")
        await wait_until(lambda: e.m.view("core")["fields"]["state"]["value"] == "PRINTING")
        with raises_key(J.JobError, "job.block.not_idle"):
            await e.svc.start_or_queue(jid, "ola", plate_confirmed=True)
        assert e.svc.get(jid)["queued_at"] is None


async def test_operation_skips_busy_printer_and_confirm_refuses_it(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        fid = _core_file(e)
        e.ctl("core").push(state=PrintState.PRINTING, job_name="noe annet")
        await wait_until(lambda: e.m.view("core")["fields"]["state"]["value"] == "PRINTING")
        with raises_key(J.JobError, "job.block.not_idle"):  # the only chosen printer: the cause is shown
            e.svc.create_operation(fid, ["core"], "ola")
        e.ctl("core").push(state=PrintState.IDLE)
        await wait_until(lambda: e.m.view("core")["fields"]["state"]["value"] == "IDLE")
        op, job_ids, _ = e.svc.create_operation(fid, ["core"], "ola")
        await wait_until(lambda: e.state(job_ids[0]) == J.UPLOADED)
        e.ctl("core").push(state=PrintState.PRINTING, job_name="noe annet")  # started on the screen before the confirmation
        await wait_until(lambda: e.m.view("core")["fields"]["state"]["value"] == "PRINTING")
        with raises_key(J.JobError, "op.err.not_ready"):
            e.svc.confirm_operation(op, "ola")
        assert e.svc.get(job_ids[0])["queued_at"] is None


async def test_queued_start_survives_short_lost_contact_until_printer_starts_something_else(clock, tmp_path):
    """K3 (docs/features/queue-and-start.md): a short loss of contact or a restart of the app does not stop a send in the start
    queue. If
        the printer has got another job name, it has started something else, and the job is taken out.
    """
    async with Env(clock, tmp_path) as e:
        e.svc.scheduler.rules = StartRules(batch_on=True, batch_n=1, batch_gap_min=10)
        e.svc.scheduler.record("p1s")  # another start just now: the queue must wait
        jid = await e.uploaded_job("core")
        await e.svc.start_or_queue(jid, "ola", plate_confirmed=True)
        session = e.m.snapshot("core").session
        e.ctl("core").drop(reachable=True)
        await wait_until(lambda: e.m.snapshot("core").session > session, msg="ny økt")
        e.svc._queued_session.clear()  # as after a restart
        await e.svc.schedule_tick()
        assert e.svc.get(jid)["queued_at"]
        e.ctl("core").push(state=PrintState.FINISHED, job_name="fra_skjermen")
        await wait_until(lambda: e.svc.get(jid)["queued_at"] is None, msg="tatt ut av køen")
        assert e.ctl("core").start_requests == []
        assert '"job.ev.unqueued_reconnected"' in e.svc.events(jid)[-1]["detail"]



async def test_removed_printer_does_not_stop_the_queue_for_the_others(clock, tmp_path):
    """ChatGPT review 2026-12-01, item 4: a job in the start queue on a printer that was deleted or turned off
    gave
        a KeyError every round, and the jobs behind it never started. Now it is taken out with a reason, and the rest of the queue runs.
    """
    async with Env(clock, tmp_path) as e:
        e.svc.scheduler.rules = StartRules(batch_on=True, batch_n=1, batch_gap_min=10)
        e.svc.scheduler.record("core")  # another start just now: both must wait in the queue
        gone = await e.uploaded_job("p1s")
        other = await e.uploaded_job("core")
        await e.svc.start_or_queue(gone, "ola", plate_confirmed=True)
        await e.svc.start_or_queue(other, "ola", plate_confirmed=True)
        assert e.svc.get(gone)["queued_at"] and e.svc.get(other)["queued_at"]
        await e.m.remove("p1s")
        e.svc.scheduler._history.clear()
        e.svc.scheduler.rules = StartRules(batch_on=False)
        await wait_until(lambda: e.svc.get(gone)["queued_at"] is None, msg="tatt ut av køen")
        assert '"job.ev.unqueued_printer_missing"' in e.svc.events(gone)[-1]["detail"]
        await wait_until(lambda: e.ctl("core").start_requests, msg="neste i køen startet")

# --- A2 and A3 in the browser -----------------------------------------------------------------
def _wait_nozzle(c):
    end = time.time() + 3
    while time.time() < end and not c.get("/api/printers").json()[0]["fields"]["nozzle_diameter"]["known"]:
        time.sleep(0.05)


def _upload(c, tmp, name="brikke.bgcode", printer=None, **kw):
    p = files.bgcode(tmp / f"x_{name}", **kw)
    page = c.get("/files")
    data = {"csrf": csrf_of(page.text)}
    if printer:
        data["printer"] = printer
    return c.post("/files", data=data, files={"file": (name, p.read_bytes(), "application/octet-stream")},
                  follow_redirects=False)


def test_printer_follows_from_panel_to_file_and_named_start(web):  # noqa: F811
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/nb")
        _wait_nozzle(c)
        r = _upload(c, tmp, printer="core")
        assert r.status_code == 303 and r.headers["location"].endswith("?printer=core")
        fid = int(r.headers["location"].split("?")[0].rsplit("/", 1)[1])
        _upload(c, tmp, name="feil.bgcode", model="MK4S")  # does not fit the CORE One

        archive = c.get("/files?printer=core").text
        assert "Sender til CORE One" in archive and "brikke.bgcode" in archive and "feil.bgcode" not in archive
        assert f'href="/files/{fid}?printer=core"' in archive

        detail = c.get(f"/files/{fid}?printer=core").text
        assert "Sender til CORE One" in detail
        assert f'data-print-files="{fid}" data-print-printer="core"' in detail  # the printer is chosen in the dialog

        r = c.post(f"/files/{fid}/operations", data={"csrf": csrf_of(detail), "printer_ids": "core",
                                                     "plate_mode": "group"}, follow_redirects=False)
        assert r.status_code == 303
        op_url = r.headers["location"]
        end = time.time() + 5
        while time.time() < end and "Start på CORE One" not in c.get(op_url).text:
            time.sleep(0.05)
        page = c.get(op_url).text
        assert "Start brikke.bgcode på CORE One" in page  # the heading names the file and the printer
        assert "Start på CORE One" in page and "Flerstart" not in page and "forskjøvet" not in page
        assert 'data-confirm="' not in page.split('action="/operations/')[1].split("</form>")[0]  # no extra dialog


def test_send_refuses_busy_printers_and_warns_for_finished_ones(web):  # noqa: F811
    """K1 and K2 (docs/features/queue-and-start.md): a printer that is printing cannot get the file. A finished printer gives the
    warning
        "Are you sure the printer is ready?", and "Send anyway" sends at once.
    """
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/nb")
        _wait_nozzle(c)
        fid = int(_upload(c, tmp).headers["location"].rsplit("/", 1)[1])
        factory.controls["core"].push(state=PrintState.PRINTING, job_name="noe annet")
        end = time.time() + 3
        while time.time() < end and c.get("/api/printers").json()[0]["fields"]["state"]["value"] != "PRINTING":
            time.sleep(0.05)
        detail = c.get(f"/files/{fid}").text
        opts = c.get(f"/api/print-options?files={fid}").json()
        assert [p["status"] for p in opts["printers"] if p["id"] == "core"] == ["busy"]  # cannot be chosen
        r = c.post("/requests", data={"csrf": csrf_of(detail), "file_id": str(fid), "mode": "printers",
                                      "printer_ids": "core"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == f"/files/{fid}" and jobs.requests.open() == []
        factory.controls["core"].push(state=PrintState.FINISHED, job_name="noe annet")
        end = time.time() + 3
        while time.time() < end and c.get("/api/printers").json()[0]["fields"]["state"]["value"] != "FINISHED":
            time.sleep(0.05)
        warn = c.post("/requests", data={"csrf": csrf_of(detail), "file_id": str(fid), "mode": "printers",
                                         "printer_ids": "core"}, follow_redirects=False)
        assert warn.status_code == 200 and "Er du sikker på at skriveren er klar?" in warn.text
        assert "Forrige utskrift (noe annet) er ferdig" in warn.text and jobs.requests.open() == []
        old_yes = c.post("/requests", data={"csrf": csrf_of(warn.text), "file_id": str(fid), "mode": "printers",
                                            "printer_ids": "core", "confirm": "1"}, follow_redirects=False)
        assert old_yes.status_code == 200 and jobs.requests.open() == []  # a general yes does not count (item 5)
        key = re.search(r'name="confirm" value="([0-9a-f]+)"', warn.text).group(1)
        r = c.post("/requests", data={"csrf": csrf_of(warn.text), "file_id": str(fid), "mode": "printers",
                                      "printer_ids": "core", "confirm": key}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/jobs?tab=waiting"
        [req] = [x for x in jobs.requests.open()] or [jobs.requests.get(1)]
        assert req["override_by"] == "ola"
        end = time.time() + 5
        while time.time() < end and not factory.controls["core"].start_requests:
            time.sleep(0.05)
        assert factory.controls["core"].start_requests


def test_idle_printer_starts_right_away_without_questions(web):  # noqa: F811
    """K1: an idle printer with nothing to report gets the file at once, without a checkbox or a warning."""
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/nb")
        _wait_nozzle(c)
        fid = int(_upload(c, tmp).headers["location"].rsplit("/", 1)[1])
        detail = c.get(f"/files/{fid}").text
        assert 'name="copies"' not in detail
        r = c.post("/requests", data={"csrf": csrf_of(detail), "file_id": str(fid), "mode": "printers",
                                      "printer_ids": "core"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/jobs?tab=waiting"
        end = time.time() + 5
        while time.time() < end and not factory.controls["core"].start_requests:
            time.sleep(0.05)
        assert factory.controls["core"].start_requests
        assert not jobs.requests.get(1)["override_by"]


def test_idle_card_offers_print_k13(web):  # noqa: F811
    """K13: an idle card gets "Print" as its single action, but not when something is waiting for the printer.
    """
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/nb")
        _wait_nozzle(c)
        end = time.time() + 3
        while time.time() < end and c.get("/api/wall").json()["tiles"][0]["cls"] != "idle":
            time.sleep(0.05)
        assert c.get("/api/wall").json()["tiles"][0]["card_action"] == "print"
        fid = int(_upload(c, tmp).headers["location"].rsplit("/", 1)[1])
        jobs.requests.create(fid, user="ola", copies=1, printer="core")
        factory.controls["core"].push(state=PrintState.PRINTING, job_name="noe annet")
        end = time.time() + 3
        while time.time() < end and c.get("/api/wall").json()["tiles"][0]["cls"] != "print":
            time.sleep(0.05)
        jobs.requests.tick()
        factory.controls["core"].push(state=PrintState.IDLE, job_name=None)
        tile = c.get("/api/wall").json()["tiles"][0]
        assert tile["card_action"] != "print"


def test_activity_api_and_popup_markup(web):  # noqa: F811
    """Messages about the background: the stack exists on the pages, the choice is under Settings, and the API
    gives new
        messages after ``after`` in the user's language.
    """
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/nb")
        assert 'id="actStack"' in c.get("/files").text and 'id="actToggle"' in c.get("/settings").text
        first = c.get("/api/activity").json()
        assert first["events"] == [] and first["batches"] == []
        _wait_nozzle(c)
        fid = int(_upload(c, tmp).headers["location"].rsplit("/", 1)[1])
        detail = c.get(f"/files/{fid}").text
        c.post("/requests", data={"csrf": csrf_of(detail), "file_id": str(fid), "mode": "printers",
                                  "printer_ids": "core"}, follow_redirects=False)
        end = time.time() + 5
        while time.time() < end and not factory.controls["core"].start_requests:
            time.sleep(0.05)
        d = c.get(f"/api/activity?after={first['seq']}").json()
        texts = [e["text"] for e in d["events"]]
        assert any(t.startswith("CORE One: start sendt") for t in texts), texts
        assert all(e["level"] == "info" for e in d["events"]) and d["seq"] > first["seq"]
        assert c.get("/api/activity?after=999999").json()["events"] == []  # after a restart: from the newest


def test_print_options_list_printers_alternatives_and_hide_address(web):  # noqa: F811
    """The print dialog fetches files, printers with status and which file each gets. The address is included
    only on request.
    """
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/nb")
        _wait_nozzle(c)
        fid = int(_upload(c, tmp).headers["location"].rsplit("/", 1)[1])
        d = c.get(f"/api/print-options?files={fid}").json()
        core = next(p for p in d["printers"] if p["id"] == "core")
        assert core["status"] == "ready" and core["file_id"] == fid and "ip" not in core
        assert d["models"] == ["CORE One"] and d["files"][0]["name"] == "brikke.bgcode" and "PETG" in d["materials"]
        # Item 16 (2026-12-09): no choice of what the cards show, and never the address
        assert "ip" not in next(p for p in c.get(f"/api/print-options?files={fid}&ip=1").json()["printers"] if p["id"] == "core")
        assert 'id="printFields"' not in c.get("/settings").text
        r = c.post("/api/requests", json={"file_ids": [fid], "printers": ["core"]},
                   headers={"X-CSRF-Token": d["csrf"]})
        assert r.json()["ok"] and len(r.json()["requests"]) == 1


def test_send_anyway_only_confirms_the_warning_that_was_shown(web):  # noqa: F811
    """ChatGPT review 2026-12-01, item 5: "Send anyway" applies to the warning the operator saw. A general yes,
    or a
        yes to a warning that has changed, gives a new warning instead of a send.
    """
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/nb")
        _wait_nozzle(c)
        fid = int(_upload(c, tmp).headers["location"].rsplit("/", 1)[1])
        csrf = c.get(f"/api/print-options?files={fid}").json()["csrf"]

        def post(**kw):
            return c.post("/api/requests", json={"file_ids": [fid], "printers": ["core"], **kw},
                          headers={"X-CSRF-Token": csrf})

        def state_is(v):
            end = time.time() + 3
            while time.time() < end and c.get("/api/printers").json()[0]["fields"]["state"]["value"] != v:
                time.sleep(0.05)

        factory.controls["core"].push(state=PrintState.FINISHED, job_name="noe annet")
        state_is("FINISHED")
        first = post()
        assert first.status_code == 409 and first.json()["confirm"] and not first.json()["changed"]
        key = first.json()["confirm_key"]
        assert post(confirm=True).status_code == 409 and jobs.requests.open() == []  # gammelt generelt ja
        factory.controls["core"].push(state=PrintState.STOPPED, job_name="noe annet")  # nytt varsel
        state_is("STOPPED")
        changed = post(confirm=key)
        assert changed.status_code == 409 and changed.json()["changed"] and jobs.requests.open() == []
        assert changed.json()["confirm_key"] != key
        ok = post(confirm=changed.json()["confirm_key"])
        assert ok.status_code == 200 and ok.json()["ok"] and len(ok.json()["requests"]) == 1


def test_form_send_anyway_with_a_blocked_printer_sends_on_first_click(tmp_path):
    """Code review 2026-12-01: on the form page the warning was shown again when one of the printers could not
    get the file,
        because the key included the blocked printer while the form sent only the others back.
    """
    import dataclasses
    from fastapi.testclient import TestClient
    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.web.app import create_app
    from tests.conftest import CORE, FAST, Services
    svc = Services(str(tmp_path / "db.sqlite3"))
    svc.auth.create_user("ola", "operatør-passord-1", "operator")
    factory = AdapterFactory()
    a = dataclasses.replace(CORE, feeder="single")
    b = dataclasses.replace(CORE, id="core2", name="CORE One 2", feeder="single")
    manager = StatusManager([a, b], factory, backoff=FAST, watchdog_interval_s=0.05)
    factory.controls["core"].set_initial(state=PrintState.FINISHED, nozzle_diameter=0.4, errors=[], job_name="noe annet")
    factory.controls["core2"].set_initial(state=PrintState.PRINTING, nozzle_diameter=0.4, errors=[], job_name="pågår")
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    c = TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs))
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/nb")
        end = time.time() + 3
        # Wait for everything the warning is built from: nozzle and state for both printers. Waiting for the
        # nozzle alone let the state arrive between the warning and the click now and then, which changed the key.
        want = {"core": "FINISHED", "core2": "PRINTING"}

        def ready() -> bool:
            ps = {p["id"]: p["fields"] for p in c.get("/api/printers").json()}
            return all(pid in ps and ps[pid]["nozzle_diameter"]["known"] and ps[pid]["state"]["value"] == st
                       for pid, st in want.items())
        while time.time() < end and not ready():
            time.sleep(0.05)
        assert ready()
        fid = int(_upload(c, tmp_path).headers["location"].rsplit("/", 1)[1])
        detail = c.get(f"/files/{fid}").text
        warn = c.post("/requests", data={"csrf": csrf_of(detail), "file_id": str(fid), "mode": "printers",
                                         "printer_ids": ["core", "core2"]}, follow_redirects=False)
        assert warn.status_code == 200 and "CORE One 2" in warn.text  # the blocked one is in the warning
        fields: dict = {}
        for k, v in re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)">', warn.text):
            fields.setdefault(k, []).append(v)
        r = c.post("/requests", data=fields, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/jobs?tab=waiting"  # the first click sends
        # One send was made, to the free printer. It is counted in the database: on a fast machine the job has
        # already started, and the send is then no longer open (found in CI 2026-12-07).
        sent = jobs.db.all("SELECT * FROM print_requests")
        assert len(sent) == 1 and "core2" not in str(dict(sent[0]))


async def test_failing_queue_job_is_logged_once_not_every_round(clock, tmp_path, caplog, monkeypatch):
    """Code review 2026-12-01: a job that fails in the start queue must not fill the log with an error message
    every second.
    """
    async with Env(clock, tmp_path) as e:
        e.svc.scheduler.rules = StartRules(batch_on=True, batch_n=1, batch_gap_min=10)
        e.svc.scheduler.record("core")
        jid = await e.uploaded_job("core")
        await e.svc.start_or_queue(jid, "ola", plate_confirmed=True)
        monkeypatch.setattr(e.svc, "_tick_one", lambda *a: (_ for _ in ()).throw(RuntimeError("feil i jobben")))
        caplog.clear()
        for _ in range(5):
            await e.svc.schedule_tick()
        assert sum("Start queue: job" in r.getMessage() for r in caplog.records) == 1


def test_timelapse_choice_goes_from_the_send_to_the_start_command_and_racks_are_named(web):  # noqa: F811
    """Feedback 24 (2026-12-07): a choice to record a timelapse, off unless ticked. And the print dialog gets
    what it needs to put the printers under their racks."""
    from app.adapters.base import RemoteFile, StartSpec
    from app.adapters.bambu.codec import project_file
    svc, factory, jobs, c, tmp = web
    kw = dict(name="a.gcode.3mf", subtask_name="a", plate_param="Metadata/plate_1.gcode", md5="0" * 32, feeder="external")
    assert project_file("1", **kw)["print"]["timelapse"] is False
    assert project_file("1", timelapse=True, **kw)["print"]["timelapse"] is True
    assert StartSpec(remote=RemoteFile("sdcard", "a", "a", 1), marker="m").timelapse is False
    with c:
        login(c, "ola", "operatør-passord-1")
        _wait_nozzle(c)
        fid = int(_upload(c, tmp).headers["location"].rsplit("/", 1)[1])
        d = c.get(f"/api/print-options?files={fid}").json()
        assert isinstance(d["rack_order"], list) and "timelapse" in d
        assert all("rack_id" in p and "vendor" in p for p in d["printers"])
        r = c.post("/api/requests", json={"file_ids": [fid], "printers": ["core"], "timelapse": True},
                   headers={"X-CSRF-Token": d["csrf"]})
        assert r.status_code == 200, r.text
        rid = r.json()["requests"][0]
        assert jobs.db.one("SELECT timelapse FROM print_requests WHERE id = ?", (rid,))["timelapse"] == 1
        end = time.time() + 3
        row = None
        while time.time() < end and row is None:
            row = jobs.db.one("SELECT timelapse FROM jobs WHERE request_id = ?", (rid,))
            time.sleep(0.05)
        assert row is not None and row["timelapse"] == 1
    js = (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "print.js").read_text(encoding="utf-8")
    # Anything but a plain true leaves it off
    q = (Path(__file__).resolve().parents[1] / "app" / "web" / "queues.py").read_text(encoding="utf-8")
    assert '"timelapse": data.get("timelapse") is True' in q
    assert "data-rack-all" in js and "selectable(p)" in js and "if (timelapse) b.timelapse = true;" in js
