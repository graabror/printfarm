"""The category of an error code, for "Error types" on the Statistics page (docs/features/statistics.md).

No list of codes is kept by hand and nothing is fetched: the category comes from our own word rules on the English
text (the imported Bambu text, or the message PrusaLink and the simulator give), and, when there is no text, from
the module in the code itself. Checked against every English text in Bambu Studio's hms files (2026-12-21).

Bambu's module is the first byte of the code's first group (``HMS_0700_…``, ``PRINT_ERROR_07FF_…``):
03 motion controller (a mix: extruder, motors, heatbed, fans, spaghetti), 05 mainboard, 07 AMS (07F_ the external
spool), 12 AMS lite, 18 AMS-HT, 2A AMS 3H, 08 toolhead, 1A tool rack, 0C camera, Lidar and AI.

"Routine" (operator 2026-12-21) is not a fault: the prompts a printer gives when someone loads or changes filament
("Please observe the nozzle…", "Please feed filament into the PTFE tube…"), and a spool that ran out. It is shown
last and folded.
"""
from __future__ import annotations

import re
from typing import Optional, Tuple

ROUTINE = "routine"
OTHER = "other"
# The real fault categories, as the operator reads them. "routine" is not among them: it is always shown last.
CATEGORIES = ("filament", "ams", "extruder", "quality", "motion", "temperature", "camera", "plate", "system", OTHER)

# A prompt that asks the person at the printer to do the next step of loading or unloading. These come at every
# filament change, so a word like "broken" later in the text ("if this message persists, check for broken
# filament") does not make them a fault.
_PROMPT = re.compile(r"^\s*(?:please )?(?:observe the nozzle|feed (?:the )?filament into|pull (?:out )?the filament"
                     r"|pull the filament out|insert (?:the |new )?filament until|check (?:the )?nozzle\. select)", re.I)
# A spool that ran out: routine too, unless the text also tells of something that went wrong.
_RUN_OUT = re.compile(r"\b(?:has run out|ran out|run ?out|runout|been used up)\b", re.I)
_FAULT = re.compile(r"fail|abnormal|error|broken|stuck|tangle|jam|clog|overload|stall|time ?out|timed out|malfunction",
                    re.I)

# In order: the first that matches wins.
_RULES = (
    ("quality", re.compile(r"spaghetti|first layer|clump|\bblobs?\b|warp|foreign objects? (?:\w+ ){0,3}(?:on|detected)"
                           r"|air printing|defect|print quality|detached from the (?:build )?plate", re.I)),
    ("ams", re.compile(r"\bAMS\b")),
    ("filament", re.compile(r"\bfeed|\bload|unload|tangle|PTFE|buffer|spool|pull (?:out|back)|cutter|filament track",
                            re.I)),
    ("motion", re.compile(r"homing|\b[XYZ][- ]axis|step loss", re.I)),  # "check if the toolhead is stuck" is still motion
    ("extruder", re.compile(r"clog|extru|nozzle|hot ?end|tool ?head|DrawTool|PrintTool|\brack\b", re.I)),
    ("filament", re.compile(r"filament", re.I)),
    ("motion", re.compile(r"motor|\baxis|homing|step loss|\bbelt|force sensor|resonance|\bstall|slider|vibration"
                          r"|lead screw|encoder|obstructed while|\bjamm|resistance while|motion resistance", re.I)),
    ("system", re.compile(r"lost power|power (?:loss|failure|outage)", re.I)),
    ("plate", re.compile(r"(?<!air )\bdoor\b|top cover|\bwindow\b|\bplate\b|platform|paused by|pause command", re.I)),
    ("temperature", re.compile(r"temperat|\bheat(?:er|ers|ing)?\b|\bhot\b|\bfans?\b|cooling|thermal|chamber|\bdry",
                               re.I)),
    ("camera", re.compile(r"camera|lidar|live ?view|BirdsEye|time-?lapse", re.I)),
    ("system", re.compile(r"\bUSB\b|storage|SD card|firmware|upgrade|network|wi-?fi|\bcloud\b|power|voltage"
                          r"|main ?board|\bboard\b|cable|communication|connect|sensor|binding|chip", re.I)),
)

