"""Settings › About: the version, the licence and the "created by" screen (operator 2026-12-07)."""
from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient

from tests.test_feedback import build, login

WEB = Path(__file__).resolve().parents[1] / "app" / "web"


def test_about_page_shows_version_credits_and_loads_only_its_own_files(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        page = c.get("/about").text
        assert 'href="/about"' in c.get("/settings").text
        assert "AGPL-3.0" in page and "created by" in page and 'id="creditsPlay"' in page
        # AGPL-3.0 section 13: the page offers the source code, and names the software of others.
        assert 'href="https://github.com/graabror/printfarm"' in page and "THIRD_PARTY.md" in page
        assert "<audio" not in page and "autoplay" not in page  # music only after a press
        assert "<img" not in page.split('id="credits"')[1].split("</section>")[0]  # the portrait is text
        assert "%%%%%%%%" in page
        for path in re.findall(r'(?:src|href)="(/static/(?:css/credits|js/credits|img/credits)[^"]+)"', page):
            assert c.get(path).status_code == 200, path
        assert "/static/css/credits.css" not in c.get("/settings").text  # the style stays on its own page


def test_credits_keep_within_the_page_and_the_portrait_is_text_only():
    css = (WEB / "static" / "css" / "credits.css").read_text(encoding="utf-8")
    rules = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for sel in re.findall(r"(?:^|\})\s*([^{}@]+)\{", rules):
        if sel.strip() in ("from", "to"):
            continue
        assert ".credits" in sel, sel  # nothing outside the screen is restyled
    assert "prefers-reduced-motion: reduce" in css
    js = (WEB / "static" / "js" / "credits.js").read_text(encoding="utf-8")
    assert "addEventListener('click'" in js and "http" not in js  # made in the browser, nothing fetched
    # The portrait is drawn with text characters. No photo of a person is shipped (operator 2026-12-07).
    assert not (WEB / "static" / "img" / "credits").exists()
    portrait = (WEB / "templates" / "_creator_ascii.txt").read_text(encoding="utf-8").splitlines()
    assert len(portrait) == 64 and {len(line) for line in portrait} == {72}
    assert set("".join(portrait)) <= set(" .·:-=+*%#@")
    about = (WEB / "templates" / "about.html").read_text(encoding="utf-8")
    assert "<img" not in about and '{% include "_creator_ascii.txt" %}' in about


def test_printer_panel_has_a_shortcut_to_the_printer_settings_for_operators():
    """Operator 2026-12-07: from the printer panel on the wall, one press to the printer's settings."""
    js = (WEB / "static" / "js" / "wall.js").read_text(encoding="utf-8")
    assert "canOperate && !p.simulated" in js and '/edit" aria-label="\' + esc(t("detail.settings"))' in js
