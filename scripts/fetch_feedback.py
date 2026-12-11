"""Fetches feedback (and old beta test answers) from the server and puts it in local/feedback/ (outside Git) for further work.

Usage (from the project folder on the development machine):

    .venv/bin/python scripts/fetch_feedback.py --ssh USER@HOST        # Docker on the server, over ssh
    .venv/bin/python scripts/fetch_feedback.py --zip printfarm-feedback-….zip   # ZIP downloaded in the app
    .venv/bin/python scripts/fetch_feedback.py --source demo          # another installation, see below

The server's address is never in Git: give it with ``--ssh`` or in the environment variable ``PRINTFARM_VM``.
The folder with compose.yaml on the server is ``~/printfarm`` (changed with ``--dir`` or
``PRINTFARM_VM_DIR``).

Several installations: each one numbers its reports from 1, so every report is kept under its source and id,
``farm-38``, ``demo-1``. The source is a short name of your choosing, given with ``--source`` (or
``PRINTFARM_FEEDBACK_SOURCE``); without it the source is ``farm``. A source's ssh target and folder may be kept in
``local/feedback/sources.json`` (outside Git), so ``--source demo`` is enough:

    {"demo": {"ssh": "USER@HOST", "dir": "printfarm"}}

Reports fetched before sources existed have a bare number; they are read as the source ``farm``.

On the server ``docker compose exec -T printfarm printfarm feedback-export`` is run. It is the same ZIP as
"Export" in the app, and the reports are marked done there (exporting is what makes a report done; since
1.0.14 there is no separate "exported" state). Without ``--all`` only the new ones are fetched; with ``--all`` also
those exported or marked done before.

Result:
- ``local/feedback/incoming/<time>-<source>/report.md`` with the images in ``images/``. Each report is included
  only once (``local/feedback/incoming/fetched.json`` remembers which, by ``<source>-<id>``).
- ``local/feedback/status.md``: old beta test answers that did not work, and other feedback. Rewritten
  from everything fetched.

IPv4 addresses in log texts are replaced with ``<ip>`` to be safe (docs/requirements.md: connection data is kept out of
Git).
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import shlex
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

BETA = ROOT / "local" / "feedback"  # outside Git: reports can show a farm's printers
INBOX = BETA / "incoming"
SEEN = INBOX / "fetched.json"
SOURCES = BETA / "sources.json"
DEFAULT_SOURCE = "farm"  # the source of the reports fetched before there were sources
SOURCE_NAME = re.compile(r"^[a-z][a-z0-9]{0,19}$")
IP = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
RESULT = {"ok": "Worked", "partial": "Partly", "fail": "Did not work", "skip": "Could not test"}
KIND = {"bug": "Bug", "idea": "Wish", "other": "Other", "test": "Beta test"}


def scrub(v: Any) -> Any:
    if isinstance(v, str):
        return IP.sub("<ip>", v)
    if isinstance(v, list):
        return [scrub(x) for x in v]
    if isinstance(v, dict):
        return {k: scrub(x) for k, x in v.items()}
    return v


def fetch_ssh(target: str, folder: str, everything: bool, key: str = "") -> bytes:
    remote = f"cd {shlex.quote(folder)} && docker compose exec -T printfarm printfarm feedback-export" + (
        " --all" if everything else "")
    proc = subprocess.run(["ssh", "-o", "BatchMode=yes", *(["-i", key] if key else []), "--", target, remote], capture_output=True, timeout=300)
    sys.stderr.write(proc.stderr.decode("utf-8", "replace"))
    if proc.returncode != 0:
        raise SystemExit(f"ssh failed (code {proc.returncode})")
    return proc.stdout


def check_source(name: str) -> str:
    if not SOURCE_NAME.match(name or ""):
        raise SystemExit(f"--source must be a short name of small letters and digits, such as farm or demo: {name!r}")
    return name


def key(source: str, report_id: Any) -> str:
    """The report's name across installations: ``farm-38``."""
    return f"{source}-{report_id}"


