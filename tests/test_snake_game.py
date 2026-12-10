"""The hidden game (operator 2026-12-10): seven quick clicks on the farm name open a snake game. Its window and
script are fetched only then, so no ordinary page carries them (Kvalitet N1). What only a browser can show (the
clicks, the speed, the swipes) is in BROWSER_ONLY in tests/test_design.py."""
from __future__ import annotations

import re

from tests.conftest import login
from tests.test_web_jobs import web  # noqa: F401  (fixture)


def test_an_ordinary_page_carries_neither_the_game_nor_its_texts(web):  # noqa: F811
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        page = c.get("/").text
        assert not re.search(r'<script[^>]+snake\.js', page)
        assert "snakeTpl" not in page and "Arrow keys or WASD" not in page
        # The farm name says where the script is, with the version in its address like every other asset.
        assert re.search(r'<h1 class="brand"><a href="/" data-game="/static/js/snake\.js(\?v=\w+)?">', page)


def test_the_window_is_fetched_from_snake_without_a_sign_in(web):  # noqa: F811
    svc, factory, jobs, c, tmp = web
    with c:
        r = c.get("/snake")
        assert r.status_code == 200
        assert r.headers["cache-control"] == "no-store"  # in the language of the page that asks
        assert '<template id="snakeTpl">' in r.text
        assert ">Walls<" in r.text and ">No walls<" in r.text and "speed stays the same" in r.text
        assert "<html" not in r.text  # the window alone, put into the page that asked for it
