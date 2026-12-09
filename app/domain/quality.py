"""Print quality: the choice by intent that replaces the long lists of process profiles (operator 2026-12-08).

Four intents: Standard, Fine detail, Strong and Fast. For each printer type (model + nozzle) the app picks the
slicer's own system profile that fits the intent best, by the layer height in its name and words in its name
(Bambu: Fine, High Quality, Standard, Strength, Draft; Prusa: DETAIL, QUALITY, SPEED, STRUCTURAL, DRAFT). What the
profiles lack is added as settings on top of the profile, so the result is alike on every type:

- Strong has at least 4 walls and 25 % infill (only some Bambu models have a Strength profile);
- Fast has at least 0.24 mm layers on a 0.4 nozzle (Prusa 0.4 has nothing faster than 0.20mm SPEED).

"Adjust" holds the user's own numbers (layer height, walls, infill, supports, brim) on top of that. The slicing
service checks and limits them again (layer height to the nozzle). See docs/features/slicing.md, "Print quality".
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

INTENTS = ("standard", "fine", "strong", "fast")
# Target layer height as a share of the nozzle: 0.20 / 0.30 / 0.40 mm for Standard on 0.4 / 0.6 / 0.8.
FACTOR = {"standard": 0.5, "fine": 0.3, "strong": 0.5, "fast": 0.6}
# Words in the profile name, best first. A name matches the first word it contains.
WORDS = {
    "standard": ("standard", "speed", "optimal", "quality"),
    "fine": ("fine", "high quality", "detail", "fastdetail", "structural"),
    "strong": ("strength", "structural"),
    "fast": ("draft", "speed", "standard"),
}
# A profile is "near" the target when its layer height is this close.
TOLERANCE = 0.04
STRONG_MIN = {"wall_loops": 4, "sparse_infill_density": 25}
NEVER = ("soluble",)  # chosen by hand only

# Adjust: the user's own numbers. Key -> (type, lowest, highest). Supports and brim are on (1) or off (0).
ADJUST = {"layer_height": (float, 0.04, 1.0), "wall_loops": (int, 1, 20), "sparse_infill_density": (int, 0, 100),
          "enable_support": (int, 0, 1), "brim": (int, 0, 1)}


def norm(name: str) -> str:
    """Profile names in some OrcaSlicer versions use the full-width "＠" (U+FF20)."""
    return (name or "").replace("＠", "@")


def layer_of(name: str) -> Optional[float]:
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*mm\b", norm(name), re.I)
    return float(m.group(1)) if m else None


def _tags(model: str) -> List[str]:
    from app.domain.slicing import _model_tags  # noqa: PLC0415  (slicing imports this module)
    return _model_tags(model)


def _prusa_own(name: str, model: str, nozzle: float) -> bool:
    """Prusa writes the model and nozzle in the name: "@CORE One 0.4", "@Prusa XL 5T 0.4", and "@MINI" alone for
    the MINI's 0.4 nozzle."""
    n = norm(name).lower().strip()
    nz = f"{float(nozzle):g}"
    return any(n.endswith(f"{t} {nz}") or (nz == "0.4" and n.endswith(t)) for t in _tags(model))


def own_processes(names: Iterable[str], model: str, nozzle: float) -> List[str]:
    """The process profiles made for this model and nozzle, and the user's own (no "@" in the name). Prusa's
    profiles name no compatible printers, so the slicing service lists them for every printer: they are told
    apart by name. Bambu's are named "@BBL …", and the service already lists only those for this printer."""
    names = list(names)
    own = [n for n in names if _prusa_own(n, model, nozzle)] or [n for n in names if "@bbl" in norm(n).lower()]
    users = [n for n in names if "@" not in norm(n)]
    return sorted(set(own) | set(users), key=lambda n: (layer_of(n) or 99, norm(n).lower()))


