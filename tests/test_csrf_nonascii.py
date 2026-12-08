"""A CSRF token with characters outside ASCII is refused (403), not an internal error (design review 2026-12-08)."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.adapters.registry import AdapterFactory
from app.auth import csrf_ok
from app.domain.manager import StatusManager
from app.web.app import create_app
from tests.conftest import Services, login


def test_csrf_ok_compares_any_text():
    assert csrf_ok("abc", "abc")
    assert not csrf_ok("abc", "æøå")
    assert not csrf_ok("abc", "")
    assert not csrf_ok("abc", None)


def test_non_ascii_token_gives_403(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    app = create_app(StatusManager([], AdapterFactory(svc.repo)), svc.auth, svc.repo, start_manager=False)
    with TestClient(app, raise_server_exceptions=False) as c:
        login(c)
        assert c.post("/logout", data={"csrf": "æøå"}).status_code == 403


def test_non_ascii_origin_gives_403(tmp_path):
    """The Origin check compares plain text, so a header outside ASCII is refused, never an error."""
    svc = Services(str(tmp_path / "db.sqlite3"))
    app = create_app(StatusManager([], AdapterFactory(svc.repo)), svc.auth, svc.repo, start_manager=False)
    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.post("/login", data={"username": "x", "password": "y"},
                   headers={"Origin": "http://æøå.example".encode("latin-1")})
        assert r.status_code == 403
