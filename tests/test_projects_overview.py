"""Projects: the project pages and the Overview tab: the status bar, Waiting to be cleared, Printers in the project,
the forecast, the TV wall's band and the CSV."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.domain import projects as P
from app.domain.status import PrintState
from tests.conftest import wait_until
from tests.test_background_queue import Farm
from tests.test_projects import _plate_jobs, _print_one, _project


# --- from test_projects_overview_live.py: The project Overview tab's live part (operator 2026-12-08): the status bar, Waiting to be cleared with the
anyio = pytest.mark.anyio


@pytest.fixture(autouse=True)
def _no_undo_wait(monkeypatch):
    monkeypatch.setattr(P, "UNDO_S", 0.0)
    monkeypatch.setattr(P, "UNDO_GRACE_S", 0.5)  # an Undo right after still counts; the grace: test_projects_clearing


@anyio
async def test_the_rows_put_what_needs_a_person_first_and_the_bar_keeps_rejected_apart(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        pid, part, _ = _project(e, target=10, printers=("p1", "p2"))
        e.svc.requests.tick()  # a round: the tiles get "Ready for projects"
        rows = ps.printer_rows(pid)
        assert [(r["id"], r["state"], r["reserved"]) for r in rows] == [("p1", "idle", True), ("p2", "idle", True)]
        assert all(r["can_ready"] for r in rows)  # the tile's "Ready for projects", from the last round
        ps.clear("p1", None, "ola")
        ps.clear("p2", None, "ola")
        await wait_until(lambda: _plate_jobs(e, "p1") and _plate_jobs(e, "p2"), msg="both pulled")
        await wait_until(lambda: all(j["state"] == "START_OBSERVED" for j in e.jobs()), msg="both started")
        e.f.controls["p2"].push(progress_pct=40.0, remaining_s=900)
        e.f.controls["p1"].push(progress_pct=80.0, remaining_s=120)
        await wait_until(lambda: e.m.snapshot("p2").get("remaining_s").value == 900, msg="p2 progress")
        await wait_until(lambda: e.m.snapshot("p1").get("remaining_s").value == 120, msg="p1 progress")
        rows = ps.printer_rows(pid)
        assert [(r["id"], r["state"], r["pct"]) for r in rows] == [("p1", "printing", 80), ("p2", "printing", 40)]
        assert rows[0]["part"] == "Bracket" and rows[0]["parts_per_plate"] == 2 and rows[0]["finish"]
        # p2 finishes: it needs a person and comes first, with its plate; nothing new is pulled until it is cleared.
        await _print_one(e, "p2")
        rows = ps.printer_rows(pid)
        assert (rows[0]["id"], rows[0]["state"], rows[0]["part"], rows[0]["parts_per_plate"]) == ("p2", "to_clear",
                                                                                                    "Bracket", 2)
        [w] = [w for w in ps.waiting_to_be_cleared() if w["project_id"] == pid]
        assert w["printer_id"] == "p2"
        assert [n["printer_id"] for n in ps.card(pid)["needs"] if n["kind"] == "clear"] == ["p2"]
        ps.clear("p2", "rejected", "ola")
        sm = ps.summary(pid)
        assert (sm["good"], sm["progress"], sm["rejected"], sm["target"]) == (0, 2, 2, 10)
        assert sm["left"] == 8 and sm["forecast"]["earliest"]
        assert [n for n in ps.card(pid)["needs"] if n["kind"] == "clear"] == []


@anyio
async def test_a_blocked_printer_and_one_without_contact(clock, tmp_path, monkeypatch):
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        pid, part, _ = _project(e, target=20, printers=("p1", "p2"))
        monkeypatch.setattr(ps, "blocked", lambda active_only=True: {(part, "p1")})  # three Rejected in a row
        e.f.controls["p2"].drop()
        await wait_until(lambda: e.m.snapshot("p2").connection.value != "CONNECTED", msg="p2 gone")
        rows = {r["id"]: r for r in ps.printer_rows(pid)}
        assert rows["p1"]["state"] == "blocked" and rows["p1"]["blocked"][0]["part"] == "Bracket"
        assert rows["p2"]["state"] == "off"
        assert [r["id"] for r in ps.printer_rows(pid)] == ["p1", "p2"]  # needs a person first, no contact last


def test_the_overview_and_its_live_part_through_the_web_app(tmp_path):
    """The Overview tab has the status bar and the printers; /live gives the same part; a viewer gets no buttons."""
    from fastapi.testclient import TestClient

    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.features import Features
    from app.web.app import create_app
    from tests.conftest import FAST, VIEWER_PW, Services, csrf_of, login
    from tests.fakes import files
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
        ps = jobs.projects
        pid = ps.create("Brackets", reference="PO-9", priority="high", user="ola")
        part = ps.add_part(pid, "Bracket", 10, "ola")
        fid = jobs.archive.add(files.bgcode(tmp_path / "b.bgcode"), "bracket.bgcode", "ola")
        pf = ps.add_file(part, fid, "ola")
        ps.set_per_plate(pf, 2, "ola")
        ps.approve(pf, "ola")
        ps.allocate(pid, "printer", "core", "ola")
        ps.activate(pid, "ola")
        # A plate that has ended and waits to be cleared on "core".
        when = "2026-12-08T10:00:00+00:00"
        jid = svc.db.execute(
            "INSERT INTO jobs (printer_id, printer_name, printer_model, original_name, stored_path, sha256, size, "
            "material, profile, verdict, verdict_reasons, marker, remote_name, state, outcome, created_by, created_at, "
            "updated_at, ended_at) VALUES ('core', 'Core', 'CORE One', 'bracket.bgcode', '', '', 0, '', '{}', 'ok', "
            "'[]', 'm1', 'bracket.bgcode', 'FINISHED', 'FINISHED', 'ola', ?, ?, ?)", (when, when, when)).lastrowid
        svc.db.execute("INSERT INTO project_plates (job_id, part_id, project_file_id, printer_id, printer_name, "
                       "file_name, sha256, parts_per_plate, sent_at, ended_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (jid, part, pf, "core", "Core", "bracket.bgcode", "", 2, "2026-12-08T09:00:00+00:00",
                        "2026-12-08T10:00:00+00:00"))
        login(c, "ola", "operatør-passord-1")
        page = c.get(f"/projects/{pid}").text
        assert "0 of 10" in page and 'data-live-url="/projects/%d/live"' % pid in page
        assert "Printers in the project" in page and "Waiting to be cleared" in page
        assert 'data-plate-one="accept" data-for="core"' in page and 'data-plate-bulk="accept"' in page
        assert "/static/js/projects.js" in page
        live = c.get(f"/projects/{pid}/live")
        assert live.status_code == 200 and "<html" not in live.text and "Bracket × 2" in live.text
        assert live.headers["cache-control"] == "no-store"
        assert c.get("/projects/9999/live").status_code == 404
        assert c.get("/api/projects/band").status_code == 404  # the band is gone; the cards say this now
        # Clearing from the overview uses the endpoints that already exist.
        tok = csrf_of(page)
        r = c.post("/api/printers/bulk", json={"action": "accept", "ids": ["core"]}, headers={"x-csrf-token": tok})
        assert r.status_code == 200 and r.json()["undo"] == ["core"]
        assert r.json()["message"].startswith("1 plate Accepted and cleared.")  # one plate, not "1 plates"
        assert "Waiting to be cleared" not in c.get(f"/projects/{pid}/live").text
        assert "2 of 10" in c.get(f"/projects/{pid}/live").text
        c.cookies.clear()
        login(c, "leser", VIEWER_PW)
        live = c.get(f"/projects/{pid}/live").text
        assert "Printers in the project" in live and "data-plate-one" not in live


@anyio
async def test_left_is_summed_per_part_when_one_part_runs_over(clock, tmp_path, monkeypatch):
    """L1: A has 8 of 10 and 4 in progress, B 0 of 100: in progress 2 (A's cap), left 0 + 100."""
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        pid = ps.create("Two parts", user="ola")
        monkeypatch.setattr(ps, "progress", lambda project_id: [
            {"id": 1, "name": "A", "target": 10, "good": 8, "progress": 4, "paused": False},
            {"id": 2, "name": "B", "target": 100, "good": 0, "progress": 0, "paused": False}])
        sm = ps.summary(pid)
        assert (sm["target"], sm["good"], sm["progress"], sm["left"]) == (110, 8, 2, 100)


@anyio
async def test_a_busy_printer_without_a_plate_is_not_printing_something_else(clock, tmp_path):
    """L2: a Prusa is BUSY for a moment after a clear; that is not "Printing something else"."""
    async with Farm(clock, tmp_path) as e:
        ps = e.svc.projects
        pid, _, _ = _project(e, target=10, printers=("p1",))
        e.f.controls["p1"].push(state=PrintState.BUSY)
        await wait_until(lambda: e.m.snapshot("p1").get("state").value == PrintState.BUSY, msg="busy")
        [row] = ps.printer_rows(pid)
        assert row["state"] == "idle"
        e.f.controls["p1"].push(state=PrintState.PRINTING, job_name="other_job")
        await wait_until(lambda: e.m.snapshot("p1").get("state").value == PrintState.PRINTING, msg="printing")
        assert ps.printer_rows(pid)[0]["state"] == "busy"


# --- from test_projects_review.py: Projects: the findings of the code review of 2026-12-08 (Undo after a pull, what Undo puts back, a print the app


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


# --- from test_design_review_1011.py: Findings from the design review of 1.0.11 (2026-12-08), fixed after the operator's OK.
ROOT = Path(__file__).resolve().parents[1]


def _web(tmp_path):
    from fastapi.testclient import TestClient

    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.domain.status import PrintState
    from app.features import Features
    from app.web.app import create_app
    from tests.conftest import FAST, Services
    from tests.test_web_jobs import PRUSA

    svc = Services(str(tmp_path / "db.sqlite3"))
    svc.auth.create_user("ola", "operatør-passord-1", "operator")
    factory = AdapterFactory()
    manager = StatusManager([PRUSA], factory, backoff=FAST, watchdog_interval_s=0.05)
    factory.controls["core"].set_initial(state=PrintState.IDLE, nozzle_diameter=0.4, errors=[], job_name=None)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    Features(svc.db).set("projects", True, "admin")
    return TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs)), jobs


