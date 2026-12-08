"""Setup file for Prusa (prusa_printer_settings.ini) and the "Connect a new printer" page."""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from app import setup_files as sf
from tests.conftest import login
from tests.test_web import build


def test_wifi_lines_follow_prusa_order():
    ini = sf.prusa_ini(sf.PrusaSetup(hostname="core-one-07", link="wifi", ssid="Farm", psk="hemmelig-123"))
    lines = ini.splitlines()
    assert lines[:3] == ["[wifi]", "ssid=Farm", "psk=hemmelig-123"]  # ssid on line 2, psk on line 3 (g413293)
    assert "[network]" in lines and "hostname=core-one-07" in lines
    assert not any(" =" in l or "= " in l for l in lines)


def test_static_ip_for_cable():
    ini = sf.prusa_ini(sf.PrusaSetup(link="eth", static=True, addr="192.0.2.42", mask="255.255.255.0",
                                     gw="192.0.2.1", dns="192.0.2.53; 192.0.2.54"))
    assert "[eth::ipv4]\ntype=static\naddr=192.0.2.42\nmask=255.255.255.0\ngw=192.0.2.1" in ini
    assert "dns4=192.0.2.53;192.0.2.54" in ini and "[wifi]" not in ini


@pytest.mark.parametrize("setup, key", [
    (sf.PrusaSetup(), "setupfile.err.empty"),
    (sf.PrusaSetup(hostname="Core One"), "setupfile.err.hostname"),
    (sf.PrusaSetup(link="wifi", ssid="Farm", psk="kort"), "setupfile.err.field"),
    (sf.PrusaSetup(link="wifi", ssid="Farm\n[x]", psk="langt-nok-1"), "setupfile.err.field"),
    (sf.PrusaSetup(static=True, addr="192.0.2.300", mask="255.255.255.0", gw="192.0.2.1"), "setupfile.err.ip"),
    (sf.PrusaSetup(static=True, addr="192.0.2.4", mask="255.255.255.0", gw="198.51.100.1"), "setupfile.err.gateway"),
])
def test_invalid_input_is_refused(setup, key):
    with pytest.raises(sf.SetupFileError) as exc:
        sf.prusa_ini(setup)
    assert exc.value.msg.key == key


def test_page_and_download_for_admin_only(clock, services):
    services.auth.create_user("operator2", "operator-passord-1", "operator")
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        c.get("/lang/nb")
        page = c.get("/admin/printers/setup")
        assert page.status_code == 200 and "LAN Only Mode" in page.text
        assert 'href="/admin/printers/setup"' in c.get("/admin/printers").text
        tok = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
        r = c.post("/admin/printers/setup/prusa.ini", data={"csrf": tok, "hostname": "core-one-07", "link": "wifi",
                                                             "ssid": "Farm", "psk": "hemmelig-123", "ip_mode": "dhcp"})
        assert r.status_code == 200 and "prusa_printer_settings.ini" in r.headers["content-disposition"]
        assert r.text.startswith("[wifi]\nssid=Farm\npsk=hemmelig-123")
        bad = c.post("/admin/printers/setup/prusa.ini", data={"csrf": tok, "hostname": "X Y", "psk": "hemmelig-123"})
        assert bad.status_code == 400 and "hemmelig-123" not in bad.text
        log = services.auth.db.all("SELECT detail FROM audit_log WHERE action = 'setup_file_prusa'")
        assert log and "hemmelig" not in str([dict(r) for r in log])
    with TestClient(app) as c:
        login(c, "operator2", "operator-passord-1")
        assert c.get("/admin/printers/setup", follow_redirects=False).status_code in (303, 403)
