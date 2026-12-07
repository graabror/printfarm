"""Anonymisation of recordings from Bambu printers before they can become test samples.

Removes what identifies the printer, the network or the customer. The structure and all technical values
(states, temperatures, AMS setup, HMS codes, nozzles) are kept, because they are what the tests need.

- Serial number (everywhere it appears, also inside text and topics) → ``SERIAL00000000``
- IPv4 addresses → ``192.0.2.x`` (documentation network, RFC 5737). The same address gives the same
  replacement.
- IP addresses as numbers (``net.info[].ip``, mask, gateway) → 0
- Names of jobs and files, project, job and profile IDs → neutral values of the same form
- Camera URLs, RFID/spool IDs and network names → content removed
"""
from __future__ import annotations

import re
from typing import Any, Dict

SERIAL_PLACEHOLDER = "SERIAL00000000"
# Valid octets without a leading zero, so version numbers such as "01.10.00.00" are not taken for addresses.
_OCTET = r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"
IPV4 = re.compile(rf"(?<![\d.]){_OCTET}(?:\.{_OCTET}){{3}}(?![\d.])")

# Fields where the whole value is replaced (key → replacement). Numbers stay numbers.
REPLACE: Dict[str, Any] = {
    "subtask_name": "job_name",
    "gcode_file": "job_name.gcode.3mf",
    "file": "job_name.gcode.3mf",
    "project_id": "0",
    "profile_id": "0",
    "subtask_id": "0",
    "task_id": "0",
    "job_id": "0",
    "design_id": "0",
    "model_id": "0",
    "ipcam_dev": "",
    "rtsp_url": "",
    "tutk_server": "",
    "tray_uuid": "00000000000000000000000000000000",
    "tag_uid": "0000000000000000",
    "ssid": "",
    "wifi": "",
    "name": "anon",
    "dev_name": "anon",
    "sn": SERIAL_PLACEHOLDER,
    "dev_id": SERIAL_PLACEHOLDER,
    "printer_name": "anon",
    "user_id": "0",
    "mac": "00:00:00:00:00:00",
}
# Network fields Bambu sends as integers (the address packed into a number). Replaced with 0.
NUMERIC_NET = {"ip", "mask", "gw", "gateway", "dns"}
# Do not anonymise "name" where it is a technical module (get_version: module[].name = "ota", "ams/0" …).
KEEP_NAME_PARENTS = {"module"}


class Anonymizer:
    def __init__(self, serial: str) -> None:
        self.serial = serial.strip()
        self._ips: Dict[str, str] = {}

    def _ip(self, m: "re.Match[str]") -> str:
        ip = m.group(0)
        if ip not in self._ips:
            self._ips[ip] = f"192.0.2.{len(self._ips) + 1}"
        return self._ips[ip]

    def text(self, s: str) -> str:
        if self.serial:
            s = s.replace(self.serial, SERIAL_PLACEHOLDER)
        return IPV4.sub(self._ip, s)

    def value(self, v: Any, key: str = "", parent: str = "") -> Any:
        if isinstance(v, dict):
            return {k: self.value(x, k, key) for k, x in v.items()}
        if isinstance(v, list):
            return [self.value(x, key, parent) for x in v]
        if key in NUMERIC_NET and isinstance(v, int) and not isinstance(v, bool):
            return 0
        if key in REPLACE and not (key == "name" and parent in KEEP_NAME_PARENTS):
            rep = REPLACE[key]
            if isinstance(v, (int, float)) and not isinstance(v, bool) and isinstance(rep, str) and rep.isdigit():
                return int(rep)
            return rep if isinstance(v, str) or v is None else v
        if isinstance(v, str):
            return self.text(v)
        return v
