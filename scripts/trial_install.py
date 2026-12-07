"""Trial installation (docs/direction.md, recommendation 1): run the code in the working folder against a copy of
the VM's database.

1. Fetches a copy of the database from the VM with SQLite backup inside the container (read only).
2. Turns off all the printers in the copy, so the local app NEVER connects to real printers (the VM is the
   active one).
3. Starts the app from the working folder against the copy on a port of its own. Migrations and clean-up at
   start-up run.
4. Reports what changed in the database, whether the pages answer, and errors in the log. Stops the app.

The copy is in data/trial-install/ (outside Git). It contains the printer setup, but not the key (secret.key),
so the secrets cannot be read.

Usage:  .venv/bin/python scripts/trial_install.py --ssh user@HOST --key ~/.ssh/key
        .venv/bin/python scripts/trial_install.py --db copy.sqlite3     (a copy you already have)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "data" / "trial-install"
PAGES = ["/", "/attention", "/files", "/files?view=list", "/jobs", "/jobs?tab=waiting", "/settings",
         "/admin/printers", "/admin/racks", "/admin/start-rules", "/admin/update", "/log", "/api/wall", "/api/printers",
         "/api/activity", "/api/requests", "/healthz"]
COPY_CMD = ("import sqlite3,sys; s=sqlite3.connect('file:/data/printfarm.sqlite3?mode=ro',uri=True); "
            "d=sqlite3.connect('/tmp/pf-copy.sqlite3'); s.backup(d); d.close(); "
            "sys.stdout.buffer.write(open('/tmp/pf-copy.sqlite3','rb').read())")


def fetch_copy(target: str, key: str, folder: str, out: Path) -> None:
    py = "/opt/printfarm/python/bin/python3"
    remote = f"cd {shlex.quote(folder)} && docker compose exec -T printfarm {py} -I -c {shlex.quote(COPY_CMD)}"
    cmd = ["ssh", "-o", "BatchMode=yes", *(["-i", key] if key else []), target, remote]
    data = subprocess.run(cmd, capture_output=True, timeout=300, check=True).stdout
    if not data.startswith(b"SQLite format 3"):
        raise SystemExit("did not get an SQLite file from the VM")
    out.write_bytes(data)


def snapshot(db: Path) -> Dict[str, Any]:
    c = sqlite3.connect(str(db))
    c.row_factory = sqlite3.Row
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    snap: Dict[str, Any] = {"schema": c.execute("PRAGMA user_version").fetchone()[0], "counts": {}}
    for t in sorted(tables):
        snap["counts"][t] = c.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
    if "jobs" in tables:
        snap["jobs_by_state"] = dict(c.execute("SELECT state, COUNT(*) FROM jobs GROUP BY state").fetchall())
    if "print_requests" in tables:
        snap["requests_open"] = c.execute("SELECT COUNT(*) FROM print_requests WHERE cancelled_at IS NULL").fetchone()[0]
        snap["requests_cancelled_by_system"] = c.execute(
            "SELECT COUNT(*) FROM print_requests WHERE cancelled_by = 'system'").fetchone()[0]
    if "settings" in tables:
        snap["settings_keys"] = sorted(r[0] for r in c.execute("SELECT key FROM settings"))
    if "printer_holds" in tables:
        snap["holds"] = c.execute("SELECT COUNT(*) FROM printer_holds").fetchone()[0]
    c.close()
    return snap


def disable_printers(db: Path) -> int:
    c = sqlite3.connect(str(db))
    n = c.execute("UPDATE printers SET enabled = 0").rowcount
    c.commit()
    c.close()
    return n


def get(url: str, timeout: float = 15.0) -> int:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            r.read()
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:  # noqa: BLE001
        return 0


def run_app(data_dir: Path, port: int, log: Path, wait_s: float) -> List[str]:
    # Login off (as on the VM), no simulated printers, and no real ones: all are turned off in the copy.
    env = {**os.environ, "PRINTFARM_DATA_DIR": str(data_dir), "PRINTFARM_SIM_FLEET": "", "PRINTFARM_REQUIRE_LOGIN": "off"}
    with open(log, "w") as lf:
        p = subprocess.Popen([str(ROOT / ".venv" / "bin" / "python"), "-m", "uvicorn", "app.main:app", "--host",
                              "127.0.0.1", "--port", str(port), "--workers", "1"], cwd=ROOT, env=env, stdout=lf,
                             stderr=subprocess.STDOUT)
        try:
            base = f"http://127.0.0.1:{port}"
            end = time.time() + 60
            while time.time() < end and get(base + "/healthz", 2) == 0:
                time.sleep(0.5)
            time.sleep(wait_s)  # let start-up, queue and reconciliation run a few rounds
            return [f"{get(base + u):>3} {u}" for u in PAGES]
        finally:
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()


def diff(before: Dict[str, Any], after: Dict[str, Any]) -> List[str]:
    out = [f"Schema: {before['schema']} → {after['schema']}"]
    for t in sorted(set(before["counts"]) | set(after["counts"])):
        a, b = before["counts"].get(t), after["counts"].get(t)
        if a != b:
            out.append(f"Table {t}: {a} → {b}")
    for k in ("jobs_by_state", "requests_open", "requests_cancelled_by_system", "holds"):
        if before.get(k) != after.get(k):
            out.append(f"{k}: {before.get(k)} → {after.get(k)}")
    new_keys = sorted(set(after.get("settings_keys", [])) - set(before.get("settings_keys", [])))
    if new_keys:
        out.append("New settings: " + ", ".join(new_keys))
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--ssh", default=os.environ.get("PRINTFARM_VM"), help="USER@HOST (or PRINTFARM_VM)")
    ap.add_argument("--key", default=os.environ.get("PRINTFARM_VM_KEY", ""))
    ap.add_argument("--dir", default=os.environ.get("PRINTFARM_VM_DIR", "printfarm"))
    ap.add_argument("--db", type=Path, help="use a copy you already have")
    ap.add_argument("--port", type=int, default=8030)
    ap.add_argument("--wait", type=float, default=15.0, help="seconds the app may run before the check")
    a = ap.parse_args(argv)
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    db = WORK / "printfarm.sqlite3"
    if a.db:
        shutil.copy2(a.db, db)
    elif a.ssh:
        print("Fetching a copy of the database from the VM …")
        fetch_copy(a.ssh, a.key, a.dir, db)
    else:
        ap.error("give --ssh USER@HOST or --db FILE")
    n = disable_printers(db)
    before = snapshot(db)
    print(f"Copy: schema {before['schema']}, {before['counts'].get('jobs', 0)} jobs, {n} printers turned off in the copy")
    log = WORK / "app.log"
    pages = run_app(WORK, a.port, log, a.wait)
    after = snapshot(db)
    text = log.read_text(errors="replace")
    errors = [l for l in text.splitlines() if re.search(r"Traceback|ERROR|Exception|CRITICAL", l)]
    bad = [p for p in pages if not p.startswith("200")]
    report = ["# Trial installation", "", f"Code: {subprocess.run(['git', 'describe', '--always', '--dirty'], cwd=ROOT, capture_output=True, text=True).stdout.strip()}",
              "", "## Changes to the database at start-up", ""] + [f"- {l}" for l in diff(before, after)] + \
             ["", "## Pages", ""] + [f"- {p}" for p in pages] + ["", "## Errors in the log", ""] + \
             ([f"- {l[:200]}" for l in errors[:30]] or ["- none"])
    (WORK / "report.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))
    ok = not bad and not errors
    print(f"\n{'OK' if ok else 'NOT OK'}: {len(bad)} pages without 200, {len(errors)} errors in the log. Report: {WORK / 'report.md'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
