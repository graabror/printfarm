"""Writes tests/fixtures/orca-profile-names.json: the process and filament profile names the slicing service lists
for every printer model the app supports (not read-only), for each nozzle OrcaSlicer has a printer profile for.

    python3 tests/fixtures/make_orca_names.py <OrcaSlicer source>/resources/profiles

Run it again when slicer.lock moves to another OrcaSlicer version. Names only; no profile content is copied.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "slicer")]

from app.domain.slicing import FILAMENT_MODEL, pick_printer  # noqa: E402
from app.models import PROFILES, READ_ONLY  # noqa: E402
from printfarm_slicer.profiles import ProfileIndex  # noqa: E402

NOZZLES = (0.2, 0.4, 0.6, 0.8)


def main(profiles: str) -> None:
    idx = ProfileIndex([Path(profiles)], vendors=["BBL", "Prusa"])
    machines = idx.names("machine")
    names: list = []
    pos: dict = {}

    def ids(items):
        out = []
        for n in items:
            if n not in pos:
                pos[n] = len(names)
                names.append(n)
            out.append(pos[n])
        return out
    types = {}
    for p in PROFILES:
        if p.support == READ_ONLY:
            continue
        for nz in NOZZLES:
            pr = pick_printer(machines, p.vendor, p.model, nz)
            if not pr:
                continue
            fils = idx.names("filament", printer=pr)
            if p.model in FILAMENT_MODEL:  # as filament_names() in the app
                alt = pick_printer(machines, p.vendor, FILAMENT_MODEL[p.model], nz)
                fils += [n for n in idx.names("filament", printer=alt) if n not in fils] if alt else []
            types[f"{p.model}|{nz:g}"] = {"vendor": p.vendor, "printer": pr,
                                          "process": ids(idx.names("process", printer=pr)), "filament": ids(fils)}
    out = {"source": "OrcaSlicer system profiles (BBL and Prusa) as the slicing service lists them per printer; "
                     "written by tests/fixtures/make_orca_names.py", "names": names, "types": types}
    (Path(__file__).parent / "orca-profile-names.json").write_text(
        json.dumps(out, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{len(types)} printer types, {len(names)} names")


if __name__ == "__main__":
    main(sys.argv[1])
