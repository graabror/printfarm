"""The Settings menu: its groups, its pages and the search over them (docs/design/first-run-and-settings.md, 2d).

One list drives both the menu at the side of every Settings page and the search box above it, so a page that is
hidden from a person (by role or by a feature switched off) is never found by the search either. Every page keeps
its address; only the group it stands in is decided here.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.features import REGISTRY


@dataclass(frozen=True)
class Page:
    key: str            # short name, used in tests and the search result
    href: str
    title: str          # text key
    role: str = ""      # "" everyone, "operator", "admin"
    feature: str = ""   # a feature in app/features.py that must be on
    jobs: bool = False  # needs the job system (HAS_JOBS)
    exact: bool = False  # the address must match exactly (otherwise: starts with)
    parent: str = ""    # key of the page it stands under, indented, when that page is shown too (Slicer link)
    # Text keys the search looks in: a key matches a word that it equals or that it starts with, followed by "."
    # or "_". Written without the dot, so the check for dead texts (tests/test_i18n_unused.py) does not take
    # them for keys built in code. "word:role" limits that part of the page to a role; the longest word wins.
    words: Tuple[str, ...] = field(default=())


# Slicer link is a part of slicing: it stands indented under Slicing when Slicing is shown (operator 2026-12-18).
# Not a tab on the Slicing page: an operator sees Slicer link but not Slicing.
_PARENT = {"slicer_link": "slicing"}

# A feature's own page stands in the menu group of its group on the Features page (Feature.group, operator
# 2026-12-18), under the same heading. Status and display has only Statistics with a page of its own, so that
# goes under Administration, beside History. Adding a feature is still one entry in app/features.py.
_MENU_GROUP = {"production": "features.group.production", "printers": "features.group.printers",
               "display": "features.group.admin", "admin": "features.group.admin"}


def _feature_page(f: Any) -> Page:
    return Page(f.name, f.page.href, f.page.title, role=f.page.role, feature=f.name, jobs=f.jobs,
                exact=f.page.exact, words=f.page.words, parent=_PARENT.get(f.name, ""))


def _features(group: str) -> List[Page]:
    """The feature pages of one menu group, in registry order, each one with a parent right after that parent.
    A page shows while its feature is on; a hidden feature (HIDDEN) that is off is off, so it is not shown either."""
    pages = [_feature_page(f) for f in REGISTRY
             if f.page is not None and _MENU_GROUP.get(f.group, "features.group.admin") == group]
    out = [p for p in pages if not p.parent or p.parent not in {q.key for q in pages}]
    for child in (p for p in pages if p not in out):
        out.insert(out.index(next(q for q in out if q.key == child.parent)) + 1, child)
    return out


# (group text key or None, pages). Grouped by what one comes to do (operator 2026-12-09); the features' own pages
# stand in those groups too, and the group names are the Features page's (operator 2026-12-18).
GROUPS: List[Tuple[Optional[str], List[Page]]] = [
    (None, [
        Page("general", "/settings", "settings.general", exact=True,
             words=("settings", "pref", "device", "activity.toggle", "device.status", "wall.size",
                    # sections of General that only some roles see (settings.html): searched only for them
                    "pref.switch:admin", "pref.for_everyone:admin")),
    ]),
    ("features.group.printers", [
        Page("printers", "/admin/printers", "nav.printers", role="admin",
             words=("printers", "printer", "setupfile", "pimport")),
        Page("racks", "/admin/racks", "nav.racks", role="admin", words=("racks", "rack", "rows")),
        Page("hms", "/admin/hms", "nav.hms", role="admin", words=("hms",)),
    ] + _features("features.group.printers")),
    ("features.group.production", [
        Page("start_rules", "/admin/start-rules", "nav.start_rules", role="admin", jobs=True,
             words=("rules", "sched")),
    ] + _features("features.group.production")),
    ("settings.group.people", [
        Page("users", "/admin/users", "nav.users", role="admin", words=("users", "role")),
        Page("remote", "/admin/remote", "remote.title", role="admin", words=("remote",)),
    ]),
    ("features.group.admin", [
        # The switches first, where one looks for "can it do X?", and the add-ons beside them
        Page("features", "/admin/features", "features.title", role="admin", words=("features",)),
        Page("addons", "/admin/addons", "addons.title", role="admin", words=("addons",)),
        # A normal setting since 2026-12-18, not a feature: one's own receiver, and for an administrator the shared one
        Page("notify", "/settings/notify", "notify.title", role="operator", words=("notify",)),
    ] + _features("features.group.admin") + [
        # How long the history is kept (retention, 1.0.16): part of running the farm, not a feature
        Page("history", "/admin/history", "history.title", role="admin", words=("history",)),
        Page("backup", "/admin/backup", "nav.backup", role="admin", words=("backup", "setup")),
        Page("update", "/admin/update", "update.title", role="admin", words=("update", "upgrade")),
        # Log names every kind of event; only its name and help are searched, so "backup" finds Backup, not Log.
        Page("log", "/log", "log.title", exact=True, words=("log.title", "log.help")),
        Page("feedback", "/feedback", "feedback.list_title", role="operator", exact=True, words=("feedback",)),
        # The setup wizard is a button on this page, not a menu entry (operator 2026-12-09)
        Page("about", "/about", "about.title", exact=True, words=("about", "firstrun.run_again")),
    ]),
]


def _shown(p: Page, user: Any, feature: Callable[[str], bool], has_jobs: bool) -> bool:
    if p.role and not (user is not None and user.has_role(p.role)):
        return False
    if p.jobs and not has_jobs:
        return False
    return not p.feature or feature(p.feature)


def menu(user: Any, feature: Callable[[str], bool], has_jobs: bool,
         path: str = "") -> List[Dict[str, Any]]:
    """The groups with the pages this person may see; a group with none is left out."""
    out = []
    for group, pages in GROUPS:
        shown = [p for p in pages if _shown(p, user, feature, has_jobs)]
        keys = {p.key for p in shown}
        items = [{"key": p.key, "href": p.href, "title": p.title,
                  "current": (path == p.href) if p.exact else path.startswith(p.href),
                  # indented under its parent only when the parent is there to stand under
                  "sub": bool(p.parent) and p.parent in keys}
                 for p in shown]
        if items:
            out.append({"title": group, "pages": items})
    return out


def _split(word: str) -> Tuple[str, str]:
    w, _, role = word.partition(":")
    return w, role


def _belongs(key: str, words: Tuple[str, ...]) -> bool:
    return _match(key, words) is not None


def _match(key: str, words: Tuple[str, ...]) -> Optional[str]:
    """The role ("" for everyone) of the longest word the key belongs to, or None."""
    best: Optional[Tuple[int, str]] = None
    for word in words:
        w, role = _split(word)
        if key == w or (key.startswith(w) and key[len(w)] in "._"):
            if best is None or len(w) > best[0]:
                best = (len(w), role)
    return None if best is None else best[1]


_PARAM = re.compile(r"\{[a-z_]+\}")


def _clean(text: str) -> str:
    return " ".join(_PARAM.sub("…", text).split())


Index = Dict[str, List[Tuple[str, str, str]]]  # page key -> (lower-case text, clean text, role)


def build_index(texts: Dict[str, str]) -> Index:
    """The texts of each page, once per language: a search then looks at a few hundred strings, not every text in
    the app (Kvalitet, part 1, L2). The app keeps one per language and builds it again when texts change."""
    index: Index = {}
    pages = [p for _, ps in GROUPS for p in ps]
    for k, v in texts.items():
        for p in pages:
            role = _match(k, p.words)
            if role is not None:
                clean = _clean(v)
                index.setdefault(p.key, []).append((clean.lower(), clean, role))
    return index


def search(query: str, texts: Dict[str, str], user: Any, feature: Callable[[str], bool], has_jobs: bool,
           limit: int = 8, index: Optional[Index] = None) -> List[Dict[str, str]]:
    """Pages whose name, group or texts hold every word of the query. `texts` are all texts in the person's
    language (the translator's bundle), so the search finds what the person reads on the page. Texts of a part of
    a page that only some roles see are searched only for them."""
    words = [w for w in query.lower().split() if len(w) >= 2][:6]
    if not words:
        return []
    index = build_index(texts) if index is None else index
    hits: List[Tuple[int, int, Dict[str, str]]] = []
    order = 0
    for group, pages in GROUPS:
        gname = texts.get(group, "") if group else ""
        for p in pages:
            order += 1
            if not _shown(p, user, feature, has_jobs):
                continue
            title = texts.get(p.title, p.title)
            head = f"{title} {gname}".lower()
            if all(w in head for w in words):
                hits.append((0, order, {"href": p.href, "title": title, "group": gname, "snippet": ""}))
                continue
            found = ""
            for low, clean, role in index.get(p.key, ()):
                if role and not (user is not None and user.has_role(role)):
                    continue
                if all(w in low or w in head for w in words):
                    found = clean
                    break
            if found:
                snippet = found if len(found) <= 90 else found[:88].rstrip() + "…"
                hits.append((1, order, {"href": p.href, "title": title, "group": gname, "snippet": snippet}))
    hits.sort(key=lambda h: (h[0], h[1]))
    return [h[2] for h in hits[:limit]]
