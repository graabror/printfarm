"""Relative links in the Markdown docs point at files that exist.

A moved or renamed file must not leave broken links behind.
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[1]
# .claude holds other threads' worktrees (.claude/worktrees/*), each a whole checkout with its own drafts: their
# links are checked in their own branch, not here.
SKIP = {".git", ".venv", "node_modules", "dist", "data", "secrets", "local", "build", ".claude"}
LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")


def markdown_files():
    for path in ROOT.rglob("*.md"):
        parts = set(path.relative_to(ROOT).parts)
        if parts & SKIP:
            continue
        yield path


def broken_links():
    out = []
    for md in markdown_files():
        text = md.read_text(encoding="utf-8")
        text = re.sub(r"```.*?```", "", text, flags=re.S)  # code blocks are not links
        for target in LINK.findall(text):
            if re.match(r"^[a-z][a-z0-9+.-]*:", target) or target.startswith("#"):
                continue  # http:, mailto:, anchors in the same file
            path = unquote(target.split("#", 1)[0])
            if not path:
                continue
            if not (md.parent / path).exists():
                out.append(f"{md.relative_to(ROOT)}: {target}")
    return out


def test_relative_links_in_docs_point_at_existing_files():
    assert broken_links() == []


def test_other_worktrees_under_claude_are_not_read(monkeypatch, tmp_path):
    """A draft with a broken link in another thread's worktree (.claude/worktrees/x) does not fail this checkout."""
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("[b](b.md)\n", encoding="utf-8")
    (tmp_path / "docs" / "b.md").write_text("ok\n", encoding="utf-8")
    wt = tmp_path / ".claude" / "worktrees" / "x" / "docs"
    wt.mkdir(parents=True)
    (wt / "draft.md").write_text("[gone](missing.md)\n", encoding="utf-8")
    monkeypatch.setitem(globals(), "ROOT", tmp_path)
    assert broken_links() == []
    (tmp_path / "docs" / "a.md").write_text("[c](c.md)\n", encoding="utf-8")
    assert broken_links() == ["docs/a.md: c.md"]  # a broken link in this checkout still fails
