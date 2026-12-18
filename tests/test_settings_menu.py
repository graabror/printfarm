"""The Settings menu in groups, its search and "More" on a phone (app/web/settings_menu.py,
docs/design/first-run-and-settings.md 2d)."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.adapters.registry import AdapterFactory
from app.domain.manager import StatusManager
from app.features import Features
from app.web import settings_menu
from app.web.app import create_app
from tests.conftest import VIEWER_PW, Services, login

EN = json.loads((Path(__file__).resolve().parents[1] / "app" / "web" / "i18n" / "en.json").read_text(encoding="utf-8"))


class Who:
    def __init__(self, role: str) -> None:
        self.role = role

    def has_role(self, role: str) -> bool:
        order = ["viewer", "operator", "admin"]
        return order.index(self.role) >= order.index(role)


def on(_name: str) -> bool:
    return True


def test_every_page_has_a_text_and_a_group_and_no_address_twice():
    hrefs = [p.href for _, pages in settings_menu.GROUPS for p in pages]
    assert len(hrefs) == len(set(hrefs))
    for group, pages in settings_menu.GROUPS:
        assert group is None or group in EN
        for p in pages:
            assert p.title in EN, p.title
            assert p.words, f"{p.key} has nothing to search in"
            assert any(settings_menu._belongs(k, p.words) for k in EN), f"{p.key}: no text matches its words"


def test_the_groups_are_by_task_and_a_features_page_stands_with_its_task():
    names = [EN[g] if g else "General" for g, _ in settings_menu.GROUPS]
    assert names == ["General", "Printers and power", "Production", "People and access", "Administration"]
    where = {p.key: EN[g] if g else "" for g, pages in settings_menu.GROUPS for p in pages}
    # operator 2026-12-18: a feature's own page stands in the group of its task, not under a Features heading
    assert {k: where[k] for k in ("power", "power_circuits", "firmware")} == dict.fromkeys(
        ("power", "power_circuits", "firmware"), "Printers and power")
    assert {k: where[k] for k in ("start_rules", "slicing", "slicer_link", "stock", "records")} == dict.fromkeys(
        ("start_rules", "slicing", "slicer_link", "stock", "records"), "Production")
    assert {k: where[k] for k in ("features", "addons", "notify", "texts", "stats", "log", "about")} == dict.fromkeys(
        ("features", "addons", "notify", "texts", "stats", "log", "about"), "Administration")
    admin = [p.key for g, pages in settings_menu.GROUPS if g == "features.group.admin" for p in pages]
    assert admin[0] == "features"  # the switches first
    production = [p.key for g, pages in settings_menu.GROUPS if g == "features.group.production" for p in pages]
    assert production.index("slicer_link") == production.index("slicing") + 1
    # every feature with a page has exactly one place
    from app.features import REGISTRY
    placed = [p.key for _, pages in settings_menu.GROUPS for p in pages if p.feature]
    assert sorted(placed) == sorted(f.name for f in REGISTRY if f.page is not None)
    # under the heading it has on the Features page; Status and display (only Statistics) goes under Administration
    group_of = {p.key: g for g, pages in settings_menu.GROUPS for p in pages}
    for f in REGISTRY:
        if f.page is not None:
            assert group_of[f.name] == ("features.group.admin" if f.group == "display" else f"features.group.{f.group}")
    assert "setup" not in where  # the setup wizard is a button on About and setup


def test_slicer_link_stands_under_slicing_only_when_slicing_is_there():
    def production(who, feature):
        return [g for g in settings_menu.menu(Who(who), feature, True) if g["title"] == "features.group.production"][0]
    sub = {p["key"]: p["sub"] for p in production("admin", on)["pages"]}
    assert sub["slicer_link"] is True and sub["slicing"] is False and sub["stock"] is False
    # an operator does not see Slicing, and with Slicing off nobody does: then Slicer link is an ordinary entry
    assert {p["key"]: p["sub"] for p in production("operator", on)["pages"]} == {"slicer_link": False, "stock": False}
    assert {p["key"]: p["sub"] for p in production("admin", lambda n: n != "slicing")["pages"]}["slicer_link"] is False


def test_an_operator_sees_the_features_pages_in_their_groups():
    groups = {g["title"]: [p["key"] for p in g["pages"]] for g in settings_menu.menu(Who("operator"), on, True)}
    assert groups == {None: ["general"], "features.group.printers": ["firmware"],
                      "features.group.production": ["stock", "slicer_link"],
                      "features.group.admin": ["notify", "log", "feedback", "about"]}


def test_a_viewer_sees_only_what_a_viewer_may_open_and_switched_off_features_are_gone():
    viewer = settings_menu.menu(Who("viewer"), on, True, "/log")
    keys = [p["key"] for g in viewer for p in g["pages"]]
    assert keys == ["general", "log", "about"]
    assert [p for g in viewer for p in g["pages"] if p["current"]][0]["key"] == "log"
    admin = settings_menu.menu(Who("admin"), lambda n: n != "power", False, "/admin/printers/12/edit")
    keys = [p["key"] for g in admin for p in g["pages"]]
    assert "power" not in keys and "start_rules" not in keys and "slicer" not in keys  # no job system
    assert [p["key"] for g in admin if g["title"] == "features.group.production" for p in g["pages"]] == ["stock"]
    assert [p["key"] for g in admin for p in g["pages"] if p["current"]] == ["printers"]


def test_search_finds_a_page_by_its_name_and_by_a_text_on_it_and_never_a_hidden_page():
    hits = settings_menu.search("backup", EN, Who("admin"), on, True)
    assert hits[0]["href"] == "/admin/backup" and hits[0]["snippet"] == ""  # the name first, without a snippet
    hits = settings_menu.search("access code", EN, Who("admin"), on, True)
    assert "/admin/printers" in [h["href"] for h in hits]
    assert all(h["snippet"] for h in hits if h["href"] == "/admin/printers")
    assert "{" not in "".join(h["snippet"] for h in hits)  # parameters are not shown raw
    assert "/admin/backup" not in [h["href"] for h in settings_menu.search("backup", EN, Who("viewer"), on, True)]
    assert "/admin/power" not in [h["href"] for h in settings_menu.search("relay", EN, Who("admin"), lambda n: n != "power", True)]
    assert "/admin/power" in [h["href"] for h in settings_menu.search("relay", EN, Who("admin"), on, True)]
    assert settings_menu.search("x", EN, Who("admin"), on, True) == []  # one letter is no search


def test_the_search_answers_in_the_persons_language_and_the_menu_renders(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    c = TestClient(create_app(StatusManager([], AdapterFactory(svc.repo)), svc.auth, svc.repo, start_manager=False))
    with c:
        assert c.get("/settings/search?q=backup", follow_redirects=False).status_code in (302, 303, 401)
        login(c)
        page = c.get("/admin/users").text
        assert 'id="settingsSearch"' in page and 'placeholder="Search settings"' in page
        assert '<a href="/admin/users" aria-current="page">' in page
        r = c.get("/settings/search?q=backup").json()
        assert r["hits"][0]["href"] == "/admin/backup"
        c.cookies.set("pf_lang", "uk")
        uk = c.get("/settings/search?q=резервна").json()["hits"]
        assert uk and uk[0]["href"] == "/admin/backup"
        c.post("/logout", data={"csrf": ""})
        c.cookies.clear()
        login(c, "leser", VIEWER_PW)
        assert "/admin/backup" not in [h["href"] for h in c.get("/settings/search?q=backup").json()["hits"]]


def test_more_on_a_phone_holds_the_pages_a_feature_can_switch_off(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    for name in ("stock", "stats"):
        Features(svc.db).set(name, True, "admin")
    c = TestClient(create_app(StatusManager([], AdapterFactory(svc.repo)), svc.auth, svc.repo, start_manager=False))
    with c:
        login(c)
        page = c.get("/").text
        nav = page[page.index('<nav class="nav"'):page.index("</nav>")]
        assert 'class="nav-stock nav-opt"' in nav and 'href="/stats" class="nav-opt"' in nav
        assert 'id="navMore" aria-expanded="false" aria-controls="navSheet" hidden>More</button>' in nav
    css = (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "css" / "app.css").read_text(encoding="utf-8")
    phone = css[css.index("@media (max-width: 700px)"):]
    assert ".nav.has-more .nav-opt { display: none; }" in phone


def test_a_part_of_a_page_only_some_roles_see_is_searched_only_for_them():
    """Kvalitet, part 1, L1 and L3."""
    viewer = settings_menu.search("language switch", EN, Who("viewer"), on, True)
    assert all("switch" not in h["snippet"].lower() for h in viewer)
    admin = settings_menu.search("language switch", EN, Who("admin"), on, True)
    assert any(h["href"] == "/settings" and "switch" in h["snippet"].lower() for h in admin)
    # Log is found by its name and help, not by the names of the events it lists
    assert settings_menu.search("backup", EN, Who("viewer"), on, True) == []
    assert settings_menu.search("log", EN, Who("viewer"), on, True)[0]["href"] == "/log"


def test_the_index_holds_only_the_pages_texts():
    index = settings_menu.build_index(EN)
    assert sum(len(v) for v in index.values()) < len(EN) / 2
    assert ("log.help" in EN) and len(index["log"]) == 2


def test_notifications_stand_after_add_ons_for_operators_and_administrators():
    """A normal setting since 2026-12-18 (operator): a fixed page, not a feature's, after Add-ons."""
    for role in ("operator", "admin"):
        groups = settings_menu.menu(Who(role), lambda n: False, True, "/settings/notify")
        where = {p["key"]: g["title"] for g in groups for p in g["pages"]}
        assert where["notify"] == "features.group.admin", role
        assert [p["key"] for g in groups for p in g["pages"] if p["current"]] == ["notify"]
    admin = [p["key"] for g in settings_menu.menu(Who("admin"), on, True, "/") for p in g["pages"]]
    assert admin[admin.index("addons") + 1] == "notify"
    assert "notify" not in [p["key"] for g in settings_menu.menu(Who("viewer"), on, True, "/") for p in g["pages"]]
