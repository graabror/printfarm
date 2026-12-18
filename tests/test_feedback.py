"""Feedback: send from all pages, a list for the operator and administrator, ZIP export without connection data.
"""
from __future__ import annotations

import io
import json
import re
import zipfile

import pytest

from fastapi.testclient import TestClient

from app.web.app import create_app
from tests.conftest import login
from tests.test_web import build

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


@pytest.fixture(autouse=True)
def _feedback_on(services):
    """The button is off on a new installation (version 1.0). These tests are about an installation that uses it."""
    services.db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES ('feedback.enabled', 'on', '', 'test')")


def _token(html):
    return re.search(r'data-csrf="([^"]+)"', html).group(1)


def test_send_list_and_export(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        c.get("/lang/uk")
        home = c.get("/")
        assert 'id="feedbackBtn"' in home.text and "Відгук" in home.text
        tok = _token(home.text)
        assert c.post("/api/feedback", data={"text": "x"}).status_code == 403  # CSRF
        r = c.post("/api/feedback", headers={"X-CSRF-Token": tok},
                   data={"kind": "bug", "text": "Flisen viser feil", "page": "/?x=1",
                         "client": json.dumps({"width": 1280, "height": 800, "theme": "dark", "lang": "uk",
                                               "browser": "Test", "host": "10.0.0.9", "token": "hemmelig"}),
                         "printers": json.dumps(["p1s", "core", "finnes-ikke"])},
                   files={"screenshot": ("s.png", PNG, "image/png")})
        assert r.status_code == 200 and r.json()["message"].startswith("Дякуємо!")
        assert c.post("/api/feedback", headers={"X-CSRF-Token": tok}, data={"text": "  "}).status_code == 400
        fb = app.state.feedback.list()[0]
        assert fb["client"] == {"width": 1280, "height": 800, "theme": "dark", "lang": "uk", "browser": "Test"}
        assert [p["name"] for p in fb["printers"]] == [m.configs["p1s"].name, m.configs["core"].name]
        assert "host" not in json.dumps(fb["printers"]) and "serial" not in json.dumps(fb["printers"])
        assert fb["screenshot"] and fb["app_version"]
        page = c.get("/feedback?status=new")
        assert "Flisen viser feil" in page.text and "/feedback/1/screenshot.png" in page.text
        assert c.get("/feedback/1/screenshot.png").content == PNG
        z = c.post("/feedback/export", data={"csrf": re.search(r'name="csrf" value="([^"]+)"', page.text).group(1),
                                             "scope": "new"})
        assert z.headers["content-type"] == "application/zip"
        with zipfile.ZipFile(io.BytesIO(z.content)) as zf:
            assert sorted(zf.namelist()) == ["feedback.json", "screenshots/feedback-1.png"]
            doc = json.loads(zf.read("feedback.json"))
        assert doc["count"] == 1 and doc["reports"][0]["text"] == "Flisen viser feil"
        assert app.state.feedback.counts() == {"new": 0, "done": 1}  # exporting makes it done (operator 2026-12-09)
        tabs = c.get("/feedback").text
        assert "status=done" in tabs and "status=exported" not in tabs


def test_feedback_list_needs_operator(clock, services):
    services.auth.create_user("vera", "viewer-passord-1", "viewer")
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c, "vera", "viewer-passord-1")
        tok = _token(c.get("/").text)
        assert c.post("/api/feedback", headers={"X-CSRF-Token": tok}, data={"text": "Hei"}).status_code == 200
        assert c.get("/feedback", follow_redirects=False).status_code in (303, 403)
        assert c.get("/feedback/1/screenshot.png", follow_redirects=False).status_code in (303, 403)


