"""A quantity for "Any free printer" (feedback #32, docs/features/queue-and-start.md): send now to up to N free
printers that fit, one job each; nothing waits for the rest, and the answer says how many went and why."""
from __future__ import annotations

import asyncio
import dataclasses
import inspect
import json
import time
from pathlib import Path

import httpx

import pytest
from fastapi.testclient import TestClient

from app.adapters.registry import AdapterFactory
from app.domain.jobs import JobService, JobServiceConfig
from app.domain.manager import StatusManager
from app.domain.requests import PrintRequests
from app.domain.status import PrintState
from app.web.app import create_app
from tests.conftest import FAST, P1S, Services, login
from tests.fakes import files

IDLE = {"state": PrintState.IDLE, "nozzle_diameter": 0.6, "errors": [], "job_name": None}
PIDS = ("p1", "p2", "p3")


@pytest.fixture
def farm(tmp_path):
    """Three P1S in one rack, in places 3, 1 and 2, and an operator logged in."""
    svc = Services(str(tmp_path / "db.sqlite3"))
    svc.auth.create_user("ola", "operatør-passord-1", "operator")
    cfgs = [dataclasses.replace(P1S, id=f"p{n}", name=f"P1S {n}", feeder="ams:0", position=n) for n in (3, 1, 2)]
    factory = AdapterFactory()
    manager = StatusManager(cfgs, factory, backoff=FAST, watchdog_interval_s=0.05)
    for c in cfgs:
        factory.controls[c.id].set_initial(**IDLE)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    jobs.scheduler.rules.wait_after_min = 0
    jobs.scheduler.rules.batch_on = False
    c = TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs))
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/en")
        end = time.time() + 5
        while not all(manager.view(p)["fields"]["state"]["known"] for p in PIDS):
            assert time.time() < end, "printers never answered"
            time.sleep(0.02)
        src = files.bambu_3mf(tmp_path / "in.gcode.3mf")
        fid = jobs.archive.add(src, "Lid.gcode.3mf", "ola")
        csrf = c.get(f"/api/print-options?files={fid}").json()["csrf"]
        yield c, jobs, fid, csrf, factory


def _send(c, fid, csrf, **kw):
    return c.post("/api/requests", json={"file_ids": [fid], "mode": "any", "model": "P1S", **kw},
                  headers={"X-CSRF-Token": csrf})


def _printers_with_sends(jobs):
    """Every printer a send went to and was not taken back (a started send is closed, so not in ``open()``)."""
    return [p for r in jobs.db.all("SELECT printers FROM print_requests WHERE cancelled_at IS NULL")
            for p in json.loads(r["printers"])]


def test_quantity_sends_to_that_many_free_printers_in_rack_order(farm):
    c, jobs, fid, csrf, _ = farm
    r = _send(c, fid, csrf, count=2)
    assert r.status_code == 200 and r.json()["ok"] and len(r.json()["requests"]) == 2
    assert r.json()["note"] is None  # all that were asked for went
    assert sorted(_printers_with_sends(jobs)) == ["p1", "p2"]  # places 1 and 2 first, one job each
    rows = jobs.db.all("SELECT detail FROM audit_log WHERE action = 'request_created'")
    assert len(rows) == 2  # one audit line per job, as for a single send


def test_fewer_free_than_asked_sends_those_and_says_why(farm):
    c, jobs, fid, csrf, factory = farm
    factory.controls["p2"].push(state=PrintState.PRINTING, job_name="something else")
    end = time.time() + 5
    while jobs.manager.view("p2")["fields"]["state"]["value"] != "PRINTING":
        assert time.time() < end
        time.sleep(0.02)
    r = _send(c, fid, csrf, count=3)
    j = r.json()
    assert j["ok"] and len(j["requests"]) == 2 and j["asked"] == 3
    assert j["note"].startswith("2 of 3 sent: 3 printers fit the file, and 2 of them were free")
    assert sorted(_printers_with_sends(jobs)) == ["p1", "p3"]  # never the busy one, nothing waits for it


def test_more_than_the_printers_that_fit_says_how_many_fit(farm):
    c, jobs, fid, csrf, _ = farm
    j = _send(c, fid, csrf, count=5).json()
    assert j["ok"] and len(j["requests"]) == 3
    assert j["note"].startswith("3 of 5 sent: 3 printers fit the file")
    assert len(set(_printers_with_sends(jobs))) == 3


def test_none_free_sends_nothing_and_says_why(farm):
    c, jobs, fid, csrf, _ = farm
    assert len(_send(c, fid, csrf, count=3).json()["requests"]) == 3
    r = _send(c, fid, csrf, count=2)  # every printer now has a send of its own
    assert r.status_code == 409 and not r.json()["ok"]
    assert r.json()["message"] == "No printer that fits the file is free and ready now."
    assert len(_printers_with_sends(jobs)) == 3  # nothing replaced, nothing queued


@pytest.mark.parametrize("count", [0, -1, 100, "many", True, False])
def test_a_quantity_out_of_range_is_refused(farm, count):
    c, jobs, fid, csrf, _ = farm
    r = _send(c, fid, csrf, count=count)
    assert r.status_code == 409 and "quantity from 1 to 99" in r.json()["message"]
    assert _printers_with_sends(jobs) == []


