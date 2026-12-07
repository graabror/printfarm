"""OrcaSlicer on a PC sends to the app as to a print host, and the app opens a file in OrcaSlicer
(docs/features/slicer-link.md)."""
from __future__ import annotations

import re
import time

from app.domain.hostkeys import HostKeys
from app.features import Features
from tests.conftest import csrf_of, login
from tests.fakes import files
from tests.test_web_jobs import web as _web  # noqa: F401  (fixture)

import pytest
from starlette.testclient import TestClient


@pytest.fixture
def web(_web):  # noqa: F811
    """As the web fixture, with a client on the local network: the link answers nobody else."""
    svc, factory, jobs, c, tmp = _web
    return svc, factory, jobs, TestClient(c.app, client=("192.168.1.50", 50000)), tmp


def test_the_link_answers_on_the_local_network_only(_web):  # noqa: F811
    svc, factory, jobs, c, tmp = _web
    with c:  # the test client's own address is not a local one
        _on(svc)
        key = HostKeys(svc.db).make("ola")
        r = c.get("/print-host/api/version", headers={"X-Api-Key": key})
        assert r.status_code == 403 and "local network" in r.text
        assert c.get("/print-host/fetch/x/y.stl").status_code == 403

PW = "operatør-passord-1"


def _on(svc):
    Features(svc.db).set("slicer_link", True, "test")


def _key(c) -> str:
    page = c.get("/settings/slicer-link")
    assert page.status_code == 200 and "You have no key yet" in page.text
    made = c.post("/settings/slicer-link/key", data={"csrf": csrf_of(page.text)})
    return re.search(r'<code class="key-shown">([^<]+)</code>', made.text).group(1)


def _send(c, tmp, key, path="/print-host/api/files/local", name="cube.bgcode", **fields):
    p = files.bgcode(tmp / "up.bgcode")
    with open(p, "rb") as f:
        return c.post(path, headers={"X-Api-Key": key}, data={"path": "", **fields},
                      files={"file": (name, f, "application/octet-stream")})


def _ready(c):
    end = time.time() + 3
    while time.time() < end and not c.get("/api/printers").json()[0]["fields"]["state"]["known"]:
        time.sleep(0.05)


def test_off_until_switched_on_and_closed_without_a_key(web):
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", PW)
        assert c.get("/print-host/api/version").status_code == 404
        assert c.get("/settings/slicer-link").status_code == 404
        assert "/settings/slicer-link" not in c.get("/settings").text
        _on(svc)
        assert "/settings/slicer-link" in c.get("/settings").text
        # A session is not a key: OrcaSlicer has none, and the browser's must not be enough
        assert c.get("/print-host/api/version").status_code == 401
        assert c.get("/print-host/api/version", headers={"X-Api-Key": "guess"}).status_code == 401
        key = _key(c)
        ok = c.get("/print-host/api/version", headers={"X-Api-Key": key})
        assert ok.status_code == 200 and ok.json()["text"].startswith("OctoPrint")  # what OrcaSlicer's test wants
        assert c.get("/print-host/m/core-one/api/version", headers={"X-Api-Key": key}).status_code == 200
        assert c.get("/print-host/m/no-such/api/version", headers={"X-Api-Key": key}).status_code == 404
        # The key is stored as a hash and sealed, never as it is; its own page keeps showing it
        assert key.encode() not in b"".join(bytes(r["key_sealed"]) + r["key_hash"].encode()
                                            for r in svc.db.all("SELECT * FROM host_keys"))
        assert f'key-shown">{key}<' in c.get("/settings/slicer-link").text


def test_a_key_stays_the_same_until_it_is_revoked(web):
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", PW)
        _on(svc)
        key = _key(c)
        page = c.get("/settings/slicer-link").text
        assert "Make a key" not in page and "Revoke the key" in page
        # Asking for a key again changes nothing: every PC that has the key keeps working
        c.post("/settings/slicer-link/key", data={"csrf": csrf_of(page)})
        assert f'key-shown">{key}<' in c.get("/settings/slicer-link").text
        assert c.get("/print-host/api/version", headers={"X-Api-Key": key + "\n"}).status_code == 200  # as pasted
        c.post("/settings/slicer-link/key", data={"csrf": csrf_of(page), "revoke": ""})
        assert c.get("/print-host/api/version", headers={"X-Api-Key": key}).status_code == 401
        new = _key(c)
        assert new != key
        # The key of a person who is no longer active is no good either
        svc.db.execute("UPDATE users SET active = 0 WHERE username = 'ola'")
        assert c.get("/print-host/api/version", headers={"X-Api-Key": new}).status_code == 401
        acts = [r["action"] for r in svc.db.all("SELECT action FROM audit_log WHERE actor = 'ola'")]
        assert acts.count("slicer_link.key_made") == 2 and "slicer_link.key_revoked" in acts


