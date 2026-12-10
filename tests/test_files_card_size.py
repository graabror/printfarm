"""B6 (operator 2026-12-10): the cards in the Files grid come in S, M and L, as the tiles on Status. M is the card
as before, S keeps every line in a smaller card, L has larger pictures. The choice is remembered on the device."""
from __future__ import annotations

import re
from pathlib import Path

from tests.conftest import login
from tests.fakes import files
from tests.test_web_jobs import web  # noqa: F401  (fixture)

WEB = Path(__file__).resolve().parents[1] / "app" / "web"


def test_the_grid_offers_s_m_l_and_the_list_does_not(web):  # noqa: F811
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        jobs.archive.add(files.bgcode(tmp / "y.bgcode"), "brikke.bgcode", "ola")
        grid = c.get("/files?view=grid").text
        assert re.search(r'class="seg file-sizes" role="group" aria-label="Card size" hidden', grid)
        assert all(f'data-fsize="{z}"' in grid for z in "SML")
        assert '<div class="file-grid" data-size="M">' in grid  # without the script: the card as before
        lst = c.get("/files?view=list").text
        assert "file-sizes" not in lst


def test_the_size_is_remembered_and_s_keeps_every_line():
    js = (WEB / "static" / "js" / "files.js").read_text(encoding="utf-8")
    assert '"pf.files.size"' in js and "localStorage.setItem(SIZE" in js and "sizes.hidden = false" in js
    css = (WEB / "static" / "css" / "app.css").read_text(encoding="utf-8")
    assert '.file-grid[data-size="S"] { grid-template-columns: repeat(auto-fill, minmax(140px, 1fr))' in css
    assert '.file-grid[data-size="L"] { grid-template-columns: repeat(auto-fill, minmax(300px, 1fr))' in css
    # S hides nothing: no rule under S sets display: none
    assert not re.search(r'\.file-grid\[data-size="S"\][^{]*\{[^}]*display:\s*none', css)


def test_l_is_not_offered_on_a_phone():
    """Kvalitet N1: below 640 px both M and L are one card a row, so the L button is hidden there."""
    css = (WEB / "static" / "css" / "app.css").read_text(encoding="utf-8")
    assert re.search(r'@media \(max-width: 639px\) \{ \.file-sizes \[data-fsize="L"\] \{ display: none; \} \}', css)
