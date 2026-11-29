"""Procedural flat-illustration scenes for Hindi story reels.
No AI, no internet: every picture is drawn with Pillow from the story text."""
import math
import random
import re
import zlib

import numpy as np
from PIL import Image, ImageDraw

S, K = 1320, 2          # scene size, supersampling factor
INK = (40, 28, 22)


def mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def shade(c, f):
    return tuple(max(0, min(255, int(v * f))) for v in c[:3])


class Canvas:
    def __init__(self, w, h, bg=(0, 0, 0, 0)):
        self.w, self.h = w, h
        self.img = Image.new("RGBA", (int(w * K), int(h * K)), bg)
        self.d = ImageDraw.Draw(self.img)

    def _p(self, pts):
        return [(x * K, y * K) for x, y in pts]

    def rect(self, x0, y0, x1, y1, fill, line=INK, w=4, r=0):
        box = (x0 * K, y0 * K, x1 * K, y1 * K)
        lw = int(w * K) if line else 0
        if r:
            self.d.rounded_rectangle(box, radius=int(r * K), fill=fill, outline=line, width=lw)
        else:
            self.d.rectangle(box, fill=fill, outline=line, width=lw)

    def ell(self, x0, y0, x1, y1, fill, line=INK, w=4):
        self.d.ellipse((x0 * K, y0 * K, x1 * K, y1 * K), fill=fill, outline=line,
                       width=int(w * K) if line else 0)

    def poly(self, pts, fill, line=INK, w=4):
        p = self._p(pts)
        self.d.polygon(p, fill=fill)
        if line:
            self.d.line(p + [p[0]], fill=line, width=int(w * K), joint="curve")

    def line(self, pts, fill=INK, w=4):
        self.d.line(self._p(pts), fill=fill, width=int(w * K), joint="curve")

    def arc(self, box, a0, a1, fill=INK, w=4):
        self.d.arc((box[0] * K, box[1] * K, box[2] * K, box[3] * K), a0, a1, fill=fill, width=int(w * K))

    def chord(self, box, a0, a1, fill, line=INK, w=4):
        self.d.chord((box[0] * K, box[1] * K, box[2] * K, box[3] * K), a0, a1, fill=fill,
                     outline=line, width=int(w * K))

    def vgrad(self, y0, y1, top, bot):
        h = int((y1 - y0) * K)
        t = np.linspace(0, 1, h)[:, None, None]
        arr = np.array(top, float) + (np.array(bot, float) - np.array(top, float)) * t
        arr = np.repeat(arr, int(self.w * K), axis=1).astype("uint8")
        self.img.paste(Image.fromarray(arr, "RGB"), (0, int(y0 * K)))

    def glow(self, cx, cy, r, color, alpha=150):
        n = int(2 * r * K)
        yy, xx = np.mgrid[0:n, 0:n] - n / 2
        m = (alpha * np.exp(-((xx ** 2 + yy ** 2) / (r * K * 0.62) ** 2))).clip(0, 255).astype("uint8")
        self.img.paste(Image.new("RGB", (n, n), color), (int(cx * K - n / 2), int(cy * K - n / 2)),
                       Image.fromarray(m, "L"))

    def shadow(self, cx, cy, rx, ry, a=70):
        n = Image.new("L", (int(rx * 2 * K), int(ry * 2 * K)), 0)
        ImageDraw.Draw(n).ellipse((0, 0, n.width - 1, n.height - 1), fill=a)
        self.img.paste(Image.new("RGB", n.size, (30, 18, 10)), (int((cx - rx) * K), int((cy - ry) * K)), n)

    def paste(self, other, x, y):
        self.img.paste(other.img, (int(x * K), int(y * K)), other.img)

    def done(self):
        return self.img.resize((int(self.w), int(self.h)), Image.LANCZOS)


# ------------------------------------------------------------------ palettes
TIMES = {
    "day":     dict(sky=((126, 192, 230), (252, 236, 196)), ground=(208, 166, 104), wall=(226, 152, 100),
                    far=(140, 172, 160), tree=(92, 136, 88), light=1.0),
    "morning": dict(sky=((250, 206, 150), (255, 242, 208)), ground=(216, 172, 114), wall=(230, 160, 110),
                    far=(196, 174, 154), tree=(116, 150, 92), light=1.0),
    "dusk":    dict(sky=((84, 100, 156), (250, 176, 108)), ground=(182, 132, 86), wall=(208, 128, 88),
                    far=(104, 104, 138), tree=(70, 100, 78), light=0.92),
    "golden":  dict(sky=((236, 156, 96), (255, 226, 154)), ground=(200, 150, 94), wall=(224, 142, 92),
                    far=(160, 126, 112), tree=(92, 118, 74), light=1.0),
    "night":   dict(sky=((12, 18, 46), (64, 58, 108)), ground=(104, 78, 62), wall=(132, 92, 86),
                    far=(40, 46, 84), tree=(30, 56, 56), light=0.8),
}
KURTAS = [(232, 160, 52), (78, 118, 160), (186, 84, 62), (98, 146, 96), (150, 96, 150), (210, 120, 70)]
SKINS = [(238, 190, 144), (224, 172, 122), (206, 152, 106), (192, 136, 94)]
HAIR = (36, 26, 20)
GH = 830                      # horizon


def rng_of(*parts):
    return random.Random(zlib.crc32("|".join(map(str, parts)).encode()))


# ---------------------------------------------------------------- scenery bits
def sky(c, T, r, night):
    p = TIMES[T]
    c.vgrad(0, GH + 40, *p["sky"])
    if night:
        for _ in range(70):
            x, y, s_ = r.randint(0, S), r.randint(0, 520), r.choice([2, 2, 3, 4])
            c.ell(x - s_, y - s_, x + s_, y + s_, (255, 244, 210), line=None)
        mx, my = r.choice([260, 1020]), 230
        c.glow(mx, my, 220, (200, 210, 255), 120)
        c.ell(mx - 62, my - 62, mx + 62, my + 62, (250, 248, 232), line=None)
        c.ell(mx - 36, my - 70, mx + 62, my + 62, (12, 18, 46), line=None) if False else None
    else:
        sx, sy = r.choice([240, 1040]), r.randint(210, 300)
        c.glow(sx, sy, 330, (255, 226, 160), 150)
        c.ell(sx - 66, sy - 66, sx + 66, sy + 66, (255, 238, 176), line=None)
        cc = mix(p["sky"][1], (255, 255, 255), 0.55)
        for _ in range(3):
            x, y = r.randint(80, 1100), r.randint(110, 420)
            for dx, dy, w_, h_ in [(0, 0, 190, 54), (50, -26, 120, 56), (110, 4, 150, 46)]:
                c.ell(x + dx, y + dy, x + dx + w_, y + dy + h_, cc, line=None)
        for _ in range(3):
            x, y = r.randint(100, 1200), r.randint(120, 380)
            c.line([(x - 22, y + 8), (x, y - 8), (x + 22, y + 8)], fill=shade(INK, 1.3), w=4)


def hills(c, T, r, base=GH):
    p = TIMES[T]
    for k, col in enumerate([mix(p["far"], p["sky"][1], 0.35), p["far"]]):
        ph, amp = r.uniform(0, 6), 46 + 20 * (1 - k)
        pts = [(x, base - 70 + k * 36 - amp * math.sin(x / (210 + 60 * k) + ph)) for x in range(-20, S + 60, 30)]
        c.poly(pts + [(S + 40, base + 10), (-20, base + 10)], col, line=None)