@dataclass
class Resolution:
    intent: str
    profile: Optional[str]
    adjust: Dict[str, Any] = field(default_factory=dict)  # set on top of the profile
    minimums: Dict[str, Any] = field(default_factory=dict)  # at least this

    def as_payload(self, user_adjust: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """What the slicing service gets: {"set": {...}, "min": {...}}. The user's numbers win."""
        s = {**self.adjust, **(user_adjust or {})}
        mins = {k: v for k, v in self.minimums.items() if k not in s}
        return {k: v for k, v in (("set", s), ("min", mins)) if v}


def _word_rank(name: str, intent: str) -> int:
    n = norm(name).lower()
    for i, w in enumerate(WORDS[intent]):
        if w in n:
            return i
    return len(WORDS[intent])


def resolve(names: Iterable[str], model: str, nozzle: float, intent: str) -> Resolution:
    """The system profile for ``intent`` on this model and nozzle, and what the app adds on top. ``profile`` is
    None when the type has no own profile with a layer height in its name."""
    intent = intent if intent in INTENTS else "standard"
    nozzle = float(nozzle or 0.4)
    cands = [n for n in own_processes(names, model, nozzle)
             if "@" in norm(n) and layer_of(n) is not None and not any(w in norm(n).lower() for w in NEVER)]
    target = round(FACTOR[intent] * nozzle, 2)
    res = Resolution(intent, None)
    if not cands:
        return res

    def dist(n: str) -> float:
        return abs((layer_of(n) or 0) - target)

    near = [n for n in cands if dist(n) <= TOLERANCE + 1e-9]
    if intent == "strong":
        strong = [n for n in near if _word_rank(n, "strong") < len(WORDS["strong"])]
        base = sorted(strong, key=lambda n: (_word_rank(n, "strong"), dist(n), norm(n)))[0] if strong \
            else resolve(names, model, nozzle, "standard").profile
        return Resolution(intent, base, {}, dict(STRONG_MIN))
    if near:
        key = (lambda n: (_word_rank(n, intent), (layer_of(n) or 0) > target + 1e-9, dist(n), norm(n))) \
            if intent == "fine" else (lambda n: (_word_rank(n, intent), dist(n), norm(n)))
        res.profile = sorted(near, key=key)[0]
    else:
        res.profile = sorted(cands, key=lambda n: (dist(n), _word_rank(n, intent), norm(n)))[0]
    if intent == "fast" and (layer_of(res.profile) or 0) < target - 0.005:
        res.adjust["layer_height"] = target  # the service keeps it within what the nozzle allows
    if intent == "fine":
        # A type with nothing finer than its Standard profile (the MINI has one profile per nozzle) gets the
        # target layer height on top, so Fine detail is never Standard without a word (quality review L1).
        std = resolve(names, model, nozzle, "standard").profile
        if (layer_of(res.profile) or 0) >= (layer_of(std) or 0) - 0.005:
            res.adjust["layer_height"] = target
    return res


# --- Adjust -------------------------------------------------------------------------------------------------
class AdjustError(ValueError):
    """A value outside what Adjust allows; the key names the field."""


def clean_adjust(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The user's Adjust values, checked: unknown keys and empty values are left out; a number outside the
    limits raises AdjustError(key)."""
    out: Dict[str, Any] = {}
    for key, val in (raw or {}).items():
        if key not in ADJUST or val is None or str(val).strip() in ("", "profile"):
            continue
        kind, lo, hi = ADJUST[key]
        try:
            f = float(str(val).strip().replace(",", "."))
        except ValueError:
            raise AdjustError(key) from None
        if kind is int and f != int(f):
            raise AdjustError(key)  # "2.7" walls is a typing mistake, not 2 (quality review N1)
        v = kind(f)
        if not lo <= v <= hi:
            raise AdjustError(key)
        out[key] = round(v, 3) if kind is float else v
    return out


# The layer height Adjust allows, as a share of the nozzle. OrcaSlicer's own limits for a printer
# (min_layer_height / max_layer_height) lie within this for the system profiles: 0.08–0.30 mm on a 0.4 nozzle.
LAYER_SHARE = (0.2, 0.75)


def layer_range(nozzles: Iterable[float]) -> Optional[Tuple[float, float]]:
    """The layer heights that fit every nozzle given, or None when none does (a 0.2 and a 0.8 nozzle)."""
    nz = [float(n) for n in nozzles if n]
    if not nz:
        return None
    lo, hi = round(max(LAYER_SHARE[0] * n for n in nz), 2), round(min(LAYER_SHARE[1] * n for n in nz), 2)
    return (lo, hi) if lo <= hi else None


class LayerError(AdjustError):
    """Adjust's layer height does not fit the nozzles in use; ``limits`` is the range that does, or None."""

    def __init__(self, limits: Optional[Tuple[float, float]]) -> None:
        super().__init__("layer_height")
        self.limits = limits


def check_layer(adj: Dict[str, Any], nozzles: Iterable[float]) -> None:
    """Adjust's layer height against the nozzles of the printer types it is used on (quality review L2), so the
    page never stores a value the slicer would change."""
    if "layer_height" not in adj:
        return
    nozzles = list(nozzles)
    if not nozzles:
        return
    rng = layer_range(nozzles)
    if rng is None or not rng[0] - 1e-9 <= adj["layer_height"] <= rng[1] + 1e-9:
        raise LayerError(rng)


def adjust_from_form(form: Any, prefix: str = "adj_") -> Dict[str, Any]:
    return clean_adjust({k: form.get(prefix + k) for k in ADJUST})


def adjust_json(adj: Optional[Dict[str, Any]]) -> Optional[str]:
    return json.dumps(adj, sort_keys=True) if adj else None


def adjust_load(text: Optional[str]) -> Dict[str, Any]:
    try:
        return clean_adjust(json.loads(text)) if text else {}
    except (ValueError, TypeError):
        return {}


def clean_intent(value: Any) -> Optional[str]:
    v = str(value or "").strip().lower()
    return v if v in INTENTS else None


def summary(res: Resolution, user_adjust: Optional[Dict[str, Any]] = None) -> List[Tuple[str, Any]]:
    """What is added on top of the profile, for the page: [("layer_height", 0.24), ("min_walls", 4), …]."""
    pay = res.as_payload(user_adjust)
    out: List[Tuple[str, Any]] = []
    for k, v in sorted((pay.get("set") or {}).items()):
        # On/off settings name the state in the key ("brim.off"), so each language words it its own way.
        out.append((f"{k}.{'on' if v else 'off'}", "") if k in ("enable_support", "brim") else (k, v))
    out += [("min_" + k, v) for k, v in sorted((pay.get("min") or {}).items())]
    return out
