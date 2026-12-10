"""Step 5b: watchdog, actions on selected printers and local notifications."""
from __future__ import annotations

import dataclasses
import json
import re

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.registry import AdapterFactory
from app.domain.manager import StatusManager
from app.domain.notify import SHARED, Event, Notifier, Target, check_url
from app.domain.status import PrintState
from app.i18n import Translator
from app.web.app import create_app
from tests.conftest import CORE, FAST, P1S, VIEWER_PW, Services, csrf_of, features_on, login, make_manager, wait_until

PRUSA = dataclasses.replace(CORE, feeder="single")
B2 = dataclasses.replace(P1S, id="p1s-2", name="P1S 2")


# --- vakthund ---------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_manager_health_reports_a_stalled_loop(clock):
    m, _ = make_manager(clock)
    assert m.health()["ok"] is True  # not started: nothing to report
    await m.start()
    try:
        await wait_until(lambda: m.beat_mono is not None, msg="første runde")
        assert m.health()["ok"] is True and m.health()["since"] is not None
        m._watchdog_task.cancel()  # the loop stops
        await wait_until(lambda: m._watchdog_task.done())
        assert m.health()["ok"] is False
        m._watchdog_task = None
        clock.advance(31)  # and the last round becomes old
        assert m.health(stall_after_s=30)["ok"] is False
    finally:
        await m.stop()


def _web(tmp_path, notifier=None, printers=None):
    svc = Services(str(tmp_path / "db.sqlite3"))
    features_on(svc.db, "notify")
    notifier = notifier(svc) if callable(notifier) else notifier
    svc.auth.create_user("ola", "operatør-passord-1", "operator")
    factory = AdapterFactory()
    manager = StatusManager(printers or [PRUSA, P1S, B2], factory, backoff=FAST, watchdog_interval_s=0.05)
    for pid in manager.configs:
        factory.controls[pid].set_initial(state=PrintState.IDLE, nozzle_diameter=0.4, errors=[], job_name=None)
    c = TestClient(create_app(manager, svc.auth, svc.repo, notifier=notifier))
    return svc, factory, manager, c


def test_healthz_and_stream_carry_health(tmp_path):
    svc, factory, manager, c = _web(tmp_path)
    with c:
        assert c.get("/healthz").json() == {"status": "ok", "starting": 0}
        login(c)
        assert c.get("/api/wall").json()["health"]["ok"] is True
        manager.health = lambda stall_after_s=30.0: {"ok": False, "since": 1.0}
        r = c.get("/healthz")
        assert r.status_code == 503 and r.json() == {"status": "stalled", "starting": 0}
        page = c.get("/").text
        assert 'id="watchdog"' in page and 'role="alert"' in page


# --- actions on selected printers -----------------------------------------------------------------
def test_bulk_actions_apply_where_they_fit_and_skip_the_rest(tmp_path):
    svc, factory, manager, c = _web(tmp_path)
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/nb")
        page = c.get("/").text
        token = re.search(r'data-csrf="([^"]+)"', page).group(1)
        assert 'id="selectBtn"' in page and 'id="selbar"' in page
        h = {"X-CSRF-Token": token}
        ids = ["core", "p1s", "p1s-2"]
        assert c.post("/api/printers/bulk", json={"action": "maintenance_on", "ids": ids}).status_code == 403  # CSRF
        assert c.post("/api/printers/bulk", json={"action": "home", "ids": ids}, headers=h).status_code == 400
        c.post("/api/printers/core/maintenance", json={"on": True}, headers=h)
        r = c.post("/api/printers/bulk", json={"action": "maintenance_on", "ids": ids + ["ukjent"]}, headers=h).json()
        assert (r["done"], r["skipped"], r["failed"]) == (2, 1, []) and r["ok"]
        assert "2 skrivere satt til vedlikehold" in r["message"] and "1 hoppet over" in r["message"]
        tiles = {t["id"]: t for t in c.get("/api/wall").json()["tiles"]}
        assert all(tiles[i]["maintenance"] for i in ids)
        r = c.post("/api/printers/bulk", json={"action": "maintenance_off", "ids": ids}, headers=h).json()
        assert r["done"] == 3
        # Pause applies only to printers that are printing
        factory.controls["p1s"].push(state=PrintState.PRINTING, job_name="kube")
        wait = lambda: "pause" in {t["id"]: t for t in c.get("/api/wall").json()["tiles"]}["p1s"]["control"]  # noqa: E731
        import time
        end = time.time() + 3
        while not wait() and time.time() < end:
            time.sleep(0.05)
        r = c.post("/api/printers/bulk", json={"action": "pause", "ids": ids}, headers=h).json()
        assert (r["done"], r["skipped"]) == (1, 2)
        assert factory.controls["p1s"].control_requests == ["pause"]
        assert any(row["action"] == "bulk_pause" for row in svc.db.all("SELECT action FROM audit_log"))
    viewer = TestClient(c.app)
    with viewer:
        login(viewer, "leser", VIEWER_PW)
        assert 'id="selectBtn"' not in viewer.get("/").text
        assert viewer.post("/api/printers/bulk", json={"action": "pause", "ids": ids}).status_code == 403