def tree(c, x, gy, h, T, r, kind="round"):
    p = TIMES[T]
    tc = p["tree"]
    c.rect(x - h * 0.05, gy - h * 0.55, x + h * 0.05, gy, (104, 72, 50), w=3)
    if kind == "round":
        for dx, dy, rr in [(-0.2, -0.62, 0.26), (0.2, -0.64, 0.25), (0, -0.82, 0.3), (0, -0.58, 0.28)]:
            c.ell(x + (dx - rr) * h, gy + (dy - rr) * h, x + (dx + rr) * h, gy + (dy + rr) * h, tc, w=3)
        c.ell(x - 0.2 * h, gy - 1.0 * h, x + 0.08 * h, gy - 0.78 * h, shade(tc, 1.15), line=None)
    else:  # tall pointed
        for k in range(3):
            c.poly([(x, gy - h * (0.5 + 0.2 * k) - h * 0.32), (x - h * (0.3 - 0.06 * k), gy - h * (0.5 + 0.2 * k) + h * 0.16),
                    (x + h * (0.3 - 0.06 * k), gy - h * (0.5 + 0.2 * k) + h * 0.16)], tc, w=3)


def bush(c, x, gy, w, T):
    tc = shade(TIMES[T]["tree"], 0.9)
    for dx, dy, rr in [(-0.28, 0, 0.3), (0.28, 0, 0.3), (0, -0.14, 0.34)]:
        c.ell(x + (dx - rr) * w, gy + (dy - rr) * w * 0.8, x + (dx + rr) * w, gy + (dy + rr) * w * 0.8, tc, w=3)


def ground(c, T, r, top=GH):
    p = TIMES[T]
    c.vgrad(top, S, shade(p["ground"], 1.05), shade(p["ground"], 0.82))
    c.line([(0, top), (S, top)], fill=INK, w=4)
    for _ in range(26):
        x, y = r.randint(0, S), r.randint(top + 40, S - 20)
        c.ell(x, y, x + r.randint(10, 26), y + r.randint(5, 10), shade(p["ground"], 0.86), line=None)
    for _ in range(5):
        x, y = r.randint(40, S - 60), r.randint(top + 60, S - 60)
        c.ell(x, y, x + 34, y + 20, shade(p["ground"], 0.7), w=3)


def pot(c, x, gy, s=1.0, col=(176, 98, 58)):
    c.shadow(x, gy + 4, 40 * s, 9 * s, 60)
    c.ell(x - 38 * s, gy - 78 * s, x + 38 * s, gy, col, w=4)
    c.rect(x - 17 * s, gy - 98 * s, x + 17 * s, gy - 70 * s, shade(col, 0.9), w=4, r=5)
    c.ell(x - 22 * s, gy - 106 * s, x + 22 * s, gy - 92 * s, shade(col, 0.75), w=4)
    c.arc((x - 26 * s, gy - 66 * s, x + 26 * s, gy - 26 * s), 200, 340, fill=shade(col, 1.25), w=4)


def diya_glow(c, x, y, T):
    c.glow(x, y, 120 if T != "night" else 190, (255, 200, 90), 170 if T == "night" else 110)
    c.ell(x - 9, y - 16, x + 9, y + 4, (255, 214, 90), w=2)


def house(c, x, w, h, T, r, lit=False, door=True):
    p = TIMES[T]
    top = GH - h
    wall = p["wall"]
    c.rect(x, top, x + w, GH + 60, wall, w=5)
    # roof slab with scalloped edge
    c.poly([(x - 36, top - 52), (x + w + 36, top - 52), (x + w + 14, top + 8), (x - 14, top + 8)], (112, 74, 52), w=5)
    for i in range(int((w + 20) / 34)):
        c.arc((x - 6 + i * 34, top + 4, x + 28 + i * 34, top + 40), 0, 180, fill=INK, w=3)
    # wall texture
    for i in range(4):
        c.line([(x + 18, top + 70 + i * 70), (x + w - 18, top + 70 + i * 70)], fill=shade(wall, 0.88), w=3)
    if door:
        dx = x + w * 0.5 - 62
        c.rect(dx - 12, GH - 250, dx + 136, GH + 60, shade(wall, 1.12), w=4, r=10)
        c.rect(dx, GH - 238, dx + 124, GH + 60, (52, 36, 30), w=4, r=56)
        c.line([(dx + 62, GH - 230), (dx + 62, GH + 56)], fill=(36, 24, 20), w=3)
        c.rect(dx - 24, GH + 56, dx + 148, GH + 90, shade(p["ground"], 0.9), w=4)
    # window
    wx = x + 28 if door else x + w * 0.5 - 50
    c.rect(wx, top + 80, wx + 100, top + 190, (255, 220, 130) if lit else (60, 46, 40), w=4)
    if lit:
        c.glow(wx + 50, top + 135, 150, (255, 200, 100), 120)
        c.rect(wx, top + 80, wx + 100, top + 190, (255, 224, 140), w=4)
    for i in (1, 2):
        c.line([(wx + i * 33, top + 80), (wx + i * 33, top + 190)], fill=INK, w=4)
    c.line([(wx, top + 135), (wx + 100, top + 135)], fill=INK, w=3)
    # niche lamp
    nx = x + w - 70
    c.rect(nx, top + 150, nx + 46, top + 210, (60, 40, 32), w=3, r=18)
    diya_glow(c, nx + 23, top + 196, T)
    # wooden pillar
    c.rect(x + w - 26, top + 8, x + w - 2, GH + 60, (112, 76, 52), w=4)


def fence(c, x0, x1, gy, T):
    col = shade(TIMES[T]["wall"], 0.95)
    c.rect(x0, gy - 90, x1, gy - 60, col, w=3)
    c.rect(x0, gy - 90, x1, gy, col, w=4)
    for x in range(int(x0), int(x1), 120):
        c.rect(x, gy - 120, x + 18, gy, (112, 76, 52), w=3)


def stall(c, x, gy, w, col, T, goods="fruit"):
    c.rect(x + 12, gy - 250, x + 26, gy, (112, 76, 52), w=3)
    c.rect(x + w - 26, gy - 250, x + w - 12, gy, (112, 76, 52), w=3)
    n = 6
    for i in range(n):
        cc = col if i % 2 == 0 else (250, 240, 220)
        c.poly([(x + i * w / n, gy - 268), (x + (i + 1) * w / n, gy - 268), (x + (i + 1) * w / n, gy - 214),
                (x + (i + 0.5) * w / n, gy - 190), (x + i * w / n, gy - 214)], cc, w=3)
    c.rect(x, gy - 110, x + w, gy - 30, (150, 100, 66), w=4)
    c.rect(x - 8, gy - 124, x + w + 8, gy - 104, (176, 120, 80), w=4)
    for i in range(int(w / 40)):
        fx = x + 20 + i * 40
        c.ell(fx, gy - 156, fx + 34, gy - 122, [(236, 90, 60), (250, 190, 60), (110, 170, 80)][i % 3], w=3)


