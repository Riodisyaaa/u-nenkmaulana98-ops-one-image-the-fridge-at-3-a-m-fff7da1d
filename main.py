#!/usr/bin/env python3
"""The Fridge at 3 A.M. - Midnight Spa.

Procedurally rasterises one 1024x1024 PNG with the standard library only:
inside a dark fridge, a tomato, a boiled egg and a broccoli floret soak in
a soup-pot hot tub with cucumber slices over their eyes, while a milk
carton holding a towel waits impatiently for its turn.  The clock says 3.
Rendered at 2x and box-downsampled for smooth edges.  Deterministic.
"""
import math
import os
import struct
import zlib

S = 2                      # supersample factor
W = H = 1024 * S
OUT_W = OUT_H = 1024

# ---------------------------------------------------------------- canvas
_BLEND_TABLES = {}


class Canvas:
    def __init__(self):
        self.px = bytearray(W * H * 3)

    def span(self, y, x1, x2, col, a=255):
        """Fill horizontal span (already in device pixels)."""
        if y < 0 or y >= H:
            return
        x1 = max(0, int(x1)); x2 = min(W - 1, int(x2))
        if x2 < x1:
            return
        base = (y * W + x1) * 3
        n = x2 - x1 + 1
        if a >= 255:
            self.px[base:base + n * 3] = bytes(col) * n
        elif a > 0:
            # Alpha blending is an affine map per channel, so a 256-byte
            # translation table per (colour, alpha) does it in C speed.
            key = (col, a)
            tables = _BLEND_TABLES.get(key)
            if tables is None:
                ia = 255 - a
                tables = tuple(
                    bytes((col[k] * a + v * ia) // 255 for v in range(256))
                    for k in range(3))
                _BLEND_TABLES[key] = tables
            px = self.px
            end = base + n * 3
            for k in range(3):
                px[base + k:end:3] = px[base + k:end:3].translate(tables[k])

    def rect(self, x, y, w, h, col, a=255):
        for yy in range(int(y * S), int((y + h) * S)):
            self.span(yy, x * S, (x + w) * S - 1, col, a)

    def vgrad(self, x, y, w, h, top, bot):
        for i in range(int(h * S)):
            t = i / max(1, int(h * S) - 1)
            col = tuple(int(top[k] + (bot[k] - top[k]) * t) for k in range(3))
            self.span(int(y * S) + i, x * S, (x + w) * S - 1, col)

    def ellipse(self, cx, cy, rx, ry, col, a=255):
        y0, y1 = int((cy - ry) * S), int((cy + ry) * S)
        for yy in range(y0, y1 + 1):
            t = ((yy / S) - cy) / ry
            if abs(t) >= 1:
                continue
            dx = rx * math.sqrt(1 - t * t)
            self.span(yy, (cx - dx) * S, (cx + dx) * S, col, a)

    def ring(self, cx, cy, rx, ry, thick, col, a=255):
        """Ellipse outline: outer ellipse minus inner, row by row."""
        y0, y1 = int((cy - ry) * S), int((cy + ry) * S)
        irx, iry = rx - thick, ry - thick
        for yy in range(y0, y1 + 1):
            t = ((yy / S) - cy) / ry
            if abs(t) >= 1:
                continue
            dx = rx * math.sqrt(1 - t * t)
            ti = ((yy / S) - cy) / iry if iry > 0 else 2
            if abs(ti) < 1:
                dxi = irx * math.sqrt(1 - ti * ti)
                self.span(yy, (cx - dx) * S, (cx - dxi) * S, col, a)
                self.span(yy, (cx + dxi) * S, (cx + dx) * S, col, a)
            else:
                self.span(yy, (cx - dx) * S, (cx + dx) * S, col, a)

    def rrect(self, x, y, w, h, r, col, a=255):
        r = min(r, w / 2, h / 2)
        for yy in range(int(y * S), int((y + h) * S)):
            ly = yy / S - y
            if ly < r:
                dy = r - ly
                inset = r - math.sqrt(max(0.0, r * r - dy * dy))
            elif ly > h - r:
                dy = ly - (h - r)
                inset = r - math.sqrt(max(0.0, r * r - dy * dy))
            else:
                inset = 0
            self.span(yy, (x + inset) * S, (x + w - inset) * S, col, a)

    def poly(self, pts, col, a=255):
        ys = [p[1] for p in pts]
        y0, y1 = int(min(ys) * S), int(max(ys) * S)
        n = len(pts)
        for yy in range(y0, y1 + 1):
            y = yy / S
            xs = []
            for i in range(n):
                x1, yy1 = pts[i]
                x2, yy2 = pts[(i + 1) % n]
                if (yy1 <= y < yy2) or (yy2 <= y < yy1):
                    xs.append(x1 + (y - yy1) * (x2 - x1) / (yy2 - yy1))
            xs.sort()
            for i in range(0, len(xs) - 1, 2):
                self.span(yy, xs[i] * S, xs[i + 1] * S, col, a)

    def line(self, x1, y1, x2, y2, thick, col, a=255):
        r = thick / 2
        steps = max(2, int(math.hypot(x2 - x1, y2 - y1) * S / 2))
        for i in range(steps + 1):
            t = i / steps
            self.ellipse(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, r, r, col, a)

    def arc(self, cx, cy, rx, ry, a0, a1, thick, col, a=255):
        steps = max(8, int(abs(a1 - a0) * max(rx, ry) / 3))
        for i in range(steps + 1):
            t = a0 + (a1 - a0) * i / steps
            self.ellipse(cx + rx * math.cos(t), cy + ry * math.sin(t),
                         thick / 2, thick / 2, col, a)

    def glow(self, cx, cy, rx, ry, col, peak=90, layers=64):
        for i in range(layers, 0, -1):
            t = i / layers
            self.ellipse(cx, cy, rx * t, ry * t, col,
                         max(1, int(peak * 2.4 * (1 - t) ** 0.8 / layers)))


def mix(c1, c2, t):
    return tuple(int(c1[k] + (c2[k] - c1[k]) * t) for k in range(3))


# ---------------------------------------------------------------- palette
INK      = (18, 28, 44)
WALL_T   = (38, 66, 96)
WALL_B   = (16, 34, 58)
WALL_SIDE = (22, 44, 70)
SHELF    = (150, 196, 224)
BULB     = (255, 226, 150)
WARM     = (255, 196, 96)
POT      = (16, 92, 102)
POT_D    = (10, 62, 74)
POT_L    = (34, 132, 140)
BROTH    = (244, 164, 74)
BROTH_L  = (255, 205, 118)
FOAM     = (255, 240, 214)
TOMATO   = (226, 58, 44)
TOMATO_D = (178, 38, 34)
LEAF     = (52, 156, 74)
LEAF_D   = (34, 116, 56)
EGG_W    = (252, 246, 232)
YOLK     = (250, 176, 44)
BROCCOLI = (58, 168, 84)
BROCCOLI_D = (38, 128, 64)
STALK    = (168, 216, 150)
CUKE     = (196, 232, 170)
CUKE_RIM = (44, 138, 72)
MILK     = (246, 250, 252)
MILK_BLUE = (64, 140, 220)
TOWEL    = (250, 150, 176)
TOWEL_D  = (226, 112, 146)
CHEEK    = (250, 140, 130)
DUCK     = (252, 204, 52)
DUCK_D   = (240, 170, 36)
BEAK     = (244, 128, 40)
DIM_JAR  = (70, 104, 132)
DIM_JAR2 = (54, 86, 112)
CLOCK_F  = (248, 250, 246)


def cucumber(c, cx, cy, r):
    c.ellipse(cx, cy, r, r, CUKE_RIM)
    c.ellipse(cx, cy, r * 0.82, r * 0.82, CUKE)
    c.ellipse(cx, cy, r * 0.45, r * 0.45, mix(CUKE, (255, 255, 255), 0.35))
    for ang in (0.5, 2.6, 4.7):
        c.ellipse(cx + r * 0.58 * math.cos(ang), cy + r * 0.58 * math.sin(ang),
                  r * 0.13, r * 0.2, mix(CUKE, CUKE_RIM, 0.35))


def bliss_mouth(c, cx, cy, w=26):
    c.arc(cx, cy, w, w * 0.72, math.radians(18), math.radians(162), 7, INK)


def steam(c, cx, cy, h=110, sway=26):
    # A faint thick curve: many low-alpha stamps build a soft wisp.
    pts = []
    for i in range(25):
        t = i / 24
        pts.append((cx + sway * math.sin(t * math.pi * 1.7), cy - h * t))
    for i in range(len(pts) - 1):
        c.line(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1],
               15, (235, 246, 255), 10)


