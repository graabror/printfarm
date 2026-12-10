"""Addresses of the app's own static files with a version in them (performance review 2026-12-09, L2).

``asset("js/wall.js")`` gives ``/static/js/wall.js?v=<12 hex of the file's content>``. Such an address never
changes content, so the browser (and a proxy such as Cloudflare in front) keeps it for a year without asking
again; a new version of the file has a new address. The hash is worked out once per file, and again only when
the file's modification time changes (during development).
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Dict, Tuple

STATIC = Path(__file__).resolve().parent / "static"
IMMUTABLE = "public, max-age=31536000, immutable"
_seen: Dict[str, Tuple[float, str]] = {}


def version(path: str) -> str:
    """The 12 hex of the file's content, or "" when there is no such file."""
    p = STATIC / path
    try:
        mtime = p.stat().st_mtime
    except (OSError, ValueError):
        return ""
    got = _seen.get(path)
    if got is None or got[0] != mtime:
        got = (mtime, hashlib.sha256(p.read_bytes()).hexdigest()[:12])
        _seen[path] = got
    return got[1]


def asset(path: str) -> str:
    v = version(path)
    return f"/static/{path}?v={v}" if v else "/static/" + path


def is_current(url_path: str, v: str) -> bool:
    """True when ``v`` is the current version of the file at ``/static/...``: only then may the answer be kept for
    a year. An old or made-up ``v`` (an old page during an update, a rollback) is answered with ``no-cache``, so the
    file now served is never kept under an address that names another version (code review 2026-12-09, L2)."""
    if not url_path.startswith("/static/") or ".." in url_path:
        return False
    return bool(v) and version(url_path[len("/static/"):]) == v
