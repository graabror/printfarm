"""Help: the user guide shown by the app, without internet (app/web/helpdoc.py)."""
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


def test_help_is_in_the_top_bar_of_every_page_and_opens_where_you_came_from(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    c = TestClient(create_app(StatusManager([], AdapterFactory(svc.repo)), svc.auth, svc.repo, start_manager=False))
    with c:
        assert c.get("/help", follow_redirects=False).status_code != 200  # behind login like every page
        login(c)
        r = c.get("/help", headers={"referer": "http://testserver/files"})
        assert r.status_code == 200 and 'data-start="print-a-file"' in r.text
        assert "To send is to start." in r.text and 'id="when-something-needs-a-person"' in r.text
        # Help is in the top bar, before Settings, and not in the settings menu; About is last there
        for path in ("/", "/settings", "/admin/printers", "/help"):
            page = c.get(path).text
            top = page[page.index('<header class="top">'):page.index("</header>")]
            assert top.index('class="nav-help') < top.index('class="nav-settings'), path
            assert page.count('href="/help"') == 1, path
        assert 'class="settings-nav"' not in r.text
        menu = c.get("/settings").text
        menu = menu[menu.index('class="settings-nav"'):menu.index("</nav>", menu.index('class="settings-nav"'))]
        # the test app has no job system, so Production (start rules, slicing) is not there
        groups = ["Printers and power", "People and access", "Administration"]
        assert [h for h in groups if f'<p class="settings-group">{h}</p>' in menu] == groups
        assert menu.index('href="/admin/printers"') < menu.index('href="/admin/users"') < menu.index('href="/admin/features"') < menu.index('href="/about"')
        # on a phone the menu folds to one line: the button is there, hidden until the script has named it
        assert 'id="settingsToggle" aria-expanded="false"' in menu and " hidden>" in menu
        printers = c.get("/admin/printers").text
        head = printers[printers.index('<div class="actions">'):printers.index("</div>", printers.index('<div class="actions">'))]
        assert "/admin/printers/setup" not in head and 'btn link' not in head
        # The line "Printer not on the network yet?" is shown only on an empty list (operator 2026-12-18).
        assert 'Printer not on the network yet? <a href="/admin/printers/setup">' in printers
        assert menu.rstrip().endswith("</a>") and menu.rindex("<a ") == menu.index('<a href="/about"')
        assert 'data-start="keeping-printfarm-running"' in c.get("/help", headers={"referer": "http://testserver/admin/backup"}).text
        assert 'data-start=""' in c.get("/help").text
