"""Update channels: the list of releases, the choice by channel and the download (app/release_feed.py)."""
from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import release_feed, updates
from tests.conftest import login
from tests.test_updates import HERE, PUB, _bundle

FEED = "https://releases.test/list"


def _release(tag, *, pre=False, draft=False, assets=()):
    return {"tag_name": tag, "prerelease": pre, "draft": draft, "html_url": f"https://releases.test/{tag}",
            "assets": [{"name": n, "size": s, "browser_download_url": u} for n, s, u in assets]}


def test_tags_become_versions_that_sort_like_apt():
    assert release_feed.tag_version("v1.0.0") == "1.0.0"
    assert release_feed.tag_version("v1.0.0-rc.2") == "1.0.0~rc.2"
    assert release_feed.tag_version("nightly") is None
    assert updates.version_cmp("1.0.0", "1.0.0~rc.1.306+gabc") > 0


def test_stable_skips_candidates_and_beta_takes_them():
    here = {"version": "1.0.0~rc.1.306+gabc", "kind": "docker", "arch": "amd64"}
    rel = [_release("v1.0.0-rc.1"), _release("v1.0.0-rc.2"), _release("v0.9.0"), _release("v1.1.0", draft=True),
           _release("v1.0.1", pre=True), "noise", {"tag_name": "latest"}]
    assert release_feed.pick(rel, "stable", here) is None
    assert release_feed.pick(rel, "beta", here)["version"] == "1.0.1"
    rel.append(_release("v1.0.0"))
    assert release_feed.pick(rel, "stable", here)["version"] == "1.0.0"
    assert release_feed.pick(rel, "stable", {**here, "version": "1.0.0"}) is None  # nothing newer


def test_the_file_is_the_one_for_this_setup_and_only_over_https():
    here = {"version": "0.9.0", "kind": "docker", "arch": "arm64"}
    big = updates.MAX_BUNDLE + 1
    rel = [_release("v1.0.0", assets=[
        ("printfarm-update-1.0.0-docker-amd64.tar", 10, "https://releases.test/a"),
        ("printfarm-update-1.0.0-deb-arm64.tar", 10, "https://releases.test/b"),
        ("printfarm-update-1.0.0-docker-arm64.tar", 10, "http://releases.test/plain"),
        ("printfarm-update-1.0.0-docker-arm64.tar", big, "https://releases.test/big"),
        ("evil/../printfarm-update-1.0.0-docker-arm64.tar", 10, "https://releases.test/path"),
        ("printfarm-update-1.0.0-docker-arm64.tar", 10, "https://releases.test/c")])]
    got = release_feed.pick(rel, "stable", here)
    assert got["asset"] == {"name": "printfarm-update-1.0.0-docker-arm64.tar", "size": 10, "url": "https://releases.test/c"}
    assert got["page"] == "https://releases.test/v1.0.0"
    rel[0]["html_url"] = "javascript:alert(1)"
    assert release_feed.pick(rel, "stable", here)["page"] == ""
    assert release_feed.pick(rel, "stable", {**here, "kind": "dev"})["asset"] is None


def test_check_sends_only_the_version_and_reports_trouble(monkeypatch):
    monkeypatch.setattr(updates, "installed", lambda: dict(HERE))
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[_release("v0.4.0")])
    feed = release_feed.Feed(FEED, httpx.MockTransport(handler))
    assert feed.check("stable")["version"] == "0.4.0"
    assert seen[0].headers["user-agent"] == "printfarm/0.4.0~beta.1.90+gaaa" and not seen[0].content
    assert "cookie" not in seen[0].headers and "authorization" not in seen[0].headers

    def answers(resp):
        return release_feed.Feed(FEED, httpx.MockTransport(lambda r: resp))
    for resp, key in ((httpx.Response(403), "update.feed.err.answer"), (httpx.Response(200, text="<html>"), "update.feed.err.format"),
                      (httpx.Response(200, json={"message": "x"}), "update.feed.err.format")):
        with pytest.raises(release_feed.FeedError) as e:
            answers(resp).check("stable")
        assert e.value.msg.key == key

    def down(request):
        raise httpx.ConnectError("no route")
    with pytest.raises(release_feed.FeedError) as e:
        release_feed.Feed(FEED, httpx.MockTransport(down)).check("stable")
    assert e.value.msg.key == "update.feed.err.net"


def test_download_refuses_another_size_and_plain_http(tmp_path, monkeypatch):
    monkeypatch.setattr(updates, "installed", lambda: dict(HERE))
    feed = release_feed.Feed(FEED, httpx.MockTransport(lambda r: httpx.Response(200, content=b"x" * 20)))
    for size in (10, 30):
        with pytest.raises(release_feed.FeedError) as e:
            feed.download({"url": "https://releases.test/f", "size": size}, tmp_path / "f.tar")
        assert e.value.msg.key == "update.feed.err.size"
    with pytest.raises(release_feed.FeedError):
        feed.download({"url": "http://releases.test/f", "size": 20}, tmp_path / "f.tar")
    assert feed.download({"url": "https://releases.test/f", "size": 20}, tmp_path / "ok.tar").read_bytes() == b"x" * 20


