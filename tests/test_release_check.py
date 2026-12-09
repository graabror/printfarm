"""scripts/release_check.py: the private-name guard is one of the automatic checks before a merge to main."""
from __future__ import annotations

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "release_check.py"
_spec = importlib.util.spec_from_file_location("release_check", SCRIPT)
release_check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release_check)


def test_without_a_pattern_file_it_passes_with_a_note(tmp_path, monkeypatch):
    monkeypatch.setenv("PRIVATE_PATTERNS_FILE", str(tmp_path / "none.txt"))
    passed, detail = release_check.check_private_names()
    assert passed and detail.startswith("note:") and "nothing checked" in detail


def test_a_private_name_fails_and_names_the_file_but_never_the_text(tmp_path, monkeypatch):
    p = tmp_path / "p.txt"
    p.write_text("GNU AFFERO GENERAL PUBLIC\n", encoding="utf-8")
    monkeypatch.setenv("PRIVATE_PATTERNS_FILE", str(p))
    passed, detail = release_check.check_private_names()
    assert not passed and "LICENSE:" in detail and "AFFERO" not in detail


def test_no_match_passes(tmp_path, monkeypatch):
    p = tmp_path / "p.txt"
    p.write_text("zz-no-file-" + "has-this-zz\n", encoding="utf-8")  # in two parts, or this file would match
    monkeypatch.setenv("PRIVATE_PATTERNS_FILE", str(p))
    passed, detail = release_check.check_private_names()
    assert passed and "is clean (1 patterns)" in detail


def test_a_text_missing_in_norwegian_or_ukrainian_stops_a_release(tmp_path, monkeypatch):
    i18n = tmp_path / "app" / "web" / "i18n"
    i18n.mkdir(parents=True)
    (i18n / "en.json").write_text('{"a": "A", "b": "B"}', encoding="utf-8")
    (i18n / "nb.json").write_text('{"a": "A"}', encoding="utf-8")
    (i18n / "uk.json").write_text('{"a": "A", "b": "Б"}', encoding="utf-8")
    monkeypatch.setattr(release_check, "ROOT", tmp_path)
    passed, detail = release_check.check_texts_in_every_language()
    assert not passed and detail == "missing in nb: 1 (b)"
    (i18n / "nb.json").write_text('{"a": "A", "b": "B"}', encoding="utf-8")
    assert release_check.check_texts_in_every_language() == (True, "all there")
