"""Every shell script that is delivered parses, in the shells it will meet.

One place for what five test files used to check for their own scripts. A new script under packaging/ is
found by itself. The installer and the helpers run with /bin/sh, which is dash on Debian, Ubuntu and
Raspberry Pi OS: dash is used too when this machine has it.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def shell_scripts() -> list:
    found = []
    for p in sorted((ROOT / "packaging").rglob("*")):
        if not p.is_file() or "__pycache__" in p.parts or p.suffix in (".py", ".ps1", ".html", ".yaml", ".env", ".lock", ".txt"):
            continue
        try:
            first = p.open("rb").readline()
        except OSError:
            continue
        if first.startswith(b"#!") and b"sh" in first:
            found.append(p)
    return found


SCRIPTS = shell_scripts()


def test_the_scripts_are_found():
    names = {p.name for p in SCRIPTS}
    assert {"installer.sh", "printfarm-stick.sh", "printfarm-update", "printfarm-updater", "postinst", "prerm",
            "postrm", "docker-entrypoint", "docker-healthcheck", "orca-slicer", "printfarm-server"} <= names


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: str(p.relative_to(ROOT / "packaging")))
def test_script_is_posix_shell_that_parses(script):
    assert script.read_text(encoding="utf-8").startswith("#!/bin/sh\n"), "sh, not bash: the machines have dash"
    for shell in ("sh", "dash"):
        if shutil.which(shell):
            p = subprocess.run([shell, "-n", str(script)], capture_output=True, text=True)
            assert p.returncode == 0, f"{shell}: {p.stderr}"
