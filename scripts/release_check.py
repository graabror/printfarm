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
import json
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


def check_changelog(v: str, release: bool = False) -> Tuple[bool, str]:
    """The newest section is for this version and, with the fragments in changelog.d/ (scripts/changelog.py), says
    something about what changed since the last merge. With --release the fragments must have been folded in."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import changelog as cl
    ok, msg = cl.check(ROOT)
    if not ok:
        return False, "a fragment is wrong:\n" + "\n".join("      " + line for line in msg.splitlines())
    frags = cl.fragment_paths(ROOT)
    if release and frags:
        return False, (f"{len(frags)} fragments in {cl.FOLDER}/ are not in CHANGELOG.md yet: "
                       f"python3 scripts/changelog.py fold {v}")
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    m = re.search(r"^## (\S+)[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not m or m.group(1) != v:
        return False, f"the newest section is {m.group(1) if m else 'missing'}, the app is {v}"
    if len(m.group(2).strip()) < 40 and not frags:
        return False, f"the section for {v} is empty, and {cl.FOLDER}/ has no fragments"
    code = git("diff", "--name-only", "main...HEAD", "--", "app", "slicer", "packaging")
    log = git("diff", "--name-only", "main...HEAD", "--", "CHANGELOG.md", cl.FOLDER)
    if code and not log:
        return False, f"code changed since main, but neither CHANGELOG.md nor {cl.FOLDER}/ did"
    return True, (f"section {v} is there" + (f", and {len(frags)} fragment{'s' if len(frags) != 1 else ''} to fold in" if frags else "")
                  + ("" if code else " (no code changed since main)"))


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


def check_translations() -> Tuple[bool, str]:
    """A reminder, never a failure: translations the English has moved past (scripts/translations.py)."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import translations as tr
    paths = tr.translations()
    if not paths:
        return True, "none yet"
    notes = [f"{p}: {tr.problems(p)[0]}" for p in paths if tr.problems(p)]
    late = [p for p in paths if not tr.problems(p) and tr.behind(p)[0]]
    if late:
        notes.append(f"behind the English ({len(late)}): " + ", ".join(late)
                     + "; details with: python3 scripts/translations.py check")
    return True, "; ".join(notes) if notes else f"{len(paths)}, all up to date"


def check_texts_in_every_language() -> Tuple[bool, str]:
    """Every English text of the app is also in Norwegian and Ukrainian. While a version is being made only English is
    required (the app falls back to English); the translation round fills in the rest before a release."""
    i18n = ROOT / "app" / "web" / "i18n"
    en = json.loads((i18n / "en.json").read_text(encoding="utf-8"))
    missing = []
    for lang in ("nb", "uk"):
        data = json.loads((i18n / f"{lang}.json").read_text(encoding="utf-8"))
        gone = sorted(k for k in en if k not in data)
        if gone:
            missing.append(f"{lang}: {len(gone)} ({', '.join(gone[:5])}{', …' if len(gone) > 5 else ''})")
    return (not missing, "all there" if not missing else "missing in " + "; ".join(missing))


def check_slicer() -> Tuple[bool, str]:
    """The slicer image has its own version: a change to what it is built from needs a new version
    (scripts/slicer_version.py), or the release would publish other content under an old tag, or none at all."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import slicer_version as sv
    return sv.check(ROOT)


def check_slicer_pinned(release: bool = False) -> Tuple[bool, str]:
    """The release's slicer.txt locks the slicer image by its ID (install review L4): printfarm-stick and the
    installer take only that image. On dev a missing pin is a reminder. With --release (the release's prepare step)
    it fails when the slicer version changed since main and has no pin; an unchanged version stays a reminder."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import slicer_version as sv
    ok, msg = sv.pinned(ROOT)
    current = sv.read(ROOT).get("version")
    try:
        on_main = json.loads(git("show", f"main:{sv.VERSION_FILE}") or "{}").get("version")
    except Exception:  # noqa: BLE001  no main branch here
        on_main = None
    changed = on_main != current
    # The rule (Kvalitet L1): a new slicer version comes with the release of the same version, so slicer <v> is
    # always found at tag v<v> (the Docker line reads its pin there). Checked whether or not the IDs are pinned.
    if release and changed and current != version():
        return False, (f"the slicer version changed since main to {current}, but the release is "
                       f"{version()}: a new slicer version must equal the version it is released with "
                       f"(python3 scripts/slicer_version.py bump {version()})")
    if ok:
        return True, msg
    if release and changed:
        return False, f"the slicer version changed since main ({on_main} → {current}): " + msg
    return True, ("reminder (a failure at release time, since the version changed since main): " if changed
                  else "reminder (the version is the one on main): ") + msg


def check_private_names() -> Tuple[bool, str]:
    """No private name or address in a tracked file (scripts/check_private_names.py, the guard the git hooks run).

    Without a pattern file there is nothing to compare against: that passes, with a note saying so.
    """
    cmd = [sys.executable, str(ROOT / "scripts" / "check_private_names.py")]
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    lines = r.stdout.strip().splitlines() or [r.stderr.strip()[-300:]]
    if r.returncode != 0:
        return False, lines[0].removeprefix("check_private_names: ") + "".join(
            "\n      " + line.strip() for line in lines[1:11])
    if "no pattern file" in lines[0]:
        return True, "note: no pattern file (local/private-patterns.txt or PRIVATE_PATTERNS_FILE), nothing checked"
    return True, lines[-1].removeprefix("check_private_names: ")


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
    ap.add_argument("--release", action="store_true",
                    help="the release's own check: a changed slicer version must have its image IDs pinned")
    args = ap.parse_args()
    v = version()
    print(f"printfarm {v}: check before a merge to main\n")
    checks = [("Working tree", check_tree()),
              ("Changelog", check_changelog(v, args.release)),
              ("Private names", check_private_names()),
              ("Slicer", check_slicer()),
              ("Slicer image IDs", check_slicer_pinned(args.release)),
              ("Documents and design" if args.fast else "All tests", pytest(DOC_TESTS if args.fast else [])),
              ("Documents follow the code", check_docs_follow_code()),
              ("Texts in every language", check_texts_in_every_language()),
              ("Translations", check_translations())]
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
