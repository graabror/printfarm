"""Kvalitet's review of B1–B4 (2026-12-10): a Bambu print the operator stopped, the time a print took after a lost
connection, the neighbour hint for print errors, the days kept on Statistics, and the small things on the tiles."""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from app.db import Database
from app.domain.eventlog import EventLog
from app.domain.status import Connection, PrinterError, StatusDelta
from app.hms import HmsCatalog
from app.i18n import Translator
from app.web.app import create_app
from app.web.tiles import last_print_for_tile
from tests.conftest import features_on, login, make_manager
from tests.test_stats import _app
from tests.test_web import build

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "app" / "web"
WALL = (WEB / "static" / "js" / "wall.js").read_text(encoding="utf-8")
CSS = (WEB / "static" / "css" / "app.css").read_text(encoding="utf-8")


def _log(clock, services):
    m, _ = make_manager(clock)
    p = m.sink_for("p1s")
    p.session_started()
    p.update(StatusDelta(state="IDLE", errors=[]))
    ev = EventLog(services.auth.db, m)
    ev.observe()  # the baseline
    return m, p, ev


def _fn(name: str) -> str:
    a = WALL.index("  function " + name + "(")
    return WALL[a:WALL.index("\n  }\n", a)]


# --- M1: a stopped Bambu print is a stop, and the reason is a text, not a raw code ----------------------------------

def test_a_bambu_cancel_is_a_stop_without_a_reason(clock, services):
    """Bambu reports a cancel as FAILED with PRINT_ERROR_0300_400C ("The task was canceled.") and no message."""
    m, p, ev = _log(clock, services)
    p.update(StatusDelta(state="PRINTING", job_name="brakett.3mf", progress_pct=40.0))
    ev.observe()
    p.update(StatusDelta(state="FAILED", errors=[PrinterError("PRINT_ERROR_0300_400C", None, "error")]))
    ev.observe()
    x = ev.last_print("p1s")
    assert x["result"] == "FAILED" and x["stopped"] is True and x["error"] is None
    assert "reason" not in x  # the text is made for the reader when the tile is built


def test_a_real_failure_keeps_its_code_not_a_finished_text(clock, services):
    m, p, ev = _log(clock, services)
    p.update(StatusDelta(state="PRINTING", job_name="hylle.3mf"))
    ev.observe()
    p.update(StatusDelta(state="FAILED", errors=[PrinterError("PRINT_ERROR_0300_400C", None, "error"),
                                                 PrinterError("PRINT_ERROR_0700_8010", None, "error")]))
    ev.observe()
    x = ev.last_print("p1s")
    assert x["stopped"] is False and x["error"] == {"code": "PRINT_ERROR_0700_8010", "message": None}


def test_the_reason_is_looked_up_for_the_reader_and_the_model():
    db = Database(":memory:")
    hms = HmsCatalog(db)
    hms.import_files([("hms_en_01P.json", json.dumps({"ver": 1, "data": {"device_hms": {"en": []}, "device_error": {
        "en": [{"ecode": "07008010", "intro": "The AMS ran out of filament."}]}}}).encode())], "test", "upload")
    tr = Translator(db)
    lp = {"result": "FAILED", "ts": 1.0, "job": "a", "took_s": None, "progress": 12, "stopped": False,
          "error": {"code": "PRINT_ERROR_0700_8010", "message": None}}
    x = last_print_for_tile(lp, "FAILED", "error", tr, "en", hms=hms, device="01P")
    assert x["reason"] == "The AMS ran out of filament." and "error" not in x
    tr.set_override("uk", "hms.PRINT_ERROR_0700_8010", "The reader's own text.", "t", "now")
    assert last_print_for_tile(lp, "FAILED", "error", tr, "uk", hms=hms, device="01P")["reason"] == "The reader's own text."
    unknown = dict(lp, error={"code": "PRINT_ERROR_0700_9999", "message": None})
    assert last_print_for_tile(unknown, "FAILED", "error", tr, "en", hms=hms, device="01P")["reason"] == \
        "error PRINT-ERROR-0700-9999"
    said = dict(lp, error={"code": "X1", "message": "Nozzle clog"})
    assert last_print_for_tile(said, "FAILED", "error", tr, "en", hms=hms)["reason"] == "Nozzle clog"


def test_after_a_restart_an_idle_failed_tile_is_a_stop():
    """The log seeded after a restart does not know; classify calls a FAILED idle only without a real error."""
    tr = Translator(Database(":memory:"))
    seeded = {"result": "FAILED", "ts": 1.0, "job": None, "took_s": None, "progress": None, "error": None,
              "stopped": None}
    assert last_print_for_tile(seeded, "FAILED", "idle", tr, "en")["stopped"] is True
    assert last_print_for_tile(seeded, "FAILED", "error", tr, "en")["stopped"] is False


def test_a_stopped_bambu_tile_says_stopped(clock, services):
    m, f, app = build(clock, services)
    m.sink_for("p1s").update(StatusDelta(state="FAILED", errors=[PrinterError("PRINT_ERROR_0300_400C", None, "error")]))
    with TestClient(app) as c:
        login(c)
        t = next(x for x in c.get("/api/wall").json()["tiles"] if x["id"] == "p1s")
    assert t["cls"] == "idle" and t["d"]["state"] == "Stopped"


