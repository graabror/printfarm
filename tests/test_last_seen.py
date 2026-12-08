"""The last contact with a printer is kept across restarts (feedback 2026-12-08): a tile says when the printer was
last seen instead of "Never connected", and only for display.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.i18n import Translator
from app.web.tiles import tile
from tests.conftest import P1S, make_manager, wait_until

ROOT = Path(__file__).resolve().parents[1]
WALL = (ROOT / "app/web/static/js/wall.js").read_text(encoding="utf-8")
BEFORE = datetime(2025, 12, 30, 9, 15, tzinfo=timezone.utc)


def test_repo_keeps_the_last_contact_and_forgets_it_with_the_printer(services):
    repo = services.repo
    repo.record_seen("p1s", BEFORE)
    repo.record_seen("p1s", BEFORE.replace(hour=10))  # the newest wins
    repo.record_seen("sim-7", BEFORE)  # simulated printers are not in the printers table
    assert repo.seen_all() == {"p1s": BEFORE.replace(hour=10), "sim-7": BEFORE}
    repo.delete("p1s")
    assert "p1s" not in repo.seen_all()


@pytest.mark.anyio
async def test_stored_contact_is_shown_but_does_not_make_the_printer_fresh(clock):
    m, f = make_manager(clock, [P1S])
    f.controls["p1s"].reject_auth = True  # never connects in this run
    m.seed_seen({"p1s": BEFORE, "gone": BEFORE})  # an id that no longer exists is ignored
    v = m.view("p1s")
    assert v["last_seen_ts"] == BEFORE.timestamp()
    assert v["last_contact_age_s"] is None and v["freshness"] == "NO_DATA"
    assert tile(v, Translator(None), "en")["seen_ts"] == BEFORE.timestamp()


@pytest.mark.anyio
async def test_contact_is_stored_on_connect_every_five_minutes_on_drop_and_on_stop(clock):
    saved = []
    m, f = make_manager(clock, [P1S])
    m.on_seen = lambda pid, at: saved.append((pid, at))
    await m.start()
    try:
        await wait_until(lambda: m.view("p1s")["connection"] == "CONNECTED")
        assert len(saved) == 1  # when the connection starts
        ctl = f.controls["p1s"]
        for _ in range(5):  # every update within five minutes: not stored again
            clock.advance(30)
            ctl.push(progress_pct=1.0)
        await wait_until(lambda: m.view("p1s")["last_contact_age_s"] == 0)
        assert len(saved) == 1
        clock.advance(200)  # 350 s after the first
        ctl.push(progress_pct=2.0)
        await wait_until(lambda: len(saved) == 2)
        clock.advance(10)
        ctl.push(progress_pct=3.0)
        await wait_until(lambda: m.view("p1s")["fields"]["progress_pct"]["value"] == 3.0)
        ctl.drop(reachable=False)
        await wait_until(lambda: m.view("p1s")["connection"] == "DISCONNECTED")
        assert len(saved) == 3 and saved[-1][1] == clock.wall()  # the moment the connection ended
        assert m.view("p1s")["last_seen_ts"] == saved[-1][1].timestamp()
    finally:
        await m.stop()
    assert len(saved) == 3  # nothing newer to store when the app stops


def test_wall_says_when_a_printer_was_last_seen():
    assert "!p.seen_ts" in WALL  # "Never connected" only for a printer never seen
    body = WALL[WALL.index("function seenText"):WALL.index("function fullDate")]
    for key in ("time.yesterday", "tile.seen_days", "tile.seen_month_one", "tile.seen_months",
                "tile.seen_year_one", "tile.seen_years"):
        assert key in body
    assert "hhmm(ts)" in body and not re.search(r"\b(AM|PM)\b|hour12", body)  # always the 24-hour clock
