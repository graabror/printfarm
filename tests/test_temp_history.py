"""K6: temperature history in memory (the last 30 min) and the API the graph fetches from."""
from __future__ import annotations

import time

import pytest

from app.domain.status import PrintState
from app.temp_history import TempHistory
from tests.conftest import P1S, login, make_manager, wait_until
from tests.test_web_jobs import web  # noqa: F401  (fikstur)

pytestmark = pytest.mark.anyio


async def test_samples_keep_30_minutes_and_unknown_is_a_gap(clock):
    m, f = make_manager(clock, [P1S])
    f.controls["p1s"].set_initial(state=PrintState.PRINTING, nozzle_temp=220.0, bed_temp=60.0)
    await m.start()
    try:
        await wait_until(lambda: m.view("p1s")["fields"]["nozzle_temp"]["known"])
        now = [1000.0]
        h = TempHistory(m, interval_s=30, keep_s=1800, clock=lambda: now[0])
        for _ in range(70):  # 35 minutter
            h.sample()
            now[0] += 30
        pts = h.series("p1s")["points"]
        assert len(pts) == 61 and pts[-1][0] - pts[0][0] == 1800  # only the last 30 minutes
        assert pts[-1][1:3] == [220.0, 60.0]
        assert pts[-1][3] is None  # the P1S has no chamber sensor: unknown, not 0
        assert h.series("finnes-ikke")["points"] == []
    finally:
        await m.stop()


def test_temps_api_needs_login_and_known_printer(web):  # noqa: F811
    svc, factory, jobs, c, tmp = web
    with c:
        assert c.get("/api/printers/core/temps", follow_redirects=False).status_code in (302, 303, 401)
        login(c, "ola", "operatør-passord-1")
        end = time.time() + 3
        while time.time() < end and not c.get("/api/printers/core/temps").json()["points"]:
            time.sleep(0.05)
        body = c.get("/api/printers/core/temps").json()
        assert body["keep_s"] == 1800 and body["points"] and len(body["points"][0]) == 4
        assert c.get("/api/printers/nei/temps").status_code == 404
