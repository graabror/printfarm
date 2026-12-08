"""Six low findings from the on-screen check of the design fixes (2026-12-08)."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
I18N = {lang: json.loads((ROOT / "app/web/i18n" / f"{lang}.json").read_text(encoding="utf-8"))
        for lang in ("en", "nb", "uk")}


def _tpl(name):
    return (ROOT / "app/web/templates" / name).read_text(encoding="utf-8")


def test_import_says_rows_and_has_singulars():
    """1 skipped rows are said as rows, 2 Norwegian singulars for one printer."""
    tpl = _tpl("admin_printers_import.html")
    assert "'pimport.skipped_one' if skipped | length == 1" in tpl and "'pimport.save_one' if k == 1" in tpl
    assert I18N["nb"]["pimport.skipped_one"].startswith("Rad {rows}")
    assert I18N["nb"]["pimport.save_one"] == "Lagre 1 skriver"
    assert not I18N["nb"]["pimport.summary"].startswith("{new} nye")
    for lang in I18N:
        for k in ("pimport.skipped_one", "pimport.save_one", "pimport.save_skip_one"):
            assert I18N[lang][k], (lang, k)


def test_attention_counts_printers_and_links_every_project_line():
    """3 the heading says it counts printers, 4 a printer line links to that printer's panel."""
    assert "t('attention.total_printers', n=total)" in _tpl("attention.html")
    src = (ROOT / "app/domain/projects.py").read_text(encoding="utf-8")
    assert '"/?printer=" + quote(pid, safe="")' in src
    wall = (ROOT / "app/web/static/js/wall.js").read_text(encoding="utf-8")
    assert 'new URLSearchParams(location.search).get("printer")' in wall


def test_archive_says_drop_anywhere_and_phone_cards_leave_out_empty_rows():
    """5 the archive tells that a file can be dropped anywhere (not on a touch screen), 6 empty card rows."""
    assert 'class="note drop-hint">{{ t(\'files.drop_anywhere\') }}' in _tpl("files.html")
    assert ".proj-appr td.empty { display: none; }" in (ROOT / "app/web/static/css/app.css").read_text(encoding="utf-8")
    assert "{% if st.supports is none %} empty{% endif %}" in _tpl("project.html")
