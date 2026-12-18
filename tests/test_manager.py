"""Required scenarios for milestone 1: missing data, authentication errors, one printer drops out while the other
is updated, and reconnection.
"""
from __future__ import annotations

import pytest

from app.domain.manager import DETAIL_AUTH, DETAIL_INTERNAL, DETAIL_UNREACHABLE
from app.domain.status import PrintState
from app.i18n import Translator
from app.web.tiles import tile

TR = Translator(None)


def display(view, lang="uk"):
    """The display texts from the tile model (in Ukrainian, a language other than the default)."""
    return {**tile(view, TR, lang)["d"]}
from tests.conftest import make_manager, wait_until

pytestmark = pytest.mark.anyio


def conn(m, pid):
    return m.view(pid)["connection"]


async def test_missing_data_is_shown_as_unknown(clock):
    m, f = make_manager(clock)
    await m.start()
    try:
        await wait_until(lambda: conn(m, "p1s") == "CONNECTED")
        f.controls["p1s"].push(state="PRINTING")  # only the state reported
        await wait_until(lambda: m.view("p1s")["fields"]["state"]["known"])
        v = m.view("p1s")
        assert v["fields"]["progress_pct"] == {"known": False, "value": None}
        d = display(v)
        for key in ("progress", "remaining", "job", "firmware", "filament"):
            assert d[key] == "невідомо", key
        assert tile(v, TR, "uk")["temps"][0]["value"] == "невідомо"  # the nozzle (in "temps" since 1.0.16)
        assert d["state"] == "Друкує"
    finally:
        await m.stop()


async def test_unknown_raw_state_is_visible(clock):
    m, f = make_manager(clock)
    await m.start()
    try:
        await wait_until(lambda: conn(m, "core") == "CONNECTED")
        f.controls["core"].push(state=PrintState.UNKNOWN, raw_state="SOMETHING_NEW")
        await wait_until(lambda: m.view("core")["fields"]["raw_state"]["known"])
        assert display(m.view("core"))["state"] == "Невідомий стан (SOMETHING_NEW)"
    finally:
        await m.stop()


async def test_auth_failure_is_reported_and_isolated(clock):
    m, f = make_manager(clock)
    # The controls are created when the manager is made; set the rejection before the start.
    f.controls["p1s"].reject_auth = True
    await m.start()
    try:
        await wait_until(lambda: conn(m, "p1s") == "AUTH_FAILED", msg="auth")
        await wait_until(lambda: conn(m, "core") == "CONNECTED", msg="core")
        f.controls["core"].push(state="IDLE")
        await wait_until(lambda: m.view("core")["fields"]["state"]["known"])
        v = m.view("p1s")
        assert v["connection_detail"] == DETAIL_AUTH
        assert v["freshness"] == "NO_DATA"
        assert display(v)["connection"] == "Вхід відхилено"
        # A rejected login is retried (the operator may have corrected the code), but with a longer backoff.
        attempts = f.controls["p1s"].connect_attempts
        await wait_until(lambda: f.controls["p1s"].connect_attempts > attempts, msg="retry")
        f.controls["p1s"].reject_auth = False
        await wait_until(lambda: conn(m, "p1s") == "CONNECTED", msg="recover")
    finally:
        await m.stop()


async def test_one_printer_drops_while_other_updates(clock):
    m, f = make_manager(clock)
    await m.start()
    try:
        await wait_until(lambda: conn(m, "p1s") == "CONNECTED" and conn(m, "core") == "CONNECTED")
        p1s, core = f.controls["p1s"], f.controls["core"]
        p1s.push(state="PRINTING", progress_pct=40.0, job_name="petg_a")
        core.push(state="PRINTING", progress_pct=10.0)
        await wait_until(lambda: m.view("p1s")["fields"]["progress_pct"]["value"] == 40.0)

        p1s.drop(reachable=False)
        await wait_until(lambda: conn(m, "p1s") == "DISCONNECTED", msg="drop")
        for pct in (11.0, 12.0, 13.0):
            clock.advance(2)
            core.push(progress_pct=pct)
        await wait_until(lambda: m.view("core")["fields"]["progress_pct"]["value"] == 13.0)

        vp, vc = m.view("p1s"), m.view("core")
        assert vc["connection"] == "CONNECTED" and vc["freshness"] == "FRESH"
        assert vp["freshness"] == "STALE"
        assert vp["connection_detail"] == DETAIL_UNREACHABLE
        # The last known values are kept, but are marked outdated, and the age grows.
        assert vp["fields"]["progress_pct"]["value"] == 40.0
        assert vp["last_contact_age_s"] == pytest.approx(6.0)
    finally:
        await m.stop()


