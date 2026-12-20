"""Live view from the printer cameras (docs/features/camera-addon.md, "Live view"): MJPEG over HTTP, one feed per
camera shared by its viewers, the limits (server and session), the 15 s linger and the 5-minute end, never for a
read-only printer, the simulator's fake camera, and the X1/H2/P2S stream through the RTSP proxy with ffmpeg."""
from __future__ import annotations

import asyncio
import dataclasses
import re
import sys
import time

import pytest
from fastapi.testclient import TestClient

from app import live_view
from app.adapters.base import CameraError
from app.adapters.bambu.adapter import BambuLanAdapter
from app.adapters.registry import AdapterFactory
from app.adapters.sim import fake_camera
from app.camera import CameraService
from app.domain.manager import StatusManager
from app.domain.status import PrintState
from app.ffmpeg import live_args, read_mpjpeg
from app.live_view import LiveService, Refused
from app.web.access import AccessPolicy
from app.web.app import create_app
from tests.conftest import CORE, FAST, P1S, Services, csrf_of, login
from tests.test_rtsps_proxy import CODE, FFMPEG, JPEG, Printer, Store, _cert

X1C = dataclasses.replace(P1S, id="x1c", name="X1C", model="X1C")
H2S = dataclasses.replace(P1S, id="h2s", name="H2S", model="H2S")


# --- the fake camera ------------------------------------------------------------------------------------------
def test_the_fake_camera_makes_a_baseline_jpeg_that_moves():
    a, b = fake_camera.frame(now=1000.0, progress=10), fake_camera.frame(now=1001.0, progress=60)
    for pic in (a, b):
        assert pic[:2] == b"\xff\xd8" and pic[-2:] == b"\xff\xd9"
        sof = pic.index(b"\xff\xc0")
        assert pic[sof + 5:sof + 9] == (360).to_bytes(2, "big") + (640).to_bytes(2, "big")  # 640 x 360
        scan = pic[pic.index(b"\xff\xda") + 14:-2]
        assert re.search(rb"\xff[^\x00]", scan) is None  # every 0xFF in the picture's data is stuffed
    assert a != b  # the head, the part and the clock move


# --- ffmpeg's part ----------------------------------------------------------------------------------------------
def test_ffmpeg_gets_no_code_and_the_size_and_pace():
    args = live_args("/x/ffmpeg", "rtsp://127.0.0.1:5000/tok/streaming/live/1", 1280, 5.0)
    assert args[args.index("-i") + 1] == "rtsp://127.0.0.1:5000/tok/streaming/live/1"
    assert "fps=5,scale='min(1280,iw)':-2" in args and args[-3:] == ["-f", "mpjpeg", "pipe:1"]


@pytest.mark.anyio
async def test_mpjpeg_parts_are_read_by_their_size():
    r = asyncio.StreamReader()
    pic = b"\xff\xd8" + b"\xff\xd9" * 3 + b"\xff\xd9"  # an end marker inside does not end the picture
    for _ in range(2):
        r.feed_data(b"--ffmpeg\r\nContent-type: image/jpeg\r\nContent-length: " + str(len(pic)).encode()
                    + b"\r\n\r\n" + pic + b"\r\n")
    r.feed_eof()
    assert [p async for p in read_mpjpeg(r, 1.0)] == [pic, pic]
    bad = asyncio.StreamReader()
    bad.feed_data(b"--ffmpeg\r\nContent-type: image/jpeg\r\n\r\n")
    with pytest.raises(ValueError):
        [p async for p in read_mpjpeg(bad, 1.0)]


# --- the service -----------------------------------------------------------------------------------------------
def _manager(*cfgs):
    factory = AdapterFactory()
    manager = StatusManager(list(cfgs), factory, backoff=FAST, watchdog_interval_s=0.05)
    for c in cfgs:
        factory.controls[c.id].set_initial(state=PrintState.IDLE, errors=[], job_name=None)
    return manager, factory


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def _service(*cfgs, limit="", **kw):
    manager, factory = _manager(*cfgs)
    clock = Clock()
    live = LiveService(manager, CameraService(manager), stored_limit=lambda: limit, clock=clock,
                       retry_s=0.0, **kw)
    return live, factory, clock


