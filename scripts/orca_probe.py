#!/usr/bin/env python3
"""A stand-in server that shows what OrcaSlicer sends, for the trials in docs/design/orca-link.md.

It answers as the print hosts OrcaSlicer knows (OctoPrint, PrusaLink, Repetier, Moonraker), accepts every
upload, and prints each request: the address, the headers that matter, the form fields, and the name and size
of an uploaded file. It starts nothing, talks to no printer and keeps no file unless --keep names a folder.

    python3 scripts/orca_probe.py                 # listens on port 8765 on every address of this machine
    python3 scripts/orca_probe.py --port 9000 --log probe.log --keep uploads/

Only Python's own library is used, so it runs on any PC with Python 3.8 or newer. Open http://<this machine>:8765/
in a browser for the page with the trial links. Anyone on the network can reach it while it runs: stop it with
Ctrl+C when the trials are done.
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
import time
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, urlsplit

MAX_BODY = 2 << 30
SHOWN_HEADERS = ("host", "user-agent", "content-type", "content-length", "x-api-key", "authorization", "cookie",
                 "origin", "referer")
# The farm as the answers describe it. Free text on purpose: the trial is whether OrcaSlicer shows it.
PRINTERS = ["Any free P1S", "Any free CORE One", "Any free H2S"]


def slug(name: str) -> str:
    """The name as Repetier puts it in an address. OrcaSlicer 2.5.3 writes the slug into the address as it is,
    so a slug with a space in it gives a request no server can read (tried 2026-12-07)."""
    return name.lower().replace(" ", "-")


GROUPS = ["#", "Rack 1", "Rack 2", "Row A"]
LANES = {
    "lane1": {"lane": "0", "color": "#1A1A1A", "material": "PETG", "bed_temp": 80, "nozzle_temp": 250,
              "filament_id": "", "name": "Black PETG"},
    "lane2": {"lane": "1", "color": "#E8E8E8", "material": "PLA", "bed_temp": 60, "nozzle_temp": 215,
              "filament_id": "", "name": "White PLA"},
}

CUBE = """solid cube
facet normal 0 0 -1
 outer loop
  vertex 0 0 0
  vertex 0 10 0
  vertex 10 10 0
 endloop
endfacet
facet normal 0 0 -1
 outer loop
  vertex 0 0 0
  vertex 10 10 0
  vertex 10 0 0
 endloop
endfacet
facet normal 0 0 1
 outer loop
  vertex 0 0 10
  vertex 10 10 10
  vertex 0 10 10
 endloop
endfacet
facet normal 0 0 1
 outer loop
  vertex 0 0 10
  vertex 10 0 10
  vertex 10 10 10
 endloop
endfacet
facet normal 0 -1 0
 outer loop
  vertex 0 0 0
  vertex 10 0 0
  vertex 10 0 10
 endloop
endfacet
facet normal 0 -1 0
 outer loop
  vertex 0 0 0
  vertex 10 0 10
  vertex 0 0 10
 endloop
endfacet
facet normal 0 1 0
 outer loop
  vertex 0 10 0
  vertex 10 10 10
  vertex 10 10 0
 endloop
endfacet
facet normal 0 1 0
 outer loop
  vertex 0 10 0
  vertex 0 10 10
  vertex 10 10 10
 endloop
endfacet
facet normal -1 0 0
 outer loop
  vertex 0 0 0
  vertex 0 10 10
  vertex 0 10 0
 endloop
endfacet
facet normal -1 0 0
 outer loop
  vertex 0 0 0
  vertex 0 0 10
  vertex 0 10 10
 endloop
endfacet
facet normal 1 0 0
 outer loop
  vertex 10 0 0
  vertex 10 10 0
  vertex 10 10 10
 endloop
endfacet
facet normal 1 0 0
 outer loop
  vertex 10 0 0
  vertex 10 10 10
  vertex 10 0 10
 endloop