def _in_app_loop(c, fn):
    """Run ``fn(client)`` in the app's own event loop, with an async client on the same session: requests that
    really run at the same time in the one loop, as in the app."""
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=c.app), base_url="http://testserver",
                                     cookies=c.cookies) as ac:
            return await fn(ac)
    return c.portal.call(run)


def test_two_quick_sends_at_once_never_pick_the_same_printer(farm):
    c, jobs, fid, csrf, _ = farm

    async def both(ac):
        body = {"file_ids": [fid], "mode": "any", "model": "P1S", "count": 2}
        rs = await asyncio.gather(*[ac.post("/api/requests", json=body, headers={"X-CSRF-Token": csrf})
                                    for _ in range(2)])
        return [r.json() for r in rs]

    out = _in_app_loop(c, both)
    assert sorted(len(j.get("requests") or []) for j in out) == [1, 2]  # 2 + 1: three printers, no more
    assert sorted(_printers_with_sends(jobs)) == ["p1", "p2", "p3"]  # never two jobs to one printer


def test_the_functions_inside_the_lock_are_plain(farm):
    """The two the routes call inside ``send_lock``, as the app has them: a coroutine there could let another
    send run between the pick and the send."""
    c, *_ = farm
    for fn in (c.app.state.plan_send, c.app.state.do_send):
        assert callable(fn) and not inspect.iscoroutinefunction(fn), fn


def test_nothing_can_run_between_the_pick_and_the_send():
    """What makes the test above hold (docs/features/queue-and-start.md): the pick and the send are plain
    functions, so no other request runs between them, and the app is one process with one event loop. A second
    worker would break this."""
    root = Path(__file__).resolve().parent.parent
    src = (root / "app/web/queues.py").read_text()
    for name in ("plan_send", "do_send", "short_note"):
        assert f"    def {name}(" in src and f"async def {name}(" not in src
    assert not inspect.iscoroutinefunction(PrintRequests.pick_free_many)
    assert not inspect.iscoroutinefunction(PrintRequests.send)
    assert 'workers=1' in (root / "app/serve.py").read_text()
    for start in ("packaging/docker/files/docker-entrypoint", "scripts/start-sim.sh"):
        text = (root / start).read_text()
        assert "app.main:app" in text and "--workers 1" in text, start


def test_a_send_waits_while_another_holds_the_lock(farm):
    """The routes take ``send_lock`` (an asyncio.Lock) around the pick and the send: a second send waits for it
    without blocking the loop, and then sees the first one's printer as taken."""
    c, jobs, fid, csrf, _ = farm
    f = jobs.archive.get(fid)

    async def held(ac):
        async with c.app.state.send_lock():
            picked, fitting = jobs.requests.pick_free_many([f], 1, model="P1S")
            other = asyncio.ensure_future(ac.post("/api/requests", json={
                "file_ids": [fid], "mode": "any", "model": "P1S", "count": 1}, headers={"X-CSRF-Token": csrf}))
            await asyncio.sleep(0.3)  # the loop runs on: the other send is waiting for the lock
            waited = not other.done()
            jobs.requests.send(fid, picked, user="ola")
        return picked, fitting, waited, (await other).json()

    picked, fitting, waited, j = _in_app_loop(c, held)
    assert waited and picked == ["p1"] and fitting == 3
    assert j["ok"] and len(j["requests"]) == 1
    assert sorted(_printers_with_sends(jobs)) == ["p1", "p2"]


def test_fewer_sent_is_said_in_the_singular_too(farm):
    c, jobs, fid, csrf, factory = farm
    for pid in ("p2", "p3"):
        factory.controls[pid].push(state=PrintState.PRINTING, job_name="something else")
    end = time.time() + 5
    while any(jobs.manager.view(p)["fields"]["state"]["value"] != "PRINTING" for p in ("p2", "p3")):
        assert time.time() < end
        time.sleep(0.02)
    j = _send(c, fid, csrf, count=2).json()
    assert j["note"].startswith("1 of 2 sent: 3 printers fit the file, and 1 of them was free")
    j = c.post("/api/requests", json={"file_ids": [fid], "mode": "any", "model": "P1S", "racks": ["nope"],
                                      "count": 2}, headers={"X-CSRF-Token": csrf}).json()
    assert not j["ok"]  # no printer in that rack: nothing sent


def test_a_chosen_printer_ignores_a_quantity(farm):
    c, jobs, fid, csrf, _ = farm
    r = c.post("/api/requests", json={"file_ids": [fid], "printers": ["p3"], "count": 3},
               headers={"X-CSRF-Token": csrf})
    assert r.json()["ok"] and len(r.json()["requests"]) == 1 and _printers_with_sends(jobs) == ["p3"]


def test_the_dialog_has_the_quantity_texts(farm):
    c, *_ = farm
    page = c.get("/files").text
    assert 'data-l-count="Quantity"' in page and "data-l-send_count=" in page
    assert c.get("/api/print-options?files=1").json()["max_count"] == 99  # the dialog never offers more
