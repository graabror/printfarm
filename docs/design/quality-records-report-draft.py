"""Draft of the Quality record PDF report, built from simulated data with reportlab."""
import hashlib
import math
import random

from reportlab.lib.colors import HexColor, white, black
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader

FD = "/usr/share/fonts/truetype/dejavu/"
pdfmetrics.registerFont(TTFont("S", FD + "DejaVuSans.ttf"))
pdfmetrics.registerFont(TTFont("SB", FD + "DejaVuSans-Bold.ttf"))
pdfmetrics.registerFont(TTFont("M", FD + "DejaVuSansMono.ttf"))

OUT = "/tmp/qr/QA report - draft example.pdf"
W, H = A4
ML, MR = 14 * mm, 14 * mm
CW = W - ML - MR
INK, MUTED, LINE, SOFT = HexColor("#1d2329"), HexColor("#66707a"), HexColor("#c9ced3"), HexColor("#f2f4f6")
GREEN, GREEN_BG = HexColor("#1f7a3a"), HexColor("#e6f4ea")
C_NOZ, C_BED, C_CH = HexColor("#d1495b"), HexColor("#2e6fba"), HexColor("#7a8a2a")

# ---------------------------------------------------------------- simulated telemetry
random.seed(7)
T0 = 11 * 3600 + 9 * 60 + 40          # observed start 11:09:40
PRINT_AT = 7 * 60 + 40                # printing starts after heating + levelling
END = 3 * 3600 + 11 * 60 + 37         # FINISHED at 14:21:17
DT = 10
rows = []
n, b, c = 26.0, 24.5, 23.8
for t in range(0, END + 1, DT):
    nt = 0 if t < 60 else 140 if t < 200 else 250
    bt = 70
    n += (nt - n) * 0.16 if nt else 0
    b += (bt - b) * 0.09
    c += (36.5 - c) * 0.0045
    nn = n + (random.gauss(0, 0.45) if t > PRINT_AT else 0)
    bb = b + (random.gauss(0, 0.2) if t > PRINT_AT else 0)
    cc = c + random.gauss(0, 0.15)
    if 7020 <= t <= 7060:
        nn -= 4.6
    rows.append((t, nn, nt, bb, bt, cc))
pr = [r for r in rows if r[0] >= PRINT_AT]


def stats(idx, tgt_idx=None, band=5):
    v = [r[idx] for r in pr]
    out = [min(v), max(v), sum(v) / len(v)]
    if tgt_idx is not None:
        ok = [abs(r[idx] - r[tgt_idx]) <= band for r in pr]
        out.append(100 * sum(ok) / len(ok))
    return out


sn, sb, sc = stats(1, 2), stats(3, 4), stats(5)


def hms(s):
    return f"{int(s // 3600)}:{int(s % 3600 // 60):02d}:{int(s % 60):02d}"


def clock(s):
    s = int(s) % 86400
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


FILE_SHA = hashlib.sha256(b"bracket-v4 draft example").hexdigest()

# ---------------------------------------------------------------- drawing helpers
c = canvas.Canvas(OUT, pagesize=A4)
c.setTitle("Quality record QR-0042 - draft example")
c.setAuthor("printfarm (draft)")


def text(x, y, s, size=8.5, font="S", color=INK, align="l"):
    c.setFont(font, size)
    c.setFillColor(color)
    {"l": c.drawString, "r": c.drawRightString, "c": c.drawCentredString}[align](x, y, s)


def box(x, y, w, h, fill=None, stroke=LINE, r=2):
    c.setStrokeColor(stroke)
    c.setLineWidth(0.6)
    if fill is not None:
        c.setFillColor(fill)
    c.roundRect(x, y, w, h, r, stroke=1 if stroke else 0, fill=1 if fill is not None else 0)


def section(x, y, w, title):
    text(x, y, title.upper(), 7.6, "SB", MUTED)
    c.setStrokeColor(LINE)
    c.setLineWidth(0.6)
    c.line(x, y - 2.2 * mm, x + w, y - 2.2 * mm)
    return y - 6.2 * mm


def kv(x, y, w, pairs, kw=34 * mm, step=4.55 * mm, size=8.2):
    for k, v in pairs:
        text(x, y, k, size - 0.4, "S", MUTED)
        if isinstance(v, tuple):
            text(x + kw, y, v[0], size, v[1])
        else:
            text(x + kw, y, v, size)
        y -= step
    return y


