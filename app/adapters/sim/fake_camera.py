"""A fake camera for the simulated printers: JPEG pictures for the live view, made without any image library.

Every 8 x 8 block of the picture has one colour, so a block needs only its DC coefficient and the JPEG is written
directly (baseline, YCbCr 4:4:4, the standard Huffman tables of ITU-T T.81 Annex K). The picture shows a print bed, a
part that grows with the print, a print head going back and forth, "SIM" and the time (24 h), so a viewer can see
that the picture moves. Drawn by printfarm itself; nothing third-party.
"""
from __future__ import annotations

import time
from typing import Dict, List, Optional, Sequence, Tuple

W, H = 80, 45  # blocks: 640 x 360 pixels
RGB = Tuple[int, int, int]

# ITU-T T.81 Annex K.3: the standard luminance tables (number of codes per length 1-16, then the symbols).
DC_BITS = (0, 1, 5, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0)
DC_VALS = tuple(range(12))
AC_BITS = (0, 2, 1, 3, 3, 2, 4, 3, 5, 5, 4, 4, 0, 0, 1, 0x7D)
AC_VALS = bytes.fromhex(
    "01020300041105122131410613516107227114328191a1082342b1c11552d1f02433627282090a161718191a25262728292a3435363738"
    "393a434445464748494a535455565758595a636465666768696a737475767778797a838485868788898a92939495969798999aa2a3a4a5"
    "a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9fa")

# 3 x 5 digits and letters, one block per dot.
FONT: Dict[str, Sequence[str]] = {
    "0": ("111", "101", "101", "101", "111"), "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"), "3": ("111", "001", "111", "001", "111"),
    "4": ("101", "101", "111", "001", "001"), "5": ("111", "100", "111", "001", "111"),
    "6": ("111", "100", "111", "101", "111"), "7": ("111", "001", "010", "010", "010"),
    "8": ("111", "101", "111", "101", "111"), "9": ("111", "101", "111", "001", "111"),
    ":": ("0", "1", "0", "1", "0"), "S": ("111", "100", "111", "001", "111"), "I": ("111", "010", "010", "010", "111"),
    "M": ("101", "111", "111", "101", "101"), " ": ("0", "0", "0", "0", "0"),
}

BG, BED, PART, HEAD, TEXT, DIM = (28, 31, 36), (74, 80, 89), (217, 130, 43), (138, 144, 153), (242, 242, 242), (90, 96, 104)


def _codes(bits: Sequence[int], vals: Sequence[int]) -> Dict[int, Tuple[int, int]]:
    """Canonical Huffman codes: symbol -> (code, length)."""
    out, code, k = {}, 0, 0
    for length in range(1, 17):
        for _ in range(bits[length - 1]):
            out[vals[k]] = (code, length)
            code += 1
            k += 1
        code <<= 1
    return out


DC_CODES = _codes(DC_BITS, DC_VALS)
EOB = _codes(AC_BITS, AC_VALS)[0x00]
Q_DC = 8  # with a DC quantiser of 8 the coefficient of a flat block is its level itself


def _header() -> bytes:
    def seg(marker: int, body: bytes) -> bytes:
        return bytes((0xFF, marker)) + (len(body) + 2).to_bytes(2, "big") + body

    app0 = seg(0xE0, b"JFIF\0\x01\x01\0\0\x01\0\x01\0\0")
    dqt = seg(0xDB, b"\0" + bytes([Q_DC] * 64))
    sof = seg(0xC0, b"\x08" + (H * 8).to_bytes(2, "big") + (W * 8).to_bytes(2, "big") + b"\x03"
              + b"\x01\x11\x00\x02\x11\x00\x03\x11\x00")
    dht = seg(0xC4, b"\x00" + bytes(DC_BITS) + bytes(DC_VALS) + b"\x10" + bytes(AC_BITS) + AC_VALS)
    sos = seg(0xDA, b"\x03\x01\x00\x02\x00\x03\x00\x00\x3f\x00")
    return b"\xff\xd8" + app0 + dqt + sof + dht + sos


HEADER = _header()


def encode(blocks: List[List[RGB]]) -> bytes:
    """A JPEG of W x H flat blocks (rows of RGB)."""
    acc, nbits = 0, 0
    out = bytearray()
    prev = [0, 0, 0]

    def put(code: int, length: int) -> None:
        nonlocal acc, nbits
        acc = (acc << length) | code
        nbits += length
        while nbits >= 8:
            nbits -= 8
            byte = (acc >> nbits) & 0xFF
            out.append(byte)
            if byte == 0xFF:
                out.append(0)
        acc &= (1 << nbits) - 1

    for row in blocks:
        for r, g, b in row:
            ycc = (0.299 * r + 0.587 * g + 0.114 * b - 128,
                   -0.168736 * r - 0.331264 * g + 0.5 * b,
                   0.5 * r - 0.418688 * g - 0.081312 * b)
            for c in range(3):
                level = int(round(ycc[c]))
                diff = level - prev[c]
                prev[c] = level
                size = abs(diff).bit_length()
                put(*DC_CODES[size])
                if size:
                    put(diff if diff > 0 else diff + (1 << size) - 1, size)
                put(*EOB)
    if nbits:
        put((1 << (8 - nbits)) - 1, 8 - nbits)
    return HEADER + bytes(out) + b"\xff\xd9"


def _text(img: List[List[RGB]], x: int, y: int, text: str, colour: RGB) -> None:
    for ch in text:
        glyph = FONT.get(ch, FONT[" "])
        for dy, line in enumerate(glyph):
            for dx, dot in enumerate(line):
                if dot == "1" and 0 <= y + dy < H and 0 <= x + dx < W:
                    img[y + dy][x + dx] = colour
        x += len(glyph[0]) + 1


def frame(now: Optional[float] = None, progress: Optional[float] = None) -> bytes:
    """One picture: the bed, the part (``progress`` 0-100, or growing with the clock), the head and the time."""
    now = time.time() if now is None else now
    img = [[BG] * W for _ in range(H)]
    for x in range(14, 66):
        img[34][x] = BED
    pct = (now / 3) % 100 if progress is None else max(0.0, min(100.0, progress))
    height = 1 + int(pct / 100 * 14)
    for y in range(34 - height, 34):
        for x in range(32, 48):
            img[y][x] = PART
    head_y = 34 - height - 4
    head_x = 20 + int(abs((now * 8) % 80 - 40) * 0.95)  # back and forth, about 2 s each way
    for y in range(max(0, head_y), head_y + 3):
        for x in range(head_x, head_x + 4):
            img[y][x] = HEAD
    for y in range(0, max(0, head_y)):
        img[y][head_x + 1] = DIM
    _text(img, 2, 2, "SIM", TEXT)
    _text(img, W - 2 - 31, H - 7, time.strftime("%H:%M:%S", time.localtime(now)), TEXT)
    return encode(img)
