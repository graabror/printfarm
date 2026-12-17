"""HMS 0500-0600-0002-0070 and the printer panel's codes (operator 2026-12-11, after the liveview test on the farm).

The code means "LAN-only liveview was off when the printer started" (P2S firmware 01.02.00.00; it stays until a
restart). It is a note, not a fault: it leaves the tile's errors for ``notes``, with the app's own text, and the
camera's own signal stays ``rtsp_url`` (camera_lan)."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.hms import APP_NOTES
from app.i18n import Translator
from app.web.tiles import tile as build_tile
from tests.conftest import login
from tests.test_cards_k7_k12 import _view
from tests.test_web import build

WALL = (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "wall.js").read_text(encoding="utf-8")
CODE = "HMS_0500_0600_0002_0070"


def test_0070_is_a_calm_note_with_the_apps_text_not_a_warning_or_a_guess():
    assert CODE in APP_NOTES
    v = _view({"state": "IDLE", "errors": ({"code": CODE, "message": None, "severity": "warning"},
                                           {"code": "HMS_0300_0100_0001_0007", "message": None, "severity": "warning"})})
    t = build_tile(v, Translator(), "en")
    assert [e["code"] for e in t["errors"]] == ["HMS_0300_0100_0001_0007"]  # the other warning stays
    (note,) = t["notes"]
    assert note["severity"] == "info" and note["own"] is True and note["hint"] is None
    assert note["text"].startswith("LAN-only liveview was off when the printer started")
    assert t["cls"] == "idle"


def test_the_panel_says_whose_text_it_is_since_when_and_how_many_others():
    body = WALL.split("  function codeItem(id, e) {", 1)[1].split("\n  }\n", 1)[0]
    assert 'meta.push(esc(t("detail.err_own")))' in body
    assert 't("detail.err_since", { time: pastTime(since.data[e.code]) })' in body
    assert 'othersWith(id, e.code)' in body
    assert 'cause += \'<ul class="pd-notes"' in WALL  # the notes: in the panel only


def test_codes_since_comes_from_the_event_log(clock, services):
    m, f, app = build(clock, services)
    services.db.execute("INSERT INTO event_log (at, level, source, printer_id, code, detail) VALUES (?,?,?,?,?,?)",
                        ("2026-12-11T07:16:00+00:00", "warning", "printer", "p1s", CODE, "{}"))
    services.db.execute("INSERT INTO event_log (at, level, source, printer_id, code, detail) VALUES (?,?,?,?,?,?)",
                        ("2026-12-11T08:00:00+00:00", "info", "printer", "p1s", CODE, "{}"))  # a "cleared" line
    with TestClient(app) as c:
        login(c)
        got = c.get(f"/api/printers/p1s/codes-since?codes={CODE},E9").json()
        assert c.get("/api/printers/nobody/codes-since?codes=x").status_code == 404
    assert list(got) == [CODE] and abs(got[CODE] - 1796973360.0) < 1


def test_the_panels_texts_reach_the_browser():
    """Review M1: the panel's texts must be among the texts sent to the browser, or it shows the keys."""
    import json

    from app.web.app import JS_I18N_PREFIXES
    en = json.loads((Path(__file__).resolve().parents[1] / "app" / "web" / "i18n" / "en.json").read_text("utf-8"))
    keys = set(__import__("re").findall(r't\("([a-z_.]+)"', WALL.split("  function codeItem(id, e) {", 1)[1]
                                           .split("\n  }\n", 1)[0])) | {"detail.notes"}
    assert keys >= {"detail.err_own", "detail.err_since", "detail.err_others", "detail.err_others_one"}
    for k in keys:
        assert k in en and k.startswith(JS_I18N_PREFIXES), k


def test_the_served_page_carries_the_panel_texts(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        html = c.get("/").text
    assert "detail.err_own" in html and "Text from this app, not from Bambu." in html