def test_non_png_screenshot_is_ignored(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        tok = _token(c.get("/").text)
        c.post("/api/feedback", headers={"X-CSRF-Token": tok}, data={"text": "x"},
               files={"screenshot": ("s.png", b"<svg onload=alert(1)>", "image/png")})
        assert app.state.feedback.list()[0]["screenshot"] is None


def test_mine_export_receipt_and_purge(clock, services, tmp_path):
    """The user sees and exports their own reports. Export acknowledges, and acknowledged ones are deleted after
    N days.
    """
    services.auth.create_user("vera", "viewer-passord-1", "viewer")
    m, f, app = build(clock, services)
    store = app.state.feedback
    with TestClient(app) as c:
        login(c, "vera", "viewer-passord-1")
        c.get("/lang/uk")
        tok = _token(c.get("/").text)
        c.post("/api/feedback", headers={"X-CSRF-Token": tok}, data={"kind": "idea", "text": "Mitt ønske"},
               files={"screenshot": ("s.png", PNG, "image/png")})
        store.add(kind="bug", text="Noen andres", page="/", app_version="x", client={}, printers=[], app_errors=[],
                  created_by="admin")
        page = c.get("/feedback/mine")
        assert page.status_code == 200 and "Mitt ønske" in page.text and "Noen andres" not in page.text
        assert "Збережено" in page.text
        csrf = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
        z = c.post("/feedback/mine/export", data={"csrf": csrf})
        with zipfile.ZipFile(io.BytesIO(z.content)) as zf:
            assert [r["text"] for r in json.loads(zf.read("feedback.json"))["reports"]] == ["Mitt ønske"]
        mine = store.mine("vera")[0]
        assert mine["receipt"] == "self" and "Експортовано вами" in c.get("/feedback/mine").text
        # a user's own export is only a copy for them: still new for the administrator, and never deleted for it
        # (operator 2026-12-09)
        assert mine["status"] == "new" and not mine["exported_at"]
        assert "Буде видалено із застосунку" not in c.get("/feedback/mine").text
        assert sorted(r["text"] for r in store.list("new")) == ["Mitt ønske", "Noen andres"]
        assert c.post("/feedback/keep", data={"csrf": csrf, "days": "7"}).status_code == 403  # administrator only
    store.export_zip([mine["id"]], "x")  # the developers fetch: "received" overrides own export
    got = store.get(mine["id"])
    assert got["receipt"] == "received" and got["status"] == "done" and got["exported_at"]
    shot = store.folder / got["screenshot"]
    assert shot.is_file()
    assert store.purge() == 0  # nettopp kvittert
    from datetime import datetime, timedelta, timezone
    later = (datetime.now(timezone.utc) + timedelta(days=31)).isoformat()
    assert store.purge(now=later) == 1  # only the acknowledged one
    assert store.get(mine["id"]) is None and not shot.exists()
    assert [r["text"] for r in store.list()] == ["Noen andres"]  # ukvittert, beholdes
    store.set_keep_days(7, "admin")
    assert store.keep_days() == 7


def test_button_is_off_in_a_new_installation_until_the_administrator_turns_it_on(clock, services):
    """The Feedback button is off on a new installation (operator 2026-12-09); the page says how reports reach the
    developers when the app has no internet."""
    from tests.conftest import csrf_of
    services.db.execute("DELETE FROM settings WHERE key = 'feedback.enabled'")
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        assert 'id="feedbackBtn"' not in c.get("/").text
        c.post("/feedback/enabled", data={"csrf": csrf_of(c.get("/feedback").text), "on": "1"})
        assert 'id="feedbackBtn"' in c.get("/").text
        admin = c.get("/feedback").text
        tok = csrf_of(admin)
        assert "The button is on." in admin and "github.com/graabror/printfarm/issues" in admin
        assert "USB stick" in admin and "sends nothing by itself" in admin
        assert c.post("/feedback/enabled", data={"csrf": "wrong", "on": "0"}).status_code == 403
        c.post("/feedback/enabled", data={"csrf": tok, "on": "0"})
        assert 'id="feedbackBtn"' not in c.get("/").text and "The button is off." in c.get("/feedback").text
        assert c.post("/api/feedback", headers={"X-CSRF-Token": tok}, data={"kind": "bug", "text": "x"}).status_code == 404
        assert c.post("/feedback/enabled", data={"csrf": tok, "on": "1"}, follow_redirects=False).status_code == 303
        assert 'id="feedbackBtn"' in c.get("/").text and "The button is on." in c.get("/feedback").text
        assert c.post("/api/feedback", headers={"X-CSRF-Token": tok}, data={"kind": "bug", "text": "x"}).status_code == 200
        c.post("/feedback/enabled", data={"csrf": tok, "on": "0"})
        assert 'id="feedbackBtn"' not in c.get("/").text
        services.db.execute("DELETE FROM settings WHERE key = 'feedback.enabled'")
        assert 'id="feedbackBtn"' not in c.get("/").text  # no choice made: off in a new installation (1.0.16)


def test_exported_reports_from_before_become_done_and_are_deleted_from_the_export(clock, services):
    """Operator 2026-12-09: New, Done and All; exported and done are one state. Reports an older version left as
    "exported" become done, and the N days count from the export; a report opened again is never deleted."""
    from datetime import datetime, timedelta, timezone
    from app.domain.feedback import FeedbackStore
    m, f, app = build(clock, services)
    store = app.state.feedback
    ids = [store.add(kind="bug", text=f"r{i}", page="/", app_version="x", client={}, printers=[], app_errors=[],
                     created_by="admin") for i in range(3)]
    long_ago = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat(timespec="seconds")
    store.db.execute("UPDATE feedback SET status = 'exported', exported_at = ? WHERE id = ?", (long_ago, ids[0]))
    store.db.execute("UPDATE feedback SET status = 'exported', exported_at = ? WHERE id = ?", (long_ago, ids[1]))
    store = FeedbackStore(store.db, store.folder)  # the next start of the app
    assert store.counts() == {"new": 1, "done": 2}
    store.mark_done(ids[1], "admin", done=False)  # opened again: new, and kept
    assert store.get(ids[1])["status"] == "new"
    store.mark_done(ids[1], "admin")  # and done again: not deleted because of the old export (review L2)
    store.mark_done(ids[2], "admin")  # done by hand, never exported: kept
    assert store.purge() == 1 and store.get(ids[0]) is None
    assert store.get(ids[1]) and store.get(ids[2])