def test_project_pages_keep_the_tab_open_drafts_on_parts_and_warn_of_an_empty_pool(tmp_path):
    """M5, M8 and H3."""
    from tests.conftest import csrf_of, login
    c, jobs = _web(tmp_path)
    with c:
        login(c, "ola", "operatør-passord-1")
        tok = csrf_of(c.get("/projects").text)
        r = c.post("/projects/new", data={"csrf": tok, "name": "Brackets", "priority": "high"}, follow_redirects=False)
        pid = int(r.headers["location"].rsplit("/", 1)[1])
        page = c.get(f"/projects/{pid}").text  # a draft opens on Parts and files
        assert 'href="/projects/%d?tab=parts" aria-current="page"' % pid in page
        assert 'name="tab" value="parts"' in page
        # A failing reservation sent from the Printers tab comes back to it (the app sends no Referer).
        r = c.post(f"/projects/{pid}/printers", data={"csrf": tok, "tab": "printers", "sel": "rack|nope"},
                   follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].endswith("?tab=printers")
        printers = c.get(f"/projects/{pid}?tab=printers").text
        assert "and no shared printers" in printers and 'href="/projects#ppool"' in printers


def test_forecast_says_why_it_cannot_be_said(tmp_path):
    """M4: "cannot be said" comes with its reason: no printer, or a part without an approved file."""
    c, jobs = _web(tmp_path)
    ps = jobs.projects
    pid = ps.create("Brackets", user="ola")
    part = ps.add_part(pid, "Bracket right", 4, "ola")
    ps.db.execute("UPDATE projects SET state = 'active' WHERE id = ?", (pid,))
    fc = ps.forecast(pid)
    assert fc["earliest"] is None and fc["why"] == "no_printers"
    ps.allocate(pid, "printer", "core", "ola")
    fc = ps.forecast(pid)
    assert fc["why"] == "no_file" and fc["why_part"] == "Bracket right"
    assert part


