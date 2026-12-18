"""Phase 5: access from outside (switch, login log) and camera images."""
from __future__ import annotations

import asyncio
import dataclasses
import struct

import pytest
from fastapi.testclient import TestClient

from app.adapters.base import CameraError
from app.adapters.bambu.adapter import BambuLanAdapter, fingerprint
from app.adapters.bambu.codec import BambuStatusParser
from app.adapters.registry import AdapterFactory
from app.camera import CameraService
from app.domain.manager import StatusManager
from app.domain.status import PrintState
from app.models import CAMERA_JPEG, CAMERA_RTSPS, camera_kind
from app.web.access import AccessPolicy
from app.web.app import create_app
from tests.conftest import CORE, FAST, P1S, Services, csrf_of, login


# --- tilgang utenfra --------------------------------------------------------------------------
def test_every_private_address_is_inside_a_vpns_too():
    """Operator 2026-12-18: inside or outside by the client's address only."""
    a = AccessPolicy(Services().auth, mode="remote")
    assert not a.is_remote("10.99.0.7") and not a.is_remote("10.20.1.5") and a.is_remote("203.0.113.9")
    assert not a.is_remote("fd00::7") and a.is_remote("100.64.0.9")


def _app(tmp_path, ro=False):
    svc = Services(str(tmp_path / "db.sqlite3"))
    p1s = dataclasses.replace(P1S, read_only=ro)
    factory = AdapterFactory()
    manager = StatusManager([p1s, CORE], factory, backoff=FAST, watchdog_interval_s=0.05)
    for pid in ("p1s", "core"):
        factory.controls[pid].set_initial(state=PrintState.IDLE, errors=[], job_name=None)
    # TestClient has the address "testclient", which is not an IP and therefore counts as outside.
    access = AccessPolicy(svc.auth, mode="remote")
    return svc, TestClient(create_app(manager, svc.auth, svc.repo, access=access))


def test_remote_switch_blocks_remote_requests_and_logs_sign_ins(tmp_path):
    svc, c = _app(tmp_path)
    with c:
        assert c.get("/login").status_code == 200
        login(c)
        assert "Innlogging utenfra" in c.get("/log").text or "Remote sign-in" in c.get("/log").text
        page = c.get("/admin/remote").text
        assert "testclient" in page and 'name="outside" value="1" checked' in page
        r = c.post("/admin/remote", data={"csrf": csrf_of(page), "access": "2", "outside": "0", "local": "login"},
                   follow_redirects=False)
        assert r.status_code == 303
        blocked = c.get("/")
        assert blocked.status_code == 403 and "Content-Security-Policy" in blocked.headers
        assert c.get("/api/wall").status_code == 403
        row = svc.db.one("SELECT value, updated_by FROM settings WHERE key = 'remote_access'")
        assert row["value"] == "off" and row["updated_by"] == "admin"


# --- camera: models and encoding --------------------------------------------------------------
def test_camera_kind_per_model():
    assert camera_kind("bambu", "P1S") == CAMERA_JPEG and camera_kind("bambu", "A1 mini") == CAMERA_JPEG
    assert camera_kind("bambu", "X1C") == CAMERA_RTSPS and camera_kind("bambu", "H2S") == CAMERA_RTSPS
    assert camera_kind("bambu", "P2S") == CAMERA_RTSPS
    assert camera_kind("prusa", "CORE One") is None and camera_kind("bambu", "H3C") is None


def test_codec_reads_lan_liveview_flag():
    c = BambuStatusParser("H2S")
    off = c.parse({"print": {"command": "push_status", "ipcam": {"rtsp_url": "disable"}}})
    on = c.parse({"print": {"command": "push_status", "ipcam": {"rtsp_url": "rtsps://192.0.2.1:322/streaming/live/1"}}})
    assert off.values["camera_lan"] is False and on.values["camera_lan"] is True


class _FakeStore:
    def __init__(self, fp=None):
        self.fp = fp

    def get(self):
        return self.fp

    def set(self, fp):
        self.fp = fp


class _FakeSSL:
    def getpeercert(self, binary_form=False):
        return b"cert-der"


class _FakeWriter:
    def __init__(self):
        self.sent = b""

    def get_extra_info(self, key):
        return _FakeSSL() if key == "ssl_object" else None

    def write(self, data):
        self.sent += data

    async def drain(self):
        pass

    def close(self):
        pass


def _bambu(model="P1S"):
    cfg = dataclasses.replace(P1S, model=model, transport="bambu_lan", host="192.0.2.10", serial="01P00TEST")
    return BambuLanAdapter(cfg, "12345678", _FakeStore())