def load_seen() -> Dict[str, Any]:
    """What has been fetched, by ``<source>-<id>``. A bare number (fetched before sources) is the source farm."""
    seen = json.loads(SEEN.read_text(encoding="utf-8")) if SEEN.is_file() else {"reports": {}}
    reports = {}
    for k, r in seen["reports"].items():
        if str(k).isdigit():
            r = {**r, "source": DEFAULT_SOURCE}
            k = key(DEFAULT_SOURCE, k)
        reports[k] = r
    seen["reports"] = reports
    return seen


def load_sources() -> Dict[str, Dict[str, str]]:
    if SOURCES.is_file():
        return json.loads(SOURCES.read_text(encoding="utf-8"))
    return {}


def report_md(r: Dict[str, Any], shot: str, source: str = DEFAULT_SOURCE) -> str:
    head = f"### {key(source, r['id'])} · {KIND.get(r['kind'], r['kind'])}"
    if r.get("test_id"):
        head += f" {r['test_id']} · **{RESULT.get(r.get('result') or '', r.get('result'))}**"
    lines = [head, "", f"- Time: {r['at'][:16].replace('T', ' ')} UTC · by {r.get('created_by')} · version `{r.get('app_version')}`",
             f"- Page: `{r.get('page')}`"]
    for p in r.get("printers") or []:
        errs = ", ".join(e.get("code") or "" for e in p.get("errors") or [])
        prog = f" {p['progress']:.0f} %" if isinstance(p.get("progress"), (int, float)) else ""
        lines.append(f"- Printer: {p.get('name')} ({p.get('model')}), {p.get('state')}{prog}" + (f", errors {errs}" if errs else ""))
    c = r.get("client") or {}
    if c:
        lines.append(f"- Browser: {c.get('width', '?')}×{c.get('height', '?')} {c.get('theme', '')} {c.get('lang', '')} "
                     f"{c.get('browser', '')[:80]}".rstrip())
    if r.get("text"):
        lines += ["", "> " + "\n> ".join(r["text"].splitlines())]
    if shot:
        lines += ["", f"![Image for {key(source, r['id'])}]({shot})"]
    errs = r.get("app_errors") or []
    if errs:
        lines += ["", "<details><summary>Latest errors in the log</summary>", ""]
        lines += [f"- {e.get('at', '')[11:16]} {e.get('level')} {e.get('printer') or ''}: {e.get('text')}" for e in errs]
        lines += ["", "</details>"]
    return "\n".join(lines) + "\n"


