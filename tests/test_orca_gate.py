"""The gate in front of the full OrcaSlicer (docs/design/orca-gui.md, B1): app/orca_gate.py and app/web/orca.py."""
import asyncio
import ssl
from pathlib import Path

import pytest

from app import orca_gate as og

KEY = "k" * 32
pytestmark = pytest.mark.anyio


# --- the pure parts --------------------------------------------------------------------------
def _head(*lines: str) -> og.Head:
    return og.parse_head(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))


def test_requests_that_can_be_read_two_ways_are_refused():
    ok = _head("POST /x HTTP/1.1", "Host: farm:8443", "Content-Length: 3")
    assert og.request_parts(ok) == ("POST", "/x", 3)
    for bad in (("GET /x HTTP/1.1", "Host: a", "Transfer-Encoding: chunked"),
                ("GET /x HTTP/1.1", "Host: a", "Content-Length: 1", "Content-Length: 2"),
                ("GET /x HTTP/1.1", "Host: a", "Content-Length: -1"),
                ("GET /x HTTP/1.1",),  # no Host
                ("GET /x HTTP/1.1", "Host: a", "Host: b"),
                ("GET http://other/x HTTP/1.1", "Host: a"),
                ("CONNECT /x HTTP/1.1", "Host: a"),
                ("GET /x HTTP/2", "Host: a")):
        with pytest.raises(og.BadRequest):
            og.request_parts(_head(*bad))
    for raw in (b"GET / HTTP/1.1\r\nHost: a\r\n folded: x\r\n\r\n", b"GET / HTTP/1.1\r\nHost : a\r\n\r\n",
                b"GET / HTTP/1.1\r\nHost: a\nX: y\r\n\r\n", b"GET / HTTP/1.1\r\nno-colon\r\n\r\n"):
        with pytest.raises(og.BadRequest):
            og.parse_head(raw)


def test_no_cookie_goes_in_and_none_comes_out():
    """The app's session cookie lives on the same host name. OrcaSlicer must never see it or set one."""
    req = _head("GET /a HTTP/1.1", "Host: farm:8443", "Cookie: pf_session=secret; pf_orca_gate=g", "Accept: */*",
                "X-Forwarded-For: 1.2.3.4", "Connection: keep-alive", "Upgrade: h2c")
    out = og.upstream_head(req, "10.0.0.5").decode()
    assert "secret" not in out and "Cookie" not in out and "1.2.3.4" not in out and "h2c" not in out
    assert "Connection: close" in out and "X-Forwarded-For: 10.0.0.5" in out and "Accept: */*" in out
    ws = _head("GET /ws HTTP/1.1", "Host: farm:8443", "Connection: keep-alive, Upgrade", "Upgrade: websocket",
               "Sec-WebSocket-Key: abc", "Cookie: pf_session=secret")
    out = og.upstream_head(ws, "10.0.0.5").decode()
    assert "Upgrade: websocket" in out and "Connection: Upgrade" in out and "secret" not in out
    resp = _head("HTTP/1.1 200 OK", "Set-Cookie: pf_session=evil", "Strict-Transport-Security: max-age=9",
                 "Clear-Site-Data: \"cookies\"", "Alt-Svc: h3=\":443\"", "Content-Type: text/html", "Connection: keep-alive")
    out, upgraded = og.client_head(resp)
    text = out.decode()
    assert not upgraded and "evil" not in text and "Strict-Transport" not in text and "Clear-Site" not in text
    assert "Alt-Svc" not in text and "Content-Type: text/html" in text and "Connection: close" in text
    out, upgraded = og.client_head(_head("HTTP/1.1 101 Switching Protocols", "Upgrade: websocket", "Connection: Upgrade",
                                         "Set-Cookie: a=b"))
    assert upgraded and b"Connection: Upgrade" in out and b"Set-Cookie" not in out
    with pytest.raises(og.BadRequest):
        og.client_head(_head("garbage"))


