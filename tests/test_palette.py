"""Own colours, the Custom theme (operator 2026-12-11): every colour worked out from a few chosen ones stays readable
(WCAG 2 AA, and APCA on a dark base), state colours that look alike are pointed out, the farm's standard is an
administrator's, and the colours reach the page without an inline style."""
from __future__ import annotations

import json
import random
import re

import pytest
from fastapi.testclient import TestClient

from app.adapters.registry import AdapterFactory
from app.domain import palette as pal
from app.domain.manager import StatusManager
from app.web.app import create_app
from tests.conftest import VIEWER_PW, Services, csrf_of, login

TEXT_ON = {  # text variable -> the surfaces it stands on (app.css)
    "--ink": ("--panel", "--tile-bg", "--bg"),
    "--muted": ("--panel", "--tile-bg", "--bg", *(f"--{s}-bg" for s in pal.STATES)),
    "--rack-ink": ("--rack-bg",),
    "--accent": ("--panel", "--tile-bg"),
    **{f"--{s}": ("--tile-bg", f"--{s}-bg", "--panel") for s in pal.STATES},
}


def _more(p):
    """A screen that asks for more contrast: muted text 7:1 on its surfaces and field edges 4.5:1."""
    v = p["more"]
    bad = [(bg, round(pal.contrast(v["--muted"], v[bg]), 2)) for bg in ("--panel", "--tile-bg", "--bg")
           if pal.contrast(v["--muted"], v[bg]) < pal.TV_MIN - 0.01]
    if pal.contrast(v["--field-line"], v["--panel"]) < pal.TEXT_MIN - 0.01:
        bad.append(("--field-line", "--panel"))
    return bad


def _readable(p, text_min=pal.TEXT_MIN, vars_key="vars"):
    v = p[vars_key]
    bad = []
    for fg, bgs in TEXT_ON.items():
        for bg in bgs:
            if pal.contrast(v[fg], v[bg]) < text_min - 0.01:
                bad.append((fg, bg, round(pal.contrast(v[fg], v[bg]), 2)))
    if pal.contrast(v["--field-line"], v["--panel"]) < (pal.EDGE_MIN if vars_key == "vars" else pal.TEXT_MIN) - 0.01:
        bad.append(("--field-line", "--panel"))
    if pal.contrast(v["--accent-ink"], v["--accent"]) < pal.TEXT_MIN:
        bad.append(("--accent-ink", "--accent"))
    for bg in ("--tile-bg", "--rack-bg"):
        if pal.contrast(v["--muted-wall"], v[bg]) < pal.TV_MIN - 0.01:
            bad.append(("--muted-wall", bg))
    return bad


@pytest.mark.parametrize("name", sorted(pal.PRESETS))
def test_every_ready_palette_is_readable_needs_no_moving_and_has_no_look_alikes(name):
    p = pal.derive(pal.PRESETS[name])
    assert _readable(p) == []
    assert _more(p) == []  # a screen that asks for more contrast
    assert p["notes"] == [] and p["warnings"] == []
    assert set(p["vars"]) == pal.VAR_NAMES


def test_slate_and_night_are_the_apps_own_light_and_dark():
    assert pal.derive(pal.PRESETS["slate"])["base"] == "light"
    assert pal.derive(pal.PRESETS["night"])["base"] == "dark"
    light = pal.derive(pal.PRESETS["slate"])["vars"]
    assert {s: light[f"--{s}"] for s in pal.STATES} == pal.LIGHT_STATES  # the light state colours unchanged


def test_any_choice_ends_readable_with_the_moved_colours_named():
    rnd = random.Random(20261211)
    hexc = lambda: "#%06x" % rnd.randrange(0x1000000)  # noqa: E731
    for _ in range(40):
        choice = {k: hexc() for k in pal.CHOICES}
        p = pal.derive(choice)
        assert _readable(p) == [] and _more(p) == [], choice
        for k in p["notes"]:
            assert k in choice


def test_a_dark_base_also_meets_apca_for_text():
    p = pal.derive({"bg": "#000000", "panel": "#101010", "tile": "#181818", "accent": "#2040a0"})
    assert p["base"] == "dark" and "accent" in p["notes"]
    assert pal.apca(p["vars"]["--accent"], "#181818") >= pal.APCA_MIN


def test_a_chosen_hue_is_kept_when_it_is_moved():
    p = pal.derive({"bg": "#ffffff", "panel": "#ffffff", "tile": "#ffffff", "accent": "#7fb0ff"})
    assert "accent" in p["notes"]
    _, c0, h0 = pal.oklch("#7fb0ff")
    _, c1, h1 = pal.oklch(p["vars"]["--accent"])
    assert abs(h1 - h0) < 0.15  # still blue, only darker


def test_state_colours_that_look_alike_are_warned_about():
    base = {"bg": "#ffffff", "panel": "#ffffff", "tile": "#ffffff", "accent": "#225bb8"}
    assert pal.derive({**base, "pause": "#b42a22"})["warnings"] == [["pause", "error", "normal"]]
    # Green against a red of the same lightness: fine for most, alike for someone with a red or green weakness
    w = pal.derive({**base, "print": "#5a7d00", "error": "#a85a3c"})["warnings"]
    assert ["print", "error", "deutan"] in w