async def _first(live, viewer):
    async for pic in live.pictures(viewer):
        return pic


@pytest.mark.anyio
async def test_one_feed_per_camera_shared_by_its_viewers_and_stopped_15_s_after_the_last(monkeypatch):
    monkeypatch.delenv(live_view.ENV, raising=False)
    live, factory, clock = _service(P1S, CORE)
    a, b = live.join("p1s", "anna"), live.join("p1s", "bo")
    assert a.feed is b.feed and live.busy() == 1
    pic = await _first(live, a)
    assert pic[:2] == b"\xff\xd8" and factory.controls["p1s"].live_opened == 1  # the printer sees one stream
    live.leave(a)
    live.leave(b)
    live.sweep()
    assert "p1s" in live.feeds and live.busy() == 0  # it lingers...
    clock.now += 15
    live.sweep()
    assert "p1s" not in live.feeds  # ...and stops 15 s after the last viewer
    await asyncio.sleep(0.05)
    assert factory.controls["p1s"].live_opened == 0
    with pytest.raises(Refused) as exc:
        live.join("core", "anna")  # Prusa: no live view
    assert exc.value.key == "camera.err.unsupported"
    await live.close()


@pytest.mark.anyio
async def test_the_limits_per_server_and_per_session(monkeypatch):
    monkeypatch.delenv(live_view.ENV, raising=False)
    live, _, _ = _service(P1S, X1C, H2S, limit="2")
    live.join("p1s", "anna")
    live.join("x1c", "anna")
    with pytest.raises(Refused) as exc:
        live.join("h2s", "anna")
    assert exc.value.key == "camera.live.session" and exc.value.params == {"n": 2}
    with pytest.raises(Refused) as exc:
        live.join("h2s", "bo")
    assert exc.value.key == "camera.live.busy" and exc.value.params == {"used": 2, "limit": 2}
    live.join("p1s", "bo")  # a camera already live costs nothing more
    await live.close()


@pytest.mark.anyio
async def test_with_login_off_only_the_limit_for_the_server_holds(monkeypatch):
    """Kvalitet 2, LOW 1: with login off every device behind one NAT, proxy or Docker Desktop has the same address,
    so a limit per address would be 2 for the whole farm. No key: no limit per session."""
    monkeypatch.delenv(live_view.ENV, raising=False)
    live, _, _ = _service(P1S, X1C, H2S, limit="3")
    viewers = [live.join(pid, None) for pid in ("p1s", "x1c", "h2s")]
    assert live.sessions == {} and live.busy() == 3
    live.leave(viewers.pop())
    for v in viewers:
        live.leave(v)
    assert live.sessions == {}
    await live.close()


@pytest.mark.anyio
async def test_the_state_and_the_stream_agree_about_a_lingering_feed(monkeypatch):
    """Kvalitet 2, NIT 1: one helper decides for both. A camera whose last viewer left still counts as free only
    while there is room; when the limit is full, both say busy."""
    monkeypatch.delenv(live_view.ENV, raising=False)
    limit = {"v": "1"}
    manager, factory = _manager(P1S, X1C)
    live = LiveService(manager, CameraService(manager), stored_limit=lambda: limit["v"], clock=Clock(), retry_s=0.0)
    a = live.join("p1s", "anna")
    live.leave(a)  # camera X lingers
    live.join("x1c", "bo")  # camera Y is watched; X gives way
    assert live.refusal("p1s", "anna").key == "camera.live.busy"
    await live.close()

    limit["v"] = "2"
    live = LiveService(manager, CameraService(manager), stored_limit=lambda: limit["v"], clock=Clock(), retry_s=0.0)
    a = live.join("p1s", "anna")
    live.join("x1c", "bo")
    live.leave(a)  # X lingers beside a live Y...
    limit["v"] = "1"
    live.forget_limit()  # ...and the limit is lowered to 1
    assert "p1s" in live.feeds and live.feeds["p1s"].viewers == 0
    refused = live.refusal("p1s", "anna")
    assert refused is not None and refused.key == "camera.live.busy"
    with pytest.raises(Refused) as exc:
        live.join("p1s", "anna")
    assert exc.value.key == refused.key
    await live.close()


