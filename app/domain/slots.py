"""Multi-filament: each filament in the file is mapped to a slot on the printer (docs/features/multi-filament.md,
F2).

Pure functions without a database or printer, so they can be tested alone. The job service gives them the
filaments in the file (``FileProfile.filaments``) and the slots the printer reports (``trays``).

Match per filament (``match``):
- ``exact``: the same material, colour distance below the limit.
- ``color_off``: the same material, the colour is far off.
- ``color_unknown``: the same material, but the colour in the file or the slot is unknown.
- ``material_off``: the operator has chosen a slot with another material.
- ``none``: no free slot has the material, and nobody has chosen one.

Only ``exact`` is a clean match. Everything other than ``none`` can be sent after confirmation. ``none``
cannot be sent.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from app.domain import feeders
from app.i18n import Msg

# Starting value for the colour distance (ΔE CIE76). A visible difference, but not another colour. Adjusted
# after the tests.
COLOR_LIMIT = 20.0
# Models where multi-filament is turned on (F2: P1S and P2S, F4: H2S, H2C 2026-12-11; H2D, H2D Pro and X2D
# assumed like H2C 2026-12-22).
MULTI_MODELS = {"P1S", "P2S", "H2S", "H2C", "H2D", "H2D Pro", "X2D"}
# Models that get Bambu Studio's form of the start mapping (F4, chosen by the operator 2026-12-06; the external
# spool as -1 with ``ams_mapping2`` 254/255, chosen 2026-12-11 after the H2C test). H2D, H2D Pro and X2D: the
# form is assumed from the H2C (operator 2026-12-22, not tried on a printer).
MAPPING2_MODELS = {"H2S", "H2C", "H2D", "H2D Pro", "X2D"}
# The one switch for Bambu Studio's form (operator 2026-12-11 for H2S): the external spool as -1 with
# ``ams_mapping2`` 254/255, unused filaments 255/255 in ``ams_mapping2``, and ``ams_mapping2`` with a single
# feeder. A model taken out of it starts exactly as in 1.0.19 (``ams_mapping`` 254 for the external spool,
# -1/-1 for unused; tests/test_h2c_support.py). The models with two extruders need the form and stay in it.
STUDIO_FORM_MODELS = {"H2S", "H2C", "H2D", "H2D Pro", "X2D"}
# Models with two extruders: each filament is fed from the side of the extruder the file prints it with
# (docs/features/two-extruders.md).
SIDED_MODELS = {"H2C", "H2D", "H2D Pro", "X2D"}
SIDES = ("left", "right")
# The external spool in ``ams_mapping2``: 255 is the main (right) extruder's, and the only one on a model with
# one; 254 is the left extruder's (Bambu Studio's VIRTUAL_TRAY_MAIN_ID / DEPUTY_ID; P2S and H2S report 255).
EXTERNAL_ID = {"external": 255, "external:254": 254, "external:255": 255}
EXACT, COLOR_OFF, COLOR_UNKNOWN, MATERIAL_OFF, NONE = "exact", "color_off", "color_unknown", "material_off", "none"
AUTO = "auto"


@dataclass(frozen=True)
class SlotRow:
    filament: int  # nummeret i fila (1-basert)
    type: str  # materialet i fila
    color: Optional[str]  # fargen i fila
    used_g: Optional[float]
    source: Optional[str]  # ams:N, external, or None (not chosen)
    tray_type: Optional[str]  # what the printer reported in the slot when the mapping was made
    tray_color: Optional[str]
    match: str
    by: str  # "auto" or the user name of the person who chose
    side: Optional[str] = None  # two extruders: the side the file prints the filament with (left/right)

    def to_json(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, d: Mapping[str, Any]) -> "SlotRow":
        return cls(filament=int(d["filament"]), type=str(d.get("type") or ""), color=d.get("color"),
                   used_g=d.get("used_g"), source=d.get("source"), tray_type=d.get("tray_type"),
                   tray_color=d.get("tray_color"), match=str(d.get("match") or NONE), by=str(d.get("by") or AUTO),
                   side=d.get("side") if d.get("side") in SIDES else None)


def is_multi(profile: Mapping[str, Any]) -> bool:
    """Does the file use several filaments, and do we know which (read in F1)? Older profiles without a list do
    not count.
    """
    fils = profile.get("filaments") or []
    return len(fils) > 1 and all(f.get("id") for f in fils)


def multi_supported(vendor: str, model: str) -> bool:
    return vendor == "bambu" and model in MULTI_MODELS


def sided(profile: Mapping[str, Any]) -> bool:
    """Does the file say which extruder each filament uses (a file for two extruders)?"""
    fils = profile.get("filaments") or []
    return bool(fils) and all(f.get("id") and f.get("side") in SIDES for f in fils)


def slot_mode(profile: Mapping[str, Any], vendor: str, model: str) -> bool:
    """Is a slot chosen per filament for this file on this model? Multi-filament on the models where it is on,
    and every file on a two-extruder model, where even one filament must come from its own side.
    """
    if vendor != "bambu":
        return False
    if model in SIDED_MODELS:
        return sided(profile) or (is_multi(profile) and model in MULTI_MODELS)
    return is_multi(profile) and model in MULTI_MODELS


def side_fits(fil: Mapping[str, Any], tray: Mapping[str, Any]) -> bool:
    """Can the tray feed the filament's extruder? A side that is unknown on either end does not stop it; a
    two-extruder printer reports a side for each feeder (None for an AMS behind a filament switch, which feeds
    both).
    """
    want, have = fil.get("side"), tray.get("side")
    return want not in SIDES or have not in SIDES or want == have


def has_ams(ams_units: Optional[int], trays: Iterable[Mapping[str, Any]]) -> bool:
    """Does the printer have an AMS? The printer's own answer applies. If it has not reported it, it is enough
    that it reports AMS slots.
    """
    if ams_units is not None:
        return ams_units > 0
    return any(str(t.get("source") or "").startswith("ams:") for t in trays)


# --- farge ---------------------------------------------------------------------------------------
def _lab(hexc: str) -> Optional[Tuple[float, float, float]]:
    h = hexc.lstrip("#")
    if len(h) < 6:
        return None
    try:
        rgb = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    except ValueError:
        return None
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    x = (lin[0] * 0.4124 + lin[1] * 0.3576 + lin[2] * 0.1805) / 0.95047
    y = lin[0] * 0.2126 + lin[1] * 0.7152 + lin[2] * 0.0722
    z = (lin[0] * 0.0193 + lin[1] * 0.1192 + lin[2] * 0.9505) / 1.08883

    def f(t: float) -> float:
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116
    fx, fy, fz = f(x), f(y), f(z)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def color_distance(a: Optional[str], b: Optional[str]) -> Optional[float]:
    """ΔE (CIE76) between two colours as #rrggbb. None when one of them is unknown."""
    la, lb = (_lab(a) if a else None), (_lab(b) if b else None)
    if la is None or lb is None:
        return None
    return math.dist(la, lb)


