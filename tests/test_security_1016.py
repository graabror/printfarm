"""Whole-project security review 2026-12-10: M2 (the login limiter) and M3 (Docker and the gateway address)."""
from __future__ import annotations

import pytest

from app.auth import AuthError, AuthService, LoginLimiter, limiter_name
from app.db import Database

PW = "a-long-password-1"


def _auth(clock):
    a = AuthService(Database(":memory:"))
    a.limiter = LoginLimiter(clock=clock)
    a.create_user("admin", PW, "admin")
    return a


def _key(a, name, pw, addr="10.0.0.5", outside=None):
    """``outside``: the sign-in comes from outside; by default an address in 2001:db8::/32 does."""
    try:
        a.authenticate(name, pw, addr, per_account=addr.startswith("2001:db8") if outside is None else outside)
        return "ok"
    except AuthError as exc:
        return exc.msg.key


def test_limiter_name_strips_and_casefolds():
    assert limiter_name("  Admin \t") == limiter_name("admin") == "admin"


def test_padded_names_share_the_lock_of_the_name():
    t = [0.0]
    a = _auth(lambda: t[0])
    for _ in range(5):
        assert _key(a, "admin", "wrong") == "auth.err.wrong"
    assert _key(a, "admin", "wrong") == "auth.err.locked"
    for pad in ("admin ", " admin", "ADMIN", "Admin  ", "admin\t"):
        assert _key(a, pad, "wrong") == "auth.err.locked"
    # the right password behind padding does not get past the lock either
    assert _key(a, "admin" + " " * 40, PW) == "auth.err.locked"
    t[0] += 61  # the lock per address runs out as before
    assert _key(a, "admin" + " " * 40, PW) == "ok"


def test_padded_variants_count_towards_one_lock():
    a = _auth(lambda: 0.0)
    for i in range(5):
        assert _key(a, "admin" + " " * i, "wrong") == "auth.err.wrong"
    assert _key(a, "admin", PW) == "auth.err.locked"


def test_a_cap_per_name_over_every_outside_address():
    t = [0.0]
    a = _auth(lambda: t[0])
    for i in range(20):  # a new address every try, as a rotating IPv6 source would
        assert _key(a, "admin", "wrong", f"2001:db8::{i:x}") == "auth.err.wrong"
    assert _key(a, "admin", PW, "2001:db8::ffff") == "auth.err.locked"
    assert _key(a, " ADMIN ", PW, "2001:db8:1::1") == "auth.err.locked"
    t[0] += 901  # the window passes
    assert _key(a, "admin", PW, "2001:db8::ffff") == "ok"


def test_an_outside_lockout_never_blocks_the_local_network():
    """M2b: 20 wrong tries from outside must not lock the administrator out of the farm itself."""
    a = _auth(lambda: 0.0)
    for i in range(20):
        _key(a, "admin", "wrong", f"2001:db8::{i:x}")
    assert _key(a, "admin", PW, "2001:db8::99") == "auth.err.locked"
    assert _key(a, "admin", PW, "192.168.1.50") == "ok"  # the LAN
    assert _key(a, "admin", PW, "127.0.0.1") == "ok"  # the machine itself


def test_local_failures_do_not_count_towards_the_outside_cap():
    a = _auth(lambda: 0.0)
    for i in range(30):
        _key(a, "admin", "wrong", f"10.0.{i}.1")  # each local address has its own five tries, as before
    assert _key(a, "admin", PW, "2001:db8::1") == "ok"


def test_a_local_success_leaves_the_outside_counter():
    a = _auth(lambda: 0.0)
    for i in range(20):
        _key(a, "admin", "wrong", f"2001:db8::{i:x}")
    assert _key(a, "admin", PW, "192.168.1.50") == "ok"
    assert _key(a, "admin", PW, "2001:db8::99") == "auth.err.locked"
    assert a.limiter.paused() == [("admin", 15)]


