"""scripts/check_private_names.py: the guard the git hooks run before a commit or push."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_private_names.py"


def run(patterns, *args, cwd=None):
    env = dict(os.environ, PRIVATE_PATTERNS_FILE=str(patterns))
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, env=env, cwd=cwd)


def _small_repo(path):
    """A repository of one committed file: the script reads the tree of the repository it runs in."""
    git = lambda *a: subprocess.run(["git", *a], cwd=path, check=True, capture_output=True)  # noqa: E731
    path.mkdir()
    git("init", "-q")
    (path / "f.txt").write_text("nothing here\n")
    git("add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "x")
    return path


def test_a_match_fails_and_names_the_file_but_never_the_text(tmp_path):
    p = tmp_path / "p.txt"
    p.write_text("# a comment\nGNU AFFERO GENERAL PUBLIC\n", encoding="utf-8")
    r = run(p)
    assert r.returncode == 1 and "LICENSE:" in r.stdout and "(pattern on line 2)" in r.stdout
    assert "AFFERO" not in r.stdout


def test_no_match_passes(tmp_path):
    p = tmp_path / "p.txt"
    p.write_text("zz-no-file-" + "has-this-zz\n", encoding="utf-8")  # in two parts, or this file would match
    r = run(p, "--ref", "HEAD", cwd=_small_repo(tmp_path / "repo"))  # a whole tree, but a small one
    assert r.returncode == 0 and "is clean (1 patterns)" in r.stdout


def test_without_a_pattern_file_it_passes_unless_required(tmp_path):
    assert run(tmp_path / "none.txt").returncode == 0
    assert run(tmp_path / "none.txt", "--require").returncode == 1


def test_a_worktree_finds_the_pattern_file_of_its_main_checkout(tmp_path):
    """A git worktree has no local/: the default pattern file is then looked up in the main checkout."""
    main, wt = tmp_path / "main", tmp_path / "wt"
    script = Path(__file__).resolve().parent.parent / "scripts" / "check_private_names.py"
    git = lambda *a, cwd=main: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)
    main.mkdir()
    git("init", "-q")
    (main / "scripts").mkdir()
    (main / "scripts" / "check_private_names.py").write_bytes(script.read_bytes())
    (main / "f.txt").write_text("nothing here\n")
    git("add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "x")
    (main / "local").mkdir()
    (main / "local" / "private-patterns.txt").write_text("nothing\n")
    git("worktree", "add", "-q", str(wt))
    env = {k: v for k, v in os.environ.items() if k != "PRIVATE_PATTERNS_FILE"}
    r = subprocess.run([sys.executable, "scripts/check_private_names.py", "--require"], cwd=wt, env=env,
                       capture_output=True, text=True)
    assert r.returncode == 1 and "f.txt:1" in r.stdout
