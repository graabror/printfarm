"""PrusaLink adapter against a fake server with Digest: status, job name, login, expired status, network loss.
"""
from __future__ import annotations

import pytest

from app.adapters.base import PrinterConfig
from app.adapters.prusalink.adapter import PrusaLinkAdapter
from app.domain.manager import DETAIL_AUTH, StatusManager
from tests.conftest import FAST, wait_until
from tests.fakes.prusalink import FakePrusaLink, fixture

pytestmark = pytest.mark.anyio


def manager_for(fake: FakePrusaLink, clock, password=None, poll=0.01, firmware=None):
    cfg = PrinterConfig(id="core", name="CORE One", vendor="prusa", model="CORE One", transport="prusalink",
                        stale_after_s=10, host="anon-coreone.local")

    def factory(c):
        return PrusaLinkAdapter(c, fake.username, password or fake.password, poll_interval_s=poll, idle_interval_s=poll,
                                transport=fake.transport())

    def on_fw(pid, v):
        if firmware is not None:
            firmware[pid] = v

    return StatusManager([cfg], factory, clock=clock, wall=clock.wall, backoff=FAST,
                         watchdog_interval_s=0.01, on_firmware=on_fw)


def field(m, key):
    return m.view("core")["fields"][key]


async def test_digest_login_status_firmware_and_nozzle(clock):
    fake, fw = FakePrusaLink(), {}
    m = manager_for(fake, clock, firmware=fw)
    await m.start()
    try:
        await wait_until(lambda: field(m, "state")["known"])
        assert m.view("core")["connection"] == "CONNECTED"
        assert field(m, "state")["value"] == "IDLE"
        assert field(m, "firmware")["value"] == "6.4.0+0000"
        assert field(m, "nozzle_diameter")["value"] == 0.4
        assert fw == {"core": "6.4.0+0000"}
        assert fake.unauthorized >= 1  # the first request is challenged, then Digest
    finally:
        await m.stop()


async def test_printing_job_name_fetched_once_per_job(clock):
    fake = FakePrusaLink()
    fake.status, fake.job = fixture("status_printing.json"), fixture("job_printing.json")
    m = manager_for(fake, clock)
    await m.start()
    try:
        await wait_until(lambda: field(m, "job_name")["known"])
        await wait_until(lambda: fake.requests.count("/api/v1/status") >= 5)
        assert field(m, "job_name")["value"] == "petg_testbrikke_0.4n_COREONE.bgcode"
        assert field(m, "remaining_s")["value"] == 3720
        assert fake.requests.count("/api/v1/job") == 1
        fake.status, fake.job = fixture("status_idle.json"), None
        await wait_until(lambda: field(m, "job_name")["known"] and field(m, "job_name")["value"] is None)
    finally:
        await m.stop()


async def test_wrong_password_is_auth_failure(clock):
    fake = FakePrusaLink()
    m = manager_for(fake, clock, password="feil-passord")
    await m.start()
    try:
        await wait_until(lambda: m.view("core")["connection"] == "AUTH_FAILED")
        assert m.view("core")["connection_detail"] == DETAIL_AUTH
    finally:
        await m.stop()


async def test_unknown_state_is_shown(clock):
    fake = FakePrusaLink()
    fake.status = fixture("status_unknown_state.json")
    m = manager_for(fake, clock)
    await m.start()
    try:
        await wait_until(lambda: field(m, "raw_state")["known"])
        assert field(m, "state")["value"] == "UNKNOWN" and field(m, "raw_state")["value"] == "SELF_TEST"
    finally:
        await m.stop()


async def test_slow_polling_becomes_stale(clock):
    fake = FakePrusaLink()
    m = manager_for(fake, clock, poll=3600)  # one reading, then silence
    await m.start()
    try:
        await wait_until(lambda: field(m, "state")["known"])
        clock.advance(11)
        await wait_until(lambda: m.view("core")["freshness"] == "STALE")
        assert m.view("core")["connection"] == "CONNECTED"
    finally:
        await m.stop()


async def test_network_outage_then_reconnect(clock):
    fake = FakePrusaLink()
    m = manager_for(fake, clock)
    await m.start()
    try:
        await wait_until(lambda: field(m, "state")["known"])
        session = m.view("core")["session"]
        fake.down = True
        await wait_until(lambda: m.view("core")["connection"] == "DISCONNECTED")
        assert m.view("core")["freshness"] == "STALE"
        fake.status = fixture("status_printing.json")
        fake.job = fixture("job_printing.json")
        fake.down = False
        await wait_until(lambda: m.view("core")["session"] == session + 1 and field(m, "job_name")["known"])
        assert field(m, "state")["value"] == "PRINTING"
    finally:
        await m.stop()


async def test_non_json_is_protocol_error_not_crash(clock):
    fake = FakePrusaLink()
    original = fake.handle

    def broken(req):
        r = original(req)
        if req.url.path == "/api/v1/status" and r.status_code == 200:
            import httpx
            return httpx.Response(200, text="<html>")
        return r

    fake.handle = broken
    m = manager_for(fake, clock)
    await m.start()
    try:
        await wait_until(lambda: m.view("core")["connection_detail"] == "conn.detail.protocol")
    finally:
        await m.stop()


async def test_digest_without_qop_as_seen_on_core_one_l(clock):
    """A physical CORE One L (fw 6.8.1+16182) challenges with Digest without qop and algorithm."""
    fake = FakePrusaLink()
    fake.qop = False
    m = manager_for(fake, clock)
    await m.start()
    try:
        await wait_until(lambda: field(m, "state")["known"])
        assert m.view("core")["connection"] == "CONNECTED"
    finally:
        await m.stop()


def test_adaptive_polling_fast_when_active_slow_when_idle(monkeypatch):
    """"700 printers" item 4: 2 s while printing and after changes or commands, slower when idle."""
    import app.adapters.prusalink.adapter as mod
    from app.adapters.base import PrinterConfig
    now = [1000.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: now[0])
    cfg = PrinterConfig(id="c", name="C", vendor="prusa", model="CORE One", transport="prusalink",
                        stale_after_s=10.0, host="10.0.0.2")
    a = mod.PrusaLinkAdapter(cfg, "maker", "x")
    assert a.idle_interval_s == 4.0  # 40 % of the limit for an outdated status (10 s), never above
    assert a.next_interval("IDLE") == 4.0  # the first reading: no change yet
    assert a.next_interval("PRINTING") == 2.0
    assert a.next_interval("FINISHED") == 2.0  # endring: raskt i to minutter
    now[0] += 121
    assert a.next_interval("FINISHED") == 4.0
    a.poke()  # a command from the app (start, control, transfer)
    assert a.next_interval("FINISHED") == 2.0
    slow = mod.PrusaLinkAdapter(PrinterConfig(**{**cfg.__dict__, "stale_after_s": 60.0}), "maker", "x")
    assert slow.idle_interval_s == 10.0  # a higher limit gives slower polling, but at most 10 s