def temple(c, cx, gy, T):
    p = TIMES[T]
    st = mix(p["wall"], (250, 232, 200), 0.45)
    c.rect(cx - 230, gy - 40, cx + 230, gy + 40, shade(st, 0.9), w=4)
    c.rect(cx - 200, gy - 80, cx + 200, gy - 36, shade(st, 0.95), w=4)
    c.rect(cx - 170, gy - 330, cx + 170, gy - 76, st, w=5)
    for k in range(5):
        wdt = 190 - k * 34
        c.poly([(cx - wdt, gy - 330 - k * 56), (cx + wdt, gy - 330 - k * 56),
                (cx + wdt - 22, gy - 386 - k * 56), (cx - wdt + 22, gy - 386 - k * 56)], shade(st, 1.0 - 0.04 * k), w=4)
    topy = gy - 330 - 5 * 56
    c.poly([(cx - 40, topy), (cx + 40, topy), (cx, topy - 96)], shade(st, 0.92), w=4)
    c.ell(cx - 13, topy - 126, cx + 13, topy - 94, (240, 190, 70), w=3)
    c.line([(cx, topy - 126), (cx, topy - 190)], fill=INK, w=4)
    c.poly([(cx, topy - 190), (cx + 54, topy - 170), (cx, topy - 150)], (230, 90, 50), w=3)
    c.rect(cx - 62, gy - 250, cx + 62, gy - 76, (52, 36, 30), w=4, r=60)
    c.glow(cx, gy - 160, 110, (255, 196, 90), 110)
    diya_glow(c, cx, gy - 120, T)
    for i in range(7):
        gx = cx - 150 + i * 50
        c.ell(gx - 9, gy - 74 + 14 * math.sin(i * 0.9 + 1) , gx + 9, gy - 56 + 14 * math.sin(i * 0.9 + 1), (250, 150, 40), w=2)
    for bx in (cx - 112, cx + 112):
        c.line([(bx, gy - 250), (bx, gy - 220)], fill=INK, w=3)
        c.ell(bx - 14, gy - 222, bx + 14, gy - 190, (230, 180, 70), w=3)


def palace(c, T, r):
    p = TIMES[T]
    wall = mix(p["wall"], (240, 222, 190), 0.55)
    c.rect(0, 200, S, GH + 40, wall, line=None)
    for i in range(5):
        x = 40 + i * 270
        c.rect(x, 230, x + 58, GH + 40, shade(wall, 1.1), w=4)
        c.rect(x - 12, 218, x + 70, 250, (216, 170, 80), w=4)
        c.chord((x + 58, 200, x + 270, 440), 180, 360, (60, 40, 34), w=4)
    for i in range(4):
        x = 250 + i * 270 - 50
        c.poly([(x, 300), (x + 100, 300), (x + 80, 700), (x + 20, 700)], (176, 40, 52), w=4)
    c.rect(560, 540, 760, 760, (230, 180, 70), w=5, r=24)
    c.rect(590, 440, 730, 560, (240, 196, 90), w=5, r=40)
    c.glow(660, 640, 200, (255, 214, 110), 70)
    c.rect(0, GH + 40, S, S, shade(p["ground"], 1.1), line=None)
    for k in range(10):
        c.line([(0, GH + 40 + k * 55), (S, GH + 40 + k * 55)], fill=shade(p["ground"], 0.8), w=3)
    for k in range(-6, 9):
        c.line([(660 + k * 40, GH + 40), (660 + k * 150, S)], fill=shade(p["ground"], 0.8), w=3)
    c.line([(0, GH + 40), (S, GH + 40)], fill=INK, w=4)


def river(c, T, r):
    p = TIMES[T]
    wc = mix((90, 160, 190), p["sky"][1], 0.35)
    c.rect(0, GH - 20, S, 1060, wc, line=None)
    for k in range(9):
        y = GH + 20 + k * 38
        for x0 in range(-40, S, 170):
            xo = x0 + (k % 2) * 80
            c.arc((xo, y, xo + 90, y + 26), 200, 340, fill=mix(wc, (255, 255, 255), 0.55), w=4)
    c.line([(0, GH - 20), (S, GH - 20)], fill=INK, w=4)
    c.rect(0, 1040, S, S, shade(p["ground"], 1.1), line=None)
    c.vgrad(1040, S, shade(p["ground"], 1.08), shade(p["ground"], 0.84))
    c.line([(0, 1040), (S, 1040)], fill=INK, w=4)
    bx = r.choice([300, 880])
    c.poly([(bx - 140, GH + 70), (bx + 150, GH + 70), (bx + 100, GH + 135), (bx - 90, GH + 135)], (140, 90, 60), w=5)
    c.line([(bx, GH + 70), (bx, GH - 130)], fill=INK, w=5)
    c.poly([(bx + 6, GH - 124), (bx + 96, GH + 50), (bx + 6, GH + 50)], (250, 236, 210), w=4)
    for dx in (-60, 70):
        c.ell(bx + dx - 20, GH + 140, bx + dx + 40, GH + 156, mix(wc, (255, 255, 255), 0.4), line=None)


def field(c, T, r):
    p = TIMES[T]
    gc = mix((130, 170, 80), p["ground"], 0.25)
    c.vgrad(GH, S, shade(gc, 1.1), shade(gc, 0.8))
    c.line([(0, GH), (S, GH)], fill=INK, w=4)
    for k in range(8):
        y = GH + 40 + k * 60
        for x in range(-30 + (k % 2) * 30, S, 60):
            c.line([(x, y + 22), (x + 8, y - 10 - k * 2)], fill=shade(gc, 0.6), w=4)
            c.line([(x + 14, y + 22), (x + 8, y - 8 - k * 2)], fill=(214, 184, 70), w=3)
    hx = r.choice([160, 960])
    c.poly([(hx - 20, GH - 130), (hx + 190, GH - 130), (hx + 100, GH - 250)], (176, 138, 70), w=5)
    c.rect(hx, GH - 130, hx + 170, GH + 20, (196, 140, 96), w=5)
    c.rect(hx + 56, GH - 90, hx + 116, GH + 20, (52, 36, 30), w=4, r=26)


def forest_back(c, T, r):
    p = TIMES[T]
    for k in range(7):
        x = 60 + k * 200 + r.randint(-40, 40)
        tree(c, x, GH + 10, 420, T, r, kind="round" if k % 2 else "tall")
    c.rect(0, GH + 10, S, S, shade(mix(p["tree"], p["ground"], 0.55), 1.0), line=None)
    c.vgrad(GH + 10, S, shade(mix(p["tree"], p["ground"], 0.5), 1.05), shade(mix(p["tree"], p["ground"], 0.5), 0.8))
    c.line([(0, GH + 10), (S, GH + 10)], fill=INK, w=4)
    c.poly([(560, GH + 10), (760, GH + 10), (980, S), (260, S)], shade(p["ground"], 1.0), line=None)


