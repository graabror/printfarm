"""Changelog fragments: each branch writes its lines in a file of its own, so no two branches edit CHANGELOG.md.

A branch adds ``changelog.d/<branch name>.md`` (the name without ``claude/`` or ``feature/``):

    - **What a user notices, in the user's words.** More about it.
    - Another line, if there is one.

    Simulated: what was tried in the simulator, and with which tests.
    Physically verified: nothing yet.

At least one line beginning with "- " (a line beginning with two spaces goes on under the line before it), one
``Simulated:`` line and at most one ``Physically verified:`` line. Each note is one line. ``README.md`` in the
folder is not a fragment.

When a version is released, ``fold`` puts every fragment into that version's section of CHANGELOG.md, in the
order they were committed (the commit that added each one), after the lines already there: one combined ``- Simulated:`` line and one
``- Physically verified:`` line at the end of the section, and the fragments are deleted.

    python3 scripts/changelog.py check             # every fragment has the right form (release_check runs it)
    python3 scripts/changelog.py fold 1.0.19       # into the section "## 1.0.19 …" (the release step runs it)
    python3 scripts/changelog.py fold 1.0.19 --dry-run   # print the section as it would be, change nothing
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
FOLDER = "changelog.d"
SIM = "Simulated:"
PHYS = "Physically verified:"
NAME = re.compile(r"^[a-z0-9][a-z0-9._-]*\.md$")
NOTHING = re.compile(r"^(nothing|nothing yet|none)\W*$", re.I)


@dataclass
class Fragment:
    path: Path
    lines: List[str] = field(default_factory=list)  # each "- …", with its own "  …" lines under it
    simulated: str = ""
    physical: str = ""


def fragment_paths(root: Path = ROOT) -> List[Path]:
    folder = root / FOLDER
    return sorted(p for p in folder.glob("*.md") if p.name != "README.md") if folder.is_dir() else []


def parse(path: Path) -> Tuple[Optional[Fragment], List[str]]:
    """The fragment, or None with what is wrong with it."""
    problems: List[str] = []
    if not NAME.match(path.name):
        problems.append("the file name is small letters, digits and dashes, ending in .md")
    frag = Fragment(path)
    sims, physs = [], []
    for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.startswith((SIM, "- " + SIM)):  # the notes first: "- Simulated:" is a note, not a feature line
            sims.append(line.split(SIM, 1)[1].strip())
        elif line.startswith((PHYS, "- " + PHYS)):
            physs.append(line.split(PHYS, 1)[1].strip())
        elif line.startswith("- "):
            frag.lines.append(line)
        elif line.startswith("  ") and frag.lines and not sims and not physs:
            frag.lines.append(line)
        else:
            problems.append(f"line {n} is not '- …', 'Simulated: …' or 'Physically verified: …': {line[:60]}")
    if not frag.lines:
        problems.append("no line beginning with '- ' (what a user notices)")
    if len(sims) != 1 or not sims[0]:
        problems.append(f"one '{SIM}' line with a note is needed, found {len(sims)}")
    if len(physs) > 1:
        problems.append(f"at most one '{PHYS}' line, found {len(physs)}")
    if problems:
        return None, problems
    frag.simulated = sims[0]
    frag.physical = physs[0] if physs and physs[0] else "nothing yet."
    return frag, []


def check(root: Path = ROOT) -> Tuple[bool, str]:
    paths = fragment_paths(root)
    bad = []
    for p in paths:
        _, problems = parse(p)
        bad += [f"{FOLDER}/{p.name}: {x}" for x in problems]
    if bad:
        return False, "\n".join(bad)
    return True, f"{len(paths)} fragment{'s' if len(paths) != 1 else ''}, all in order"


def added_at(path: Path, root: Path) -> float:
    """When the fragment was committed (the commit that added it, not the merge that took it into dev); a file not
    yet committed is now."""
    out = subprocess.run(["git", "log", "--diff-filter=A", "--format=%ct", "--", str(path.relative_to(root))],
                         cwd=root, capture_output=True, text=True).stdout.split()
    return float(out[-1]) if out else time.time()


def _sentence(note: str) -> str:
    note = note.strip()
    return note if not note or note[-1] in ".!?)" else note + "."


def fold(version: str, root: Path = ROOT, dry_run: bool = False) -> str:
    """Put the fragments into the section for ``version`` and delete them. Returns the new section."""
    ok, msg = check(root)
    if not ok:
        raise SystemExit("Fix the fragments first:\n" + msg)
    log_path = root / "CHANGELOG.md"
    text = log_path.read_text(encoding="utf-8")
    m = re.search(r"^## " + re.escape(version) + r"\b[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not m:
        raise SystemExit(f"CHANGELOG.md has no section for {version}")
    lines, sims, physs = [], [], []
    for line in m.group(1).splitlines():
        if line.startswith("- " + SIM):
            sims.append(line.split(SIM, 1)[1].strip())
        elif line.startswith("- " + PHYS):
            physs.append(line.split(PHYS, 1)[1].strip())
        else:
            lines.append(line)  # as it is, blank lines too: only the old notes are taken out
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    frags = [parse(p)[0] for p in fragment_paths(root)]
    frags.sort(key=lambda f: (added_at(f.path, root), f.path.name))
    for f in frags:
        lines += f.lines
        sims.append(f.simulated)
        physs.append(f.physical)
    sims = [_sentence(x) for x in sims if x]
    real = [_sentence(x) for x in physs if x and not NOTHING.match(x)]
    body = list(lines)
    if sims:
        body.append(f"- {SIM} " + " ".join(sims))
    if lines or sims:
        body.append(f"- {PHYS} " + (" ".join(real) if real else "nothing yet."))
    section = "\n".join(body) + "\n\n" if body else "\n"
    new = text[:m.start(1)] + "\n" + section + text[m.end(1):].lstrip("\n")
    if not dry_run:
        log_path.write_text(new, encoding="utf-8")
        for f in frags:
            f.path.unlink()
    return text[m.start():m.start(1)] + "\n" + section


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="every fragment has the right form")
    f = sub.add_parser("fold", help="put the fragments into a version's section and delete them")
    f.add_argument("version")
    f.add_argument("--dry-run", action="store_true", help="print the section as it would be, change nothing")
    a = ap.parse_args()
    if a.cmd == "check":
        ok, msg = check()
        print(msg)
        return 0 if ok else 1
    print(fold(a.version, dry_run=a.dry_run), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
