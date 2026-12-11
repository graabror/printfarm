"""Parts of the app an administrator can switch on or off (Settings › Features).

Off means hidden, not deleted: what a feature has stored stays, and is there again when it is switched on.
One exception: Statistics. Switching it off deletes every statistic, after a confirmation that says so, and
nothing is collected while it is off (operator 2026-12-09).

Sign-in, roles, the log, backup, update, remote access, the start rules and the confirmations at a start are not
features and cannot be switched off.

Adding a feature is one entry in REGISTRY below: its name, whether a new installation has it on, whether an
installation from before 1.0.16 had it on, the addresses that answer "not found" while it is off, and its own page
in the Settings menu (shown under Features while the feature is on). Its texts are ``features.<name>`` and
``features.<name>_help`` in en.json.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.auth import now_iso

# A new installation has Slicing on only when it has a slicer (the slicer service or the full OrcaSlicer).
WHEN_SLICER = "slicer"


@dataclass(frozen=True)
class SettingsPage:
    """A feature's own page in the Settings menu (app/web/settings_menu.py)."""
    href: str
    title: str                       # text key
    role: str = "admin"              # "" everyone, "operator", "admin"
    words: Tuple[str, ...] = ()      # text keys the settings search looks in (see settings_menu.Page)
    exact: bool = False


@dataclass(frozen=True)
class Feature:
    name: str
    new: Any                         # on in a new installation: True, False or WHEN_SLICER
    before: bool                     # on in an installation from before 1.0.16 that had saved nothing
    paths: Tuple[str, ...] = ()      # addresses (by their start) that answer "not found" while it is off; an address
                                     # with an id in the middle checks in its handler (POST /files/{id}/slice)
    page: Optional[SettingsPage] = None
    jobs: bool = False               # needs the job system (HAS_JOBS); without it the feature is not offered
    key: Optional[Tuple[str, str, str]] = None  # (settings key, value for on, value for off); default feature.<name>


# The order is the order on the Features page and in the Settings menu.
REGISTRY: List[Feature] = [
    Feature("stats", new=False, before=True, paths=("/stats", "/settings/statistics"),
            page=SettingsPage("/settings/statistics", "stats.settings_title", words=("stats.settings", "stats.keep"))),
    Feature("stock", new=False, before=True, paths=("/stock",),
            page=SettingsPage("/stock/settings", "stock.settings.title", role="operator",
                              words=("stock.settings", "stock.count_mode", "stock.label"))),
    Feature("projects", new=False, before=False, paths=("/projects", "/api/projects"), jobs=True),
    Feature("slicing", new=WHEN_SLICER, before=True, paths=("/admin/slicer", "/slice-jobs", "/orca", "/slicing"), jobs=True,
            page=SettingsPage("/admin/slicer", "slicer.title", words=("slicer", "quality"))),
    Feature("slicer_link", new=False, before=False, paths=("/print-host", "/settings/slicer-link"), jobs=True,
            page=SettingsPage("/settings/slicer-link", "slicer_link.title", role="operator", words=("slicer_link",))),
    Feature("notify", new=False, before=True, paths=("/admin/notify", "/settings/notify"),
            page=SettingsPage("/settings/notify", "notify.title", role="operator", words=("notify",))),
    Feature("texts", new=False, before=True, paths=("/admin/translations",),
            page=SettingsPage("/admin/translations", "nav.texts", words=("texts",))),
    Feature("floor_map", new=False, before=True, paths=("/api/floor",)),
    Feature("camera_tiles", new=True, before=True),
    Feature("rows", new=False, before=False, paths=("/admin/rows",)),
    Feature("firmware", new=False, before=False, paths=("/firmware",),
            page=SettingsPage("/firmware", "firmware.title", role="operator", words=("firmware",))),
    Feature("power", new=False, before=False, paths=("/admin/power",),
            page=SettingsPage("/admin/power", "power.title", words=("power",))),
    Feature("power_circuits", new=False, before=False, paths=("/admin/power-circuits",), jobs=True,
            page=SettingsPage("/admin/power-circuits", "circuits.title", words=("circuits",))),
    # Quality records (docs/features/quality-records.md): off until an admin turns it on, also on old installations
    Feature("records", new=False, before=False, paths=("/records", "/api/records", "/files/qualified", "/files/tdp", "/settings/records"),
            jobs=True, page=SettingsPage("/settings/records", "record.settings.title", words=("record.settings",))),
    # The Feedback button had its own setting before the Features page: the same key and values are kept.
    Feature("feedback", new=False, before=True, key=("feedback.enabled", "on", "off")),
]
BY_NAME: Dict[str, Feature] = {f.name: f for f in REGISTRY}
FEATURES: List[str] = [f.name for f in REGISTRY]
# Set once, when an installation first starts with this version: what it had on is then saved, so only a new
# installation gets the new defaults (operator 2026-12-09).
DEFAULTS_KEY = "features.defaults"
DEFAULTS_VERSION = "1.0.16"


def key_of(name: str) -> Tuple[str, str, str]:
    return BY_NAME[name].key or (f"feature.{name}", "1", "0")


class Features:
    def __init__(self, db: Any, has_slicer: Callable[[], bool] = lambda: False) -> None:
        self.db = db
        self.has_slicer = has_slicer
        # Every address of every feature, longest first, so "/settings/slicer-link" is never taken for a shorter one
        self._paths = sorted(((p, f.name) for f in REGISTRY for p in f.paths), key=lambda x: -len(x[0]))

    def default(self, name: str) -> bool:
        new = BY_NAME[name].new
        return bool(self.has_slicer()) if new == WHEN_SLICER else bool(new)

    def on(self, name: str) -> bool:
        key, yes, _ = key_of(name)
        r = self.db.one("SELECT value FROM settings WHERE key = ?", (key,))
        return self.default(name) if r is None else r["value"] == yes

    def all(self) -> Dict[str, bool]:
        return {name: self.on(name) for name in FEATURES}

    def set(self, name: str, on: bool, user: str) -> bool:
        """Save the choice. True when it changed something."""
        if self.on(name) == on:
            return False
        self._save(name, on, user)
        return True

    def _save(self, name: str, on: bool, user: str) -> None:
        key, yes, no = key_of(name)
        self.db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
                        "updated_by = excluded.updated_by", (key, yes if on else no, now_iso(), user))

    def keep_what_was_on(self, new_install: bool) -> List[str]:
        """Once per installation, at start-up. An installation from before 1.0.16 keeps what it had: for every
        feature it never saved a choice for, the old default is saved. A new installation saves nothing and gets
        the new defaults. Returns the names saved."""
        if self.db.one("SELECT 1 FROM settings WHERE key = ?", (DEFAULTS_KEY,)):
            return []
        saved = []
        if not new_install:
            for f in REGISTRY:
                if self.db.one("SELECT 1 FROM settings WHERE key = ?", (key_of(f.name)[0],)) is None:
                    self._save(f.name, f.before, "system")
                    saved.append(f.name)
        self.db.execute("INSERT OR IGNORE INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?)",
                        (DEFAULTS_KEY, DEFAULTS_VERSION, now_iso(), "system"))
        return saved

    def for_path(self, path: str) -> str:
        """The feature the address belongs to, or ""."""
        for start, name in self._paths:
            if path == start or path.startswith(start + "/") or path.startswith(start + "."):
                return name
        return ""
