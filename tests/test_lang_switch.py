"""The language switch at the top of every page: a setting for the installation, off until an administrator
ticks two or more languages under Settings › General."""
from __future__ import annotations

import re

from fastapi.testclient import TestClient

from app.adapters.registry import AdapterFactory
from app.domain.manager import StatusManager
from app.web.app import create_app
from tests.conftest import Services, login


def _csrf(page: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', page).group(1)


def test_the_switch_is_off_by_default_and_shows_the_ticked_languages_on_every_page(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    c = TestClient(create_app(StatusManager([], AdapterFactory(svc.repo)), svc.auth, svc.repo, start_manager=False))
    with c:
        login(c)
        page = c.get("/settings").text
        assert 'class="seg nav-lang"' not in page and "Language switch on every page" in page
        # one language is no choice: still off
        c.post("/settings/lang-switch", data={"csrf": _csrf(page), "langs": ["uk"]})
        assert 'class="seg nav-lang"' not in c.get("/").text
        c.post("/settings/lang-switch", data={"csrf": _csrf(page), "langs": ["uk", "en", "xx"]})
        for path in ("/", "/stats", "/stock", "/settings", "/help"):
            head = c.get(path).text
            switch = head[head.index('class="seg nav-lang"'):head.index('class="nav-settings')]
            assert re.findall(r'href="/lang/(\w+)\?next=', switch) == ["en", "uk"], path  # the app's order, known codes only
            assert ">EN</a>" in switch and ">УКР</a>" in switch and 'lang="uk"' in switch
        # one click changes the language on this device and comes back to the same page
        r = c.get("/lang/uk?next=/stock", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/stock"
        assert '<html lang="uk">' in c.get("/stock").text
        # unticking everything turns it off again
        c.post("/settings/lang-switch", data={"csrf": _csrf(page)})
        assert 'class="seg nav-lang"' not in c.get("/").text


def test_only_an_administrator_can_change_the_switch(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    c = TestClient(create_app(StatusManager([], AdapterFactory(svc.repo)), svc.auth, svc.repo, start_manager=False))
    with c:
        login(c)
        page = c.get("/settings").text
        assert c.post("/settings/lang-switch", data={"csrf": "wrong", "langs": ["en", "uk"]}).status_code in (400, 403)
        assert 'class="seg nav-lang"' not in c.get("/").text
        svc.auth.create_user("op", "operator-password-1", "operator")
        c.post("/logout", data={"csrf": _csrf(page)})
        login(c, "op", "operator-password-1")
        page = c.get("/settings").text
        assert "Language switch on every page" not in page
        assert c.post("/settings/lang-switch", data={"csrf": _csrf(page), "langs": ["en", "uk"]}).status_code == 403