def _match(fil: Mapping[str, Any], tray: Optional[Mapping[str, Any]]) -> str:
    if tray is None:
        return NONE
    if str(tray.get("type") or "").upper() != str(fil.get("type") or "").upper():
        return MATERIAL_OFF
    d = color_distance(fil.get("color"), tray.get("color"))
    if d is None:
        return COLOR_UNKNOWN
    return EXACT if d <= COLOR_LIMIT else COLOR_OFF


def _row(fil: Mapping[str, Any], source: Optional[str], tray: Optional[Mapping[str, Any]], by: str) -> SlotRow:
    return SlotRow(filament=int(fil["id"]), type=str(fil.get("type") or "").upper(), color=fil.get("color"),
                   used_g=fil.get("used_g"), source=source, side=fil.get("side") if fil.get("side") in SIDES else None,
                   tray_type=(str(tray.get("type")).upper() if tray and tray.get("type") else None),
                   tray_color=tray.get("color") if tray else None, match=_match(fil, tray) if source else NONE, by=by)


# Rough colour names for the queue text ("PETG black"). The nearest in Lab space; the text is only a help, not
# a check.
COLOR_NAMES = {"black": "#000000", "white": "#ffffff", "grey": "#808080", "red": "#d02020", "orange": "#f07820",
               "yellow": "#f0d020", "green": "#20a040", "blue": "#2050d0", "purple": "#8030b0", "pink": "#f070b0",
               "brown": "#7a4a20"}


def color_name(hexc: Optional[str]) -> Optional[str]:
    if not hexc or _lab(hexc) is None:
        return None
    return min(COLOR_NAMES, key=lambda n: color_distance(hexc, COLOR_NAMES[n]) or 0.0)


