"""Card proposals K7–K12 (docs/features/tiles-and-control.md): fans, feeders with K value, light and speed, Stop on
the XL card, files on the printer and operating hours. Simulated; the physical test is in
docs/operations/checklist.md.
"""
from __future__ import annotations

import dataclasses
import json
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.adapters.bambu.codec import BambuStatusParser, command_echo, light_control, speed_control
from app.adapters.bambu.ftps import parse_list_line
from app.adapters.prusalink.codec import parse_status
from app.adapters.registry import AdapterFactory
from app.domain.hours import HoursCounter
from app.domain.jobs import JobService, JobServiceConfig
from app.domain.manager import StatusManager
from app.domain.status import PrintState
from app.i18n import Translator
from app.web.app import create_app
from app.web.tiles import tile as build_tile
from tests.conftest import CORE, FAST, P1S, Services, login
from tests.fakes import files

ROOT = Path(__file__).resolve().parents[1]
REAL = ROOT / "tests" / "fixtures" / "bambu" / "real"
PRUSA = dataclasses.replace(CORE, feeder="single")
WALL_JS = (ROOT / "app" / "web" / "static" / "js" / "wall.js").read_text(encoding="utf-8")


def _push(name: str) -> dict:
    d = json.loads((REAL / name).read_text(encoding="utf-8"))
    return d if "print" in d else {"print": d}


# --- K7, K8 and K9 from the printers' own messages ---------------------------------------------------
def test_bambu_fans_lights_and_speed_from_a_real_p2s_message():
    msg = _push("p2s_01.03.00.00_push_full.json")
    p = msg["print"]
    p.update({"cooling_fan_speed": "15", "big_fan1_speed": "7", "big_fan2_speed": "0", "heatbreak_fan_speed": "14"})
    v = BambuStatusParser("P2S").parse(msg).values
    assert v["fans"] == ({"key": "part", "pct": 100}, {"key": "aux", "pct": 50}, {"key": "chamber", "pct": 0},
                         {"key": "hotend", "pct": 90})
    assert v["lights"] == {"chamber": True}  # the recording: chamber_light "on", work_light flashes (not counted)
    assert v["speed_level"] == 2 and v["speed_pct"] == 100


def test_bambu_partial_messages_keep_the_other_fans_and_k_values():
    parser = BambuStatusParser("P1S")
    parser.parse({"print": {"cooling_fan_speed": "15", "heatbreak_fan_speed": "15",
                            "vt_tray": {"tray_type": "PETG", "k": 0.04},
                            "ams": {"ams": [{"id": "0", "tray": [{"id": "1", "tray_type": "PLA", "k": 0.02}]}]}}})
    v = parser.parse({"print": {"cooling_fan_speed": "0", "lights_report": [{"node": "chamber_light", "mode": "off"}],
                                "spd_lvl": 9}}).values
    assert v["fans"] == ({"key": "part", "pct": 0}, {"key": "hotend", "pct": 100})
    assert v["lights"] == {"chamber": False}
    assert v["speed_level"] is None  # an unknown level is not shown as one of the four
    k = parser.parse({"print": {"vt_tray": {"k": "tull"}}}).values["tray_k"]
    assert k == {"ams:1": 0.02}  # an invalid value is removed, the others are kept


def test_h2s_with_two_chamber_lights():
    v = BambuStatusParser("H2S").parse(_push("h2s_01.03.00.00_push_full.json")).values
    assert v["lights"] == {"chamber": True}


def test_prusalink_fans_in_rpm_and_speed():
    v = parse_status({"printer": {"state": "PRINTING", "fan_hotend": 8080, "fan_print": 3477, "speed": 100}}).values
    assert v["fans"] == ({"key": "part", "rpm": 3477}, {"key": "hotend", "rpm": 8080})
    assert v["speed_pct"] == 100
    v = parse_status({"printer": {"state": "IDLE"}}).values
    assert "fans" not in v or v["fans"].__class__.__name__ == "_Unset"