def test_the_cap_per_name_leaves_other_names_alone():
    a = _auth(lambda: 0.0)
    a.create_user("other", PW, "viewer")
    for i in range(20):
        _key(a, "admin", "wrong", f"2001:db8::{i:x}")
    assert _key(a, "other", PW, "2001:db8::1") == "ok"


def test_other_limiter_uses_have_no_cap_per_name():
    lim = LoginLimiter(clock=lambda: 0.0)
    for i in range(50):
        lim.failure("\x00setup-code", f"10.0.{i}.1")
    assert not lim.blocked("\x00setup-code", "10.9.9.9")



# --- M3: Docker publishes IPv4 only, and a request from the gateway is warned about ----------
from pathlib import Path  # noqa: E402

from app.web.access import AccessPolicy, docker_gateway  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def test_every_shipped_compose_file_publishes_ipv4_only():
    import re
    for name in ("compose.yaml", "compose.ghcr.yaml"):
        text = (ROOT / "packaging" / "docker" / name).read_text(encoding="utf-8")
        app_ports = re.search(r"\n  printfarm:\n(.*?)\n  \w", text, re.S).group(1)
        published = re.findall(r'^\s*-\s*"([^"]+:8000)"', app_ports, re.M)
        assert published and all(p.startswith("0.0.0.0:") for p in published), (name, published)
    usb = (ROOT / "packaging" / "usb" / "install-linux.sh").read_text(encoding="utf-8")
    assert 'echo "      - \\"0.0.0.0:$P:8000\\""' in usb  # the extra ports of a moved installation
    docs = (ROOT / "docs" / "operations" / "docker.md").read_text(encoding="utf-8")
    assert '"0.0.0.0:8000:8000"' in docs and "Why not IPv6" in docs


def _fake_root(tmp_path, version, route="010012AC", dockerenv=True):
    (tmp_path / "proc" / "net").mkdir(parents=True)
    if dockerenv:
        (tmp_path / ".dockerenv").write_text("")
    (tmp_path / "proc" / "version").write_text(version)
    (tmp_path / "proc" / "net" / "route").write_text(
        "Iface\tDestination\tGateway \tFlags\n"
        f"eth0\t00000000\t{route}\t0003\neth0\t000012AC\t00000000\t0001\n")
    return str(tmp_path)


def test_the_gateway_is_found_on_a_linux_host_only(tmp_path):
    linux = "Linux version 6.8.0-45-generic #45-Ubuntu SMP"
    assert docker_gateway(_fake_root(tmp_path / "a", linux)) == "172.18.0.1"
    assert docker_gateway(_fake_root(tmp_path / "b", "Linux version 6.10.14-linuxkit")) is None  # Docker Desktop, Mac
    assert docker_gateway(_fake_root(tmp_path / "c", "Linux version 5.15.167.4-microsoft-standard-WSL2")) is None
    assert docker_gateway(_fake_root(tmp_path / "d", linux, dockerenv=False)) is None  # not in a container
    assert docker_gateway(str(tmp_path / "nothing")) is None


def test_the_gateway_is_classified_as_before():
    """An ordinary LAN install must keep working with no setting changed: the classification does not move."""
    a = AccessPolicy(AuthService(Database(":memory:")))
    assert not a.is_remote("172.18.0.1") and not a.is_remote("192.168.1.50") and a.is_remote("2001:db8::1")


def _web(tmp_path, monkeypatch, gateway, peer, mode="off"):
    from fastapi.testclient import TestClient
    from app.web import app as web
    from tests.conftest import Services
    from tests.test_remote_signins import AdapterFactory, FAST, P1S, StatusManager
    monkeypatch.setattr(web, "docker_gateway", lambda: gateway)
    svc = Services(str(tmp_path / "db.sqlite3"))
    manager = StatusManager([P1S], AdapterFactory(), backoff=FAST, watchdog_interval_s=0.05)
    access = AccessPolicy(svc.auth, mode=mode)  # "off": nobody logs in, every local device is an administrator
    return svc, TestClient(web.create_app(manager, svc.auth, svc.repo, access=access), client=(peer, 50000))