# --- lokale varsler ---------------------------------------------------------------------------------
@pytest.mark.parametrize("url,fmt,key", [
    ("http://192.168.1.50:8123/api/webhook/abc", "json", None),
    ("http://localhost:2586/farm", "ntfy", None),
    ("https://ntfy.lan/farm", "ntfy", None),
    ("http://gotify/message", "json", None),
    ("http://[fd00::5]/hook", "json", None),
    ("http://ntfy.sh/farm", "ntfy", "notify.err.not_lan"),
    ("http://8.8.8.8/hook", "json", "notify.err.not_lan"),
    ("ftp://10.0.0.2/x", "json", "notify.err.url"),
    ("http://u:p@10.0.0.2/x", "json", "notify.err.userinfo"),
    ("http://10.0.0.2", "ntfy", "notify.err.ntfy_topic"),
    ("", "json", "notify.err.empty"),
])
def test_only_addresses_inside_the_network(url, fmt, key):
    err = check_url(url, fmt)
    assert (err.key if err else None) == key


class Recorder:
    def __init__(self, status=200):
        self.requests = []
        self.status = status

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status == "refuse":
            raise httpx.ConnectError("refused", request=request)
        if self.status == 302:
            return httpx.Response(302, headers={"Location": "http://example.com/"})
        return httpx.Response(self.status)


async def _local(host):
    return True


def _notifier(svc, rec, **kw):
    return Notifier(svc.db, Translator(svc.db), box=svc.box, transport=httpx.MockTransport(rec.handler),
                    resolve=kw.pop("resolve", _local), **kw)


def _tile(pid, cls="idle", code="IDLE", **kw):
    t = {"id": pid, "name": pid.upper(), "model": "P1S", "rack": None, "cls": cls, "state_code": code,
         "attention": False, "maintenance": False, "hold_queue": False, "d": {"job": "kube.gcode"},
         "attention_text": []}
    t.update(kw)
    return t


def test_events_from_wall_changes_and_summaries(tmp_path):
    svc = Services()
    n = _notifier(svc, Recorder())
    assert n.detect({"nb": {"a": _tile("a", "print", "PRINTING"), "b": _tile("b")}}) == []  # utgangspunkt
    evs = n.detect({"nb": {"a": _tile("a", "idle", "FINISHED"),
                           "b": _tile("b", "error", "IDLE", attention=True, attention_text=["Plate ikke tømt"])}})
    assert [(e.kind, e.texts["nb"]) for e in evs] == [("done", "kube.gcode"), ("attention", "Plate ikke tømt")]
    evs = n.detect({"nb": {"b": _tile("b", "error", attention=True, maintenance=True)}})
    assert [e.kind for e in evs] == ["maintenance"] and evs[0].on is True
    t = Target(url="http://ntfy.lan/f", fmt="ntfy", events=("maintenance", "offline"), lang="nb")
    msgs = n.messages("1", t, evs)
    assert [m["title"] for m in msgs] == ["Til vedlikehold: B"]
    assert n.messages("1", t, evs) == []  # not again within one minute
    many = [Event("offline", f"p{i}", f"P{i}", "P1S", None, {"nb": ""}) for i in range(8)]
    msgs = n.messages("1", t, many)
    assert len(msgs) == 1 and msgs[0]["count"] == 8 and msgs[0]["title"] == "Skriver mistet kontakten: 8 skrivere"


@pytest.mark.anyio
async def test_send_formats_tokens_and_clear_errors():
    svc = Services()
    rec = Recorder()
    n = _notifier(svc, rec)
    ok, msg = await n.test(SHARED, Target(url="http://ntfy.lan/printfarm", fmt="ntfy", token="hemmelig", lang="nb"))
    assert ok and msg.key == "notify.ok"
    r = rec.requests[-1]
    assert str(r.url) == "http://ntfy.lan/" and r.headers["authorization"] == "Bearer hemmelig"
    body = json.loads(r.content)
    assert body["topic"] == "printfarm" and body["title"] == "Prøvevarsel fra printfarmen" and body["priority"] == 3
    ok, _ = await n.test("3", Target(url="http://10.0.0.9:8123/api/webhook/x", fmt="json", lang="en"))
    body = json.loads(rec.requests[-1].content)
    assert ok and body["event"] == "test" and body["app"] == "printfarm" and "authorization" not in rec.requests[-1].headers
    for status, key in ((401, "notify.err.auth"), (500, "notify.err.status"), (302, "notify.err.redirect"),
                        ("refuse", "notify.err.connect")):
        rec.status = status
        ok, msg = await n.test(SHARED, Target(url="http://10.0.0.9/h"))
        assert not ok and msg.key == key
    assert len([x for x in rec.requests if "example.com" in str(x.url)]) == 0  # redirects are not followed
    assert n.last[SHARED]["ok"] is False

    async def outside(host):
        return False
    n2 = _notifier(svc, rec, resolve=outside)
    ok, msg = await n2.test(SHARED, Target(url="http://ntfy.lan/f", fmt="ntfy"))
    assert not ok and msg.key == "notify.err.resolves_out"


