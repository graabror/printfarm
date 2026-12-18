"""Parts of the app an administrator can switch on or off (Settings › Features).

Off means hidden, not deleted: what a feature has stored stays, and is there again when it is switched on.
One exception: Statistics. Switching it off deletes every statistic, after a confirmation that says so, and
nothing is collected while it is off (operator 2026-12-09).

Sign-in, roles, the log, backup, update, remote access, the start rules and the confirmations at a start are not
features and cannot be switched off.

Adding a feature is one entry in REGISTRY below: its name, its group on the Features page, whether a new installation has it on, whether an
installation from before 1.0.16 had it on, the addresses that answer "not found" while it is off, and its own page
in the Settings menu (shown in its group while the feature is on). Its texts are ``features.<name>`` and
``features.<name>_help`` in en.json. A feature that is not finished is also named in HIDDEN.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Optional, Tuple

from app.auth import now_iso

log = logging.getLogger(__name__)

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
    group: str                       # one of GROUPS: its heading on the Features page
    new: Any                         # on in a new installation: True, False or WHEN_SLICER
    before: bool                     # on in an installation from before 1.0.16 that had saved nothing
    paths: Tuple[str, ...] = ()      # addresses (by their start) that answer "not found" while it is off; an address
                                     # with an id in the middle checks in its handler (POST /files/{id}/slice)
    page: Optional[SettingsPage] = None
    jobs: bool = False               # needs the job system (HAS_JOBS); without it the feature is not offered
    key: Optional[Tuple[str, str, str]] = None  # (settings key, value for on, value for off); default feature.<name>


# The groups on the Features page, in their order (operator 2026-12-18). Headings are ``features.group.<name>``.
GROUPS: Tuple[str, ...] = ("production", "display", "printers", "admin")

# The order within a group is the order on the Features page; the Settings menu follows the whole list.
REGISTRY: List[Feature] = [
    Feature("stock", "production", new=False, before=True, paths=("/stock",),
            page=SettingsPage("/stock/settings", "stock.settings.title", role="operator",
                              words=("stock.settings", "stock.count_mode", "stock.label"))),
    Feature("slicing", "production", new=WHEN_SLICER, before=True,
            paths=("/admin/slicer", "/slice-jobs", "/orca", "/slicing"), jobs=True,
            page=SettingsPage("/admin/slicer", "slicer.title", words=("slicer", "quality"))),
    Feature("projects", "production", new=False, before=False, paths=("/projects", "/api/projects"), jobs=True),
    Feature("slicer_link", "production", new=False, before=False, paths=("/print-host", "/settings/slicer-link"),
            jobs=True, page=SettingsPage("/settings/slicer-link", "slicer_link.title", role="operator",
                                         words=("slicer_link",))),
    # Quality records (docs/features/quality-records.md): off until an admin turns it on, also on old installations
    Feature("records", "production", new=False, before=False,
            paths=("/records", "/api/records", "/files/qualified", "/settings/records"),
            jobs=True, page=SettingsPage("/settings/records", "record.settings.title", words=("record.settings",))),
    Feature("camera_tiles", "display", new=True, before=True),
    Feature("floor_map", "display", new=False, before=True, paths=("/api/floor",)),
    Feature("rows", "display", new=False, before=False, paths=("/admin/rows",)),
    Feature("stats", "display", new=False, before=True, paths=("/stats", "/settings/statistics"),
            page=SettingsPage("/settings/statistics", "stats.settings_title", words=("stats.settings", "stats.keep"))),
    Feature("power", "printers", new=False, before=False, paths=("/admin/power",),
            page=SettingsPage("/admin/power", "power.title", words=("power",))),
    Feature("power_circuits", "printers", new=False, before=False, paths=("/admin/power-circuits",), jobs=True,
            page=SettingsPage("/admin/power-circuits", "circuits.title", words=("circuits",))),
    Feature("firmware", "printers", new=False, before=False, paths=("/firmware",),
            page=SettingsPage("/firmware", "firmware.title", role="operator", words=("firmware",))),
    Feature("texts", "admin", new=False, before=True, paths=("/admin/translations",),
            page=SettingsPage("/admin/translations", "nav.texts", words=("texts",))),
    # The Feedback button had its own setting before the Features page: the same key and values are kept.
    Feature("feedback", "admin", new=False, before=True, key=("feedback.enabled", "on", "off")),
]
BY_NAME: Dict[str, Feature] = {f.name: f for f in REGISTRY}
FEATURES: List[str] = [f.name for f in REGISTRY]
# Set once, when an installation first starts with this version: what it had on is then saved, so only a new
# installation gets the new defaults (operator 2026-12-09).
DEFAULTS_KEY = "features.defaults"
DEFAULTS_VERSION = "1.0.16"

# Not finished (operator 2026-12-18): offered only to a farm that already has one on, and to testers who name it in
# PRINTFARM_PREVIEW. One that is off is not listed on the Features page, in the setup wizard or in the menu, and its
# addresses answer "not found" as for any feature that is off. Take a name out of here when the feature is ready.
HIDDEN: Tuple[str, ...] = ("records", "firmware", "power_circuits")
PREVIEW_ENV = "PRINTFARM_PREVIEW"


def preview_from_env(value: Optional[str] = None) -> FrozenSet[str]:
    """The hidden features PRINTFARM_PREVIEW names (a comma list). A name that is not a hidden feature is
    ignored, with one log line."""
    raw = os.environ.get(PREVIEW_ENV, "") if value is None else value
    names = [n.strip().lower() for n in raw.split(",") if n.strip()]
    unknown = [n for n in names if n not in HIDDEN]
    if unknown:
        log.warning("%s: ignored %s (the hidden features are %s)", PREVIEW_ENV, ", ".join(unknown), ", ".join(HIDDEN))
    return frozenset(n for n in names if n in HIDDEN)


def key_of(name: str) -> Tuple[str, str, str]:
    return BY_NAME[name].key or (f"feature.{name}", "1", "0")


class Features:
    def __init__(self, db: Any, has_slicer: Callable[[], bool] = lambda: False,
                 preview: Iterable[str] = ()) -> None:
        self.db = db
        self.has_slicer = has_slicer
        self.preview = frozenset(preview)  # hidden features a tester has asked to see (PRINTFARM_PREVIEW)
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

    def listed(self, name: str) -> bool:
        """Whether the Features page and the setup wizard offer it: every feature that is not hidden, and a hidden
        one while it is on (so it can be switched off) or named in PRINTFARM_PREVIEW."""
        return name not in HIDDEN or name in self.preview or self.on(name)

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
