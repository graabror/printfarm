"""Translated documents: put a translation in its place, and find the ones the English has moved past.

A translation is a copy of an English document in another language. It lives beside the English, by a fixed
rule, and its first line says which English file and which commit it was translated from:

    <!-- translated from docs/operations/update.md at 1a2b3c4d -->

    English                          Ukrainian
    README.md                        docs/uk/README.md
    docs/<path>.md                   docs/uk/<path>.md
    app/web/help/user-guide.md       app/web/help/user-guide.uk.md   (shown under Help on a Ukrainian device)

    python3 scripts/translations.py check                  # which translations are behind the English
    python3 scripts/translations.py diff <translation>     # what changed in the English since it was translated
    python3 scripts/translations.py place <file> <source>  # put a translated file in its place, with the marker
    python3 scripts/translations.py relink                 # point links at translations that exist now

`check` changes nothing and exits 0; a translation that is behind is a reminder, not an error. The commit in
the marker is from the repository the translation was made in; where that commit is unknown (a snapshot of
the repository), the age cannot be told and `check` says so.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
LANGS = ("uk",)
MARKER = re.compile(r"^<!-- translated from (\S+) at ([0-9a-f]{7,40}) -->\n")
LINK = re.compile(r"(?<!!)(\[[^\]]*\]\()([^)\s]+)(\))")


def git(*args: str) -> Tuple[int, str]:
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    return r.returncode, r.stdout.strip()


def target_of(source: str, lang: str) -> str:
    """Where the translation of ``source`` (a path from the top of the repository) lives."""
    if source == "README.md":
        return f"docs/{lang}/README.md"
    if source.startswith("docs/") and not source.startswith(tuple(f"docs/{l}/" for l in LANGS)):
        return f"docs/{lang}/" + source[len("docs/"):]
    if source.startswith("app/web/help/") and source.endswith(".md"):
        return source[:-3] + f".{lang}.md"
    raise ValueError(f"{source}: no place for a translation of this file")


def source_of(path: str) -> Optional[Tuple[str, str]]:
    """(source, lang) when ``path`` is where a translation lives, else None."""
    for lang in LANGS:
        if path == f"docs/{lang}/README.md":
            return "README.md", lang
        if path.startswith(f"docs/{lang}/"):
            return "docs/" + path[len(f"docs/{lang}/"):], lang
        if path.startswith("app/web/help/") and path.endswith(f".{lang}.md"):
            return path[:-len(f".{lang}.md")] + ".md", lang
    return None


def translations() -> List[str]:
    out = []
    for lang in LANGS:
        out += sorted(str(p.relative_to(ROOT)) for p in (ROOT / "docs" / lang).rglob("*.md"))
        out += sorted(str(p.relative_to(ROOT)) for p in (ROOT / "app" / "web" / "help").glob(f"*.{lang}.md"))
    return out


def marker(path: str) -> Optional[Tuple[str, str]]:
    m = MARKER.match((ROOT / path).read_text(encoding="utf-8"))
    return (m.group(1), m.group(2)) if m else None


def headings(text: str) -> List[int]:
    """The level of every heading from ## down, outside code blocks: the shape the help page relies on."""
    text = re.sub(r"^```.*?^```", "", text, flags=re.S | re.M)
    return [len(m.group(1)) for m in re.finditer(r"^(#{2,6})\s", text, re.M)]


def problems(path: str) -> List[str]:
    """What is wrong with a translation regardless of its age: no marker, wrong source, another shape."""
    found = source_of(path)
    mk = marker(path)
    if not mk:
        return ["no marker on the first line (<!-- translated from <source> at <commit> -->)"]
    if found and mk[0] != found[0]:
        return [f"the marker names {mk[0]}, but this place is for {found[0]}"]
    if not (ROOT / mk[0]).exists():
        return [f"{mk[0]} does not exist any more"]
    if path.startswith("app/web/help/") and headings((ROOT / path).read_text(encoding="utf-8")) != \
            headings((ROOT / mk[0]).read_text(encoding="utf-8")):
        return ["its headings do not match the English one for one; Help shows the English guide until they do"]
    return []


def behind(path: str) -> Tuple[Optional[bool], str]:
    """(True, summary) when the English changed after the marker's commit; (None, why) when that cannot be told."""
    source, commit = marker(path)  # type: ignore[misc]
    code, _ = git("cat-file", "-e", f"{commit}^{{commit}}")
    if code:
        return None, f"commit {commit} is not in this repository"
    _, stat = git("diff", "--shortstat", commit, "--", source)
    return (True, stat) if stat else (False, "")


