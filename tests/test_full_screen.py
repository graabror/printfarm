"""Status › Full screen (operator 2026-12-10, replaces the Wall display of the 1.0.16 betas): boards of boxes, stored
in the app and shared by every screen, a box editor with a live preview, and each screen's own choice of boards in
the browser (app/web/full_screen.py, app/web/static/js/fullscreen.js, docs/features/tiles-and-control.md)."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.domain.stats import _iso
from app.web import full_screen
from tests.conftest import ADMIN_PW, VIEWER_PW, features_on, login
from tests.test_web import build

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "app" / "web"
JS = WEB / "static" / "js"
WALL = (JS / "wall.js").read_text(encoding="utf-8")
FS = (JS / "fullscreen.js").read_text(encoding="utf-8")
PROJ = (JS / "projwall.js").read_text(encoding="utf-8")
THEME = (JS / "theme.js").read_text(encoding="utf-8")
SETTINGS_JS = (JS / "settings.js").read_text(encoding="utf-8")
CSS = (WEB / "static" / "css" / "app.css").read_text(encoding="utf-8")
INDEX = (WEB / "templates" / "index.html").read_text(encoding="utf-8")
ICONS = (WEB / "templates" / "_icons.html").read_text(encoding="utf-8")
EN = json.loads((WEB / "i18n" / "en.json").read_text(encoding="utf-8"))
APP = (WEB / "app.py").read_text(encoding="utf-8")
OP_PW = "operator-passord-123"


def _config(c) -> dict:
    """What Full screen reads when it is opened (quality review P1: not sent with the Status page)."""
    r = c.get("/api/fullscreen/config")
    assert r.status_code == 200
    return r.json()


def _csrf(page: str) -> str:
    return re.search(r'data-csrf="([^"]+)"', page).group(1)


def _fn(src: str, start: str, end: str) -> str:
    i = src.index(start)
    return src[i:src.index(end, i)]


def _client(clock, services):
    return TestClient(build(clock, services)[2])


def _post(c, url, body, token):
    return c.post(url, content=json.dumps(body), headers={"X-CSRF-Token": token, "Content-Type": "application/json"})


# --- the button, the dialog and the box types --------------------------------------------------------------------

def test_full_screen_is_started_from_its_button_on_status(clock, services):
    with _client(clock, services) as c:
        login(c)
        page = c.get("/").text
    assert 'id="fsBtn" aria-haspopup="dialog" aria-controls="fsDlg">' in page and ">Full screen" in page
    assert 'id="fs" role="region" aria-label="Full screen" hidden' in page
    # The dialog holds only the ticks, the speed, Edit boards and Start (operator 2026-12-10)
    i = page.index('id="fsDlg"')
    dlg = page[i:page.index("</dialog>", i)]
    for el in ('id="fsBoards"', 'id="fsEvery"', 'id="fsEdit"', 'id="fsStart"'):
        assert el in dlg, el
    assert "<select" not in dlg and 'type="radio"' not in dlg
    # The corner: dots and Exit; nothing of the Wall display or its TV link
    assert 'id="fsPos" role="img" hidden' in page and 'id="fsExit"' in page
    for gone in ('id="wallBtn"', 'id="wallDlg"', 'id="wallCopy"', "Copy link for a TV", 'id="projBand"', 'class="wallbar"',
                 'id="fsScenes"', 'id="fsCounts"'):
        assert gone not in page
    assert page.index("js/wall.js") < page.index("js/fullscreen.js")


def test_the_box_types_follow_the_features(clock, services):
    with _client(clock, services) as c:
        login(c)
        cfg = _config(c)  # a new installation: most features off
        ids = [p["id"] for p in cfg["panels"]]
        for off in ("map", "projects", "project", "stats"):
            assert off not in ids, off
        assert "camera" in ids  # the test farm has a printer with a camera; with none and no camera tiles it is not offered
        assert 'return features.on("camera_tiles") or any(camera.available(pid) for pid in manager.configs)' in APP
        for always in ("printers", "printer", "attention", "nextfree", "soon", "events", "figures", "failed", "clock", "message"):
            assert always in ids, always
        features_on(services.db, "floor_map", "stats", "camera_tiles")
        assert {"map", "stats", "camera"} <= {p["id"] for p in _config(c)["panels"]}
    # each type has a name, a line of what it shows and an icon; the palette lists only the groups offered
    p = cfg["panels"][0]
    assert p["label"] == "Printers" and p["about"] and p["icon"] == "grid" and p["group"] == "printers"
    assert [g["id"] for g in cfg["groups"]] == ["printers", "work", "figures", "other"]  # no Projects while it is off
    assert cfg["scene"] == {"default": 20, "low": 5, "high": 3600} and cfg["message_max"] == 280


def test_the_palette_is_grouped_as_the_operator_asked():
    by_group: dict = {}
    for b in full_screen.BOXES:
        by_group.setdefault(b.group, []).append(b.id)
    assert by_group == {
        "printers": ["printers", "printer", "camera"],
        "work": ["attention", "starting", "queue", "nextfree", "soon", "events"],
        "projects": ["projects", "project"],
        "figures": ["figures", "stats", "failed", "clock"],
        "other": ["map", "message"],
    }
    for b in full_screen.BOXES:
        assert EN[f"fs.box.{b.id}"] and EN[f"fs.box.{b.id}.about"], b.id
        assert f"name == '{b.icon}'" in ICONS, b.icon
        for o in b.opts:
            assert EN[f"fs.o.{o.key}"], o.key
            for v in o.values:
                assert EN[f"fs.o.{o.key}.{v}"], (o.key, v)
    for g in full_screen.OPT_GROUPS:
        assert EN[f"fs.og.{g}"]
    # Not wanted (operator 2026-12-10): low stock, power circuits, single printers as a filter
    assert not {"stock", "power", "circuits"} & set(full_screen.BY_ID)
    flt = [o.key for o in full_screen.BY_ID["printers"].opts if o.group == "filter"]
    assert flt == ["states", "attn", "models", "materials", "nozzles", "project"]


def test_box_types_are_an_extension_point():
    assert [b.id for b in full_screen.box_types(lambda name: True, True)] == [b.id for b in full_screen.BOXES]
    no_jobs = [b.id for b in full_screen.box_types(lambda name: True, False)]
    assert "starting" not in no_jobs and "queue" not in no_jobs and "projects" not in no_jobs
    extra = full_screen.BoxType("demo", "other", "tv", feature="demo")
    full_screen.BOXES.append(extra)
    try:
        assert "demo" in [b.id for b in full_screen.box_types(lambda name: True, True)]

        def unknown(name):  # a feature this installation does not know counts as off
            raise KeyError(name)
        assert "demo" not in [b.id for b in full_screen.box_types(unknown, True)]
    finally:
        full_screen.BOXES.remove(extra)
    # the page side: a registry another script adds to, looked up as an own property when a board starts
    assert "var PANELS = window.pfFsPanels = window.pfFsPanels || {};" in FS
    assert "if (OFFERED.indexOf(box.type) < 0 || !has(PANELS, box.type)) return null;" in FS
    assert "pfFsPanels.projects = {" in PROJ and "pfFsPanels.project = {" in PROJ


# --- the controls of the box editor follow the kind of choice ----------------------------------------------------

def test_every_option_has_the_control_its_kind_asks_for():
    for b in full_screen.BOXES:
        for o in b.opts:
            assert o.kind in ("seg", "pick", "toggle", "chips", "number", "text"), (b.id, o.key)
            if o.kind == "seg":
                assert 2 <= len(o.values) <= 4, (b.id, o.key)  # one of few: segmented buttons
            if o.kind in ("pick", "chips"):
                assert o.source, (b.id, o.key)
    control = _fn(FS, "  function control(o, b) {", "  function drawOpts() {")
    assert 'type="radio"' in control and 'role="switch"' in control and "<select" in control and 'type="number"' in control
    assert "if (items.length <= 12)" in FS and 'class="fs-chipq"' in FS  # more than about 12: a searchable list
    assert '.fs-chip:has(input:checked) span::before { content: "✓ "; }' in CSS
    # the folds: Which printers and View open, What the tile shows and Filter closed
    assert full_screen.OPEN_GROUPS == ("general", "which", "view")
    assert [o.group for o in full_screen.BY_ID["printers"].opts if o.key.startswith("f_")] == ["shows"] * 8
    assert "function filterOpts()" in FS and 'id="bxSearch"' in INDEX


def test_every_box_has_working_defaults():
    for b in full_screen.BOXES:
        box = full_screen.clean_box({"type": b.id})
        assert box["w"] == b.w and box["h"] == b.h
        for o in b.opts:
            assert box[o.key] == o.default, (b.id, o.key)
    p = full_screen.clean_box({"type": "printers"})
    assert not any(p["f_" + f] for f in full_screen.TILE_FIELDS)  # the eight tile fields are off
    one = full_screen.clean_box({"type": "printer"})
    assert one["f_temps"] and one["f_picture"] and not one["f_wifi"]


# --- cleaning ----------------------------------------------------------------------------------------------------

def test_boards_are_cleaned_value_by_value():
    raw = [{"id": "a1", "name": "  Hall   one ", "boxes": [
        {"type": "printers", "w": 9, "h": "huge", "scope": "planet", "size": "M", "states": ["print", 3, "print", ""],
         "every": 99999, "f_temps": "yes", "f_wifi": True, "evil": "<script>"},
        {"type": "nope"},
        {"type": "message", "msg": "../x"},
        {"type": "stats", "period": "year"},
    ]}]
    [b] = full_screen.clean_boards(raw)
    assert b["name"] == "Hall one"
    p, m, s = b["boxes"]
    assert (p["w"], p["h"], p["scope"], p["size"], p["states"], p["every"]) == (4, "high", "farm", "M", ["print"], 600)
    assert p["f_temps"] is False and p["f_wifi"] is True and "evil" not in p
    assert m["msg"] == "" and s["period"] == "today"
    for bad in (None, [], [{"id": "A!", "name": "x"}], [{"id": "a", "name": " "}], [{"id": "a", "name": "x"}] * 2,
                [{"id": f"b{i}", "name": "x"} for i in range(21)]):
        with pytest.raises(ValueError):
            full_screen.clean_boards(bad)
    many = full_screen.clean_boards([{"id": "a", "name": "x", "boxes": [{"type": "clock"}] * 40}])
    assert len(many[0]["boxes"]) == full_screen.MAX_BOXES


def test_the_default_board_is_named_through_the_texts():
    [b] = full_screen.default_boards()
    assert b["name"] == "fs.board.default" and EN["fs.board.default"] == "Whole farm"
    assert [x["type"] for x in b["boxes"]] == ["figures", "clock", "printers"]
    assert 'b.name === "fs.board.default" ? (CONF.default_name || b.name)' in FS


def test_a_message_is_plain_short_text():
    assert full_screen.clean_message("  Lunch\x00 at\x1b 11:30\n ") == "Lunch at 11:30"
    assert len(full_screen.clean_message("x" * 1000)) == full_screen.MESSAGE_MAX
    assert full_screen.clean_message("<b>hi</b>") == "<b>hi</b>"  # kept as written; the page escapes it
    assert "esc(text)" in _fn(FS, "  var messagePanel = simple(", "  // Clock:")


# --- who may change what -----------------------------------------------------------------------------------------

def test_a_viewer_sees_the_boards_but_cannot_change_them(clock, services):
    with _client(clock, services) as c:
        login(c, "leser", VIEWER_PW)
        page = c.get("/").text
        cfg = _config(c)
        assert cfg["can_edit"] is False and cfg["boards"]
        assert 'id="fsEdit"' not in page and 'id="fsEd"' not in page and 'id="fsBox"' not in page
        assert c.get("/api/fullscreen/boards").json()["can_edit"] is False
        r = _post(c, "/api/fullscreen/boards", {"boards": [{"id": "x", "name": "Mine", "boxes": []}]}, _csrf(page))
        assert r.status_code == 403
        assert _post(c, "/api/fullscreen/message", {"id": "m1", "text": "hi"}, _csrf(page)).status_code == 403
    assert full_screen.load_boards(services.db) == full_screen.default_boards()


def test_an_operator_changes_the_boards_but_not_a_message(clock, services):
    services.auth.create_user("op", OP_PW, "operator")
    boards = [{"id": "farm", "name": "Hall", "boxes": [{"type": "message", "msg": "m1"}, {"type": "clock"}]}]
    with _client(clock, services) as c:
        login(c, "op", OP_PW)
        page = c.get("/").text
        cfg = _config(c)
        assert cfg["can_edit"] is True and cfg["can_message"] is False and 'id="fsEdit"' in page
        assert _post(c, "/api/fullscreen/boards", {"boards": boards}, "wrong").status_code == 403  # CSRF
        r = _post(c, "/api/fullscreen/boards", {"boards": boards}, _csrf(page))
        assert r.status_code == 200 and r.json()["ok"]
        assert full_screen.load_boards(services.db)[0]["name"] == "Hall"
        assert _post(c, "/api/fullscreen/boards", {"boards": "nope"}, _csrf(page)).status_code == 400
        assert _post(c, "/api/fullscreen/message", {"id": "m1", "text": "hi"}, _csrf(page)).status_code == 403
    row = services.db.one("SELECT actor FROM audit_log WHERE action = 'fs_boards_saved'")
    assert row and row["actor"] == "op"


def test_an_administrator_writes_a_message_and_it_is_logged(clock, services):
    boards = [{"id": "farm", "name": "Hall", "boxes": [{"type": "message", "msg": "m1"}]}]
    with _client(clock, services) as c:
        login(c)
        page = c.get("/").text
        tok = _csrf(page)
        assert _config(c)["can_message"] is True
        assert _post(c, "/api/fullscreen/boards", {"boards": boards}, tok).status_code == 200
        assert _post(c, "/api/fullscreen/message", {"id": "zz", "text": "hi"}, tok).status_code == 404  # no such box
        assert _post(c, "/api/fullscreen/message", {"id": "m1", "text": "hi"}, "bad").status_code == 403
        r = _post(c, "/api/fullscreen/message", {"id": "m1", "text": "<img src=x onerror=alert(1)>" + "y" * 400}, tok)
        assert r.status_code == 200 and len(r.json()["text"]) == 280
        assert c.get("/api/fullscreen/data?parts=messages").json()["messages"]["m1"].startswith("<img")
        # an operator removing the box does not delete the text: a new Message box takes it again (quality review N2)
        _post(c, "/api/fullscreen/boards", {"boards": [{"id": "farm", "name": "Hall", "boxes": []}]}, tok)
        assert full_screen.load_messages(services.db)["m1"].startswith("<img")
        assert _config(c)["spare_msgs"] == ["m1"]
        _post(c, "/api/fullscreen/boards", {"boards": boards}, tok)
        assert c.get("/api/fullscreen/data?parts=messages").json()["messages"]["m1"].startswith("<img")
        # only an administrator clears it
        _post(c, "/api/fullscreen/message", {"id": "m1", "text": ""}, tok)
        _post(c, "/api/fullscreen/boards", {"boards": [{"id": "farm", "name": "Hall", "boxes": []}]}, tok)
        assert full_screen.load_messages(services.db) == {} and _config(c)["spare_msgs"] == []
    row = services.db.one("SELECT target, detail FROM audit_log WHERE action = 'fs_message_saved'")
    assert row["target"] == "m1" and "→" in row["detail"]


# --- what a board reads from the server --------------------------------------------------------------------------

def test_the_board_data_is_one_request_for_all_its_boxes(clock, services):
    db = services.db
    now = time.time()
    for i, (ended, outcome) in enumerate([(now - 5, "FINISHED"), (now - 6, "FINISHED"), (now - 7, "FAILED"),
                                          (now - 3 * 86400, "FINISHED")]):
        db.execute("INSERT INTO prints (printer_id, printer_name, model, job_name, started_at, ended_at, outcome, "
                   "error_codes, source) VALUES (?,?,?,?,?,?,?,?,?)",
                   (f"p{i}", f"P{i}", "P1S", "job", _iso(ended - 3600), _iso(ended), outcome, "[]", "live"))
    with _client(clock, services) as c:
        assert c.get("/api/fullscreen/data?parts=today", follow_redirects=False).status_code in (303, 401)
        login(c, "leser", VIEWER_PW)
        r = c.get("/api/fullscreen/data?parts=today,stats,failed,events,nonsense&periods=today,week,year")
        d = r.json()
        assert r.headers["cache-control"] == "no-store"
        assert d["today"] is None and "stats" not in d and "nonsense" not in d  # Statistics off: no figures
        assert d["failed"]["n"] == 1 and d["failed"]["list"][0]["name"] == "P2"
        assert [e["outcome"] for e in d["events"]][:3] == ["FINISHED", "FINISHED", "FAILED"]
        features_on(db, "stats")
        d = c.get("/api/fullscreen/data?parts=today,stats&periods=today,week,year").json()
        assert d["today"] == 2 and set(d["stats"]) == {"today", "week"}
        assert d["stats"]["today"]["finished"] == 2 and d["stats"]["today"]["failed"] == 1
        assert d["stats"]["today"]["hours"] == pytest.approx(3, abs=0.01)
    assert "/api/fullscreen/today" not in APP


def test_boxes_share_the_streams_and_poll_nothing_per_printer():
    feed = _fn(FS, "  function makeFeed(boxes, give) {", "  // Mounts the boxes")
    assert feed.count("setInterval(") == 1 and "30000" in feed and "/api/fullscreen/data?parts=" in feed
    assert "if (!keys.length) return { stop: function () {} };" in feed  # a board that needs nothing asks for nothing
    # the config when opened, the feed, saving (post), the projects list and a message's text in the editor
    assert FS.count("fetch(") == 5
    assert "S.enter(changed);" in FS and "S.leave();" in FS
    # camera images: one timer per box, a few at a time, never while the page is hidden
    cams = _fn(FS, "  function camRefresher(root) {", "  // --- box: Printers")
    assert 'slice.call(root.querySelectorAll("[data-cam]"), 0, 12)' in cams and "document.hidden" in cams
    cam = _fn(FS, "  function cameraPanel(o) {", "  var PANELS")
    assert ".slice(0, 9)" in cam and "document.hidden" in cam and '"/api/printers/" + encodeURIComponent(' in cam


# --- each screen keeps its own choice ----------------------------------------------------------------------------

def test_the_choice_of_boards_is_kept_per_screen():
    assert 'function savePrefs(p) { store.set("pf-fs", JSON.stringify(p)); }' in FS
    assert "if (!p || p.v !== 2) p = {};" in FS
    assert '["pf-wall", "pf-wall-every", "pf-wall-choice", "pf-wall-zoom", "pf-wall-racks"].forEach(store.del);' in FS
    assert "if (shows.length > 1) boardTimer = setTimeout(" in FS  # one board is a still picture
    for ev in ("dragstart", "dragover", "drop", "dragend"):
        assert f'$list.addEventListener("{ev}"' in FS
    assert 'say(t("fs.d.moved_board", { n: to + 1 }));' in FS
    assert 'id="fsSaid" role="status" aria-live="polite"' in INDEX


def test_the_editor_uses_the_apps_dialogs():
    assert "prompt(" not in FS and "window.confirm" not in FS
    assert 'id="fsAsk"' in INDEX and "window.pfConfirm({" in FS and "danger: true" in FS
    # double-click or Edit… opens the box editor; the side panel holds only width, height, Edit… and Remove
    assert '$grid.addEventListener("dblclick"' in FS
    side = _fn(FS, "  function drawSide() {", "  function drawAll(")
    assert side.count("seg(") == 2 and 'id="edEdit"' in side and 'id="edRemove"' in side and "<select" not in side
    # Done keeps the box, Cancel and Esc drop the draft
    assert '$box.addEventListener("cancel", function (e) { e.preventDefault(); closeBox(); });' in FS
    assert "board().boxes[editing] = cleanBox(draft);" in FS


# --- nothing leaks across boards ---------------------------------------------------------------------------------

def test_every_timer_and_listener_is_stopped():
    start, stop = _fn(FS, "  function start() {", "  function stop() {"), _fn(FS, "  function stop() {", "  document.getElementById(\"fsExit\")")
    added = re.findall(r'(?:window|document|\$fs)\.addEventListener\("([a-z]+)", (\w+)\)', start)
    assert len(added) == 4
    for name, fn in added:
        assert f'removeEventListener("{name}", {fn})' in stop, name
    for timer in ("boardTimer", "resizeTimer", "quiet"):
        assert re.search(rf"clear(Timeout|Interval)\({timer}\)", stop), timer
    assert "if (cur) cur.stop();" in stop and "S.leave();" in stop
    assert "if (cur) cur.stop();" in _fn(FS, "  function showBoard(i) {", "  function changed(")
    # each box stops what it started
    simple = _fn(FS, "  function simple(draw, keys, every) {", "  // --- the extra fields")
    assert "unmount: function () { clearInterval(timer); timer = null; if (later) later.stop();" in simple
    assert "clearInterval(timer); timer = null; if (cams) cams.stop(); if (later) later.stop();" in FS
    assert "unmount: function () { clearTimeout(timer); timer = null;" in _fn(FS, "  function clockPanel() {", "  // Camera:")
    assert "unmount: function () { clearInterval(timer); timer = null;" in _fn(FS, "  function cameraPanel(o) {", "  var PANELS")
    assert "feed.stop();" in _fn(FS, "  function mountBoxes(", "  // --- running Full screen")


def test_the_corner_fades_and_takes_no_room():
    assert ".fs-corner { position: absolute;" in CSS and ".fs-corner.dim { opacity: 0; }" in CSS
    assert ".fs-corner.dim:focus-within { opacity: 1; }" in CSS  # a keyboard user still finds Exit
    assert 'quiet = setTimeout(function () { $corner.classList.add("dim"); }, 3000);' in FS


def test_status_draws_nothing_while_full_screen_is_on():
    assert "if (fsOn) { fsTell(null, null); return; }" in WALL
    enter = _fn(WALL, "    enter: function (listen) {", "    leave: function")
    assert '$racks.innerHTML = "";' in enter and "seer.disconnect()" in enter
    assert "body[data-fs] > .top, body[data-fs] > main, body[data-fs] > .skip-link" in CSS
    assert 'if (yes) n.setAttribute("inert", ""); else n.removeAttribute("inert");' in FS


def test_a_board_is_a_grid_that_packs_itself_and_stacks_on_a_phone():
    assert ".fs-stage { flex: 1 1 auto; min-height: 0; display: grid; grid-template-columns: repeat(12, minmax(0, 1fr));" in CSS
    assert "grid-auto-rows: minmax(0, 1fr); gap: 12px; }" in CSS  # the 12 px gutter
    assert ".fs-stage > [data-bw], .fs-ed-grid > [data-bw] { grid-column: var(--gc, span 12); grid-row: var(--gr, span 1); }" in CSS
    phone = CSS[CSS.index("@media (max-width: 767px) {\n  .fs-stage"):]
    assert "grid-template-columns: minmax(0, 1fr);" in phone[:300]


def test_there_is_no_link_for_a_tv_and_no_next_through_the_login(tmp_path):
    from app.adapters.registry import AdapterFactory
    from app.domain.manager import StatusManager
    from app.web.app import create_app
    from tests.conftest import Services
    assert "def safe_next" not in APP and "WALL_LINK_KEYS" not in APP
    for gone in ("fillWallRacks", "setWall", "wallMode", "WALL_MODES", "bandOn", "fitToScreen", "wallZoom"):
        assert gone not in WALL, gone
    assert "?wall=" not in WALL + FS + THEME and "kiosk" not in WALL + FS + CSS and "data-wall" not in THEME + CSS
    svc = Services(str(tmp_path / "db.sqlite3"))
    with TestClient(create_app(StatusManager([], AdapterFactory(svc.repo)), svc.auth, svc.repo, start_manager=False)) as c:
        assert c.get("/?wall=fit&every=20", follow_redirects=False).headers["location"] == "/login"
        page = c.get("/login?next=%2F%3Fwall%3Dfit").text
        assert 'name="next"' not in page
        token = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        r = c.post("/login", data={"username": "admin", "password": ADMIN_PW, "csrf": token, "next": "/?wall=fit"},
                   follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/"


def test_full_screen_is_not_a_setting_of_the_device(clock, services):
    with _client(clock, services) as c:
        login(c)
        page = c.get("/settings").text
    assert 'name="wall"' not in page and 'data-dev="zoom"' not in page
    assert "pf-wall" not in SETTINGS_JS and "wall" not in THEME


def test_the_texts_say_full_screen_and_the_clock_has_24_hours():
    assert EN["fs.title"] == "Full screen" and EN["fs.exit"] == "Exit full screen"
    assert not [k for k in EN if k.startswith(("fs.panel.", "wall.d.", "wall.mode_"))]
    assert 'pad2(d.getHours()) + ":" + pad2(d.getMinutes())' in _fn(FS, "  function clockPanel() {", "  // Camera:")


# --- the main thread's design check of 27e9467 (2026-12-10) -------------------------------------------------------

def test_a_double_click_opens_the_box_editor():
    """Selecting changes only the marks, so both clicks reach the same element; the second opens the editor."""
    select = _fn(FS, "  function select(i, focus) {", "  function addBox(")
    assert "drawGrid(focus)" in select and 'n.setAttribute("aria-selected", String(k === i))' in select
    click = _fn(FS, '  $grid.addEventListener("click"', '  $grid.addEventListener("dblclick"')
    assert "if (e.detail >= 2 && editable(board().boxes[sel])) openBox(sel);" in click
    assert "if (!editable(b) || $box.open) return;" in FS  # a click and a dblclick never open it twice


def test_a_small_box_in_the_editor_keeps_its_name_on_one_line():
    assert '.fs-ed-grid > [data-bh="low"] { flex-wrap: nowrap; padding-block: 2px; }' in CSS
    assert '.fs-ed-grid > [data-bh="low"] > .small { display: none; }' in CSS
    assert ".fs-ed-box svg { flex: none; }" in CSS and "title=\"' + esc(label(b.type)" in FS


def test_a_list_line_in_a_narrow_box_keeps_what_happened():
    assert 'l.classList.toggle("two", el.clientWidth < 520)' in FS
    assert ".fs-list.two .fs-sjob { grid-column: 2 / -1; grid-row: 2; white-space: normal;" in CSS
    assert "fitText(el, 30, 14);" in _fn(FS, "  var eventsPanel = simple(", "  // Message:")


def test_the_camera_box_shows_only_as_many_as_are_readable():
    cam = _fn(FS, "  function cameraPanel(o) {", "  var PANELS")
    assert "var CAM_W = 240, CAM_H = 150, CAM_GAP = 6;" in FS
    assert "ps = ps.slice(0, maxCols * maxRows);" in cam and "resize: function () { draw(); }," in cam
    assert EN["fs.o.cams"] == "Printers (up to 9, as many as fit)"


def test_a_box_under_the_corner_gets_room_for_it():
    room = _fn(FS, "  function roomForCorner(host) {", "  // What a board's boxes read")
    assert 'b.style.paddingTop = Math.ceil(r.bottom - q.top + 4) + "px";' in room
    assert "if (wrap) { layBoard(host); roomForCorner(host); }" in FS and "roomForCorner($stage); if (cur) cur.resize();" in FS
    # the box draws into an inner element, so the room is not counted as its own height
    assert '<div class="fs-in"></div></section>' in FS and 'host.querySelectorAll(".fs-in")' in FS
    assert ".fs-in { flex: 1 1 auto; min-width: 0; min-height: 0; overflow: hidden;" in CSS


# --- security review 2026-12-10, M1: the stored boards have a hard size ----------------------------------------------

def test_foreign_chip_values_are_dropped():
    box = full_screen.clean_box({"type": "printers",
                                 "states": ["print", "melting", "off", "x" * 1000],
                                 "models": ["P1S", "<script>", "C" * 41, "", "\x00bad", "CORE One L"],
                                 "racks": ["sim:A", "rack 7 (offline)"] + [f"r{i}" for i in range(300)],
                                 "project": "'; drop"})
    assert box["states"] == ["print", "off"]  # a fixed set: only its own values
    assert box["models"] == ["P1S", "CORE One L"]  # anything else: a short token
    assert box["racks"][:2] == ["sim:A", "rack 7 (offline)"] and len(box["racks"]) == full_screen.LIST_MAX == 100
    assert box["project"] == ""
    # the page cleans by the same rule
    assert "var TOKEN_RE = /^[^\\x00-\\x1f\\x7f<>\"'`]{1,40}$/" in FS and "LIST_MAX = 100" in FS


def _huge_boards():
    big = {"type": "printers", **{k: [f"{k[:2]}{i:037d}" for i in range(100)] for k in ("models", "materials", "nozzles", "racks")}}
    return [{"id": f"b{i}", "name": "Big", "boxes": [big] * 24} for i in range(20)]


def test_an_over_cap_save_gets_413_and_the_boards_stay(clock, services):
    services.auth.create_user("op", OP_PW, "operator")
    with pytest.raises(full_screen.TooBig):
        full_screen.clean_boards(_huge_boards())
    with _client(clock, services) as c:
        login(c, "op", OP_PW)
        page = c.get("/").text
        tok = _csrf(page)
        ok = [{"id": "farm", "name": "Hall", "boxes": [{"type": "printers", "racks": ["sim:A"], "scope": "racks"}]}]
        assert _post(c, "/api/fullscreen/boards", {"boards": ok}, tok).status_code == 200  # a normal board saves
        body = {"boards": _huge_boards()[:1]}  # under the body limit, over the stored cap once cleaned
        assert len(json.dumps(body)) < full_screen.BODY_MAX
        r = _post(c, "/api/fullscreen/boards", body, tok)
        assert r.status_code == 413 and r.json()["error"] == "too_large" and "too large" in r.json()["message"]
        assert full_screen.load_boards(services.db)[0]["name"] == "Hall"
        assert len(c.get("/").text) < 200_000


def test_an_over_size_body_is_refused_before_it_is_parsed(clock, services, monkeypatch):
    seen = []
    real = json.loads

    def spy(s, *a, **k):
        if isinstance(s, (bytes, bytearray)) and len(s) > full_screen.BODY_MAX:
            seen.append(len(s))
        return real(s, *a, **k)
    monkeypatch.setattr("app.web.app.json.loads", spy)
    with _client(clock, services) as c:
        login(c)
        tok = _csrf(c.get("/").text)
        blob = '{"boards": [' + ",".join(['{"id":"a","name":"' + "x" * 1000 + '"}'] * 1100) + "]}"
        r = c.post("/api/fullscreen/boards", content=blob, headers={"X-CSRF-Token": tok, "Content-Type": "application/json"})
        assert r.status_code == 413 and seen == []
        r = c.post("/api/fullscreen/message", content='{"id":"m","text":"' + "y" * 20000 + '"}',
                   headers={"X-CSRF-Token": tok, "Content-Type": "application/json"})
        assert r.status_code == 413
    assert "async for chunk in request.stream():" in APP and "await request.json()" not in _fn(APP, "async def fullscreen_boards_save", "@app.post(\"/api/fullscreen/message\")")


def test_a_stored_value_far_over_the_cap_is_not_read(services):
    services.db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?)",
                        (full_screen.BOARDS_KEY, json.dumps(_huge_boards()), "2026-12-10T00:00:00Z", "x"))
    assert full_screen.load_boards(services.db) == full_screen.default_boards()
    assert EN["fs.ed.too_large"].startswith("Not saved: the boards are too large")
    assert 'd.error === "too_large" ? "fs.ed.too_large"' in FS


# --- quality review 2026-12-10: L1, N1, N2, P1 ----------------------------------------------------------------------

def test_the_projects_boxes_read_with_the_boards_one_request():
    for box in ("projects", "project"):
        assert "projects" in next(b for b in full_screen.BOXES if b.id == box).needs
    assert "projects" in full_screen.PARTS
    pw = (JS / "projwall.js").read_text(encoding="utf-8")
    assert "fetch(" not in pw and "if (!o.only) timer = setInterval(step," in pw


def test_exit_before_the_browser_answers_leaves_its_full_screen(clock, services):
    start = _fn(FS, "  function start(", "  function stop()")
    assert "if (on) weFull = true;" in start
    assert "else if (document.fullscreenElement && document.exitFullscreen) document.exitFullscreen()" in start


def test_a_kept_message_is_bounded_and_taken_by_a_new_box():
    boards = [{"id": "a", "name": "A", "boxes": [{"type": "message", "msg": "on"}]}]
    msgs = {f"m{i}": "x" for i in range(15)} | {"on": "shown", "blank": ""}
    kept = full_screen.kept_messages(msgs, boards)
    assert "on" in kept and "blank" not in kept and len(kept) == 1 + full_screen.SPARE_MESSAGES and "m14" in kept
    assert full_screen.spare_messages(kept, boards)[0] == "m14"
    new = _fn(FS, "  function newBox(type) {", "  // The default board's name")
    assert "b.msg = spare.length ? spare[0] : rid();" in new
    assert 'if (p.type === "message" && p.msg) CONF.spare_msgs = [p.msg]' in FS


def test_the_status_page_does_not_carry_the_boards(clock, services):
    services.auth.create_user("op", OP_PW, "operator")
    with _client(clock, services) as c:
        login(c, "op", OP_PW)
        page = c.get("/").text
        assert 'id="fsConfig"' not in page and 'id="fsIcons"' not in page and 'id="fsBtn"' in page
        conf = _config(c)
        assert conf["boards"] and conf["panels"] and '<span data-icon="' in conf["icons"]
        assert c.get("/api/fullscreen/config").headers["cache-control"] == "no-store"
    assert '$btn.addEventListener("click", function () { withConf(openDialog); });' in FS
    assert "start: function () { return withConf(start); }" in FS and "confHooks.push(drawPalette);" in FS


def test_a_deeply_nested_body_is_refused_not_a_500(clock, services):
    """Security re-check of a14a520, NIT: [[[[…]]]] under 1 MB made json.loads raise RecursionError."""
    deep = "[" * 200_000 + "]" * 200_000
    with _client(clock, services) as c:
        login(c)
        tok = _csrf(c.get("/").text)
        for url in ("/api/fullscreen/boards", "/api/fullscreen/message"):
            body = deep if url.endswith("boards") else "[" * 8000 + "]" * 8000
            r = c.post(url, content=body, headers={"X-CSRF-Token": tok, "Content-Type": "application/json"})
            assert r.status_code == 400, url


def test_a_refused_full_screen_is_said_on_the_board(clock, services):
    """Feedback farm-48: "Full screen tiles doesn't actually go to full screen". When the browser refuses its own full
    screen, the board still fills the window, and a note says how to get the whole screen instead of nothing."""
    with _client(clock, services) as c:
        login(c)
        page = c.get("/").text
    i = page.index('id="fs" role="region"')
    fs = page[i:page.index('id="fsStage"', i)]
    # Rendered but empty: the text is put in on a refusal, so screen readers announce it (quality review L1)
    assert re.search(r'<p class="fs-note" id="fsNote" role="status" data-text="[^"]*F11[^"]*"></p>', fs)
    assert ".fs-note:empty { display: none; }" in (WEB / "static" / "css" / "app.css").read_text(encoding="utf-8")
    # The refusal shows the note (only while the board is on); leaving the board hides it again.
    refused = FS[FS.index("document.documentElement.requestFullscreen().then("):FS.index("baseSize();\n    showBoard(0);")]
    assert "$note.textContent = $note.dataset.text" in refused and "if (!on) return;" in refused
    stop = FS[FS.index("  function stop() {"):FS.index("document.getElementById(\"fsExit\").addEventListener")]
    assert '$note.textContent = ""' in stop and "clearTimeout(noteTimer)" in stop