def _gateway_lines(svc):
    return [r for r in svc.db.all("SELECT detail FROM event_log") if "log.ev.docker_gateway" in r["detail"]]


def test_a_request_from_the_docker_gateway_is_warned_about_once(tmp_path, monkeypatch):
    svc, c = _web(tmp_path, monkeypatch, "172.18.0.1", "172.18.0.1")
    with c:
        assert c.get("/attention").status_code == 200  # still local: an ordinary install keeps working
        page = c.get("/attention").text
        assert "Check the port in compose.yaml" in page
        c.get("/")
    assert len(_gateway_lines(svc)) == 1 and "172.18.0.1" in _gateway_lines(svc)[0]["detail"]


@pytest.mark.parametrize("gateway, peer", [(None, "172.18.0.1"),            # Docker Desktop, or not in Docker
                                           ("172.18.0.1", "192.168.1.50")])  # a device on the LAN
def test_no_warning_on_an_ordinary_install(tmp_path, monkeypatch, gateway, peer):
    svc, c = _web(tmp_path, monkeypatch, gateway, peer)
    with c:
        page = c.get("/attention")
        assert page.status_code == 200 and "Check the port in compose.yaml" not in page.text
    assert _gateway_lines(svc) == []


def test_attention_names_a_name_paused_from_outside(tmp_path, monkeypatch):
    svc, c = _web(tmp_path, monkeypatch, None, "192.168.1.50")
    with c:
        assert "Sign-ins from outside for" not in c.get("/attention").text
        for i in range(20):
            svc.auth.limiter.failure("Admin", f"2001:db8::{i:x}", per_account=True)
        page = c.get("/attention").text
        assert "Sign-ins from outside for admin are paused for 15 minutes" in page
        # the sign-in on the LAN still works
        from tests.conftest import ADMIN_PW, login
        assert login(c, "admin", ADMIN_PW).status_code == 303


def test_the_web_login_counts_only_outside_sign_ins_towards_the_cap(tmp_path, monkeypatch):
    from tests.conftest import login
    svc, c = _web(tmp_path, monkeypatch, None, "2001:db8::5", mode="remote")
    with c:
        login(c, "admin", "wrong")
    assert svc.auth.limiter._accounts.get("admin", (0, 0))[0] == 1
    (tmp_path / "lan").mkdir()
    svc, c = _web(tmp_path / "lan", monkeypatch, None, "192.168.1.50", mode="remote")
    with c:
        login(c, "admin", "wrong")
    assert "admin" not in svc.auth.limiter._accounts


def test_limiter_name_is_cut_to_64_characters():
    assert limiter_name(" " + "A" * 500) == "a" * 64
    lim = LoginLimiter(clock=lambda: 0.0)
    lim.failure("x" * 10_000, "2001:db8::1", per_account=True)
    assert [len(k[0]) for k in lim._state] == [64] and [len(k) for k in lim._accounts] == [64]


def test_attention_names_only_real_users_and_at_most_five(tmp_path, monkeypatch):
    """Security re-check of M2b, nit: the names typed on the login page are anyone's text."""
    svc, c = _web(tmp_path, monkeypatch, None, "192.168.1.50")
    with c:
        for i in range(20):  # a name that is no user, with text of the attacker's choosing
            svc.auth.limiter.failure("Call 555-0100 to unlock", f"2001:db8::{i:x}", per_account=True)
        page = c.get("/attention").text
        assert "555-0100" not in page and "Sign-ins from outside" not in page
        for n in range(7):
            svc.auth.create_user(f"Worker{n}", PW, "viewer")
            for i in range(20):
                svc.auth.limiter.failure(f"worker{n}", f"2001:db8::{i:x}", per_account=True)
        page = c.get("/attention").text
        assert page.count("Sign-ins from outside for ") == 5
        assert "Sign-ins from outside for Worker0 are paused" in page  # the name as the user has it
        assert "Sign-ins from outside are paused for 2 more users as well." in page
        assert "555-0100" not in page


# --- 2026-12-21: /healthz does not set off the warning, and an administrator can hide the line ----------
WARN = "Check the port in compose.yaml"
HIDE = "/attention/docker-gateway/hide"