def header(page, pages):
    c.setFillColor(INK)
    c.rect(0, H - 20 * mm, W, 20 * mm, stroke=0, fill=1)
    text(ML, H - 10.5 * mm, "Print qualification report", 15, "SB", white)
    text(ML, H - 16 * mm, "Quality record QR-0042  ·  report v1  ·  printfarm 1.0.13", 8.2, "S", HexColor("#c7d0d8"))
    text(W - MR, H - 10.5 * mm, "Farm name / site", 10, "SB", white, "r")
    text(W - MR, H - 16 * mm, "Generated 2026-12-09 15:04:12", 8.2, "S", HexColor("#c7d0d8"), "r")
    # footer
    c.setStrokeColor(LINE)
    c.line(ML, 13 * mm, W - MR, 13 * mm)
    text(ML, 9 * mm, "Folder: records/2026/12/2026-12-09_11-09-40_B07-2-3_bracket-v4  ·  raw data: raw/telemetry.csv, raw/status.jsonl, raw/events.jsonl", 6.8, "S", MUTED)
    text(W - MR, 9 * mm, f"Page {page} of {pages}", 6.8, "S", MUTED, "r")
    c.saveState()
    c.setFillColor(HexColor("#d9822b"))
    c.setFont("SB", 7)
    c.drawCentredString(W / 2, 4.5 * mm, "DRAFT EXAMPLE - simulated data, illustration instead of a camera photo")
    c.restoreState()


# ================================================================ PAGE 1
header(1, 2)
y = H - 27 * mm

# result banner
bh = 19 * mm
box(ML, y - bh, CW, bh, GREEN_BG, GREEN, 3)
c.setFillColor(GREEN)
c.roundRect(ML + 3 * mm, y - bh + 3.5 * mm, 36 * mm, bh - 7 * mm, 2, stroke=0, fill=1)
text(ML + 21 * mm, y - bh / 2 - 1.6 * mm, "APPROVED", 12.5, "SB", white, "c")
text(ML + 44 * mm, y - 6.5 * mm, "File qualified: bracket-v4.gcode.3mf", 11, "SB", GREEN)
text(ML + 44 * mm, y - 11.5 * mm, "for Bambu Lab P2S  ·  0.4 mm nozzle  ·  PETG HF (orange)  ·  Textured PEI plate  ·  plate 1 of 1", 7.9)
text(ML + 44 * mm, y - 15.8 * mm, "Print finished normally. Inspected 2026-12-09 15:02 by inspector.a. No defects found.", 8.0, "S", MUTED)
y -= bh + 5 * mm

# photo + side facts
pw = 112 * mm
ph = pw * 720 / 1280
y = section(ML, y, CW, "Finished print")
c.drawImage(ImageReader("/tmp/qr/photo-end.jpg"), ML, y - ph, pw, ph)
box(ML, y - ph, pw, ph, None)
text(ML, y - ph - 3.6 * mm, "Printer camera, end of print, 14:21:47 (30 s after FINISHED). File: photos/end.jpg", 7, "S", MUTED)
sx = ML + pw + 5 * mm
sw = CW - pw - 5 * mm
tw = 27 * mm
c.drawImage(ImageReader("/tmp/qr/thumbnail.png"), sx, y - tw, tw, tw)
box(sx, y - tw, tw, tw, None)
text(sx + tw + 2.5 * mm, y - 4 * mm, "Slicer preview", 7.6, "SB", MUTED)
text(sx + tw + 2.5 * mm, y - 8 * mm, "(expected result,", 7, "S", MUTED)
text(sx + tw + 2.5 * mm, y - 11.5 * mm, "from the file)", 7, "S", MUTED)
big = [("Print duration", hms(END - PRINT_AT), "printing only"),
       ("Total time", hms(END), "incl. heating"),
       ("Planned (slicer)", "3:05:00", "actual −0.6 %"),
       ("Filament (planned)", "61.4 g", "20.6 m, not measured")]