# ---------------------------------------------------------------------- props
def prop_draw(c, kind, x, y, s=1.0):
    """Draw a prop centred at (x, y) (y = roughly its centre)."""
    if kind == "plate":
        c.ell(x - 40 * s, y - 6 * s, x + 40 * s, y + 18 * s, (206, 168, 110), w=3)
        c.ell(x - 24 * s, y - 16 * s, x + 24 * s, y + 8 * s, (242, 206, 134), w=3)
        c.arc((x - 12 * s, y - 12 * s, x + 12 * s, y + 4 * s), 200, 340, fill=(206, 150, 80), w=3)
    elif kind == "pot":
        pot(c, x, y + 44 * s, 0.62 * s)
    elif kind == "flower":
        c.line([(x, y + 60 * s), (x, y - 4 * s)], fill=(60, 120, 60), w=5 * s)
        c.ell(x - 34 * s, y + 24 * s, x - 2 * s, y + 38 * s, (96, 156, 76), w=3)
        c.ell(x + 2 * s, y + 18 * s, x + 34 * s, y + 32 * s, (96, 156, 76), w=3)
        for k in range(8):
            a = k * math.pi / 4
            px, py = x + 24 * s * math.cos(a), y - 4 * s + 24 * s * math.sin(a)
            c.ell(px - 16 * s, py - 16 * s, px + 16 * s, py + 16 * s, (250, 150, 40), w=3)
        c.ell(x - 13 * s, y - 17 * s, x + 13 * s, y + 9 * s, (214, 70, 40), w=3)
    elif kind == "book":
        c.rect(x - 30 * s, y - 36 * s, x + 30 * s, y + 30 * s, (186, 70, 60), w=4, r=4)
        c.rect(x - 24 * s, y - 30 * s, x + 26 * s, y + 24 * s, (250, 238, 210), w=3)
        for k in range(4):
            c.line([(x - 16 * s, y - 18 * s + k * 12 * s), (x + 16 * s, y - 18 * s + k * 12 * s)], fill=(150, 120, 90), w=3)
    elif kind == "coins":
        c.ell(x - 36 * s, y - 20 * s, x + 36 * s, y + 40 * s, (176, 122, 70), w=4)
        c.poly([(x - 14 * s, y - 18 * s), (x + 14 * s, y - 18 * s), (x + 22 * s, y - 40 * s), (x - 22 * s, y - 40 * s)], (176, 122, 70), w=4)
        c.line([(x - 15 * s, y - 20 * s), (x + 15 * s, y - 20 * s)], fill=(230, 190, 70), w=5 * s)
        for dx, dy in [(-44, 40), (40, 44), (52, 30)]:
            c.ell(x + (dx - 11) * s, y + (dy - 11) * s, x + (dx + 11) * s, y + (dy + 11) * s, (250, 206, 60), w=3)
    elif kind == "diya":
        c.chord((x - 30 * s, y - 14 * s, x + 30 * s, y + 24 * s), 0, 180, (190, 100, 50), w=3)
        c.glow(x, y - 20 * s, 90 * s, (255, 200, 90), 130)
        c.ell(x - 9 * s, y - 46 * s, x + 9 * s, y - 6 * s, (255, 200, 70), w=3)
        c.ell(x - 4 * s, y - 30 * s, x + 4 * s, y - 8 * s, (255, 246, 210), line=None)
    elif kind == "basket":
        c.poly([(x - 44 * s, y - 6 * s), (x + 44 * s, y - 6 * s), (x + 32 * s, y + 38 * s), (x - 32 * s, y + 38 * s)], (190, 140, 80), w=4)
        for k in range(3):
            c.line([(x - 38 * s + k * 4 * s, y + k * 12 * s), (x + 38 * s - k * 4 * s, y + k * 12 * s)], fill=(140, 96, 52), w=3)
        for dx, col in [(-24, (230, 80, 60)), (0, (250, 190, 60)), (24, (110, 170, 80))]:
            c.ell(x + (dx - 17) * s, y - 28 * s, x + (dx + 17) * s, y + 6 * s, col, w=3)
    elif kind == "sapling":
        c.poly([(x - 24 * s, y + 8 * s), (x + 24 * s, y + 8 * s), (x + 16 * s, y + 44 * s), (x - 16 * s, y + 44 * s)], (176, 98, 58), w=4)
        c.line([(x, y + 8 * s), (x, y - 30 * s)], fill=(70, 120, 60), w=5 * s)
        c.ell(x - 36 * s, y - 36 * s, x - 2 * s, y - 14 * s, (110, 170, 80), w=3)
        c.ell(x + 2 * s, y - 52 * s, x + 38 * s, y - 28 * s, (110, 170, 80), w=3)
    elif kind == "stick":
        c.line([(x, y - 90 * s), (x - 6 * s, y + 110 * s)], fill=(112, 76, 52), w=8 * s)


def cow(c, x, gy, s=1.0, facing="right"):
    f = 1 if facing == "right" else -1
    L = Canvas(520, 360)
    X = lambda v: 260 + v * 1
    c0 = L
    c0.shadow(260, 336, 150, 14, 60)
    for dx in (-90, -50, 60, 100):
        c0.rect(260 + dx - 11, 230, 260 + dx + 11, 330, (240, 234, 220), w=4)
    c0.ell(110, 120, 400, 260, (244, 238, 224), w=5)
    c0.ell(170, 140, 250, 214, (150, 100, 66), line=None)
    c0.ell(300, 160, 360, 226, (150, 100, 66), line=None)
    c0.line([(116, 170), (70, 130), (64, 230)], fill=INK, w=5)
    c0.ell(54, 220, 80, 252, (60, 44, 36), w=3)
    c0.poly([(380, 120), (470, 100), (480, 190), (390, 220)], (244, 238, 224), w=5)
    c0.ell(440, 150, 490, 210, (236, 170, 150), w=4)
    c0.ell(458, 162, 466, 172, INK, line=None)
    c0.ell(464, 124, 476, 136, INK, line=None)
    c0.poly([(388, 112), (396, 70), (412, 112)], (250, 236, 200), w=4)
    c0.poly([(420, 100), (440, 60), (446, 104)], (250, 236, 200), w=4)
    c0.ell(384, 118, 420, 150, (150, 100, 66), w=4)
    img = L.img if f == 1 else L.img.transpose(Image.FLIP_LEFT_RIGHT)
    k = s * 0.8
    sm = img.resize((int(img.width * k), int(img.height * k)), Image.LANCZOS)
    c.img.paste(sm, (int((x - 260 * k) * K / K * 1), int((gy - 336 * k) * 1)), sm) if False else None
    c.img.paste(sm, (int(x * K - sm.width / 2), int(gy * K - 336 * k * K / K * 1)), sm)


def bird(c, x, y, s=1.0, facing="right"):
    f = 1 if facing == "right" else -1
    c.ell(x - 26 * s, y - 18 * s, x + 26 * s, y + 18 * s, (230, 90, 60), w=3)
    c.ell(x + f * 14 * s - 14 * s, y - 34 * s, x + f * 14 * s + 14 * s, y - 6 * s, (230, 90, 60), w=3)
    c.poly([(x + f * 28 * s, y - 22 * s), (x + f * 44 * s, y - 16 * s), (x + f * 28 * s, y - 10 * s)], (250, 190, 60), w=2)
    c.ell(x + f * 20 * s - 3 * s, y - 24 * s - 3 * s, x + f * 20 * s + 3 * s, y - 24 * s + 3 * s, INK, line=None)
    c.poly([(x - 6 * s, y - 4 * s), (x - 30 * s, y + 8 * s), (x - 8 * s, y + 16 * s)], (190, 60, 50), w=3)
    c.poly([(x - f * 22 * s, y), (x - f * 46 * s, y - 10 * s), (x - f * 40 * s, y + 12 * s)], (190, 60, 50), w=3)
    c.line([(x - 4 * s, y + 18 * s), (x - 4 * s, y + 32 * s)], fill=INK, w=3)
    c.line([(x + 8 * s, y + 18 * s), (x + 8 * s, y + 32 * s)], fill=INK, w=3)