def test_an_administrator_sees_every_key_and_can_revoke_it_and_an_operator_cannot(web):
    svc, factory, jobs, c, tmp = web
    svc.auth.create_user("sjef", "administrator-passord-1", "admin")
    with c:
        login(c, "ola", PW)
        _on(svc)
        key = _key(c)
        other = HostKeys(svc.db).make("kari")
        page = c.get("/settings/slicer-link").text
        assert 'id="slicerLinkKeys"' not in page and other not in page
        assert c.post("/settings/slicer-link/key", data={"csrf": csrf_of(page), "revoke": "kari"}).status_code == 403
        c.post("/logout", data={"csrf": csrf_of(page)})
        login(c, "sjef", "administrator-passord-1")
        page = c.get("/settings/slicer-link").text
        assert 'id="slicerLinkKeys"' in page and f"…{key[-4:]}" in page and key not in page  # the end only
        c.post("/settings/slicer-link/key", data={"csrf": csrf_of(page), "revoke": "ola"})
        assert c.get("/print-host/api/version", headers={"X-Api-Key": key}).status_code == 401
        assert c.get("/print-host/api/version", headers={"X-Api-Key": other}).status_code == 401  # kari is no user


def test_upload_puts_the_file_in_the_archive_and_asks_for_nothing(web):
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", PW)
        _on(svc)
        key = _key(c)
        _ready(c)
        r = _send(c, tmp, key, **{"print": "false"})
        assert r.status_code == 201 and r.json()["done"] is True
        f = jobs.archive.get(r.json()["file_id"])
        assert f["original_name"] == "cube.bgcode" and f["created_by"] == "ola"
        assert jobs.requests.open() == []
        assert _send(c, tmp, key, name="notes.txt").status_code == 400  # the same check as any upload
        acts = [r["action"] for r in svc.db.all("SELECT action FROM audit_log WHERE actor = 'ola'")]
        assert "slicer_link.key_made" in acts and "slicer_link.upload" in acts


def test_upload_and_print_goes_through_the_queue_to_a_free_printer_of_the_model(web):
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", PW)
        _on(svc)
        key = _key(c)
        _ready(c)
        r = _send(c, tmp, key, path="/print-host/m/core-one/api/files/local", **{"print": "true"})
        assert r.status_code == 201, r.text
        req = svc.db.one("SELECT * FROM print_requests WHERE id = ?", (r.json()["request_id"],))
        assert req["source"] == "slicer" and req["created_by"] == "ola" and req["file_id"] == r.json()["file_id"]
        # The printer now has a send waiting, so the next one finds no free printer: the file is kept, nothing
        # is sent, and the answer OrcaSlicer shows says so.
        again = _send(c, tmp, key, path="/print-host/m/core-one/api/files/local", **{"print": "true"})
        assert again.status_code == 409 and again.text.startswith("The file is in the archive.")
        assert svc.db.one("SELECT COUNT(*) AS n FROM print_requests")["n"] == 1
        # Another plate than the first is not something the app can print
        plate = _send(c, tmp, key, **{"print": "true", "plateindex": "2"})
        assert plate.status_code == 409 and "plate 2" in plate.text


def test_wrong_keys_are_slowed_down(web):
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", PW)
        _on(svc)
        key = _key(c)
        codes = [c.get("/print-host/api/version", headers={"X-Api-Key": f"wrong-{i}"}).status_code for i in range(11)]
        assert codes[:10] == [401] * 10 and codes[10] == 429
        assert c.get("/print-host/api/version", headers={"X-Api-Key": key}).status_code == 429  # the address waits


def test_open_in_orcaslicer_gives_an_address_that_is_good_once(web):
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", PW)
        _on(svc)
        fid = jobs.archive.add(files.bgcode(tmp / "q.bgcode"), "my part (v2).bgcode", "ola")
        page = c.get(f"/files/{fid}").text
        assert "data-slicer-open='{\"file_id\": %d}'" % fid in page
        token = csrf_of(page)
        assert c.post("/print-host/open", json={"file_id": fid}).status_code == 403  # no token
        r = c.post("/print-host/open", json={"file_id": fid}, headers={"X-CSRF-Token": token})
        url = r.json()["url"]
        assert url.startswith("orcaslicer://open?file=http://testserver/print-host/fetch/")
        assert url.endswith("/my_part_v2_.bgcode")  # nothing in the address that needs coding
        path = url.split("http://testserver", 1)[1]
        c.cookies.clear()  # OrcaSlicer fetches without a session
        got = c.get(path)
        assert got.status_code == 200 and got.content == open(jobs.archive.get(fid)["stored_path"], "rb").read()
        assert c.get(path).status_code == 404  # once
        assert c.get("/print-host/fetch/guess/my_part_v2_.bgcode").status_code == 404
        acts = [r["action"] for r in svc.db.all("SELECT action FROM audit_log WHERE actor = 'ola'")]
        assert "slicer_link.open" in acts and "slicer_link.fetch" in acts


