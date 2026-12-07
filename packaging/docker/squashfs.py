"""Unpacks a squashfs archive (4.0), for example the content of an AppImage, without FUSE, mksquashfs or Linux.

The format is described in squashfs-tools (``squashfs_fs.h``) and the Linux kernel's ``fs/squashfs``. Only
what we need for reading is included: regular files, folders and symbolic links. Device files, FIFOs and
extended attributes are skipped. The owner is not set (the image decides that itself), but the file
permissions are kept.

Compression: gzip (1) and xz (4) with the standard library, zstd (6) with ``compression.zstd`` from Python
3.14.

Usage:  python3.14 -I squashfs.py ARCHIVE TARGET_FOLDER    (AppImage: the starting point is found from the ELF header)
"""
from __future__ import annotations

import os
import struct
import sys
import zlib
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional, Tuple

MAGIC = 0x73717368
NO_FRAGMENT = 0xFFFFFFFF
META_MAX = 8192


def _decompressor(kind: int) -> Callable[[bytes], bytes]:
    if kind == 1:
        return zlib.decompress
    if kind == 4:
        import lzma
        return lzma.decompress
    if kind == 6:
        try:
            from compression import zstd  # Python 3.14
        except ImportError:
            raise SystemExit("squashfs with zstd requires Python 3.14 (compression.zstd)")
        return zstd.decompress
    raise SystemExit(f"unknown squashfs compression: {kind}")


def appimage_offset(data: bytes) -> int:
    """Where the squashfs part starts in an AppImage: right after the ELF file's section table."""
    if data[:4] != b"\x7fELF":
        return 0
    if data[4] == 2:  # 64-bit
        shoff, = struct.unpack_from("<Q", data, 0x28)
        shentsize, shnum = struct.unpack_from("<HH", data, 0x3A)
    else:
        shoff, = struct.unpack_from("<I", data, 0x20)
        shentsize, shnum = struct.unpack_from("<HH", data, 0x2E)
    return shoff + shentsize * shnum


