"""The door as the ready signal (docs/features/door-ready.md, design docs/design/door-ready.md).

The Bambu values are from the read-only recordings of 2026-12-08: an idle H2S and a printing P2S, firmware
01.03.00.00, with the door opened and closed by hand.
"""
from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta, timezone

import pytest

from app.adapters.bambu.codec import BambuStatusParser, door_open
from app.db import Database
from app.domain import jobs as J
from app.domain.door import DoorSettings
from app.domain.jobs import JobService, JobServiceConfig
from app.domain.scheduler import StartRules
from app.domain.status import PrintState
from tests.conftest import P1S, make_manager, wait_until
from tests.fakes import files

anyio = pytest.mark.anyio

H2S = dataclasses.replace(P1S, id="h2s", name="H2S 1", model="H2S", feeder="external")
P1 = dataclasses.replace(P1S, id="p1s", name="P1S 1", feeder="external")
IDLE = {"state": PrintState.IDLE, "nozzle_diameter": 0.6, "errors": [], "job_name": None, "door_open": False}


# --- reading the door --------------------------------------------------------------------------------------

@pytest.mark.parametrize("stat, is_open", [
    ("640A48000", True), ("640248000", False),  # H2S, idle
    ("1001040A08070", True), ("1001040208070", False),  # P2S, printing
    ("not hex", None), (None, None), (True, None),
])
def test_the_door_is_bit_0x00800000_of_stat(stat, is_open):
    assert door_open(stat) is is_open


def test_only_measured_models_report_the_door():
    msg = {"print": {"command": "push_status", "stat": "640A48000", "home_flag": -1066969704}}
    assert BambuStatusParser("H2S").parse(msg).values["door_open"] is True
    assert BambuStatusParser("P2S").parse(msg).values["door_open"] is True
    assert "door_open" not in BambuStatusParser("P1S").parse(msg).values  # no door sensor
    assert "door_open" not in BambuStatusParser("H2C").parse(msg).values  # not measured


def test_settings_follow_the_model_unless_the_printer_overrides():
    s = DoorSettings.parse('{"models": ["H2S", "P1S"], "printers": {"a": "off", "b": "on", "c": "maybe"}}')
    assert s.models == {"H2S"} and s.printers == {"a": "off", "b": "on"}  # P1S is not offered
    assert DoorSettings.parse("not json").models == set()


def test_minimum_open_time_is_five_seconds_and_is_kept_when_stored():
    assert StartRules().door_open_min_s == 5
    assert StartRules.from_dict({}).door_open_min_s == 5
    assert StartRules.from_dict(StartRules(door_open_min_s=12).to_dict()).door_open_min_s == 12
    assert StartRules.from_dict({"door_open_min_s": 0}).door_open_min_s == 1


# --- the cycle ----------------------------------------------------------------------------------------------

