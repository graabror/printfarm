"""Files in the archive for the demo simulator, so a print can be started from Files without slicing anything.

A fleet file (``config/demo-fleet.json``) may list them under ``"archive"``:

    {"name": "bracket_petg.gcode.3mf", "model": "P1S", "materials": ["PETG"], "minutes": 45, "objects": 4}

``objects`` (default 1) is the number of objects on the plate, which Statistics counts.

The files are made here, synthetic and small, with the structure the archive reads (the printer model key, the
nozzle, the materials and the time), and a coloured ball as the picture. They are added once, to an archive with
no files at all (none in the trash either), so a file someone deleted in the demo does not come back. Only for
simulated fleets: ``main.build_app`` calls this when ``PRINTFARM_SIM_FLEET`` is set.
"""
from __future__ import annotations

import json
import logging
import struct
import tempfile
import zipfile
import zlib
from pathlib import Path
from typing import Any, Dict, List

from app import models
from app.adapters.sim.printers import sim_png

log = logging.getLogger(__name__)
DEMO_USER = "demo"


def archive_entries(fleet_path: Path) -> List[Dict[str, Any]]:
    data = json.loads(Path(fleet_path).read_text(encoding="utf-8"))
    return list(data.get("archive") or [])


def write_demo_file(folder: Path, entry: Dict[str, Any]) -> Path:
    """One synthetic sliced file for ``entry``: a Bambu .gcode.3mf or a Prusa .bgcode, after the file name."""
    name = entry["name"]
    profile = models.profile(entry["model"])
    if profile is None:
        raise ValueError(f"unknown model in the demo archive: {entry['model']}")
    materials = list(entry.get("materials") or ["PETG"])
    minutes = int(entry.get("minutes", 30))
    objects = max(1, int(entry.get("objects", 1)))
    path = folder / name
    if name.endswith(".gcode.3mf"):
        sides = list(entry.get("sides") or []) if profile.nozzles >= 2 else []
        _bambu_3mf(path, profile.file_key, materials, minutes, sides, objects)
    elif name.endswith(".bgcode"):
        _bgcode(path, profile.file_key, materials[0], minutes, objects)
    else:
        raise ValueError(f"the demo archive makes .gcode.3mf and .bgcode files, not {name}")
    return path


def seed_archive(archive: Any, fleet_path: Path) -> int:
    """Add the fleet's demo files to an archive that has never had a file. Returns how many were added."""
    try:
        entries = archive_entries(fleet_path)
    except (OSError, ValueError) as exc:
        log.warning("Demo archive not read from %s: %s", fleet_path, exc)
        return 0
    if not entries or archive.db.one("SELECT COUNT(*) AS n FROM files")["n"]:
        return 0
    added = 0
    with tempfile.TemporaryDirectory(prefix="printfarm-demo-") as tmp:
        for entry in entries:
            try:
                archive.add(write_demo_file(Path(tmp), entry), entry["name"], DEMO_USER)
                added += 1
            except Exception as exc:  # noqa: BLE001  a demo file is a convenience: log it and go on
                log.warning("Demo file %s not added: %s", entry.get("name"), exc)
    log.info("Demo archive: %d files added", added)
    return added


def _bambu_3mf(path: Path, key: str, materials: List[str], minutes: int, sides: List[str] = (),
               objects: int = 1) -> None:
    """``sides`` ("left"/"right" per material) makes a file for two extruders, as Bambu Studio writes it for H2C:
    two nozzle diameters, ``filament_maps`` and a tool change for each filament in the G-code."""
    colours = ("#00AE42", "#F72323", "#1F6FEB", "#E5E5E5")
    sided = ""
    if sides:
        sided = ' tray_info_idx="GFL99" nozzle_diameter="0.40" volume_type="Standard"'
    fil = "".join(f'<filament id="{i + 1}" type="{m}" color="{colours[i % len(colours)]}" used_g="12.0"'
                  + (f'{sided} group_id="{i}"' if sides else "") + "/>"
                  for i, m in enumerate(materials))
    extra = ""
    if sides:
        maps = " ".join("1" if (sides[i] if i < len(sides) else "right") == "left" else "2"
                        for i in range(len(materials)))
        extra = f'<metadata key="filament_maps" value="{maps}"/>'
    info = ('<?xml version="1.0" encoding="UTF-8"?><config><plate><metadata key="index" value="1"/>'
            f'<metadata key="printer_model_id" value="{key}"/>'
            f'<metadata key="nozzle_diameters" value="{"0.4,0.4" if sides else "0.4"}"/>'
            f'<metadata key="prediction" value="{minutes * 60}"/>{extra}{fil}'
            + "".join(f'<object identify_id="{i + 1}" name="part {i + 1}" skipped="false"/>' for i in range(objects))
            + "</plate></config>")
    gcode = "; simulated demo file\nG28\n" + ("".join(f"T{i}\nG1 X10\n" for i in range(len(materials))) if sides else "")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Metadata/slice_info.config", info)
        z.writestr("Metadata/plate_1.gcode", gcode)
        z.writestr("Metadata/plate_1.png", sim_png(path.name, 128))
        z.writestr("3D/3dmodel.model", "<model/>")


def _block(btype: int, data: bytes, compress: bool = False) -> bytes:
    params = b"\x00\x00"
    if compress:
        body = zlib.compress(data)
        hdr = struct.pack("<HHI", btype, 1, len(data)) + struct.pack("<I", len(body))
    else:
        body = data
        hdr = struct.pack("<HHI", btype, 0, len(data))
    return hdr + params + body + struct.pack("<I", zlib.crc32(hdr + params + body) & 0xFFFFFFFF)


def _bgcode(path: Path, key: str, material: str, minutes: int, objects: int = 1) -> None:
    """Prusa's binary G-code with the blocks the archive reads: file, printer and print metadata, and G-code."""
    when = f"estimated printing time (normal mode)={minutes // 60}h {minutes % 60}m 0s\n"
    meta = f"printer_model={key}\nfilament_type={material}\nnozzle_diameter=0.4\nfilament used [g]=12.0\n{when}"
    meta += "objects_info=" + json.dumps({"objects": [{"name": f"part {i + 1}", "polygon": []}
                                                      for i in range(objects)]}) + "\n"
    path.write_bytes(b"GCDE" + struct.pack("<I", 1) + struct.pack("<H", 1)
                     + _block(0, b"Producer=printfarm demo\n") + _block(3, meta.encode())
                     + _block(4, when.encode(), compress=True) + _block(1, b"G28\n" * 20, compress=True))
