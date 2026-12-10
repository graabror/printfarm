"""Choose printers for a project or the pool (operator 2026-12-08, docs/features/projects.md): a choice of printers
is saved as rows, racks and printers, so a whole rack or row keeps taking printers added later; a printer reserved
for another project stops the save; the dialog's data says model, nozzle, contact and whether a file fits."""
from __future__ import annotations

import dataclasses

import pytest

from app.db import Database
from app.domain.jobs import JobService, JobServiceConfig
from app.domain.projects import ProjectError
from app.domain.status import PrintState
from app.features import Features
from tests.conftest import P1S, make_manager, wait_until
from tests.fakes import files

anyio = pytest.mark.anyio
IDLE = {"state": PrintState.IDLE, "nozzle_diameter": 0.6, "errors": [], "job_name": None}
# Rack R1 (p1, p2) and R2 (p3) stand in row A; p4 is in no rack.
PLACES = {"p1": "R1", "p2": "R1", "p3": "R2", "p4": None}
LAYOUT = [("R1", "A"), ("R2", "A")]


class Farm:
    def __init__(self, clock, tmp_path, places=PLACES):
        self.cfgs = [dataclasses.replace(P1S, id=p, name=f"P1S {p}", rack_id=r) for p, r in places.items()]
        self.tmp = tmp_path
        self.m, self.f = make_manager(clock, self.cfgs)
        for c in self.cfgs:
            self.f.controls[c.id].set_initial(**IDLE)
        self.db = Database(str(tmp_path / "db.sqlite3"))
        self.svc = JobService(self.db, self.m, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.01))
        Features(self.db).set("projects", True, "admin")
        self.ps = self.svc.projects
        t = "2026-12-08T10:00:00+00:00"
        self.db.execute("INSERT INTO racks (id, name, sort, created_at, updated_at) VALUES ('R1', 'R1', 1, ?, ?), "
                        "('R2', 'R2', 2, ?, ?)", (t, t, t, t))
        self.db.execute("INSERT INTO rack_rows (id, name, sort, created_at, updated_at) VALUES ('A', 'A', 1, ?, ?)", (t, t))
        self.db.execute("INSERT INTO rack_row_members (rack_id, row_id, sort) VALUES ('R1', 'A', 1), ('R2', 'A', 2)")

    async def __aenter__(self):
        await self.m.start()
        await self.svc.start()
        await wait_until(lambda: all(self.m.view(c.id)["fields"]["state"]["known"] for c in self.cfgs))
        return self

    async def __aexit__(self, *exc):
        await self.svc.stop()
        await self.m.stop()


def _allocs(ps, pid):
    return sorted((a["scope"], a["ref"]) for a in ps.allocations(pid))