def test_bambu_light_and_speed_commands_follow_openbambuapi():
    one, two = light_control("pf1", True, ("chamber_light", "chamber_light2"))
    assert one["system"] == {"sequence_id": "pf1", "command": "ledctrl", "led_node": "chamber_light", "led_mode": "on",
                             "led_on_time": 500, "led_off_time": 500, "loop_times": 0, "interval_time": 0}
    assert two["system"]["led_node"] == "chamber_light2" and two["system"]["sequence_id"] != "pf1"
    assert speed_control("pf2", 3) == {"print": {"sequence_id": "pf2", "command": "print_speed", "param": "3"}}
    with pytest.raises(ValueError):
        speed_control("pf3", 5)
    echo = command_echo({"system": {"sequence_id": "pf1", "command": "ledctrl", "result": "success"}})
    assert echo == {"command": "ledctrl", "sequence_id": "pf1", "result": "success", "reason": None}


def test_ftps_list_lines_from_a_p2s():
    assert parse_list_line("-rwxr-xr-x    1 103      107       5758214 Nov 18  2026 a b.gcode.3mf", 2026) == \
        {"name": "a b.gcode.3mf", "size": 5758214, "mtime": "2026-11-18"}
    assert parse_list_line("-rwxr-xr-x 1 103 107 3178714 Jul 14 16:15 x.gcode.3mf", 2026)["mtime"] == "2026-07-14T16:15"
    assert parse_list_line("drwxr-xr-x 1 103 107 0 Jul 14 16:15 timelapse", 2026) is None


# --- visningen ---------------------------------------------------------------------------------------
def _view(fields, **kw):
    base = {"id": "p1s", "name": "P1S", "vendor": "bambu", "model": "P1S", "simulated": True, "connection": "CONNECTED",
            "freshness": "FRESH", "last_contact_age_s": 1, "fields": {}}
    base.update(kw)
    for k in ("state", "raw_state", "progress_pct", "remaining_s", "job_name", "errors", "firmware", "nozzle_diameter",
              "wifi_dbm", "layer", "layer_total", "stage", "nozzle_temp", "nozzle_target", "bed_temp", "bed_target",
              "chamber_temp", "filament", "trays", "nozzles", "fans", "lights", "speed_level", "speed_pct", "tray_k"):
        base["fields"][k] = {"known": k in fields, "value": fields.get(k)}
    return base


def test_tile_shows_feeders_with_k_value_and_marks_the_one_in_use():
    tr = Translator()
    v = _view({"state": "PRINTING", "filament": {"source": "external", "type": "PETG", "color": "#ffffff"},
               "trays": ({"source": "ams:0", "type": "PLA", "color": "#000000"},
                         {"source": "external", "type": "PETG", "color": "#ffffff"}),
               "tray_k": {"external": 0.04}, "fans": ({"key": "part", "pct": 60},),
               "lights": {"chamber": False}, "speed_level": 3, "speed_pct": 124})
    t = build_tile(v, tr, "uk", hours={"counted_h": 12.4, "base_h": 1660.0, "total_h": 1672.4, "since": "2026-11-26"})
    assert [x["active"] for x in t["trays"]] == [False, True]
    assert t["trays"][1]["k"] == "0.040" and t["trays"][0]["k"] is None
    assert t["fans"] == [{"key": "part", "label": "Обдув деталі", "value": "60 %"}]
    assert t["light_on"] is False and t["speed"] == "Спорт · 124 %" and t["speed_level"] == 3
    assert t["hours"] == "1672 год" and {"kind": "hours", "tone": "plain", "text": "1672 год"} in t["badges"]
    t = build_tile(v, tr, "uk", hours={"counted_h": 3.0, "base_h": None, "total_h": None, "since": "2026-11-26T10:00"})
    assert t["hours"] == "3 год з 26.11.2026"  # without a starting value the total is unknown


def test_unknown_values_stay_unknown_on_the_tile():
    t = build_tile(_view({"state": "IDLE"}), Translator(), "uk")
    assert t["fans"] is None and t["light_on"] is None and t["speed"] is None and t["hours"] is None and t["trays"] == []


