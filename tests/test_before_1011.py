"""Small fixes before 1.0.11 from the translation review (2026-12-08)."""
from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
I18N = {lang: json.loads((ROOT / "app/web/i18n" / f"{lang}.json").read_text(encoding="utf-8"))
        for lang in ("en", "nb", "uk")}


def _src(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_decimals_follow_the_language():
    """1: kg on Stock and MB/GB on Firmware use the language's decimal sign."""
    assert '"dec": lambda v: str(v) if lang == "en" else str(v).replace(".", ",")' in _src("app/web/app.py")
    assert _src("app/web/templates/stock.html").count("dec(") == 2
    assert _src("app/web/templates/admin_firmware.html").count("dec(") == 2


def test_upload_help_is_plain():
    """3: no "draw no power"; it says a transfer heats nothing, so Heating does not count it."""
    assert "draw no power" not in I18N["en"]["rules.upload_help"]
    assert "Heating" in I18N["en"]["rules.upload_help"] and "Oppvarming" in I18N["nb"]["rules.upload_help"]