@pytest.mark.parametrize("bad", [{"bg": "red"}, {"bg": "#fff"}, {"bg": "#ffffff", "panel": "#ffffff", "tile": "#ffffff"},
                                 {"bg": "#ffffff", "panel": "#ffffff", "tile": "#ffffff", "accent": "#225bb8",
                                  "font": "#000000"},
                                 {"bg": "#ffffff", "panel": "#ffffff", "tile": "#ffffff", "accent": "x;}body{"}])
def test_only_colours_are_taken(bad):
    with pytest.raises(pal.PaletteError):
        pal.derive(bad)


# --- the web --------------------------------------------------------------------------------------------------------

@pytest.fixture
def farm(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    svc.auth.create_user("ola", "operator-password", "operator")
    client = TestClient(create_app(StatusManager([], AdapterFactory(svc.repo)), svc.auth, svc.repo,
                                   start_manager=False))
    return svc, client


def _post(c, url, body, token=None):
    token = token if token is not None else csrf_of(c.get("/").text)
    return c.post(url, content=json.dumps(body), headers={"Content-Type": "application/json", "X-CSRF-Token": token})


def test_derive_answers_anyone_signed_in_and_needs_the_token(farm):
    _, c = farm
    with c:
        login(c, "leser", VIEWER_PW)
        r = _post(c, "/appearance/derive", {"choice": pal.PRESETS["navy"]})
        assert r.status_code == 200 and r.json()["base"] == "dark" and r.json()["vars"]["--bg"] == "#07142b"
        assert _post(c, "/appearance/derive", {"choice": {"bg": "url(x)"}}).status_code == 400
        assert _post(c, "/appearance/derive", {"choice": pal.PRESETS["navy"]}, token="wrong").status_code == 403


def test_the_farms_colours_are_an_administrators_and_reach_every_page(farm):
    svc, c = farm
    with c:
        login(c, "ola", "operator-password")
        assert _post(c, "/settings/appearance", {"choice": pal.PRESETS["sand"]}).status_code == 403
        c.cookies.clear()
        login(c)
        assert 'data-palette=' not in c.get("/").text
        r = _post(c, "/settings/appearance", {"choice": pal.PRESETS["sand"]})
        assert r.status_code == 200 and r.json()["palette"]["base"] == "light"
        page = c.get("/settings").text
        m = re.search(r'<html[^>]* data-palette="([^"]+)"', page)
        assert m, "the farm's colours on <html>"
        data = json.loads(m.group(1).replace("&#34;", '"').replace("&quot;", '"'))
        assert data["vars"]["--bg"] == "#e8dfd0" and data["choice"]["accent"] == "#9a4b1c"
        assert 'data-pal="farm-off"' in page
        assert svc.db.one("SELECT detail FROM audit_log WHERE action = 'farm_palette'")["detail"].startswith("{")
        assert _post(c, "/settings/appearance", {"choice": {"bg": "#ffffff"}}).status_code == 400
        assert _post(c, "/settings/appearance", {"choice": None}).json() == {"ok": True, "palette": None}
        assert 'data-palette=' not in c.get("/").text


def test_the_colours_reach_the_page_without_an_inline_style(farm):
    """The page's content policy refuses style attributes and <style>: theme.js sets custom properties through the
    CSSOM, and only from a palette (a variable name, then a colour)."""
    from pathlib import Path
    js = (Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "js" / "theme.js").read_text()
    assert "if (ok(k, vars[k])) root.style.setProperty(k, vars[k]);" in js and "/^--[a-z0-9-]+$/" in js
    assert "innerHTML" not in js and "createElement" not in js and "setAttribute(\"style\"" not in js
    _, c = farm
    with c:
        login(c)
        page = c.get("/settings").text
    assert 'data-theme-choice="custom"' in page and 'id="palette"' in page
    assert " style=" not in page.split('id="palette"')[1].split("</section>")[0]


def test_the_page_sets_only_values_of_the_kind_the_server_works_out():
    """Review N1: theme.js takes from the browser's storage only a colour, a share or the tile's shadow, the values
    derive() produces, so a value changed there (url(...), a semicolon) is not set."""
    from pathlib import Path
    js = (Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "js" / "theme.js").read_text()
    src = re.search(r"var VALUE = /(.+)/;", js).group(1).replace("\\/", "/")
    value = re.compile(src)
    for name in pal.PRESETS:
        p = pal.derive(pal.PRESETS[name])
        for v in (*p["vars"].values(), *p["more"].values(), *p["extra"].values()):
            assert value.fullmatch(v), v
    for bad in ("url(https://example.org/x)", "#fff; color: red", "red", "#FFFFFF", "0 1px 2px url(x)", "expression(1)"):
        assert not value.fullmatch(bad), bad
