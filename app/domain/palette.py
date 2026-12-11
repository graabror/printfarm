"""Own colours ("Custom" theme, operator 2026-12-11): every colour token of the app derived from a few chosen ones,
so text, state labels and edges stay readable whatever is chosen.

The person chooses four colours (background, surroundings, tile surface and accent) and, under Advanced, the rack
plane, edges, muted text and the five state colours. Everything else is worked out here. Colours are moved in
OKLCH: only the lightness changes, so a chosen green stays green, until it has the contrast it needs:

- text, state labels and the accent 4.5:1 (WCAG 2 AA) against every surface they stand on, and on a dark base also
  APCA Lc 60, because WCAG 2 overstates the contrast of dark colours;
- edges of fields 3:1; muted text on a TV (``--muted-wall``) 7:1.

What was moved is returned as ``notes``, so the menu can say so. State colours that are hard to tell apart, also as
people with a colour vision deficiency see them (simulated protan, deutan and tritan), are returned as
``warnings``: the choice is still saved (operator 2026-12-11), and the tiles say the state in words as well.
"""
from __future__ import annotations

import math
import re
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

BASIC = ("bg", "panel", "tile", "accent")
ADVANCED = ("rack", "line", "muted")
STATES = ("print", "pause", "error", "done", "idle")
CHOICES = BASIC + ADVANCED + STATES

# The app's own state colours (app.css), the start for a palette that does not choose its own.
LIGHT_STATES = {"print": "#176e3c", "pause": "#8c5800", "error": "#b42a22", "done": "#6b3fc4", "idle": "#4b5563"}
DARK_STATES = {"print": "#4cc27c", "pause": "#f2bd55", "error": "#ff8f86", "done": "#b49cff", "idle": "#b3bcc8"}
INK = {"light": "#14181d", "dark": "#e7eaee"}

CHIP = 0.144  # 1 - 0.93 * 0.92: how much state colour the state chip's box holds at most
TEXT_MIN = 4.5
EDGE_MIN = 3.0
TV_MIN = 7.0
APCA_MIN = 60.0
# When two state colours count as too alike (OKLab distance): below STATE_GAP in normal vision or CVD_GAP in a
# simulated colour vision deficiency, and clearly closer (under 80 %) than the app's own state colours on the same
# tile. The app's own pause and error are already hard to tell apart for deuteranopes (the tiles say the state in
# words), so a choice is not warned about for being as good as the standard.
STATE_GAP = 0.08
CVD_GAP = 0.04

# Ready palettes for the menu (key: the text key's ending). "slate" and "night" are the app's own light and dark.
PRESETS: Dict[str, Dict[str, str]] = {
    "slate": {"bg": "#dfe4ea", "panel": "#ffffff", "tile": "#ffffff", "accent": "#225bb8"},
    "night": {"bg": "#0a0c0f", "panel": "#20262e", "tile": "#2a3444", "accent": "#9abcfd"},
    "sand": {"bg": "#e8dfd0", "panel": "#fffaf2", "tile": "#fffaf2", "accent": "#9a4b1c"},
    "navy": {"bg": "#07142b", "panel": "#122445", "tile": "#1b3260", "accent": "#ffb347"},
    # Blue and orange in place of green and red, after Okabe and Ito's colours, for colour vision deficiency
    "cvd": {"bg": "#e3e6ea", "panel": "#ffffff", "tile": "#ffffff", "accent": "#00589b",
            "print": "#125d8f", "pause": "#90366d", "error": "#983e0a", "done": "#683cc1", "idle": "#545454"},
    # Calm grey (as in control rooms): grey surfaces, little colour on what runs as it should
    "calm": {"bg": "#d6d9dd", "panel": "#f4f5f6", "tile": "#f4f5f6", "accent": "#3a5a80",
             "print": "#235f3f", "pause": "#7a5500", "error": "#b42a22", "done": "#6335ba", "idle": "#4f5660"},
}


class PaletteError(ValueError):
    """A choice that is not a colour (#rrggbb) or not a known name."""


# --- colour maths -------------------------------------------------------------------------------------------------

def _rgb(h: str) -> Tuple[float, float, float]:
    return tuple(int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))  # type: ignore[return-value]


def _hex(rgb: Sequence[float]) -> str:
    return "#" + "".join(f"{round(min(1.0, max(0.0, c)) * 255):02x}" for c in rgb)


