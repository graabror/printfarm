"""Changelog fragments (scripts/changelog.py, changelog.d/README.md): each branch writes its lines in a file of its
own, and the release folds them into the version's section with one Simulated line and one Physically verified
line. Nothing here touches the real CHANGELOG.md."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import changelog as cl  # noqa: E402

LOG = """# Changelog

Intro.

## 1.0.19 (not released)

- **Already here.** A line merged the old way.

- **Also here,** after a blank line.
- Simulated: the old way, in the simulator.
- Physically verified: nothing yet.

## 1.0.18 (2026-12-10)

- **Older.** Kept as it is.
- Simulated: old.
- Physically verified: nothing yet.
"""


def test_every_fragment_in_the_repository_is_in_order():
    ok, msg = cl.check(ROOT)
    assert ok, msg


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "CHANGELOG.md").write_text(LOG, encoding="utf-8")
    (tmp_path / cl.FOLDER).mkdir()
    (tmp_path / cl.FOLDER / "README.md").write_text("# not a fragment\n", encoding="utf-8")
    return tmp_path


def _commit(root: Path, name: str, text: str, when: int) -> None:
    (root / cl.FOLDER / name).write_text(text, encoding="utf-8")
    env = {"GIT_AUTHOR_DATE": f"{when} +0000", "GIT_COMMITTER_DATE": f"{when} +0000", "GIT_AUTHOR_NAME": "t",
           "GIT_AUTHOR_EMAIL": "t@example.org", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org",
           "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}
    subprocess.run(["git", "add", "-A"], cwd=root, check=True, env=env)
    subprocess.run(["git", "commit", "-q", "-m", name], cwd=root, check=True, env=env)


def test_fold_puts_the_fragments_in_commit_order_with_one_simulated_and_one_verified_line(repo):
    _commit(repo, "zeta.md", "- **Zeta came first.** Text.\n  - a line under it\n\nSimulated: zeta in the sim\n"
            "Physically verified: printed on a test printer\n", 1_700_000_000)
    _commit(repo, "alpha.md", "- **Alpha came second.**\n\n- Simulated: alpha with tests.\n", 1_700_000_100)
    section = cl.fold("1.0.19", repo)
    text = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    assert section in text
    body = text.split("## 1.0.19 (not released)\n\n", 1)[1].split("\n\n## 1.0.18", 1)[0].splitlines()
    assert body == [
        "- **Already here.** A line merged the old way.",
        "",
        "- **Also here,** after a blank line.",
        "- **Zeta came first.** Text.",
        "  - a line under it",
        "- **Alpha came second.**",
        "- Simulated: the old way, in the simulator. zeta in the sim. alpha with tests.",
        "- Physically verified: printed on a test printer.",
    ]
    assert "## 1.0.18 (2026-12-10)\n\n- **Older.** Kept as it is." in text  # the older section untouched
    assert [p.name for p in (repo / cl.FOLDER).iterdir()] == ["README.md"]  # the fragments are gone
    assert cl.fold("1.0.19", repo) == section  # folding again changes nothing


def test_dry_run_changes_nothing(repo):
    _commit(repo, "one.md", "- **One.**\n\nSimulated: one.\n", 1_700_000_000)
    section = cl.fold("1.0.19", repo, dry_run=True)
    assert "- **One.**" in section and "Physically verified: nothing yet." in section
    assert (repo / "CHANGELOG.md").read_text(encoding="utf-8") == LOG
    assert (repo / cl.FOLDER / "one.md").exists()


def test_a_new_section_with_only_fragments(repo):
    (repo / "CHANGELOG.md").write_text(LOG.replace(
        "- **Already here.** A line merged the old way.\n\n- **Also here,** after a blank line.\n"
        "- Simulated: the old way, in the simulator.\n- Physically verified: nothing yet.\n", ""), encoding="utf-8")
    _commit(repo, "one.md", "- **One.**\n\nSimulated: one\nPhysically verified: nothing\n", 1_700_000_000)
    cl.fold("1.0.19", repo)
    text = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## 1.0.19 (not released)\n\n- **One.**\n- Simulated: one.\n- Physically verified: nothing yet.\n\n## 1.0.18" in text


@pytest.mark.parametrize("name,text,why", [
    ("a.md", "Simulated: only a note\n", "no line beginning with '- '"),
    ("a.md", "- **A.**\n", "one 'Simulated:' line"),
    ("a.md", "- **A.**\nSimulated: x\nSimulated: y\n", "one 'Simulated:' line"),
    ("a.md", "- **A.**\nSimulated: x\nPhysically verified: a\nPhysically verified: b\n", "at most one"),
    ("a.md", "- **A.**\nSimulated: x\nA loose sentence.\n", "line 3 is not"),
    ("Tile_Slate.md", "- **A.**\nSimulated: x\n", "the file name"),
])
def test_the_check_finds_a_wrong_fragment(repo, name, text, why):
    (repo / cl.FOLDER / name).write_text(text, encoding="utf-8")
    ok, msg = cl.check(repo)
    assert not ok and why in msg and name in msg
    with pytest.raises(SystemExit):
        cl.fold("1.0.19", repo)
    assert (repo / "CHANGELOG.md").read_text(encoding="utf-8") == LOG


def test_the_release_check_counts_fragments_and_refuses_a_release_before_the_fold(monkeypatch, repo):
    import release_check as rc
    (repo / "CHANGELOG.md").write_text(LOG.replace(
        "- **Already here.** A line merged the old way.\n\n- **Also here,** after a blank line.\n"
        "- Simulated: the old way, in the simulator.\n- Physically verified: nothing yet.\n", ""), encoding="utf-8")
    monkeypatch.setattr(rc, "ROOT", repo)
    monkeypatch.setattr(rc, "git", lambda *a: "")
    assert not rc.check_changelog("1.0.19")[0]  # empty, no fragments
    (repo / cl.FOLDER / "one.md").write_text("- **One.**\n\nSimulated: one.\n", encoding="utf-8")
    ok, msg = rc.check_changelog("1.0.19")
    assert ok and "1 fragment to fold in" in msg
    ok, msg = rc.check_changelog("1.0.19", release=True)
    assert not ok and "changelog.py fold 1.0.19" in msg
    (repo / cl.FOLDER / "two.md").write_text("- **Two.**\n", encoding="utf-8")
    ok, msg = rc.check_changelog("1.0.19")
    assert not ok and "two.md" in msg


def test_a_note_written_as_a_list_line_is_a_note(repo):
    path = repo / cl.FOLDER / "listed.md"
    path.write_text("- **A.**\n- Simulated: x in the sim\n- Physically verified: on a test printer\n", encoding="utf-8")
    assert cl.check(repo)[0]
    frag, problems = cl.parse(path)
    assert problems == [] and frag.lines == ["- **A.**"]
    assert (frag.simulated, frag.physical) == ("x in the sim", "on a test printer")
