"""Setup file for new Prusa printers: ``prusa_printer_settings.ini`` for the USB stick (roadmap, before beta item
5).

Only what Prusa documents is included:
- Wi-Fi: "Wi-Fi and Prusa Connect/Link setup (CORE One, MK4/S, MK3.9, MK3.5, XL, MINI/+)",
  help.prusa3d.com/g413293,
  step 8: ``ssid=`` on the second line and ``psk=`` on the third. The first line is the section ``[wifi]``.
- Host name, fixed IP and DNS: "How to set a Static IP Address", help.prusa3d.com/article/695648:
  ``[network]`` with ``hostname=`` and ``dns4=`` (addresses separated by ``;``), and ``[eth::ipv4]`` or
  ``[wifi::ipv4]`` with ``type=static``, ``addr=``, ``mask=`` and ``gw=``. The host name requires firmware
  6.1.2.

The PrusaLink password is not in the file. It is read from the printer's screen (Settings > Network >
PrusaLink) and entered in the app, so that it is never on a USB stick. The Wi-Fi password is in plain text in
the file if it is filled in, and the page says so.
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import List, Optional

from app.i18n import Msg

HOSTNAME = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$")
FILENAME = "prusa_printer_settings.ini"


class SetupFileError(ValueError):
    def __init__(self, msg: Msg) -> None:
        super().__init__(msg.key)
        self.msg = msg


@dataclass
class PrusaSetup:
    hostname: str = ""
    link: str = "eth"            # eth or wifi
    ssid: str = ""
    psk: str = ""
    static: bool = False
    addr: str = ""
    mask: str = ""
    gw: str = ""
    dns: str = ""


def _ip(value: str, field: str) -> str:
    try:
        return str(ipaddress.IPv4Address(value.strip()))
    except ValueError:
        raise SetupFileError(Msg("setupfile.err.ip", field=field)) from None


def _plain(value: str, field: str, low: int, high: int) -> str:
    if not low <= len(value.encode("utf-8")) <= high or any(ord(c) < 32 for c in value):
        raise SetupFileError(Msg("setupfile.err.field", field=field))
    return value


def prusa_ini(s: PrusaSetup) -> str:
    """The content of ``prusa_printer_settings.ini``. Raises ``SetupFileError`` with a text for the operator.
    """
    lines: List[str] = []
    network: List[str] = []
    if s.link not in ("eth", "wifi"):
        raise SetupFileError(Msg("setupfile.err.field", field="link"))
    if s.link == "wifi":
        ssid = _plain(s.ssid, "SSID", 1, 32)
        psk = _plain(s.psk, "psk", 8, 63)
        lines += ["[wifi]", f"ssid={ssid}", f"psk={psk}", ""]
    host = s.hostname.strip().lower()
    if host:
        if not HOSTNAME.match(host):
            raise SetupFileError(Msg("setupfile.err.hostname"))
        network.append(f"hostname={host}")
    if s.static:
        addr, mask, gw = _ip(s.addr, "addr"), _ip(s.mask, "mask"), _ip(s.gw, "gw")
        net = ipaddress.IPv4Network(f"{addr}/{mask}", strict=False)
        if ipaddress.IPv4Address(gw) not in net:
            raise SetupFileError(Msg("setupfile.err.gateway"))
        lines += [f"[{s.link}::ipv4]", "type=static", f"addr={addr}", f"mask={mask}", f"gw={gw}", ""]
        dns = [d for d in re.split(r"[;,\s]+", s.dns.strip()) if d]
        if dns:
            network.append("dns4=" + ";".join(_ip(d, "dns") for d in dns[:2]))
    if network:
        lines += ["[network]", *network, ""]
    if not lines:
        raise SetupFileError(Msg("setupfile.err.empty"))
    return "\n".join(lines)


def from_form(data: dict) -> PrusaSetup:
    return PrusaSetup(hostname=str(data.get("hostname", "")), link=str(data.get("link", "eth")),
                      ssid=str(data.get("ssid", "")), psk=str(data.get("psk", "")),
                      static=data.get("ip_mode") == "static", addr=str(data.get("addr", "")),
                      mask=str(data.get("mask", "")), gw=str(data.get("gw", "")), dns=str(data.get("dns", "")))


def suggested_host(name: Optional[str]) -> str:
    """"CORE One 07" → "core-one-07", for suggestions in the form."""
    base = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return base[:32].strip("-")
