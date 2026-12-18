"""The log: printer changes, app errors and job events in one place, with a filter for errors."""
from __future__ import annotations

import logging
import threading

from fastapi.testclient import TestClient

from app.domain.eventlog import EventLog
from app.domain.status import Connection, PrinterError, StatusDelta
from app.i18n import Msg
from app.web.app import create_app
from tests.conftest import login, make_manager


def _log(clock, services):
    m, _ = make_manager(clock)
    p = m.sink_for("p1s")
    p.session_started()
    p.update(StatusDelta(state="IDLE", errors=[]))
    return m, p, EventLog(services.auth.db, m)


def test_printer_changes_are_logged_after_baseline(clock, services):
    m, p, ev = _log(clock, services)
    ev.observe()
    assert ev.query() == []  # the first reading is the baseline
    p.update(StatusDelta(state="PRINTING"))
    ev.observe()
    p.update(StatusDelta(state="PAUSED", errors=[PrinterError("0300_400C", "Nozzle clog", "error")]))
    ev.observe()
    p.update(StatusDelta(errors=[]))
    ev.observe()
    rows = ev.query()
    texts = [(r["level"], r["code"]) for r in reversed(rows)]
    assert texts == [("info", "PRINTING"), ("warning", "PAUSED"), ("error", "0300_400C"), ("info", "0300_400C")]
    assert [r["code"] for r in ev.query(level="error")] == ["0300_400C"]
    assert {r["level"] for r in ev.query(level="warning")} == {"warning", "error"}
    assert ev.query(printer="core") == []


def test_startup_and_reconnect_are_not_noise(clock, services):
    m, _ = make_manager(clock)
    ev = EventLog(services.auth.db, m)
    p = m.sink_for("p1s")
    ev.observe()  # connecting: no baseline yet
    p.session_started()
    ev.observe()  # connected, but without a state yet
    p.update(StatusDelta(state="PRINTING", errors=[]))
    ev.observe()  # the first complete reading is the baseline
    assert [r for r in ev.query() if r["printer_id"] == "p1s"] == []
    p.update(StatusDelta(state="FINISHED"))
    ev.observe()
    assert [r["code"] for r in ev.query() if r["printer_id"] == "p1s"] == ["FINISHED"]


def test_connection_loss_is_logged(clock, services):
    m, p, ev = _log(clock, services)
    ev.observe()
    m.snapshot("p1s").set_connection(Connection.AUTH_FAILED, None)
    ev.observe()
    (row,) = ev.query(source="printer")
    assert (row["level"], row["code"]) == ("error", "AUTH_FAILED")


def test_app_warnings_from_other_threads_are_collected(clock, services):
    m, p, ev = _log(clock, services)
    logging.getLogger("app").addHandler(ev.handler)
    try:
        t = threading.Thread(target=lambda: logging.getLogger("app.adapters.bambu").warning("MQTT brutt for %s", "p1s"))
        t.start()
        t.join()
        logging.getLogger("httpx").warning("ikke vår")  # only the app's own loggers
        ev.flush()
    finally:
        logging.getLogger("app").removeHandler(ev.handler)
    (row,) = ev.query(source="app")
    assert row["level"] == "warning" and row["detail"] == "MQTT brutt for p1s" and row["code"] == "app.adapters.bambu"


def test_job_events_are_included_with_level(clock, services):
    m, p, ev = _log(clock, services)
    db = services.auth.db
    db.execute("INSERT INTO jobs (id, printer_id, printer_name, printer_model, original_name, stored_path, sha256, size, "
               "material, profile, verdict, verdict_reasons, marker, remote_name, state, created_by, created_at, updated_at) "
               "VALUES (1, 'p1s', 'P1S', 'P1S', 'a.3mf', 'x', 'h', 1, 'PLA', '{}', 'OK', '[]', 'm1', 'a', 'START_OBSERVED', "
               "'ola', '2026-01-01', '2026-01-01')")
    db.execute("INSERT INTO job_events (job_id, at, state, actor, detail) VALUES (1, '2026-11-24T10:00:00+00:00', "
               "'START_OBSERVED', 'system', ?)", (Msg("job.ev.ended_failed").to_json(),))
    db.execute("INSERT INTO job_events (job_id, at, state, actor, detail) VALUES (1, '2026-11-24T09:00:00+00:00', "
               "'START_REQUESTED', 'ola', ?)", (Msg("job.ev.start_requested").to_json(),))
    rows = ev.query(source="job")
    assert [(r["level"], r["job_id"]) for r in rows] == [("error", 1), ("info", 1)]
    assert len(ev.query(source="job", level="error")) == 1


