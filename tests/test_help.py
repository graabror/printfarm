"""Settings › Help: the user guide shown by the app, without internet (app/web/helpdoc.py)."""
from __future__ import annotations

import re

from fastapi.testclient import TestClient

from app.adapters.registry import AdapterFactory
from app.domain.manager import StatusManager
from app.web import helpdoc
from app.web.app import create_app
from tests.conftest import Services, login


def test_the_renderer_escapes_and_handles_what_the_guide_uses():
    body, toc = helpdoc.render("# T\n\n## 2. Add <b>x</b>\n\nA **bold** `c<d>` [doc](../x.md) [web](https://example.org/a) "
                               "[bad](javascript:alert(1))\n\n1. one\n   - inner\n2. two\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n"
                               "```bash\nsudo x <y>\n```\n\n> **Safety.** hot\n")
    assert toc == [("add-b-x-b", "2. Add <b>x</b>")]
    assert "<b>x</b>" not in body and "&lt;b&gt;x&lt;/b&gt;" in body
    assert "<strong>bold</strong>" in body and "<code>c&lt;d&gt;</code>" in body
    assert '<span class="doc-ref">doc</span>' in body and 'href="https://example.org/a"' in body
    assert "javascript:" not in body.replace('<span class="doc-ref">bad</span>', "")
    assert "<ol><li>one<ul><li>inner</li></ul></li><li>two</li></ol>" in body.replace("\n", "")
    assert '<th scope="col">A</th>' in body and "<td>2</td>" in body
    assert "sudo x &lt;y&gt;" in body and "warn-note" in body


def test_the_guide_renders_and_every_page_points_at_a_section_that_exists():
    body, toc = helpdoc.guide()
    anchors = set(re.findall(r'id="([^"]+)"', body))
    assert len(toc) >= 8
    for path, anchor in helpdoc.PAGE_SECTIONS.items():
        assert anchor in anchors, f"{path} points at #{anchor}, which the guide does not have"
    assert "<script" not in body and "**" not in body and "](" not in body
    assert helpdoc.section_for("/files/12") == "print-a-file" and helpdoc.section_for("/") == "the-status-page"
    assert helpdoc.section_for("/admin/backup") == "keeping-printfarm-running"


def test_the_help_page_is_in_settings_before_about_and_opens_where_you_came_from(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    c = TestClient(create_app(StatusManager([], AdapterFactory(svc.repo)), svc.auth, svc.repo, start_manager=False))
    with c:
        assert c.get("/help", follow_redirects=False).status_code != 200  # behind login like every page
        login(c)
        r = c.get("/help", headers={"referer": "http://testserver/files"})
        assert r.status_code == 200 and 'data-start="print-a-file"' in r.text
        assert "To send is to start." in r.text and 'id="when-something-needs-a-person"' in r.text
        nav = r.text[r.text.index('href="/admin/update"'):]
        assert nav.index('href="/help"') < nav.index('href="/about"')
        assert 'data-start=""' in c.get("/help").text
