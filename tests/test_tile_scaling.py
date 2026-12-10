"""The Status page must scale with the number of printers (performance review 2026-12-09, H1).

Building every tile once must build each printer's view about once: O(N), never O(N²). In 1.0.15 farm_labels()
called manager.views() for every tile, so 1000 printers took 16.6 s per full picture. The test counts calls, so it
does not depend on how fast the machine is.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.adapters.base import PrinterConfig
from app.web.app import create_app
from tests.conftest import login, make_manager

N = 60


def _fleet(n: int):
    models = ["P1S", "P2S", "CORE One", "Kobra 2 Pro", "Kobra 2 Max"]
    return [PrinterConfig(id=f"s{i}", name=f"S{i:03d}", vendor="bambu" if i % 2 else "prusa", model=models[i % len(models)],
                          transport="sim", stale_after_s=30) for i in range(n)]


def _count_views(m):
    calls = {"view": 0, "views": 0}
    view, views = m.view, m.views

    def counted_view(pid):
        calls["view"] += 1
        return view(pid)

    def counted_views():
        calls["views"] += 1
        return views()

    m.view, m.views = counted_view, counted_views
    return calls


def test_a_full_picture_builds_each_printers_view_about_once(clock, services):
    m, _ = make_manager(clock, _fleet(N))
    app = create_app(m, services.auth, services.repo, start_manager=False)
    with TestClient(app) as c:
        login(c)
        c.get("/api/wall")  # warm caches (labels, translations)
        calls = _count_views(m)
        tiles = c.get("/api/wall").json()["tiles"]
        assert len(tiles) == N
        # One views() for the list itself. Anything per tile shows up as about N more.
        assert calls["views"] <= 2, calls
        # manager.views() calls the instance's view() internally; allow a small constant on top of N.
        assert calls["view"] <= 2 * N + 10, calls


def test_the_model_labels_do_not_read_the_views(clock, services):
    m, _ = make_manager(clock, _fleet(N))
    app = create_app(m, services.auth, services.repo, start_manager=False)
    with TestClient(app) as c:
        login(c)
        c.get("/api/wall")
        calls = _count_views(m)
        c.get("/api/printers")
        c.get("/")  # the page counts Attention, which builds every tile
        assert calls["views"] <= 3, calls