def test_a_health_check_from_the_gateway_is_not_warned_about(tmp_path, monkeypatch):
    svc, c = _web(tmp_path, monkeypatch, "172.18.0.1", "172.18.0.1")
    with c:
        assert c.get("/healthz").status_code in (200, 503)
        assert c.app.state.gateway["seen"] is False and _gateway_lines(svc) == []
        c.post("/healthz")  # a method the route does not allow still counts
        assert c.app.state.gateway["seen"] is True
        c.app.state.gateway["seen"] = False
        c.get("/healthz/", follow_redirects=False)  # and so does any other path: only the exact one is left out
        assert c.app.state.gateway["seen"] is True


def test_another_path_from_the_gateway_is_warned_about(tmp_path, monkeypatch):
    svc, c = _web(tmp_path, monkeypatch, "172.18.0.1", "172.18.0.1")
    with c:
        c.get("/healthz")
        assert _gateway_lines(svc) == []
        assert WARN in c.get("/attention").text
    assert len(_gateway_lines(svc)) == 1


def test_an_administrator_hides_the_line_and_the_next_request_shows_it_again(tmp_path, monkeypatch):
    from tests.conftest import csrf_of, login
    svc, c = _web(tmp_path, monkeypatch, "172.18.0.1", "172.18.0.1", mode="all")
    with c:
        assert login(c).status_code == 303
        page = c.get("/attention").text
        # opened on the machine itself: the line comes back at once, so a note stands in place of the button
        assert WARN in page and HIDE not in page and "opened on this machine itself" in page
        r = c.post(HIDE, data={"csrf": csrf_of(page)}, follow_redirects=False)
        assert r.status_code == 303 and c.app.state.gateway["seen"] is False
        # the redirect target is itself a request from the gateway: it shows the line again, as any later one does
        assert WARN in c.get("/attention").text
    assert len(_gateway_lines(svc)) == 2  # the first entry stays, the new request is logged again
    hidden = [r["detail"] for r in svc.db.all("SELECT detail FROM event_log") if "gateway_line_hidden" in r["detail"]]
    assert len(hidden) == 1 and "admin" in hidden[0]


def test_the_line_stays_hidden_while_no_request_comes_from_the_gateway(tmp_path, monkeypatch):
    from tests.conftest import csrf_of
    svc, c = _web(tmp_path, monkeypatch, "172.18.0.1", "192.168.1.50")  # the administrator on the LAN
    with c:
        c.app.state.gateway["seen"] = True  # as after a request from the gateway
        page = c.get("/attention").text
        assert WARN in page and HIDE in page and "opened on this machine itself" not in page  # the button, no note
        c.post(HIDE, data={"csrf": csrf_of(page)})
        assert WARN not in c.get("/attention").text
        c.get("/healthz")  # nor does a health check bring it back
        assert WARN not in c.get("/attention").text


def test_hiding_needs_csrf_and_an_administrator(tmp_path, monkeypatch):
    from tests.conftest import VIEWER_PW, csrf_of, login
    svc, c = _web(tmp_path, monkeypatch, "172.18.0.1", "192.168.1.50", mode="all")
    with c:
        c.app.state.gateway["seen"] = True
        assert login(c, "leser", VIEWER_PW).status_code == 303
        token = csrf_of(c.get("/").text)
        assert WARN not in c.get("/attention").text  # the line is for administrators only
        assert c.post(HIDE, data={"csrf": token}, follow_redirects=False).status_code == 403
        assert c.app.state.gateway["seen"] is True
        c.post("/logout", data={"csrf": token})
        c.cookies.clear()
        from tests.conftest import ADMIN_PW
        assert login(c, "admin", ADMIN_PW).status_code == 303
        assert c.post(HIDE, data={"csrf": "wrong"}, follow_redirects=False).status_code == 403
        assert c.post(HIDE, data={}, follow_redirects=False).status_code == 403
        assert c.app.state.gateway["seen"] is True
