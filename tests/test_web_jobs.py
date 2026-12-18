"""Job flow through the web interface with simulated printers."""
from __future__ import annotations

import dataclasses
import time

import pytest
from fastapi.testclient import TestClient

from app.adapters.registry import AdapterFactory
from app.domain.jobs import JobService, JobServiceConfig
from app.domain.manager import StatusManager
from app.domain.status import PrintState
from app.web.app import create_app
from tests.conftest import CORE, FAST, VIEWER_PW, Services, csrf_of, features_on, login
from tests.fakes import files

PRUSA = dataclasses.replace(CORE, feeder="single")


@pytest.fixture
def web(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    svc.auth.create_user("ola", "operatør-passord-1", "operator")
    factory = AdapterFactory()
    manager = StatusManager([PRUSA], factory, backoff=FAST, watchdog_interval_s=0.05)
    factory.controls["core"].set_initial(state=PrintState.IDLE, nozzle_diameter=0.4, errors=[], job_name=None)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    client = TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs))
    return svc, factory, jobs, client, tmp_path


def wait_state(c, job_id, state, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        j = c.get(f"/api/jobs/{job_id}").json()
        if j["state"] == state:
            return j
        time.sleep(0.05)
    raise AssertionError(f"Jobb {job_id} nådde ikke {state}: {j}")


def upload(c, tmp_path, **kw):
    p = files.bgcode(tmp_path / "in.bgcode", **kw)
    page = c.get("/jobs")
    with open(p, "rb") as f:
        return c.post("/jobs", data={"csrf": csrf_of(page.text), "printer_id": "core", "material": "PETG"},
                      files={"file": ("brikke PETG.bgcode", f, "application/octet-stream")}, follow_redirects=False)


def test_full_flow_through_web(web):
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")  # Ukrainian texts
        wait = time.time() + 3
        while time.time() < wait and not c.get("/api/printers").json()[0]["fields"]["state"]["known"]:
            time.sleep(0.05)
        r = upload(c, tmp)
        assert r.status_code == 303
        jid = int(r.headers["location"].rsplit("/", 1)[1])
        page = c.get(f"/jobs/{jid}").text
        assert "Профіль файлу в порядку, не передано" in page and "Передати на принтер" in page
        c.post(f"/jobs/{jid}/transfer", data={"csrf": csrf_of(page)})
        wait_state(c, jid, "UPLOADED")
        page = c.get(f"/jobs/{jid}").text
        assert "Передано й підтверджено на принтері, не запущено" in page
        assert factory.controls["core"].start_requests == []
        r = c.post(f"/jobs/{jid}/start", data={"csrf": csrf_of(page), "plate_confirmed": "ja"}, follow_redirects=False)
        assert r.status_code == 303
        wait_state(c, jid, "START_OBSERVED")
        # A double click after the start: no new request
        c.post(f"/jobs/{jid}/start", data={"csrf": csrf_of(page), "plate_confirmed": "ja"})
        assert len(factory.controls["core"].start_requests) == 1
        assert "Запуск підтверджено статусом принтера" in c.get(f"/jobs/{jid}").text


def test_wrong_profile_shows_reasons_and_no_actions(web):
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")  # Ukrainian texts
        r = upload(c, tmp, model="COREONEL")
        jid = int(r.headers["location"].rsplit("/", 1)[1])
        page = c.get(f"/jobs/{jid}").text
        assert "Профіль файлу не підходить" in page and "Prusa CORE One L" in page  # B5: the model name, not the code
        assert "Передати на принтер" not in page and "Запустити друк" not in page


def test_viewer_can_look_but_not_act(web):
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "leser", VIEWER_PW)
        page = c.get("/jobs")
        assert page.status_code == 200 and "New job" not in page.text
        r = upload(c, tmp)
        assert r.status_code == 403


def test_csrf_required_for_actions(web):
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")  # Ukrainian texts
        jid = int(upload(c, tmp).headers["location"].rsplit("/", 1)[1])
        assert c.post(f"/jobs/{jid}/transfer", data={"csrf": "feil"}).status_code == 403
        p = files.bgcode(tmp / "x.bgcode")
        with open(p, "rb") as f:
            r = c.post("/jobs", data={"csrf": "feil", "printer_id": "core", "material": "PETG"},
                       files={"file": ("x.bgcode", f)})
        assert r.status_code == 403


def test_jobs_page_has_one_way_to_a_new_job(web):
    """B6: a new job is started from the archive; Jobs has no upload of its own."""
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")
        page = c.get("/jobs").text
        assert 'href="/files">Нове завдання</a>' in page and 'type="file"' not in page


def test_file_times_are_shown_in_local_time(web):
    """A4: "Added" and the archive list show local time in the browser (UTC is only a fallback without scripts).
    """
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        p = files.bgcode(tmp / "tid.bgcode")
        page = c.get("/files")
        r = c.post("/files", data={"csrf": csrf_of(page.text)},
                   files={"file": ("tid.bgcode", p.read_bytes(), "application/octet-stream")}, follow_redirects=False)
        fid = int(r.headers["location"].split("?")[0].rsplit("/", 1)[1])
        detail = c.get(f"/files/{fid}").text
        assert 'data-local="datetime"' in detail and "UTC</time>" in detail
        assert 'data-local="date"' in c.get("/files?view=list").text


def test_not_fitting_is_grouped_with_the_action_first(web):
    """Operator 2026-12-03: "Does not fit" shows one line per model and nozzle with a count, not one line per
    printer.
        Without a slicer it says what must be done. The list per printer is behind "Show printers".
    """
    svc, factory, jobs, c, tmp = web
    features_on(svc.db, "slicing")  # switched on without a slicer: the page says what must be done
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")
        wait = time.time() + 3
        while time.time() < wait and not c.get("/api/printers").json()[0]["fields"]["state"]["known"]:
            time.sleep(0.05)
        p = files.bgcode(tmp / "dyse.bgcode", nozzle="0.6")
        page = c.get("/files")
        r = c.post("/files", data={"csrf": csrf_of(page.text)},
                   files={"file": ("dyse.bgcode", p.read_bytes(), "application/octet-stream")}, follow_redirects=False)
        fid = int(r.headers["location"].split("?")[0].rsplit("/", 1)[1])
        detail = c.get(f"/files/{fid}").text
        section = detail[detail.index('class="notfit'):]
        assert "Не підходить (1)" in section and "<b>CORE One</b> · 0,4 mm" in section and "Принтерів: 1" in section
        assert "Слайсер не налаштовано" in section and "/slice" not in section  # no button without a slicer
        assert section.index('class="notfit-groups"') < section.index("Показати принтери (1)")