def dog(c, x, gy, s=1.0, facing="right"):
    L = Canvas(360, 240)
    L.shadow(180, 226, 110, 10, 60)
    for dx in (-60, -30, 50, 80):
        L.rect(180 + dx - 9, 150, 180 + dx + 9, 224, (206, 150, 90), w=4)
    L.ell(70, 90, 300, 190, (216, 160, 98), w=5)
    L.line([(76, 120), (36, 80), (44, 70)], fill=INK, w=5)
    L.ell(270, 60, 346, 130, (216, 160, 98), w=5)
    L.poly([(276, 62), (262, 30), (300, 56)], (176, 120, 70), w=4)
    L.ell(326, 84, 352, 108, (60, 44, 36), w=3)
    L.ell(304, 80, 314, 90, INK, line=None)
    img = L.img if facing == "right" else L.img.transpose(Image.FLIP_LEFT_RIGHT)
    k = s * 0.8
    sm = img.resize((int(img.width * k), int(img.height * k)), Image.LANCZOS)
    c.img.paste(sm, (int(x * K - sm.width / 2), int((gy - 224 * k) * K)), sm)


# ---------------------------------------------------------------- characters
POSES = {      # hand offsets from each shoulder (left shoulder, right shoulder), units of s
    "down":    ((-12, 96), (12, 96)),
    "give":    ((-10, 96), (92, 30)),
    "hold":    ((26, 58), (34, 52)),
    "up":      ((-46, -62), (46, -62)),
    "point":   ((-10, 96), (96, -2)),
    "namaste": ((38, 44), (-38, 44)),
    "wave":    ((-10, 96), (62, -78)),
    "sad":     ((10, 92), (-10, 92)),
    "stick":   ((-10, 96), (22, 92)),
}