async def _run_jpeg(monkeypatch, payload):
    a = _bambu()
    a._fingerprints.set(fingerprint(b"cert-der"))  # stored by MQTT before
    writer = _FakeWriter()
    reader = asyncio.StreamReader()
    reader.feed_data(struct.pack("<IIII", len(payload), 0, 1, 0) + payload)
    reader.feed_eof()

    async def fake_open(host, port, **kw):
        assert (host, port) == ("192.0.2.10", 6000) and kw["server_hostname"] == "192.0.2.10"
        return reader, writer

    monkeypatch.setattr(asyncio, "open_connection", fake_open)
    return a, writer, await a.camera_snapshot()


@pytest.mark.anyio
async def test_bambu_jpeg_camera_follows_documented_packets(monkeypatch):
    jpeg = b"\xff\xd8" + b"x" * 100 + b"\xff\xd9"
    a, writer, (data, mime) = await _run_jpeg(monkeypatch, jpeg)
    assert data == jpeg and mime == "image/jpeg"
    pkt = writer.sent
    assert len(pkt) == 80 and struct.unpack("<IIII", pkt[:16]) == (0x40, 0x3000, 0, 0)
    assert pkt[16:48].rstrip(b"\0") == b"bblp" and pkt[48:80].rstrip(b"\0") == b"12345678"
    with pytest.raises(CameraError, match="answer"):
        await _run_jpeg(monkeypatch, b"not a jpeg")


@pytest.mark.anyio
async def test_jpeg_camera_never_stores_a_certificate(monkeypatch):
    """Review 2026-12-11: port 6000 shares the fingerprint with MQTT, so the camera only compares. With none stored
    it refuses before it connects; with another certificate it sends no access code."""
    a = _bambu()
    opened = []

    async def fake_open(host, port, **kw):
        opened.append(port)
        return asyncio.StreamReader(), _FakeWriter()

    monkeypatch.setattr(asyncio, "open_connection", fake_open)
    with pytest.raises(CameraError, match="no_certificate"):
        await a.camera_snapshot()
    assert opened == [] and a._fingerprints.get() is None
    a._fingerprints.set("AA:" * 31 + "AA")
    writer = _FakeWriter()

    async def other_open(host, port, **kw):
        return asyncio.StreamReader(), writer

    monkeypatch.setattr(asyncio, "open_connection", other_open)
    with pytest.raises(CameraError, match="certificate"):
        await a.camera_snapshot()
    assert writer.sent == b"" and a._fingerprints.get() == "AA:" * 31 + "AA"


@pytest.mark.anyio
async def test_rtsps_camera_needs_ffmpeg(monkeypatch):
    from app.adapters.bambu import adapter
    monkeypatch.setattr(adapter, "find_ffmpeg", lambda: None)
    with pytest.raises(CameraError, match="no_ffmpeg"):
        await _bambu("X1C").camera_snapshot()


# --- camera: service and web ----------------------------------------------------------------
def test_camera_endpoint_tile_flag_and_cache(tmp_path):
    svc, c = _app(tmp_path)
    with c:
        login(c)
        tiles = {t["id"]: t for t in c.get("/api/wall").json()["tiles"]}
        assert tiles["p1s"]["camera"] is True and tiles["core"]["camera"] is False
        r = c.get("/api/printers/p1s/camera")
        assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml") and b"SIM" in r.content
        assert c.get("/api/printers/p1s/camera").content == r.content  # hurtiglagret: samme bilde
        r = c.get("/api/printers/core/camera")
        assert r.status_code == 503 and r.json()["error"] == "camera.err.unsupported"
        assert c.get("/api/printers/nope/camera").status_code == 404


def test_read_only_printer_has_no_camera(tmp_path):
    svc, c = _app(tmp_path, ro=True)
    with c:
        login(c)
        tiles = {t["id"]: t for t in c.get("/api/wall").json()["tiles"]}
        assert tiles["p1s"]["camera"] is False
        assert c.get("/api/printers/p1s/camera").json()["error"] == "camera.err.unsupported"


@pytest.mark.anyio
async def test_camera_service_reports_liveview_off():
    class Rec:
        known, value = True, False

    class Snap:
        def get(self, key):
            return Rec()

    class Cfg:
        read_only = False

    class Ad:
        calls = 0

        def capabilities(self):
            from app.adapters.base import Capabilities
            return Capabilities(camera=True)

        async def camera_snapshot(self):
            Ad.calls += 1
            return b"x", "image/jpeg"

    class M:
        configs = {"h2s": Cfg()}
        adapters = {"h2s": Ad()}

        def snapshot(self, pid):
            return Snap()

    s = await CameraService(M()).snapshot("h2s")
    assert s.error == "camera.err.liveview_off" and Ad.calls == 0