def import_zip(data: bytes, source: str = DEFAULT_SOURCE) -> Path:
    source = check_source(source)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        doc = json.loads(z.read("feedback.json"))
        seen = load_seen()
        new = [r for r in doc["reports"] if key(source, r["id"]) not in seen["reports"]]
        stamp = doc["exported_at"][:16].replace(":", "").replace("T", "-") + f"-{source}"
        folder = INBOX / stamp
        if not new:
            print("No new reports.")
            write_status(seen)
            return folder
        folder.mkdir(parents=True, exist_ok=True)
        parts = [f"# Feedback from {source}, fetched {doc['exported_at'][:16].replace('T', ' ')} UTC", "",
                 f"App version on the server: `{doc.get('app_version')}`. {len(new)} new reports.", ""]
        for r in sorted(new, key=lambda x: x["id"]):
            r = scrub(r)
            shot = ""
            if r.get("screenshot"):
                name = Path(r["screenshot"]).name
                if re.fullmatch(r"feedback-\d+\.(png|jpg)", name):
                    (folder / "images").mkdir(exist_ok=True)
                    (folder / "images" / name).write_bytes(z.read(r["screenshot"]))
                    shot = f"images/{name}"
            parts.append(report_md(r, shot, source))
            keep = {k: r.get(k) for k in ("id", "at", "kind", "test_id", "result", "text", "created_by", "app_version")}
            keep["printers"] = [p.get("name") for p in r.get("printers") or []]
            keep["folder"] = stamp
            keep["source"] = source
            seen["reports"][key(source, r["id"])] = keep
        (folder / "report.md").write_text("\n".join(parts), encoding="utf-8")
    SEEN.write_text(json.dumps(seen, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    write_status(seen)
    print(f"{len(new)} new reports in {os.path.relpath(folder, ROOT)}")
    return folder


def name(r: Dict[str, Any]) -> str:
    return key(r.get("source") or DEFAULT_SOURCE, r["id"])


def write_status(seen: Dict[str, Any]) -> None:
    # The "Beta test" page has been removed from the app (2026-12-01). Answers given before that are still
    # listed.
    # Newest first by time: the numbers of two sources say nothing about which came first.
    reports: List[Dict[str, Any]] = sorted(seen["reports"].values(), key=lambda r: (r.get("at") or "", r["id"]),
                                           reverse=True)
    tests = [r for r in reports if r.get("test_id")]
    out = ["# Feedback status", "",
           "Written by `scripts/fetch_feedback.py` from everything fetched. Do not edit by hand.", "",
           f"{len(tests)} answers from the beta test (the page has been removed from the app), {len(reports) - len(tests)} other feedback reports."]
    bad = [r for r in tests if r.get("result") in ("fail", "partial")]
    out += ["", "## Did not work or partly", ""]
    out += [f"- **{r['test_id']}** {name(r)} {RESULT[r['result']]}, {', '.join(r.get('printers') or []) or 'no printer'}: "
            f"{(r.get('text') or '').strip().splitlines()[0] if (r.get('text') or '').strip() else '(no comment)'} "
            f"([report](incoming/{r['folder']}/report.md))" for r in bad] or ["None."]
    other = [r for r in reports if not r.get("test_id")]
    out += ["", "## Other feedback", ""]
    out += [f"- {name(r)} {KIND.get(r['kind'], r['kind'])}: {(r.get('text') or '').strip().splitlines()[0][:160]} "
            f"([report](incoming/{r['folder']}/report.md))" for r in other if (r.get("text") or "").strip()] or ["None."]
    BETA.mkdir(parents=True, exist_ok=True)
    (BETA / "status.md").write_text("\n".join(out) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--source", default=os.environ.get("PRINTFARM_FEEDBACK_SOURCE", DEFAULT_SOURCE),
                    help="which installation the reports come from, a short name such as farm or demo "
                         "(or PRINTFARM_FEEDBACK_SOURCE; default farm)")
    ap.add_argument("--ssh", default=None, help="USER@HOST (or PRINTFARM_VM, or the source in sources.json)")
    ap.add_argument("--key", default=os.environ.get("PRINTFARM_VM_KEY", ""), help="ssh key (or PRINTFARM_VM_KEY)")
    ap.add_argument("--dir", default=None, help="the folder with compose.yaml (or PRINTFARM_VM_DIR; default printfarm)")
    ap.add_argument("--zip", type=Path, help="read a ZIP downloaded from the app instead")
    ap.add_argument("--all", action="store_true", help="also fetch reports exported before")
    a = ap.parse_args()
    source = check_source(a.source)
    known = load_sources().get(source, {})
    # PRINTFARM_VM is the farm's: another source needs --ssh or its entry in sources.json, so --source demo never
    # fetches the farm's reports under the wrong name.
    a.ssh = a.ssh or known.get("ssh") or (os.environ.get("PRINTFARM_VM") if source == DEFAULT_SOURCE else None)
    a.dir = a.dir or known.get("dir") or os.environ.get("PRINTFARM_VM_DIR", "printfarm")
    if a.ssh and a.ssh.startswith("-"):  # never an option for ssh, wherever it came from (sources.json too)
        ap.error(f"the ssh target must be USER@HOST, not an option: {a.ssh!r}")
    INBOX.mkdir(parents=True, exist_ok=True)
    if a.zip:
        data = a.zip.read_bytes()
    elif a.ssh:
        data = fetch_ssh(a.ssh, a.dir, a.all, a.key)
    else:
        ap.error(f"give --ssh USER@HOST, --zip FILE, or an entry for {source} in {os.path.relpath(SOURCES, ROOT)}"
                 + (" (or PRINTFARM_VM)" if source == DEFAULT_SOURCE else ""))
    import_zip(data, source)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