def test_log_page_filters_and_is_accessible(clock, services):
    m, _ = make_manager(clock)
    p = m.sink_for("p1s")
    p.session_started()
    p.update(StatusDelta(state="IDLE", errors=[]))
    app = create_app(m, services.auth, services.repo, start_manager=False)
    ev = app.state.eventlog
    ev.observe()
    p.update(StatusDelta(state="FAILED", errors=[PrinterError("E9", "Heater fault", "error")]))
    ev.observe()
    with TestClient(app) as c:
        login(c)
        c.get("/lang/uk")
        r = c.get("/log")
        assert r.status_code == 200
        assert "Heater fault" in r.text and "Стан:" in r.text
        assert '<th scope="col">' in r.text and 'aria-labelledby="log-title"' in r.text
        assert "Помилка</span>" in r.text  # the level is shown as text, not only as colour
        # The code is shown once, next to the text. Counted in the table only: the page's form token is random and
        # holds "E9" now and then, which made this fail by chance.
        table = r.text[r.text.index("<table"):r.text.index("</table>")]
        assert table.count("E9") == 1
        app.state.translator.set_override("uk", "hms.E9", "The heater element fails (override)", "test", "2026-11-24T12:00:00+00:00")
        assert "The heater element fails (override)" in c.get("/log").text  # the same error code text as on the wall
        only = c.get("/log?level=error&source=printer&printer=p1s").text
        assert "The heater element fails (override)" in only and 'aria-current="true">Лише помилки' in only
        assert "Нічого в журналі не відповідає фільтру." in c.get("/log?printer=core").text
        assert c.get("/log?level=<x>&source=evil&printer=nope&page=-3").status_code == 200


def test_since_tracks_when_the_state_began_and_survives_a_restart(clock, services):
    """The card shows "Finished 14:02" (operator 2026-11-29): the time comes from the transition, also after a
    restart.
    """
    import time as _t
    m, p, ev = _log(clock, services)
    ev.observe()
    assert ev.since("p1s", "IDLE") is None  # the baseline after start-up: unknown when it became idle
    p.update(StatusDelta(state="FINISHED"))
    before = _t.time()
    ev.observe()
    at = ev.since("p1s", "FINISHED")
    assert at is not None and before - 1 <= at <= _t.time() + 1
    assert ev.since("p1s", "IDLE") is None  # a state other than the printer has
    # New start-up: the time is taken from the log when the last transition was to the same state
    fresh = EventLog(services.auth.db, m)
    fresh.observe()
    assert fresh.since("p1s", "FINISHED") is not None and abs(fresh.since("p1s", "FINISHED") - at) < 2


def test_the_log_page_gets_the_newest_lines_from_each_source_and_pages_through_them(clock, services):
    """Each source is read by its own index and the lists are merged (the whole log was sorted for every
    page, measured 2026-12-07)."""
    db = services.auth.db
    ev = EventLog(db, make_manager(clock)[0])
    for i in range(30):
        db.execute("INSERT INTO event_log (at, level, source, printer_id, code, detail) VALUES (?,?,?,?,?,?)",
                   (f"2026-12-01T10:{i:02d}:00+00:00", "error" if i % 10 == 0 else "info", "printer" if i % 2 else "app",
                    "p1s" if i % 2 else None, None, f"line {i}"))
    every = ev.query(limit=100)
    assert [r["detail"] for r in every] == [f"line {i}" for i in range(29, -1, -1)]
    assert [r["detail"] for r in ev.query(limit=10, offset=10)] == [f"line {i}" for i in range(19, 9, -1)]
    assert [r["detail"] for r in ev.query(level="error")] == ["line 20", "line 10", "line 0"]
    assert len(ev.query(source="printer")) == 15 and len(ev.query(printer="p1s", limit=5)) == 5
    assert ev.query(source="job") == [] and "n" not in every[0]


def test_a_large_read_does_not_wait_for_the_connection_the_app_writes_on(tmp_path):
    """The log and the statistics read on their own connection: a write in progress does not hold them up,
    and they do not hold up the status wall (measured 2026-12-07: other pages waited up to 6 s)."""
    from app.db import Database
    db = Database(tmp_path / "x.sqlite3")
    db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES ('a', '1', 'now', 'test')")
    assert db.read_one("SELECT value FROM settings WHERE key = 'a'")["value"] == "1"  # sees what is written
    got = []
    with db._lock:  # the main connection is busy
        t = threading.Thread(target=lambda: got.append(len(db.read_all("SELECT key FROM settings WHERE key = 'a'"))))
        t.start()
        t.join(5)
        assert got == [1]
    db.close()
    mem = Database(":memory:")
    assert mem.read_all("SELECT 1 AS x")[0]["x"] == 1  # one connection only: the same answers