def person(kind="man", look=None, emo="neutral", pose="down", prop=None, facing="right", scale=1.0):
    look = look or {}
    kurta = look.get("kurta", KURTAS[0])
    skin = look.get("skin", SKINS[0])
    child = kind == "child"
    female = kind in ("woman", "old_woman", "queen")
    s = scale * (0.66 if child else 1.0)
    hs = 1.28 if child else 1.0
    c = Canvas(640, 640)
    cx, gy = 320, 600
    X = lambda v: cx + v * s
    Y = lambda v: gy - v * s
    sleeve = kurta
    white = (240, 234, 218)
    robe = kind in ("sadhu", "king", "queen") or female
    if kind == "sadhu":
        kurta = look.get("robe", (236, 130, 40))
        sleeve = kurta
    elif kind == "old_woman":
        kurta = look.get("saree", (236, 232, 224))
    elif female:
        kurta = look.get("saree", (198, 72, 92))
    elif kind == "king":
        kurta = look.get("kurta", (170, 40, 60))
    elif kind == "priest":
        kurta = (246, 238, 214)

    c.shadow(cx, gy + 4, 60 * s, 12 * s, 70)
    # legs / skirt
    if robe:
        c.poly([(X(-46), Y(130)), (X(46), Y(130)), (X(62), Y(6)), (X(-62), Y(6))], shade(kurta, 0.92) if kind != "sadhu" else kurta, w=4 * s)
        for dx in (-22, 0, 22):
            c.line([(X(dx), Y(126)), (X(dx * 1.4), Y(12))], fill=shade(kurta, 0.78), w=3)
        c.ell(X(-26), Y(10), X(-4), Y(-4), HAIR, w=3)
        c.ell(X(4), Y(10), X(26), Y(-4), HAIR, w=3)
    else:
        for dx in (-17, 17):
            c.rect(X(dx - 13), Y(104), X(dx + 13), Y(10), white, w=4 * s, r=8 * s)
            c.ell(X(dx - 18), Y(16), X(dx + 18), Y(-6), (58, 40, 34), w=3)
    # torso
    wide = 56 if kind == "merchant" else 42
    if female:
        c.rect(X(-wide), Y(226), X(wide), Y(110), shade(kurta, 1.0), w=4 * s, r=22 * s)
        c.poly([(X(-40), Y(224)), (X(-6), Y(224)), (X(52), Y(120)), (X(18), Y(112))], shade(kurta, 1.18), w=3)
        c.line([(X(-30), Y(190)), (X(30), Y(140))], fill=(238, 190, 70), w=4)
    else:
        c.rect(X(-wide), Y(226), X(wide), Y(96), kurta, w=4 * s, r=22 * s)
        if kind == "merchant":
            c.ell(X(-48), Y(176), X(48), Y(92), shade(kurta, 1.06), line=None)
            c.arc((X(-30), Y(220), X(30), Y(180)), 20, 160, fill=(240, 190, 70), w=5)
        c.line([(X(0), Y(224)), (X(0), Y(120))], fill=shade(kurta, 0.7), w=3)
        c.poly([(X(-14), Y(226)), (X(0), Y(200)), (X(14), Y(226))], shade(kurta, 0.8), w=3)
        if kind in ("king",):
            c.rect(X(-wide), Y(226), X(wide), Y(206), (238, 190, 70), w=3)
            c.rect(X(-wide), Y(110), X(wide), Y(96), (238, 190, 70), w=3)
        if kind == "priest" or kind == "sadhu":
            c.poly([(X(-42), Y(224)), (X(10), Y(224)), (X(46), Y(110)), (X(2), Y(104))], (240, 128, 40), w=3)
    # arms
    (lx, ly), (rx, ry) = POSES.get(pose, POSES["down"])
    hands = []
    for sx, (hx, hy) in ((-wide + 4, (lx, ly)), (wide - 4, (rx, ry))):
        sh = (X(sx), Y(206))
        hand = (sh[0] + hx * s, sh[1] + hy * s)
        c.line([sh, hand], fill=INK, w=24 * s + 2)
        c.line([sh, hand], fill=sleeve if kind != "sadhu" else skin, w=20 * s)
        c.ell(hand[0] - 11 * s, hand[1] - 11 * s, hand[0] + 11 * s, hand[1] + 11 * s, skin, w=3)
        hands.append(hand)
    # neck + head
    hx0, hy0 = X(5 if kind in ("old_man", "old_woman") else 0), Y(268 if not child else 252)
    c.rect(X(-10), Y(236), X(10), Y(216), shade(skin, 0.92), w=3)
    rx_, ry_ = 36 * s * hs, 40 * s * hs
    for ex in (-1, 1):
        c.ell(hx0 + ex * rx_ - 8 * s, hy0 - 6 * s, hx0 + ex * rx_ + 8 * s, hy0 + 14 * s, skin, w=3)
    # back hair for women / sadhu beard behind
    if female:
        c.ell(hx0 - rx_ - 6 * s, hy0 - ry_ - 4 * s, hx0 + rx_ + 6 * s, hy0 + 8 * s, (232, 232, 232) if kind == "old_woman" else HAIR, w=3)
    c.ell(hx0 - rx_, hy0 - ry_, hx0 + rx_, hy0 + ry_, skin, w=4 * s)
    # hair & headgear
    hair = (236, 236, 236) if kind in ("old_man", "old_woman", "sadhu") and kind != "sadhu" else HAIR
    if kind == "sadhu":
        hair = (80, 70, 66)
    if kind in ("merchant", "minister", "farmer"):
        tc = {"merchant": (196, 60, 70), "minister": (70, 100, 170), "farmer": (244, 240, 230)}[kind]
        c.ell(hx0 - rx_ - 6 * s, hy0 - ry_ - 26 * s, hx0 + rx_ + 6 * s, hy0 - ry_ + 30 * s, tc, w=4 * s)
        c.arc((hx0 - rx_, hy0 - ry_ - 20 * s, hx0 + rx_, hy0 - ry_ + 24 * s), 10, 170, fill=shade(tc, 0.7), w=4)
        c.arc((hx0 - rx_ + 6 * s, hy0 - ry_ - 8 * s, hx0 + rx_ - 6 * s, hy0 - ry_ + 30 * s), 10, 170, fill=shade(tc, 0.7), w=3)
    elif kind in ("king", "queen"):
        c.chord((hx0 - rx_ - 1, hy0 - ry_ - 14 * s, hx0 + rx_ + 1, hy0 - ry_ + 40 * s), 180, 360, HAIR, w=3)
        pts = [(hx0 - 30 * s, hy0 - ry_ + 4 * s), (hx0 - 34 * s, hy0 - ry_ - 40 * s), (hx0 - 16 * s, hy0 - ry_ - 16 * s),
               (hx0, hy0 - ry_ - 50 * s), (hx0 + 16 * s, hy0 - ry_ - 16 * s), (hx0 + 34 * s, hy0 - ry_ - 40 * s),
               (hx0 + 30 * s, hy0 - ry_ + 4 * s)]
        c.poly(pts, (244, 196, 70), w=4 * s)
        c.ell(hx0 - 5 * s, hy0 - ry_ - 20 * s, hx0 + 5 * s, hy0 - ry_ - 8 * s, (210, 50, 60), w=2)
    elif kind == "sadhu":
        c.ell(hx0 - 26 * s, hy0 - ry_ - 38 * s, hx0 + 26 * s, hy0 - ry_ + 10 * s, hair, w=4 * s)
        c.chord((hx0 - rx_ - 1, hy0 - ry_ - 10 * s, hx0 + rx_ + 1, hy0 - ry_ + 44 * s), 180, 360, hair, w=3)
    else:
        top = 40 if kind != "old_man" else 30
        c.chord((hx0 - rx_ - 1, hy0 - ry_ - 8 * s, hx0 + rx_ + 1, hy0 - ry_ + top * s * hs), 180, 360, hair, w=3)
        if female and kind != "old_woman":
            c.ell(hx0 - rx_ - 22 * s, hy0 - ry_ + 4 * s, hx0 - rx_ + 12 * s, hy0 - ry_ + 38 * s, hair, w=3)
        if kind == "priest":
            c.ell(hx0 - 7 * s, hy0 - ry_ - 20 * s, hx0 + 7 * s, hy0 - ry_ + 2 * s, HAIR, w=3)
    # face
    ex = 4 * s
    for dx in (-13, 13):
        c.ell(hx0 + dx * s * hs + ex - 4 * s, hy0 - 6 * s, hx0 + dx * s * hs + ex + 4 * s, hy0 + 6 * s, INK, line=None)
    by = hy0 - 14 * s
    if emo == "sad":
        c.line([(hx0 - 22 * s + ex, by + 3 * s), (hx0 - 6 * s + ex, by - 4 * s)], w=3.5)
        c.line([(hx0 + 6 * s + ex, by - 4 * s), (hx0 + 22 * s + ex, by + 3 * s)], w=3.5)
        c.arc((hx0 - 10 * s + ex, hy0 + 14 * s, hx0 + 10 * s + ex, hy0 + 28 * s), 200, 340, w=3.5)
    elif emo == "angry":
        c.line([(hx0 - 22 * s + ex, by - 4 * s), (hx0 - 6 * s + ex, by + 4 * s)], w=4)
        c.line([(hx0 + 6 * s + ex, by + 4 * s), (hx0 + 22 * s + ex, by - 4 * s)], w=4)
        c.line([(hx0 - 9 * s + ex, hy0 + 22 * s), (hx0 + 9 * s + ex, hy0 + 22 * s)], w=3.5)
    elif emo == "surprised":
        c.arc((hx0 - 22 * s + ex, by - 8 * s, hx0 - 4 * s + ex, by + 4 * s), 200, 340, w=3.5)
        c.arc((hx0 + 4 * s + ex, by - 8 * s, hx0 + 22 * s + ex, by + 4 * s), 200, 340, w=3.5)
        c.ell(hx0 - 6 * s + ex, hy0 + 14 * s, hx0 + 6 * s + ex, hy0 + 28 * s, (120, 50, 44), w=3)
    elif emo == "happy":
        c.arc((hx0 - 22 * s + ex, by - 2 * s, hx0 - 4 * s + ex, by + 8 * s), 200, 340, w=3.5)
        c.arc((hx0 + 4 * s + ex, by - 2 * s, hx0 + 22 * s + ex, by + 8 * s), 200, 340, w=3.5)
        c.arc((hx0 - 12 * s + ex, hy0 + 8 * s, hx0 + 12 * s + ex, hy0 + 28 * s), 20, 160, w=3.5)
    else:
        c.line([(hx0 - 20 * s + ex, by), (hx0 - 6 * s + ex, by - 1 * s)], w=3.5)
        c.line([(hx0 + 6 * s + ex, by - 1 * s), (hx0 + 20 * s + ex, by)], w=3.5)
        c.line([(hx0 - 8 * s + ex, hy0 + 22 * s), (hx0 + 8 * s + ex, hy0 + 22 * s)], w=3.5)
    c.ell(hx0 + 12 * s + ex - 4 * s, hy0 + 6 * s, hx0 + 12 * s + ex + 6 * s, hy0 + 14 * s, shade(skin, 0.9), line=None)
    # face extras
    if kind in ("king", "merchant", "minister", "farmer", "man") and kind != "man":
        c.poly([(hx0 - 22 * s + ex, hy0 + 16 * s), (hx0 + ex, hy0 + 12 * s), (hx0 + 22 * s + ex, hy0 + 16 * s),
                (hx0 + 12 * s + ex, hy0 + 22 * s), (hx0 + ex, hy0 + 17 * s), (hx0 - 12 * s + ex, hy0 + 22 * s)], HAIR, w=2)
    if kind in ("old_man", "sadhu"):
        bc = (236, 236, 236) if kind == "old_man" else (86, 76, 70)
        ln = 70 if kind == "sadhu" else 44
        c.poly([(hx0 - rx_ + 4 * s, hy0 + 8 * s), (hx0 + rx_ - 4 * s, hy0 + 8 * s), (hx0 + 18 * s, hy0 + ln * s), (hx0, hy0 + (ln + 20) * s),
                (hx0 - 18 * s, hy0 + ln * s)], bc, w=3)
        c.line([(hx0 - 8 * s + ex, hy0 + 20 * s), (hx0 + 8 * s + ex, hy0 + 20 * s)], w=3)
    if kind in ("sadhu", "priest"):
        for k_ in (-8, 0, 8):
            c.line([(hx0 + k_ * s + ex, hy0 - 32 * s), (hx0 + k_ * s + ex, hy0 - 22 * s)], fill=(250, 240, 230) if kind == "sadhu" else (230, 90, 50), w=3)
    if female:
        c.ell(hx0 + ex - 3 * s, hy0 - 26 * s, hx0 + ex + 3 * s, hy0 - 20 * s, (200, 40, 50), line=None)
    # held prop
    if prop:
        hp = hands[1] if pose in ("give", "point", "wave") else ((hands[0][0] + hands[1][0]) / 2, (hands[0][1] + hands[1][1]) / 2)
        if prop == "stick":
            prop_draw(c, "stick", hands[1][0], hands[1][1] + 10 * s, s)
        else:
            prop_draw(c, prop, hp[0] + (14 * s if pose == "give" else 0), hp[1] - (12 * s if prop in ("plate", "diya") else 4 * s), s * 0.95)
    out = c.img if facing == "right" else c.img.transpose(Image.FLIP_LEFT_RIGHT)
    return out


