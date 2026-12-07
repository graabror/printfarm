"""Reads what the builder needs from ELF files: architecture, SONAME, NEEDED and RUNPATH. Pure Python, no ldd.

Used to check that each library a binary in the slicer image asks for actually exists in the image.
"""
from __future__ import annotations

import io
import struct
from pathlib import Path
from typing import BinaryIO, Dict, List, Optional, Union

DT_NEEDED, DT_STRTAB, DT_SONAME, DT_RPATH, DT_RUNPATH = 1, 5, 14, 15, 29
PT_LOAD, PT_DYNAMIC, PT_INTERP = 1, 2, 3


def read(src: Union[Path, str, bytes, BinaryIO]) -> Optional[Dict[str, object]]:
    """``None`` for everything that is not 64-bit little-endian ELF. Otherwise machine, type and dynamic entries.
        ``src`` is a path, the file's content or an open file with seek.
    """
    if isinstance(src, (str, Path)):
        with open(src, "rb") as f:
            return _read(f)
    return _read(io.BytesIO(src) if isinstance(src, (bytes, bytearray)) else src)


def _read(f: BinaryIO) -> Optional[Dict[str, object]]:
    head = f.read(64)
    if len(head) < 64 or head[:4] != b"\x7fELF" or head[4] != 2 or head[5] != 1:
        return None
    e_type, machine = struct.unpack_from("<HH", head, 16)
    phoff, = struct.unpack_from("<Q", head, 32)
    phentsize, phnum = struct.unpack_from("<HH", head, 54)
    f.seek(phoff)
    ph = f.read(phentsize * phnum)
    loads, dyn, interp = [], None, None
    for i in range(phnum):
        p_type, _flags, off, vaddr, _paddr, filesz, _memsz, _align = struct.unpack_from("<IIQQQQQQ", ph, i * phentsize)
        if p_type == PT_LOAD:
            loads.append((vaddr, off, filesz))
        elif p_type == PT_DYNAMIC:
            dyn = (off, filesz)
        elif p_type == PT_INTERP:
            f.seek(off)
            interp = f.read(filesz).rstrip(b"\0").decode()
    info: Dict[str, object] = {"machine": machine, "type": e_type, "needed": [], "soname": None,
                               "runpath": [], "interp": interp}
    if dyn is None:
        return info
    f.seek(dyn[0])
    raw = f.read(dyn[1])
    entries = []
    for i in range(0, len(raw) - 15, 16):
        tag, val = struct.unpack_from("<qQ", raw, i)
        if tag == 0:
            break
        entries.append((tag, val))
    strtab = next((v for t, v in entries if t == DT_STRTAB), None)
    if strtab is None:
        return info
    # DT_STRTAB is a virtual address: find the file position through the LOAD segments
    base = next((off + strtab - va for va, off, sz in loads if va <= strtab < va + sz), None)
    if base is None:
        return info

    def string(at: int) -> str:
        f.seek(base + at)
        out = b""
        while True:
            chunk = f.read(256)
            if not chunk:
                break
            cut = chunk.find(b"\0")
            if cut >= 0:
                return (out + chunk[:cut]).decode("utf-8", "replace")
            out += chunk
        return out.decode("utf-8", "replace")

    needed: List[str] = []
    runpath: List[str] = []
    for tag, val in entries:
        if tag == DT_NEEDED:
            needed.append(string(val))
        elif tag == DT_SONAME:
            info["soname"] = string(val)
        elif tag in (DT_RPATH, DT_RUNPATH):
            runpath += [p for p in string(val).split(":") if p]
    info["needed"], info["runpath"] = needed, runpath
    return info