def test_last_print_is_kept_with_its_job_and_result_and_cleared_by_a_new_print(clock, services):
    """1.0.14 (operator review): an idle L tile says how the last print ended. The job name seen while printing
    is kept (Prusa clears it at the end); a new print clears the line; after a restart the result and time come
    from the log, without the job name."""
    m, p, ev = _log(clock, services)
    ev.observe()
    assert ev.last_print("p1s") is None
    p.update(StatusDelta(state="PRINTING", job_name="benchy.gcode"))
    ev.observe()
    assert ev.last_print("p1s") is None
    p.update(StatusDelta(state="FINISHED", job_name=""))
    ev.observe()
    lp = ev.last_print("p1s")
    assert lp["result"] == "FINISHED" and lp["job"] == "benchy.gcode" and lp["ts"]
    p.update(StatusDelta(state="IDLE"))
    ev.observe()
    assert ev.last_print("p1s")["result"] == "FINISHED"  # still known while idle
    fresh = EventLog(services.auth.db, m)
    fresh.observe()
    assert fresh.last_print("p1s")["result"] == "FINISHED" and fresh.last_print("p1s")["job"] is None
    p.update(StatusDelta(state="PRINTING", job_name="cube.gcode"))
    ev.observe()
    assert ev.last_print("p1s") is None
    p.update(StatusDelta(state="STOPPED"))
    ev.observe()
    assert ev.last_print("p1s")["result"] == "STOPPED" and ev.last_print("p1s")["job"] == "cube.gcode"
    p.update(StatusDelta(state="PRINTING", job_name="cube.gcode"))
    ev.observe()
    fresh2 = EventLog(services.auth.db, m)
    fresh2.observe()
    assert fresh2.last_print("p1s") is None  # a print started after the last end: nothing to show
    p.update(StatusDelta(state="STOPPED"))
    ev.observe()  # logged as the newest end; the printer then starts again while the app is down
    p.update(StatusDelta(state="PRINTING", job_name="next.gcode"))
    fresh3 = EventLog(services.auth.db, m)
    fresh3.observe()
    assert fresh3.last_print("p1s") is None  # printing at start-up: the log's newest end is not the last print


def test_last_print_name_is_used_once(clock, services):
    """Quality review L1: a stop or failure later, with no print in between, does not carry the old name."""
    m, p, ev = _log(clock, services)
    ev.observe()
    p.update(StatusDelta(state="PRINTING", job_name="benchy.gcode"))
    ev.observe()
    p.update(StatusDelta(state="FINISHED", job_name=""))
    ev.observe()
    assert ev.last_print("p1s")["job"] == "benchy.gcode"
    p.update(StatusDelta(state="IDLE"))
    ev.observe()
    p.update(StatusDelta(state="FAILED"))  # an error or a reset, no print around it
    ev.observe()
    assert ev.last_print("p1s") == {"result": "FAILED", "ts": ev.last_print("p1s")["ts"], "job": None,
                                    "took_s": None, "progress": None, "error": None,
                                    "stopped": True}  # FAILED with no error: a stop (Kvalitet M1)


def test_the_last_print_knows_how_long_it_took_how_far_it_came_and_why(clock, services, monkeypatch):
    """B1 (operator 2026-12-10, the result strip): "Finished 14:02 · 3 h 12 min", "Stopped 10:40 · 41%" and the
    printer's own reason for a failure. A pause in the middle is the same print."""
    import app.domain.eventlog as el
    now = [1_000_000.0]
    monkeypatch.setattr(el.time, "time", lambda: now[0])
    m, p, ev = _log(clock, services)
    ev.observe()
    p.update(StatusDelta(state="PRINTING", job_name="brakett.3mf", progress_pct=5.0))
    ev.observe()
    now[0] += 3600
    p.update(StatusDelta(state="PAUSED", progress_pct=50.0))
    ev.observe()
    now[0] += 3 * 3600 + 12 * 60 - 3600
    p.update(StatusDelta(state="PRINTING", progress_pct=99.6))
    ev.observe()
    p.update(StatusDelta(state="FINISHED", progress_pct=100.0))
    ev.observe()
    x = ev.last_print("p1s")
    assert x["took_s"] == 3 * 3600 + 12 * 60 and x["progress"] == 100 and x["error"] is None
    p.update(StatusDelta(state="PRINTING", job_name="hylle.3mf", progress_pct=0.0))
    ev.observe()
    now[0] += 600
    p.update(StatusDelta(state="PRINTING", progress_pct=12.4))
    ev.observe()
    p.update(StatusDelta(state="FAILED", errors=[PrinterError("0700_8010", "Filament ran out", "error")]))
    ev.observe()
    x = ev.last_print("p1s")
    assert x["result"] == "FAILED" and x["progress"] == 12 and x["took_s"] == 600
    assert x["error"] == {"code": "0700_8010", "message": "Filament ran out"} and x["stopped"] is False