def describe(fil: Mapping[str, Any]) -> Msg:
    """"PETG black", or only the material when the colour is unknown."""
    mat = str(fil.get("type") or "?").upper()
    name = color_name(fil.get("color"))
    return Msg("slot.fil", material=mat, color=Msg(f"color.{name}").to_json()) if name else Msg("slot.fil_plain", material=mat)


def join(msgs: Sequence[Msg]) -> Msg:
    """"a", "a and b", "a, b and c" as one message (parameters can only be one message each)."""
    if len(msgs) == 1:
        return msgs[0]
    if len(msgs) == 2:
        return Msg("list.and", a=msgs[0].to_json(), b=msgs[1].to_json())
    return Msg("list.comma", a=msgs[0].to_json(), b=join(msgs[1:]).to_json())


# --- koblingen -----------------------------------------------------------------------------------
def loaded(tray: Mapping[str, Any]) -> bool:
    """Is there a spool in the slot? An empty slot is reported with no type."""
    return isinstance(tray.get("type"), str) and bool(tray["type"].strip())


def plan(filaments: Sequence[Mapping[str, Any]], trays: Iterable[Mapping[str, Any]], *,
         prefer: Sequence[Optional[str]] = (), manual: Optional[Mapping[int, str]] = None,
         user: str = AUTO) -> List[SlotRow]:
    """Mapping filament → slot. Each slot is used only once.

    Automatic: pairs with the same material are chosen by the smallest colour distance. An unknown colour
    comes after known ones, and at an equal distance the slots in ``prefer`` go first (set feeder, active
    feeder), then AMS slots in order and the external spool. ``manual`` (filament → slot) is the operator's
    choice and goes before the automatic one for those filaments.
    """
    # Only a slot with a spool in it can be chosen, automatically or by hand: the printer reports empty slots too
    # (type None or ""), and a filament without a type in the file would otherwise match one (quality review
    # 2026-12-11)
    by_src = {str(t["source"]): t for t in trays if t.get("source") and loaded(t)}
    manual = {int(k): str(v) for k, v in (manual or {}).items() if v}
    rows: Dict[int, SlotRow] = {}
    used: set = set()
    for fil in filaments:
        src = manual.get(int(fil["id"]))
        if src is not None and src in by_src and src not in used and side_fits(fil, by_src[src]):
            rows[int(fil["id"])] = _row(fil, src, by_src[src], user)
            used.add(src)

    def rank(src: str) -> Tuple[int, int]:
        if src in prefer:
            return 0, list(prefer).index(src)
        if src.startswith("ams:") and src[4:].isdigit():
            return 1, int(src[4:])
        return 2, 0

    pairs = []
    for fil in filaments:
        if int(fil["id"]) in rows:
            continue
        for src, t in by_src.items():
            if src in used or str(t.get("type") or "").upper() != str(fil.get("type") or "").upper():
                continue
            if not side_fits(fil, t):
                continue
            d = color_distance(fil.get("color"), t.get("color"))
            pairs.append((d is None, d if d is not None else 0.0, rank(src), int(fil["id"]), src))
    for _unknown, _d, _r, fid, src in sorted(pairs):
        if fid in rows or src in used:
            continue
        fil = next(f for f in filaments if int(f["id"]) == fid)
        rows[fid] = _row(fil, src, by_src[src], AUTO)
        used.add(src)
    for fil in filaments:
        rows.setdefault(int(fil["id"]), _row(fil, None, None, AUTO))
    return [rows[int(f["id"])] for f in filaments]


def wrong_side(rows: Sequence[SlotRow], trays: Iterable[Mapping[str, Any]]) -> List[Msg]:
    """Two extruders: for each filament without a slot whose material is loaded only on the other side, a
    message that says so ("Filament 2 (PLA) prints with the right extruder; PLA is loaded only on the left:
    Left external spool"). Empty when nothing is on the wrong side.
    """
    from app.domain.jobs import feeder_msg
    loaded_trays = [t for t in trays if t.get("source") and loaded(t)]
    out = []
    for r in rows:
        if r.source or r.side not in SIDES:
            continue
        other = [t for t in loaded_trays if str(t.get("type") or "").upper() == r.type
                 and t.get("side") in SIDES and t.get("side") != r.side]
        if other:
            out.append(Msg("slot.wrong_side", n=r.filament, material=r.type,
                           side=Msg(f"side.{r.side}").to_json(),
                           feeders=join([feeder_msg(str(t["source"])) for t in other]).to_json()))
    return out