def _app(tmp_path, monkeypatch, handler):
    from app.backup import Backups
    from app.web.app import create_app
    from tests.conftest import FakeClock, Services, make_manager
    monkeypatch.setattr(updates, "public_key", lambda: PUB)
    monkeypatch.setattr(updates, "installed", lambda: dict(HERE))
    services = Services(str(tmp_path / "data" / "printfarm.sqlite3"))
    data = Path(services.auth.db.path).parent
    m, _ = make_manager(FakeClock())
    app = create_app(m, services.auth, services.repo, start_manager=False,
                     backups=Backups(data, Path(services.auth.db.path), data / "secret.key", "t"))
    app.state.release_feed.url = FEED
    app.state.release_feed.transport = httpx.MockTransport(handler)
    return app


def test_off_by_default_then_notice_download_and_ready_to_install(tmp_path, monkeypatch):
    b = _bundle(tmp_path)  # 0.4.0~beta.2.3+gbbb for docker on amd64, signed with the test key
    raw = b.read_bytes()
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if str(request.url) == FEED:
            return httpx.Response(200, json=[_release("v0.4.0-beta.2", pre=True, assets=[
                ("printfarm-update-0.4.0.beta.2.3.gbbb-docker-amd64.tar", len(raw), "https://releases.test/dl")])])
        return httpx.Response(200, content=raw)
    app = _app(tmp_path, monkeypatch, handler)
    with TestClient(app) as c:
        login(c)
        page = c.get("/admin/update")
        tok = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
        assert 'value="off" checked' in page.text and "Check now" not in page.text
        assert c.post("/admin/update/check", data={"csrf": tok}).status_code == 409
        assert c.post("/admin/update/download", data={"csrf": tok}).status_code == 409
        assert calls == []  # off: nothing leaves the house

        assert c.post("/admin/update/channel", data={"csrf": tok, "channel": "nightly"}).status_code == 400
        page = c.post("/admin/update/channel", data={"csrf": tok, "channel": "stable"})
        assert calls == [FEED] and "This is the newest version in the channel." in page.text  # a beta is not for Stable
        page = c.post("/admin/update/channel", data={"csrf": tok, "channel": "beta"})
        assert "Version 0.4.0~beta.2 is available" in page.text and ">Download<" in page.text
        assert 'href="https://releases.test/v0.4.0-beta.2"' in page.text and "No new versions have been added." in page.text

        r = c.post("/admin/update/download", data={"csrf": tok})
        assert r.status_code == 200 and "checked and ready to install" in r.text and "Signature checked" in r.text
        assert calls[-1] == "https://releases.test/dl"
        assert [x["version"] for x in app.state.updates.candidates()] == ["0.4.0~beta.2.3+gbbb"]
        assert not list(app.state.updates.root.glob("upload-*"))

        page = c.post("/admin/update/channel", data={"csrf": tok, "channel": "off"})
        assert "is available" not in page.text and "Check now" not in page.text
        n = len(calls)
        c.get("/admin/update")
        assert len(calls) == n


def test_a_file_that_is_not_signed_by_us_is_not_added(tmp_path, monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    raw = _bundle(tmp_path, key=Ed25519PrivateKey.generate()).read_bytes()

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == FEED:
            return httpx.Response(200, json=[_release("v0.5.0", assets=[
                ("printfarm-update-0.5.0-docker-amd64.tar", len(raw), "https://releases.test/dl")])])
        return httpx.Response(200, content=raw)
    app = _app(tmp_path, monkeypatch, handler)
    with TestClient(app) as c:
        login(c)
        tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/admin/update").text).group(1)
        c.post("/admin/update/channel", data={"csrf": tok, "channel": "stable"})
        r = c.post("/admin/update/download", data={"csrf": tok})
        assert r.status_code == 502 and "signature does not match" in r.text
        assert app.state.updates.candidates() == [] and not list(app.state.updates.root.glob("upload-*"))


def test_trouble_is_shown_and_operators_cannot_change_the_channel(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch, lambda r: httpx.Response(500))
    with TestClient(app) as c:
        login(c)
        tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/admin/update").text).group(1)
        page = c.post("/admin/update/channel", data={"csrf": tok, "channel": "stable"})
        assert "answered with error 500" in page.text
    with TestClient(app) as anon:
        assert anon.post("/admin/update/channel", data={"channel": "beta"}, follow_redirects=False).status_code in (303, 401, 403)
