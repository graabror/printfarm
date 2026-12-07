"""PrusaLink: transfer without start, confirmed size, 8.3 names, start and outcome."""
from __future__ import annotations

import httpx
import pytest

from app.adapters.base import PrinterConfig, StartRejected, StartSpec, StartUncertain, UploadFailed
from app.adapters.prusalink.adapter import PrusaLinkAdapter
from tests.conftest import raises_key
from tests.fakes.prusalink import FakePrusaLink

pytestmark = pytest.mark.anyio

CFG = PrinterConfig(id="core", name="CORE One", vendor="prusa", model="CORE One", transport="prusalink",
                    stale_after_s=10, host="anon-coreone.local")


def adapter(fake: FakePrusaLink) -> PrusaLinkAdapter:
    return PrusaLinkAdapter(CFG, fake.username, fake.password, transport=fake.transport())


async def test_upload_never_starts_and_returns_printer_name(tmp_path):
    fake = FakePrusaLink()
    fake.qop = False  # like the CORE One L
    src = tmp_path / "a.bgcode"
    src.write_bytes(b"GCDE" + b"x" * 5000)
    remote = await adapter(fake).upload(str(src), "brikke_pf1a2b3c4d.bgcode")
    assert remote.size == 5004 and remote.storage == "usb"
    assert remote.display_name == "brikke_pf1a2b3c4d.bgcode" and remote.name.endswith(".BGC")
    assert fake.started == []


async def test_upload_conflict_and_partial(tmp_path):
    fake = FakePrusaLink()
    src = tmp_path / "a.bgcode"
    src.write_bytes(b"x" * 3000)
    a = adapter(fake)
    await a.upload(str(src), "x_pf1.bgcode")
    assert (await a.upload(str(src), "x_pf1.bgcode")).size == 3000  # our own file: accepted
    other = tmp_path / "b.bgcode"
    other.write_bytes(b"y" * 10)
    with raises_key(UploadFailed, "upload.err.exists"):
        await a.upload(str(other), "x_pf1.bgcode")
    assert len(fake.files["x_pf1.bgcode"][1]) == 3000  # not overwritten or deleted
    fake.truncate = 10
    with raises_key(UploadFailed, "upload.err.size_deleted"):
        await a.upload(str(src), "y_pf2.bgcode")
    assert "y_pf2.bgcode" not in fake.files  # slettet


async def _uploaded(fake, tmp_path):
    src = tmp_path / "a.bgcode"
    src.write_bytes(b"x" * 100)
    a = adapter(fake)
    remote = await a.upload(str(src), "z_pf9.bgcode")
    return a, StartSpec(remote=remote, marker="pf9")


async def test_start_ack_busy_and_missing(tmp_path):
    fake = FakePrusaLink()
    a, spec = await _uploaded(fake, tmp_path)
    await a.start(spec)
    assert fake.started == ["z_pf9.bgcode"]
    fake.start_status = 409
    with raises_key(StartRejected, "start.err.busy"):
        await a.start(spec)
    fake.start_status = 404
    with raises_key(StartRejected, "start.err.file_missing"):
        await a.start(spec)


async def test_start_lost_response_is_uncertain_but_connect_error_is_not_sent(tmp_path):
    fake = FakePrusaLink()
    a, spec = await _uploaded(fake, tmp_path)
    fake.start_raises = httpx.ReadTimeout("simulert")
    with pytest.raises(StartUncertain):
        await a.start(spec)
    fake.start_raises = httpx.ConnectError("simulert")
    with raises_key(StartRejected, "start.err.not_sent"):
        await a.start(spec)
    fake.start_status, fake.start_raises = 500, None
    with pytest.raises(StartUncertain):
        await a.start(spec)