async def test_reconnect_restores_fresh_status_and_resets_old_fields(clock):
    m, f = make_manager(clock)
    await m.start()
    try:
        await wait_until(lambda: conn(m, "p1s") == "CONNECTED")
        p1s_ctl = f.controls["p1s"]
        p1s_ctl.push(state="PRINTING", progress_pct=40.0, job_name="petg_a")
        await wait_until(lambda: m.view("p1s")["fields"]["job_name"]["known"])
        session_before = m.view("p1s")["session"]

        p1s_ctl.drop(reachable=False)
        await wait_until(lambda: conn(m, "p1s") == "DISCONNECTED")
        failed_attempts = p1s_ctl.connect_attempts
        await wait_until(lambda: p1s_ctl.connect_attempts >= failed_attempts + 2, msg="backoff retries")
        clock.advance(60)
        assert m.view("p1s")["freshness"] == "STALE"

        p1s_ctl.set_initial(state="PRINTING", progress_pct=55.0)  # "pushall" after connection
        p1s_ctl.restore()
        await wait_until(lambda: conn(m, "p1s") == "CONNECTED", msg="reconnect")
        v = m.view("p1s")
        assert v["session"] == session_before + 1
        assert v["freshness"] == "FRESH"
        assert v["fields"]["progress_pct"]["value"] == 55.0
        # The job name was not sent again: unknown, not the old value.
        assert v["fields"]["job_name"]["known"] is False
        assert v["connection_detail"] is None
    finally:
        await m.stop()


async def test_silent_connection_becomes_stale_and_is_published(clock):
    m, f = make_manager(clock)
    q = m.subscribe()
    await m.start()
    try:
        await wait_until(lambda: conn(m, "core") == "CONNECTED")
        while not q.empty():
            q.get_nowait()
        clock.advance(11)  # CORE One: stale_after_s = 10
        await wait_until(lambda: not q.empty(), msg="publish")
        seen = []
        while not q.empty():
            seen.append(q.get_nowait())
        assert any(v["id"] == "core" and v["freshness"] == "STALE" for v in seen)
        assert m.view("core")["connection"] == "CONNECTED"
    finally:
        await m.stop()


async def test_unexpected_adapter_crash_is_isolated_and_recovers(clock):
    m, f = make_manager(clock)
    await m.start()
    try:
        await wait_until(lambda: conn(m, "p1s") == "CONNECTED" and conn(m, "core") == "CONNECTED")
        q = m.subscribe()
        f.controls["p1s"].crash()
        await wait_until(lambda: f.controls["p1s"].sessions >= 2 and conn(m, "p1s") == "CONNECTED")
        assert conn(m, "core") == "CONNECTED"
        seen = []
        while not q.empty():
            seen.append(q.get_nowait())
        assert any(v["id"] == "p1s" and v["connection_detail"] == DETAIL_INTERNAL for v in seen)
    finally:
        await m.stop()


async def test_stop_and_replace_finish_even_if_adapter_swallows_cancel(clock):
    """Python < 3.12: asyncio.wait_for can swallow a cancellation when the read completes at the same time.
        The adapter then reads on over a fresh connection. Stop and swap must still finish.
    """
    import asyncio
    import dataclasses

    from app.adapters.base import Capabilities, PrinterAdapter
    from app.domain.manager import StatusManager
    from tests.conftest import CORE, FAST

    class Stubborn(PrinterAdapter):
        def __init__(self, config):
            super().__init__(config)
            self.closed = False

        def capabilities(self):
            return Capabilities()

        async def run(self, sink):
            sink.session_started()
            while not self.closed:  # "swallowed" cancellation: continues until the connection is closed
                try:
                    await asyncio.sleep(0.01)
                except asyncio.CancelledError:
                    continue
            raise ConnectionError("lukket")

        async def close(self):
            self.closed = True

    cfg = dataclasses.replace(CORE, id="s1")
    m = StatusManager([cfg], Stubborn, clock=clock, wall=clock.wall, backoff=FAST, watchdog_interval_s=0.01)
    await m.start()
    await wait_until(lambda: conn(m, "s1") == "CONNECTED")
    await asyncio.wait_for(m.upsert(dataclasses.replace(cfg, name="nytt navn")), 5)
    await wait_until(lambda: conn(m, "s1") == "CONNECTED")
    await asyncio.wait_for(m.stop(), 5)
