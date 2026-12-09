"""Translated documents (scripts/translations.py) and the translated guide under Help (app/web/helpdoc.py)."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.adapters.registry import AdapterFactory
from app.domain.manager import StatusManager
from app.web import helpdoc
from app.web.app import create_app
from tests.conftest import Services, login

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import translations as tr  # noqa: E402

EN = "# Guide\n\n## 1. Open the app\n\nOpen it.\n\n### Language and theme\n\nPick one.\n\n## 2. Stock\n\nSpools.\n"
UK = ("<!-- translated from app/web/help/user-guide.md at 0123456789ab -->\n# Посібник\n\n"
      "## 1. Відкрийте застосунок\n\nВідкрийте.\n\n### Мова й тема\n\nОберіть.\n\n## 2. Склад\n\nКотушки.\n")


@pytest.fixture
def guide_dir(tmp_path, monkeypatch):
    (tmp_path / "user-guide.md").write_text(EN, encoding="utf-8")
    monkeypatch.setattr(helpdoc, "GUIDE", tmp_path / "user-guide.md")
    helpdoc.guide.cache_clear()
    yield tmp_path
    helpdoc.guide.cache_clear()


def test_a_translated_guide_keeps_the_english_anchors(guide_dir):
    (guide_dir / "user-guide.uk.md").write_text(UK, encoding="utf-8")
    body, toc = helpdoc.guide("uk")
    assert toc == [("open-the-app", "1. Відкрийте застосунок"), ("stock", "2. Склад")]
    assert 'id="language-and-theme"' in body and "Котушки." in body
    assert "translated from" not in body  # the marker is not shown
    assert helpdoc.guide("en")[1][0] == ("open-the-app", "1. Open the app")
    assert helpdoc.guide("nb")[1][0][1] == "1. Open the app"  # no Norwegian guide: English


def test_a_translation_with_other_headings_is_not_shown(guide_dir):
    (guide_dir / "user-guide.uk.md").write_text(UK.replace("### Мова й тема", "## Мова й тема"), encoding="utf-8")
    assert helpdoc.translation("uk") is None
    assert helpdoc.guide("uk")[1][0][1] == "1. Open the app"


def test_help_is_in_ukrainian_on_a_ukrainian_device_and_says_so_only_when_it_is_not(guide_dir, tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    c = TestClient(create_app(StatusManager([], AdapterFactory(svc.repo)), svc.auth, svc.repo, start_manager=False))
    with c:
        login(c)
        c.cookies.set("pf_lang", "uk")
        page = c.get("/help").text
        assert "Spools." in page and "Посібник доступний лише англійською." in page
        (guide_dir / "user-guide.uk.md").write_text(UK, encoding="utf-8")
        helpdoc.guide.cache_clear()
        page = c.get("/help").text
        assert "Котушки." in page and "Посібник доступний лише англійською." not in page


def test_every_translation_has_its_place_and_a_marker_naming_its_source():
    for source in ("README.md", "docs/operations/update.md", "app/web/help/user-guide.md"):
        assert tr.source_of(tr.target_of(source, "uk")) == (source, "uk")
    assert tr.target_of("docs/glossary.md", "uk") == "docs/uk/glossary.md"
    for path in tr.translations():
        assert tr.problems(path) == [], path


def test_links_point_at_a_translation_when_there_is_one_and_at_the_english_otherwise():
    text = "[a](../features/stock.md#x) [b](https://example.org) [c](#here)\n```\n[d](../x.md)\n```\n"
    out = tr.relink(text, "docs/uk/operations/update.md", "uk", written_at="docs/operations/update.md")
    expected = ("../../features/stock.md#x" if not (ROOT / "docs/uk/features/stock.md").exists()
                else "../features/stock.md#x")
    assert f"[a]({expected})" in out and "[b](https://example.org)" in out and "[c](#here)" in out
    assert "[d](../x.md)" in out  # code is left alone
    # a link to the page's own translation, from the README at the top
    out = tr.relink("[g](docs/glossary.md) [me](README.md)", "docs/uk/README.md", "uk", written_at="README.md")
    assert "[me](README.md)" in out
    assert re.search(r"\[g\]\((glossary\.md|\.\./glossary\.md)\)", out)


def test_a_ukrainian_readme_is_linked_from_the_english_one():
    if (ROOT / "docs/uk/README.md").exists():
        assert "(docs/uk/README.md)" in (ROOT / "README.md").read_text(encoding="utf-8")


def test_placing_a_translation_again_where_it_lies_keeps_its_links(tmp_path, monkeypatch):
    """Bringing a translation up to date: its links were written for its own place, not the English one's."""
    monkeypatch.setattr(tr, "ROOT", tmp_path)
    for f in ("docs/features/a.md", "docs/roadmap.md"):
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text("# A\n", encoding="utf-8")
    monkeypatch.setattr(tr, "git", lambda *a: (0, "abc1234") if a[0] == "rev-parse" else (0, ""))
    target = tmp_path / "docs/uk/features/a.md"
    target.parent.mkdir(parents=True)
    target.write_text("<!-- translated from docs/features/a.md at 0000000 -->\n[r](../../roadmap.md)\n", encoding="utf-8")
    assert tr.cmd_place(str(target), "docs/features/a.md", "uk") == 0
    assert target.read_text(encoding="utf-8") == "<!-- translated from docs/features/a.md at abc1234 -->\n[r](../../roadmap.md)\n"
