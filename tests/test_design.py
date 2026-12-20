"""Design check: the interface follows the Apple line from docs/features/design-rules.md.

The tests read the style sheet, the templates, the scripts and the texts and fail when a change breaks the
rules: system font, no emoji as icons, two radii, colours only as tokens with a light and dark variant,
readable contrast (WCAG AA), 44 px touch area, tabular numbers, calm motion and shadow only on layers.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Tuple

import pytest

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "app" / "web"
CSS = (WEB / "static" / "css" / "app.css").read_text(encoding="utf-8")
TEMPLATES = sorted((WEB / "templates").glob("*.html"))
SCRIPTS = sorted((WEB / "static" / "js").glob("*.js"))
I18N = sorted((WEB / "i18n").glob("*.json"))


def _strip_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _rules(css: str) -> List[Tuple[str, str, str]]:
    """(media, selector, declarations) for each rule. One level of @media (or @supports, @container) is enough for this style sheet."""
    css = _strip_comments(css)
    out: List[Tuple[str, str, str]] = []
    i, media = 0, ""
    depth_media = None
    buf = ""
    while i < len(css):
        c = css[i]
        if c == "{":
            head = buf.strip()
            buf = ""
            if head.startswith(("@media", "@supports", "@container")):
                media, depth_media = head, True
            elif head.startswith("@keyframes"):
                end = _matching(css, i)
                i = end + 1
                continue
            else:
                end = css.index("}", i)
                out.append((media, head, css[i + 1:end]))
                i = end + 1
                continue
        elif c == "}":
            if depth_media:
                media, depth_media = "", None
            buf = ""
        else:
            buf += c
        i += 1
    return out


def _matching(s: str, start: int) -> int:
    depth = 0
    for j in range(start, len(s)):
        if s[j] == "{":
            depth += 1
        elif s[j] == "}":
            depth -= 1
            if depth == 0:
                return j
    raise ValueError("ubalansert css")


RULES = _rules(CSS)


def _decls(body: str) -> Dict[str, str]:
    d = {}
    for part in body.split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            d[k.strip()] = v.strip()
    return d


def _tokens(selector_pred, media_pred=lambda m: True) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for media, sel, body in RULES:
        if selector_pred(sel) and media_pred(media):
            out.update({k: v for k, v in _decls(body).items() if k.startswith("--")})
    return out


LIGHT = _tokens(lambda s: s == ":root", lambda m: m == "")
DARK_MEDIA = _tokens(lambda s: s == ':root:not([data-theme="light"])',
                     lambda m: "prefers-color-scheme: dark" in m and "prefers-contrast" not in m)
DARK_FORCED = _tokens(lambda s: s == ':root[data-theme="dark"]', lambda m: "prefers-contrast" not in m)
# Increased contrast (design review finding 5)
MORE_LIGHT = _tokens(lambda s: s == ":root", lambda m: "prefers-contrast" in m and "dark" not in m)
MORE_DARK = _tokens(lambda s: s == ':root:not([data-theme="light"])', lambda m: "prefers-contrast" in m and "dark" in m)


# --- typografi ----------------------------------------------------------------------------
def test_system_font_only():
    """Only the system font. No downloaded fonts (works without WAN and looks like the rest of the system)."""
    assert "system-ui" in LIGHT["--sans"] and "-apple-system" in LIGHT["--sans"]
    assert "@font-face" not in CSS and "@import" not in CSS
    for media, sel, body in RULES:
        for k, v in _decls(body).items():
            if k in ("font-family", "font"):
                # The family comes only from the tokens; no own font names in the rules.
                named = re.sub(r"var\(--(sans|mono)\)", "", v)
                assert not re.search(r"[\"',]|\b(serif|sans-serif|monospace|Arial|Helvetica)\b", named), (sel, v)


def test_monospace_only_for_technical_values():
    """Names and numbers are shown in the system font. Monospace is reserved for `code`/`.mono` (SHA-256,
    markers).
    """
    users = [sel for media, sel, body in RULES if "var(--mono)" in body and not sel.startswith("--")]
    assert users == ["code, .mono"], users


def test_no_all_caps_or_tracking():
    """No small caps. Tracking only as Apple's small optical adjustments (|x| ≤ 0.02em)."""
    for media, sel, body in RULES:
        d = _decls(body)
        assert d.get("text-transform") in (None, "none"), sel
        ls = d.get("letter-spacing")
        if ls:
            m = re.fullmatch(r"(-?[\d.]+)em", ls)
            assert m and abs(float(m.group(1))) <= 0.02, (sel, ls)


def test_tabular_numbers_in_data():
    """Times, percentages and temperatures do not jump when they change."""
    tab = [sel for media, sel, body in RULES if "tabular-nums" in body]
    joined = " ".join(tab)
    for needed in (".tile", ".table td", ".kv dd", ".count b", ".qcount b"):
        assert needed.split()[0] in joined, needed


# --- ikoner ----------------------------------------------------------------------------------
EMOJI = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF\U0001F000-\U0001F2FF⏩-⏺⌚⌛️]")


@pytest.mark.parametrize("path", TEMPLATES + SCRIPTS + I18N, ids=lambda p: p.name)
def test_no_emoji_as_icons(path):
    """Emoji look different on Mac, iPhone, Windows and TV. The icons are built-in SVG line icons."""
    text = path.read_text(encoding="utf-8")
    hits = sorted(set(EMOJI.findall(text)))
    assert not hits, f"{path.name}: {hits}"