def test_requests_from_another_site_are_refused_but_the_page_can_be_opened():
    h = lambda *x: _head("GET / HTTP/1.1", "Host: farm:8443", *x)  # noqa: E731
    assert og.same_origin(h("Origin: https://farm:8443"))
    assert not og.same_origin(h("Origin: https://evil.example"))
    assert not og.same_origin(h("Origin: http://farm:8443"))
    assert not og.same_origin(h("Origin: null"))
    assert og.same_origin(h())  # a bookmark, curl
    assert og.same_origin(h("Sec-Fetch-Site: same-origin"))
    assert og.same_origin(h("Sec-Fetch-Site: cross-site", "Sec-Fetch-Mode: navigate"))  # the link from the app
    assert not og.same_origin(h("Sec-Fetch-Site: cross-site", "Sec-Fetch-Mode: no-cors"))
    assert not og.same_origin(h("Sec-Fetch-Site: cross-site", "Sec-Fetch-Mode: navigate"), "POST")


def test_the_gate_needs_a_long_key():
    with pytest.raises(SystemExit) as e:
        og.GateConfig.from_env({})
    assert "PRINTFARM_ORCA_GATE_KEY" in str(e.value)
    with pytest.raises(SystemExit):
        og.GateConfig.from_env({"PRINTFARM_ORCA_GATE_KEY": "short"})
    cfg = og.GateConfig.from_env({"PRINTFARM_ORCA_GATE_KEY": KEY, "ORCA_GATE_UPSTREAM": "o:3000"})
    assert cfg.upstream == ("o", 3000) and cfg.listen == ("0.0.0.0", 8443) and cfg.app_url == "http://printfarm:8000"


def test_certificate_is_made_once_and_renewed_before_it_runs_out(tmp_path):
    import datetime
    cert, key, made = og.ensure_certificate(tmp_path, ["farm.lan", "10.1.2.3"])
    assert made and (key.stat().st_mode & 0o777) == 0o600
    before = cert.read_bytes()
    assert og.ensure_certificate(tmp_path, [])[2] is False and cert.read_bytes() == before
    later = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=og.CERT_DAYS - 10)
    assert og.ensure_certificate(tmp_path, [], now=later)[2] is True and cert.read_bytes() != before
    og.tls_context(cert, key)  # loads