def _lin(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _gam(c: float) -> float:
    return 12.92 * c if c <= 0.0031308 else 1.055 * (max(c, 0.0) ** (1 / 2.4)) - 0.055


def _oklab_lin(r: float, g: float, b: float) -> Tuple[float, float, float]:
    lm = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    mm = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    sm = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l_, m_, s_ = (math.copysign(abs(v) ** (1 / 3), v) for v in (lm, mm, sm))
    return (0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
            1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
            0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_)


def oklab(h: str) -> Tuple[float, float, float]:
    return _oklab_lin(*(_lin(c) for c in _rgb(h)))


def _lab_to_lin(L: float, a: float, b: float) -> Tuple[float, float, float]:
    l_ = L + 0.3963377774 * a + 0.2158037573 * b
    m_ = L - 0.1055613458 * a - 0.0638541728 * b
    s_ = L - 0.0894841775 * a - 1.2914855480 * b
    l, m, s = l_ ** 3, m_ ** 3, s_ ** 3
    return (4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
            -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
            -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s)


def from_oklch(L: float, C: float, H: float) -> str:
    """The colour with this lightness, chroma and hue, with the chroma lowered until it fits in sRGB."""
    L = min(1.0, max(0.0, L))
    for _ in range(40):
        a, b = C * math.cos(H), C * math.sin(H)
        lin = _lab_to_lin(L, a, b)
        if all(-1e-4 <= c <= 1 + 1e-4 for c in lin):
            return _hex([_gam(c) for c in lin])
        C *= 0.9
    return _hex([_gam(c) for c in _lab_to_lin(L, 0.0, 0.0)])


def oklch(h: str) -> Tuple[float, float, float]:
    L, a, b = oklab(h)
    return L, math.hypot(a, b), math.atan2(b, a)


def luminance(h: str) -> float:
    r, g, b = (_lin(c) for c in _rgb(h))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    """WCAG 2 contrast ratio."""
    x, y = luminance(a), luminance(b)
    return (max(x, y) + 0.05) / (min(x, y) + 0.05)


def apca(text: str, bg: str) -> float:
    """APCA lightness contrast |Lc| (SAPC 0.0.98G constants), text on background."""
    def y(h: str) -> float:
        r, g, b = (c ** 2.4 for c in _rgb(h))
        v = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
        return v if v >= 0.022 else v + (0.022 - v) ** 1.414
    yt, yb = y(text), y(bg)
    if abs(yb - yt) < 0.0005:
        return 0.0
    if yb > yt:
        s = (yb ** 0.56 - yt ** 0.57) * 1.14
        return 0.0 if s < 0.1 else (s - 0.027) * 100
    s = (yb ** 0.65 - yt ** 0.62) * 1.14
    return 0.0 if s > -0.1 else abs((s + 0.027) * 100)


def mix(a: str, b: str, t: float) -> str:
    """``t`` of the way from a to b, in OKLab."""
    x, y = oklab(a), oklab(b)
    L, A, B = (p + (q - p) * t for p, q in zip(x, y))
    return _hex([_gam(c) for c in _lab_to_lin(L, A, B)])


def mix_srgb(a: str, b: str, t: float) -> str:
    """``t`` of the way from a to b in gamma-encoded sRGB, as CSS ``color-mix(in srgb, ...)`` does."""
    return _hex([p + (q - p) * t for p, q in zip(_rgb(a), _rgb(b))])


def surface(bg: str, fg: str, need: float) -> str:
    """``bg`` with its lightness moved away from ``fg`` (hue and chroma kept) until ``fg`` has ``need`` on it."""
    if contrast(fg, bg) >= need:
        return bg
    L, C, H = oklch(bg)
    step = -0.01 if luminance(fg) > 0.18 else 0.01
    while 0.0 <= L <= 1.0:
        L += step
        c = from_oklch(L, C, H)
        if contrast(fg, c) >= need:
            return c
    return "#000000" if step < 0 else "#ffffff"


def readable(fg: str, bgs: Iterable[str], need: float, dark: bool, apca_need: Optional[float] = None) -> str:
    """``fg`` with its lightness moved (hue and chroma kept) until it has ``need`` against every background, and on
    a dark base also ``apca_need``: the smallest move, lighter or darker; black or white when no shade will do."""
    bgs = list(bgs)

    def ok(c: str) -> bool:
        return all(contrast(c, b) >= need for b in bgs) and (
            apca_need is None or not dark or all(apca(c, b) >= apca_need for b in bgs))

    if ok(fg):
        return fg
    L, C, H = oklch(fg)
    for i in range(1, 101):
        for step in ((0.01, -0.01) if dark else (-0.01, 0.01)):
            x = L + step * i
            if 0.0 <= x <= 1.0:
                c = from_oklch(x, C, H)
                if ok(c):
                    return c
    return max(("#000000", "#ffffff"), key=lambda c: min(contrast(c, b) for b in bgs))


# --- colour vision deficiency (Machado, Oliveira and Fernandes 2009, severity 1) ----------------------------------

_CVD = {
    "protan": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216), (-0.003882, -0.048116, 1.051998)),
    "deutan": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413), (-0.011820, 0.042940, 0.968881)),
    "tritan": ((1.255528, -0.076749, -0.178779), (-0.078411, 0.930809, 0.147602), (0.004733, 0.691367, 0.303900)),
}


