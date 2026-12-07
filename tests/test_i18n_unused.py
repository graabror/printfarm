"""Every text in the language files is used by some code.

A text counts as used when one of these holds:

- its key stands in the source as it is;
- the source builds keys that start like it: ``t('cls.' ~ state)``, ``f"job.ev.control_{action}"``,
  ``'slice.err.' + code``;
- it is the ``_part`` twin of a used key (the stock page adds the ending for spare parts);
- it belongs to a family that is stored in the database (events and reasons). Rows written by an earlier
  version must still be readable, so those texts stay even when no code writes them any more.

Texts that fail all four are dead: remove them from en.json, nb.json and uk.json.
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
# A quote, a key that ends in the middle (a dot or an unfinished word), then what glues the rest on.
PREFIX = re.compile(r"""['"`]([a-z][a-z0-9_]*(?:\.[a-z0-9_]+)*[._])(?:['"`]\s*(?:~|\+|%)|\$?\{|['"`]\s*\))""")
PREFIX_BARE = re.compile(r"""['"`]([a-z][a-z0-9_]*(?:\.[a-z0-9_]+)*\.)['"`]""")
STEM = re.compile(r"""t\(\s*['"]([a-z][a-z0-9_.]+)['"]\s*~""")


def source() -> str:
    parts = []
    for d in SOURCE_DIRS:
        for p in sorted((ROOT / d).rglob("*")):
            if p.suffix in ENDINGS and "__pycache__" not in p.parts and I18N not in p.parents:
                parts.append(p.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(parts)


# Every dotted name in the source, found once: "job.ev.started" and also "job.ev" and "job" (a key may be
# followed by a dot and more). A search per key through all the source took 20 seconds.
NAME = re.compile(r"(?<![a-z0-9_.])[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)*")


def names_in(src: str) -> set:
    found = set()
    for token in set(NAME.findall(src)):
        parts = token.split(".")
        found.update(".".join(parts[:i]) for i in range(1, len(parts) + 1))
    return found


def unused_keys(keys=None, src=None) -> list:
    keys = list(json.loads((I18N / "en.json").read_text(encoding="utf-8"))) if keys is None else list(keys)
    src = source() if src is None else src
    names = names_in(src)
    prefixes = tuple(set(PREFIX.findall(src)) | set(PREFIX_BARE.findall(src)))
    stems = set(STEM.findall(src))  # t('stock.search' ~ sfx): the key itself and the key with an ending

    def used(k: str) -> bool:
        if k in names or k.startswith(STORED) or k.startswith(prefixes):
            return True
        return any(k.startswith(s) and k != s for s in stems)

    return sorted(k for k in keys if not used(k))


def test_no_text_is_dead():
    assert unused_keys() == []


def test_the_check_finds_a_dead_text_and_knows_the_ways_a_text_is_used():
    """The check itself: without this, a mistake in it would let every dead text through."""
    src = """t('page.title') L("btn.save") t('cls.' ~ state) f"job.ev.control_{action}" t('stock.search' ~ sfx)
             x = "nav.files.more" """
    keys = ["page.title", "btn.save", "cls.done", "job.ev.control_stop", "stock.search_part", "nav.files",
            "hold.reason", "page.titles", "age.title", "gone.text"]
    assert unused_keys(keys, src) == ["age.title", "gone.text", "page.titles"]