@pytest.mark.anyio
async def test_a_lingering_feed_gives_way_to_another_camera(monkeypatch):
    monkeypatch.delenv(live_view.ENV, raising=False)
    live, _, _ = _service(P1S, X1C, limit="1")
    v = live.join("p1s", "anna")
    live.leave(v)
    live.join("x1c", "anna")  # within the 15 s: p1s stops at once instead
    assert list(live.feeds) == ["x1c"]
    await live.close()


@pytest.mark.anyio
async def test_a_view_ends_by_itself_after_its_time(monkeypatch):
    monkeypatch.delenv(live_view.ENV, raising=False)
    live, _, clock = _service(P1S, view_s=300.0)
    v = live.join("p1s", "anna")
    n = 0
    async for _ in live.pictures(v):
        n += 1
        clock.now += 120
    assert n == 3  # 0, 120 and 240 s; at 360 s the view has ended
    await live.close()


@pytest.mark.anyio
async def test_a_camera_that_fails_ends_the_view_and_says_why(monkeypatch):
    monkeypatch.delenv(live_view.ENV, raising=False)
    live, factory, _ = _service(P1S, first_picture_s=0.5)
    factory.controls["p1s"].reachable = False
    v = live.join("p1s", "anna")
    assert [p async for p in live.pictures(v)] == []
    assert live.error("p1s") == "camera.err.unreachable"
    await live.close()


def test_the_limit_from_the_environment_the_saved_row_or_the_machine(monkeypatch):
    live, _, _ = _service(P1S, limit="3")
    monkeypatch.delenv(live_view.ENV, raising=False)
    assert live.limit() == 3 and live.limit_source() == "saved"
    monkeypatch.setenv(live_view.ENV, "0")
    live.forget_limit()
    assert live.limit() == 0 and live.limit_source() == "env" and not live.available("p1s")
    monkeypatch.setenv(live_view.ENV, "lots")  # not a number: as if unset
    live.forget_limit()
    assert live.limit() == 3
    assert [live_view.parse_limit(x) for x in ("4", " 1 ", "65", "-1", "")] == [4, 1, None, None, None]


def test_a_raspberry_pi_gets_two_by_default(monkeypatch, tmp_path):
    info = tmp_path / "cpuinfo"
    info.write_text("Model\t\t: Raspberry Pi 5 Model B Rev 1.1\n")
    real = live_view.Path
    monkeypatch.setattr(live_view, "Path", lambda p: real(info) if p == "/proc/cpuinfo" else real(tmp_path / "no"))
    monkeypatch.setattr(live_view, "_DEFAULT", {})
    assert live_view.default_limit() == 2
    monkeypatch.setattr(live_view, "_DEFAULT", {})
    info.write_text("model name\t: AMD EPYC\n")
    assert live_view.default_limit() == 6
    monkeypatch.setattr(live_view, "_DEFAULT", {})


# --- the web ---------------------------------------------------------------------------------------------------
def _app(tmp_path, ro=False):
    svc = Services(str(tmp_path / "db.sqlite3"))
    manager, factory = _manager(dataclasses.replace(P1S, read_only=ro), CORE)
    access = AccessPolicy(svc.auth, mode="remote")
    return svc, factory, TestClient(create_app(manager, svc.auth, svc.repo, access=access))


def test_the_live_view_is_mjpeg_and_ends_by_itself(tmp_path, monkeypatch):
    monkeypatch.delenv(live_view.ENV, raising=False)
    monkeypatch.setattr(live_view, "VIEW_S", 0.6)
    svc, factory, c = _app(tmp_path)
    with c:
        login(c)
        tile = {t["id"]: t for t in c.get("/api/wall").json()["tiles"]}
        assert tile["p1s"]["live"] is True and tile["core"]["live"] is False
        assert tile["p1s"]["live_untried"] is False  # a simulator: nothing to try
        r = c.get("/api/printers/p1s/live")
        assert r.status_code == 200 and r.headers["content-type"] == "multipart/x-mixed-replace; boundary=frame"
        assert r.headers["cache-control"] == "no-store"
        parts = r.content.split(b"--frame\r\n")[1:]
        assert parts and all(p.startswith(b"Content-Type: image/jpeg\r\nContent-Length: ") for p in parts)
        assert b"\r\n\r\n\xff\xd8" in parts[0]
        st = c.get("/api/printers/p1s/live/state").json()
        assert st["live"] is True and st["limit"] == 6 and st["reason"] is None
        r = c.get("/api/printers/core/live")
        assert r.status_code == 503 and r.json()["error"] == "camera.err.unsupported"
        assert c.get("/api/printers/nope/live").status_code == 404


