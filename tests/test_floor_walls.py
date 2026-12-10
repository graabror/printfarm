"""Walls, pathways and doors on the floor map (feedback #38, 1.0.18, option A chosen by the operator 2026-12-10).

The map keeps them beside the racks and the text labels in ``/api/floor``. Only an administrator stores them, and
the server washes what it gets: inside the frame, no wall of no length, no pathway with no area, and limits.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.web.app import create_app
from tests.conftest import Services, csrf_of, features_on, login, make_manager

ROOT = Path(__file__).resolve().parents[1]


def _client(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    features_on(svc.db, "floor_map")
    from tests.conftest import FakeClock
    m, _ = make_manager(FakeClock())
    return svc, TestClient(create_app(m, svc.auth, svc.repo))


def test_walls_pathways_and_doors_are_stored_and_washed(tmp_path):
    svc, c = _client(tmp_path)
    with c:
        login(c)
        page = c.get("/").text
        body = {
            "racks": {}, "labels": [],
            "walls": [{"x1": 1, "y1": 1, "x2": 60, "y2": 1}, {"x1": 5, "y1": 5, "x2": 5, "y2": 5},
                      {"x1": -3, "y1": 2, "x2": 9999, "y2": 2}, "not a wall"],
            "areas": [{"x": 2, "y": 20, "w": 50, "h": 4, "text": "  Main aisle  "}, {"x": 1, "y": 1, "w": 0, "h": 5},
                      {"x": 3, "y": 3, "w": 2, "h": 2, "text": "x" * 80}],
            "doors": [{"x": 10, "y": 1, "w": 10, "rot": 0}, {"x": 1, "y": 30, "w": 999, "rot": 90},
                      {"x": 4, "y": 4, "w": 0, "rot": 45}],
        }
        r = c.post("/api/floor", json=body, headers={"X-CSRF-Token": csrf_of(page)})
        assert r.status_code == 200
        saved = c.get("/api/floor").json()
        assert saved["walls"] == [{"x1": 1, "y1": 1, "x2": 60, "y2": 1}, {"x1": 0, "y1": 2, "x2": 400, "y2": 2}]
        assert saved["areas"] == [{"x": 2, "y": 20, "w": 50, "h": 4, "text": "Main aisle"},
                                  {"x": 3, "y": 3, "w": 2, "h": 2, "text": "x" * 40}]
        assert saved["doors"] == [{"x": 10, "y": 1, "w": 10, "rot": 0}, {"x": 1, "y": 30, "w": 40, "rot": 90},
                                  {"x": 4, "y": 4, "w": 2, "rot": 0}]
        # The save is written to the log, with what the map holds.
        row = svc.db.one("SELECT detail FROM audit_log WHERE action = 'floor_saved' ORDER BY id DESC LIMIT 1")
        assert row and "2 walls, 2 pathways, 3 doors" in row["detail"]


def test_limits_and_old_maps(tmp_path):
    svc, c = _client(tmp_path)
    with c:
        login(c)
        # A map saved before 1.0.18 has no walls, pathways or doors, and reads as empty lists.
        svc.db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES ('floor.layout', ?, '', '')",
                       (json.dumps({"racks": {}, "labels": [{"text": "Door", "x": 1, "y": 1}]}),))
        d = c.get("/api/floor").json()
        assert (d["walls"], d["areas"], d["doors"]) == ([], [], [])
        page = c.get("/").text
        many = {"walls": [{"x1": 0, "y1": i, "x2": 5, "y2": i} for i in range(400)],
                "areas": [{"x": 0, "y": 0, "w": 1, "h": 1} for _ in range(80)],
                "doors": [{"x": 0, "y": 0, "w": 3} for _ in range(150)], "walls_extra": 1}
        c.post("/api/floor", json=many, headers={"X-CSRF-Token": csrf_of(page)})
        d = c.get("/api/floor").json()
        assert (len(d["walls"]), len(d["areas"]), len(d["doors"])) == (300, 50, 100)
        # Something that is not a list is ignored, not an error.
        r = c.post("/api/floor", json={"walls": "x", "areas": {"a": 1}, "doors": None},
                   headers={"X-CSRF-Token": csrf_of(page)})
        assert r.status_code == 200 and r.json()["walls"] == []


def test_only_an_administrator_stores_the_drawing(tmp_path):
    svc, c = _client(tmp_path)
    with c:
        login(c)
        page = c.get("/").text
        body = {"walls": [{"x1": 1, "y1": 1, "x2": 9, "y2": 1}]}
        assert c.post("/api/floor", json=body).status_code == 403  # without CSRF
        c.cookies.clear()
        assert c.post("/api/floor", json=body, headers={"X-CSRF-Token": csrf_of(page)}).status_code in (401, 403)
        login(c)
        assert c.get("/api/floor").json()["walls"] == []


def test_the_editor_has_the_three_tools_and_their_texts():
    js = (ROOT / "app/web/static/js/wall.js").read_text()
    en = json.loads((ROOT / "app/web/i18n/en.json").read_text())
    for k in ("wall", "area", "door"):
        assert f"wall.map_help_{k}" in en and f"wall.map_add_{k}" in en
    assert 'data-tool="\' + k[0]' in js
    for key in set(re.findall(r't\("(wall\.map_[a-z_]+)"', js)):
        assert key in en, key
    # Drawn under the racks, in Full screen too: the SVG layer is the floor's first child.
    assert '<svg class="map-draw" aria-hidden="true">' in js


def test_odd_bodies_are_refused_not_a_server_error(tmp_path):
    """Quality review L1: Infinity, a number too large for a whole number and a body far too large gave a 500."""
    svc, c = _client(tmp_path)
    with c:
        login(c)
        h = {"X-CSRF-Token": csrf_of(c.get("/").text), "Content-Type": "application/json"}
        for raw in ('{"walls": [{"x1": Infinity, "y1": 1, "x2": 2, "y2": 2}]}', '{"doors": [{"x": 1e999, "y": 1}]}',
                    '{"racks": {}, "labels": [{"text": "a", "x": -Infinity}]}', "[" * 5000 + "]" * 5000, "not json"):
            r = c.post("/api/floor", content=raw, headers=h)
            assert r.status_code in (400, 413), (raw[:40], r.status_code)
        big = json.dumps({"labels": [{"text": "x" * 40, "x": 1, "y": 1}] * 10000})
        assert c.post("/api/floor", content=big, headers=h).status_code == 413
        assert c.get("/api/floor").json()["walls"] == []  # nothing was stored


def test_the_editor_tells_about_the_limits_and_works_on_a_phone():
    """Quality review M1 and L2: the bar removes and turns the chosen shape (the × on the map is too small on a
    phone), the handles keep their size on the screen, and the limits are the server's and are told."""
    js = (ROOT / "app/web/static/js/wall.js").read_text()
    css = (ROOT / "app/web/static/css/app.css").read_text()
    app = (ROOT / "app/web/app.py").read_text()
    assert 'data-map="delsel"' in js and 'data-map="rotsel"' in js
    assert 'SHAPE_MAX = { walls: 300, areas: 50, doors: 100 }' in js
    assert 'items("walls", 300)' in app and 'items("areas", 50)' in app and 'items("doors", 100)' in app
    assert 't("wall.map_limit"' in js
    assert 'setProperty("--inv"' in js and "r: calc(16px * var(--inv, 1))" in css