endfacet
endsolid cube
"""

PAGE = """<!doctype html>
<html lang="en"><meta charset="utf-8"><title>OrcaSlicer probe</title>
<style>body{font:16px/1.5 system-ui,sans-serif;max-width:46em;margin:2em auto;padding:0 1em}
code,pre{background:#eee;padding:.1em .3em;border-radius:4px}pre{padding:.6em;overflow:auto}li{margin:.5em 0}</style>
<h1>OrcaSlicer probe</h1>
<p>This page is served by <code>scripts/orca_probe.py</code>. Every request it gets is printed where it runs.</p>
<h2>Trial 4: a link that opens a file in OrcaSlicer</h2>
<p>Press each link on the PC where OrcaSlicer is installed. The probe's log shows whether OrcaSlicer fetched the file.</p>
<ul>
<li><a href="orcaslicer://open?file=__BASE__/sample/cube.stl">orcaslicer://open?file=__BASE__/sample/cube.stl</a></li>
<li><a href="orcaslicer://open?file=__ENC__">the same with the address percent-encoded</a></li>
<li><a href="orcaslicer://open?file=__BASE__/sample/once/__TICKET__/cube.stl">an address with a one-time part in it</a></li>
</ul>
<h2>Trial 5: this page in the Device tab</h2>
<p>Set "Device UI" in the printer preset to <code>__BASE__/</code> and open the Device tab.</p>
<ul>
<li>Visits from this window (kept in a cookie): <b id="visits">?</b>. Close OrcaSlicer, open it again and look at the number:
 if it went up, the web view keeps cookies, and a sign-in would be kept too.</li>
<li>The key OrcaSlicer adds to this page's own requests: <b id="key">?</b></li>
<li>The window as the page sees it: <span id="ua"></span></li>
</ul>
<script src="__PREFIX__/probe.js"></script>
</html>
"""

SCRIPT = """(function () {
  var base = document.currentScript.src.replace(/probe\\.js.*$/, "");
  document.getElementById("ua").textContent = navigator.userAgent + " · " + window.innerWidth + "×" + window.innerHeight;
  function ask() {
    fetch(base + "echo").then(function (r) { return r.json(); }).then(function (d) {
      document.getElementById("visits").textContent = d.visits;
      document.getElementById("key").textContent = d.key || "none (yet)";
    });
  }
  ask();
  setTimeout(ask, 2000);  // OrcaSlicer adds the key after the page has loaded
})();
"""


def tail(path: str, *ends: str) -> bool:
    """True when the address ends with one of these, whatever stands before it (trial 3: a host with a path)."""
    return any(path == e or path.endswith("/" + e.lstrip("/")) for e in ends)


class Probe(BaseHTTPRequestHandler):
    server_version = "orca-probe/1"
    protocol_version = "HTTP/1.1"
    log_file: Optional[Any] = None
    keep: Optional[Path] = None
    count = 0

    # --- the log ---------------------------------------------------------------------------------
    def say(self, text: str) -> None:
        sys.stdout.write(text + "\n")
        sys.stdout.flush()
        if Probe.log_file:
            Probe.log_file.write(text + "\n")
            Probe.log_file.flush()

    def log_message(self, fmt: str, *args: Any) -> None:  # the standard access line is replaced by ours
        pass

    def describe(self, fields: List[Tuple[str, str]], note: str) -> None:
        Probe.count += 1
        self.say(f"\n#{Probe.count} {time.strftime('%H:%M:%S')} from {self.client_address[0]}")
        self.say(f"  {self.command} {self.path}")
        for name in SHOWN_HEADERS:
            value = self.headers.get(name)
            if value:
                self.say(f"  {name}: {value}")
        for name, value in fields:
            self.say(f"  field {name} = {value}")
        self.say(f"  -> {note}")

    # --- reading -----------------------------------------------------------------------------------
    def body(self) -> bytes:
        try:
            n = int(self.headers.get("content-length") or 0)
        except ValueError:
            n = 0
        if n < 0 or n > MAX_BODY:
            return b""
        return self.rfile.read(n) if n else b""

    def form(self, raw: bytes) -> List[Tuple[str, str]]:
        """The fields of the request, an uploaded file as its name and size."""
        ctype = self.headers.get("content-type", "")
        if ctype.startswith("multipart/form-data"):
            msg = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + ctype.encode("latin-1") + b"\r\n\r\n" + raw)
            out = []
            for part in msg.iter_parts():
                name = part.get_param("name", header="content-disposition") or "?"
                filename = part.get_filename()
                data = part.get_payload(decode=True) or b""
                if filename is not None:
                    out.append((str(name), f"<file {filename!r}, {len(data)} bytes, starts {data[:4]!r}>"))
                    if Probe.keep is not None:
                        Probe.keep.mkdir(parents=True, exist_ok=True)
                        (Probe.keep / f"{Probe.count + 1:03d}-{Path(filename).name}").write_bytes(data)
                else:
                    out.append((str(name), data.decode("utf-8", "replace")))
            return out
        if ctype.startswith("application/x-www-form-urlencoded"):
            return [(k, v) for k, vs in parse_qs(raw.decode("utf-8", "replace")).items() for v in vs]
        if raw:
            return [("body", raw[:400].decode("utf-8", "replace"))]
        return []

    # --- answering ---------------------------------------------------------------------------------
    def send(self, status: int, body: bytes, ctype: str, extra: Optional[Dict[str, str]] = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json(self, data: Any, status: int = 200, extra: Optional[Dict[str, str]] = None) -> None:
        self.send(status, json.dumps(data).encode("utf-8"), "application/json", extra)

    def base(self) -> str:
        return "http://" + (self.headers.get("host") or f"{self.server.server_address[0]}:{self.server.server_address[1]}")

    def visits(self) -> int:
        for part in (self.headers.get("cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "probe_visits" and v.isdigit():
                return int(v)
        return 0

    def do_GET(self) -> None:
        self.handle_any()

    do_POST = do_PUT = do_DELETE = do_HEAD = do_GET

    def do_OPTIONS(self) -> None:
        self.describe([], "204, everything allowed")
        self.send(204, b"", "text/plain", {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*",
                                           "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE"})

    def handle_any(self) -> None:
        raw = self.body()
        fields = self.form(raw)
        url = urlsplit(self.path)
        path, query = url.path.rstrip("/") or "/", url.query
        name = next((v.split("'")[1] for k, v in fields if v.startswith("<file '")), "upload.gcode")

        # OctoPrint and PrusaLink
        if tail(path, "api/version"):
            self.describe(fields, "OctoPrint version (the connection test)")
            return self.json({"api": "0.1", "server": "1.9.0", "text": "OctoPrint 1.9.0"})
        if tail(path, "api/files/local") or "/api/files/" in path + "/" or "/api/v1/files/" in path + "/":
            self.describe(fields, "upload accepted, OctoPrint or PrusaLink style")
            return self.json({"done": True, "files": {"local": {"name": name, "origin": "local", "path": name}}}, 201)
        if tail(path, "api/v1/storage"):
            self.describe(fields, "PrusaLink storage list")
            return self.json({"storage_list": [
                {"path": "/usb/", "name": "usb", "type": "USB", "read_only": False, "available": True},
                {"path": "/local/", "name": "Archive", "type": "LOCAL", "read_only": False, "available": True}]})
        if tail(path, "api/v1/info", "api/v1/status", "api/printer", "api/job"):
            self.describe(fields, "a status question, answered as an idle printer")
            return self.json({"printer": {"state": "IDLE"}, "state": {"text": "Operational"}, "name": "probe"})

        # Repetier
        if tail(path, "printer/info"):
            self.describe(fields, "Repetier info (the connection test)")
            return self.json({"name": "Repetier-Server", "software": "Repetier-Server", "version": "1.4.0",
                              "printers": [{"slug": slug(p), "name": p, "active": True} for p in PRINTERS]})
        if tail(path, "printer/list"):
            self.describe(fields, f"Repetier printer list: {PRINTERS}")
            return self.json({"data": [{"slug": slug(p), "name": p, "active": True, "online": 1} for p in PRINTERS]})
        if "/printer/api/" in path:
            self.describe(fields, f"Repetier call; groups {GROUPS} if it asked for them")
            return self.json({"groupNames": GROUPS})
        if "/printer/job/" in path or "/printer/model/" in path:
            self.describe(fields, "upload accepted, Repetier style (job = print now, model = store)")
            return self.json({"data": [{"name": name}]})

        # Moonraker (the print host and the printer agent)
        if tail(path, "server/info"):
            self.describe(fields, "Moonraker info (the connection test)")
            return self.json({"result": {"klippy_connected": True, "klippy_state": "ready", "moonraker_version": "v0.9.3",
                                         "api_version": [1, 5, 0], "api_version_string": "1.5.0",
                                         "components": ["database", "file_manager", "job_queue"]}})
        if tail(path, "server/files/roots"):
            self.describe(fields, "Moonraker storage roots")
            return self.json({"result": [{"name": "gcodes", "path": "/gcodes", "permissions": "rw"},
                                         {"name": "Archive", "path": "/archive", "permissions": "rw"}]})
        if tail(path, "server/files/upload"):
            self.describe(fields, "upload accepted, Moonraker style")
            started = any(k == "print" and v == "true" for k, v in fields)
            return self.json({"result": {"item": {"path": name, "root": "gcodes"}, "print_started": started,
                                         "print_queued": False, "action": "create_file"},
                              "item": {"path": name, "root": "gcodes"}, "print_started": started}, 201)
        if tail(path, "server/files/directory"):
            self.describe(fields, "Moonraker file list (empty)")
            return self.json({"result": {"dirs": [], "files": [], "disk_usage": {"total": 1 << 30, "used": 0, "free": 1 << 30},
                                         "root_info": {"name": "gcodes", "permissions": "rw"}}})
        if tail(path, "server/database/item"):
            self.describe(fields, f"Moonraker database, namespace asked: {parse_qs(query).get('namespace')}; lanes sent")
            return self.json({"result": {"namespace": "lane_data", "key": None, "value": LANES}})
        if tail(path, "printer/objects/list"):
            self.describe(fields, "Moonraker object list")
            return self.json({"result": {"objects": ["print_stats", "virtual_sdcard", "extruder", "heater_bed", "fan",
                                                     "toolhead", "gcode_move"]}})
        if tail(path, "printer/objects/query"):
            self.describe(fields, "Moonraker status, answered as an idle printer")
            return self.json({"result": {"eventtime": time.time(), "status": {
                "print_stats": {"state": "standby", "filename": "", "print_duration": 0, "total_duration": 0},
                "virtual_sdcard": {"progress": 0, "is_active": False},
                "extruder": {"temperature": 24.0, "target": 0}, "heater_bed": {"temperature": 23.0, "target": 0},
                "fan": {"speed": 0}}}})
        if tail(path, "printer/print/start", "printer/gcode/script", "printer/info"):
            self.describe(fields, "A START OR A COMMAND WAS SENT. Answered ok; nothing happens here")
            return self.json({"result": "ok"})

        # The trial page, the sample file and the Device tab
        if tail(path, "sample/cube.stl") or ("/sample/once/" in path and path.endswith("/cube.stl")):
            self.describe(fields, "the sample file was fetched (trial 4)")
            return self.send(200, CUBE.encode("ascii"), "model/stl",
                             {"Content-Disposition": 'attachment; filename="cube.stl"'})
        if tail(path, "echo"):
            n = self.visits()
            self.describe(fields, "the page's own request (trial 5): look at x-api-key and cookie above")
            return self.json({"visits": n, "key": self.headers.get("x-api-key") or ""})
        if tail(path, "probe.js"):
            return self.send(200, SCRIPT.encode("utf-8"), "text/javascript")
        if self.command == "GET" and "text/html" in (self.headers.get("accept") or ""):
            n = self.visits() + 1
            prefix = "" if path == "/" else path
            base = self.base() + prefix
            page = (PAGE.replace("__ENC__", quote(base + "/sample/cube.stl", safe=""))
                    .replace("__BASE__", base).replace("__PREFIX__", prefix)
                    .replace("__TICKET__", f"{int(time.time()) % 100000:05d}"))
            self.describe(fields, f"the trial page, visit {n} from this window")
            return self.send(200, page.encode("utf-8"), "text/html; charset=utf-8",
                             {"Set-Cookie": f"probe_visits={n}; Max-Age=31536000; Path=/; SameSite=Lax"})

        self.describe(fields, "NOT KNOWN: answered 404. Tell us about this line")
        self.json({"error": "not known to the probe", "path": path}, 404)


def addresses(port: int) -> List[str]:
    found = {"127.0.0.1"}
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))  # no packet is sent: this only asks which address would be used
        found.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return [f"http://{a}:{port}/" for a in sorted(found)]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--bind", default="0.0.0.0", help="the address to listen on (127.0.0.1 = this machine only)")
    ap.add_argument("--log", help="also write the log to this file")
    ap.add_argument("--keep", help="keep uploaded files in this folder (otherwise they are dropped)")
    args = ap.parse_args()
    if args.log:
        Probe.log_file = open(args.log, "a", encoding="utf-8")
    if args.keep:
        Probe.keep = Path(args.keep)
    server = ThreadingHTTPServer((args.bind, args.port), Probe)
    print("OrcaSlicer probe. Use one of these as the print host in OrcaSlicer, and open it in a browser:")
    for a in addresses(args.port) if args.bind == "0.0.0.0" else [f"http://{args.bind}:{args.port}/"]:
        print("  " + a)
    print("Any key works. Uploads are " + (f"kept in {args.keep}" if args.keep else "dropped") + ". Stop with Ctrl+C.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