@anyio
async def test_a_choice_is_saved_as_rows_racks_and_printers(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.ps
        pid = ps.create("Brackets", user="ola")
        # Whole racks that fill a row stay racks; a row only when the row itself was ticked (review L2).
        assert ps.choose(pid, ["p1", "p2", "p3"], LAYOUT, "ola") == {"added": 2, "removed": 0, "printers": 3}
        assert _allocs(ps, pid) == [("rack", "R1"), ("rack", "R2")]
        ps.choose(pid, ["p1", "p2", "p3"], LAYOUT, "ola", rows=["A"])
        assert _allocs(ps, pid) == [("row", "A")]  # the whole row: printers added to it later come along
        r = ps.choose(pid, ["p1", "p2", "p4"], LAYOUT, "ola")
        assert _allocs(ps, pid) == [("printer", "p4"), ("rack", "R1")] and r["removed"] == 1
        ps.choose(pid, ["p1", "p2", "p4"], LAYOUT, "ola", rows=["A"])  # the same again changes nothing
        assert _allocs(ps, pid) == [("printer", "p4"), ("rack", "R1")]
        ps.choose(pid, ["p2", "nope"], LAYOUT, "ola")  # unknown ids are left out
        assert _allocs(ps, pid) == [("printer", "p2")]
        # Without rows (Settings › Racks), the same choice is a rack.
        ps.choose(pid, ["p1", "p2", "p3"], [("R1", None), ("R2", None)], "ola")
        assert _allocs(ps, pid) == [("rack", "R1"), ("rack", "R2")]
        ps.choose(pid, [], LAYOUT, "ola")
        assert ps.allocations(pid) == []
        # The pool the same way.
        ps.choose(None, ["p3", "p4"], LAYOUT, "ola")
        assert _allocs(ps, None) == [("printer", "p4"), ("rack", "R2")] and ps.pool() == {"p3", "p4"}


@anyio
async def test_an_entry_without_printers_stays_until_it_is_removed(clock, tmp_path):
    """Review L1: a reserved rack that is empty now, or an archived printer, survives a Save that does not drop it."""
    async with Farm(clock, tmp_path) as e:
        ps = e.ps
        pid = ps.create("Brackets", user="ola")
        t = "2026-12-08T10:00:00+00:00"
        e.db.execute("INSERT INTO racks (id, name, sort, created_at, updated_at) VALUES ('R9', 'R9', 9, ?, ?)", (t, t))
        ps.allocate(pid, "rack", "R9", "ola")
        e.db.execute("INSERT INTO project_printers (project_id, scope, ref, added_by, added_at) "
                     "VALUES (?, 'printer', 'gone', 'ola', ?)", (pid, t))
        ps.choose(pid, ["p4"], LAYOUT, "ola")
        assert _allocs(ps, pid) == [("printer", "gone"), ("printer", "p4"), ("rack", "R9")]
        gone = next(a["id"] for a in ps.allocations(pid) if a["ref"] == "gone")
        ps.choose(pid, ["p4"], LAYOUT, "ola", drop=[gone])
        assert _allocs(ps, pid) == [("printer", "p4"), ("rack", "R9")]


@anyio
async def test_the_reservation_and_the_pool_are_saved_together_or_not_at_all(clock, tmp_path):
    """Review L3: one Save, one transaction."""
    async with Farm(clock, tmp_path) as e:
        ps = e.ps
        a = ps.create("Brackets", user="ola")
        b = ps.create("Lids", user="ola")
        ps.choose(b, ["p3"], LAYOUT, "ola")
        ps.choose(None, ["p4"], LAYOUT, "ola")
        r = ps.choose_all(a, {"printers": ["p1", "p2"]}, {"printers": ["p2", "p4"]}, LAYOUT, "ola")
        assert r["printers"] == 4 and _allocs(ps, a) == [("rack", "R1")] and ps.pool() == {"p2", "p4"}
        # The pool part would succeed, the reservation clashes with Lids: neither is saved.
        with pytest.raises(ProjectError):
            ps.choose_all(a, {"printers": ["p1", "p3"]}, {"printers": ["p4"]}, LAYOUT, "ola")
        assert _allocs(ps, a) == [("rack", "R1")] and ps.pool() == {"p2", "p4"}
        ps.choose_all(a, {"printers": []}, {"printers": []}, LAYOUT, "ola")
        assert ps.pool() == set() and ps.allocations(a) == []  # Remove all, in both, clears both


@anyio
async def test_a_printer_reserved_for_another_project_stops_the_save(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.ps
        a = ps.create("Brackets", user="ola")
        b = ps.create("Lids", user="ola")
        ps.choose(a, ["p1"], LAYOUT, "ola")
        ps.choose(b, ["p3"], LAYOUT, "ola")
        with pytest.raises(ProjectError) as err:
            ps.choose(b, ["p1", "p2", "p3"], LAYOUT, "ola")
        assert err.value.msg.key == "project.err.dedicated_elsewhere"
        assert _allocs(ps, b) == [("rack", "R2")]  # nothing changed
        ps.choose(None, ["p1"], LAYOUT, "ola")  # the pool may hold it: a reserved printer works for its project
        assert ps.pool() == {"p1"}


@anyio
async def test_the_dialog_data_tells_model_nozzle_contact_and_files(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        ps = e.ps
        a = ps.create("Brackets", user="ola")
        b = ps.create("Lids", user="ola")
        ps.choose(a, ["p1"], LAYOUT, "ola")
        ps.choose(None, ["p4"], LAYOUT, "ola")
        rows = {r["id"]: r for r in ps.picker_printers(b)}
        assert rows["p1"]["other"] == "Brackets" and rows["p1"]["chosen"] is False
        assert rows["p4"]["pool"] is True and rows["p2"]["contact"] is True
        assert rows["p2"]["nozzle"] == 0.6 and rows["p2"]["rack"] == "R1" and rows["p4"]["rack"] == ""
        assert rows["p2"]["file"] is None  # no approved file in the project yet: nothing greyed
        part = ps.add_part(b, "Lid", 10, "ola")
        f = ps.add_file(part, e.svc.archive.add(files.bambu_3mf(tmp_path / "a.gcode.3mf"), "Lid.gcode.3mf", "ola"), "ola")
        ps.set_per_plate(f, 2, "ola")
        ps.approve(f, "ola")
        assert all(r["file"] is True for r in ps.picker_printers(b))  # the file is for a P1S with a 0.6 nozzle
        e.f.controls["p2"].push(nozzle_diameter=0.4)
        await wait_until(lambda: e.m.snapshot("p2").get("nozzle_diameter").value == 0.4, msg="new nozzle")
        p2 = {r["id"]: r for r in ps.picker_printers(b)}["p2"]
        assert p2["file"] is False and p2["file_why"].endswith("0.4 mm")
        assert {r["id"]: r for r in ps.picker_printers(None)}["p4"]["chosen"] is True


def test_the_dialog_through_the_web_app(tmp_path):
    """The Printers tab has the dialog; the data and the save go through /api/projects/picker and /choose; the
    Projects page has the pool as one line; a viewer can do neither."""
    from fastapi.testclient import TestClient

    from app.adapters.registry import AdapterFactory
    from app.domain.manager import StatusManager
    from app.web.app import create_app
    from tests.conftest import FAST, VIEWER_PW, Services, csrf_of, login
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
        pid = jobs.projects.create("Brackets", user="ola")
        login(c, "ola", "operatør-passord-1")
        page = c.get(f"/projects/{pid}?tab=printers").text
        assert 'id="pickDlg"' in page and 'data-pick-open="res"' in page and "project_picker.js" in page
        assert 'id="pickL"' in page and "Own printers of Brackets" in page
        lst = c.get("/projects").text
        assert 'data-pick-open="pool"' in lst and "No shared printers yet." in lst
        d = c.get(f"/api/projects/picker?project={pid}").json()
        assert [p["id"] for p in d["printers"]] == ["core"] and d["printers"][0]["chosen"] is False
        assert c.get("/api/projects/picker?project=999").status_code == 404
        # No approved file yet: the "Only with an approved file" filter is off and says why (final check M1).
        assert d["approved"] is False and "pickFileWhy" in page and "Only with an approved file" in page
        h = {"x-csrf-token": csrf_of(page)}
        r = c.post("/api/projects/choose", json={"project": pid, "reserved": {"printers": ["core"]}}, headers=h)
        assert r.status_code == 200 and r.json()["printers"] == 1
        assert [(a["scope"], a["ref"]) for a in jobs.projects.allocations(pid)] == [("printer", "core")]
        r = c.post("/api/projects/choose", json={"project": None, "pool": {"printers": ["core"]},
                                                     "reserved": {"printers": []}}, headers=h)
        assert r.json()["ok"] and jobs.projects.pool() == {"core"}
        assert "1 printers: CORE One" in c.get("/projects").text
        # "reserved" is ignored when the project is null (the Projects page).
        assert [(a["scope"], a["ref"]) for a in jobs.projects.allocations(pid)] == [("printer", "core")]
        d = c.get(f"/api/projects/picker?project={pid}").json()
        assert d["allocs"][0]["scope"] == "printer" and d["pool_allocs"][0]["printers"] == 1
        c.cookies.clear()
        login(c, "leser", VIEWER_PW)
        assert c.get(f"/api/projects/picker?project={pid}").status_code == 403
        assert 'id="pickDlg"' not in c.get(f"/projects/{pid}?tab=printers").text


def test_choosing_on_status_offers_no_actions_on_the_printers():
    """Review M1 and N1: pick mode renders no bulk buttons and refuses them; Done ends it; the way back is a path
    on this site only."""
    from pathlib import Path
    js = (Path(__file__).resolve().parent.parent / "app/web/static/js/wall.js").read_text(encoding="utf-8")
    assert 'var html = pick ? "" : BULK.map(' in js
    assert "if (pick) return;  // no actions while choosing printers for a project" in js
    assert 'if (pick) { pick = null; var u = document.getElementById("selUse"); if (u) u.remove(); }' in js
    assert r"!/^\/[^\/\\]/.test(pick.back)" in js


def test_the_final_check_texts_and_layout_rules():
    """Final on-screen check of 1.0.12: the Overview's ready button is an action with the printer's name, the
    Printers tab's line of single printers reads as one sentence, rows land below the top, units do not wrap,
    the expand arrow is a real target, and the Reference help follows Reference on a phone."""
    import json
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / "app/web"
    live = (root / "templates/_project_live.html").read_text(encoding="utf-8")
    assert "aria-label=\"{{ t('project.prn.ready_btn') }}: {{ r.name }}\"" in live
    tab = (root / "templates/project.html").read_text(encoding="utf-8")
    assert "project.alloc.singles" in tab and "t('project.scope.printers') }} <span" not in tab
    css = (root / "static/css/app.css").read_text(encoding="utf-8")
    assert '.proj-appr tr[id], article[id^="part-"] { scroll-margin-top: 25vh; }' in css
    assert ".proj-appr td.tnum { white-space: nowrap; }" in css
    assert ".pick-ti .tw[data-tw] { width: 44px; height: 44px;" in css
    assert ".proj-new > .o-prio { order: 1; }" in css
    en = json.loads((root / "i18n/en.json").read_text(encoding="utf-8"))
    assert en["project.prn.ready_btn"] == "Plate is empty – ready"
    assert en["bulk.done.accept_one"] == "1 plate Accepted and cleared."
