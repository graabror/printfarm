"""The check before `dev` is merged into `main` (docs/release-checklist.md).

Runs what a machine can check and lists what a person must check. It changes nothing: no commit, no merge,
no build, no network.

    .venv/bin/python scripts/release_check.py            # before a merge to main
    .venv/bin/python scripts/release_check.py --public   # also the list for a public release
    .venv/bin/python scripts/release_check.py --fast     # skip the full test run (the document checks only)

Exit code 0 means every automatic check passed. The list for a person is printed either way.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parents[1]
DOC = "docs/release-checklist.md"
DOC_TESTS = ["tests/test_docs_consistency.py", "tests/test_docs_links.py", "tests/test_design.py"]


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def version() -> str:
    text = (ROOT / "app" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'^__version__ = "([^"]+)"', text, re.M).group(1)


def check_tree() -> Tuple[bool, str]:
    dirty = git("status", "--porcelain")
    if dirty:
        return False, "uncommitted changes:\n" + "\n".join("      " + line for line in dirty.splitlines()[:15])
    return True, f"clean, on {git('rev-parse', '--abbrev-ref', 'HEAD')} at {git('rev-parse', '--short', 'HEAD')}"


def check_changelog(v: str) -> Tuple[bool, str]:
    """The newest section is for this version and says something about what changed since the last merge."""
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    m = re.search(r"^## (\S+)[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not m or m.group(1) != v:
        return False, f"the newest section is {m.group(1) if m else 'missing'}, the app is {v}"
    if len(m.group(2).strip()) < 40:
        return False, f"the section for {v} is empty"
    code = git("diff", "--name-only", "main...HEAD", "--", "app", "slicer", "packaging")
    log = git("diff", "--name-only", "main...HEAD", "--", "CHANGELOG.md")
    if code and not log:
        return False, "code changed since main, but CHANGELOG.md did not"
    return True, f"section {v} is there" + ("" if code else " (no code changed since main)")


def check_docs_follow_code() -> Tuple[bool, str]:
    """A reminder, never a failure: which user-facing parts changed since main without any document changing."""
    changed = set(git("diff", "--name-only", "main...HEAD").splitlines())
    docs = [f for f in changed if f.startswith("docs/") or f in ("README.md", "packaging/usb/guide.html")]
    notes = []
    if any(f.startswith("app/web/templates/") or f.startswith("app/web/i18n/") for f in changed) and not docs:
        notes.append("pages or texts changed, no document did: does app/web/help/user-guide.md still fit?")
    if any(f.startswith("packaging/usb/") and f != "packaging/usb/guide.html" for f in changed) \
            and "packaging/usb/guide.html" not in changed:
        notes.append("the USB installer changed, its guide did not: packaging/usb/guide.html, docs/operations/usb.md")
    if any(f.startswith("packaging/docker/compose") or f.endswith("printfarm.env") for f in changed) \
            and "docs/operations/docker.md" not in changed:
        notes.append("compose or printfarm.env changed: docs/operations/docker.md and configuration.md")
    return True, "; ".join(notes) if notes else "nothing stands out"


def pytest(paths: List[str]) -> Tuple[bool, str]:
    cmd = [sys.executable, "-m", "pytest", *paths]
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    tail = (r.stdout.strip().splitlines() or [r.stderr.strip()[-300:]])[-1]
    if r.returncode != 0:
        failed = [line for line in r.stdout.splitlines() if line.startswith("FAILED")][:10]
        tail += "".join("\n      " + line for line in failed)
    return r.returncode == 0, tail


def section(title: str) -> List[str]:
    """The items under one heading in the release checklist, so the list lives in one place."""
    text = (ROOT / DOC).read_text(encoding="utf-8")
    m = re.search(r"^## " + re.escape(title) + r"\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    return re.findall(r"^- \[ \] (.+)$", m.group(1), re.M) if m else []


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--public", action="store_true", help="also list what a public release needs")
    ap.add_argument("--fast", action="store_true", help="only the document and design checks, not every test")
    args = ap.parse_args()
    v = version()
    print(f"printfarm {v}: check before a merge to main\n")
    checks = [("Working tree", check_tree()),
              ("Changelog", check_changelog(v)),
              ("Documents and design" if args.fast else "All tests", pytest(DOC_TESTS if args.fast else [])),
              ("Documents follow the code", check_docs_follow_code())]
    ok = True
    for name, (passed, detail) in checks:
        ok = ok and passed
        print(f"  [{'ok' if passed else 'FAIL'}] {name}: {detail}")
    titles = ["By a person, before every merge to main"] + (["Before a public release"] if args.public else [])
    for title in titles:
        print(f"\n{title} ({DOC}):")
        for item in section(title):
            print(f"  [ ] {item}")
    print("\n" + ("Automatic checks passed." if ok else "Automatic checks FAILED. Do not merge."))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
