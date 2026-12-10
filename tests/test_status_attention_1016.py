"""Status and Attention after the operator's 2026-12-09 evening round (1.0.16): Tiles and Map are two views, Select
turns the filter row into the action bar (item 5), and Attention's Projects lines are cards (items 1, 2). Full screen,
which replaced the Wall display on 2026-12-10, has its own tests (tests/test_full_screen.py)."""
from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.i18n import Msg, Translator
from app.web import attention_web
from tests.conftest import features_on, login
from tests.test_web import build

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "app" / "web"
WALL = (WEB / "static" / "js" / "wall.js").read_text(encoding="utf-8")
CSS = (WEB / "static" / "css" / "app.css").read_text(encoding="utf-8")
EN = json.loads((WEB / "i18n" / "en.json").read_text(encoding="utf-8"))
ATTN = (WEB / "templates" / "attention.html").read_text(encoding="utf-8")


def _status_page(clock, services, **kw) -> str:
    with TestClient(build(clock, services, **kw)[2]) as c:
        login(c)
        return c.get("/").text


# --- Views: Tiles | Map, then S M L XL -----------------------------------------------------------------------------

def test_tiles_and_map_are_two_views_and_map_is_not_a_size(clock, services):
    features_on(services.db, "floor_map")  # off in a new installation since 1.0.16
    page = _status_page(clock, services)
    assert 'data-view="tiles"' in page and 'data-view="map"' in page
    assert 'data-size="MAP"' not in page  # Map is in one place only
    assert page.index('id="views"') < page.index('id="sizes"')
    assert 'store.get("pf-size", "") === "MAP"' in WALL  # a device that chose Map before 1.0.16 keeps the map


def test_the_map_view_is_hidden_while_floor_map_is_off(clock, services):
    page = _status_page(clock, services)  # Floor map is off in a new installation
    assert 'id="views"' not in page and 'data-view="map"' not in page
    features_on(services.db, "floor_map")
    assert 'data-view="map"' in _status_page(clock, services)


# --- Select (item 5) ---------------------------------------------------------------------------------------------

def test_select_turns_the_filter_row_into_the_action_bar(clock, services):
    page = _status_page(clock, services)
    # the bar sits right after the filter row, at the top, not floating at the bottom of the screen
    assert page.index('id="tools"') < page.index('id="selbar"') < page.index('id="racks"')
    assert 'id="selNone"' not in page  # "All shown" clears again when all are ticked
    assert "body[data-selecting] .tools { display: none; }" in CSS
    assert re.search(r"\.selbar \{ position: sticky; top: 0;", CSS)


def test_every_action_is_shown_and_a_greyed_one_says_why():
    assert "if (!n) return" not in WALL  # an action that applies to none is no longer left out
    assert 'aria-disabled="true" title="' in WALL and 'class="visually-hidden">. ' in WALL
    assert "if (!ids.length) { say(bulkWhy(action, 0)); return; }" in WALL
    actions = re.findall(r'\["([a-z_]+)", "[a-z._]+", function \(p\)', WALL)
    assert {"pause", "resume", "maintenance_on", "maintenance_off", "release", "accept", "reject"} <= set(actions)
    for a in actions + ["none"]:
        assert EN.get("wall.sel_why." + a), a
    assert EN["wall.sel_all"] == "All shown"
    # "…" where a confirmation opens (1.0.16 rule): every action but Accepted and Rejected
    assert '(b[0] === "accept" || b[0] === "reject" ? "" : "…")' in WALL


# --- Attention (items 1 and 2) -----------------------------------------------------------------------------------

def test_project_lines_become_cards_with_the_button_that_fixes_them():
    items = [
        (Msg("project.attn.no_file", project="Brackets", part="Left", types="P1S 0.4 mm"), "/projects/p1?tab=parts#part-3"),
        (Msg("project.attn.no_verdict", project="Brackets", n=2), "/projects/p1?tab=plates&verdict=no_verdict"),
        (Msg("project.attn.end_unseen", printer="Core 1"), "/?printer=core"),
        (Msg("project.attn.cannot_start", printer="Core 1", reason=Msg("project.st.no_file").to_json()), "/?printer=core"),
    ]
    cards = attention_web.project_cards(items, Translator(), "en", lambda v, lang: str(v).replace(".", ","))
    assert [(c["name"], c["sub"], c["fix"], c["href"]) for c in cards] == [
        ("Brackets", "Left", "Add a file", "/projects/p1?tab=parts#part-3"),
        ("Brackets", "", "Set verdicts", "/projects/p1?tab=plates&verdict=no_verdict"),
        ("Core 1", "", "Show the printer", "/?printer=core"),
        ("Core 1", "", "Show the printer", "/?printer=core"),
    ]
    assert cards[0]["state"] == "No approved file for P1S 0,4 mm"  # the language's decimal sign
    assert cards[1]["state"] == "2 plates without a verdict"
    assert cards[3]["state"].startswith("Ready, but cannot start. ") and "{" not in cards[3]["state"]
    # a line of a kind the page does not know yet keeps its whole text and opens the project
    other = attention_web.project_cards([(Msg("project.attn.title"), "/projects/p1")], Translator(), "en", lambda v, l: v)
    assert other[0]["fix"] == "Open the project" and other[0]["state"] == "Projects"


def test_attention_page_shows_project_cards_and_no_note(tmp_path):
    from tests.test_projects_overview import _web
    import time
    c, jobs = _web(tmp_path)
    ps = jobs.projects
    pid = ps.create("Brackets", user="ola")
    part = ps.add_part(pid, "Bracket", 4, "ola")
    ps.db.execute("UPDATE projects SET state = 'active' WHERE id = ?", (pid,))
    ps.allocate(pid, "printer", "core", "ola")
    with c:
        end = time.time() + 3
        while not ps.attention_items() and time.time() < end:
            time.sleep(0.05)
        login(c, "ola", "operatør-passord-1")
        page = c.get("/attention").text
    assert f'<a class="btn primary" href="/projects/{pid}?tab=parts#part-{part}">Add a file</a>' in page
    assert '<span class="attn-name">Brackets</span>' in page and '<span class="muted">Bracket</span>' in page
    assert "Open Projects" not in page and 'href="/projects">' not in page  # no separate link
    assert "grouped by reason" not in page  # item 2: the note under the heading is gone
    assert "attention.help" not in ATTN and "project.attn.open" not in ATTN
    assert "attention.help" not in EN and "project.attn.open" not in EN