def _seen(h: str, kind: Optional[str]) -> Tuple[float, float, float]:
    lin = [_lin(c) for c in _rgb(h)]
    if kind is not None:
        m = _CVD[kind]
        lin = [min(1.0, max(0.0, sum(m[i][j] * lin[j] for j in range(3)))) for i in range(3)]
    return _oklab_lin(*lin)




def alike(states: Dict[str, str], standard: Dict[str, str]) -> List[List[str]]:
    """``[[state, state, vision]]`` for each pair of state colours too alike (see STATE_GAP), vision being "normal",
    "protan", "deutan" or "tritan"."""
    out: List[List[str]] = []
    for i, a in enumerate(STATES):
        for b in STATES[i + 1:]:
            for kind in (None, "protan", "deutan", "tritan"):
                d = math.dist(_seen(states[a], kind), _seen(states[b], kind))
                own = math.dist(_seen(standard[a], kind), _seen(standard[b], kind))
                bad = d < (STATE_GAP if kind is None else CVD_GAP) and d < 0.8 * own
                if bad:
                    out.append([a, b, kind or "normal"])
                    break
    return out


# --- the palette ----------------------------------------------------------------------------------------------------

def clean(choice: Dict[str, object]) -> Dict[str, str]:
    """The known, valid choices (#rrggbb, lower case). A basic colour missing is an error; advanced ones may be."""
    out: Dict[str, str] = {}
    for k, v in choice.items():
        if k not in CHOICES:
            raise PaletteError(k)
        if v in (None, ""):
            continue
        if not isinstance(v, str) or not HEX_RE.match(v):
            raise PaletteError(k)
        out[k] = v.lower()
    if any(k not in out for k in BASIC):
        raise PaletteError("basic")
    return out


def derive(choice: Dict[str, object]) -> Dict[str, object]:
    """The palette for a choice of colours: ``{"base": "light"|"dark", "vars": {css variable: colour}, "more": the
    same for a screen that asks for more contrast (prefers-contrast: more; see MORE),
    "extra": {variable: value}, "notes": [chosen colours that were moved], "warnings": [[state, state, vision]]}``.
    Raises PaletteError for an invalid choice."""
    c = clean(choice)
    out = _derive(c, TEXT_MIN, EDGE_MIN)
    more = _derive(c, TV_MIN, TEXT_MIN)["vars"]
    out["more"] = {**out["vars"], **{k: more[k] for k in MORE}}
    return out