def test_never_for_a_read_only_printer(tmp_path):
    svc, factory, c = _app(tmp_path, ro=True)
    with c:
        login(c)
        assert c.get("/api/printers/p1s/live").json()["error"] == "camera.err.unsupported"
        assert c.get("/printers/p1s/camera").status_code == 404
        assert factory.controls["p1s"].live_opened == 0


def test_the_camera_window_is_an_ordinary_page(tmp_path):
    svc, factory, c = _app(tmp_path)
    with c:
        assert c.get("/printers/p1s/camera", follow_redirects=False).status_code in (302, 303, 401)
        login(c)
        page = c.get("/printers/p1s/camera")
        assert page.status_code == 200 and "Content-Security-Policy" in page.headers
        assert 'data-pid="p1s"' in page.text and 'data-live="1"' in page.text and "camera_window.js" in page.text
        assert "<script>" not in page.text  # no inline script: the CSP stays as it is
        brief = c.get("/api/printers/p1s/brief").json()
        assert brief["name"] == P1S.name and brief["state"] and "cls" in brief
        assert c.get("/printers/core/camera").status_code == 404


def test_the_add_on_row_sets_the_limit(tmp_path, monkeypatch):
    monkeypatch.delenv(live_view.ENV, raising=False)
    svc, factory, c = _app(tmp_path)
    with c:
        login(c)
        page = c.get("/admin/addons").text
        assert "Live views at once" in page and 'placeholder="6"' in page
        r = c.post("/admin/addons/camera-streams", data={"csrf": csrf_of(page), "streams": "99"})
        assert r.status_code == 400 and "Write a whole number from 0 to 64." in r.text
        r = c.post("/admin/addons/camera-streams", data={"csrf": csrf_of(page), "streams": "0"}, follow_redirects=False)
        assert r.status_code == 303
        st = c.get("/api/printers/p1s/live/state").json()
        assert st["live"] is False and st["reason"] == "camera.live.off" and "turned off" in st["text"]
        assert c.get("/api/printers/p1s/live").status_code == 503
        row = svc.db.one("SELECT value, updated_by FROM settings WHERE key = 'camera_streams'")
        assert row["value"] == "0" and row["updated_by"] == "admin"
        monkeypatch.setenv(live_view.ENV, "6")
        page = c.get("/admin/addons").text
        assert "Set by PRINTFARM_CAMERA_STREAMS on the server: 6." in page


# --- X1, H2, P2S: through the RTSP proxy with ffmpeg --------------------------------------------------------------
FFMPEG_LIVE = FFMPEG.replace('''assert f.read(1) == b"$"
f.read(1)
n = int.from_bytes(f.read(2), "big")
sys.stdout.buffer.write(f.read(n))
''', '''assert f.read(1) == b"$"
f.read(1)
n = int.from_bytes(f.read(2), "big")
pic = f.read(n)
for _ in range(3):  # three pictures in ffmpeg's multipart format, then the stream ends
    sys.stdout.buffer.write(b"--ffmpeg\\r\\nContent-type: image/jpeg\\r\\nContent-length: %d\\r\\n\\r\\n" % len(pic) + pic + b"\\r\\n")
sys.stdout.buffer.flush()
''')