# Without an imported text (a new installation): the print errors we know to be routine, by their second group, for
# the spool holder (07F_, 12F_, 18F_) and an AMS (07__, 12__, 18__). Bambu's own texts for them, all models, 2026-12-21: observe the nozzle,
# feed or insert the filament, pull out the filament, the spool ran out or was used up (Kvalitet L2).
_ROUTINE_EXTERNAL = {"8003", "8006", "8007", "8011", "801A", "8030", "C003", "C006", "C008", "C009", "C00A"}
_ROUTINE_AMS = {"8011", "801A"}
# The same for the faults seen most on the live farm.
_KNOWN = {"0300_8003": "quality",  # spaghetti, AI print monitoring
          "0300_8046": "camera"}  # "Foreign object detect timeout": the camera check did not work (Kvalitet)
# HmsCatalog.families (what the codes next to one without text are about) → our category, the last guess.
_BY_FAMILY = {"camera": "camera", "lidar": "camera", "storage": "system", "ams": "ams", "nozzle": "extruder",
              "bed": "plate", "fan": "temperature", "filament": "filament", "motion": "motion", "door": "plate",
              "chamber": "temperature", "cutter": "filament", "network": "system", "power": "system",
              "firmware": "system"}

_MODULE = re.compile(r"(?:^|_)([0-9A-F]{4})(?:_|$)")
# When there is no text: the module alone. 07F_ is the external spool, not the AMS.
_BY_MODULE = {"03": None, "05": "system", "07": "ams", "12": "ams", "18": "ams", "2A": "ams", "08": "extruder",
              "1A": "extruder", "0C": "camera"}


def _group(code: str) -> str:
    """A Bambu code's first group ("0700" for HMS_0700_…), or "" for other codes."""
    m = _MODULE.search((code or "").upper())
    return m.group(1) if m else ""


def module(code: str) -> Optional[str]:
    """The first byte of a Bambu code's first group ("07" for HMS_0700_…), or None for other codes."""
    return _group(code)[:2] or None


def is_routine(text: str) -> bool:
    return bool(_PROMPT.search(text) or (_RUN_OUT.search(text) and not _FAULT.search(text)))


def category(code: str, text: Optional[str], families: Tuple[str, ...] = ()) -> str:
    """The category key (``stats.errcat.<key>``) of a code with its English text, if any. ``families``: for a code
    without text, what the codes next to it are about (HmsCatalog.families), tried before "other"."""
    t = (text or "").strip()
    g = _group(code)
    mod = g[:2]
    # 07FF, 07FE …, and the same on AMS lite (12F_) and AMS-HT (18F_): the spool holder, not an AMS (Kvalitet N)
    external = g[2:3] == "F" and mod in ("07", "12", "18")
    if t:
        if is_routine(t):
            return ROUTINE
        # A code from an AMS unit is about the AMS, whatever filament words it uses (failed to feed, tangled);
        # the external spool (07F_) and the toolhead follow the words.
        if mod in ("07", "12", "18", "2A") and not external:
            return "quality" if _RULES[0][1].search(t) else "ams"
        for name, rx in _RULES:  # a name may come twice: the plain word "filament" waits for the extruder
            if rx.search(t):
                return name
    up = (code or "").upper()
    second = up[len("PRINT_ERROR_") + 5:] if up.startswith("PRINT_ERROR_") else ""
    if (external and second in _ROUTINE_EXTERNAL) or (mod in ("07", "12", "18") and not external and second in _ROUTINE_AMS):
        return ROUTINE
    known = _KNOWN.get(f"{g}_{second}") if second else None
    if known:
        return known
    if external:
        return "filament"
    by_module = _BY_MODULE.get(mod)
    if by_module:
        return by_module
    return next((_BY_FAMILY[f] for f in families if f in _BY_FAMILY), OTHER)
