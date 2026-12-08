"""Three low findings from the final on-screen design check of 1.0.11 (2026-12-08)."""
from __future__ import annotations

import json
import re
from pathlib import Path

from tests.conftest import login
from tests.test_web_jobs import upload, web  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parents[1]


def test_file_sizes_and_nozzles_use_the_languages_decimal_sign(web):  # noqa: F811
    """2: "2,6 KB" and "0,4 mm" in Norwegian, "2.6 KB" and "0.4 mm" in English; values and units unchanged."""
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        upload(c, tmp)
        c.get("/lang/nb")
        nb = c.get("/files").text
        free = re.search(r'files-free">[^<]*<b>([^<]+)</b>', nb).group(1)  # the disk's free space, "579,4 GB"
        assert re.fullmatch(r"\d+,\d [KMGT]B", free) and "0,4 mm" in nb and "0.4 mm" not in nb
        c.get("/lang/en")
        en = c.get("/files").text
        free = re.search(r'files-free">[^<]*<b>([^<]+)</b>', en).group(1)
        assert re.fullmatch(r"\d+\.\d [KMGT]B", free) and "0.4 mm" in en
    js = (ROOT / "app/web/static/js/common.js").read_text(encoding="utf-8")
    assert "window.pfDec = function" in js
    assert 'window.pfDec((n / 1048576).toFixed(1))' in (ROOT / "app/web/static/js/wall.js").read_text(encoding="utf-8")
    assert (ROOT / "app/web/static/js/print.js").read_text(encoding="utf-8").count("window.pfDec(") == 2


def test_bulk_button_count_is_tight_and_no_types_follows_the_glossary():
    """1: "Godtatt (0)", not "( 0 )": the brackets and the number are one flex item. 3: "no connection"."""
    tpl = (ROOT / "app/web/templates/attention.html").read_text(encoding="utf-8")
    assert tpl.count("<span>(<span data-n>0</span>)</span>") == 2
    en = json.loads((ROOT / "app/web/i18n/en.json").read_text(encoding="utf-8"))
    nb = json.loads((ROOT / "app/web/i18n/nb.json").read_text(encoding="utf-8"))
    assert "no connection" in en["project.cov.no_types"] and "no contact" not in en["project.cov.no_types"]
    assert "ingen kontakt" in nb["project.cov.no_types"] and "uten kontakt" not in nb["project.cov.no_types"]