# ------------------------------------------------------------ text analysis
BG_KEYS = [
    ("temple", r"मंदिर|पुजारी|भक्त|भजन|प्रसाद|आश्रम|साधु|भगवान|कथावाचक|शिष्य|गुरुजी"),
    ("river", r"नदी|नाव|नाविक|मछुआरे|मछुआरा|मल्लाह|घाट|बाढ़|तालाब|समुद्र|गंगा"),
    ("palace", r"राजा|दरबार|मंत्री|महल|रानी|राजकुमार|सैनिक"),
    ("market", r"बाज़ार|बाजार|दुकान|व्यापारी|सेठ|सुनार|हलवाई|मेले|ग्राहक|तराज़ू|जौहरी|मुनीम"),
    ("forest", r"जंगल|लकड़हारा|पेड़|पौधे|पौधा|माली|चिड़िया|पक्षी|बरगद|वृक्ष|आम के"),
    ("field", r"खेत|किसान|फ़सल|फसल|बैल|कुआँ|बुवाई|बीज|गाय|बछड़ा|ग्वाला|चरवाहा|ज़मीन|ज़मींदार"),
]
CHAR_KEYS = [
    ("sadhu", r"साधु|संत|महात्मा"),
    ("king", r"राजा|महाराज"),
    ("queen", r"रानी"),
    ("minister", r"मंत्री"),
    ("merchant", r"सेठ|व्यापारी|सुनार|जौहरी|हलवाई|ज़मींदार|दुकानदार|साहूकार|मुनीम"),
    ("priest", r"पुजारी|पंडित|ब्राह्मण|कथावाचक|गुरुजी|आचार्य|शिक्षक"),
    ("old_woman", r"दादी|माई|बुढ़िया|विधवा|बूढ़ी"),
    ("old_man", r"बूढ़े|बुज़ुर्ग|दादाजी|वृद्ध|पिताजी|पिता |भिखारी"),
    ("woman", r"बहू|सास|माँ |माँ,|बेटी|कन्या|लड़की|महिला|औरत|बहन|सेठानी|नर्तकी|सीमा|सावित्री|गौरी|राधा|मीरा|सरिता|मंजू|तुलसी|कमला|सरला|मालती|चंद्रिका|लक्ष्मी|सुमित्रा|मोहल्ले की औरतें"),
    ("child", r"बच्चा|बच्चे|बालक|बच्ची|छोटे|छोटी|गोलू|आरव|मोनू|आरुष|कान्हा|तरुण|राहुल"),
    ("farmer", r"किसान|ग्वाला|चरवाहा|मल्लाह|मछुआरे|मछुआरा|नाविक|लकड़हारा|कुम्हार|माली|लोहार|बुनकर|नाई|कुली|दूधवाले|दूधवाला|डाकिया|रसोइया|मज़दूर|बंजारा|हरिया|रघु"),
    ("man", r"विद्यार्थी|शिष्य|युवक|युवा|भाई|मित्र|पहलवान|वैद्य|चित्रकार|दर्ज़ी|कवि|बढ़ई|संगीत|मूर्तिकार|चौकीदार|तैराक|महावत|शिकारी|सपेरे"),
]
CROWD = r"गाँव वाले|गाँव के लोग|पूरा गाँव|पूरे गाँव|सब लोग|सबने|भक्त|लोग |पड़ोसी|सभी|मोहल्ले|दरबारी|बच्चे"
NIGHT = r"रात|अँधेरे|ठिठुर|ठंड|चाँद|तारे"
EMO = [
    ("angry", r"गुस्स|क्रोध|नाराज़|झुँझला|चिल्ल|डाँट|खौल"),
    ("surprised", r"हैरान|चकित|अचानक|दंग|देखता रह|आश्चर्य"),
    ("sad", r"दुख|रो |रोने|उदास|बंद कर|शर्मिंद|पछता|चिंता|भूखा|भूखे|ठिठुर|घबरा|डर |डरकर|काँप|परेशान|बीमार|आँसू|खो गया|बर्बाद|सूना|सूने|टूट|मुश्किल|नुकसान"),
    ("happy", r"खुश|मुस्कु|प्रसन्न|हँस|सुकून|आभार|धन्यवाद|गर्व|सुखी|आनंद|मंत्रमुग्ध|गले लग|शांति|सफल|जीत|तारीफ़|सम्मान"),
]
POSE_KEYS = [
    ("namaste", r"हाथ जोड़|प्रणाम|नमन|चरण|माफ़ी|क्षमा|धन्यवाद|आशीर्वाद|झुककर"),
    ("give", r"दे दी|दे दिया|दे दे|देता|देती|दान|खिला|पिला|भेंट|बाँट|दिया|परोस|अर्पित|पहुँचा"),
    ("up", r"खुशी से|जीत|सफल|नाच|जय-जयकार|तालियाँ|उछल"),
    ("point", r"बोला|कहा|पूछा|बोली|समझाया|बताया|कहने|कहता|बोल"),
]
PROP_KEYS = [
    ("plate", r"रोटी|भोजन|खाना|मिठाई|अन्न|थाली|पकवान|दूध|भोग|कटोरा"),
    ("pot", r"पानी|मटका|मटके|घड़ा|प्याऊ|जल |कुआँ"),
    ("flower", r"फूल|कली|कलियाँ|माला"),
    ("diya", r"दीया|दीप|आग |रोशनी|भजन"),
    ("book", r"किताब|पुस्तक|पढ़|परीक्षा|कलम|विद्या|पाठ|ग्रंथ|शास्त्र"),
    ("coins", r"सिक्का|सिक्के|धन|सोना|पैसे|दक्षिणा|कर्ज़|लगान|दाम|खज़ाना|गहने|कमाई|पूँजी|तनख्वाह"),
    ("sapling", r"पौधा|पौधे|आम के|बीज|गुठली"),
    ("basket", r"फल|टोकरी|सब्ज़ी|सामान"),
]
ANIMAL_KEYS = [
    ("cow", r"गाय|बछड़ा|बैल"),
    ("bird", r"चिड़िया|पक्षी|दाना|तोता|कबूतर"),
    ("dog", r"कुत्ता|कुत्ते|पिल्ला"),
]


_B = "(?<![\u0900-\u097F])"          # match only at the START of a Hindi word


def _rx(p):
    return _B + "(?:" + p + ")"


def _first(text, table):
    best = None
    for name, rx in table:
        m = re.search(_rx(rx), text)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), name)
    return best[1] if best else None


