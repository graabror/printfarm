"""Firmware (P6): versions, status per printer, local files and access."""
from __future__ import annotations

import re

from fastapi.testclient import TestClient

from app.firmware import compare, guess, status
from app.web.app import create_app
from tests.conftest import Services, login, make_manager


def test_versions_and_status():
    assert compare("01.03.00.00", "01.02.09.99") == 1 and compare("8.0.2", "6.8.1+16182") == 1
    assert compare("01.10.00.00", "1.10") == 0 and compare(None, "1.0") is None
    assert status("01.03.00.00", "01.03.00.00") == "approved"
    assert status("6.8.1+16182", "8.0.2") == "older" and status("01.03.01.00", "01.03.00.00") == "newer"
    assert status(None, "8.0.2") == "unknown" and status("8.0.2", None) == "no_approved"


def test_guess_from_manufacturer_file_names():
    assert guess("offline-ota-p2s_v01.03.00.00-20260921090417.zip") == {"version": "01.03.00.00", "model": "P2S"}
    assert guess("offline-ota-p003_v01.10.00.00-20260330090748.zip")["model"] == "P1S"
    assert guess("COREONEL_COREONEL+_firmware_8.0.2.bbf") == {"version": "8.0.2", "model": "CORE One L"}
    assert guess("COREONE_COREONE+GEN2_firmware_8.0.2.bbf")["model"] == "CORE One"
    assert guess("noe.zip") == {"version": None, "model": None}


def _app(tmp_path, clock):
    services = Services(str(tmp_path / "data" / "printfarm.sqlite3"))
    services.auth.create_user("ola", "operatør-passord-1", "operator")
    m, _ = make_manager(clock)
    from app.features import Features
    Features(services.db).set("firmware", True, "test")  # off by default (Settings › Features)
    return create_app(m, services.auth, services.repo, start_manager=False), m


def _csrf(html):
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def test_upload_dedupe_download_and_roles(tmp_path, clock):
    app, m = _app(tmp_path, clock)
    body = b"PK\x03\x04" + b"x" * 2000
    with TestClient(app) as c:
        login(c, "ola", "operatør-passord-1")
        page = c.get("/firmware")
        assert page.status_code == 200 and "Upload firmware" in page.text
        r = c.post("/firmware/upload", data={"csrf": _csrf(page.text)},
                   files={"file": ("offline-ota-p2s_v01.03.00.00-20260921090417.zip", body, "application/zip")})
        assert r.status_code == 200 and "Firmware 01.03.00.00 for P2S uploaded" in r.text
        c.post("/firmware/upload", data={"csrf": _csrf(page.text)},
               files={"file": ("kopi.zip", body, "application/zip")}, follow_redirects=False)  # samme innhold
        files = app.state.firmware.files()
        assert len(files) == 1 and files[0]["model"] == "P2S" and len(files[0]["sha256"]) == 64
        assert c.get(f"/firmware/{files[0]['id']}/download").content == body
        bad = c.post("/firmware/upload", data={"csrf": _csrf(page.text)}, files={"file": ("x.exe", b"MZ", "application/x")})
        assert bad.status_code == 400
        # an operator cannot approve or delete
        assert c.post("/firmware/approve", data={"csrf": _csrf(page.text), "model": "P2S", "version": "01.03.00.00"},
                      follow_redirects=False).status_code in (303, 403)
        assert app.state.firmware.approved() == {}
    with TestClient(app) as c:
        login(c)
        page = c.get("/firmware")
        c.post("/firmware/approve", data={"csrf": _csrf(page.text), "model": "P1S", "version": "01.10.00.00"})
        assert app.state.firmware.approved()["P1S"]["version"] == "01.10.00.00"
        fid = app.state.firmware.files()[0]["id"]
        c.post(f"/firmware/{fid}/delete", data={"csrf": _csrf(page.text)})
        assert app.state.firmware.files() == [] and not any(app.state.firmware.folder.glob("*.zip"))