def test_receiver_is_stored_encrypted_and_inactive_users_get_nothing():
    svc = Services()
    n = _notifier(svc, Recorder())
    n.save(SHARED, Target(url="http://10.1.1.1/hook", token="tok-123"), "admin")
    uid = svc.auth.create_user("kari", "kari-passord-123", "viewer")
    uid = uid.id if hasattr(uid, "id") else svc.db.one("SELECT id FROM users WHERE username='kari'")["id"]
    n.save(str(uid), Target(url="http://ntfy.lan/kari", fmt="ntfy"), "kari")
    raw = " ".join(r["value"] for r in svc.db.all("SELECT value FROM settings WHERE key LIKE 'notify.%'"))
    assert "10.1.1.1" not in raw and "tok-123" not in raw and "kari" not in raw
    assert n.load(SHARED).token == "tok-123"
    assert [w for w, _ in n.targets()] == [SHARED, str(uid)]
    svc.db.execute("UPDATE users SET active = 0 WHERE id = ?", (uid,))
    assert [w for w, _ in n.targets()] == [SHARED]


def test_settings_pages_save_and_test(tmp_path):
    rec = Recorder()
    made = []
    svc, factory, manager, c = _web(tmp_path, notifier=lambda sv: made.append(_notifier(sv, rec)) or made[0])
    notifier = made[0]
    with c:
        login(c)
        c.get("/lang/nb")
        page = c.get("/admin/notify")
        assert page.status_code == 200 and "Felles mottaker" in page.text
        tok = csrf_of(page.text)
        r = c.post("/admin/notify", data={"csrf": tok, "url": "http://ntfy.sh/farm", "fmt": "ntfy", "lang": "nb",
                                          "events": ["failed"], "enabled": "1", "op": "save"})
        assert r.status_code == 400 and "ikke innenfor nettet" in r.text
        r = c.post("/admin/notify", data={"csrf": tok, "url": "http://ntfy.lan/farm", "fmt": "ntfy", "lang": "nb",
                                          "token": "abc", "events": ["attention", "failed"], "enabled": "1", "op": "test"})
        assert r.status_code == 200 and "prøvevarselet ble sendt" in r.text and "Siste sending" in r.text
        assert rec.requests[-1].headers["authorization"] == "Bearer abc"
        page = c.get("/admin/notify").text
        assert 'value="abc"' not in page and "Nøkkel er lagret" in page
        # Own recipient on the same page (one feature since 2026-12-09)
        s = c.get("/settings/notify").text
        assert 'id="mine"' in s and "Mine varsler" in s and 'id="notify"' not in c.get("/settings").text
        r = c.post("/settings/notify", data={"csrf": csrf_of(s), "url": "http://192.168.0.9/hook", "fmt": "json",
                                             "lang": "en", "events": ["done"], "enabled": "1", "op": "save"})
        assert r.status_code == 200 and "Varslene er lagret" in r.text
        uid = svc.db.one("SELECT id FROM users WHERE username = 'admin'")["id"]
        assert notifier.load(str(uid)).events == ("done",)
        assert [w for w, _ in notifier.targets()] == [SHARED, str(uid)]


@pytest.mark.anyio
async def test_real_local_receiver_over_http():
    """A notification tested against a real recipient on this machine (HTTP over 127.0.0.1, no fake transport).
    """
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    got = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            got.append((self.path, dict(self.headers), self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        svc = Services()
        n = Notifier(svc.db, Translator(svc.db))
        port = srv.server_address[1]
        ok, msg = await n.test(SHARED, Target(url=f"http://127.0.0.1:{port}/printfarm", fmt="ntfy", lang="nb", token="t"))
        assert ok, msg
        ok, msg = await n.test("1", Target(url=f"http://localhost:{port}/api/webhook/farm", fmt="json", lang="en"))
        assert ok, msg
        assert got[0][0] == "/" and json.loads(got[0][2])["topic"] == "printfarm" and got[0][1]["Authorization"] == "Bearer t"
        assert got[1][0] == "/api/webhook/farm" and json.loads(got[1][2])["title"] == "Test notification from the print farm"
        srv.shutdown()
        srv.server_close()  # the port is closed: a clear error, not a timeout
        ok, msg = await n.test(SHARED, Target(url=f"http://127.0.0.1:{port}/x", fmt="json"))
        assert not ok and msg.key == "notify.err.connect"
    finally:
        srv.server_close()