def test_line_icons_share_stroke():
    """All line icons: the same stroke, follow the text colour and are hidden from screen readers."""
    svgs = []
    for p in TEMPLATES + SCRIPTS:
        svgs += re.findall(r"<svg\b[^>]*>", p.read_text(encoding="utf-8"))
    # The floor map's layer of walls, pathways and doors (feedback #38) is a drawing, not an icon: its lines
    # have their own widths and colours. It is still hidden from screen readers.
    assert all('aria-hidden="true"' in s for s in svgs if 'class="map-draw"' in s)
    svgs = [s for s in svgs if 'class="map-draw"' not in s]
    # The quality report's temperature graph (record_report.html) is a drawing with its own label, not an icon
    svgs = [s for s in svgs if 'class="report-graph"' not in s]
    assert svgs
    for s in svgs:
        assert 'stroke="currentColor"' in s and 'stroke-width="1.8"' in s, s
        assert 'aria-hidden="true"' in s, s


# --- form ------------------------------------------------------------------------------------
def test_two_radii():
    """12 px for surfaces and 8 px for controls (via tokens). Otherwise only circle, pill and thin strokes (≤ 3
    px).
    """
    assert LIGHT["--r-surface"] == "12px" and LIGHT["--r-ctrl"] == "8px"
    for media, sel, body in RULES:
        v = _decls(body).get("border-radius")
        if v is None:
            continue
        ok = (v in ("var(--r-surface)", "var(--r-ctrl)", "50%", "999px", "0")
              or (re.fullmatch(r"(\d)px", v) and int(v[:-2]) <= 3))
        assert ok, (sel, v)


def test_shadow_only_on_layers():
    """Shadow only on layers that lie over something else (panel, menu, message), not on cards and tiles."""
    layers = (".drawer", ".toast", ".menu", ".sheet", "dialog", ".selbar", ".combo-list",  # .selbar: handlingslinjen for valgte (steg 5b); .combo-list: the narrowing list over a form (1.0.16)
              ".bulk-bar.js",  # Settings › Printers on a phone: the fixed bar and its Actions menu over the list
              ":where(#racks) .tile")  # a tile on its rack plane, soft and light theme only (option C, operator 2026-12-10)
    for media, sel, body in RULES:
        v = _decls(body).get("box-shadow")
        if not v or v == "none" or "inset" in v or v.startswith("0 0 0 "):
            continue  # rings (focus, attention) are not shadows
        assert any(l in sel for l in layers), (sel, v)