@pytest.mark.anyio
async def test_the_rtsps_stream_comes_through_the_proxy_and_ffmpeg_never_sees_the_code(tmp_path, monkeypatch):
    ctx, fp = _cert(tmp_path)
    printer = Printer("digest")
    server = await asyncio.start_server(printer.handle, "127.0.0.1", 0, ssl=ctx)
    printer.port = server.sockets[0].getsockname()[1]
    ff = tmp_path / "ffmpeg"
    ff.write_text(FFMPEG_LIVE.replace("PYTHON", sys.executable))
    ff.chmod(0o755)
    monkeypatch.setenv("PRINTFARM_FFMPEG", str(ff))
    monkeypatch.setenv("ARGV_FILE", str(tmp_path / "argv"))
    cfg = dataclasses.replace(P1S, model="X1C", transport="bambu_lan", host="127.0.0.1", serial="01P00TEST")
    a = BambuLanAdapter(cfg, CODE, Store(fp))
    a.camera_port_rtsps = printer.port
    assert a.camera_live_missing() is None
    got = []
    async with server:
        with pytest.raises(CameraError) as exc:
            async for pic in a.camera_live(1280, 5.0):
                got.append(pic)
    assert got == [JPEG] * 3 and str(exc.value) == "camera.err.unreachable"  # the stream ended: tried again later
    argv = (tmp_path / "argv").read_text()
    assert CODE not in argv and "bblp" not in argv and "rtsps://" not in argv and "mpjpeg" in argv
    monkeypatch.setenv("PRINTFARM_FFMPEG", str(tmp_path / "missing"))
    assert a.camera_live_missing() == "camera.err.no_ffmpeg"
    p1s = BambuLanAdapter(dataclasses.replace(cfg, model="P1S"), CODE, Store(fp))
    assert p1s.camera_live_missing() is None  # port 6000: no ffmpeg needed


def test_with_login_off_two_devices_behind_one_address_are_not_one_session(tmp_path, monkeypatch):
    """Kvalitet 2, LOW 1: with no login, views are not counted per address (every device behind one NAT or
    proxy has the same one); a signed-in view is counted per login."""
    monkeypatch.delenv(live_view.ENV, raising=False)
    monkeypatch.setattr(live_view, "VIEW_S", 0.3)
    keys = []
    join = LiveService.join
    monkeypatch.setattr(LiveService, "join", lambda self, pid, key, **kw: keys.append(key) or join(self, pid, key, **kw))
    svc = Services(str(tmp_path / "db.sqlite3"))
    manager, _ = _manager(P1S, X1C, H2S)
    access = AccessPolicy(svc.auth, mode="remote", local_nets=["10.0.0.0/8"])  # no login on the local network
    app = create_app(manager, svc.auth, svc.repo, access=access)
    with TestClient(app, client=("10.0.0.5", 50000)) as one, TestClient(app, client=("10.0.0.5", 50001)) as two:
        for c, pid in ((one, "p1s"), (one, "x1c"), (two, "h2s")):
            assert c.get(f"/api/printers/{pid}/live/state").json()["reason"] is None
            assert c.get(f"/api/printers/{pid}/live").status_code == 200
    assert keys == [None, None, None]
    keys.clear()
    with TestClient(create_app(manager, svc.auth, svc.repo, access=AccessPolicy(svc.auth, mode="remote"))) as c:
        login(c)
        assert c.get("/api/printers/p1s/live").status_code == 200
    assert len(keys) == 1 and keys[0]  # signed in: counted per login


@pytest.mark.anyio
async def test_live_waits_for_a_still_from_the_same_camera_and_a_still_meanwhile_is_the_live_picture(monkeypatch):
    """Tried on a P2S (2026-12-20): Live pressed while the still picture was still being fetched gave the stream
    no picture. One connection to a camera at a time; once live, a still is the newest live picture."""
    monkeypatch.delenv(live_view.ENV, raising=False)
    live, factory, _ = _service(P1S)
    adapter = live.manager.adapters["p1s"]
    open_now, overlaps, snaps = [0], [], [0]
    real_live = adapter.camera_live

    async def slow_snapshot():
        snaps[0] += 1
        open_now[0] += 1
        await asyncio.sleep(0.3)
        open_now[0] -= 1
        return b"\xff\xd8still", "image/jpeg"

    async def counted_live(width, fps):
        overlaps.append(open_now[0])
        async for pic in real_live(width, fps):
            yield pic

    monkeypatch.setattr(adapter, "camera_snapshot", slow_snapshot)
    monkeypatch.setattr(adapter, "camera_live", counted_live)
    still = asyncio.ensure_future(live.camera.snapshot("p1s"))
    await asyncio.sleep(0.05)  # the still is being fetched...
    v = live.join("p1s", "anna")  # ...when Live is pressed
    pic = await _first(live, v)
    assert (await still).data == b"\xff\xd8still"
    assert overlaps == [0]  # the stream opened only after the still was done
    live.camera._cache.clear()
    again = await live.camera.snapshot("p1s")
    assert again.data[:2] == b"\xff\xd8" and again.data != b"\xff\xd8still" and snaps[0] == 1  # the live picture
    assert pic[:2] == b"\xff\xd8"
    live.leave(v)
    await live.close()


