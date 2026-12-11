"""Screen review 1.0.20: the H2C's names on the tile, the record page and the printed report (N1-N3)."""
from __future__ import annotations

from pathlib import Path

from app.domain.record_report import _feeder_name
from app.i18n import Translator

WEB = Path(__file__).resolve().parent.parent / "app" / "web"


def test_the_report_names_feeders_as_the_app_does():
    tr = Translator()

    def t(key, **p):
        return tr.t(key, "en", **p)
    assert _feeder_name("external:254", t) == "Left external spool"
    assert _feeder_name("external:255", t) == "Right external spool"
    assert _feeder_name("ams:1", t) == "AMS 1, slot 2"
    assert _feeder_name("ams:512", t) == "AMS HT 1"
    assert _feeder_name("external", t) == t("feeder.external")
    assert _feeder_name(None, t) == "" and _feeder_name("something", t) == "something"


def test_the_record_page_names_both_nozzles():
    html = (WEB / "templates" / "record.html").read_text(encoding="utf-8")
    assert "t('record.ch.nozzle1') if (two and k == 'nozzle')" in html
    assert "for k in ('nozzle', 'nozzle2', 'bed', 'chamber')" in html  # Nozzle 1 next to Nozzle 2
    js = (WEB / "static" / "js" / "records.js").read_text(encoding="utf-8")
    assert '["noz2", L("nozzle2")]' in js and 'series.push([8, "noz2", true], [7, "noz2", false])' in js


def test_the_tile_names_the_side_spool_in_use():
    js = (WEB / "static" / "js" / "wall.js").read_text(encoding="utf-8")
    assert 'var name = (one && one.label) || t("tile.spool.external");' in js