def all_exact(rows: Sequence[SlotRow]) -> bool:
    return bool(rows) and all(r.match == EXACT and r.by == AUTO for r in rows)


def missing(rows: Sequence[SlotRow]) -> List[SlotRow]:
    return [r for r in rows if r.match == NONE or not r.source]


def needs_confirm(rows: Sequence[SlotRow]) -> List[SlotRow]:
    """Rows the operator must confirm: everything that is not an automatic, exact match (but has a slot)."""
    return [r for r in rows if r.source and not (r.match == EXACT and r.by == AUTO)]


def changed(rows: Sequence[SlotRow], trays: Iterable[Mapping[str, Any]]) -> List[SlotRow]:
    """Slots where the printer now reports another material or another colour than when the mapping was made.
    """
    by_src = {str(t["source"]): t for t in trays if t.get("source")}
    out = []
    for r in rows:
        if not r.source:
            continue
        t = by_src.get(r.source)
        now_type = str(t.get("type")).upper() if t and t.get("type") else None
        now_color = t.get("color") if t else None
        if now_type != r.tray_type or (now_color or None) != (r.tray_color or None):
            out.append(r)
    return out


def ams_mapping(rows: Sequence[SlotRow], model: str = "") -> Tuple[bool, List[int]]:
    """The start command (Bambu): ``use_ams`` and one value per filament in the file, in order of the number. AMS
    slots are 0–15 and an AMS HT is its unit id, 128–135 (app/domain/feeders.py). Filaments the file does not use on the plate get -1. The external spool is 254 on P1S and
    P2S (VERIFY on a test printer, docs/features/multi-filament.md, item 6); on the models in MAPPING2_MODELS it
    is -1, as Bambu Studio sends it, and ``ams_mapping2`` says which spool (verified on H2C 2026-12-11).
    """
    if not rows or any(not r.source for r in rows):
        raise ValueError("The mapping is missing a slot")
    by_id = {r.filament: r.source for r in rows}
    out = []
    for n in range(1, max(by_id) + 1):
        src = by_id.get(n)
        if src is None:
            out.append(-1)
        elif src in EXTERNAL_ID:
            if src != "external" and model not in SIDED_MODELS:
                raise ValueError("Unknown slot")
            out.append(-1 if model in STUDIO_FORM_MODELS else 254)
        elif feeders.unit_slot(src) is not None:
            out.append(feeders.tray_id(src))  # AMS 0–15, an AMS HT its unit id 128–135
        else:
            raise ValueError("Unknown slot")
    return any(v not in (-1, 254) for v in out), out


def ams_mapping2(rows: Sequence[SlotRow], model: str = "") -> List[Dict[str, int]]:
    """Newer firmware: ``[{"ams_id", "slot_id"}]`` per filament in the file, in the same order as
    ``ams_mapping``. AMS slot N is unit N // 4, slot N % 4 (an AMS HT: unit 128–135, slot 0). The external spool is ``ams_id`` 254 (left) or 255
    (right, and the only one on H2S), slot 0. Unused filaments are 255/255, as Bambu Studio sends them.
    Verified on H2C 2026-12-11 (left external 254, and a mixed start with AMS slots and 254); on H2S chosen by
    the operator 2026-12-11 to match, VERIFY on the H2S with AMS.
    """
    ams_mapping(rows, model)  # the same checks
    studio = model in STUDIO_FORM_MODELS  # outside it: 1.0.19's form, -1/-1 unused and 254 for the external spool
    by_id = {r.filament: r.source for r in rows}
    out = []
    for n in range(1, max(by_id) + 1):
        src = by_id.get(n)
        if src is None:
            out.append({"ams_id": 255, "slot_id": 255} if studio else {"ams_id": -1, "slot_id": -1})
        elif src in EXTERNAL_ID:
            out.append({"ams_id": EXTERNAL_ID[src] if studio else 254, "slot_id": 0})
        else:
            unit, slot = feeders.unit_slot(src)  # checked by ams_mapping above
            out.append({"ams_id": unit, "slot_id": slot})
    return out
