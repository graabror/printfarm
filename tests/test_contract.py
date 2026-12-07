"""Contract tests that all adapters must pass. Real adapters are added in M2."""
from __future__ import annotations

import asyncio
from typing import List

import pytest

from app.adapters.base import (
    AuthenticationError,
    Capabilities,
    NotSupported,
    PrinterAdapter,
    PrinterConfig,
    PrinterUnreachable,
)
from app.adapters.sim.printers import SimBambuAdapter, SimControl, SimPrusaAdapter
from app.domain.status import StatusDelta
from tests.conftest import CORE, P1S

pytestmark = pytest.mark.anyio


class RecordingSink:
    def __init__(self) -> None:
        self.events: List[object] = []

    def session_started(self) -> None:
        self.events.append("session")

    def update(self, delta: StatusDelta) -> None:
        self.events.append(dict(delta.values))


ADAPTERS = [
    pytest.param(lambda ctl: SimBambuAdapter(P1S, ctl), id="sim-bambu"),
    pytest.param(lambda ctl: SimPrusaAdapter(CORE, ctl), id="sim-prusa"),
]


@pytest.mark.parametrize("make", ADAPTERS)
async def test_capabilities_declare_upload_and_start(make):
    a: PrinterAdapter = make(SimControl())
    caps = a.capabilities()
    assert isinstance(caps, Capabilities)
    assert caps.status is True and caps.upload is True and caps.start is True
    assert caps.storage_media and caps.file_formats and caps.feeder_setups


async def test_base_adapter_without_upload_says_not_supported():
    class StatusOnly(PrinterAdapter):
        def capabilities(self):
            return Capabilities()

        async def run(self, sink):
            return None

    a = StatusOnly(PrinterConfig(id="x", name="x", vendor="prusa", model="CORE One", transport="sim", stale_after_s=5))
    with pytest.raises(NotSupported):
        await a.upload("/dev/null", "x.bgcode")


@pytest.mark.parametrize("make", ADAPTERS)
async def test_session_started_precedes_updates_and_drop_raises(make):
    ctl = SimControl(initial={"state": "IDLE"})
    a = make(ctl)
    sink = RecordingSink()
    task = asyncio.ensure_future(a.run(sink))
    while not ctl.in_session:
        await asyncio.sleep(0)
    ctl.push(progress_pct=5.0)
    ctl.drop()
    with pytest.raises(PrinterUnreachable):
        await asyncio.wait_for(task, 1)
    assert sink.events[0] == "session"
    assert sink.events[1]["state"].value == "IDLE"
    assert sink.events[-1]["progress_pct"] == 5.0


@pytest.mark.parametrize("make", ADAPTERS)
async def test_auth_rejection_raises_without_session(make):
    ctl = SimControl()
    ctl.reject_auth = True
    sink = RecordingSink()
    with pytest.raises(AuthenticationError):
        await make(ctl).run(sink)
    assert sink.events == []


@pytest.mark.parametrize("make", ADAPTERS)
async def test_unreachable_raises_without_session(make):
    ctl = SimControl()
    ctl.reachable = False
    sink = RecordingSink()
    with pytest.raises(PrinterUnreachable):
        await make(ctl).run(sink)
    assert sink.events == []