# --- the gate against a stand-in for OrcaSlicer ------------------------------------------------
class _Farm:
    """A gate on a free port, a stand-in for OrcaSlicer behind it, and a stand-in for the app."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.seen: list = []
        self.good = {"t1": {"ok": True, "ref": "s:abc", "user": "kari"}, "t2": {"ok": True, "ref": "a:dev1", "user": "device:dev1"}}
        self.alive = {"s:abc"}
        self.app_down = False

    async def start(self) -> None:
        async def upstream(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
            raw = await r.readuntil(b"\r\n\r\n")
            head = og.parse_head(raw)
            self.seen.append(raw.decode("latin-1"))
            if og.is_upgrade(head):
                w.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n\r\n")
                while True:
                    data = await r.read(100)
                    if not data:
                        break
                    w.write(data.upper())
                    await w.drain()
            else:
                n = int(head.get("content-length") or 0)
                body = await r.readexactly(n) if n else b""
                out = b"hello " + body
                w.write(b"HTTP/1.1 200 OK\r\nSet-Cookie: pf_session=evil\r\nContent-Length: %d\r\n\r\n" % len(out) + out)
            await w.drain()
            w.close()
        self.up = await asyncio.start_server(upstream, "127.0.0.1", 0)
        cert, key, _ = og.ensure_certificate(self.tmp, [])
        cfg = og.GateConfig(key=KEY, upstream=("127.0.0.1", self.up.sockets[0].getsockname()[1]), data=self.tmp)
        self.gate = og.Gate(cfg)

        async def ask(path: str, body: dict) -> dict:
            if self.app_down:
                raise OSError("down")
            if path.endswith("/redeem"):
                return self.good.pop(body["ticket"], {"ok": False})
            return {"alive": [r for r in body["refs"] if r in self.alive]}
        self.gate.ask = ask  # type: ignore[method-assign]
        self.server = await asyncio.start_server(self.gate.handle, "127.0.0.1", 0, ssl=og.tls_context(cert, key),
                                                 limit=og.MAX_HEAD)
        self.port = self.server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        for s in (self.server, self.up):
            s.close()

    async def open(self):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return await asyncio.open_connection("127.0.0.1", self.port, ssl=ctx)

    async def request(self, text: str, body: bytes = b"") -> str:
        r, w = await self.open()
        w.write(text.encode("latin-1") + body)
        await w.drain()
        out = await asyncio.wait_for(r.read(-1), 5)
        w.close()
        return out.decode("utf-8", "replace")

    async def enter(self, ticket: str) -> str:
        out = await self.request(f"GET /__printfarm/enter?ticket={ticket} HTTP/1.1\r\nHost: farm:8443\r\n\r\n")
        assert out.startswith("HTTP/1.1 303"), out
        line = next(x for x in out.split("\r\n") if x.startswith("Set-Cookie: "))
        assert "Secure" in line and "HttpOnly" in line and "SameSite=Lax" in line and "Location: /\r\n" in out
        return line.split(": ", 1)[1].split(";")[0]


@pytest.fixture
async def farm(tmp_path):
    f = _Farm(tmp_path)
    await f.start()
    yield f
    await f.stop()


async def test_without_a_ticket_nothing_reaches_orcaslicer(farm):
    out = await farm.request("GET / HTTP/1.1\r\nHost: farm:8443\r\n\r\n")
    assert out.startswith("HTTP/1.1 403") and "Open OrcaSlicer from printfarm" in out
    out = await farm.request("GET / HTTP/1.1\r\nHost: farm:8443\r\nCookie: pf_orca_gate=guess\r\n\r\n")
    assert out.startswith("HTTP/1.1 403")
    out = await farm.request("GET /__printfarm/enter?ticket=wrong HTTP/1.1\r\nHost: farm:8443\r\n\r\n")
    assert out.startswith("HTTP/1.1 403") and "Set-Cookie" not in out
    out = await farm.request("GET /__printfarm/other HTTP/1.1\r\nHost: farm:8443\r\n\r\n")
    assert out.startswith("HTTP/1.1 404")
    out = await farm.request("GET / HTTP/1.1\r\nHost: farm:8443\r\nTransfer-Encoding: chunked\r\n\r\n")
    assert out.startswith("HTTP/1.1 411")
    assert farm.seen == []
    assert (await farm.request("GET /__printfarm/health HTTP/1.1\r\nHost: x\r\n\r\n")).startswith("HTTP/1.1 200")


async def test_a_ticket_works_once_and_the_session_reaches_orcaslicer_without_cookies(farm):
    cookie = await farm.enter("t1")
    out = await farm.request("GET /__printfarm/enter?ticket=t1 HTTP/1.1\r\nHost: farm:8443\r\n\r\n")
    assert out.startswith("HTTP/1.1 403")  # used
    out = await farm.request(f"POST /save HTTP/1.1\r\nHost: farm:8443\r\nCookie: pf_session=secret; {cookie}\r\n"
                             "Origin: https://farm:8443\r\nContent-Length: 5\r\n\r\n", b"world")
    assert out.startswith("HTTP/1.1 200") and out.endswith("hello world")
    assert "Set-Cookie" not in out and "evil" not in out and "Connection: close" in out
    assert len(farm.seen) == 1 and "secret" not in farm.seen[0] and "Cookie" not in farm.seen[0]
    assert "Connection: close" in farm.seen[0] and "X-Forwarded-Proto: https" in farm.seen[0]
    out = await farm.request(f"POST /save HTTP/1.1\r\nHost: farm:8443\r\nCookie: {cookie}\r\n"
                             "Origin: https://evil.example\r\nContent-Length: 0\r\n\r\n")
    assert out.startswith("HTTP/1.1 403") and len(farm.seen) == 1


async def test_websocket_passes_and_is_cut_when_the_account_is_logged_out(farm):
    cookie = await farm.enter("t1")
    anon = await farm.enter("t2")
    r, w = await farm.open()
    w.write(f"GET /ws HTTP/1.1\r\nHost: farm:8443\r\nCookie: {cookie}\r\nOrigin: https://farm:8443\r\n"
            "Connection: Upgrade\r\nUpgrade: websocket\r\n\r\n".encode())
    head = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 5)
    assert head.startswith(b"HTTP/1.1 101")
    w.write(b"ping")
    await w.drain()
    assert await asyncio.wait_for(r.readexactly(4), 5) == b"PING"
    await farm.gate.recheck_once()  # still logged in
    w.write(b"more")
    await w.drain()
    assert await asyncio.wait_for(r.readexactly(4), 5) == b"MORE"
    farm.alive.clear()  # logged out in the app
    await farm.gate.recheck_once()
    assert await asyncio.wait_for(r.read(10), 5) == b""  # the gate closed it
    out = await farm.request(f"GET / HTTP/1.1\r\nHost: farm:8443\r\nCookie: {cookie}\r\n\r\n")
    assert out.startswith("HTTP/1.1 403")
    out = await farm.request(f"GET / HTTP/1.1\r\nHost: farm:8443\r\nCookie: {anon}\r\n\r\n")
    assert out.startswith("HTTP/1.1 200")  # a device without login has nothing to log out of
    w.close()


async def test_named_sessions_end_when_the_app_stays_silent_and_all_end_with_time(farm):
    now = [1000.0]
    farm.gate.clock = lambda: now[0]
    named, anon = await farm.enter("t1"), await farm.enter("t2")
    farm.app_down = True
    for _ in range(og.RECHECK_FAILS - 1):
        await farm.gate.recheck_once()
    assert len(farm.gate.sessions) == 2
    await farm.gate.recheck_once()
    assert [s.ref for s in farm.gate.sessions.values()] == ["a:dev1"]
    assert (await farm.request(f"GET / HTTP/1.1\r\nHost: f\r\nCookie: {named}\r\n\r\n")).startswith("HTTP/1.1 403")
    now[0] += og.SESSION_TTL_S + 1
    assert (await farm.request(f"GET / HTTP/1.1\r\nHost: f\r\nCookie: {anon}\r\n\r\n")).startswith("HTTP/1.1 403")
    assert farm.gate.sessions == {}


# --- the app's side ------------------------------------------------------------------------------
def _app(tmp_path, mode="all"):
    from fastapi.testclient import TestClient
    from app.adapters.registry import AdapterFactory
    from app.domain.manager import StatusManager
    from app.web.access import AccessPolicy
    from app.web.app import create_app
    from tests.conftest import FAST, P1S, Services
    svc = Services(str(tmp_path / "db.sqlite3"))
    manager = StatusManager([P1S], AdapterFactory(), backoff=FAST, watchdog_interval_s=0.05)
    app = create_app(manager, svc.auth, svc.repo, access=AccessPolicy(svc.auth, mode=mode))
    # With nobody logging in, access from outside is kept off, so that case is a device on the local network.
    return svc, (TestClient(app, client=("10.0.0.42", 50000)) if mode == "off" else TestClient(app))


def test_open_makes_a_ticket_for_one_use_and_follows_the_login(tmp_path, monkeypatch):
    from tests.conftest import VIEWER_PW, login
    svc, client = _app(tmp_path)
    gate = {"X-Printfarm-Gate-Key": KEY}
    with client as c:
        login(c)
        assert c.get("/orca/open", follow_redirects=False).status_code == 404  # no key: the gate is off
        assert c.post("/internal/orca-gate/redeem", json={"ticket": "x"}, headers=gate).status_code == 404
        monkeypatch.setenv("PRINTFARM_ORCA_GATE_KEY", KEY)
        monkeypatch.setenv("PRINTFARM_ORCA_GATE_PORT", "9443")
        r = c.get("/orca/open", follow_redirects=False)
        assert r.status_code == 303
        loc = r.headers["location"]
        assert loc.startswith("https://testserver:9443/__printfarm/enter?ticket=")
        ticket = loc.split("ticket=")[1]
        assert c.post("/internal/orca-gate/redeem", json={"ticket": ticket}).status_code == 404  # no key given
        assert c.post("/internal/orca-gate/redeem", json={"ticket": ticket},
                      headers={"X-Printfarm-Gate-Key": "wrong" * 8}).status_code == 404
        ans = c.post("/internal/orca-gate/redeem", json={"ticket": ticket}, headers=gate).json()
        assert ans["ok"] is True and ans["user"] == "admin" and ans["ref"].startswith("s:")
        assert c.post("/internal/orca-gate/redeem", json={"ticket": ticket}, headers=gate).json() == {"ok": False}
        check = lambda: c.post("/internal/orca-gate/check", json={"refs": [ans["ref"], "s:nope", "a:x", 5]},  # noqa: E731
                               headers=gate).json()["alive"]
        assert check() == [ans["ref"]]
        assert "orca.open" in [r["action"] for r in svc.db.all("SELECT action FROM audit_log")]
        # a ticket made before logging out is worth nothing after
        late = c.get("/orca/open", follow_redirects=False).headers["location"].split("ticket=")[1]
        c.post("/logout", data={"csrf": __import__("tests.conftest", fromlist=["csrf_of"]).csrf_of(c.get("/admin/users").text)})
        assert check() == []
        assert c.post("/internal/orca-gate/redeem", json={"ticket": late}, headers=gate).json() == {"ok": False}
        assert c.get("/orca/open", follow_redirects=False).status_code in (303, 401) \
            and "/__printfarm/" not in c.get("/orca/open", follow_redirects=False).headers.get("location", "")
        login(c, "leser", VIEWER_PW)  # a viewer is not an operator
        assert c.get("/orca/open", follow_redirects=False).status_code == 403


def test_open_without_login_where_the_app_needs_none_and_tickets_run_out(tmp_path, monkeypatch):
    from app.web import orca
    monkeypatch.setenv("PRINTFARM_ORCA_GATE_KEY", KEY)
    svc, client = _app(tmp_path, mode="off")
    with client as c:
        loc = c.get("/orca/open", follow_redirects=False).headers["location"]
        assert loc.startswith("https://testserver:8443/")
        ans = c.post("/internal/orca-gate/redeem", json={"ticket": loc.split("ticket=")[1]},
                     headers={"X-Printfarm-Gate-Key": KEY}).json()
        assert ans["ok"] is True and ans["ref"].startswith("a:") and ans["user"].startswith("device:")
    now = [0.0]
    t = orca.Tickets(lambda: now[0])
    old = t.issue("a:x", "u")
    now[0] += orca.TICKET_TTL_S + 1
    assert t.redeem(old) is None and t.redeem("") is None and t.redeem("x" * 500) is None
    assert orca.host_name("[::1]:8000") == "[::1]" and orca.host_name("farm.lan:8100") == "farm.lan"
    assert orca.open_link(svc.db) == "/orca/open"
    monkeypatch.delenv("PRINTFARM_ORCA_GATE_KEY")
    assert orca.open_link(svc.db) == ""


# --- the exchange folder (B2) -------------------------------------------------------------------------
def test_exchange_folder_never_follows_links_and_lists_only_plain_files(tmp_path):
    import os
    from app.domain.orca_exchange import Exchange, project_name
    secret = tmp_path / "secret.key"
    secret.write_text("the app's own data")
    root = tmp_path / "exchange"
    root.mkdir()
    ex = Exchange(root, max_bytes=100)
    assert ex.status() == {"configured": True, "found": True, "writable": True, "waiting": 0}
    assert Exchange(None).status()["configured"] is False and Exchange(tmp_path / "missing").status()["found"] is False
    sliced = root / "sliced"
    (sliced / "good.gcode").write_text("G1")
    (sliced / "notes.txt").write_text("x")
    (sliced / ".hidden.gcode").write_text("x")
    (sliced / "empty.gcode").write_text("")
    (sliced / "big.gcode").write_text("x" * 101)
    (sliced / "sub").mkdir()
    (sliced / "sub" / "inner.gcode").write_text("x")
    os.symlink(secret, sliced / "link.gcode")
    os.mkfifo(sliced / "pipe.gcode")
    assert [i.name for i in ex.incoming()] == ["good.gcode"]
    dest = tmp_path / "out"
    assert ex.copy_out("good.gcode", dest).size == 2 and dest.read_text() == "G1"
    for bad in ("link.gcode", "pipe.gcode", "big.gcode", "../secret.key", "sub/inner.gcode", "notes.txt", ".hidden.gcode", "nope.gcode"):
        assert ex.copy_out(bad, tmp_path / "bad") is None, bad
    ex.remove_incoming("good.gcode")
    ex.remove_incoming("../secret.key")
    assert not (sliced / "good.gcode").exists() and secret.exists()
    # out: only the app's own names are written and removed, and a link in the way is replaced, not followed
    proj = tmp_path / "p.3mf"
    proj.write_text("project")
    name = project_name(7, "Kube (v2).stl", "CORE One", 0.4, "PETG")
    assert name == "job7-Kube_v2-CORE_One-0.4-PETG.3mf"
    to = root / "to-slice"
    (to / "mine.3mf").write_text("a person's file")
    (to / "job3-old-P1S-0.4-PLA.3mf").write_text("old")
    os.symlink(secret, to / name)
    ex.sync_projects({name: proj})
    assert (to / name).read_text() == "project" and not (to / name).is_symlink()
    assert secret.read_text() == "the app's own data"
    assert sorted(p.name for p in to.iterdir()) == [name, "mine.3mf"]
    ex.sync_projects({})
    assert sorted(p.name for p in to.iterdir()) == ["mine.3mf"]
    # the folders themselves replaced by links: nothing is read or written through them
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "x.gcode").write_text("G1")
    import shutil
    shutil.rmtree(sliced)
    shutil.rmtree(to)
    os.symlink(target, sliced)
    os.symlink(target, to)
    assert ex.incoming() == [] and ex.copy_out("x.gcode", tmp_path / "bad") is None
    ex.sync_projects({name: proj})
    assert sorted(p.name for p in target.iterdir()) == ["x.gcode"]
    assert ex.status()["writable"] is False


def test_file_page_lists_exported_files_and_use_this_file_makes_the_variant(tmp_path, monkeypatch):
    import time
    from fastapi.testclient import TestClient
    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.domain.status import PrintState
    from app.web.app import create_app
    from tests.fakes import files
    from tests.conftest import FAST, P1S, VIEWER_PW, Services, csrf_of, login
    from tests.test_manual_slicing import _failed_job, _offline_client
    root = tmp_path / "exchange"
    root.mkdir()
    monkeypatch.setenv("PRINTFARM_ORCA_EXCHANGE", str(root))
    svc = Services(str(tmp_path / "db.sqlite3"))
    factory = AdapterFactory()
    manager = StatusManager([P1S], factory, backoff=FAST, watchdog_interval_s=0.05)
    factory.controls["p1s"].set_initial(state=PrintState.IDLE, nozzle_diameter=0.4, errors=[], job_name=None)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    with TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs, slicer=_offline_client())) as c:
        login(c)
        end = time.time() + 3
        while time.time() < end and not manager.view("p1s")["fields"]["state"]["known"]:
            time.sleep(0.05)
        sl = jobs.slicing
        src = jobs.archive.add(_stl_file(tmp_path / "lid.stl"), "lid.stl", "ola")
        jid = sl.create(src, model="P1S", nozzle=0.4, material="PETG", user="ola")
        sl.project_path(jid).parent.mkdir(parents=True, exist_ok=True)
        sl.project_path(jid).write_bytes(b"project")
        sl._fail(jid, "too_large", "Nothing to be sliced")
        name = f"job{jid}-lid-P1S-0.4-PETG.3mf"
        assert (root / "to-slice" / name).read_bytes() == b"project"  # written when the job failed
        page = c.get(f"/files/{src}").text
        assert name in page and "No files are waiting in the exchange folder" in page
        sliced = root / "sliced"
        sliced.mkdir(exist_ok=True)
        files.bambu_3mf(sliced / "wrong.gcode.3mf", model_id="C12", nozzle="0.6", filaments=["PETG"])
        files.bambu_3mf(sliced / "good.gcode.3mf", model_id="C12", nozzle="0.4", filaments=["PETG"])
        page = c.get(f"/files/{src}").text
        assert page.count("Use this file") == 1 and "wrong.gcode.3mf" in page and "The file does not fit the slice job" in page
        assert not list((tmp_path / "files").glob("pf-exchange-*"))  # the copies made for the check are gone
        post = lambda n, tok=None: c.post(f"/slice-jobs/{jid}/exchange",  # noqa: E731
                                          data={"csrf": tok or csrf_of(page), "name": n}, follow_redirects=False)
        assert post("good.gcode.3mf", "wrong").status_code == 403
        r = post("wrong.gcode.3mf")
        assert r.status_code == 400 and "The file does not fit the slice job" in r.text
        assert post("../../db.sqlite3").status_code == 400 and post("nope.gcode").status_code == 400
        assert sl.get(jid)["state"] == "failed"
        r = post("good.gcode.3mf")
        assert r.status_code == 303
        fid = int(r.headers["location"].rsplit("/", 1)[1])
        job = sl.get(jid)
        assert (job["state"], job["result_id"], job["manual_by"]) == ("done", fid, "admin")
        assert not (sliced / "good.gcode.3mf").exists() and (sliced / "wrong.gcode.3mf").exists()
        assert not (root / "to-slice" / name).exists()  # the job is no longer failed
        assert "Use this file" not in c.get(f"/files/{src}").text
        # Settings › Slicing: the folder's status, and the gate in place of the address field when it is on
        admin = c.get("/admin/slicer").text
        assert "Found. Files waiting: 1." in admin and 'name="gui_url"' in admin and 'href="/orca/open"' not in admin
        assert admin.count('id="slicerGui"') == 1 and admin.count('id="exchangeStatus"') == 1 and len(admin) < 60000
        monkeypatch.setenv("PRINTFARM_ORCA_GATE_KEY", KEY)
        admin = c.get("/admin/slicer").text
        assert 'href="/orca/open"' in admin and 'name="gui_url"' not in admin and "port 8443" in admin
        assert 'href="/orca/open"' in c.get("/files").text
        monkeypatch.delenv("PRINTFARM_ORCA_GATE_KEY")
        # a viewer cannot use a file
        _, jid2 = _failed_job(sl, jobs.archive, tmp_path, nozzle=0.6)
        c.post("/logout", data={"csrf": csrf_of(c.get(f"/files/{src}").text)})
        login(c, "leser", VIEWER_PW)
        page = c.get(f"/files/{src}").text
        assert "Use this file" not in page
        assert c.post(f"/slice-jobs/{jid2}/exchange", data={"csrf": csrf_of(page), "name": "wrong.gcode.3mf"}).status_code == 403


def _stl_file(path):
    import struct
    path.write_bytes(b"\0" * 80 + struct.pack("<I", 0))
    return path


def test_exchange_folder_is_not_stopped_by_a_pipe_or_link_left_under_our_names(tmp_path):
    """The other side of the folder is not trusted: a named pipe or a link under the names the app writes must
    neither make the app wait for ever nor send the bytes somewhere else."""
    import os
    from app.domain.orca_exchange import Exchange
    root = tmp_path / "exchange"
    (root / "to-slice").mkdir(parents=True)
    src = tmp_path / "project.3mf"
    src.write_bytes(b"project")
    secret = tmp_path / "secret.txt"
    secret.write_bytes(b"keep")
    name = "job7-part-P1S-0.4-PLA.3mf"
    os.mkfifo(root / "to-slice" / f".{name}.part")
    os.symlink(secret, root / "to-slice" / ".printfarm-write-test")
    ex = Exchange(root)
    assert ex.status()["writable"] is True
    ex.sync_projects({name: src})
    assert (root / "to-slice" / name).read_bytes() == b"project" and not (root / "to-slice" / name).is_symlink()
    assert secret.read_bytes() == b"keep"


def test_the_open_link_takes_only_a_plain_host_name():
    from app.web import orca
    for bad in ("evil.example/x", "a@b", "farm lan", "", "[::1", "[zz]", "-a", "a_b"):
        assert orca.host_name(bad) == "", bad
    assert orca.host_name("10.0.0.20:8100") == "10.0.0.20" and orca.host_name("farm") == "farm"


def test_a_certificate_that_does_not_fit_its_key_is_made_again(tmp_path):
    cert, key, _ = og.ensure_certificate(tmp_path, [])
    other = tmp_path / "other"
    okey = og.ensure_certificate(other, [])[1]
    key.write_bytes(okey.read_bytes())  # as after a stop between writing the two files
    with pytest.raises(Exception):
        og.tls_context(cert, key)
    cert.unlink()
    cert, key, made = og.ensure_certificate(tmp_path, [])
    assert made and og.tls_context(cert, key) is not None
