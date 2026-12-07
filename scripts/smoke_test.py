"""Smoke test after an installation (docs/direction.md, recommendation 3). Changes nothing and takes about a
minute.

Checks:
- that the right version is running, and that the health check answers
- that the pages and the API answer 200
- that uploads reach the app (POST with Origin and a wrong CSRF must give 403 for CSRF, not for origin, 411 or
  502)
- that no start hangs, and that no send has waited long (with --ssh: reads the database read-only)
- printers connected

Usage:  .venv/bin/python scripts/smoke_test.py --url http://HOST:8000 [--ssh USER@HOST --key …] [--expect
1.0.0~rc.1]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from typing import Any, List, Optional, Tuple

PAGES = ["/", "/attention", "/files", "/files?view=list", "/jobs", "/jobs?tab=waiting", "/settings", "/log",
         "/api/wall", "/api/printers", "/api/activity", "/api/requests"]
DB_CHECK = """
import sqlite3, json, datetime
c = sqlite3.connect('file:/data/printfarm.sqlite3?mode=ro', uri=True)
now = datetime.datetime.now(datetime.timezone.utc)
def age(s):
    t = datetime.datetime.fromisoformat(s)
    return (now - (t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc))).total_seconds()
stuck = [(i, n, s, round(age(u) / 60)) for i, n, s, u in c.execute(
    "SELECT id, printer_name, state, updated_at FROM jobs WHERE outcome IS NULL AND state IN "
    "('START_REQUESTED','START_ACKED','START_UNCERTAIN','UPLOADING')") if age(u) > 600]
old = [(r[0], round(age(r[1]) / 60)) for r in c.execute(
    "SELECT r.id, r.created_at FROM print_requests r WHERE r.cancelled_at IS NULL AND NOT EXISTS "
    "(SELECT 1 FROM jobs j WHERE j.request_id = r.id AND j.state = 'START_OBSERVED')") if age(r[1]) > 3600]
holds = c.execute("SELECT COUNT(*) FROM printer_holds").fetchone()[0]
print(json.dumps({"stuck": stuck, "old_requests": old, "holds": holds}))
"""


class Check:
    def __init__(self) -> None:
        self.rows: List[Tuple[str, str, str]] = []

    def add(self, ok: Optional[bool], what: str, detail: str = "") -> None:
        self.rows.append(("OK" if ok else ("—" if ok is None else "FEIL"), what, detail))

    @property
    def failed(self) -> int:
        return sum(1 for r in self.rows if r[0] == "FEIL")


def http(method: str, url: str, data: Optional[bytes] = None, headers: Optional[dict] = None,
         timeout: float = 20.0) -> Tuple[int, bytes]:
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception:  # noqa: BLE001
        return 0, b""


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--url", default=os.environ.get("PRINTFARM_URL"), required=not os.environ.get("PRINTFARM_URL"))
    ap.add_argument("--ssh", default=os.environ.get("PRINTFARM_VM"))
    ap.add_argument("--key", default=os.environ.get("PRINTFARM_VM_KEY", ""))
    ap.add_argument("--dir", default=os.environ.get("PRINTFARM_VM_DIR", "printfarm"))
    ap.add_argument("--expect", help="the version that should run (the beginning is enough, for example 0.4.0~beta.8.135)")
    a = ap.parse_args(argv)
    base = a.url.rstrip("/")
    c = Check()

    st, body = http("GET", base + "/healthz")
    c.add(st == 200, "Health check", f"{st} {body[:60].decode(errors='replace')}")
    st, body = http("GET", base + "/admin/update")
    # The first <dd><code>…</code> on the Update page is the running version (independent of language)
    m = re.search(r"<dd><code>([0-9][^<]*)</code></dd>", body.decode(errors="replace"))
    ver = m.group(1) if m else "?"
    c.add((ver.startswith(a.expect) if a.expect else None) if ver != "?" else None, "Version", ver)

    bad = []
    for p in PAGES:
        s, _ = http("GET", base + p)
        if s != 200:
            bad.append(f"{p} {s}")
    c.add(not bad, f"Pages and API ({len(PAGES)})", ", ".join(bad) or "all 200")

    boundary = "----smoketest"
    form = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"csrf\"\r\n\r\nfeil\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"r.gcode\"\r\n"
            f"Content-Type: application/octet-stream\r\n\r\nG28\r\n--{boundary}--\r\n").encode()
    # Origin as a browser sends it, so a proxy in front that does not pass Host through is caught
    origin = base.split("/", 3)[0] + "//" + base.split("/", 3)[2]
    s, body = http("POST", base + "/files", form, {"Content-Type": f"multipart/form-data; boundary={boundary}",
                                                    "Origin": origin})
    cross = b"Cross-origin" in body
    c.add(s == 403 and not cross, "Upload reaches the app (as a browser)",
          f"{s} {'rejected as another origin ' if cross else ''}(403 expected: rejected on CSRF, not 411 or 502)")

    s, body = http("GET", base + "/api/printers")
    if s == 200:
        conn = Counter(p.get("connection") for p in json.loads(body))
        c.add(None, "Printers", ", ".join(f"{k} {v}" for k, v in conn.most_common()))

    if a.ssh:
        py = "/opt/printfarm/python/bin/python3"
        remote = f"cd {shlex.quote(a.dir)} && docker compose exec -T printfarm {py} -I -c {shlex.quote(DB_CHECK)}"
        r = subprocess.run(["ssh", "-o", "BatchMode=yes", *(["-i", a.key] if a.key else []), a.ssh, remote],
                           capture_output=True, text=True, timeout=60)
        if r.returncode == 0:
            d = json.loads(r.stdout.strip().splitlines()[-1])
            c.add(not d["stuck"], "No start hangs (> 10 min)",
                  "; ".join(f"job {i} on {n}: {s} for {m} min" for i, n, s, m in d["stuck"]) or "none")
            c.add(not d["old_requests"], "No send waits over 1 hour",
                  "; ".join(f"send {i}: {m} min" for i, m in d["old_requests"][:10]) or "none")
            c.add(None, "Holds on printers", str(d["holds"]))
        else:
            c.add(False, "Database check over ssh", r.stderr.strip()[:200])

    w = max(len(r[1]) for r in c.rows)
    for res, what, detail in c.rows:
        print(f"{res:>4}  {what:<{w}}  {detail}")
    print(f"\n{'OK' if not c.failed else f'{c.failed} FAILED'}")
    return 0 if not c.failed else 1


if __name__ == "__main__":
    sys.exit(main())