# --- farge -----------------------------------------------------------------------------------
def test_colors_are_tokens():
    """Colours are defined only as tokens on :root. Rules use var(--…)."""
    for media, sel, body in RULES:
        if sel.startswith(":root"):
            continue
        for k, v in _decls(body).items():
            if k == "box-shadow":
                continue  # shadow colour for layers (see above)
            assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(", v), (sel, k, v)


def test_every_token_has_dark_variant():
    color_tokens = {k for k, v in LIGHT.items() if v.startswith("#")}
    assert color_tokens
    assert DARK_MEDIA == DARK_FORCED, "mørk modus via system og valgt mørk modus må være like"
    fixed = {"--thumb-bg", "--thumb-ink", "--scrim"}  # thumbnails always stand on a light surface
    missing = sorted(color_tokens - set(DARK_MEDIA) - fixed)
    assert not missing, missing


def _lum(hex_: str) -> float:
    h = hex_.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    rgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


# (text, background, minimum). The status text on the tiles is small, so it must hold 4.5:1.
PAIRS = [
    ("--ink", "--bg", 4.5), ("--ink", "--panel", 4.5), ("--muted", "--bg", 4.5), ("--muted", "--panel", 4.5),
    ("--accent", "--panel", 4.5), ("--accent-ink", "--accent", 4.5),
    ("--print", "--print-bg", 4.5), ("--error", "--error-bg", 4.5), ("--done", "--done-bg", 4.5),
    ("--pause", "--pause-bg", 4.5), ("--idle", "--idle-bg", 4.5), ("--attn", "--attn-bg", 4.5),
    ("--ink", "--print-bg", 4.5), ("--ink", "--error-bg", 4.5), ("--ink", "--attn-bg", 4.5),
    ("--panel", "--attn", 4.5),  # tallet i Tilsyn-merket
    ("--bg", "--ink", 4.5), ("--accent-on-ink", "--ink", 4.5),  # the confirmation (inverted surface) and "Undo"
    ("--pause", "--panel", 4.5),  # "Force start"
    ("--panel", "--error", 4.5),  # filled "Cancel print" in the dialog
    ("--off", "--off-bg", 3.0),  # the dot and the dashed edge of a disconnected tile: not text
    ("--muted", "--off-bg", 4.5),  # the state text on a disconnected tile
    ("--field-line", "--panel", 3.0),  # the edge of a form field
    # Straight on the page background (quality review of the surfaces, 2026-12-10): "Live", links and breadcrumbs,
    # a state word outside a tile, and the edges of the search field, the filters and the switches above the racks.
    ("--accent", "--bg", 4.5), ("--print", "--bg", 4.5), ("--pause", "--bg", 4.5), ("--error", "--bg", 4.5),
    ("--field-line", "--bg", 3.0),
    ("--lcd-ink", "--lcd-bg", 4.5),  # the hidden game's green screen, the same in both themes
]


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("bg", ["--print-bg", "--error-bg", "--done-bg", "--pause-bg", "--idle-bg", "--off-bg", "--panel", "--bg"])
def test_wall_muted_text_is_aaa(theme, bg):
    """Full screen is read at a distance: muted text holds 7:1 (AAA) on all tile colours (UI assessment item 12).
    """
    tokens = dict(LIGHT)
    if theme == "dark":
        tokens.update(DARK_MEDIA)
    assert contrast(tokens["--muted-wall"], tokens[bg]) >= 7.0
    assert any(sel == "body[data-fs]" and "var(--muted-wall)" in body for _, sel, body in RULES)


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("fg,bg,minimum", PAIRS, ids=[f"{a}/{b}" for a, b, _ in PAIRS])
def test_contrast_wcag_aa(theme, fg, bg, minimum):
    tokens = dict(LIGHT)
    if theme == "dark":
        tokens.update(DARK_MEDIA)
    ratio = contrast(tokens[fg], tokens[bg])
    assert ratio >= minimum, f"{theme}: {fg} {tokens[fg]} på {bg} {tokens[bg]} = {ratio:.2f}:1 < {minimum}"


# --- touch and motion ---------------------------------------------------------------------
def test_touch_targets_44pt():
    coarse = _tokens(lambda s: s == ":root", lambda m: "pointer: coarse" in m)
    assert coarse.get("--ctrl-h") == "44px"
    # Small controls that are not .btn get a 44 px height on touch screens (UI assessment item 11).
    coarse_rules = " ".join(sel + "{" + body for media, sel, body in RULES if "pointer: coarse" in media)
    for needed in (".seg a", ".qcount", ".btn.link", "label.check", ".pick-hit", ".pd-close"):
        assert needed in coarse_rules, needed
    assert re.search(r"\.pick-hit\s*\{[^}]*min-width:\s*44px", coarse_rules)
    btn = [_decls(b) for m, s, b in RULES if s.startswith(".btn, button.btn")]
    assert any(d.get("min-height") == "var(--ctrl-h)" for d in btn)


def test_motion_respects_reduced_motion():
    """Motion only in response to events, and never when the user has asked for reduced motion."""
    animated = [sel for media, sel, body in RULES if "prefers-reduced-motion" not in media
                and re.search(r"(^|;)\s*(animation|transition)\s*:", body) and "none" not in _decls(body).get("animation", "x")]
    calmed = " ".join(sel for media, sel, body in RULES if "prefers-reduced-motion: reduce" in media)
    for sel in animated:
        assert sel in calmed, f"{sel} mangler prefers-reduced-motion"
    for m in re.finditer(r"animation:[^;]*?\b(infinite)\b", _strip_comments(CSS)):
        pytest.fail("uendelig animasjon tar oppmerksomheten fra det som krever handling")


def test_i18n_files_are_valid_and_aligned():
    """Every key is in English; Ukrainian holds no key English lacks. A key only in English is shown in
    English until the translation round (the release check refuses a release while one is missing)."""
    keys = {p.name: set(json.loads(p.read_text(encoding="utf-8"))) for p in I18N}
    base = keys["en.json"]
    for name, ks in keys.items():
        assert ks <= base, (name, sorted(ks - base)[:10])


def test_clock_is_always_24_hours():
    """The operator wants the 24-hour clock everywhere, whatever the language in the browser."""
    for p in SCRIPTS:
        src = p.read_text(encoding="utf-8")
        assert "toLocaleString(" not in src, p.name
        for call in re.findall(r"toLocaleTimeString\([^;]*", src):
            assert 'hourCycle: "h23"' in call, (p.name, call)
        assert not re.search(r"hour12:\s*true", src), p.name


def test_help_texts_are_short():
    """Short, action-oriented help texts (UI assessment item 13): at most 140 characters in English.
    """
    for name in ("en.json",):
        d = json.loads((WEB / "i18n" / name).read_text(encoding="utf-8"))
        long = [k for k, v in d.items() if (k.endswith("help") or k.endswith("_help")) and len(v) > 140]
        assert not long, (name, long)


# --- designgjennomgang 2026-11-24 (apple-design), funn 1–10 ---------------------------------------
def test_done_is_not_the_action_color():
    """Finding 4: blue means action. "Finished" has its own colour in both themes."""
    assert LIGHT["--done"] != LIGHT["--accent"] and DARK_MEDIA["--done"] != DARK_MEDIA["--accent"]
    assert DARK_FORCED["--done"] == DARK_MEDIA["--done"]


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_more_contrast_makes_muted_text_aaa(theme):
    """Finding 5: with increased contrast muted text holds 7:1 against the surfaces."""
    tokens = dict(LIGHT)
    if theme == "dark":
        tokens.update(DARK_MEDIA)
        tokens.update(MORE_DARK)
    else:
        tokens.update(MORE_LIGHT)
    for bg in ("--bg", "--panel"):
        assert contrast(tokens["--muted"], tokens[bg]) >= 7.0, (theme, bg)


def test_type_scale_has_six_rem_steps():
    """Finding 6: all font sizes come from the scale (rem), are relative (em) or inherit.
        Exceptions: the placeholder glyph for images, axis text in SVG (user units that scale with the graph), and
        the rack's turn button and a label's × on the floor map, which undo the map's scale (--inv).
    """
    steps = {k: v for k, v in LIGHT.items() if k.startswith("--fs-") and k != "--fs-body"}
    assert sorted(float(v[:-3]) * 16 for v in steps.values()) == [11, 13, 15, 17, 22, 28]
    allowed_raw = {"2.4rem", "10px"}
    for media, sel, body in RULES:
        d = _decls(body)
        size = d.get("font-size")
        if size is None and "font" in d:
            size = next((w.split("/")[0] for w in d["font"].split() if w[0].isdigit() and not w.isdigit() or w.startswith("var(--fs")), None)
        if not size:
            continue
        ok = size.startswith("var(--fs-") or size.endswith("em") and not size.endswith("rem") or size == "inherit" \
            or size in allowed_raw \
            or (sel in (".floor .map-rot", ".floor .map-lbl button") and size == "calc(1em * var(--inv, 1))")  # on the scaled map: keeps its size on the screen
        assert ok, (sel, size)


def test_body_text_follows_browser_size():
    """Findings 6 and 7: the body text is in rem (16 px on phones), and fields on touch screens are at least 16
    px.
    """
    assert any(sel == "body" and "var(--fs-body)" in body for _, sel, body in RULES)
    phone = _tokens(lambda s: s == ":root", lambda m: "max-width: 700px" in m)
    assert phone.get("--fs-body") == "1rem"
    coarse = [body for media, sel, body in RULES if "pointer: coarse" in media and "select" in sel]
    assert coarse and all("var(--fs-m)" in b or "16px" in b for b in coarse)


def test_phone_has_bottom_tab_bar():
    """Finding 2: Status, Attention (with a number), Files and Jobs are visible at the bottom on phones, not
    behind "Menu".
    """
    phone = " ".join(sel + "{" + body for media, sel, body in RULES if "max-width: 700px" in media)
    assert ".nav{" in phone.replace(" ", "") and "position:fixed" in phone.replace(" ", "") and "bottom:0" in phone.replace(" ", "")
    assert "#topmenu > :not(.nav)" in phone


def test_panel_is_a_labelled_dialog_and_moves_focus():
    """Finding 3: the panel is a dialog with a heading, focus is moved in and back."""
    index = (WEB / "templates" / "index.html").read_text(encoding="utf-8")
    assert 'id="drawer"' in index and 'role="dialog"' in index and 'aria-labelledby="pdTitle"' in index
    wall = (WEB / "static" / "js" / "wall.js").read_text(encoding="utf-8")
    assert 'id="pdTitle" tabindex="-1"' in wall and "drawerReturn" in wall and "aria-modal" in wall


def test_full_screen_fits_every_tile_on_its_panel():
    """Operator 2026-11-26, and Full screen 2026-12-10: "Fit" shows every printer at once on its panel, the cards
    equally large. The racks flow side by side and wrap; the column count and size are worked out from the panel,
    then measured once (fullscreen.js)."""
    wall = (WEB / "static" / "js" / "wall.js").read_text(encoding="utf-8")
    fs = (WEB / "static" / "js" / "fullscreen.js").read_text(encoding="utf-8")
    css = (WEB / "static" / "css" / "app.css").read_text(encoding="utf-8")
    assert "fitPages" not in wall and "wall.fit_page" not in wall and "fitgrid" not in wall and "fitgrid" not in css
    assert "function packedHeight(bs, c, wEm, th)" in fs and "function bestFit(bs, w, h, th)" in fs
    assert "$blocks.scrollHeight <= h + 1 && $blocks.scrollWidth <= w + 1" in fs
    assert ".fs-grid { display: grid; grid-template-columns: repeat(var(--cols, 4), var(--fs-tw, 13em))" in css
    assert ".fs-blocks { flex: 1 1 auto; min-height: 0; display: flex; flex-wrap: wrap;" in css
    assert ".fs-tile { width: 13em; height: 8.8em;" in css  # all cards equally large; fullscreen.js counts on it
    assert "var TW = 13, TH = 8.8, G = 0.4" in fs
    assert "function warnMark" in wall and ".tile .warnmark" in css  # errors as "!" with the text in the tooltip
    assert "(warnMark(p) || (chip || size === \"S\" ? \"\" : '<i class=\"dot\" title=" in wall  # the "!" replaces the dot (on M the chip does; S has none): no wider than the name line


def _png_alpha_bounds(path):
    """The visible area (alpha > 20) in an RGBA PNG without interlacing. Pure Python, no image library."""
    import struct
    import zlib
    data = path.read_bytes()
    pos, idat, w = 8, b"", 0
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        chunk = data[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            w, h, depth, ctype = struct.unpack(">IIBB", chunk[:10])
            assert depth == 8 and ctype == 6, "forventer 8-bit RGBA"
        elif kind == b"IDAT":
            idat += chunk
        pos += 12 + n
    raw, bpp, stride = zlib.decompress(idat), 4, w * 4
    rows, prev, i = [], bytearray(stride), 0
    for _ in range(h):
        f, line = raw[i], bytearray(raw[i + 1:i + 1 + stride])
        i += 1 + stride
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b, c = prev[x], prev[x - bpp] if x >= bpp else 0
            if f == 1:
                line[x] = (line[x] + a) & 255
            elif f == 2:
                line[x] = (line[x] + b) & 255
            elif f == 3:
                line[x] = (line[x] + (a + b) // 2) & 255
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append(line)
        prev = line
    ys = [y for y, r in enumerate(rows) if any(r[x * 4 + 3] > 20 for x in range(w))]
    xs = [x for x in range(w) if any(r[x * 4 + 3] > 20 for r in rows)]
    return (max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)


def test_model_photos_have_the_same_visible_size():
    """Review 2026-11-25, finding 20: the images fill the box equally (largest side 212 of 224 px, ±5 %)."""
    for p in sorted((WEB / "static" / "img" / "printers").glob("*.png")):
        bw, bh = _png_alpha_bounds(p)
        assert abs(max(bw, bh) - 212) <= 11, (p.name, bw, bh)


def test_model_mark_size_and_place_per_card_size():
    """Findings 6, 21–24: one box for photo and line drawing; L/XL in the image box, muted without contact.
    1.0.14 (operator review): S, M and full screen show a short model label ("P2S") in place of the drawn
    icon, with the full model in its title; M then does not write the model a second time.
    """
    wall = (WEB / "static" / "js" / "wall.js").read_text(encoding="utf-8")
    # 1.0.15 (operator 2026-12-09): S and full screen keep the short label as muted text in the corner; M, L and XL
    # show the printer image there, 34 px
    assert '<span class="mlabel" title="\' + esc(p.model)' in wall and "p.model_short" in wall
    assert '(size === "S" ? modelLabel(p) : modelVisual(p, 34, "t-img"))' in wall
    assert "form-line" not in wall and "form-badge" not in wall
    # "Everything on one screen" (operator 2026-12-07): the equal height in px is not set there, or nothing fits
    css = " ".join(sel + "{" + body for _, sel, body in RULES).replace(" ", "")
    assert ".tile.mlabel{" in css and '.mbadge[data-px="34"]{width:34px;height:34px;' in css
    assert ".t-thumb.dim{opacity:0.45;" in css


def test_panel_job_picture_has_no_model_badge():
    """Operator 2026-12-20: the panel is about one printer, so its job picture has no model badge. The panel keeps
    the badge by the name, and the tiles keep theirs.
    """
    wall = (WEB / "static" / "js" / "wall.js").read_text(encoding="utf-8")
    status = wall[wall.index("var status = '<section class=\"pd-status\">'"):]
    status = status[:status.index("</section>")]
    assert '<img class="pd-thumb"' in status and "p.thumb && running" in status
    assert "modelVisual" not in status and "mbadge" not in status and "jb-model" not in wall
    assert 'modelVisual(p, 48, "pd-model")' in wall and 'modelVisual(p, 34, "t-img")' in wall


def test_review_2026_11_25_accessibility_and_coherence():
    """Findings 9, 25–32: the alarm line, form groups, messages, Attention, modal panel, the TV menu, #live and
    thumbnail links.
    """
    T = lambda n: (WEB / "templates" / n).read_text(encoding="utf-8")  # noqa: E731
    J = lambda n: (WEB / "static" / "js" / n).read_text(encoding="utf-8")  # noqa: E731
    index = T("index.html")
    assert 'id="live" data-state="connecting" role="status"' in index
    assert 'role="menu"' not in index and 'role="menuitem"' not in J("wall.js")
    assert 'class="file-thumb" tabindex="-1" aria-hidden="true"' in T("files.html")
    for n in ("attention.html", "operation.html", "_file_slice.html"):  # slicing moved from file.html (the file panel 2026-12-01)
        assert "model_mark(" in T(n), n
    common = J("common.js")
    assert 'opts.error ? "alert" : "status"' in common and 'el.matches(":hover")' in common
    assert "setBackgroundInert(modal)" in J("wall.js") and "location.reload(); return;" in J("attention.js")
    # The file panel is modal on a narrow screen too, and both panels make every level behind them inert.
    assert 'setModal(matchMedia("(max-width: 480px)").matches)' in J("files.js") and "setModal(false)" in J("files.js")
    for n in ("wall.js", "files.js"):
        assert "node = node.parentElement" in J(n), n
    # The map tells the states apart with a mark, not by colour alone (WCAG 1.4.1).
    marks = {sel for _, sel, body in RULES if sel.startswith(".map-p.c-") and "content:" in body}
    for cls in ("print", "pause", "error", "done", "off", "unknown", "maint", "access"):
        assert any(f".map-p.c-{cls}::after" in sel for sel in marks), cls
    assert any(sel == "fieldset" and "border: 0" in body for _, sel, body in RULES)


def test_model_mark_helper_matches_wall():
    from app.web.model_icons import model_mark
    assert "/printer-images/prusa-core-one.png" in model_mark("CORE One")  # the picture that comes with the app
    assert "<svg" in model_mark("MINI+")  # a model with no picture: the drawing
    assert 'data-px="24"' in model_mark("MK4S", px=24)
    wall = (WEB / "static" / "js" / "wall.js").read_text(encoding="utf-8")
    from app.web.model_icons import FORM_PATHS
    for d in FORM_PATHS.values():
        assert d in wall  # the same drawings as the wall


def test_wall_reloads_on_new_version():
    """Operator 2026-11-26: the wall reloads itself when the server runs a new version, but not in the middle of
    a
        dialog or an open panel.
    """
    wall = (WEB / "static" / "js" / "wall.js").read_text(encoding="utf-8")
    app_py = (WEB / "app.py").read_text(encoding="utf-8")
    assert '"build": APP_VERSION' in app_py and app_py.count('"build": APP_VERSION') >= 2  # snapshot and heartbeat
    assert "location.reload()" in wall and 'dialog[open]' in wall and "beat(sn.health, sn.build)" in wall


def test_the_texts_page_reloads_when_a_list_is_changed():
    """Choosing a language on Settings › Texts did nothing until "Filter" was pressed (reported 2026-12-07)."""
    root = Path(__file__).resolve().parents[1] / "app" / "web"
    assert "data-auto-submit" in (root / "templates" / "admin_translations.html").read_text(encoding="utf-8")
    assert 'hasAttribute("data-auto-submit")' in (root / "static" / "js" / "common.js").read_text(encoding="utf-8")


def test_the_button_that_completes_a_settings_form_is_the_highlighted_one():
    """Operator 2026-12-08: under Settings, a form's only button is highlighted (or red when it removes
    something), so every page shows the same way which button finishes the job."""
    import re
    from pathlib import Path
    lone = re.compile(r'<div class="actions"><button type="submit" class="btn">[^<]*</button></div>')
    folder = Path(__file__).resolve().parent.parent / "app" / "web" / "templates"
    bad = [f"{p.name}: {m.group(0)}" for p in sorted(folder.glob("*.html"))
           if '{% extends "settings_base.html" %}' in p.read_text(encoding="utf-8")
           for m in lone.finditer(p.read_text(encoding="utf-8"))]
    assert not bad, bad
    printers = (folder / "admin_printers.html").read_text(encoding="utf-8")
    head = printers.split('class="panel-head"', 1)[1].split("</div>", 2)[0]  # the page's own buttons: Add alone
    assert head.count('class="btn primary"') == 1 and "t('printers.add')" in head


def test_no_text_is_empty_in_any_language():
    """A text that is there but empty shows nothing on the page; the key check above does not see it."""
    for p in I18N:
        empty = [k for k, v in json.loads(p.read_text(encoding="utf-8")).items() if not str(v).strip()]
        assert not empty, (p.name, empty[:10])


def test_the_same_placeholders_in_every_language():
    """A {name} the English text has must be in every translation, or the value is lost on the page. A text not
    translated yet is left to the translation round before a release (operator 2026-12-08)."""
    texts = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in I18N}
    ph = lambda s: set(re.findall(r"\{(\w+)\}", str(s)))  # noqa: E731
    bad = [(name, k) for name, d in texts.items() for k, v in texts["en.json"].items() if k in d and ph(v) != ph(d[k])]
    assert not bad, bad[:10]


# Promises that only a browser can show: a script's behaviour or a rule in the style sheet that no request to the
# app can run. Each is a fixed fault from a review; the line here keeps it from coming back unnoticed.
BROWSER_ONLY = [
    ("static/js/wall.js", 'esc(row[0].unit_name || t("tile.spool.unit", { n: u + 1 }))',
     "the XL tile names an AMS HT's row \"AMS HT 1\", not \"AMS 129\""),
    ("static/js/snake.js", "e.stopPropagation();", "the hidden game keeps the keys to itself only while it is open"),
    ("static/js/common.js", "if (taps.length >= CLICKS) { taps = []; open(); }", "seven quick clicks on the version on About open the game; fewer do nothing"),
    ("static/js/common.js", "WINDOW_MS = 7000", "the seven clicks may take seven seconds"),
    ("static/js/common.js", 'el.closest("input, textarea, select, [contenteditable]:not([contenteditable=false])")', "the key code is not watched while typing in a field"),
    ("static/js/common.js", "return !!(window.pfStatus || document.getElementById(\"fs\") || document.fullscreenElement);", "the key code never opens the game on the status wall (a TV) or in full screen"),
    ("static/js/common.js", "if (at === CODE.length) { at = 0; e.preventDefault(); open(); }", "the arrow keys keep their own work; only the code's last key is taken"),
    ("static/js/snake.js", "board.setPointerCapture(e.pointerId)", "a swipe that ends outside the board still turns the snake (Kvalitet L2)"),
    ("static/js/snake.js", "calm && calm.matches ? START_SPEED", "less motion asked for: the snake keeps its start speed (Kvalitet L1)"),
    ("static/css/app.css", "@media (prefers-reduced-motion: reduce) { .snake-hint-calm { display: block; } }",
     "the start screen says why the speed stays the same (Kvalitet L1)"),
    ("static/css/app.css", "label.btn:has(input:focus-visible)", "a focus ring on a label that works as a button"),
    ("static/js/wall.js", "aria-label=\"' + esc(text + \": \" + p.name)", "card buttons name their printer"),
    ("static/css/app.css", "(hover: none) and (pointer: coarse) { .drop-hint { display: none; } }",
     "no drag text on a touch screen"),
    ("static/js/common.js", "dialog[data-page-drop]", "a file dropped anywhere on the archive opens the upload"),
    ("static/js/common.js", 'document.body.classList.add("pf-file-drag")', "\"drop the file\" over the archive while a file is dragged"),
    ("static/js/common.js", 'window.addEventListener("pointermove", function () { if (dragDepth) dragOff(); });',
     "the drag overlay never stays up after a drag that left the window"),
    ("static/css/app.css", "input[type=checkbox], input[type=radio] { width: 24px; height: 24px; }",
     "boxes large enough to hit"),
    ("static/js/wall.js", 'new URLSearchParams(location.search).get("printer")', "/?printer= opens its panel"),
    ("static/js/common.js", "window.pfDec = function", "sizes and nozzles in the language's decimal sign"),
    ("static/js/wall.js", "window.pfDec((n / 1048576).toFixed(1))", "file sizes on the wall"),
    ("static/js/print.js", "window.pfDec(", "sizes in the print dialog"),
    ("static/js/common.js", "(?:file|part)-\\d+", "Save and Approve come back to the same row"),
    ("static/js/common.js", "el.focus({ preventScroll: true })", "the focus follows to that row"),
    ("static/css/app.css", ".proj-appr-wrap { container-type: inline-size; }", "the approval table fits its panel"),
    ("static/css/app.css", ".proj-appr td[data-label]::before", "the card rows keep their labels on a phone"),
    ("static/js/common.js", "if (mine.parentNode) mine.remove();", "Undo goes when its time is up"),
    ("static/js/projects.js", 'ae.matches("input, button, select, a, textarea")',
     "the live lists keep updating after a clear moves the focus"),
    ("static/js/common.js", 'nav.querySelector(\'a[aria-current="page"]\')', "the phone tab bar shows the page you are on"),
    ("static/js/project_picker.js", "window.pfDec(p.file_why)", "printer types in the picker in the language's decimal sign"),
    ("static/js/common.js", "Math.abs(here - server) > 5 * 60 * 1000", "a clock that differs from the device's is said, with the fix"),
    ("static/css/app.css", ".settings-nav { max-height: calc(100vh - 24px); overflow-y: auto;",
     "the Settings menu scrolls by itself on the wide layout"),
    ("static/js/common.js", 'sessionStorage.setItem(KEY, String(nav.scrollTop))', "the Settings menu keeps its place"),
    ("static/js/common.js", 'nav.style.maxHeight = Math.max(window.innerHeight - top - GAP, 120) + "px";',
     "the Settings menu ends where the window ends, so its last page can be reached (feedback #37)"),
    ("static/js/common.js", "new ResizeObserver(refit).observe(document.body);",
     "the Settings menu fits again when something above it changes height"),
    ("static/js/common.js", "nav.scrollTop += (box.top - navBox.top)", "the current Settings page is in view"),
    ("static/js/racks.js", 'var f = d.querySelector(".pop-body input:not([type=hidden])', "a rack dialog puts the focus in it"),
    ("static/js/racks.js", "if (!d.open || pressed !== d) return;", "only a dialog a person opened takes the focus"),
    ("static/js/quality.js", "CSS.escape(t.getAttribute(\"data-fil-pick\"))", "any material name finds its line"),
    ("static/js/racks.js", "if (d) { e.preventDefault(); closePop(d, true); }", "Escape closes a rack dialog, focus back"),
    ("static/css/app.css", ".unplaced-tray { position: sticky;", "the printers not in a rack stay in view beside the racks"),
    ("static/js/wall.js", "return rack && rack.cols ? Math.min(rack.cols, n, fit) : fit;",
     "a rack's own column count follows a narrow screen (a phone check on 2026-12-10: four cut cards in a row)"),
    ("static/js/wall.js", "if (sh) sh = wrapShape(sh, fitCols(g.rack, sh.cols, share));",
     "a level wider than the screen wraps, the cards keeping one width and height"),
    ("static/js/wall.js", "return rowOf(rack) && !narrow() ? Math.max(Math.min(2, n), Math.min(n, fit)) : Math.max(1, fit);",
     "on a phone a rack in a row follows the width too, not two narrow columns (Kvalitet N1 on F2)"),
    # Feedback 2026-12-11 (operator): the bottom line of an M tile with a camera squeezed "0.6 · PETG" to "0.6 · F".
    # scripts/tile_fit.js measures every size on screen (docs/release-checklist.md).
    ("static/js/wall.js", "(kit ? '<span class=\"t-kit\">' + kit + \"</span>\" : \"\")",
     "nozzle and material stand under the name and state on every size, never on the bottom line"),
    ("static/js/wall.js", 'var foot = wifiMark(p) + (err ? "" : footWarn(p));',
     "the bottom line has the Wi-Fi symbol and a warning mark with no text of its own, beside the buttons"),
    ("static/css/app.css", "padding: 0 8px 8px 11px; pointer-events: none; }",
     "the Wi-Fi symbol 7 px from the stripe and the bottom, as the buttons are from the right and the bottom"),
    ("static/css/app.css", 'content: ""; position: absolute; inset: -6px; }',
     "the soft 32 px tile buttons have a 44 px hit area on touch"),
    ("static/css/app.css", ".tile .name .model:has(.st-chip) { margin-left: -0.5em; }",
     "the state chip's word starts under the name"),
    ("static/css/app.css", "margin-left: calc(7px - 0.95em / 0.75); }",
     "the mark before a warning's text has its middle above the Wi-Fi symbol's"),
    ("static/js/wall.js", "jobRow + extra + sp + metaLine(p) + '</div><div class=\"t-col\">'",
     "XL's muted line stands under the spools and may wrap, not cut in the footer"),
    ("static/js/wall.js", 'esc(t("detail.hours") + ": " + by.hours.text)',
     "the running hours on L and XL say what they are"),
    ("static/js/wall.js", '<ul class="pd-warn">', "the panel names a warning in full while the printer goes on"),
    ("static/js/wall.js", 'return e.code ? e.text + " (" + errCode(e.code) + ")" : e.text;',
     "the app's own model warning has no code, and none is shown after it"),
    ("static/js/wall.js", '!p.errors.some(function (e) { return e.code; })) return "";',
     "a paused printer with only the model warning is not shown as paused by an error"),
    ("static/js/wall.js", '.filter(function (e) { return e.code; }).map(function (e) { return e.text || e.code; })',
     "resuming a paused printer names only the printer's own causes, not the model warning"),
    ("static/css/app.css", ".form .model-warn .warn-note { margin: 0; }",
     "the model warning on the edit page reads as a warning, not as grey help text"),
    ("static/js/printer_form.js", 'sel.value = use.getAttribute("data-model");',
     "Use P2S picks the model the printer names in the list; Save stores it"),
    ("static/js/theme.js", 'sessionStorage.removeItem("pf-palette-try");',
     "colours tried on the wall last for that page only: reloading or leaving it puts back the device's own"),
    ("static/js/theme.js", 'else if (!t) apply(window.pfPalette.farm());',
     "a screen that never chose a theme (a TV) gets the farm's colours; one that chose keeps its choice"),
    ("static/js/common.js", 'cancelBtn.addEventListener("click", function () { window.location.reload(); });',
     "Cancel on the try line puts back the colours the device had"),
    ("static/js/palette.js", 'if (mine === seq) { show(p, sent); busy(false); }',
     "only the newest answer is shown while a colour is dragged in the picker"),
    ("static/js/palette.js", 'keep(last, lastChoice);',
     "Use on this device stores the palette with the choice it was derived from, never a newer choice"),
    ("static/js/palette.js", 'function later() { busy(true);',
     "Use on this device and Try wait while a new palette is being derived (screen review 1.0.20, L1)"),
    ("static/js/palette.js", 'if (b.getAttribute("data-theme-choice") === "custom") open();',
     "Custom opens the pickers without saving anything; Use on this device saves"),
]


def test_promises_that_only_a_browser_can_show():
    gone = [f"{rel}: {why}" for rel, snippet, why in BROWSER_ONLY if snippet not in (WEB / rel).read_text(encoding="utf-8")]
    assert not gone, gone


# A decimal a person reads goes through dec(), so Ukrainian shows "0,4 mm" and "1,2 kg" (final review
# of 1.0.12, L2). A format that can give a decimal ('%g', '%.1f', round(1)) inside {{ … }} must have dec( before it
# in the same expression. The exceptions are places where a point is right, each with its reason.
DECIMAL = re.compile(r"""'%[-+ 0-9]*(?:\.[1-9])?g[^']*'|'%[-+ 0-9]*\.[1-9]f[^']*'|\bround\([1-9]""")
DECIMAL_ALLOWED = [
    ("_project_overview.html", 'data-w="{{', "a bar width read by the script"),
    ("stats.html", 'data-h="{{', "a bar height read by the script (B5)"),
]


def test_every_decimal_in_a_template_goes_through_dec():
    bad = []
    for path in TEMPLATES:
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for m in re.finditer(r"\{\{(.*?)\}\}", line):
                expr = m.group(1)
                for d in DECIMAL.finditer(expr):
                    if "dec(" in expr[:d.start()]:
                        continue
                    before = line[max(0, m.start() - 40):m.start()]
                    if any(path.name == name and snippet in before + "{{" for name, snippet, _ in DECIMAL_ALLOWED):
                        continue
                    bad.append(f"{path.name}:{i}: {expr.strip()[:80]}")
    assert not bad, bad


def test_dec_changes_only_a_point_between_digits():
    from app.web.app import _DEC_POINT
    assert _DEC_POINT.sub(",", "Bambu Lab P1S 0.4 mm") == "Bambu Lab P1S 0,4 mm"
    assert _DEC_POINT.sub(",", "Prusa CORE One L 0.6 mm. Done.") == "Prusa CORE One L 0,6 mm. Done."
    common = (WEB / "static/js/common.js").read_text(encoding="utf-8")
    assert 's.replace(/(\\d)\\.(\\d)/g, "$1,$2")' in common


def test_the_opened_copy_form_is_no_wider_than_the_page():
    """Copy project on a phone (2026-12-16): the opened form took two columns, 412 px, on a page of 375 px."""
    assert "max-width: 100%" in re.search(r"^\.proj-copy \{([^}]*)\}", CSS, re.M).group(1)


def test_the_phone_tab_bar_scrolls_instead_of_cutting_pages_off():
    """On a phone with Projects, Stock and Statistics on, seven pages are wider than 375 px: the bar scrolls sideways,
    no page shrinks below its text, and a shadow at the edge shows there is more (on-screen check of 1.0.12, M3)."""
    phone = [(sel, _decls(body)) for media, sel, body in RULES if "max-width: 700px" in media]
    nav = [d for sel, d in phone if sel.strip() == ".nav"]
    links = [d for sel, d in phone if sel.strip() == ".nav a"]
    assert nav and nav[0].get("overflow-x") == "auto" and "local" in nav[0].get("background", "")
    assert links and links[0].get("flex") == "1 0 auto"


def test_a_hidden_heading_in_a_table_does_not_widen_the_page():
    """Trash on a phone (2026-12-16): .visually-hidden is position: absolute, so the hidden heading of the last column
    was placed by the page, outside the box the table scrolls in, and the whole page scrolled sideways."""
    assert "position: absolute" in re.search(r"^\.visually-hidden \{([^}]*)\}", CSS, re.M).group(1)
    wrap = re.search(r"^\.table-wrap \{([^}]*)\}", CSS, re.M).group(1)
    assert "overflow-x: auto" in wrap and "position: relative" in wrap


def test_no_table_is_hidden_by_itself():
    """Statistics on a phone (2026-12-16): .visually-hidden sets a width of 1 px, but a table is never narrower than its
    text, so the hidden table widened the page. Hide a box around it."""
    for p in sorted((WEB / "templates").glob("*.html")):
        assert not re.search(r"<table[^>]*visually-hidden", p.read_text(encoding="utf-8")), p.name


def test_a_lone_folded_heading_wraps_beside_its_arrow():
    """On a phone a long heading alone in the summary takes the room beside the ▾ instead of a line of its own.
    A summary with more than the heading (Remote sign-ins and its sums) wraps as before."""
    rules = [_decls(body) for media, sel, body in _rules(CSS)
             if sel.strip() == ".signins > summary.signins-head > h3:only-child"]
    assert rules and rules[0]["flex"] == "1 1 0" and rules[0]["min-width"] == "0"
