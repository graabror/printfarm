"""A keyboard user can skip the top bar: the first thing on every page is a link to the content (WCAG 2.4.1)."""
from __future__ import annotations

import re

from fastapi.testclient import TestClient

from app.adapters.registry import AdapterFactory
from app.domain.manager import StatusManager
from app.web.app import create_app
from tests.conftest import Services, login


def test_every_page_starts_with_a_link_that_skips_to_the_content(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    c = TestClient(create_app(StatusManager([], AdapterFactory(svc.repo)), svc.auth, svc.repo, start_manager=False))
    with c:
        pages = [c.get("/login").text]
        login(c)
        pages += [c.get(p).text for p in ("/", "/settings", "/admin/printers", "/help")]
        for page in pages:
            body = page[page.index("<body"):]
            first = re.search(r"<(a|button|input|select|textarea)\b[^>]*>", body[body.index(">") + 1:])
            assert first and 'class="skip-link" href="#main"' in first.group(0)
            assert '<main class="wrap" id="main" tabindex="-1">' in page
        c.get("/lang/nb?next=/")
        assert ">Hopp til innholdet</a>" in c.get("/").text