@pytest.mark.anyio
async def test_the_smaller_view_for_remote_sign_ins_and_phones(monkeypatch):
    """640 px at 2 pictures/s while only small views watch; a full-size viewer makes the camera be read full size,
    and a small view of it still gets no more than 2 pictures a second."""
    monkeypatch.delenv(live_view.ENV, raising=False)
    manager, factory = _manager(P1S)
    live = LiveService(manager, CameraService(manager), clock=time.monotonic, retry_s=0.0)  # real time: the pace
    asked = factory.controls["p1s"].live_asked
    phone = live.join("p1s", "anna", small=True)
    await _first(live, phone)
    assert asked == [(live_view.SMALL_WIDTH, live_view.SMALL_FPS)]
    desk = live.join("p1s", "bo")
    assert not desk.feed.small and desk.feed is phone.feed
    for _ in range(50):  # the small stream starts again full size
        if len(asked) == 2:
            break
        await asyncio.sleep(0.02)
    assert asked[-1] == (live_view.WIDTH, live_view.FPS) and factory.controls["p1s"].live_opened == 1

    async def times(v, n):
        out = []
        async for _ in live.pictures(v):
            out.append(time.monotonic())
            if len(out) >= n:
                return out
        return out

    full, small = await asyncio.gather(times(desk, 8), times(phone, 3))
    assert len(full) == 8 and len(small) == 3
    assert all(b - a >= 0.9 / live_view.SMALL_FPS - 0.02 for a, b in zip(small, small[1:]))
    assert (full[-1] - full[0]) / 7 < 0.35  # the full view keeps about 5 a second
    live.leave(phone)
    live.leave(desk)
    await live.close()


def test_width_and_pace_are_settings(monkeypatch, caplog):
    assert live_view.parse_size("1280x5") == (1280, 5.0) and live_view.parse_size(" 960 X 2.5 ") == (960, 2.5)
    for bad in ("", "1280", "x5", "100x5", "4000x5", "1280x0", "1280x30", "wide"):
        assert live_view.parse_size(bad) is None, bad
    monkeypatch.delenv(live_view.SIZE_ENV, raising=False)
    monkeypatch.delenv(live_view.SMALL_SIZE_ENV, raising=False)
    assert live_view.sizes() == {"full": (1280, 5.0), "small": (640, 2.0)}
    monkeypatch.setenv(live_view.SIZE_ENV, "1920x8")
    monkeypatch.setenv(live_view.SMALL_SIZE_ENV, "nonsense")
    live_view._WARNED.clear()
    with caplog.at_level("WARNING"):
        assert live_view.sizes() == {"full": (1920, 8.0), "small": (640, 2.0)}
        live_view.sizes()
    assert sum(live_view.SMALL_SIZE_ENV in r.getMessage() for r in caplog.records) == 1  # logged once


@pytest.mark.anyio
async def test_the_camera_is_read_at_the_set_size(monkeypatch):
    monkeypatch.delenv(live_view.ENV, raising=False)
    monkeypatch.setenv(live_view.SIZE_ENV, "960x3")
    monkeypatch.setenv(live_view.SMALL_SIZE_ENV, "480x1")
    live, factory, _ = _service(P1S, X1C)
    a = live.join("p1s", "anna")
    b = live.join("x1c", "anna", small=True)
    await _first(live, a)
    await _first(live, b)
    assert factory.controls["p1s"].live_asked == [(960, 3.0)] and factory.controls["x1c"].live_asked == [(480, 1.0)]
    await live.close()


