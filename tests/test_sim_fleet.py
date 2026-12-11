"""The simulated fleets show what the reviews must see on screen (1.0.19): several AMS units, files in the archive
that can be started, prints that end finished, stopped and failed, a print the app sees begin (the XL time line)
and one warning shared by many printing printers."""
from __future__ import annotations

import asyncio
import json
import random
import re
from pathlib import Path

import pytest

from app import models
from app.adapters.registry import load_fleet
from app.adapters.sim import scenarios
from app.adapters.sim.demo_files import archive_entries, seed_archive
from app.db import Database
from app.domain.archive import Archive
from app.domain.status import PrintState
from app.i18n import Translator
from app.web.tiles import tile as build_tile

ROOT = Path(__file__).resolve().parents[1]
FLEETS = sorted((ROOT / "config").glob("*fleet*.json"))
DEMO = ROOT / "config" / "demo-fleet.json"


def _demo():
    return json.loads(DEMO.read_text(encoding="utf-8"))["printers"]


@pytest.mark.parametrize("path", FLEETS, ids=lambda p: p.name)
def test_every_fleet_loads_and_names_only_scenarios_that_exist(path):
    printers = load_fleet(path)
    assert printers
    assert {p.scenario for p in printers if p.scenario} <= set(scenarios.SCENARIOS)
    assert len({p.id for p in printers}) == len(printers)


def test_the_demo_fleet_has_what_the_reviews_need_to_see():
    by = {}
    for p in _demo():
        by.setdefault(p["scenario"], []).append(p)
    assert by["printing_ams2"] and by["printing_ams4"] and by["idle_ams2"]  # multi-AMS rows on XL, spool dots on L
    assert len(by["printing_shared_warning"]) >= 5  # Status says the warning once above the racks from five
    for end in ("finished", "stopped", "failed"):
        assert by[f"ends_{end}"] and by[f"ends_{end}_prusa"]
    assert by["print_soon"]  # the XL time line needs a print the app saw begin
    for p in by["printing_ams2"] + by["printing_ams4"] + by["idle_ams2"]:
        assert p["vendor"] == "bambu" and p.get("feeder") == "ams:0"
    for p in by["ends_finished_prusa"] + by["ends_stopped_prusa"] + by["ends_failed_prusa"]:
        assert p["vendor"] == "prusa"


def test_the_demo_archive_has_a_file_for_every_model_that_can_start_and_an_idle_printer_for_it():
    keys = {models.file_key(e["model"]) for e in archive_entries(DEMO)}
    fleet_models = {p["model"] for p in _demo()}
    assert {models.file_key(m) for m in fleet_models} <= keys
    idle = {p["model"] for p in _demo() if p["scenario"] in ("idle_with_dropouts", "idle_ams2", "idle_h2c")}
    assert fleet_models == idle
    assert any(len(e.get("materials", [])) > 1 for e in archive_entries(DEMO))  # one with several colours


def test_the_fleet_files_hold_no_addresses_or_secrets():
    allowed = {"id", "name", "vendor", "model", "transport", "scenario", "feeder", "rack", "position", "short",
               "stale_after_s"}
    for path in FLEETS:
        data = json.loads(path.read_text(encoding="utf-8"))
        for p in data["printers"]:
            assert set(p) <= allowed, (path.name, set(p) - allowed)
            assert p["transport"] == "sim"
        assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b", path.read_text(encoding="utf-8")), path.name


# --- the scenarios themselves, with a clock that runs as fast as they ask ------------------------------------

class _Ctl:
    in_session = True

    def __init__(self):
        self.current, self.states = {}, []

    def set_initial(self, **f):
        self.current.update(f)
        if "state" in f:
            self.states.append(f["state"])

    def push(self, **f):
        self.set_initial(**f)


def _run(scenario, monkeypatch, *, until_s=1800.0):
    clock = [0.0]

    class Done(Exception):
        pass

    async def sleep(s):
        clock[0] += s
        if clock[0] > until_s:
            raise Done

    monkeypatch.setattr(scenarios.asyncio, "sleep", sleep)
    ctl = _Ctl()
    try:
        asyncio.run(scenario(ctl))
    except Done:
        pass
    return ctl


