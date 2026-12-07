"""Review 2026-11-25, findings 2 and 12: DNS rebinding, changes from another origin and X-Forwarded-For."""
from __future__ import annotations

from types import SimpleNamespace

from app.web.access import AccessPolicy
from tests.conftest import csrf_of, login
from tests.test_web_jobs import web  # noqa: F401  (fikstur)


def test_unknown_host_is_refused_but_ips_and_local_names_work(web):  # noqa: F811
    svc, factory, jobs, c, tmp = web
    with c:
        assert c.get("/login", headers={"host": "evil.example.com"}).status_code == 400
        for host in ("192.168.1.50:8000", "[::1]:8000", "localhost:8000", "printfarm", "printfarm.local", "farm.lan"):
            assert c.get("/login", headers={"host": host}).status_code == 200, host


def test_cross_origin_post_is_refused(web):  # noqa: F811
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        page = c.get("/files")
        token = csrf_of(page.text)
        r = c.post("/folders", data={"csrf": token, "name": "A"}, headers={"origin": "http://evil.example.com"},
                   follow_redirects=False)
        assert r.status_code == 403
        r = c.post("/folders", data={"csrf": token, "name": "A"}, headers={"sec-fetch-site": "cross-site"},
                   follow_redirects=False)
        assert r.status_code == 403
        r = c.post("/folders", data={"csrf": token, "name": "A"}, headers={"origin": "http://testserver"},
                   follow_redirects=False)
        assert r.status_code == 303  # samme opprinnelse


def _req(peer, xff=None):
    return SimpleNamespace(client=SimpleNamespace(host=peer), headers={"x-forwarded-for": xff} if xff else {})


def test_forwarded_for_only_from_trusted_proxy_and_from_the_right(tmp_path):
    from tests.conftest import Services
    auth = Services(str(tmp_path / "db.sqlite3")).auth
    a = AccessPolicy(auth, trust_forwarded=True)  # default: only this machine is a proxy
    assert a.client_ip(_req("127.0.0.1", "192.168.1.50, 203.0.113.9")) == "203.0.113.9"  # the client set the first one
    assert a.client_ip(_req("203.0.113.9", "192.168.1.50")) == "203.0.113.9"  # not from a proxy: ignored
    b = AccessPolicy(auth, trust_forwarded=True, trusted_proxies=["10.0.0.0/8"])
    assert b.client_ip(_req("10.0.0.5", "203.0.113.9, 10.0.0.4")) == "203.0.113.9"
    assert AccessPolicy(auth).client_ip(_req("203.0.113.9", "192.168.1.50")) == "203.0.113.9"  # off by default


def test_upload_without_length_or_too_large_is_refused_early(web):  # noqa: F811
    """Finding 46: the limit also applies without Content-Length (chunked), and for several uploads."""
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        ct = {"content-type": "multipart/form-data; boundary=x"}
        r = c.post("/files", content=iter([b"--x--\r\n"]), headers=ct)  # streamed without a length
        assert r.status_code == 411
        r = c.post("/api/feedback", content=b"x", headers={**ct, "content-length": str(100 << 20)})
        assert r.status_code == 413


def test_a_request_through_a_proxy_the_app_does_not_trust_counts_as_outside(tmp_path):
    """Login "remote" behind a reverse proxy without PRINTFARM_TRUST_FORWARDED: every visitor has the proxy's
    local address. A forwarding header then makes the request count as outside, so it must log in.
    """
    from tests.conftest import Services
    auth = Services(str(tmp_path / "db.sqlite3")).auth
    plain = AccessPolicy(auth, mode="remote")
    assert not plain.forwarded_unverified(_req("192.168.1.5", ""))
    assert plain.forwarded_unverified(_req("172.18.0.2", "203.0.113.9"))
    trusted = AccessPolicy(auth, mode="remote", trust_forwarded=True, trusted_proxies=["172.18.0.2"])
    assert not trusted.forwarded_unverified(_req("172.18.0.2", "203.0.113.9"))
    assert trusted.forwarded_unverified(_req("192.168.1.77", "10.0.0.1"))  # not from the trusted proxy