def test_the_add_on_row_shows_the_sizes(tmp_path, monkeypatch):
    monkeypatch.delenv(live_view.ENV, raising=False)
    monkeypatch.setenv(live_view.SIZE_ENV, "1024x4")
    monkeypatch.delenv(live_view.SMALL_SIZE_ENV, raising=False)
    svc, factory, c = _app(tmp_path)
    with c:
        login(c)
        html = c.get("/admin/addons").text
        assert "Live: 1024 px, 4 pictures a second" in html and "640 px, 2 a second" in html


@pytest.mark.anyio
async def test_a_rejected_login_is_named_for_the_still_and_live_view(monkeypatch):
    """The camera takes the printer's access code: when the printer rejected it, say so, not "not answering"."""
    from app.domain.status import Connection
    monkeypatch.delenv(live_view.ENV, raising=False)
    live, _, _ = _service(P1S)
    live.manager.snapshot("p1s").set_connection(Connection.AUTH_FAILED)
    snap = await live.camera.snapshot("p1s")
    assert snap.error == "camera.err.auth" and snap.data is None
    with pytest.raises(Refused) as exc:
        live.join("p1s", "anna")
    assert exc.value.key == "camera.err.auth"
    import json
    from pathlib import Path
    en = json.loads((Path(__file__).resolve().parents[1] / "app/web/i18n/en.json").read_text())
    assert "Edit printer" in en["camera.err.auth"] and "Login rejected" in en["camera.err.auth"]
    await live.close()


@pytest.mark.anyio
async def test_the_restart_from_small_to_full_never_has_two_camera_connections(monkeypatch):
    """Kvalitet 2, L1: the small stream is closed (a slow close, as ffmpeg's kill and wait) before the full one
    opens."""
    monkeypatch.delenv(live_view.ENV, raising=False)
    live, factory, _ = _service(P1S)
    adapter = live.manager.adapters["p1s"]
    opened, most = [0], [0]

    async def slow_close_live(width, fps):
        opened[0] += 1
        most[0] = max(most[0], opened[0])
        try:
            while True:
                yield b"\xff\xd8" + bytes([width % 256]) + b"\xff\xd9"
                await asyncio.sleep(0.02)
        finally:
            await asyncio.sleep(0.05)
            opened[0] -= 1

    monkeypatch.setattr(adapter, "camera_live", slow_close_live)
    phone = live.join("p1s", "anna", small=True)
    await _first(live, phone)
    desk = live.join("p1s", "bo")  # the stream starts again full size
    await _first(live, desk)
    for _ in range(20):
        await asyncio.sleep(0.02)
    assert most[0] == 1 and opened[0] == 1
    live.leave(phone)
    live.leave(desk)
    await live.close()
    await asyncio.sleep(0.1)
    assert opened[0] == 0


def test_a_remote_sign_in_gets_the_small_view_and_a_local_one_only_when_asked(tmp_path, monkeypatch):
    """Kvalitet 2, L2: the server gives the small view to every sign-in from outside the local network, whatever
    the page asks; on the local network only ``small=1`` gives it."""
    monkeypatch.delenv(live_view.ENV, raising=False)
    monkeypatch.setattr(live_view, "VIEW_S", 0.3)
    asked = []
    join = LiveService.join
    monkeypatch.setattr(LiveService, "join",
                        lambda self, pid, key, small=False: asked.append(small) or join(self, pid, key, small))
    svc = Services(str(tmp_path / "db.sqlite3"))
    manager, _ = _manager(P1S)
    access = AccessPolicy(svc.auth, mode="remote", local_nets=["10.0.0.0/8"])
    app = create_app(manager, svc.auth, svc.repo, access=access)
    with TestClient(app, client=("203.0.113.9", 50000)) as remote:
        login(remote)
        for q in ("", "?small=0", "?small=1"):
            assert remote.get(f"/api/printers/p1s/live{q}").status_code == 200
    assert asked == [True, True, True]
    asked.clear()
    with TestClient(app, client=("10.0.0.5", 50001)) as local:
        for q in ("", "?small=0", "?small=1"):
            assert local.get(f"/api/printers/p1s/live{q}").status_code == 200
    assert asked == [False, False, True]