def _derive(c: Dict[str, str], text_min: float, edge_min: float) -> Dict[str, object]:
    dark = luminance(c["tile"]) < 0.18
    base = "dark" if dark else "light"
    ink = INK[base] if contrast(INK[base], c["tile"]) >= contrast(INK["dark" if not dark else "light"], c["tile"]) \
        else INK["dark" if not dark else "light"]
    notes: List[str] = []
    # Text stands on all three surfaces: a surface too close to the text is moved away from it (a light page around
    # dark tiles, say, or a tile in a middle tone), keeping its hue.
    moved = {}
    for key in ("tile", "panel", "bg"):
        # the tile needs room for the muted text on a TV (7:1) and for the state colours on their tints
        moved[key] = surface(c[key], ink, max(TV_MIN + 1.5, text_min) if key == "tile" else text_min)
        if moved[key] != c[key]:
            notes.append(key)
    bg, panel, tile = moved["bg"], moved["panel"], moved["tile"]
    rack = surface(c.get("rack") or mix(bg, tile, 0.4), ink, max(TV_MIN, text_min))  # rack names are read on a TV
    if "rack" in c and rack != c["rack"]:
        notes.append("rack")

    def fit(key: str, want: str, bgs: Sequence[str], need: float, apca_need: Optional[float] = APCA_MIN) -> str:
        got = readable(want, bgs, need, dark, apca_need)
        if got != want and key in c:
            notes.append(key)
        return got

    v: Dict[str, str] = {"--bg": bg, "--panel": panel, "--tile-bg": tile, "--rack-bg": rack, "--ink": ink}
    line = c.get("line") or mix(panel, ink, 0.2)
    v["--line"] = line
    v["--tile-line"] = c.get("line") or mix(tile, ink, 0.22)
    v["--field-line"] = readable(mix(panel, ink, 0.45) if "line" not in c else line, (panel,), edge_min, dark, None)
    v["--hover"] = mix(panel, ink, 0.05)
    accent = fit("accent", c["accent"], (panel, tile), text_min)
    v["--accent"] = accent
    v["--accent-ink"] = "#ffffff" if contrast("#ffffff", accent) >= contrast("#0f1216", accent) else "#0f1216"
    v["--focus"] = accent
    start = DARK_STATES if dark else LIGHT_STATES
    states: Dict[str, str] = {}
    standard: Dict[str, str] = {}

    def state(want: str) -> str:
        # The tint follows the colour as it ends up (moving the colour moves its tint), so it is worked out again.
        # Also the state chip: app.css mixes the state colour into the tile, 7 % and then --chip-mix, 8 % at most.
        got = want
        for _ in range(3):
            tint = mix(tile, got, 0.16 if dark else 0.13)
            got = readable(got, (tile, tint, panel, mix_srgb(tile, got, CHIP)), text_min, dark, APCA_MIN)
        return got

    for k in STATES:
        want = c.get(k) or start[k]
        got = state(want)
        if got != want and k in c:
            notes.append(k)
        v[f"--{k}-bg"] = mix(tile, got, 0.16 if dark else 0.13)
        states[k] = v[f"--{k}"] = got
        standard[k] = got if k not in c else state(start[k])
    # Muted text stands on the surfaces and on every state's tint (the time and the job on a printing tile).
    tints = [v[f"--{k}-bg"] for k in STATES]
    muted = fit("muted", c.get("muted") or ("#a3adba" if dark else "#5b6573"), (panel, tile, bg, *tints), text_min)
    v["--muted"] = muted
    v["--muted-wall"] = readable(muted, (tile, rack, *tints), TV_MIN, dark, None)  # on the wall in full screen
    v["--rack-ink"] = readable(muted, (rack,), text_min, dark, APCA_MIN)
    # "Off" is a quieter idle; "attention" follows error.
    v["--off"] = readable(mix(states["idle"], tile, 0.25), (tile,), edge_min, dark, None)
    v["--off-bg"] = mix(tile, bg, 0.5)
    v["--attn"] = states["error"]
    v["--attn-bg"] = v["--error-bg"]
    v["--thumb-bg"] = mix(tile, ink, 0.08)
    v["--thumb-ink"] = v["--off"]
    warnings = alike(states, standard)
    return {"base": base, "vars": v, "notes": notes, "warnings": warnings,
            "extra": {"--chip-mix": "4%" if dark else "8%",
                      "--tile-shadow": "none" if dark else "0 1px 2px rgb(0 0 0 / 0.14)"}}


# What a screen that asks for more contrast gets in place of the usual (as app.css does for prefers-contrast: more):
# surfaces moved further from the text, and stronger muted text and edges. The state colours stay.
MORE = ("--bg", "--panel", "--tile-bg", "--rack-bg", "--muted", "--rack-ink", "--line", "--tile-line", "--field-line")

VAR_NAMES = frozenset(f"--{n}" for n in (
    "bg", "panel", "tile-bg", "rack-bg", "ink", "muted", "muted-wall", "rack-ink", "line", "tile-line", "field-line",
    "hover", "accent", "accent-ink", "focus", "off", "off-bg", "attn", "attn-bg", "thumb-bg", "thumb-ink",
    *STATES, *(f"{s}-bg" for s in STATES)))
