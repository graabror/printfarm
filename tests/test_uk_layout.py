"""Two layout faults seen in Ukrainian (longer texts than English), fixed 2026-12-21.

1. The XL tile at 360 px: "Продовжити"/"Пауза" and "Скасувати друк…" beside the camera left 33 px of a 46 px bottom
   line (tileFit "footer"). On a narrow XL tile Cancel print … now takes a row of its own.
2. Stock at 1024 px: the table was wider than its box, so Edit was out of sight. The name may wrap, long words are
   hyphenated, a part number may break.

What only a browser can measure is in scripts/tile_fit.js (docs/release-checklist.md); these tests keep the rules."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = (ROOT / "app/web/static/css/app.css").read_text(encoding="utf-8")
STOCK = (ROOT / "app/web/templates/stock.html").read_text(encoding="utf-8")


def _block(start: str) -> str:
    """The text of the @container block that begins with ``start``, up to its closing brace."""
    i = CSS.index(start)
    depth, j = 0, CSS.index("{", i)
    for k in range(j, len(CSS)):
        depth += {"{": 1, "}": -1}.get(CSS[k], 0)
        if depth == 0:
            return CSS[j:k]
    raise AssertionError("unclosed block")


def test_a_narrow_xl_tile_gives_cancel_print_a_row_of_its_own():
    b = _block("@container (min-width: 221px) and (max-width: 400px)")
    assert ".t-foot { flex-shrink: 0; }" in b  # the bottom line keeps its Wi-Fi symbol and warning
    assert re.search(r"\.t-acts \{[^}]*flex: 0 1 auto;[^}]*flex-wrap: wrap;", b)
    assert re.search(r"\.t-acts::after \{[^}]*flex: 0 0 100%;", b)  # the break between Pause/Resume and Cancel
    assert re.search(r"\.card-stop \{[^}]*order: 2;", b)
    # Room for the second row (32 px and the 12 px between the hit areas)
    assert "padding-bottom: calc(16px + 32px + 12px + 32px)" in b
    # Only on XL, and only where there is a Cancel button
    assert all('body[data-size="XL"]' in line for line in b.splitlines()[1:] if line.strip().startswith("body"))


def test_the_stock_table_lets_names_wrap_and_keeps_edit_whole():
    assert ".stock-color { white-space: nowrap; }" not in CSS
    assert ".stock-color { white-space: normal;" in CSS
    assert re.search(r"\.stock-table th, \.stock-table \.stock-color \{ -webkit-hyphens: auto; hyphens: auto; "
                     r"hyphenate-limit-chars: 10 4 4; \}", CSS)
    assert ".stock-table td.mono { overflow-wrap: anywhere; }" in CSS
    assert ".stock-table .stock-edit-cell, .stock-table .chip { white-space: nowrap; }" in CSS
    # A table that is still too wide scrolls in its own box, never the page
    assert ".table-wrap { overflow-x: auto;" in CSS
    assert STOCK.count('<div class="table-wrap">') == 2


def test_the_swatch_stays_beside_the_colour_name():
    assert '<td class="stock-color"><span class="stock-sw-name">{{ swatch(r.color_hex, true) }}<a ' in STOCK
    assert ".stock-sw-name { display: inline-flex;" in CSS


def test_every_hyphens_auto_has_the_webkit_prefix_for_safari():
    rules = re.findall(r"\{[^{}]*\}", CSS)
    bare = [r for r in rules if re.search(r"(?<!-webkit-)\bhyphens:\s*auto", r) and "-webkit-hyphens: auto" not in r]
    assert not bare, bare


def test_the_empty_chip_may_go_above_the_count():
    """Kvalitet 2, L1: "Порожньо" and − 0 + on one line made Quantity 221 px at 1024 px. The cell may break between
    them; − 0 + stays one line."""
    assert ".stock-table td.num { white-space: normal; }" in CSS
    assert ".qty { display: inline-flex;" in CSS
    # More specific than the table's own .table .num { … white-space: nowrap; }
    assert ".table .num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }" in CSS


def test_at_table_width_the_chip_always_has_its_own_line():
    """Kvalitet 2, N1: "Empty" went above − 0 + and "Low" stayed beside it, so a column's rows alternated. At table
    width the chip always stands above the count; a phone's card (the 760 px block) keeps it beside."""
    assert "@media (min-width: 761px) { .stock-table td.num .chip { display: table; margin: 0 0 4px auto; } }" in CSS
    assert "@media (max-width: 760px) {\n  .stock-layout" in CSS  # the phone block the 761 px edge follows
    # The read-only count ("5 metres") never breaks between the number and the unit
    assert ".stock-table td.num > b.tnum { white-space: nowrap; }" in CSS
    assert '<b class="tnum">{{ m(qty_text(r.qty, r.unit))' in STOCK