for i, (k, v, note) in enumerate(big):
    bx = sx + (i % 2) * (sw / 2)
    by = y - tw - 6 * mm - (i // 2) * 15 * mm
    text(bx, by, k, 7.2, "S", MUTED)
    text(bx, by - 5.6 * mm, v, 13, "SB")
    text(bx, by - 9.4 * mm, note, 6.6, "S", MUTED)
y = y - ph - 9 * mm

# two columns: sliced file / machine
colw = (CW - 6 * mm) / 2
y0 = y
yl = section(ML, y0, colw, "Sliced file")
yl = kv(ML, yl, colw, [
    ("File", "bracket-v4.gcode.3mf"),
    ("Size", "2 418 733 bytes"),
    ("SHA-256", (FILE_SHA[:32], "M")),
    ("", (FILE_SHA[32:], "M")),
    ("Copy in folder", "file/bracket-v4.gcode.3mf"),
    ("Hash file", "file/bracket-v4.gcode.3mf.sha256"),
    ("Archive", "Files › Customer A › Brackets (id 318)"),
    ("Sliced with", "Bambu Studio 02.09.01.70 *"),
    ("Process profile", "0.20mm Standard @BBL P2S"),
    ("Plate", "1 of 1 · Textured PEI Plate *"),
    ("Layers", "142 (0.20 mm)"),
    ("Sent by", "operator.b · 2026-12-09 11:08:52"),
    ("Project", "Customer A order 2611 › Bracket v4"),
])
xr = ML + colw + 6 * mm
yr = section(xr, y0, colw, "Machine")
yr = kv(xr, yr, colw, [
    ("Printer", "B07-2-3 (row B, rack 07, level 2, slot 3)"),
    ("Model", "Bambu Lab P2S"),
    ("Serial number", ("01P09A0000000042 (example)", "M")),
    ("Firmware", "01.03.00.00"),
    ("Nozzle", "0.4 mm · type not reported *"),
    ("Operating hours", "1 284.6 h → 1 287.8 h"),
    ("", ("counted by printfarm + start value", "S")),
    ("Feeder", "AMS 2 · slot 2"),
    ("Filament", "PETG HF · orange #EC7620"),
    ("Spool / lot", "L2611-0457 (entered at inspection)"),
    ("K value", "0.020"),
    ("Chamber sensor", "yes"),
    ("Door", "closed during the whole print"),
])
y = min(yl, yr) - 1 * mm
text(ML, y, "* From the file or printer once the parsers in design section 2.3 are added. Values marked so are shown only when known.", 6.6, "S", MUTED)
y -= 6 * mm

# temperature summary
y = section(ML, y, CW, "Temperatures while printing (11:17:20 – 14:21:17)")
cols = [ML, ML + 34 * mm, ML + 58 * mm, ML + 82 * mm, ML + 106 * mm, ML + 130 * mm, ML + 158 * mm]
hdr = ["", "Target", "Min", "Max", "Mean", "Within ±5 °C", "Largest drop"]
for x, h in zip(cols, hdr):
    text(x, y, h, 7.4, "SB", MUTED)
y -= 4.8 * mm
data = [("Nozzle", C_NOZ, "250 °C", sn, f"−{250 - sn[0]:.1f} °C (40 s)"),
        ("Bed", C_BED, "70 °C", sb, f"−{70 - sb[0]:.1f} °C"),
        ("Chamber", C_CH, "none", sc, "–")]
for name, col, tgt, st, drop in data:
    c.setFillColor(col)
    c.rect(ML, y - 0.3 * mm, 3 * mm, 2.6 * mm, stroke=0, fill=1)
    text(ML + 4.5 * mm, y, name, 8.2, "SB")
    text(cols[1], y, tgt, 8.2)
    text(cols[2], y, f"{st[0]:.1f} °C", 8.2)
    text(cols[3], y, f"{st[1]:.1f} °C", 8.2)
    text(cols[4], y, f"{st[2]:.1f} °C", 8.2)
    text(cols[5], y, f"{st[3]:.1f} %" if len(st) > 3 else "–", 8.2)
    text(cols[6], y, drop, 8.2)
    y -= 4.8 * mm
text(ML, y, "Graph of the whole print on page 2. Heating and levelling (11:09:40 – 11:17:20) are left out of these numbers but shown in the graph.", 6.8, "S", MUTED)
c.showPage()

# ================================================================ PAGE 2
header(2, 2)
y = H - 28 * mm
y = section(ML, y, CW, "Temperature from start to end of print")
gx, gw, gh = ML + 11 * mm, CW - 13 * mm, 72 * mm
gy = y - gh - 2 * mm
lo, hi = 0, 270
# phases
def X(t):
    return gx + gw * t / END
def Y(v):
    return gy + gh * (v - lo) / (hi - lo)
c.setFillColor(HexColor("#fbf1e2"))
c.rect(X(0), gy, X(PRINT_AT) - X(0), gh, stroke=0, fill=1)
# grid
c.setLineWidth(0.4)
for v in range(0, 271, 30):
    c.setStrokeColor(HexColor("#e4e7ea"))
    c.line(gx, Y(v), gx + gw, Y(v))
    text(gx - 1.5 * mm, Y(v) - 1, f"{v}", 6.6, "S", MUTED, "r")
text(gx - 9.5 * mm, gy + gh + 2 * mm, "°C", 6.8, "S", MUTED)
for m in range(0, END + 1, 15 * 60):
    c.setStrokeColor(HexColor("#e4e7ea"))
    c.line(X(m), gy, X(m), gy + gh)
    if m % 1800 == 0:
        text(X(m), gy - 3.6 * mm, clock(T0 + m)[:5], 6.6, "S", MUTED, "c")
c.setStrokeColor(LINE)
c.rect(gx, gy, gw, gh, stroke=1, fill=0)


def series(idx, col, width=1.0, dash=None):
    c.setStrokeColor(col)
    c.setLineWidth(width)
    c.setDash(*dash) if dash else c.setDash()
    p = c.beginPath()
    started = False
    for r in rows:
        v = r[idx]
        if v is None or (dash and v == 0):
            started = False
            continue
        if not started:
            p.moveTo(X(r[0]), Y(v))
            started = True
        else:
            p.lineTo(X(r[0]), Y(v))
    c.drawPath(p, stroke=1, fill=0)
    c.setDash()


series(2, C_NOZ, 0.6, (2, 1.5))
series(4, C_BED, 0.6, (2, 1.5))
series(1, C_NOZ, 1.0)
series(3, C_BED, 1.0)
series(5, C_CH, 1.0)
# markers
for t, label in ((PRINT_AT, "first layer"), (7020, f"nozzle −{250 - sn[0]:.1f} °C"), (END, "FINISHED")):
    c.setStrokeColor(HexColor("#444444"))
    c.setLineWidth(0.5)
    c.line(X(t), gy + gh, X(t), gy + gh + 2 * mm)
    text(X(t), gy + gh + 3 * mm, label, 6.2, "S", MUTED, "r" if t == END else "c")
# max/min markers on nozzle
pmax = max(pr, key=lambda r: r[1])
pmin = min(pr, key=lambda r: r[1])
for r, lab in ((pmax, f"max {r[1]:.1f}" if False else f"max {pmax[1]:.1f}"), (pmin, f"min {pmin[1]:.1f}")):
    c.setFillColor(C_NOZ)
    c.circle(X(r[0]), Y(r[1]), 0.9 * mm, stroke=0, fill=1)
    text(X(r[0]) + (-1.5 * mm if r[0] > END * 0.8 else 1.5 * mm), Y(r[1]) + (2 * mm if lab.startswith("max") else -4 * mm), lab + " °C", 6.4, "SB", C_NOZ, "r" if r[0] > END * 0.8 else "l")
# legend
ly = gy - 9 * mm
lx = gx
for name, col, dash in (("Nozzle", C_NOZ, None), ("Nozzle target", C_NOZ, (2, 1.5)), ("Bed", C_BED, None),
                        ("Bed target", C_BED, (2, 1.5)), ("Chamber", C_CH, None)):
    c.setStrokeColor(col)
    c.setLineWidth(1.2)
    c.setDash(*dash) if dash else c.setDash()
    c.line(lx, ly + 1, lx + 7 * mm, ly + 1)
    c.setDash()
    text(lx + 8.5 * mm, ly, name, 7.2)
    lx += 33 * mm
text(gx, ly - 4.5 * mm, f"Shaded: heating and bed levelling before the first layer.  {len(rows)} samples, one every {DT} s; a gap in a line means no data.", 6.6, "S", MUTED)
y = ly - 11 * mm

# small chart: progress + part fan
y = section(ML, y, CW, "Progress, layer and part fan")
sh = 22 * mm
sy = y - sh - 1 * mm
c.setStrokeColor(LINE)
c.rect(gx, sy, gw, sh, stroke=1, fill=0)
c.setStrokeColor(HexColor("#555555"))
c.setLineWidth(1)
p = c.beginPath()
p.moveTo(gx, sy)
for r in rows:
    t = r[0]
    prog = 0 if t < PRINT_AT else min(100, 100 * ((t - PRINT_AT) / (END - PRINT_AT)) ** 0.93)
    p.lineTo(X(t), sy + sh * prog / 100)
c.drawPath(p, stroke=1, fill=0)
c.setStrokeColor(HexColor("#4aa3a2"))
c.setLineWidth(0.7)
p = c.beginPath()
p.moveTo(gx, sy)
for r in rows:
    t = r[0]
    fan = 0 if t < PRINT_AT + 120 else (100 if 7020 <= t <= 7060 else 60)
    p.lineTo(X(t), sy + sh * fan / 100 * 0.98)
c.drawPath(p, stroke=1, fill=0)
for v in (0, 50, 100):
    text(gx - 1.5 * mm, sy + sh * v / 100 - 1, f"{v}%", 6.2, "S", MUTED, "r")
text(gx + 2 * mm, sy + sh - 4 * mm, "— progress (layer 1 → 142)", 6.6, "S", HexColor("#555555"))
text(gx + 45 * mm, sy + sh - 4 * mm, "— part fan %", 6.6, "S", HexColor("#2f8584"))
y = sy - 8 * mm

# events
y = section(ML, y, CW, "Events")
ev = [("11:08:52", "Sent to printer by operator.b (Quality record on)"),
      ("11:09:40", "Observed start: printer reports job bracket-v4_pf" + FILE_SHA[:8] + " (marker pf3a91c0d2)"),
      ("11:09:40", "Heating bed, auto bed levelling"),
      ("11:17:20", "Printing, layer 1"),
      ("11:23:40", "First-layer photo taken (photos/first-layer.jpg)"),
      ("13:06:40", f"Nozzle {250 - sn[0]:.1f} °C below target for 40 s (part fan 100 % on a bridge), inside the ±5 °C band"),
      ("14:21:17", "FINISHED · no errors or HMS codes during the print"),
      ("14:21:47", "End photo taken (photos/end.jpg)"),
      ("15:02:31", "Inspection: Approved by inspector.a")]
for t, s in ev:
    text(ML, y, t, 7.6, "M", MUTED)
    text(ML + 18 * mm, y, s, 7.6)
    y -= 4.1 * mm
y -= 3 * mm

# integrity
y = section(ML, y, CW, "Proof that this file was printed")
chk = [("The archived file and the copy in this folder have the same SHA-256", "file/…3mf.sha256"),
       ("The name sent to the printer carries the first 8 characters of that hash", "_pf" + FILE_SHA[:8]),
       ("The printer confirmed the transfer with the exact file size", "2 418 733 bytes"),
       ("The printer reported that file name and the job marker at the observed start", "pf3a91c0d2"),
       ("The plate's G-code MD5 was sent with the start command (Bambu)", "printer-side check *"),
       ("Every file in this folder is listed with its hash; the list's hash is in the database", "SHA256SUMS")]
for s, ref in chk:
    c.setFillColor(GREEN)
    text(ML, y, "✓", 8.4, "SB", GREEN)
    text(ML + 5 * mm, y, s, 7.8)
    text(W - MR, y, ref, 7.2, "M", MUTED, "r")
    y -= 4.4 * mm
y -= 3 * mm

# inspection
y = section(ML, y, CW, "Inspection")
y2 = kv(ML, y, CW, [("Verdict", ("Approved", "SB")),
                    ("Defects", "none"),
                    ("Note", "Clean surface, holes Ø 6.0 mm measured 5.95 / 5.97. Small zit on the upright seam, acceptable."),
                    ("Inspected by", "inspector.a (operator) · 2026-12-09 15:02:31")], kw=26 * mm, step=4.4 * mm, size=7.9)
c.setStrokeColor(LINE)
c.line(W - MR - 60 * mm, y2 + 1 * mm, W - MR, y2 + 1 * mm)
text(W - MR - 60 * mm, y2 - 2.6 * mm, "Signature (on paper, optional)", 6.6, "S", MUTED)
c.save()
print(OUT, len(rows), sn, sb, sc)
