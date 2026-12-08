"""Parts of the app an administrator can switch on or off (Settings › Features).

Off means hidden, not deleted: what a feature has stored stays, and is there again when it is switched on.
Sign-in, roles, the log, backup, update and the confirmations at a start are not features and cannot be
switched off.
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

from app.auth import now_iso

# name → on when nothing is saved. What an installation already shows stays on; the rest starts off.
FEATURES: Dict[str, bool] = {
    "rows": False,
    "stock": True,
    "stats": True,
    "slicing": True,
    "slicer_link": False,
    "firmware": False,
    "power": False,
    "feedback": True,
    "projects": False,
}
# The Feedback button had its own setting before this page: the same key and values are kept.
KEYS: Dict[str, Tuple[str, str, str]] = {"feedback": ("feedback.enabled", "on", "off")}
# The addresses of a feature, by their start. A feature that is off answers "not found" on them.
PATHS: List[Tuple[str, str]] = [
    ("/stock", "stock"),
    ("/stats", "stats"),
    ("/admin/slicer", "slicing"),
    ("/slice-jobs", "slicing"),
    ("/orca", "slicing"),
    ("/print-host", "slicer_link"),
    ("/settings/slicer-link", "slicer_link"),
    ("/firmware", "firmware"),
    ("/admin/power", "power"),
    ("/projects", "projects"),
    ("/api/projects", "projects"),
]


def key_of(name: str) -> Tuple[str, str, str]:
    return KEYS.get(name, (f"feature.{name}", "1", "0"))


class Features:
    def __init__(self, db: Any) -> None:
        self.db = db

    def on(self, name: str) -> bool:
        key, yes, _ = key_of(name)
        r = self.db.one("SELECT value FROM settings WHERE key = ?", (key,))
        return FEATURES[name] if r is None else r["value"] == yes

    def all(self) -> Dict[str, bool]:
        return {name: self.on(name) for name in FEATURES}

    def set(self, name: str, on: bool, user: str) -> bool:
        """Save the choice. True when it changed something."""
        if self.on(name) == on:
            return False
        key, yes, no = key_of(name)
        self.db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
                        "updated_by = excluded.updated_by", (key, yes if on else no, now_iso(), user))
        return True

    def for_path(self, path: str) -> str:
        """The feature the address belongs to, or ""."""
        for start, name in PATHS:
            if path == start or path.startswith(start + "/") or path.startswith(start + "."):
                return name
        return ""
