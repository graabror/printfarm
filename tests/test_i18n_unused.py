"""Every text in the language files is used by some code.

A text counts as used when one of these holds:

- its whole key stands in the source as it is;
- it starts with a prefix the code builds keys from, listed by hand in ``DYNAMIC``: ``t('cls.' ~ state)``,
  ``'slice.err.' + code``; ``t('stock.search' ~ sfx)`` covers the key and the key with an ending;
- it is the ``_part`` twin of a used key (the stock page adds the ending for spare parts);
- it belongs to a family that is stored in the database (events and reasons). Rows written by an earlier
  version must still be readable, so those texts stay even when no code writes them any more.

Texts that fail all four are dead: remove them from en.json and uk.json.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
I18N = ROOT / "app" / "web" / "i18n"
SOURCE_DIRS = ("app", "slicer", "scripts", "packaging")
ENDINGS = (".py", ".html", ".js", ".sh")
# Stored in the database as keys (job events, the log, hold reasons, notifications waiting to be sent).
STORED = ("job.ev.", "log.ev.", "queue.st.", "hold.", "job.note.", "job.err.", "job.block.", "sched.wait.",
          "conn.detail.", "notify.ev.", "notify.title.", "stock.reason.", "send.warn.")
# Keys the code builds from a prefix and a value: ``t('backup.kind.' ~ d.kind)``, ``f"stage.{slug}"``,
# ``"bulk.done." + action``. Each is listed by hand, after checking that the code builds it; a prefix found in the
# source by itself let dead texts through (``fs.d.up`` counted as used because of ``fs.d.up_board``).
DYNAMIC = (
    "activity.", "attn.conn_", "backup.kind.", "backup.short.", "bulk.done.", "cls.", "color.", "conn.",
    "control.action.", "control.not_confirmed.", "control.sent.", "detail.wifi_", "features.", "feedback.kind.",
    "feedback.result.", "feedback.status.", "firmware.st.", "firstrun.q.", "flash.control_",
    "flash.stock_batch_undone.", "flash.tuning_", "fresh.", "fs.box.", "fs.group.", "fs.o.", "fs.og.", "fs.state.",
    "gstart.", "history.kind.", "hms.fam.", "history.kind_help.", "job.outcome.", "job.state.", "jobs.oc.", "jobs.tab.",
    "log.level.", "log.source.", "mine.receipt.", "notify.fmt.", "pimport.col.", "pimport.colinfo.",
    "pal.c.", "pal.preset.", "pal.vision.", "plabels.band.", "plabels.c.", "plabels.f.", "plabels.page.", "plabels.side.",
    "plabels.text.", "pimport.rule.", "pimport.st.", "power.kind.", "print.", "printer.test.", "project.act.", "project.appr.origin.",
    "project.cleared.", "project.cov.st.", "project.files.st.", "project.order.", "project.plates.f.",
    "project.prio.", "project.prn.st.", "project.scope.", "project.state.", "project.tab.", "quality.",
    "racks.colour.", "record.ch.", "record.defect.", "record.ev.", "record.outcome.", "record.part.", "record.proof.",
    "record.qual.", "record.st.", "record.verdict.", "record.verdict_help.", "record.warn.", "record.zip.", "remote.si.period.", "role.", "side.", "slice.err.", "slice.fix.", "slice.profile.",
    "slice.state.", "slicer.orca.", "slicer.up.cmp.", "slicer.up.state.", "slot.", "stage.", "state.", "stats.before.", "stats.chart.unit.", "stats.compared.", "stats.cut.", "stats.errcat.", "stats.period.",
    "stats.period_hint.", "stock.batch.", "stock.batch_undo_confirm.", "stock.c.", "stock.cat.",
    "stock.import_tab.", "stock.kind.", "stock.unit.", "tile.fan.", "tile.last.", "tuning.speed.",
    "update.feed.ch.", "update.kind.", "update.state.", "users.login_mode.", "vendor.", "wall.sel_why.",
)
# t('stock.search' ~ sfx): the key itself and the key with an ending. Only a whole key; a stem that ends in a dot
# or "_" is a prefix and belongs in DYNAMIC.
STEM = re.compile(r"""t\(\s*['"]([a-z][a-z0-9_.]*[a-z0-9])['"]\s*~""")


def source() -> str:
    parts = []
    for d in SOURCE_DIRS:
        for p in sorted((ROOT / d).rglob("*")):
            if p.suffix in ENDINGS and "__pycache__" not in p.parts and I18N not in p.parents:
                parts.append(p.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(parts)


# Every dotted name in the source, found once (a search per key through all the source took 20 seconds). A key
# counts only when it stands there whole: "fs.d.up_board" does not make "fs.d.up" used.
NAME = re.compile(r"(?<![a-z0-9_.])[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)*")


def names_in(src: str) -> set:
    return set(NAME.findall(src))


def unused_keys(keys=None, src=None) -> list:
    keys = list(json.loads((I18N / "en.json").read_text(encoding="utf-8"))) if keys is None else list(keys)
    src = source() if src is None else src
    names = names_in(src)
    stems = set(STEM.findall(src))

    def used(k: str) -> bool:
        if k in names or k.startswith(STORED) or k.startswith(DYNAMIC):
            return True
        if k.endswith("_part") and k[:-len("_part")] in names:  # the stock page adds the ending for spare parts
            return True
        return any(k.startswith(s) and k != s for s in stems)

    return sorted(k for k in keys if not used(k))


def test_no_text_is_dead():
    assert unused_keys() == []


def test_the_check_finds_a_dead_text_and_knows_the_ways_a_text_is_used():
    """The check itself: without this, a mistake in it would let every dead text through."""
    src = """t('page.title') L("btn.save") t('cls.' ~ state) f"job.ev.control_{action}" t('stock.search' ~ sfx)
             x = "nav.files.more" y = "fs.d.up_board" z = "flash.stock_in" t('mystery.' ~ k) """
    keys = ["page.title", "btn.save", "cls.done", "job.ev.control_stop", "stock.search_part", "nav.files",
            "hold.reason", "page.titles", "age.title", "gone.text", "fs.d.up", "fs.d.up_board", "flash.stock_in_part",
            "mystery.key"]
    # nav.files: only "nav.files.more" is there; fs.d.up: only "fs.d.up_board"; mystery.: not a listed prefix
    assert unused_keys(keys, src) == ["age.title", "fs.d.up", "gone.text", "mystery.key", "nav.files", "page.titles"]


def test_every_listed_prefix_is_built_somewhere():
    """A prefix in DYNAMIC that no code builds any more would keep its dead texts alive."""
    src = source()
    gone = [p for p in DYNAMIC if not re.search(r"""['"`]""" + re.escape(p) + r"""(?:['"`]\s*[+~%)]|\{|\$\{)""", src)]
    assert gone == []