def test_ready_profiles_carry_the_address_and_the_owners_key(web):
    import io
    import json
    import zipfile
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", PW)
        _on(svc)
        page = c.get("/settings/slicer-link").text
        assert 'id="slicerLinkProfiles"' not in page  # nothing to put in them yet
        token = csrf_of(page)
        assert c.post("/settings/slicer-link/profiles", data={"csrf": token}).status_code == 400
        key = _key(c)
        page = c.get("/settings/slicer-link").text  # also later: the key stays readable
        assert 'id="slicerLinkProfiles"' in page and 'value="core-one-0.4"' in page
        one = c.post("/settings/slicer-link/profiles", data={"csrf": token, "profile": "core-one-0.4"})
        d = one.json()
        assert d["inherits"] == "Prusa CORE One 0.4 nozzle" and d["name"] == d["printer_settings_id"]
        assert d["print_host"] == "http://testserver/print-host/m/core-one" and d["printhost_apikey"] == key
        assert d["host_type"] == "octoprint" and "bbl_use_printhost" not in d and d["from"] == "User"
        assert "attachment" in one.headers["content-disposition"]
        z = zipfile.ZipFile(io.BytesIO(c.post("/settings/slicer-link/profiles", data={"csrf": token}).content))
        assert [json.loads(z.read(n))["printhost_apikey"] for n in z.namelist()] == [key]
        assert c.post("/settings/slicer-link/profiles", data={}).status_code == 403  # not without the token
        # Another person's key never ends up in one's own files
        HostKeys(svc.db, svc.repo.box).make("kari")
        again = c.post("/settings/slicer-link/profiles", data={"csrf": token, "profile": "core-one-0.4"}).json()
        assert again["printhost_apikey"] == key


def test_without_login_the_installation_has_one_key_that_every_device_sees(_web):  # noqa: F811
    from app.web.access import AccessPolicy
    from app.web.app import create_app
    svc, factory, jobs, _c, tmp = _web
    app = create_app(jobs.manager, svc.auth, svc.repo, jobs=jobs, access=AccessPolicy(svc.auth, mode="off"))
    _on(svc)
    with TestClient(app, client=("192.168.1.50", 50000)) as one, TestClient(app, client=("192.168.1.51", 50000)) as two:
        page = one.get("/settings/slicer-link").text
        assert "everyone who uses this app shares this key" in page
        key = re.search(r'key-shown">([^<]+)<', one.post("/settings/slicer-link/key", data={"csrf": csrf_of(page)}).text).group(1)
        other = two.get("/settings/slicer-link").text  # another PC, another browser: the same key
        assert f'key-shown">{key}<' in other and "Make a key" not in other
        assert one.get("/print-host/api/version", headers={"X-Api-Key": key}).status_code == 200
        assert svc.db.one("SELECT username FROM host_keys")["username"] == "shared"
        two.post("/settings/slicer-link/key", data={"csrf": csrf_of(other), "revoke": ""})
        assert one.get("/print-host/api/version", headers={"X-Api-Key": key}).status_code == 401


def test_a_bambu_profile_sends_to_the_app_and_not_bambus_own_road():
    from app.web.printhost import profile_for
    d = profile_for("bambu", "P1S", 0.4, "http://farm:8100/print-host/m/p1s", "k")
    assert d["inherits"] == "Bambu Lab P1S 0.4 nozzle" and d["bbl_use_printhost"] == "1"
    assert d["name"] == "printfarm P1S 0.4 nozzle"


def test_host_header_is_a_name_and_a_port_only():
    """Security review 2026-12-07: what a client puts after the host name never reaches a profile or a link."""
    from app.web.printhost import host_of
    assert host_of("farm.local:8000") == "farm.local:8000" and host_of("10.0.0.5") == "10.0.0.5"
    assert host_of("[::1]:8000") == "[::1]:8000"
    for bad in ("farm.local:80/x?y=", "farm.local:abc", "farm.local:8000@evil.example", "evil.example/@farm", "", "a b"):
        assert host_of(bad) == "", bad