@pytest.mark.parametrize("name,state,code", [
    ("ends_finished", PrintState.FINISHED, None),
    ("ends_stopped", PrintState.FAILED, "PRINT_ERROR_0300_400C"),  # how Bambu reports a stop
    ("ends_failed", PrintState.FAILED, "SIM_NOZZLE"),
    ("ends_finished_prusa", PrintState.FINISHED, None),
    ("ends_stopped_prusa", PrintState.STOPPED, None),
    ("ends_failed_prusa", PrintState.FAILED, "SIM_NOZZLE"),
])
def test_a_print_ends_while_the_app_looks_and_stays_ended(name, state, code, monkeypatch):
    ctl = _run(scenarios.SCENARIOS[name], monkeypatch)
    assert ctl.states[:2] == [PrintState.IDLE, PrintState.PRINTING]  # the app sees it begin
    assert ctl.states[-1] == state and set(ctl.states[2:]) == {state}
    assert [e.code for e in ctl.current.get("errors") or []] == ([code] if code else [])
    if name.endswith("_prusa"):
        assert "trays" not in ctl.current or ctl.states[0] == PrintState.IDLE
        assert not ctl.current.get("ams_units")


def test_print_soon_begins_a_print_the_app_sees_begin(monkeypatch):
    ctl = _run(scenarios.SCENARIOS["print_soon"], monkeypatch, until_s=600)
    assert ctl.states[:2] == [PrintState.IDLE, PrintState.PRINTING]
    assert ctl.current["progress_pct"] < 50


@pytest.mark.parametrize("name,units", [("printing_ams2", 2), ("printing_ams4", 4), ("idle_ams2", 2)])
def test_several_ams_units_have_four_slots_each(name, units, monkeypatch):
    ctl = _run(scenarios.SCENARIOS[name], monkeypatch, until_s=30)
    assert ctl.current["ams_units"] == units
    ams = [t["source"] for t in ctl.current["trays"] if t["source"].startswith("ams:")]
    assert ams == [f"ams:{n}" for n in range(units * 4)]
    assert ctl.current["trays"][-1]["source"] == "external"
    # On the tile every unit has its four slots, and the last one is drawn empty
    view = {"id": "p", "name": "P", "vendor": "bambu", "model": "P1S", "simulated": True, "connection": "CONNECTED",
            "freshness": "FRESH", "last_contact_age_s": 1,
            "fields": {k: {"known": True, "value": v} for k, v in ctl.current.items()}}
    spools = [x for x in build_tile(view, Translator(), "en")["trays"] if x["unit"] is not None]
    assert [(x["unit"], x["slot"]) for x in spools] == [(u, s) for u in range(units) for s in range(1, 5)]
    assert [x["empty"] for x in spools] == [False] * (units * 4 - 1) + [True]


def test_the_shared_warning_is_one_warning_code_on_a_printing_printer(monkeypatch):
    random.seed(1)
    a = _run(scenarios.SCENARIOS["printing_shared_warning"], monkeypatch, until_s=30)
    b = _run(scenarios.SCENARIOS["printing_shared_warning"], monkeypatch, until_s=30)
    assert a.states[0] == PrintState.PRINTING
    (wa,), (wb,) = a.current["errors"], b.current["errors"]
    assert wa.code == wb.code and wa.severity == "warning"


# --- the demo archive --------------------------------------------------------------------------------------

def test_the_demo_files_go_into_an_empty_archive_once(tmp_path):
    db = Database(str(tmp_path / "db.sqlite3"))
    archive = Archive(db, tmp_path / "files", max_file_bytes=10 ** 9)
    entries = archive_entries(DEMO)
    assert seed_archive(archive, DEMO) == len(entries)
    rows = db.all("SELECT original_name, profile, thumb_path FROM files ORDER BY id")
    assert [r["original_name"] for r in rows] == [e["name"] for e in entries]
    for r, e in zip(rows, entries):
        profile = json.loads(r["profile"])
        assert "_error" not in profile
        assert profile["printer_key"] == models.file_key(e["model"])
        assert profile["materials"] == e.get("materials", ["PETG"])
        assert profile["estimated_s"] == e["minutes"] * 60
    assert all(r["thumb_path"] for r in rows if r["original_name"].endswith(".3mf"))
    assert seed_archive(archive, DEMO) == 0  # not twice
    for r in db.all("SELECT id FROM files"):
        archive.delete(r["id"], "demo")
    assert seed_archive(archive, DEMO) == 0  # what someone deleted in the demo does not come back


def test_a_fleet_without_an_archive_adds_nothing(tmp_path):
    db = Database(str(tmp_path / "db.sqlite3"))
    archive = Archive(db, tmp_path / "files", max_file_bytes=10 ** 9)
    assert seed_archive(archive, ROOT / "config" / "sim-fleet.json") == 0
    assert seed_archive(archive, tmp_path / "missing.json") == 0
