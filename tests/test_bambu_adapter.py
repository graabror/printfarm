"""Bambu LAN adapter against a fake TLS MQTT printer: connection, login, certificate, expired status (no
keepalive answer), network loss and reconnection.
"""
from __future__ import annotations

from typing import Dict, Optional

import pytest

from app.adapters.base import PrinterConfig
from app.adapters.bambu.adapter import BambuLanAdapter, FingerprintStore
from app.domain.manager import DETAIL_AUTH, DETAIL_CERT, StatusManager
from tests.conftest import FAST, wait_until
from tests.fakes.bambu import FakeBambuPrinter

pytestmark = pytest.mark.anyio


class MemFP:
    def __init__(self) -> None:
        self.value: Optional[str] = None
        self.sets = 0

    def store(self) -> FingerprintStore:
        def set_(fp: str) -> None:
            self.value = fp
            self.sets += 1
        return FingerprintStore(lambda: self.value, set_)


@pytest.fixture
async def printer(tmp_path):
    p = FakeBambuPrinter(tmp_path)
    await p.start()
    yield p
    await p.stop()


def manager_for(printer: FakeBambuPrinter, clock, fp: MemFP, code: Optional[str] = None,
                keepalive: int = 1, firmware: Optional[Dict[str, str]] = None, model: str = "P1S") -> StatusManager:
    cfg = PrinterConfig(id="p1s", name="P1S", vendor="bambu", model=model, transport="bambu_lan",
                        stale_after_s=45, host=printer.host, serial=printer.serial)

    def factory(c):
        a = BambuLanAdapter(c, code or printer.access_code, fp.store(), keepalive_s=keepalive,
                            connect_timeout_s=2)
        return a

    def on_fw(pid, v):
        if firmware is not None:
            firmware[pid] = v

    return StatusManager([cfg], factory, clock=clock, wall=clock.wall, backoff=FAST,
                         watchdog_interval_s=0.01, on_firmware=on_fw)


def field(m, key):
    return m.view("p1s")["fields"][key]


async def test_connect_reads_status_and_firmware_and_pins_cert(printer, clock):
    fp, fw = MemFP(), {}
    m = manager_for(printer, clock, fp, firmware=fw)
    await m.start()
    try:
        await wait_until(lambda: field(m, "progress_pct")["known"] and field(m, "firmware")["known"], msg="status")
        v = m.view("p1s")
        assert v["connection"] == "CONNECTED" and v["freshness"] == "FRESH"
        assert field(m, "state")["value"] == "PRINTING"
        assert field(m, "remaining_s")["value"] == 42 * 60
        assert fw == {"p1s": "01.08.01.00"}
        assert fp.value and fp.value.count(":") == 31 and fp.sets == 1
        cmds = [(r["qos"], next(iter(r["payload"].values()))["command"]) for r in printer.requests]
        assert (1, "get_version") in cmds and (1, "pushall") in cmds
        assert all(r["topic"] == f"device/{printer.serial}/request" for r in printer.requests)
    finally:
        await m.stop()


async def test_partial_messages_merge_live(printer, clock):
    m = manager_for(printer, clock, MemFP())
    await m.start()
    try:
        await wait_until(lambda: field(m, "job_name")["known"])
        printer.send({"print": {"command": "push_status", "mc_percent": 90}})
        await wait_until(lambda: field(m, "progress_pct")["value"] == 90.0)
        assert field(m, "job_name")["value"] == "petg_testbrikke"
        assert field(m, "state")["value"] == "PRINTING"
    finally:
        await m.stop()


async def test_wrong_access_code_is_auth_failure(printer, clock):
    m = manager_for(printer, clock, MemFP(), code="WRONGCOD")
    await m.start()
    try:
        await wait_until(lambda: m.view("p1s")["connection"] == "AUTH_FAILED")
        assert m.view("p1s")["connection_detail"] == DETAIL_AUTH
    finally:
        await m.stop()


async def test_rejected_subscription_wrong_serial_is_auth_failure(printer, clock):
    printer.reject_subscribe = True
    m = manager_for(printer, clock, MemFP())
    await m.start()
    try:
        await wait_until(lambda: m.view("p1s")["connection"] == "AUTH_FAILED")
    finally:
        await m.stop()


async def test_changed_certificate_blocks_until_reset(printer, clock):
    fp = MemFP()
    m = manager_for(printer, clock, fp)
    await m.start()
    try:
        await wait_until(lambda: m.view("p1s")["connection"] == "CONNECTED")
        first = fp.value
        await printer.rotate_cert()
        await wait_until(lambda: m.view("p1s")["connection"] == "CERT_MISMATCH", msg="mismatch")
        assert m.view("p1s")["connection_detail"] == DETAIL_CERT
        assert fp.value == first  # not overwritten automatically
        fp.value = None  # admin godtar nytt sertifikat
        await wait_until(lambda: m.view("p1s")["connection"] == "CONNECTED", timeout=4, msg="reconnect")
        assert fp.value != first
    finally:
        await m.stop()


async def test_no_keepalive_answer_means_disconnected_and_stale(printer, clock):
    m = manager_for(printer, clock, MemFP(), keepalive=1)
    await m.start()
    try:
        await wait_until(lambda: m.view("p1s")["connection"] == "CONNECTED")
        printer.answer_ping = False
        # No PINGRESP within 1.5 × keepalive → the session is considered dead.
        await wait_until(lambda: m.view("p1s")["connection"] != "CONNECTED", timeout=4, msg="timeout")
        assert m.view("p1s")["freshness"] == "STALE"
    finally:
        await m.stop()


async def test_keepalive_answers_keep_status_fresh(printer, clock):
    m = manager_for(printer, clock, MemFP(), keepalive=1)
    await m.start()
    try:
        await wait_until(lambda: field(m, "state")["known"])
        clock.advance(40)  # close to the limit of 45 s
        before = m.view("p1s")["last_contact_age_s"]
        await wait_until(lambda: m.view("p1s")["last_contact_age_s"] < before, timeout=3, msg="pingresp")
        assert m.view("p1s")["freshness"] == "FRESH"
    finally:
        await m.stop()


async def test_network_drop_then_reconnect_resets_and_repopulates(printer, clock):
    m = manager_for(printer, clock, MemFP())
    await m.start()
    try:
        await wait_until(lambda: field(m, "job_name")["known"])
        session = m.view("p1s")["session"]
        await printer.stop()
        await wait_until(lambda: m.view("p1s")["connection"] == "DISCONNECTED", msg="drop")
        assert m.view("p1s")["freshness"] == "STALE"
        printer.full_status = {"print": {"command": "push_status", "gcode_state": "FINISH", "mc_percent": 100}}
        await printer.start()
        await wait_until(lambda: m.view("p1s")["session"] == session + 1 and field(m, "state")["known"],
                         timeout=4, msg="reconnect")
        assert field(m, "state")["value"] == "FINISHED"
        assert field(m, "job_name")["known"] is False  # not sent in a new session → unknown
    finally:
        await m.stop()


async def test_unreachable_host(clock, tmp_path):
    p = FakeBambuPrinter(tmp_path)
    await p.start()
    await p.stop()  # the port is now closed
    m = manager_for(p, clock, MemFP())
    await m.start()
    try:
        await wait_until(lambda: m.view("p1s")["connection"] == "DISCONNECTED")
        assert m.view("p1s")["freshness"] == "NO_DATA"
    finally:
        await m.stop()
