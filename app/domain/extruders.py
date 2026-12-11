"""Two extruders (H2C, H2D): the file's nozzle per side against the printer's (docs/features/two-extruders.md).

The file says which extruder prints each filament (``side``) and with which nozzle (``nozzle`` diameter and
``volume`` flow type), read in app/files/profile.py. The printer reports the nozzle each extruder holds
(status ``nozzles``, with ``side``) and, on H2C, the nozzles in its rack (``nozzle_inventory``, positions
16–21), read in app/adapters/bambu/codec.py.

- Left extruder, and the right one without a rack: the mounted nozzle must have the file's diameter.
- Right extruder on H2C: the mounted nozzle or one in the rack; the printer swaps by itself, and its answer to
  the nozzle mapping before the start has the last word.
- A different flow type (Standard against High Flow) is a warning that can be sent anyway (the operator's
  choice 2026-12-11).

Pure functions, so they can be tested alone.
"""
from __future__ import annotations

from typing import Any, Iterable, List, Mapping, Optional, Sequence, Tuple

from app.i18n import Msg

TOLERANCE = 0.01
RACK_FIRST = 16  # rack positions on H2C: 16–21


def _same(a: Optional[float], b: Optional[float]) -> bool:
    return a is not None and b is not None and abs(float(a) - float(b)) <= TOLERANCE


def _side(s: str) -> Msg:
    return Msg(f"side.{s}")


def check_sides(filaments: Sequence[Mapping[str, Any]], nozzles: Optional[Iterable[Mapping[str, Any]]],
                inventory: Optional[Iterable[Mapping[str, Any]]]) -> Tuple[List[Msg], List[Msg]]:
    """(mismatch, unknown) for the sides the file uses. ``nozzles`` None means the printer has not reported
    them. A flow type that differs is in ``unknown`` (a warning: "Send anyway" overrides it).
    """
    mismatch: List[Msg] = []
    unknown: List[Msg] = []
    mounted = {n.get("side"): n for n in (nozzles or ()) if isinstance(n, Mapping) and n.get("side")}
    rack = [n for n in (inventory or ()) if isinstance(n, Mapping) and int(n.get("pos") or 0) >= RACK_FIRST]
    needs = {}  # (side, diameter, flow) once each
    for f in filaments:
        side = f.get("side")
        if side not in ("left", "right"):
            continue
        needs.setdefault((side, f.get("nozzle"), f.get("volume")), f)
    for (side, dia, flow) in sorted(needs, key=lambda k: (k[0], k[1] or 0, k[2] or "")):
        if dia is None:
            unknown.append(Msg("file.chk.no_nozzle"))
            continue
        here = mounted.get(side)
        candidates = ([here] if here else []) + (rack if side == "right" else [])
        if here is None or here.get("diameter") is None:
            if side == "right" and any(_same(n.get("diameter"), dia) for n in rack):
                candidates = rack
            else:
                unknown.append(Msg("file.chk.nozzle_side_unknown", side=_side(side).to_json()))
                continue
        fits = [n for n in candidates if _same(n.get("diameter"), dia)]
        if not fits:
            mismatch.append(Msg("file.chk.nozzle_side", side=_side(side).to_json(), file_nozzle=f"{dia:g}",
                                nozzle=f"{float(here['diameter']):g}" if here and here.get("diameter") else "-"))
            continue
        if flow and not any(n.get("flow") in (None, flow) for n in fits):
            unknown.append(Msg("file.chk.flow_side", side=_side(side).to_json(), file_flow=str(flow),
                               flow=str(fits[0].get("flow"))))
    return mismatch, unknown