def cmd_check() -> int:
    paths = translations()
    if not paths:
        print("No translated documents.")
        return 0
    for path in paths:
        bad = problems(path)
        if bad:
            print(f"  [fix]    {path}: {bad[0]}")
            continue
        late, detail = behind(path)
        state = {True: "[behind] ", False: "[ok]     ", None: "[?]      "}[late]
        print(f"  {state}{path}" + (f": {detail}" if detail else ""))
    return 0


def cmd_diff(path: str) -> int:
    mk = marker(path)
    if not mk:
        print(f"{path}: no marker", file=sys.stderr)
        return 1
    code, out = git("diff", mk[1], "--", mk[0])
    print(out if not code else f"commit {mk[1]} is not in this repository")
    return code


def relink(text: str, path: str, lang: str, written_at: Optional[str] = None) -> str:
    """Relative links in a translation at ``path``: to the translation of the target when there is one,
    otherwise to the English. ``written_at`` is the file the links were written for (the English source when a
    translation is placed; the translation itself otherwise). Links in code and to other sites are left alone."""
    here = (ROOT / path).parent
    base = (ROOT / (written_at or path)).parent
    parts = re.split(r"(^```.*?^```)", text, flags=re.S | re.M)

    def fix(m: "re.Match[str]") -> str:
        target = m.group(2)
        if re.match(r"^[a-z][a-z0-9+.-]*:", target) or target.startswith("#"):
            return m.group(0)
        file, _, anchor = target.partition("#")
        dest = os.path.normpath(os.path.join(str(base.relative_to(ROOT)), file))
        back = source_of(dest)
        english = back[0] if back else dest
        try:
            translated = target_of(english, lang)
        except ValueError:
            translated = ""
        pick = translated if translated and (translated == path or (ROOT / translated).exists()) else english
        new = os.path.relpath(ROOT / pick, here).replace(os.sep, "/") + (f"#{anchor}" if anchor else "")
        return m.group(1) + new + m.group(3)

    return "".join(p if i % 2 else LINK.sub(fix, p) for i, p in enumerate(parts))


def cmd_place(file: str, source: str, lang: str) -> int:
    source = str(Path(source)) if not Path(source).is_absolute() else str(Path(source).relative_to(ROOT))
    if not (ROOT / source).exists():
        print(f"{source} does not exist", file=sys.stderr)
        return 1
    _, dirty = git("status", "--porcelain", "--", source)
    if dirty:
        print(f"{source} has changes that are not committed; commit them first, so the marker names the "
              f"English that was translated", file=sys.stderr)
        return 1
    _, commit = git("rev-parse", "--short=12", "HEAD")
    path = target_of(source, lang)
    text = Path(file).read_text(encoding="utf-8")
    # a translation brought up to date where it lies has its links written for that place already
    in_place = Path(file).resolve() == (ROOT / path).resolve()
    text = MARKER.sub("", text).lstrip("\n")
    text = f"<!-- translated from {source} at {commit} -->\n" + relink(text, path, lang,
                                                                       written_at=path if in_place else source)
    (ROOT / path).parent.mkdir(parents=True, exist_ok=True)
    (ROOT / path).write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
    print(f"placed {path} (from {source} at {commit})")
    for p in problems(path):
        print(f"  but: {p}")
    return 0


def cmd_relink() -> int:
    for path in translations():
        found = source_of(path)
        if not found:
            continue
        old = (ROOT / path).read_text(encoding="utf-8")
        new = relink(old, path, found[1])
        if new != old:
            (ROOT / path).write_text(new, encoding="utf-8")
            print(f"relinked {path}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="which translations are behind the English")
    d = sub.add_parser("diff", help="what changed in the English since a translation was made")
    d.add_argument("translation")
    p = sub.add_parser("place", help="put a translated file in its place, with the marker")
    p.add_argument("file", help="the translated Markdown file")
    p.add_argument("source", help="the English file it is a translation of, e.g. docs/operations/update.md")
    p.add_argument("--lang", default="uk", choices=LANGS)
    sub.add_parser("relink", help="point links in every translation at the translations that exist now")
    a = ap.parse_args(argv)
    if a.cmd == "check":
        return cmd_check()
    if a.cmd == "diff":
        return cmd_diff(a.translation)
    if a.cmd == "place":
        return cmd_place(a.file, a.source, a.lang)
    return cmd_relink()


if __name__ == "__main__":
    sys.exit(main())
