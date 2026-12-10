"""The Status page and full screen after the operator's 1.0.14 review: a short model label on the tiles, a dot
that names its state, "last seen 14:02" in place of "out of date", no note under the tiles, and an optional
colour per rack or row."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.models import PROFILES, model_labels, model_short
from app.racks import RackError, RackRepo
from tests.conftest import csrf_of, login
from tests.test_rack_rows import _hall, _on
from tests.test_web import build

WEB = Path(__file__).resolve().parents[1] / "app" / "web"
WALL = (WEB / "static" / "js" / "wall.js").read_text(encoding="utf-8")
CSS = (WEB / "static" / "css" / "app.css").read_text(encoding="utf-8")
EN = json.loads((WEB / "i18n" / "en.json").read_text(encoding="utf-8"))


def test_model_label_is_short_for_every_known_model():
    assert model_short("P2S") == "P2S" and model_short("CORE One L") == "C1L" and model_short("CORE One") == "C1"
    assert model_short("") == "" and model_short(None) == ""
    assert model_short("Some Very Long Printer") == "Some"
    for p in PROFILES:
        assert 1 <= len(model_short(p.model)) <= 6, p.model


def test_tiles_carry_the_short_model(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        tiles = c.get("/api/wall").json()["tiles"]
    assert tiles and all(t["model_short"] == model_short(t["model"]) for t in tiles)


def test_label_in_place_of_the_drawn_icon():
    assert "function lineIcon" in WALL  # still used inside the model image on L and XL
    assert 'class="mlabel" title="' in WALL  # 1.0.15: S and full screen only, as muted text
    assert ".tile .mlabel { flex: none; margin-left: auto;" in CSS


def test_dot_names_its_state_and_stale_says_when_last_seen():
    assert '<i class="dot" title="\' + esc(dotName(p))' in WALL
    assert 't("tile.seen_at", { time: seenAt(p) })' in WALL
    assert "tile.stale" not in EN and '"tile.stale"' not in WALL
    assert EN["tile.seen_at"] == "last seen {time}" and "{time}" in EN["tile.stale_help"]
    # The time is a 24-hour clock from the age of the last news, as for a printer without a connection
    assert "seenText((p._rx || received) / 1000 + serverSkew - p.age_s)" in WALL


def test_note_under_the_tiles_is_gone_and_its_meaning_is_in_help():
    for lang in ("en", "nb", "uk"):
        assert "wall.note_unknown" not in json.loads((WEB / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))
    assert "note_unknown" not in (WEB / "templates" / "index.html").read_text(encoding="utf-8")
    guide = (WEB / "help" / "user-guide.md").read_text(encoding="utf-8")
    assert "last seen" in guide and "unknown" in guide


def test_colour_mode_is_off_by_default_and_row_needs_rows(services):
    racks, ids, a, b = _hall(services)
    assert racks.colour_mode() == "off"
    racks.set_colour_mode("rack", "admin")
    assert racks.colour_mode() == "rack"
    racks.set_colour_mode("row", "admin")
    assert racks.colour_mode() == "off"  # rows are switched off
    _on(services.db)
    assert racks.colour_mode() == "row"
    with pytest.raises(RackError):
        racks.set_colour_mode("purple", "admin")


def test_colour_is_chosen_on_settings_racks_and_reaches_the_wall(clock, services):
    m, f, app = build(clock, services)
    _hall(services)
    with TestClient(app) as c:
        login(c)
        assert c.get("/api/wall").json()["colour"] == "off"
        page = c.get("/admin/racks").text
        assert '<details class="pop pop-right" id="colour">' in page and 'value="off" checked' in page
        top = page[page.index('class="panel-head racks-head"'):page.index('class="how-move"')]
        assert 'id="colour"' in top and "+ New rack" in top  # in the top bar, beside "+ New rack"
        assert 'value="row"' not in page  # rows are off
        r = c.post("/admin/racks-colour", data={"csrf": csrf_of(page), "mode": "rack"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/admin/racks#colour"
        assert c.get("/api/wall").json()["colour"] == "rack"
        assert c.post("/admin/racks-colour", data={"csrf": csrf_of(page), "mode": "x"}).status_code == 400
    with TestClient(app) as c:
        login(c, "leser", "viewer-passord-123")
        r = c.post("/admin/racks-colour", data={"mode": "off"}, follow_redirects=False)
        assert r.status_code in (303, 403)
    assert RackRepo(services.db).colour_mode() == "rack"
    racks_js = (WEB / "static" / "js" / "racks.js").read_text(encoding="utf-8")
    assert 'hashPop.matches("details.pop")' in racks_js  # "#colour" opens the dialog again


def test_group_colours_keep_clear_of_the_state_colours():
    assert "grpAttr(g.rack)" in WALL and WALL.count("grpAttr(g.rack)") == 2  # rack and map
    assert "return i < 0 ? 0 : i % 6 + 1;" in WALL
    light = ["#0e7c7b", "#c0457a", "#86604f", "#6d7a1d", "#3d6e8f", "#8b5a8c"]
    for n, col in enumerate(light, 1):
        assert f"--grp-{n}: {col};" in CSS
    state = ["#1a7a43", "#b42a22", "#6b3fc4", "#8c5800", "#4b5563", "#2563c9"]
    assert not set(light) & set(state)
    # the colour marks the rack, never the tile itself
    assert ".tile[data-grp]" not in CSS and ".rack[data-grp] { border-left: 4px solid var(--grp);" in CSS


def test_idle_l_tile_says_how_the_last_print_ended():
    """Operator (via the main thread, 2026-12-09): only the last print and its result, left out when unknown."""
    # 1.0.15: on every size ("Last: <job>"); L and XL put the result on its own line
    assert "lastPrint(p, big)" in WALL
    assert '["FINISHED", "FAILED", "STOPPED"].indexOf(p.state_code) >= 0) return "";' in WALL
    assert ".tile .last { font-size: 0.75em;" in CSS and EN["tile.last"] == "Last: {job}"
    assert EN["tile.last_job"] == "Last: {job} · {result}"
    for r in ("FINISHED", "FAILED", "STOPPED"):
        assert "{time}" in EN[f"tile.last.{r}"]


def test_tiles_carry_the_last_print(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        tiles = c.get("/api/wall").json()["tiles"]
    assert tiles and all("last_print" in t for t in tiles)


def test_model_label_keeps_the_number_apart():
    """Quality review N3: two unknown models that share a first word keep their numbers."""
    assert model_short("Kobra 2") == "Kobra2" and model_short("Kobra 3") == "Kobra3"
    assert model_short("Kobra 3 Max") == "Kobra3" and model_short("Kobra Max") == "Kobra"
    assert model_short("Centurion 5") == "Centuri5" and len(model_short("Averyverylongname 12345")) <= 8


def test_models_that_would_share_a_label_get_what_tells_them_apart():
    """Main thread after the 1.0.14 review: "Kobra 2 Pro" and "Kobra 2 Max" both gave "Kobra2"."""
    labels = model_labels(["Kobra 2 Pro", "Kobra 2 Max", "P2S", "CORE One L", "Kobra 3", None])
    assert labels["Kobra 2 Pro"] == "Kobra2 Pro" and labels["Kobra 2 Max"] == "Kobra2 Max"
    assert labels["Kobra 3"] == "Kobra3" and labels["P2S"] == "P2S" and labels["CORE One L"] == "C1L"
    assert model_labels(["Kobra 2 Pro"]) == {"Kobra 2 Pro": "Kobra2"}  # alone in the farm: the short one
    assert len(set(model_labels([p.model for p in PROFILES]).values())) == len(PROFILES)  # known ones never clash
