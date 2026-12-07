"""Synthetic, sliced test files with the same structure as real files (no real model or customer data).

The structure is checked against real files from P1S (Bambu Studio) and CORE One L (PrusaSlicer 2.9.7).
"""
from __future__ import annotations

import io
import struct
import zipfile
import zlib
from pathlib import Path
from typing import List, Optional


def bambu_3mf(path: Path, *, model_id: str = "C12", nozzle: str = "0.6", filaments: List[str] = ("PETG",),
              plates: int = 1, gcode: bytes = b"; syntetisk\nG28\nM104 S250\n", with_model: bool = False,
              filament_tags: Optional[List[str]] = None) -> Path:
    """``with_model``: the model is included in 3D/Objects, as in files from Bambu Studio and OrcaSlicer (can be
    sliced again).
        ``filament_tags``: finished ``<filament …/>`` elements instead of those made from ``filaments``.
    """
    fil = "".join(filament_tags) if filament_tags is not None else "".join(
        f'<filament id="{i + 1}" type="{t}" color="#00AE42" used_g="1.0"/>' for i, t in enumerate(filaments))
    slice_info = (
        '<?xml version="1.0" encoding="UTF-8"?><config><plate>'
        '<metadata key="index" value="1"/>'
        f'<metadata key="printer_model_id" value="{model_id}"/>'
        f'<metadata key="nozzle_diameters" value="{nozzle}"/>'
        '<metadata key="prediction" value="600"/>'
        f"{fil}</plate></config>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Metadata/slice_info.config", slice_info)
        for n in range(1, plates + 1):
            z.writestr(f"Metadata/plate_{n}.gcode", gcode)
        z.writestr("3D/3dmodel.model", "<model/>")
        if with_model:
            z.writestr("3D/Objects/kube_1.model", '<model><resources><object id="1"><mesh><vertices>'
                       '<vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/><vertex x="0" y="10" z="0"/>'
                       '</vertices></mesh></object></resources></model>')
    return path


def _block(btype: int, data: bytes, params: bytes = b"\x00\x00", compress: bool = False, bad_crc: bool = False) -> bytes:
    if compress:
        comp = zlib.compress(data)
        hdr = struct.pack("<HHI", btype, 1, len(data)) + struct.pack("<I", len(comp))
        body = comp
    else:
        hdr = struct.pack("<HHI", btype, 0, len(data))
        body = data
    crc = zlib.crc32(hdr + params + body) & 0xFFFFFFFF
    if bad_crc:
        crc ^= 0xFFFFFFFF
    return hdr + params + body + struct.pack("<I", crc)


def bgcode(path: Path, *, model: str = "COREONE", nozzle: str = "0.4", filament: str = "PETG",
           truncate: Optional[int] = None, bad_crc: bool = False, used_g: Optional[str] = None) -> Path:
    out = io.BytesIO()
    out.write(b"GCDE" + struct.pack("<I", 1) + struct.pack("<H", 1))
    out.write(_block(0, b"Producer=PrusaSlicer 2.9.7\n"))
    meta = (f"printer_model={model}\nfilament_type={filament}\nnozzle_diameter={nozzle}\n"
            + (f"filament used [g]={used_g}\n" if used_g else "")
            + "estimated printing time (normal mode)=10m 5s\n").encode()
    out.write(_block(3, meta, bad_crc=bad_crc))
    out.write(_block(4, b"estimated printing time (normal mode)=10m 5s\n", compress=True))
    out.write(_block(1, b"G28\nM104 S250\n" * 50, compress=True))
    data = out.getvalue()
    if truncate:
        data = data[:-truncate]
    path.write_bytes(data)
    return path


def prusa_gcode(path: Path, *, model: str = "COREONE", nozzle: str = "0.4", filament: str = "PETG",
                m862: bool = True) -> Path:
    path.write_text(
        (f'M862.3 P "{model}"\n' if m862 else "") + "G28\nM104 S250\n"
        f"; filament_type = {filament}\n; nozzle_diameter = {nozzle}\n; printer_model = {model}\n",
        encoding="utf-8",
    )
    return path