class Farm:
    def __init__(self, clock, tmp_path):
        self.clock, self.tmp = clock, tmp_path
        self.m, self.f = make_manager(clock, [H2S, P1])
        for c in (H2S, P1):
            self.f.controls[c.id].set_initial(**IDLE)
        self.db = Database(str(tmp_path / "db.sqlite3"))
        self.svc = JobService(self.db, self.m, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.01))
        self.svc.scheduler.rules.batch_on = False
        self.door = self.svc.door
        self.ctl = self.f.controls["h2s"]

    async def __aenter__(self):
        await self.m.start()
        await self.svc.start()
        await wait_until(lambda: self.m.view("h2s")["fields"]["state"]["known"])
        return self

    async def __aexit__(self, *exc):
        await self.svc.stop()
        await self.m.stop()

    async def push(self, **fields):
        n = self.m.snapshot("h2s").updates
        self.ctl.push(**fields)
        await wait_until(lambda: self.m.snapshot("h2s").updates > n)

    async def cycle(self, open_s):
        await self.push(door_open=True)
        self.clock.advance(open_s)
        await self.push(door_open=False)

    def file(self):
        src = files.bambu_3mf(self.tmp / f"in{len(self.svc.archive.files(None))}.gcode.3mf", model_id="O1S")
        return self.svc.archive.get(self.svc.archive.add(src, "Lokk.gcode.3mf", "ola"))

    def expire_undo(self):
        for c in self.door.clears.values():
            c["undo_until"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()


@anyio
async def test_a_door_cycle_on_a_finished_printer_clears_the_plate_and_drops_the_send_warning(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        e.door.set_model("H2S", True, "admin")
        await e.push(state=PrintState.FINISHED, job_name="lokk")
        f = e.file()
        assert "send.warn.finished" in [w.key for w in e.svc.requests.warnings("h2s", f)]
        await e.cycle(12)
        assert e.door.cleared("h2s") and e.door.undo_open("h2s")
        assert "send.warn.finished" not in [w.key for w in e.svc.requests.warnings("h2s", f)]
        # A new print uses the cleared plate: the warning is back after the next finish.
        await e.push(state=PrintState.PRINTING)
        assert e.door.cleared("h2s") is None


@anyio
async def test_a_short_look_an_open_across_the_finish_and_an_unknown_door_do_not_count(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        e.door.set_model("H2S", True, "admin")
        await e.push(state=PrintState.PRINTING, job_name="lokk")
        await e.push(door_open=True)  # opened while printing
        await e.push(state=PrintState.FINISHED)
        clock.advance(20)
        await e.push(door_open=False)
        assert e.door.cleared("h2s") is None
        await e.cycle(3)  # under the 5 s
        assert e.door.cleared("h2s") is None
        await e.push(door_open=None)  # the printer stops reporting the door
        await e.push(door_open=True)
        clock.advance(10)
        await e.push(door_open=False)
        assert e.door.cleared("h2s") is None
        await e.cycle(5)
        assert e.door.cleared("h2s")


@anyio
async def test_the_setting_is_off_by_default_and_the_printer_overrides_its_type(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        await e.push(state=PrintState.FINISHED, job_name="lokk")
        await e.cycle(10)
        assert e.door.cleared("h2s") is None  # off by default
        e.door.set_model("H2S", True, "admin")
        e.door.set_printer("h2s", "off", "ola")
        await e.cycle(10)
        await e.cycle(10)
        assert e.door.cleared("h2s") is None
        e.door.set_model("H2S", False, "admin")
        e.door.set_printer("h2s", "on", "ola")
        await e.cycle(10)
        assert e.door.cleared("h2s") is None  # just turned on: the closed door before it was not seen
        await e.cycle(10)
        assert e.door.cleared("h2s")
        assert not e.door.enabled("p1s")  # a P1S has no door sensor
        with pytest.raises(ValueError):
            e.door.set_model("P1S", True, "admin")


@anyio
async def test_a_failed_job_is_released_after_the_undo_window_and_undo_keeps_the_hold(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        e.door.set_model("H2S", True, "admin")
        e.svc.requests.send(e.file()["id"], ["h2s"], user="ola")
        await wait_until(lambda: e.svc.list() and e.svc.list()[0]["state"] == J.START_OBSERVED, msg="started")
        jid = e.svc.list()[0]["id"]
        await e.push(state=PrintState.FAILED, job_name=e.m.view("h2s")["fields"]["job_name"]["value"])
        await wait_until(lambda: e.svc.get(jid)["outcome"] == "FAILED", msg="failed")
        assert e.svc.hold_reason("h2s").key == "hold.outcome_failed"

        await e.cycle(8)
        e.door.tick()
        assert e.svc.hold_reason("h2s") is not None  # still in the undo window
        assert e.door.undo("h2s", "ola")
        e.expire_undo()
        e.door.tick()
        assert e.svc.hold_reason("h2s") is not None  # undone: the hold stays

        await e.cycle(8)
        e.expire_undo()
        assert not e.door.undo("h2s", "ola")  # too late
        e.door.tick()
        assert e.svc.hold_reason("h2s") is None
        assert e.svc.get(jid)["released_by"] == "door"
        events = "".join(ev["detail"] or "" for ev in e.svc.events(jid))
        assert "job.ev.door_cleared" in events and "job.ev.door_undone" in events and "job.ev.door_released" in events


@anyio
async def test_turning_the_door_off_in_the_undo_window_drops_the_clear_and_keeps_the_hold(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        e.door.set_model("H2S", True, "admin")
        e.svc.requests.send(e.file()["id"], ["h2s"], user="ola")
        await wait_until(lambda: e.svc.list() and e.svc.list()[0]["state"] == J.START_OBSERVED, msg="started")
        jid = e.svc.list()[0]["id"]
        await e.push(state=PrintState.FAILED, job_name=e.m.view("h2s")["fields"]["job_name"]["value"])
        await wait_until(lambda: e.svc.get(jid)["outcome"] == "FAILED", msg="failed")
        await e.cycle(8)
        e.door.set_model("H2S", False, "admin")  # off for the type before the 30 s are over
        e.expire_undo()
        e.door.tick()
        assert e.svc.hold_reason("h2s") is not None and not e.svc.get(jid)["released_by"]
        assert "h2s" not in e.door.clears


@anyio
async def test_a_hold_that_says_nothing_about_the_plate_is_not_released(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        e.door.set_model("H2S", True, "admin")
        await e.push(state=PrintState.FAILED, job_name="other")
        e.svc.requests._set_hold("h2s", J.Msg("hold.started_other"))
        await e.cycle(8)
        e.expire_undo()
        e.door.tick()
        assert e.svc.requests._own_hold("h2s") is not None


@anyio
async def test_a_print_the_app_did_not_see_ends_the_cleared_plate(clock, tmp_path):
    # Review 2026-12-08: a print that started and finished while the app was down or the printer out of
    # contact must not inherit the old clear (no send warning, "Any free printer" would pick it).
    async with Farm(clock, tmp_path) as e:
        e.door.set_model("H2S", True, "admin")
        await e.push(state=PrintState.FINISHED, job_name="lokk", job_file="lokk.gcode", plate=1)
        await e.cycle(9)
        c = e.door.cleared("h2s")
        assert c and c["job_name"] == "lokk" and c["plate"] == 1
        await e.push(door_open=True)  # the same finished print, the door again: the clear stays
        assert e.door.cleared("h2s")
        await e.push(door_open=False, job_name="kopp")  # another print has ended
        assert e.door.cleared("h2s") is None
        f = e.file()
        assert "send.warn.finished" in [w.key for w in e.svc.requests.warnings("h2s", f)]

        await e.cycle(9)
        assert e.door.cleared("h2s")
        await e.push(state=PrintState.FAILED)  # the same name, but this one failed
        assert e.door.cleared("h2s") is None

        await e.cycle(9)
        await e.push(plate=2)  # another plate of the same project
        assert e.door.cleared("h2s") is None

        await e.cycle(9)
        assert e.door.cleared("h2s")
        e.door.set_printer("h2s", "off", "ola")  # the door turned off for this printer
        await e.push(door_open=False)
        assert e.door.cleared("h2s") is None


@anyio
async def test_the_cleared_plate_survives_a_restart(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        e.door.set_model("H2S", True, "admin")
        await e.push(state=PrintState.FINISHED, job_name="lokk")
        await e.cycle(9)
    from app.domain.door import DoorWatch
    again = DoorWatch(e.svc)
    assert again.cleared("h2s") and again.settings.models == {"H2S"}


# --- the web pages ------------------------------------------------------------------------------------------

from tests.test_web_jobs import web  # noqa: E402,F401  (fixture)


def test_the_start_rules_page_turns_the_door_on_per_type_and_sets_the_minimum(web):  # noqa: F811
    from tests.conftest import csrf_of, login
    svc, factory, jobs, c, tmp = web
    with c:
        login(c)
        page = c.get("/admin/start-rules")
        assert 'name="door_H2S"' in page.text and 'name="door_P2S"' in page.text and 'name="door_P1S"' not in page.text
        r = c.post("/admin/start-rules", data={"csrf": csrf_of(page.text), "batch_n": "3", "batch_gap_min": "2",
                                              "heat_n": "3", "max_uploads": "2", "door_H2S": "1",
                                              "door_open_min_s": "8"})
        assert r.status_code == 200
        assert jobs.door.settings.models == {"H2S"} and jobs.scheduler.rules.door_open_min_s == 8


def test_undo_needs_operator_access_and_says_when_it_is_too_late(web):  # noqa: F811
    from tests.conftest import VIEWER_PW, csrf_of, login
    svc, factory, jobs, c, tmp = web
    svc.auth.create_user("vera", VIEWER_PW, "viewer")
    with c:
        login(c, "vera", VIEWER_PW)
        tok = csrf_of(c.get("/").text)
        assert c.post("/api/printers/core/door-undo", headers={"x-csrf-token": tok}).status_code == 403
        c.post("/logout", data={"csrf": tok})
        login(c, "ola", "operatør-passord-1")
        tok = csrf_of(c.get("/").text)
        r = c.post("/api/printers/core/door-undo", headers={"x-csrf-token": tok})
        assert r.status_code == 409 and r.json()["ok"] is False


def test_the_printer_form_offers_the_door_only_for_measured_models_and_stores_the_choice(tmp_path):
    from fastapi.testclient import TestClient

    from app.adapters.registry import AdapterFactory
    from app.domain.manager import StatusManager
    from app.web.app import create_app
    from tests.conftest import csrf_of, login
    from tests.test_auth_admin import BAMBU, Services
    svc = Services(str(tmp_path / "db.sqlite3"))
    manager = StatusManager([], AdapterFactory(svc.repo))
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files"), audit=svc.auth.audit)
    c = TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs, start_manager=False))
    with c:
        login(c)
        for model, serial in (("H2S", "TESTSERIAL00002"), ("P1S", "TESTSERIAL00003")):
            form = c.get("/admin/printers/new?vendor=bambu")
            c.post("/admin/printers", data={**BAMBU, "model": model, "name": model, "serial": serial,
                                            "csrf": csrf_of(form.text)}, follow_redirects=False)
        rows = {r["model"]: r for r in svc.repo.list()}
        h2s, p1s = rows["H2S"]["id"], rows["P1S"]["id"]
        assert 'name="door"' not in c.get(f"/admin/printers/{p1s}/edit").text
        edit = c.get(f"/admin/printers/{h2s}/edit").text
        assert 'name="door"' in edit and "As the printer type (off for H2S)" in edit
        data = {**BAMBU, "model": "H2S", "name": "H2S", "serial": "TESTSERIAL00002", "access_code": "",
                "door": "on", "csrf": csrf_of(edit)}
        c.post(f"/admin/printers/{h2s}", data=data, follow_redirects=False)
        assert jobs.door.choice(h2s) == "on" and jobs.door.enabled(h2s)