def jar(c, x, y, w, h, col, lid):
    c.rrect(x, y, w, h, 12, col)
    c.rrect(x + 4, y - 14, w - 8, 18, 6, lid)
    c.rrect(x + 10, y + 16, w * 0.28, h - 40, 8, (255, 255, 255), 34)


def draw(c):
    # ---- fridge interior --------------------------------------------
    c.vgrad(0, 0, 1024, 1024, (6, 12, 24), (4, 8, 18))
    # inner cavity
    c.rrect(56, 40, 912, 944, 34, WALL_B)
    c.vgrad(72, 56, 880, 912, WALL_T, WALL_B)
    # side walls (perspective shading)
    c.poly([(72, 56), (150, 110), (150, 918), (72, 968)], WALL_SIDE)
    c.poly([(952, 56), (874, 110), (874, 918), (952, 968)], WALL_SIDE)
    c.poly([(72, 56), (952, 56), (874, 110), (150, 110)], mix(WALL_T, (255, 255, 255), 0.08))
    # cold rim light on frame
    c.rrect(56, 40, 912, 944, 34, (120, 190, 235), 0)  # no-op keeps order clear

    # bulb glow first (behind everything in cavity)
    c.glow(512, 128, 560, 430, WARM, peak=205)
    c.glow(512, 560, 470, 360, WARM, peak=85)

    # ---- background shelf with dim jars ------------------------------
    c.rect(150, 316, 724, 10, SHELF, 130)
    c.rect(150, 326, 724, 5, (10, 24, 42), 120)
    jar(c, 176, 216, 74, 100, DIM_JAR, (96, 128, 152))
    jar(c, 268, 240, 58, 76, DIM_JAR2, (80, 110, 136))
    # bottle silhouettes right of clock area / left
    c.rrect(348, 232, 44, 84, 12, (46, 92, 88))
    c.rect(362, 206, 16, 30, (46, 92, 88))
    c.rrect(356, 250, 12, 52, 6, (255, 255, 255), 30)
    jar(c, 640, 228, 66, 88, DIM_JAR2, (84, 112, 138))
    # a sleepy pickle jar: two pickle silhouettes
    c.ellipse(209, 272, 15, 34, (66, 128, 84), 170)
    c.ellipse(238, 278, 14, 30, (58, 114, 76), 170)

    # ---- clock: 3:00 --------------------------------------------------
    cx, cy, cr = 812, 196, 74
    c.ellipse(cx + 5, cy + 8, cr, cr, (0, 0, 0), 90)
    c.ellipse(cx, cy, cr, cr, (28, 52, 80))
    c.ellipse(cx, cy, cr - 9, cr - 9, CLOCK_F)
    for k in range(12):
        ang = k * math.pi / 6
        big = (k % 3 == 0)
        r1 = cr - (26 if big else 20)
        c.line(cx + r1 * math.sin(ang), cy - r1 * math.cos(ang),
               cx + (cr - 14) * math.sin(ang), cy - (cr - 14) * math.cos(ang),
               7 if big else 4, INK)
    c.line(cx, cy, cx, cy - 46, 9, INK)          # minute hand up
    c.line(cx, cy, cx + 38, cy, 11, INK)         # hour hand at 3
    c.ellipse(cx, cy, 8, 8, TOMATO)

    # ---- bulb ---------------------------------------------------------
    c.rect(500, 56, 24, 34, (30, 50, 76))
    c.rrect(462, 56, 100, 26, 10, (30, 50, 76))
    c.ellipse(512, 116, 44, 40, BULB)
    c.ellipse(512, 116, 30, 27, (255, 244, 200))
    c.ellipse(498, 102, 13, 10, (255, 255, 255), 220)
    c.arc(512, 116, 44, 40, math.radians(15), math.radians(165), 5, WARM, 160)
    c.poly([(493, 72), (531, 72), (523, 98), (501, 98)], (44, 66, 92))

    # ---- main shelf ---------------------------------------------------
    c.rect(120, 836, 784, 14, SHELF, 170)
    c.rect(120, 850, 784, 8, (8, 20, 38), 160)
    # crisper drawer below
    c.rrect(190, 884, 644, 72, 16, (30, 58, 88), 190)
    c.rrect(430, 902, 164, 14, 7, (120, 170, 205), 150)
    for gx in (270, 330, 690, 745):
        c.ellipse(gx, 932, 34, 20, (44, 104, 72), 110)

    # soft shadows on shelf
    c.ellipse(450, 842, 300, 22, (0, 0, 0), 110)
    c.ellipse(852, 842, 86, 16, (0, 0, 0), 110)

    # ================= characters (behind pot front) ==================
    # --- tomato (left) ---
    tx, ty = 300, 512
    c.ellipse(tx, ty, 104, 98, TOMATO)
    c.ellipse(tx, ty + 34, 104, 66, TOMATO_D, 90)       # lower shading
    c.ellipse(tx - 42, ty - 48, 34, 22, (255, 255, 255), 70)
    # stem + leaves
    c.line(tx, ty - 92, tx + 6, ty - 122, 13, LEAF_D)
    for dx, dy, rx in ((-46, -88, 40), (0, -98, 44), (46, -88, 40)):
        c.ellipse(tx + dx, ty + dy, rx, 17, LEAF)
    cucumber(c, tx - 40, ty - 14, 31)
    cucumber(c, tx + 40, ty - 14, 31)
    bliss_mouth(c, tx, ty + 26, 27)
    c.ellipse(tx - 68, ty + 30, 17, 11, CHEEK, 170)
    c.ellipse(tx + 68, ty + 30, 17, 11, CHEEK, 170)

    # --- boiled egg (centre) ---
    ex, ey = 478, 506
    c.ellipse(ex, ey, 88, 104, EGG_W)
    c.ellipse(ex, ey + 44, 88, 62, mix(EGG_W, (190, 170, 140), 0.45), 110)
    c.ellipse(ex - 36, ey - 58, 26, 17, (255, 255, 255), 150)
    c.ellipse(ex, ey - 6, 56, 56, YOLK)
    c.ellipse(ex - 18, ey - 28, 18, 12, (255, 255, 255), 110)
    cucumber(c, ex - 27, ey - 18, 25)
    cucumber(c, ex + 27, ey - 18, 25)
    bliss_mouth(c, ex, ey + 14, 21)

    # --- broccoli (right of pot) ---
    bx, by = 652, 512
    c.poly([(bx - 34, by + 118), (bx + 34, by + 118),
            (bx + 20, by + 6), (bx - 20, by + 6)], STALK)
    for dx, dy, r in ((-62, -18, 52), (62, -18, 52), (-34, -62, 56),
                       (34, -62, 56), (0, -84, 60), (-70, 22, 42),
                       (70, 22, 42), (0, -26, 62)):
        c.ellipse(bx + dx, by + dy, r, r * 0.92, BROCCOLI_D)
    for dx, dy, r in ((-52, -34, 44), (52, -34, 44), (0, -78, 52),
                       (-24, -52, 46), (24, -52, 46), (0, -30, 52)):
        c.ellipse(bx + dx, by + dy, r, r * 0.9, BROCCOLI)
    for dx, dy in ((-58, -58), (-14, -96), (38, -84), (66, -40), (-80, -8), (10, -48)):
        c.ellipse(bx + dx, by + dy, 9, 7, mix(BROCCOLI, (255, 255, 255), 0.4), 170)
    cucumber(c, bx - 33, by - 8, 27)
    cucumber(c, bx + 33, by - 8, 27)
    bliss_mouth(c, bx, by + 24, 23)

    # steam wisps curling up beside the bathers
    steam(c, 196, 596, 168, 22)
    steam(c, 478, 392, 64, 20)
    steam(c, 756, 596, 168, 22)

    # ================= pot hot tub ====================================
    # handles
    c.ring(158, 690, 34, 30, 15, POT_D)
    c.ring(742, 690, 34, 30, 15, POT_D)
    # body
    c.poly([(178, 632), (722, 632), (692, 812), (208, 812)], POT)
    c.ellipse(450, 812, 242, 30, POT)
    c.poly([(178, 632), (300, 632), (286, 812), (208, 812)], POT_L, 120)
    c.poly([(640, 632), (722, 632), (692, 812), (624, 812)], POT_D, 130)
    # broth surface
    c.ellipse(450, 632, 272, 62, POT_D)
    c.ellipse(450, 626, 262, 56, BROTH)
    c.ellipse(450, 618, 226, 42, BROTH_L, 150)
    # foam + bubbles around bathers
    foam = [(232, 640, 26), (300, 656, 32), (372, 642, 24), (428, 660, 30),
            (500, 644, 26), (566, 658, 30), (640, 642, 26), (692, 652, 22),
            (262, 618, 18), (540, 616, 18), (616, 620, 16), (356, 616, 16)]
    for fx, fy, fr in foam:
        c.ellipse(fx, fy, fr, fr * 0.62, FOAM, 235)
    for fx, fy, fr in [(300, 636, 12), (478, 640, 13), (652, 636, 11),
                       (404, 624, 9), (588, 626, 9)]:
        c.ring(fx, fy, fr, fr * 0.8, 4, (255, 255, 255), 220)
    # pot rim front lip
    c.arc(450, 632, 272, 62, math.radians(4), math.radians(176), 13, POT_L)
    # rubber duck bobbing in front
    dx, dy = 450, 676
    c.ellipse(dx, dy + 12, 46, 30, DUCK)
    c.ellipse(dx + 30, dy - 18, 27, 27, DUCK)
    c.poly([(dx - 44, dy + 2), (dx - 66, dy - 18), (dx - 30, dy - 8)], DUCK_D)
    c.ellipse(dx + 54, dy - 12, 17, 10, BEAK)
    c.ellipse(dx + 38, dy - 26, 5, 6, INK)
    c.arc(dx - 2, dy + 8, 24, 15, math.radians(10), math.radians(150), 6, DUCK_D)

    # towel draped over pot front (left) + cucumber slices on rim
    c.rrect(252, 688, 92, 118, 14, TOWEL)
    c.rrect(252, 688, 92, 26, 12, TOWEL_D)
    c.rect(252, 772, 92, 12, TOWEL_D)
    c.rect(272, 714, 10, 92, TOWEL_D, 130)

    # ================= milk carton, waiting ===========================
    mx = 852
    # foot-tap motion arcs (shoes drawn after the body, below)
    for r in (26, 42):
        c.arc(mx + 58, 830, r, r * 0.55, math.radians(-70), math.radians(30),
              6, (170, 215, 245), 200)
    # body + gable top
    c.rrect(mx - 62, 560, 124, 262, 10, MILK)
    c.poly([(mx - 62, 562), (mx + 62, 562), (mx + 30, 500), (mx - 30, 500)],
           mix(MILK, MILK_BLUE, 0.18))
    c.rrect(mx - 30, 486, 60, 20, 7, MILK_BLUE)
    c.rect(mx - 62, 742, 124, 80, MILK_BLUE)
    c.ellipse(mx, 782, 22, 22, MILK)
    c.ellipse(mx, 782, 12, 12, MILK_BLUE)
    # impatient face, eyes glancing at the pot
    c.ellipse(mx - 30, 612, 8, 11, INK)
    c.ellipse(mx + 22, 612, 8, 11, INK)
    c.ellipse(mx - 33, 608, 3, 4, (255, 255, 255))
    c.ellipse(mx + 19, 608, 3, 4, (255, 255, 255))
    c.line(mx - 46, 588, mx - 16, 596, 8, INK)   # raised brows
    c.line(mx + 38, 588, mx + 8, 596, 8, INK)
    c.line(mx - 16, 652, mx + 14, 646, 7, INK)   # flat unimpressed mouth
    # arms holding a folded towel in front, shoes below (one tapping)
    c.line(mx - 58, 664, mx - 52, 712, 17, MILK)
    c.line(mx + 58, 664, mx + 52, 712, 17, MILK)
    c.rrect(mx - 52, 694, 104, 60, 12, TOWEL)
    c.rrect(mx - 52, 694, 104, 20, 10, TOWEL_D)
    c.rect(mx - 52, 730, 104, 9, TOWEL_D, 160)
    c.ellipse(mx - 52, 716, 13, 12, MILK)
    c.ellipse(mx + 52, 716, 13, 12, MILK)
    c.ellipse(mx - 36, 830, 27, 11, (52, 64, 84))
    c.ellipse(mx + 40, 818, 27, 11, (52, 64, 84))

    # fridge door handle on the right edge
    c.rrect(928, 352, 13, 210, 6, (150, 196, 224), 150)
    c.rrect(928, 352, 5, 210, 2, (230, 246, 255), 150)

    # ---- atmosphere ---------------------------------------------------
    c.glow(512, 150, 380, 260, WARM, peak=95)
    # cold mist low in the fridge
    for mx2, my2, mr in ((250, 888, 190), (560, 904, 230), (820, 890, 170)):
        c.ellipse(mx2, my2, mr, 34, (170, 215, 250), 15)
    # vignette edges
    for i in range(26):
        a = int(120 * (1 - i / 26))
        c.rect(0, i * 2, 1024, 2, (2, 6, 14), a // 2)
        c.rect(0, 1022 - i * 2, 1024, 2, (2, 6, 14), a // 2)
        c.rect(i * 2, 0, 2, 1024, (2, 6, 14), a // 2)
        c.rect(1022 - i * 2, 0, 2, 1024, (2, 6, 14), a // 2)


# ---------------------------------------------------------------- output
def downsample(px):
    out = bytearray(OUT_W * OUT_H * 3)
    stride = W * 3
    for y in range(OUT_H):
        r0 = (2 * y) * stride
        r1 = r0 + stride
        o = y * OUT_W * 3
        for x in range(OUT_W):
            i0 = r0 + x * 6
            i1 = r1 + x * 6
            out[o] = (px[i0] + px[i0 + 3] + px[i1] + px[i1 + 3]) >> 2
            out[o + 1] = (px[i0 + 1] + px[i0 + 4] + px[i1 + 1] + px[i1 + 4]) >> 2
            out[o + 2] = (px[i0 + 2] + px[i0 + 5] + px[i1 + 2] + px[i1 + 5]) >> 2
            o += 3
    return bytes(out)


def png_bytes(rgb):
    raw = bytearray()
    row = OUT_W * 3
    for y in range(OUT_H):
        raw.append(0)
        raw += rgb[y * row:(y + 1) * row]

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", OUT_W, OUT_H, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) +
            chunk(b"IDAT", zlib.compress(bytes(raw), 9)) +
            chunk(b"IEND", b""))


def main():
    c = Canvas()
    draw(c)
    data = png_bytes(downsample(c.px))
    try:
        os.makedirs("/output", exist_ok=True)
        path = "/output/entry.png"
        with open(path, "wb") as f:
            f.write(data)
    except OSError:
        os.makedirs("output", exist_ok=True)
        path = os.path.join("output", "entry.png")
        with open(path, "wb") as f:
            f.write(data)
    print(path, len(data))


if __name__ == "__main__":
    main()