def _all_kinds(text):
    found = []
    for name, rx in CHAR_KEYS:
        m = re.search(_rx(rx), text)
        if m:
            found.append((m.start(), name))
    return [n for _, n in sorted(found)]


def _count_pick(text, table):
    best, bn = None, 0
    for name, rx in table:
        n = len(re.findall(_rx(rx), text))
        if n > bn:
            best, bn = name, n
    return best


def story_profile(lines):
    text = " ".join(lines)
    seed = zlib.crc32(lines[0].encode("utf-8"))
    kinds = _all_kinds(" ".join(lines[:2])) or _all_kinds(text)
    main = kinds[0] if kinds else "man"
    return dict(seed=seed, main=main, bg=_count_pick(text, BG_KEYS) or "village",
                time=["day", "morning", "dusk"][seed % 3], n=len(lines))


def make_scene(profile, idx, n, text):
    """Draw scene number idx (of n) for the given text. Returns a 1320x1320 RGB image."""
    seed = profile["seed"]
    r = rng_of(seed, idx)
    T = "golden" if (idx == n - 1 and n > 1) else profile["time"]
    if re.search(_rx(NIGHT), text):
        T = "night"
    bg = _count_pick(text, BG_KEYS) or profile["bg"]
    kinds = _all_kinds(text)
    main = profile["main"]
    if kinds and main not in kinds:
        main = kinds[0]                      # the person this moment is about
    second = next((k for k in kinds if k != main), None)
    crowd = bool(re.search(_rx(CROWD), text))
    if second is None and re.search(_rx(r"बोला|कहा|पूछा|बोली"), text) and idx % 2 == 1:
        second = "woman" if main not in ("woman", "old_woman", "queen") else "man"
    emo = _first(text, EMO) or ("happy" if idx >= n - 1 else "neutral")
    pose = _first(text, POSE_KEYS) or "down"
    pkey = _first(text, PROP_KEYS)
    animal = _first(text, ANIMAL_KEYS)

    c = Canvas(S, S, (0, 0, 0, 255))
    sky(c, T, r, T == "night")
    if bg == "palace":
        palace(c, T, r)
    else:
        hills(c, T, r)
        if bg in ("village", "temple", "market", "river", "field"):
            for x in r.sample([90, 240, 560, 900, 1140, 1240], 3):
                tree(c, x, GH + 6, r.randint(220, 330), T, r, kind=r.choice(["round", "round", "tall"]))
    if bg == "forest":
        forest_back(c, T, r)
    elif bg == "river":
        river(c, T, r)
    elif bg == "field":
        ground(c, T, r)
        field(c, T, r)
    elif bg != "palace":
        ground(c, T, r)
    # set pieces
    if bg == "village":
        left = r.random() < 0.5
        house(c, -40 if left else S - 430, 470, 360, T, r, lit=(T in ("night", "dusk")))
        fence(c, S - 380 if left else 0, S if left else 380, GH + 40, T)
        bush(c, 1010 if left else 300, GH + 40, 170, T)
    elif bg == "temple":
        temple(c, 660, GH + 40, T)
    elif bg == "market":
        stall(c, 30, GH + 60, 380, (216, 70, 60), T)
        stall(c, 900, GH + 60, 390, (60, 130, 170), T)
    elif bg == "forest":
        bush(c, 140, 1180, 220, T)
        bush(c, 1180, 1190, 220, T)
    # foreground pots
    if bg in ("village", "market", "temple") and r.random() < 0.9:
        pot(c, r.choice([70, 1250]), 1260, 1.25)

    # characters
    flip = idx % 2 == 1
    mx, sx = (430, 920) if not flip else (900, 410)
    mface, sface = ("right", "left") if not flip else ("left", "right")
    mlook = dict(kurta=KURTAS[seed % len(KURTAS)], skin=SKINS[(seed // 7) % len(SKINS)])
    slook = dict(kurta=KURTAS[(seed // 3 + idx) % len(KURTAS)], skin=SKINS[(seed // 5 + idx) % len(SKINS)])
    if main == "sadhu":
        mlook["robe"] = (236, 130, 40)
    if second is None and not crowd:
        mx = 560 if not flip else 760
    # crowd extras behind
    if crowd:
        for k, (ex, ek) in enumerate([(170, "man"), (1160, "woman"), (320, "child"), (1020, "man")][:3 if second else 4]):
            L = person(ek, dict(kurta=KURTAS[(seed + k * 2) % len(KURTAS)], skin=SKINS[(seed + k) % len(SKINS)]),
                       emo="happy" if emo != "sad" else "sad", pose="down", facing="right" if ex < 660 else "left",
                       scale=0.78)
            c.img.paste(L, (int((ex - 320) * K), int((1000 - 600) * K)), L)
    held = pkey if (pkey and pose in ("give", "hold")) else None
    if pose == "give" and not held:
        held = "plate" if pkey is None else pkey
    if main in ("old_man", "old_woman") and pose == "down":
        pose = "stick"
    if main == "sadhu" and pose == "down":
        pose = "stick"
    stick = main in ("old_man", "old_woman", "sadhu") and pose == "stick"
    if second:
        # the giver is the main character; the receiver faces them
        L2 = person(second, slook, emo=("sad" if emo == "sad" and pose != "give" else "happy" if emo != "angry" else "neutral"),
                    pose="namaste" if pose in ("give", "namaste") else "down", facing=sface, scale=1.1)
        c.img.paste(L2, (int((sx - 320) * K), int((1090 - 600) * K)), L2)
    L1 = person(main, mlook, emo=emo, pose=pose if pose != "stick" else "stick", prop=("stick" if stick else held),
                facing=mface, scale=1.18)
    c.img.paste(L1, (int((mx - 320) * K), int((1080 - 600) * K)), L1)
    # ground props / animals
    mid = int((mx + sx) / 2) if second else (900 if mx < 660 else 360)
    if pkey and not held:
        gp = {"plate": "plate", "pot": "pot", "flower": "flower", "diya": "diya", "book": "book",
              "coins": "coins", "sapling": "sapling", "basket": "basket"}[pkey]
        c.shadow(mid, 1236, 52, 11, 55)
        prop_draw(c, gp, mid, 1200 if gp != "pot" else 1180, 1.5)
    if animal == "cow":
        cow(c, 1010 if mx < 660 else 300, 1240, 1.0, "left" if mx < 660 else "right")
    elif animal == "bird":
        bird(c, 1000 if mx < 660 else 320, 880, 1.5, "left" if mx < 660 else "right")
    elif animal == "dog":
        dog(c, 1010 if mx < 660 else 300, 1250, 1.1, "left" if mx < 660 else "right")
    # lighting
    if T == "night":
        ov = Image.new("RGB", c.img.size, (10, 14, 40))
        c.img.paste(ov, (0, 0), Image.new("L", c.img.size, 70))
    if T == "golden":
        c.glow(mx, 760, 520, (255, 214, 120), 70)
    out = c.done().convert("RGB")
    if T == "golden":
        m = Image.new("L", (S // 4, S // 4), 0)
        dm = ImageDraw.Draw(m)
        for bx in (160, 330):
            dm.polygon([(bx, 0), (bx + 50, 0), (bx + 110, S // 4), (bx - 20, S // 4)], fill=34)
        m = m.resize((S, S), Image.BICUBIC)
        out.paste(Image.new("RGB", (S, S), (255, 232, 160)), (0, 0), m)
    return out