def test_printer_types_are_counted_and_sorted_and_attention_lines_link(tmp_path):
    """L3, L8, L9 and L13."""
    from tests.conftest import csrf_of, login
    c, jobs = _web(tmp_path)
    ps = jobs.projects
    pid = ps.create("Brackets", user="ola")
    part = ps.add_part(pid, "Bracket", 4, "ola")
    ps.db.execute("UPDATE projects SET state = 'active' WHERE id = ?", (pid,))
    ps.allocate(pid, "printer", "core", "ola")
    with c:
        import time
        end = time.time() + 3
        while not ps.attention_items() and time.time() < end:  # the printer's type comes with its first status
            time.sleep(0.05)
        items = ps.attention_items()
        assert items and items[0][1] == f"/projects/{pid}?tab=parts#part-{part}"
        login(c, "ola", "operatør-passord-1")
        page = c.get("/attention").text
        assert f'href="/projects/{pid}?tab=parts#part-{part}"' in page
    app_src = (ROOT / "app/web/app.py").read_text(encoding="utf-8")
    assert "total=len(tiles),  # the same number as the badge" in app_src
    web = (ROOT / "app/web/projects_web.py").read_text(encoding="utf-8")
    assert "flash.project_approved_unused" in web
    src = (ROOT / "app/domain/projects.py").read_text(encoding="utf-8")
    assert 're.split(r"(\\d+)", str(n))' in src


def test_a_printer_that_cannot_start_links_to_its_own_panel(tmp_path):
    """On-screen check 4: Attention's line for a ready printer that cannot start opens that printer on Status."""
    from app.i18n import Msg
    c, jobs = _web(tmp_path)
    ps = jobs.projects
    ps.status["core"] = Msg("project.st.no_file")
    assert "/?printer=core" in [url for _msg, url in ps.attention_items()]