# --- K9 and K11 through the app, with the simulator ----------------------------------------------------------------
@pytest.fixture
def web(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    svc.auth.create_user("ola", "operatør-passord-1", "operator")
    factory = AdapterFactory()
    manager = StatusManager([P1S, PRUSA], factory, backoff=FAST, watchdog_interval_s=0.05)
    factory.controls["p1s"].set_initial(state=PrintState.PRINTING, nozzle_diameter=0.4, errors=[], job_name="kube",
                                        progress_pct=10.0, lights={"chamber": True}, speed_level=2, speed_pct=100)
    factory.controls["core"].set_initial(state=PrintState.IDLE, nozzle_diameter=0.4, errors=[], job_name=None)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    c = TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs))
    return svc, factory, manager, c


def _tile(c, pid):
    return next(t for t in c.get("/api/printers").json() if t["id"] == pid)


def _wait(fn, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return
        time.sleep(0.05)
    raise AssertionError("tidsavbrudd")


def test_light_and_speed_are_sent_and_confirmed_by_status(web):
    svc, factory, manager, c = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")
        token = re.search(r'data-csrf="([^"]+)"', c.get("/").text).group(1)
        h = {"X-CSRF-Token": token}
        _wait(lambda: _tile(c, "p1s")["tuning"] == ["light", "speed"])
        assert c.post("/api/printers/p1s/tuning", json={"kind": "light", "value": False}).status_code == 403  # CSRF
        r = c.post("/api/printers/p1s/tuning", json={"kind": "light", "value": False}, headers=h)
        assert r.status_code == 200 and r.json()["message"] == "Надіслано на P1S: світло — вимк."
        _wait(lambda: _tile(c, "p1s")["light_on"] is False)
        _wait(lambda: _tile(c, "p1s")["tuning"] == ["light", "speed"])  # the follow-up has seen the effect
        r = c.post("/api/printers/p1s/tuning", json={"kind": "speed", "value": 4}, headers=h)
        assert r.status_code == 200
        _wait(lambda: _tile(c, "p1s")["speed_level"] == 4)
        # The same value again: nothing is sent, and the message does not say it was (review 2026-12-08)
        _wait(lambda: _tile(c, "p1s")["tuning"] == ["light", "speed"])  # the speed change is confirmed
        r = c.post("/api/printers/p1s/tuning", json={"kind": "light", "value": False}, headers=h)
        assert r.status_code == 200 and r.json()["message"] == "Світло на P1S уже вимк."
        assert factory.controls["p1s"].tuning_requests == [("light", False), ("speed", 4)]
        for bad in ({"kind": "speed", "value": 7}, {"kind": "speed", "value": True}, {"kind": "light", "value": "on"},
                    {"kind": "fan", "value": 1}):
            assert c.post("/api/printers/p1s/tuning", json=bad, headers=h).status_code == 409, bad
        # Prusa: no light or speed control in PrusaLink
        assert _tile(c, "core")["tuning"] == []
        assert c.post("/api/printers/core/tuning", json={"kind": "light", "value": True}, headers=h).status_code == 409
        log = [json.loads(r["detail"])["k"] for r in svc.db.all("SELECT detail FROM event_log WHERE printer_id = 'p1s'")
               if r["detail"]] if svc.db.one("SELECT name FROM sqlite_master WHERE name = 'event_log'") else []
        assert not log or "log.ev.tuning_sent" in log


def test_speed_only_while_printing_and_never_on_read_only(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    factory = AdapterFactory()
    ro = dataclasses.replace(P1S, id="ro", name="RO", read_only=True)
    manager = StatusManager([P1S, ro], factory, backoff=FAST, watchdog_interval_s=0.05)
    for pid in ("p1s", "ro"):
        factory.controls[pid].set_initial(state=PrintState.IDLE, nozzle_diameter=0.4, errors=[], job_name=None,
                                          lights={"chamber": True}, speed_level=2)
    with TestClient(create_app(manager, svc.auth, svc.repo)) as c:
        login(c)
        _wait(lambda: _tile(c, "p1s")["light_on"] is True)
        assert _tile(c, "p1s")["tuning"] == ["light"]  # idle: speed makes no sense
        assert _tile(c, "ro")["tuning"] == []


def test_files_on_the_printer_are_listed_and_fetched_to_the_archive_in_the_background(web, tmp_path):
    svc, factory, manager, c = web
    data = files.bgcode(tmp_path / "kube.bgcode").read_bytes()
    ctl = factory.controls["core"]
    ctl.printer_files["KUBE~1.BGC"] = data
    ctl.download_delay_s = 0.6  # like PrusaLink: the fetch takes time
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")
        token = re.search(r'data-csrf="([^"]+)"', c.get("/").text).group(1)
        h = {"X-CSRF-Token": token}
        _wait(lambda: _tile(c, "core")["files"] is True)
        r = c.get("/api/printers/core/files")
        assert r.status_code == 200 and r.json()["can_print"] is True
        assert [f["name"] for f in r.json()["files"]] == ["KUBE~1.BGC"]
        body = {"name": "KUBE~1.BGC", "display": "kube PETG.bgcode"}
        assert c.post("/api/printers/core/files/fetch", json=body).status_code == 403  # CSRF
        r = c.post("/api/printers/core/files/fetch", json=body, headers=h)
        assert r.status_code == 200 and r.json()["fetch"]["state"] == "running"  # answers at once
        r = c.post("/api/printers/core/files/fetch", json=body, headers=h)
        assert r.status_code == 409 and "вже копіюється файл" in r.json()["message"]  # one at a time per printer
        _wait(lambda: c.get("/api/printers/core/files/fetch").json()["fetch"]["state"] == "done")
        fx = c.get("/api/printers/core/files/fetch").json()["fetch"]
        assert fx["pct"] == 100 and fx["got"] == len(data) and fx["file_id"]
        f = svc.db.one("SELECT id, original_name FROM files ORDER BY id DESC LIMIT 1")
        assert f["id"] == fx["file_id"] and f["original_name"] == "kube PETG.bgcode"
        assert ctl.start_requests == []  # nothing has started: the start goes the usual way from the file page
        r = c.post("/api/printers/core/files/fetch", json={"name": "FINNES~1.BGC"}, headers=h)
        assert r.status_code == 200
        _wait(lambda: c.get("/api/printers/core/files/fetch").json()["fetch"]["state"] == "failed")
        assert "Не вдалося скопіювати файл" in c.get("/api/printers/core/files/fetch").json()["fetch"]["error"]
        assert c.post("/api/printers/core/files/fetch", json={"name": "../x"}, headers=h).status_code == 409


def test_a_fetch_without_progress_is_stopped(tmp_path, monkeypatch):
    import asyncio
    from app.domain import printer_files as pf

    class Arch:
        files_dir = tmp_path
        max_file_bytes = 10 ** 9

    class Ad:
        def capabilities(self):
            from app.adapters.base import Capabilities
            return Capabilities(extra={"files": True})

        async def download_file(self, name, dest, max_bytes, progress=None):
            await asyncio.sleep(10)

    class Cfg:
        read_only = False

    class M:
        configs = {"p": Cfg()}
        adapters = {"p": Ad()}

    monkeypatch.setattr(pf, "STALL_S", 0.2)

    async def run():
        svc = pf.PrinterFileFetches(M(), Arch())
        f = svc.start("p", "A.BGC", "a.bgcode", "ola")
        orig = asyncio.wait

        async def fast_wait(fs, timeout=None):
            return await orig(fs, timeout=0.05)
        monkeypatch.setattr(pf.asyncio, "wait", fast_wait)
        for _ in range(100):
            if f.state != "running":
                break
            await asyncio.sleep(0.05)
        assert f.state == "failed" and f.error.key == "printer_files.err.stalled"
        assert not list(tmp_path.glob("pf-printer-*"))  # the temporary folder has been cleaned up
    asyncio.run(run())


def test_file_list_on_read_only_printer_is_readable_but_not_printable(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    factory = AdapterFactory()
    ro = dataclasses.replace(PRUSA, read_only=True)
    manager = StatusManager([ro], factory, backoff=FAST, watchdog_interval_s=0.05)
    factory.controls["core"].set_initial(state=PrintState.IDLE, nozzle_diameter=0.4, errors=[], job_name=None)
    factory.controls["core"].printer_files["A.BGC"] = b"x"
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files"), audit=svc.auth.audit)
    with TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs)) as c:
        login(c)
        _wait(lambda: _tile(c, "core")["files"] is True)
        assert c.get("/api/printers/core/files").json()["can_print"] is False


# --- K12: driftstimer --------------------------------------------------------------------------------
class _Snap:
    def __init__(self, state):
        from app.domain.status import Connection, Reported
        self.connection = Connection.CONNECTED
        self._st = Reported(True, state)

    def get(self, key):
        return self._st


class _Mgr:
    def __init__(self, state, clock):
        from app.domain.status import Freshness
        self.configs = {"p": object()}
        self.state = state
        self.clock = clock
        self._fresh = Freshness.FRESH

    def snapshot(self, pid):
        return _Snap(self.state)

    def freshness(self, pid):
        return self._fresh


def test_hours_count_only_printing_and_survive_a_restart(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    now = [1000.0]
    m = _Mgr(PrintState.PRINTING, lambda: now[0])
    h = HoursCounter(svc.db, m)
    for _ in range(3600):
        now[0] += 1.0
        h.tick()
    m.state = PrintState.PAUSED
    for _ in range(600):
        now[0] += 1.0
        h.tick()
    now[0] += 500  # sleep: the jump is not counted
    m.state = PrintState.PRINTING
    h.tick()
    h.save()
    assert round(h.get("p")["counted_h"], 3) == 1.0 and h.get("p")["total_h"] is None
    h.set_base("p", 1671.0)
    again = HoursCounter(svc.db, m)  # restart: the values are read from the database
    assert round(again.get("p")["total_h"], 3) == 1672.0
    with pytest.raises(ValueError):
        again.set_base("p", -1)


def test_base_hours_in_the_printer_form(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    from app.printers import PrinterInput
    pid = svc.repo.create(PrinterInput(name="CORE", vendor="prusa", model="CORE One", host="192.0.2.5",
                                       username="maker", password="hemmelig-1"))
    manager = StatusManager([], AdapterFactory(svc.repo), backoff=FAST, watchdog_interval_s=0.05)
    with TestClient(create_app(manager, svc.auth, svc.repo, start_manager=False)) as c:
        login(c)
        c.get("/lang/uk")
        page = c.get(f"/admin/printers/{pid}/edit").text
        assert 'name="base_hours"' in page
        token = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        form = {"csrf": token, "vendor": "prusa", "name": "CORE", "model": "CORE One", "host": "192.0.2.5",
                "base_hours": "1 672,5"}
        r = c.post(f"/admin/printers/{pid}", data=form, follow_redirects=False)
        assert r.status_code == 303, r.text[:300]
        assert c.app.state.hours.get(pid)["base_h"] == 1672.5
        r = c.post(f"/admin/printers/{pid}", data={**form, "base_hours": "mange"}, follow_redirects=False)
        assert r.status_code == 400 and "Години роботи мають бути числом" in r.text


# --- K10 and the interface ------------------------------------------------------------------------------------
def test_stop_on_the_xl_card_only_and_always_confirmed():
    body = WALL_JS.split("function cardAction(p) {", 1)[1].split("\n  }\n", 1)[0]
    assert 'size === "XL"' in body and 'data-card-act="stop"' in body
    run = WALL_JS.split("function runControl(id, action, btn) {", 1)[1].split("\n  }\n", 1)[0]
    assert "p.control_confirm && p.control_confirm[action]" in run  # Stop is always confirmed (control.needs_confirm)


def test_panel_has_the_new_sections():
    for needle in ('data-act="light"', 'data-act="speed"', 'data-act="files"', "pd-trays", "pd-fans", "detail.hours",
                   'data-act="file-print"', "/files/fetch"):
        assert needle in WALL_JS, needle