class SquashFS:
    def __init__(self, data: bytes, offset: Optional[int] = None) -> None:
        self.base = appimage_offset(data) if offset is None else offset
        self.data = memoryview(data)[self.base:]
        (magic, self.inode_count, _mtime, self.block_size, self.frag_count, comp, _blog, _flags, _ids,
         major, _minor, self.root, self.bytes_used, _idt, _xattr, self.inode_table, self.dir_table,
         self.frag_table, _export) = struct.unpack_from("<IIIIIHHHHHHQQQQQQQQ", self.data, 0)
        if magic != MAGIC or major != 4:
            raise SystemExit(f"not squashfs 4.0 (magic {magic:#x}, version {major}) at position {self.base}")
        self.decompress = _decompressor(comp)
        self._meta: Dict[int, Tuple[bytes, int]] = {}
        self.fragments = self._fragments()

    # --- metadata ------------------------------------------------------------------------------------
    def _meta_block(self, pos: int) -> Tuple[bytes, int]:
        """Metadata block at an absolute position: (content, position of the next block)."""
        hit = self._meta.get(pos)
        if hit is None:
            header, = struct.unpack_from("<H", self.data, pos)
            size = header & 0x7FFF
            raw = bytes(self.data[pos + 2:pos + 2 + size])
            hit = (raw if header & 0x8000 else self.decompress(raw), pos + 2 + size)
            self._meta[pos] = hit
        return hit

    def read_meta(self, start: int, offset: int, length: int) -> Tuple[bytes, int, int]:
        """Read ``length`` bytes from metadata that starts in the block at ``start``, ``offset`` in.
                Also gives (block, offset) where the reading ended, so lists can be read further.
        """
        out = bytearray()
        while True:
            block, nxt = self._meta_block(start)
            take = block[offset:offset + length - len(out)]
            out += take
            offset += len(take)
            if len(out) >= length:
                return bytes(out), start, offset
            start, offset = nxt, 0

    def _fragments(self) -> List[Tuple[int, int]]:
        if not self.frag_count or self.frag_table == 0xFFFFFFFFFFFFFFFF:
            return []
        n_blocks = (self.frag_count * 16 + META_MAX - 1) // META_MAX
        ptrs = struct.unpack_from(f"<{n_blocks}Q", self.data, self.frag_table)
        raw = b"".join(self._meta_block(p)[0] for p in ptrs)
        return [struct.unpack_from("<QI", raw, i * 16) for i in range(self.frag_count)]

    # --- inoder --------------------------------------------------------------------------------------
    def inode(self, ref: int) -> Dict[str, object]:
        start, off = self.inode_table + (ref >> 16), ref & 0xFFFF
        head, start, off = self.read_meta(start, off, 16)
        kind, mode = struct.unpack_from("<HH", head, 0)
        node: Dict[str, object] = {"type": kind, "mode": mode & 0o7777}
        if kind == 1:  # mappe
            raw, _, _ = self.read_meta(start, off, 16)
            block, _links, size, boff, _parent = struct.unpack("<IIHHI", raw)
            node.update(kind="dir", block=block, offset=boff, size=size)
        elif kind == 8:  # utvidet mappe
            raw, _, _ = self.read_meta(start, off, 24)
            _links, size, block, _parent, _count, boff, _x = struct.unpack("<IIIIHHI", raw)
            node.update(kind="dir", block=block, offset=boff, size=size)
        elif kind in (2, 9):  # fil
            if kind == 2:
                raw, start, off = self.read_meta(start, off, 16)
                blocks_start, frag, frag_off, size = struct.unpack("<IIII", raw)
            else:
                raw, start, off = self.read_meta(start, off, 40)
                blocks_start, size, _sparse, _links, frag, frag_off, _x = struct.unpack("<QQQIIII", raw)
            n = size // self.block_size if frag != NO_FRAGMENT else (size + self.block_size - 1) // self.block_size
            sizes, _, _ = self.read_meta(start, off, 4 * n)
            node.update(kind="file", start=blocks_start, size=size, frag=frag, frag_off=frag_off,
                        blocks=struct.unpack(f"<{n}I", sizes))
        elif kind in (3, 10):  # symbolsk lenke
            raw, start, off = self.read_meta(start, off, 8)
            _links, tsize = struct.unpack("<II", raw)
            target, _, _ = self.read_meta(start, off, tsize)
            node.update(kind="symlink", target=target.decode("utf-8", "surrogateescape"))
        else:
            node.update(kind="other")
        return node

    def listdir(self, node: Dict[str, object]) -> Iterator[Tuple[str, int]]:
        """Name and inode reference for each entry in a folder."""
        remaining = int(node["size"]) - 3  # the size counts "." and ".."
        start, off = self.dir_table + int(node["block"]), int(node["offset"])
        while remaining > 0:
            raw, start, off = self.read_meta(start, off, 12)
            count, iblock, _inum = struct.unpack("<IIi", raw)
            remaining -= 12
            for _ in range(count + 1):
                raw, start, off = self.read_meta(start, off, 8)
                ioff, _delta, _kind, nsize = struct.unpack("<HhHH", raw)
                name, start, off = self.read_meta(start, off, nsize + 1)
                remaining -= 8 + nsize + 1
                yield name.decode("utf-8", "surrogateescape"), (iblock << 16) | ioff

    def read_file(self, node: Dict[str, object]) -> Iterator[bytes]:
        size, pos, left = int(node["size"]), int(node["start"]), int(node["size"])
        for entry in node["blocks"]:  # type: ignore[union-attr]
            length = entry & 0xFFFFFF
            want = min(self.block_size, left)
            if length == 0:  # hull
                chunk = b"\0" * want
            else:
                raw = bytes(self.data[pos:pos + length])
                chunk = raw if entry & 0x1000000 else self.decompress(raw)
                pos += length
            left -= len(chunk)
            yield chunk
        if node["frag"] != NO_FRAGMENT and left > 0:
            fstart, fsize = self.fragments[int(node["frag"])]
            length = fsize & 0xFFFFFF
            raw = bytes(self.data[fstart:fstart + length])
            block = raw if fsize & 0x1000000 else self.decompress(raw)
            off = int(node["frag_off"])
            yield block[off:off + left]
            left = 0
        if left:
            raise SystemExit(f"fil kortere enn oppgitt ({size} byte)")

    def walk(self, ref: Optional[int] = None, prefix: str = "") -> Iterator[Tuple[str, Dict[str, object]]]:
        node = self.inode(self.root if ref is None else ref)
        for name, child in sorted(self.listdir(node)):
            if name in (".", "..") or "/" in name:
                raise SystemExit(f"ugyldig navn i arkivet: {name!r}")
            path = f"{prefix}{name}"
            sub = self.inode(child)
            yield path, sub
            if sub["kind"] == "dir":
                yield from self.walk(child, path + "/")


def extract(image: Path, dest: Path) -> Dict[str, int]:
    fs = SquashFS(Path(image).read_bytes())
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    counts = {"files": 0, "dirs": 0, "symlinks": 0, "skipped": 0, "bytes": 0}
    dirs: List[Tuple[Path, int]] = []
    for rel, node in fs.walk():
        target = dest / rel
        if root not in target.resolve().parents and target.resolve() != root:
            # resolve() follows links; a link in the archive must never lead writing out of the target folder
            if not target.is_symlink():
                raise SystemExit(f"path outside the target folder: {rel}")
        kind = node["kind"]
        if kind == "dir":
            target.mkdir(exist_ok=True)
            dirs.append((target, int(node["mode"])))
            counts["dirs"] += 1
        elif kind == "file":
            with open(target, "wb") as f:
                for chunk in fs.read_file(node):
                    f.write(chunk)
                    counts["bytes"] += len(chunk)
            os.chmod(target, int(node["mode"]) & 0o777)
            counts["files"] += 1
        elif kind == "symlink":
            os.symlink(str(node["target"]), target)
            counts["symlinks"] += 1
        else:
            counts["skipped"] += 1
    for path, mode in reversed(dirs):
        os.chmod(path, (mode & 0o777) | 0o700)
    return counts


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__.rsplit("Bruk:", 1)[1].strip())
    print(extract(Path(sys.argv[1]), Path(sys.argv[2])))
