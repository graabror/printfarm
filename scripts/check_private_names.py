"""Stop private names and addresses from reaching a tracked file (run from git hooks, or by hand).

The patterns are not in the repository, since the list itself would give them away: one regular expression
per line (case ignored, # for comments) in ``local/private-patterns.txt``, or in the file that
PRIVATE_PATTERNS_FILE names. Without such a file there is nothing to check, and the script says so and
passes, unless --require is given.

It reports the file, the line and which pattern matched, never the matching text.

Usage:
  python3 scripts/check_private_names.py                # the tracked files as they are in the working folder
  python3 scripts/check_private_names.py --cached       # what is staged for the next commit
  python3 scripts/check_private_names.py --ref main     # the tree of a commit or branch
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Tuple

# The repository checked is the one the command runs in, so the same script can guard another checkout of
# printfarm (a hook there calls it by its full path); the pattern file is found beside this script.
ROOT = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True).stdout.strip()
            or Path(__file__).resolve().parent.parent)
HERE = Path(__file__).resolve().parent.parent


def _main_checkout() -> Path:
    """The main checkout of this repository: the same folder, or the one a git worktree belongs to."""
    common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=HERE,
                            capture_output=True, text=True).stdout.strip()
    return Path(common).parent if common else HERE


# Beside this script, or, in a git worktree (which has no local/), in the main checkout
DEFAULT = next((p for p in (HERE / "local" / "private-patterns.txt",
                            _main_checkout() / "local" / "private-patterns.txt") if p.is_file()),
               HERE / "local" / "private-patterns.txt")
SKIP = {"local/private-patterns.txt"}


def load_patterns(path: Path) -> List[Tuple[int, "re.Pattern[str]"]]:
    out = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if line and not line.startswith("#"):
            out.append((n, re.compile(line, re.IGNORECASE)))
    return out


def git(*args: str) -> bytes:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True).stdout


def files(ref: Optional[str], cached: bool) -> List[Tuple[str, bytes]]:
    if ref:
        names = git("ls-tree", "-r", "-z", "--name-only", ref).split(b"\0")
        read = lambda name: git("show", f"{ref}:{name}")
    elif cached:
        names = git("diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR").split(b"\0")
        read = lambda name: git("show", f":{name}")
    else:
        names = git("ls-files", "-z").split(b"\0")
        read = lambda name: (ROOT / name).read_bytes() if (ROOT / name).is_file() else b""
    out = []
    for raw in names:
        name = raw.decode("utf-8", "replace")
        if name and name not in SKIP:
            out.append((name, read(name)))
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ref", help="check the tree of this commit or branch")
    ap.add_argument("--cached", action="store_true", help="check what is staged")
    ap.add_argument("--require", action="store_true", help="fail when there is no pattern file")
    a = ap.parse_args(argv)
    path = Path(os.environ.get("PRIVATE_PATTERNS_FILE") or DEFAULT)
    if not path.is_file():
        print(f"check_private_names: no pattern file ({path}); nothing checked")
        return 1 if a.require else 0
    patterns = load_patterns(path)
    hits = []
    for name, data in files(a.ref, a.cached):
        hits += [f"  {name}  (the file name; pattern on line {pn})" for pn, rx in patterns if rx.search(name)]
        if b"\0" in data[:8000]:
            continue  # a binary file
        text = data.decode("utf-8", "replace")
        for ln, line in enumerate(text.splitlines(), 1):
            for pn, rx in patterns:
                if rx.search(line):
                    hits.append(f"  {name}:{ln}  (pattern on line {pn})")
    what = a.ref or ("staged files" if a.cached else "working folder")
    if hits:
        print(f"check_private_names: {len(hits)} private name(s) in {what}:")
        print("\n".join(hits[:50]))
        return 1
    print(f"check_private_names: {what} is clean ({len(patterns)} patterns)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
