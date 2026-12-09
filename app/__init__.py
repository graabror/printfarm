"""Lokal printfarm."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

__version__ = "1.0.14"


def build_id() -> str:
    """Version and commit: from ``PRINTFARM_BUILD`` (set in the container image) or Git during development."""
    env = os.environ.get("PRINTFARM_BUILD", "").strip()
    if env:
        return f"{__version__}+{env}"
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=Path(__file__).resolve().parents[1],
                             capture_output=True, text=True, timeout=2)
        if out.returncode == 0 and out.stdout.strip():
            return f"{__version__}+{out.stdout.strip()}"
    except (OSError, subprocess.SubprocessError):
        pass
    return __version__