def test_the_stop_look_is_yellow_on_the_tile():
    rc = _fn("resultClass")
    assert "result(p).stopped ? \" res-stop\"" in rc
    lp = _fn("lastPrint")
    assert 'x.stopped ? "STOPPED" : x.result' in lp and 't("tile.last." + look' in lp


# --- L1, L2: the days kept on Statistics ----------------------------------------------------------------------------

def test_a_custom_period_from_a_preset_can_be_submitted_and_the_first_day_is_whole(services):
    features_on(services.db, "stats")
    with TestClient(create_app(*_app(services))) as c:
        login(c)
        page = c.get("/stats?last=120").text
        today = date.fromisoformat(re.search(r'data-today="(\d{4}-\d{2}-\d{2})"', page).group(1))
        first = re.search(r'name="from"[^>]*min="(\d{4}-\d{2}-\d{2})"', page).group(1)
        assert first == (today - timedelta(days=89)).isoformat()  # 90 days kept, the first one whole (L2)
        value = re.search(r'name="from" id="statsFrom" value="(\d{4}-\d{2}-\d{2})"', page).group(1)
        assert value >= first  # the browser accepts the form (L1)
        old_first = (today - timedelta(days=90)).isoformat()
        cut = c.get(f"/stats?from={old_first}&to={today.isoformat()}").text
        assert "stats-cut" in cut and "The period begins before" in cut


# --- L3: the time taken survives a lost connection ------------------------------------------------------------------

def test_the_time_taken_counts_from_the_start_after_a_lost_connection(clock, services, monkeypatch):
    import app.domain.eventlog as el
    now = [1_000_000.0]
    monkeypatch.setattr(el.time, "time", lambda: now[0])
    m, p, ev = _log(clock, services)
    p.update(StatusDelta(state="PRINTING", job_name="brakett.3mf", progress_pct=5.0))
    ev.observe()
    now[0] += 3600
    m.snapshot("p1s").set_connection(Connection.DISCONNECTED, None)
    p.update(StatusDelta(state="UNKNOWN"))
    ev.observe()
    now[0] += 600
    p.session_started()
    p.update(StatusDelta(state="PRINTING", progress_pct=60.0, errors=[]))
    ev.observe()
    now[0] += 1800
    p.update(StatusDelta(state="FINISHED", progress_pct=100.0))
    ev.observe()
    assert ev.last_print("p1s")["took_s"] == 3600 + 600 + 1800


def test_an_end_read_again_after_a_lost_connection_is_the_same_end(clock, services, monkeypatch):
    import app.domain.eventlog as el
    now = [1_000_000.0]
    monkeypatch.setattr(el.time, "time", lambda: now[0])
    m, p, ev = _log(clock, services)
    p.update(StatusDelta(state="PRINTING", job_name="brakett.3mf"))
    ev.observe()
    now[0] += 600
    p.update(StatusDelta(state="FINISHED"))
    ev.observe()
    first = ev.last_print("p1s")
    m.snapshot("p1s").set_connection(Connection.DISCONNECTED, None)
    p.update(StatusDelta(state="UNKNOWN"))
    ev.observe()
    now[0] += 600
    p.session_started()
    p.update(StatusDelta(state="FINISHED", errors=[]))
    ev.observe()
    assert ev.last_print("p1s") == first


# --- L4: the neighbour hint for print errors ------------------------------------------------------------------------

def test_a_print_error_takes_no_hint_from_every_print_error_on_the_model():
    db = Database(":memory:")
    hms = HmsCatalog(db)
    rows = [("05004001", "The camera is not working."), ("05004002", "The camera is offline."),
            ("05004003", "The camera lens is dirty.")]
    hms.import_files([("hms_en_01P.json", json.dumps({"ver": 1, "data": {"device_hms": {"en": []}, "device_error": {
        "en": [{"ecode": c, "intro": t} for c, t in rows]}}}).encode())], "test", "upload")
    assert hms.families("PRINT_ERROR_0500_4009", "01P") == ("camera",)  # the same first group: a hint
    assert hms.families("PRINT_ERROR_0700_9999", "01P") == ()  # only PRINT_ERROR_ in common: none


# --- N1–N3 ----------------------------------------------------------------------------------------------------------

def test_the_figure_moves_down_whole_instead_of_being_cut():
    sl = _fn("stateLine")
    assert 'line + " ·\\u00a0" + more.replace(/ /g, "\\u00a0")' in sl
    assert '(st && resultMore(p) ? " state-more" : "")' in WALL
    assert ".tile .state.state-more { -webkit-line-clamp: 2; line-clamp: 2;" in CSS


def test_the_result_edge_fades_on_a_stale_tile_and_moves_nothing():
    assert not re.search(r"\.res-(ok|stop|fail)\s*\{[^}]*border-left", CSS)
    assert '.tile[class*=" res-"]::before' in CSS and "position: absolute" in CSS.split('.tile[class*=" res-"]::before', 1)[1][:80]
    assert '.tile[data-stale][class*=" res-"]::before { opacity: 0.5; }' in CSS


def test_the_code_in_the_error_code_links_is_url_encoded():
    html = (WEB / "templates" / "admin_hms.html").read_text(encoding="utf-8")
    assert "?code={{ r.code|urlencode }}" in html
    # The own-text form posts the code to /admin/hms/text, which builds the way back with quote() (2026-12-22)
    assert 'RedirectResponse(f"/admin/hms?code={quote(code)}"' in (WEB / "app.py").read_text(encoding="utf-8")
    assert "?code={{ r.code }}" not in html and "?code={{ found.code }}" not in html