def test_the_racks_turn_button_can_be_hit_on_a_phone():
    """Quality review 2026-12-10: ↻ was drawn at the map's scale (about 11 px on a phone), and its 44 px in the early
    touch block lost to the plain rule after it. Now it keeps its size on the screen (--inv) and is 44 px to a finger,
    in a rule that comes after the plain one."""
    import re as _re
    css = (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "css" / "app.css").read_text(encoding="utf-8")
    plain = css.index(".map-rot { position: absolute;")
    keep = css.index(".floor .map-rot { width: calc(24px * var(--inv, 1));")
    touch = css.index(".floor .map-rot { width: calc(44px * var(--inv, 1));")
    assert plain < keep < touch
    assert "@media (pointer: coarse)" in css[keep:touch]
    assert not _re.search(r"\n\s+\.map-rot \{ width: 44px", css)  # the old phone size that never took effect
    # The × on a text label too (quality review 2026-12-10)
    lbl_plain = css.index(".map-lbl button { margin-left: 6px;")
    lbl_keep = css.index(".floor .map-lbl button { min-width: calc(24px * var(--inv, 1));")
    lbl_touch = css.index(".floor .map-lbl button { min-width: calc(44px * var(--inv, 1));")
    assert lbl_plain < lbl_keep < lbl_touch and "@media (pointer: coarse)" in css[lbl_keep:lbl_touch]
    assert ".map-lbl button { min-width: 44px" not in css
