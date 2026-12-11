"""AMS slots as the app names them (``ams:N``), and the unit and slot the printer uses (X2D test, 2026-12-11).

A Bambu AMS, AMS 2 Pro or AMS lite has unit id 0–3 and four slots: ``ams:N`` with N = unit × 4 + slot, so 0–15.
An AMS HT has one slot and unit id 128–135 (the X2D recording has one AMS HT as unit 128): ``ams:N`` with
N = unit × 4, so 512, 516 … 540. The same rule for every Bambu model, so a key reads the same everywhere and
``ams_mapping2`` gets the unit and slot back with N // 4 and N % 4.

In the printer's own numbering of a slot (``tray_now`` and ``ams_mapping``) an AMS slot is unit × 4 + slot and an
AMS HT is its unit id (128–135), as Bambu Studio counts them. A start from an AMS HT is allowed untested, chosen by
the operator 2026-12-11 after the quality review: VERIFY on a printer with an AMS HT with a print from it.
"""
from __future__ import annotations

from typing import Optional, Tuple

HT_FIRST, HT_LAST = 128, 135  # AMS HT unit ids
AMS_LAST = 3  # four-slot units 0–3


def source(unit: Optional[int], slot: Optional[int]) -> Optional[str]:
    """``ams:N`` for a unit and slot the printer reports, or None for one the app does not know."""
    if unit is None or slot is None:
        return None
    if 0 <= unit <= AMS_LAST and 0 <= slot <= 3:
        return f"ams:{unit * 4 + slot}"
    if HT_FIRST <= unit <= HT_LAST and slot == 0:
        return f"ams:{unit * 4}"
    return None


def unit_slot(src: Optional[str]) -> Optional[Tuple[int, int]]:
    """The printer's unit and slot for ``ams:N``, or None when it is no AMS slot the app knows."""
    if not src or not src.startswith("ams:") or not src[4:].isdigit():
        return None
    n = int(src[4:])
    unit, slot = divmod(n, 4)
    return (unit, slot) if source(unit, slot) == src else None


def is_ht(src: Optional[str]) -> bool:
    us = unit_slot(src)
    return us is not None and us[0] >= HT_FIRST


def tray_id(src: str) -> int:
    """The slot in the printer's own numbering (``ams_mapping``): unit × 4 + slot, or the AMS HT's unit id."""
    us = unit_slot(src)
    if us is None:
        raise ValueError("Unknown slot")
    return us[0] if us[0] >= HT_FIRST else us[0] * 4 + us[1]


def from_tray_id(n: Optional[int]) -> Optional[str]:
    """``ams:N`` from the printer's own slot number (``tray_now``); None for none, the external spools and unknown."""
    if n is None:
        return None
    if 0 <= n <= 15:
        return f"ams:{n}"
    if HT_FIRST <= n <= HT_LAST:
        return f"ams:{n * 4}"
    return None


def label_parts(src: Optional[str]) -> Optional[Tuple[str, dict]]:
    """The text key and values that name the slot: ("feeder.ams", unit, slot) or ("feeder.ams_ht", n)."""
    us = unit_slot(src)
    if us is None:
        return None
    if us[0] >= HT_FIRST:
        return "feeder.ams_ht", {"n": us[0] - HT_FIRST + 1}
    return "feeder.ams", {"unit": us[0] + 1, "slot": us[1] + 1}


def unit_name(src: Optional[str]) -> Optional[Tuple[str, dict]]:
    """The text key and values that name the unit (the XL tile's rows): ("tile.spool.unit", n) or AMS HT n."""
    us = unit_slot(src)
    if us is None:
        return None
    if us[0] >= HT_FIRST:
        return "feeder.ams_ht", {"n": us[0] - HT_FIRST + 1}
    return "tile.spool.unit", {"n": us[0] + 1}


ALL = tuple(f"ams:{n}" for n in range(16)) + tuple(f"ams:{u * 4}" for u in range(HT_FIRST, HT_LAST + 1))
