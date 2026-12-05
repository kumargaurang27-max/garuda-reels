"""Mythic (Garuda Purana / Yamlok yatra) full-screen scene engine.
Draws dark, atmospheric 9:16 illustrations in code (no API needed) and describes the
motion layers (fog, embers, glow, sprites) that reel.py animates."""
import math
import random

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

BW, BH = 1296, 2304            # scene canvas (1.2x the 1080x1920 frame, so the camera can move)
INK = (22, 14, 12)
KINDS = ("home", "tulsi", "arrive", "march", "river", "forest", "gate", "court",
         "ghat", "light", "heaven", "earth", "banyan")


class P:
    """Supersampled drawing helper (design units, F = supersample factor)."""

    def __init__(self, size, F=2):
        self.F, self.size = F, (int(size[0]), int(size[1]))
        self.im = Image.new("RGBA", (self.size[0] * F, self.size[1] * F), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.im)

    def _b(self, b):
        return [v * self.F for v in b]

    def _pts(self, pts):
        return [(x * self.F, y * self.F) for x, y in pts]

    def _w(self, w):
        return max(1, int(round(w * self.F)))

    def rect(self, b, fill=None, ol=None, w=3):
        self.d.rectangle(self._b(b), fill=fill, outline=ol, width=self._w(w) if ol else 0)

    def rrect(self, b, r, fill=None, ol=None, w=3):
        self.d.rounded_rectangle(self._b(b), radius=r * self.F, fill=fill, outline=ol,
                                 width=self._w(w) if ol else 0)

    def ell(self, b, fill=None, ol=None, w=3):
        self.d.ellipse(self._b(b), fill=fill, outline=ol, width=self._w(w) if ol else 0)

    def poly(self, pts, fill=None, ol=None, w=3):
        pp = self._pts(pts)
        self.d.polygon(pp, fill=fill)
        if ol:
            self.d.line(pp + [pp[0]], fill=ol, width=self._w(w), joint="curve")

    def line(self, pts, fill, w=3):
        self.d.line(self._pts(pts), fill=fill, width=self._w(w), joint="curve")

    def arc(self, b, a0, a1, fill, w=3):
        self.d.arc(self._b(b), a0, a1, fill=fill, width=self._w(w))

    def done(self):
        return self.im.resize(self.size, Image.LANCZOS)


# ------------------------------------------------------------------ helpers
def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(len(a)))


def vgrad(w, h, stops):
    ys = np.linspace(0, 1, h)
    pos = [s[0] for s in stops]
    out = np.zeros((h, 3))
    for c in range(3):
        out[:, c] = np.interp(ys, pos, [s[1][c] for s in stops])
    return Image.fromarray((out[:, None, :] * np.ones((h, w, 3))).astype("uint8"))


def noise_tex(w, h, seed, scales=(6, 14, 34), power=1.0):
    """Soft cloud noise as an L image (0..255)."""
    rng = np.random.default_rng(seed)
    acc = np.zeros((h, w))
    for k, s in enumerate(scales):
        small = rng.random((max(2, h // s), max(2, w // s)))
        im = Image.fromarray((small * 255).astype("uint8")).resize((w, h), Image.BICUBIC)
        acc += np.asarray(im, float) / 255 * (0.5 ** k)
    acc = (acc - acc.min()) / (acc.max() - acc.min() + 1e-6)
    return Image.fromarray((np.clip(acc ** power, 0, 1) * 255).astype("uint8"))


def radial(size, color, peak=255, power=2.0):
    yy, xx = np.mgrid[0:size, 0:size] - size / 2
    r = np.sqrt(xx ** 2 + yy ** 2) / (size / 2)
    a = np.clip(1 - r, 0, 1) ** power * peak
    img = Image.new("RGBA", (size, size), color + (0,))
    img.putalpha(Image.fromarray(a.astype("uint8")))
    return img


def dunes(d, W, H, y0, layers, rng):
    """Layered silhouettes with a thin dark outline. layers = [(color, amp, top_offset)]."""
    for col, amp, off in layers:
        ph, fr = rng.uniform(0, 6), rng.uniform(0.0035, 0.006)
        pts = [(0, H)]
        for x in range(0, W + 30, 30):
            y = y0 + off + math.sin(x * fr + ph) * amp + math.sin(x * fr * 2.1 + ph) * amp * 0.35
            pts.append((x, y))
        pts.append((W, H))
        d.polygon(pts, fill=col)
        d.line(pts[1:-1], fill=INK, width=3)


def lava_ground(img, y0, rng, base=(120, 40, 12), hot=(255, 170, 50)):
    d = ImageDraw.Draw(img)
    d.rectangle((0, y0, BW, BH), fill=base)
    # glowing lava ribbons
    for k in range(26):
        y = y0 + 40 + k * (BH - y0) / 26 + rng.uniform(-14, 14)
        x = rng.uniform(-100, BW - 300)
        w = rng.uniform(200, 620)
        pts = []
        for t in range(0, 9):
            pts.append((x + w * t / 8, y + math.sin(t * 1.3 + k) * 22 * (0.4 + k / 26)))
        wd = int(6 + 22 * (k / 26))
        d.line(pts, fill=lerp(hot, (255, 235, 140), rng.random() * 0.5), width=wd, joint="curve")
    glow = img.filter(ImageFilter.GaussianBlur(26))
    return Image.blend(img, glow, 0.35)


def discs(img, rng, n=2, y=0.2, col=(255, 236, 140)):
    d = ImageDraw.Draw(img, "RGBA")
    xs = [0.28, 0.78, 0.55][:n]
    for i, xf in enumerate(xs):
        x, yy, r = xf * BW, y * BH + i * 60, 150 - i * 30
        d.ellipse((x - r * 1.6, yy - r * 1.6, x + r * 1.6, yy + r * 1.6), fill=col + (50,))
        d.ellipse((x - r, yy - r, x + r, yy + r), fill=col + (255,), outline=(255, 150, 40, 255), width=10)
        for k in range(5):
            a = k * 1.25 + i
            d.ellipse((x + math.cos(a) * r * 0.5 - 10, yy + math.sin(a) * r * 0.5 - 10,
                       x + math.cos(a) * r * 0.5 + 10, yy + math.sin(a) * r * 0.5 + 10), fill=(255, 190, 70, 255))


def stars_moon(img, rng, moon=True):
    d = ImageDraw.Draw(img, "RGBA")
    for _ in range(140):
        x, y, r = rng.randint(0, BW), rng.randint(0, int(BH * 0.45)), rng.choice([1, 2, 2, 3])
        d.ellipse((x - r, y - r, x + r, y + r), fill=(255, 244, 214, rng.randint(120, 255)))
    if moon:
        mx, my = rng.choice([0.25, 0.72]) * BW, 0.2 * BH
        d.ellipse((mx - 200, my - 200, mx + 200, my + 200), fill=(210, 224, 255, 36))
        d.ellipse((mx - 110, my - 110, mx + 110, my + 110), fill=(236, 242, 255, 255))
        for cx, cy, cr in ((-30, -20, 22), (36, 30, 16), (10, -50, 12)):
            d.ellipse((mx + cx - cr, my + cy - cr, mx + cx + cr, my + cy + cr), fill=(206, 214, 236, 255))


def dead_tree(d, x, y, h, col=(26, 18, 16)):
    d.line([(x, y), (x, y - h)], fill=col, width=int(h * 0.07))
    for k, (dx, dy, l) in enumerate(((-1, 0.55, 0.45), (1, 0.7, 0.4), (-1, 0.85, 0.3), (1, 0.4, 0.3))):
        x0, y0 = x, y - h * dy
        d.line([(x0, y0), (x0 + dx * h * l, y0 - h * l * 0.6), (x0 + dx * h * l * 1.3, y0 - h * l * 0.5)],
               fill=col, width=int(h * 0.035))


# ------------------------------------------------------------------ characters
def yamdoot(pose="mace", crown=False, tint=0):
    """Huge dark Yamdoot: spiky ember hair, glowing eyes, spiked shoulders, body fading into smoke."""
    Wd, Hd = 520, 1000
    p = P((Wd, Hd), 2)
    sl = [(40, 44, 58), (36, 46, 66)][tint % 2]
    rim = (74, 86, 112)
    # lower body: smoky column
    p.poly([(150, 560), (370, 560), (420, 1000), (100, 1000)], sl)
    # torso
    p.poly([(90, 300), (430, 300), (370, 620), (150, 620)], sl, INK, 4)
    p.poly([(90, 300), (150, 300), (170, 620), (150, 620)], rim)          # rim light
    for k in range(3):
        p.line([(210 + k * 50, 360), (200 + k * 50, 520)], (28, 32, 44), 5)
    p.rect((150, 600, 370, 634), (150, 110, 40), INK, 3)                    # belt
    # pauldrons with spikes and ember spots
    for sx in (-1, 1):
        cx = 260 + sx * 190
        for a in range(-2, 3):
            ang = math.radians(-90 + a * 28 + sx * 12)
            p.poly([(cx + math.cos(ang - 0.18) * 66, 320 + math.sin(ang - 0.18) * 66),
                    (cx + math.cos(ang) * 120, 320 + math.sin(ang) * 120),
                    (cx + math.cos(ang + 0.18) * 66, 320 + math.sin(ang + 0.18) * 66)], (30, 34, 46), INK, 3)
        p.ell((cx - 72, 258, cx + 72, 392), (44, 48, 62), INK, 4)
        p.ell((cx - 26, 304, cx + 26, 350), (255, 120, 36), INK, 3)
    # arms
    def arm(pts, w=44):
        p.line(pts, INK, w + 8)
        p.line(pts, sl, w)
        x, y = pts[-1]
        p.ell((x - 30, y - 30, x + 30, y + 30), (52, 58, 76), INK, 4)
        p.line([(pts[-2][0] + (x - pts[-2][0]) * 0.4, pts[-2][1] + (y - pts[-2][1]) * 0.4)] +
               [(pts[-2][0] + (x - pts[-2][0]) * 0.4 + 2, pts[-2][1] + (y - pts[-2][1]) * 0.4 + 2)], (240, 190, 70), 16)
    if pose == "whip":
        arm([(90, 330), (20, 450), (30, 600)])
        arm([(430, 330), (500, 250), (470, 110)])
        p.line([(470, 90), (520, -20), (380, -80)], (150, 110, 60), 6)
    elif pose == "rope":
        arm([(90, 330), (20, 480), (50, 640)])
        arm([(430, 330), (500, 470), (450, 620)])
    else:
        arm([(430, 330), (490, 470), (480, 600)])
        arm([(90, 330), (14, 430), (14, 560)])
        # mace
        p.rect((472, 160, 492, 920), (44, 48, 60), INK, 3)
        for k in range(3):
            p.rect((468, 300 + k * 140, 496, 316 + k * 140), (150, 110, 40), INK, 2)
        for a in range(8):
            ang = a * math.pi / 4
            p.poly([(482 + math.cos(ang - 0.2) * 34, 130 + math.sin(ang - 0.2) * 34),
                    (482 + math.cos(ang) * 74, 130 + math.sin(ang) * 74),
                    (482 + math.cos(ang + 0.2) * 34, 130 + math.sin(ang + 0.2) * 34)], (30, 34, 46), INK, 3)
        p.ell((448, 96, 516, 164), (40, 44, 58), INK, 4)
    # neck + head
    p.rect((222, 250, 298, 320), sl, INK, 3)
    p.ell((184, 100, 336, 270), sl, INK, 4)
    p.poly([(184, 170), (200, 110), (230, 100), (210, 180)], rim)
    # flame hair
    for k in range(11):
        ang = math.radians(-155 + k * 13)
        bx, by = 260 + math.cos(ang) * 60, 150 + math.sin(ang) * 54
        L = 90 + (k % 3) * 36
        tip = (260 + math.cos(ang) * (60 + L), 150 + math.sin(ang) * (54 + L))
        w = 20
        nx, ny = -math.sin(ang), math.cos(ang)
        p.poly([(bx + nx * w, by + ny * w), tip, (bx - nx * w, by - ny * w)],
               lerp((120, 24, 12), (255, 120, 34), (k % 3) / 2), INK, 3)
    if crown:
        p.poly([(196, 120), (200, 40), (232, 90), (260, 20), (288, 90), (320, 40), (324, 120)], (240, 190, 64), INK, 4)
        p.ell((250, 60, 270, 82), (220, 40, 50), INK, 2)
    # face
    for sx in (-1, 1):
        ex = 260 + sx * 38
        p.poly([(ex - 28, 178 + sx * -6), (ex + 28, 178 + sx * 6 - 10 + 12), (ex + 24, 196), (ex - 24, 196)],
               (255, 120, 40), INK, 3)
        p.ell((ex - 8, 180, ex + 8, 194), (255, 236, 160))
        p.line([(ex - 34, 160 + sx * 6), (ex + 30, 176 - sx * 6)], INK, 9)
    p.rect((228, 224, 292, 250), (236, 232, 224), INK, 3)
    for k in range(1, 6):
        p.line([(228 + k * 10.6, 224), (228 + k * 10.6, 250)], INK, 2)
    if crown:
        p.poly([(196, 232), (260, 300), (324, 232), (290, 250), (230, 250)], (30, 24, 22), INK, 2)
    img = p.done()
    # fade the lower body into smoke
    a = np.asarray(img.getchannel("A"), float)
    fade = np.clip((Hd - np.arange(Hd)) / 330.0, 0, 1)[:, None]
    fade = np.where(np.arange(Hd)[:, None] < 640, 1.0, fade)
    img.putalpha(Image.fromarray((a * fade).astype("uint8")))
    # eye glow
    g = Image.new("RGBA", (Wd, Hd), (0, 0, 0, 0))
    gd = ImageDraw.Draw(g)
    for sx in (-1, 1):
        ex = 260 + sx * 38
        gd.ellipse((ex - 40, 160, ex + 40, 222), fill=(255, 110, 30, 150))
    g = g.filter(ImageFilter.GaussianBlur(14))
    return Image.alpha_composite(g, img)


def soul(scale=1.0, pose="stand"):
    """Small pale-yellow soul with a rope around the neck."""
    Wd, Hd = 220, 330
    p = P((Wd, Hd), 3)
    cx = Wd / 2
    pale, tan = (255, 232, 150), (236, 196, 120)
    # halo
    for r, a in ((105, 40), (80, 70)):
        p.ell((cx - r, 130 - r, cx + r, 130 + r), (255, 220, 110, a))
    if pose == "kneel":
        p.rrect((cx - 52, 200, cx + 52, 300), 20, pale, INK, 3)
        p.ell((cx - 60, 270, cx + 8, 300), pale, INK, 3)
    else:
        for dx in (-17, 17):
            p.rrect((cx + dx - 17, 190, cx + dx + 17, 316), 10, pale, INK, 3)
        p.rect((cx - 36, 180, cx + 36, 214), (222, 170, 80), INK, 2)
    p.rrect((cx - 34, 100, cx + 34, 215), 16, tan, INK, 3)
    p.line([(cx - 34, 120), (cx - 6, 200), (cx - 20, 215)], pale, 18)          # janeu / cloth
    p.line([(cx - 28, 135), (cx + 6, 168), (cx + 28, 138)], tan, 15)            # folded arms
    p.ell((cx - 34, 131, cx - 20, 147), tan, INK, 2)
    p.ell((cx + 20, 131, cx + 34, 147), tan, INK, 2)
    p.ell((cx - 30, 38, cx + 30, 106), tan, INK, 3)
    p.ell((cx - 14, 20, cx + 14, 44), (46, 30, 22), INK, 2)                      # topknot
    p.arc((cx - 30, 36, cx + 30, 70), 190, 350, (46, 30, 22), 8)
    p.ell((cx - 15, 66, cx - 7, 74), INK)
    p.ell((cx + 7, 66, cx + 15, 74), INK)
    p.arc((cx - 8, 82, cx + 8, 94), 200, 340, INK, 2)
    p.ell((cx - 38, 96, cx + 38, 114), None, (150, 108, 56), 6)                   # rope loop
    img = p.done()
    if scale != 1.0:
        img = img.resize((int(Wd * scale), int(Hd * scale)), Image.LANCZOS)
    return img


def vishnudoot():
    Wd, Hd = 300, 560
    p = P((Wd, Hd), 2)
    cx = Wd / 2
    for r, a in ((190, 36), (140, 60), (100, 90)):
        p.ell((cx - r, 170 - r, cx + r, 170 + r), (255, 226, 130, a))
    p.poly([(cx - 70, 560), (cx - 50, 250), (cx + 50, 250), (cx + 70, 560)], (250, 244, 228), (200, 160, 70), 4)
    p.rrect((cx - 56, 170, cx + 56, 330), 24, (255, 214, 96), (200, 150, 50), 4)
    p.line([(cx - 56, 220), (cx - 100, 330), (cx - 84, 400)], (250, 244, 228), 26)
    p.line([(cx + 56, 220), (cx + 112, 150), (cx + 96, 80)], (250, 244, 228), 26)
    p.ell((cx + 80, 56, cx + 116, 92), (238, 190, 130), (200, 150, 50), 3)
    p.ell((cx - 44, 70, cx + 44, 178), (238, 190, 130), (200, 150, 50), 4)
    p.poly([(cx - 46, 90), (cx - 40, 28), (cx - 14, 52), (cx, 10), (cx + 14, 52), (cx + 40, 28), (cx + 46, 90)],
           (255, 212, 80), (200, 150, 50), 3)
    p.ell((cx - 4, 98, cx + 4, 108), (210, 40, 50))
    for sx in (-1, 1):
        p.arc((cx + sx * 16 - 9, 118, cx + sx * 16 + 9, 130), 200, 340, INK, 3)
    p.arc((cx - 10, 144, cx + 10, 158), 20, 160, INK, 3)
    return p.done()


def chitragupta():
    Wd, Hd = 360, 420
    p = P((Wd, Hd), 2)
    cx = 180
    p.poly([(cx - 90, 420), (cx - 70, 200), (cx + 70, 200), (cx + 90, 420)], (232, 224, 204), INK, 4)
    p.rrect((cx - 60, 130, cx + 60, 300), 26, (206, 120, 50), INK, 4)
    p.ell((cx - 44, 38, cx + 44, 134), (214, 160, 110), INK, 4)
    p.ell((cx - 52, 10, cx + 52, 70), (240, 150, 40), INK, 4)
    p.arc((cx - 20, 90, cx + 20, 112), 20, 160, INK, 3)
    for sx in (-1, 1):
        p.ell((cx + sx * 16 - 5, 80, cx + sx * 16 + 5, 90), INK)
    p.poly([(cx - 20, 106), (cx + 20, 106), (cx + 12, 126), (cx - 12, 126)], (30, 22, 18))
    p.line([(cx + 56, 210), (cx + 120, 250), (cx + 150, 300)], (206, 120, 50), 26)
    p.line([(cx + 150, 300), (cx + 168, 230)], (250, 244, 230), 6)
    return p.done()


def ledger(scale=1.0):
    Wd, Hd = 620, 420
    p = P((Wd, Hd), 2)
    p.ell((10, 40, 610, 400), (255, 200, 90, 60))
    p.poly([(40, 120), (310, 90), (310, 380), (40, 400)], (246, 234, 200), INK, 5)
    p.poly([(310, 90), (580, 120), (580, 400), (310, 380)], (240, 226, 190), INK, 5)
    for side in (0, 1):
        for k in range(9):
            y = 150 + k * 26
            x0, x1 = (70, 280) if side == 0 else (340, 550)
            p.line([(x0, y), (x1 - (k % 3) * 40, y - (10 if side == 0 else -10) * 0.4)], (96, 70, 40), 3)
    p.line([(310, 90), (310, 380)], INK, 5)
    img = p.done()
    return img.resize((int(Wd * scale), int(Hd * scale)), Image.LANCZOS) if scale != 1 else img


def person_silhouette(col=(30, 22, 20), sit=False, scale=1.0):
    Wd, Hd = 200, 340
    p = P((Wd, Hd), 2)
    cx = 100
    if sit:
        p.rrect((cx - 70, 190, cx + 70, 330), 40, col)
        p.rrect((cx - 44, 90, cx + 44, 250), 26, col)
    else:
        p.rrect((cx - 50, 170, cx + 50, 340), 20, col)
        p.rrect((cx - 46, 80, cx + 46, 230), 26, col)
    p.ell((cx - 36, 6, cx + 36, 90), col)
    img = p.done()
    return img.resize((int(Wd * scale), int(Hd * scale)), Image.LANCZOS) if scale != 1 else img


def diya(p, x, y, s=1.0):
    p.poly([(x - 30 * s, y - 6 * s), (x + 30 * s, y - 6 * s), (x + 20 * s, y + 18 * s), (x - 20 * s, y + 18 * s)],
           (170, 86, 40), INK, 3)
    p.poly([(x, y - 56 * s), (x - 11 * s, y - 8 * s), (x + 11 * s, y - 8 * s)], (255, 190, 60), INK, 2)
    p.poly([(x, y - 38 * s), (x - 5 * s, y - 8 * s), (x + 5 * s, y - 8 * s)], (255, 246, 200))


# ------------------------------------------------------------------ scenes
def _sprite(img, x, y, bob=6, sway=1.0, ph=0.0, name="", flip=False, hand=None, neck=None, alpha=1.0):
    if flip:
        img = img.transpose(Image.FLIP_LEFT_RIGHT)
    return {"img": img, "x": x, "y": y, "bob": bob, "sway": sway, "ph": ph, "name": name,
            "hand": hand, "neck": neck, "alpha": alpha}


def _scaled(img, s):
    return img.resize((max(1, int(img.width * s)), max(1, int(img.height * s))), Image.LANCZOS)


def _tex(img, seed, amt=0.07):
    n = noise_tex(BW // 3, BH // 3, seed, (3, 8, 20)).resize((BW, BH), Image.BICUBIC)
    a = (np.asarray(n, float) / 255 - 0.5) * 2 * amt * 255
    arr = np.clip(np.asarray(img, float) + a[..., None], 0, 255).astype("uint8")
    return Image.fromarray(arr)


def _hell_sky(seed, n_discs=2, warm=1.0):
    rng = random.Random(seed)
    img = vgrad(BW, BH, [(0, (96, 28, 8)), (0.35, (200, 84, 24)), (0.6, (250, 150, 50)), (1, (255, 190, 80))])
    discs(img, rng, n_discs, 0.16)
    return img, rng


def scene_march(seed, variant="march"):
    img, rng = _hell_sky(seed, 2)
    d = ImageDraw.Draw(img)
    y0 = int(BH * 0.55)
    dunes(d, BW, BH, y0, [((180, 88, 28), 60, -60), ((152, 68, 20), 80, 20), ((124, 52, 16), 96, 100)], rng)
    img = lava_ground(img, int(BH * 0.68), rng)
    yd1 = yamdoot("mace", tint=0)
    yd2 = yamdoot("whip", tint=1)
    sl = soul(1.5, "stand")
    s1, s2 = (_scaled(yd1, 1.35), _scaled(yd2, 1.05))
    sp = [
        _sprite(s1, 150, BH * 0.80, 5, 0.8, 0, "yd1", hand=(int(14 * 1.35), int(560 * 1.35))),
        _sprite(s2, BW - 150, BH * 0.74, 5, 0.8, 1.7, "yd2", hand=(int(30 * 1.05), int(600 * 1.05))),
        _sprite(sl, BW * 0.52, BH * 0.76, 7, 1.4, 0.4, "soul", neck=(int(110 * 1.5), int(105 * 1.5))),
    ]
    return {"bg": img, "sprites": sp, "rope": ("yd1", "soul"), "glows": [],
            "fx": {"embers": (255, 150, 50), "fog": ((255, 150, 70), 0.20), "flash": False, "rays": False}}


def scene_arrive(seed):
    img, rng = _hell_sky(seed + 3, 1)
    d = ImageDraw.Draw(img)
    y0 = int(BH * 0.58)
    dunes(d, BW, BH, y0, [((186, 92, 30), 50, -50), ((148, 64, 20), 70, 30), ((118, 48, 14), 90, 110)], rng)
    img = lava_ground(img, int(BH * 0.70), rng)
    sp = [
        _sprite(_scaled(yamdoot("whip"), 1.25), BW * 0.30, BH * 0.78, 5, 0.9, 0, "yd1"),
        _sprite(_scaled(yamdoot("mace", tint=1), 0.9), BW * 0.80, BH * 0.72, 5, 0.9, 2, "yd2", flip=True),
        _sprite(_scaled(soul(1.4, "kneel"), 1.0), BW * 0.62, BH * 0.76, 4, 1.0, 1, "soul"),
    ]
    return {"bg": img, "sprites": sp, "rope": None, "glows": [],
            "fx": {"embers": (255, 140, 40), "fog": ((255, 130, 60), 0.22), "flash": True, "rays": False}}


def scene_river(seed):
    rng = random.Random(seed)
    img = vgrad(BW, BH, [(0, (10, 16, 44)), (0.45, (36, 52, 98)), (0.62, (70, 88, 130)), (1, (24, 30, 56))])
    stars_moon(img, rng)
    d = ImageDraw.Draw(img, "RGBA")
    yr = int(BH * 0.52)
    d.rectangle((0, yr, BW, int(BH * 0.70)), fill=(40, 62, 110))
    for k in range(70):
        y = rng.uniform(yr + 10, BH * 0.70)
        x = rng.uniform(-80, BW)
        d.line([(x, y), (x + rng.uniform(80, 240), y)], fill=(170, 196, 240, rng.randint(60, 150)), width=rng.choice([3, 4, 6]))
    dunes(d, BW, BH, yr - 8, [((18, 24, 44), 24, -10)], rng)
    for x in (80, 340, 700, 1040):
        dead_tree(d, x, yr + 4, rng.randint(200, 300))
    d.rectangle((0, int(BH * 0.70), BW, BH), fill=(30, 28, 44))
    for k in range(80):
        x, y = rng.uniform(0, BW), rng.uniform(BH * 0.71, BH)
        d.ellipse((x - 14, y - 4, x + 14, y + 4), fill=(46, 44, 66))
    sp = [
        _sprite(_scaled(yamdoot("mace", tint=1), 1.5), BW * 0.86, BH * 0.84, 5, 0.8, 0.5, "yd1", flip=True),
        _sprite(_scaled(soul(1.5, "kneel"), 1.0), BW * 0.28, BH * 0.80, 4, 1.0, 0, "soul"),
    ]
    return {"bg": _tex(img, seed), "sprites": sp, "rope": None, "glows": [(BW * 0.28, BH * 0.72, 260, (255, 220, 120), 70)],
            "fx": {"embers": (170, 200, 255), "fog": ((170, 190, 230), 0.34), "flash": True, "rays": False}}


def scene_forest(seed):
    rng = random.Random(seed)
    img = vgrad(BW, BH, [(0, (4, 10, 10)), (0.6, (14, 30, 28)), (1, (10, 18, 16))])
    d = ImageDraw.Draw(img, "RGBA")
    for k in range(18):
        x = rng.uniform(-40, BW + 40)
        w = rng.uniform(40, 150)
        sh = rng.uniform(0.35, 0.8)
        col = (int(20 * sh), int(26 * sh), int(22 * sh))
        d.rectangle((x - w / 2, 0, x + w / 2, BH * 0.78), fill=col)
        for v in range(3):
            vx = x + rng.uniform(-w, w)
            d.line([(vx, 0), (vx + rng.uniform(-30, 30), rng.uniform(300, 900))], fill=(30, 40, 30, 200), width=6)
    d.rectangle((0, int(BH * 0.74), BW, BH), fill=(16, 22, 18))
    for k in range(7):
        ex, ey = rng.uniform(80, BW - 80), rng.uniform(BH * 0.3, BH * 0.62)
        for dx in (-14, 14):
            d.ellipse((ex + dx - 8, ey - 5, ex + dx + 8, ey + 5), fill=(255, 220, 60, 255))
    sp = [
        _sprite(_scaled(yamdoot("mace", tint=1), 1.0), BW * 0.2, BH * 0.78, 4, 0.8, 0, "yd1"),
        _sprite(_scaled(yamdoot("mace", tint=0), 1.0), BW * 0.82, BH * 0.78, 4, 0.8, 2, "yd2", flip=True),
        _sprite(_scaled(soul(1.4, "stand"), 1.0), BW * 0.5, BH * 0.78, 5, 1.2, 1, "soul", neck=(150, 150)),
    ]
    return {"bg": _tex(img, seed), "sprites": sp, "rope": None,
            "glows": [(BW * 0.5, BH * 0.70, 380, (255, 214, 120), 95)],
            "fx": {"embers": (255, 220, 120), "fog": ((90, 120, 110), 0.30), "flash": False, "rays": False}}


def scene_gate(seed):
    rng = random.Random(seed)
    img = vgrad(BW, BH, [(0, (36, 16, 56)), (0.55, (120, 52, 88)), (0.8, (200, 100, 90)), (1, (90, 44, 70))])
    d = ImageDraw.Draw(img, "RGBA")
    d.ellipse((BW * 0.5 - 260, BH * 0.14 - 260, BW * 0.5 + 260, BH * 0.14 + 260), fill=(255, 190, 130, 40))
    bands = [(60, 120, 200), (210, 60, 50), (60, 160, 100), (240, 190, 70)]
    for cx, w, top in ((BW * 0.18, 260, BH * 0.24), (BW * 0.82, 260, BH * 0.24), (BW * 0.5, 340, BH * 0.18)):
        gy = BH * 0.66
        d.rectangle((cx - w / 2, top, cx + w / 2, gy), fill=(70, 44, 86), outline=INK, width=4)
        n = int((gy - top) / 70)
        for k in range(n):
            by = top + 14 + k * 70
            d.rectangle((cx - w / 2, by + 50, cx + w / 2, by + 58), fill=bands[k % 4])
            d.rounded_rectangle((cx - 16, by + 8, cx + 16, by + 44), radius=14, fill=(255, 210, 120, 255))
        d.polygon([(cx - w / 2 - 14, top), (cx + w / 2 + 14, top), (cx, top - 150)], fill=(236, 186, 70), outline=INK)
        d.line([(cx, top - 150), (cx, top - 210)], fill=INK, width=6)
    d.rectangle((0, int(BH * 0.66), BW, BH), fill=(70, 40, 64))
    d.pieslice((BW * 0.5 - 150, BH * 0.52, BW * 0.5 + 150, BH * 0.66 + 150), 180, 360, fill=(20, 8, 24))
    d.rectangle((BW * 0.5 - 150, BH * 0.595, BW * 0.5 + 150, BH * 0.66), fill=(20, 8, 24))
    for k in range(60):
        x, y = rng.uniform(0, BW), rng.uniform(BH * 0.68, BH)
        d.ellipse((x - 16, y - 4, x + 16, y + 4), fill=(96, 58, 90))
    sp = [
        _sprite(_scaled(yamdoot("mace", tint=1), 1.2), BW * 0.16, BH * 0.80, 4, 0.8, 0, "yd1"),
        _sprite(_scaled(yamdoot("mace", tint=0), 1.2), BW * 0.84, BH * 0.80, 4, 0.8, 2, "yd2", flip=True),
        _sprite(_scaled(soul(1.4, "stand"), 1.0), BW * 0.5, BH * 0.84, 5, 1.2, 1, "soul"),
    ]
    return {"bg": _tex(img, seed), "sprites": sp, "rope": None, "glows": [(BW * 0.5, BH * 0.6, 340, (255, 170, 100), 60)],
            "fx": {"embers": (255, 170, 110), "fog": ((170, 90, 130), 0.26), "flash": False, "rays": False}}


def scene_court(seed):
    rng = random.Random(seed)
    img = vgrad(BW, BH, [(0, (30, 12, 28)), (0.5, (86, 30, 44)), (1, (40, 16, 26))])
    d = ImageDraw.Draw(img, "RGBA")
    for k in range(4):
        x = 120 + k * 350
        d.rectangle((x, BH * 0.14, x + 80, BH * 0.70), fill=(120, 64, 74), outline=INK, width=4)
        d.rectangle((x - 18, BH * 0.14 - 26, x + 98, BH * 0.14), fill=(220, 170, 80), outline=INK, width=3)
        if k < 3:
            d.pieslice((x + 80, BH * 0.14 - 160, x + 430, BH * 0.14 + 190), 180, 360, fill=(20, 8, 20), outline=INK, width=4)
    d.rectangle((0, int(BH * 0.70), BW, BH), fill=(60, 24, 34))
    d.polygon([(BW * 0.40, BH * 0.70), (BW * 0.60, BH * 0.70), (BW * 0.92, BH), (BW * 0.08, BH)], fill=(150, 36, 46), outline=INK)
    d.polygon([(BW * 0.5 - 220, BH * 0.52), (BW * 0.5 + 220, BH * 0.52), (BW * 0.5 + 260, BH * 0.70), (BW * 0.5 - 260, BH * 0.70)],
              fill=(46, 20, 30), outline=INK)
    sp = [
        _sprite(_scaled(yamdoot("mace", crown=True, tint=0), 1.1), BW * 0.5, BH * 0.64, 3, 0.5, 0, "king"),
        _sprite(_scaled(chitragupta(), 1.0), BW * 0.19, BH * 0.78, 3, 0.8, 1, "cg"),
        _sprite(_scaled(ledger(), 1.0), BW * 0.52, BH * 0.78, 8, 0.0, 0.5, "ledger"),
        _sprite(_scaled(soul(1.3, "kneel"), 1.0), BW * 0.80, BH * 0.86, 4, 1.0, 2, "soul"),
    ]
    return {"bg": _tex(img, seed), "sprites": sp, "rope": None,
            "glows": [(BW * 0.52, BH * 0.70, 330, (255, 200, 100), 130)],
            "fx": {"embers": (255, 190, 100), "fog": ((150, 70, 90), 0.20), "flash": False, "rays": False}}


def scene_home(seed):
    rng = random.Random(seed)
    img = vgrad(BW, BH, [(0, (52, 34, 28)), (0.6, (112, 72, 50)), (1, (60, 40, 30))])
    d = ImageDraw.Draw(img, "RGBA")
    for k in range(0, BW, 90):
        d.line([(k, 0), (k, BH * 0.7)], fill=(50, 30, 24, 120), width=3)
    d.rectangle((0, int(BH * 0.70), BW, BH), fill=(44, 28, 20))
    for k in range(10):
        d.line([(0, BH * 0.70 + k * 130), (BW, BH * 0.70 + k * 130)], fill=(28, 18, 12, 220), width=4)
    d.pieslice((BW * 0.68, BH * 0.20, BW * 0.98, BH * 0.28), 180, 360, fill=(255, 170, 80, 230), outline=INK, width=5)
    d.rectangle((BW * 0.68, BH * 0.24, BW * 0.98, BH * 0.70), fill=(255, 170, 80, 230), outline=INK, width=5)
    d.polygon([(BW * 0.12, BH * 0.62), (BW * 0.70, BH * 0.62), (BW * 0.74, BH * 0.78), (BW * 0.08, BH * 0.78)], fill=(120, 80, 48), outline=INK)
    d.polygon([(BW * 0.14, BH * 0.60), (BW * 0.66, BH * 0.60), (BW * 0.70, BH * 0.70), (BW * 0.10, BH * 0.70)], fill=(236, 228, 210), outline=INK)
    d.ellipse((BW * 0.14, BH * 0.575, BW * 0.30, BH * 0.64), fill=(222, 176, 130), outline=INK, width=4)
    p = P((BW, BH), 1)
    diya(p, BW * 0.10, BH * 0.76, 2.2)
    img = Image.alpha_composite(img.convert("RGBA"), p.done()).convert("RGB")
    yd = _scaled(yamdoot("mace", tint=1), 0.78)
    sp = [
        _sprite(yd, BW * 0.83, BH * 0.70, 3, 0.5, 0, "yd1", alpha=0.7),
        _sprite(person_silhouette(sit=True, scale=1.5), BW * 0.30, BH * 0.90, 3, 0.8, 0, "p1"),
        _sprite(person_silhouette(sit=True, scale=1.3), BW * 0.52, BH * 0.92, 3, 0.8, 1.5, "p2"),
        _sprite(person_silhouette(sit=True, scale=1.1), BW * 0.68, BH * 0.93, 3, 0.8, 3, "p3"),
    ]
    return {"bg": _tex(img, seed), "sprites": sp, "rope": None,
            "glows": [(BW * 0.10, BH * 0.70, 380, (255, 190, 90), 120), (BW * 0.83, BH * 0.46, 420, (255, 130, 40), 90)],
            "fx": {"embers": (255, 190, 100), "fog": ((120, 70, 40), 0.16), "flash": False, "rays": False}}


def scene_tulsi(seed):
    rng = random.Random(seed)
    img = vgrad(BW, BH, [(0, (70, 38, 30)), (0.5, (180, 110, 60)), (1, (96, 60, 38))])
    d = ImageDraw.Draw(img, "RGBA")
    d.rectangle((0, int(BH * 0.64), BW, BH), fill=(120, 80, 52))
    d.polygon([(BW * 0.2, BH * 0.10), (BW * 0.5, BH * 0.10), (BW * 0.9, BH * 0.7), (BW * 0.3, BH * 0.7)], fill=(255, 220, 140, 40))
    cx, base = BW * 0.5, BH * 0.64
    d.rectangle((cx - 190, base - 150, cx + 190, base), fill=(200, 140, 96), outline=INK, width=5)
    d.rectangle((cx - 120, base - 210, cx + 120, base - 150), fill=(184, 124, 84), outline=INK, width=5)
    d.pieslice((cx - 70, base - 300, cx + 70, base - 140), 180, 360, fill=(60, 34, 26), outline=INK)
    d.rectangle((cx - 70, base - 220, cx + 70, base - 150), fill=(60, 34, 26))
    d.rounded_rectangle((cx - 80, base - 330, cx + 80, base - 200), radius=26, fill=(176, 100, 60), outline=INK, width=5)
    for k in range(30):
        a = k * 2.4
        r = 20 + (k % 6) * 22
        lx, ly = cx + math.cos(a) * r * 1.6, base - 420 + math.sin(a) * r * 0.9 - (k % 4) * 30
        d.ellipse((lx - 26, ly - 14, lx + 26, ly + 14), fill=(60 + (k % 3) * 20, 140 + (k % 4) * 14, 60), outline=INK)
    d.line([(cx, base - 330), (cx, base - 460)], fill=(50, 100, 50), width=10)
    p = P((BW, BH), 1)
    diya(p, cx - 330, base + 40, 2.2)
    diya(p, cx + 330, base + 40, 2.2)
    p.ell((cx - 70, base + 60, cx + 70, base + 190), (210, 170, 70), INK, 5)
    p.rrect((cx - 40, base + 30, cx + 40, base + 80), 12, (200, 160, 60), INK, 4)
    img = Image.alpha_composite(img.convert("RGBA"), p.done()).convert("RGB")
    sp = [_sprite(person_silhouette(sit=True, scale=1.3, col=(54, 34, 26)), BW * 0.16, BH * 0.9, 3, 0.8, 0, "p1"),
          _sprite(person_silhouette(sit=True, scale=1.2, col=(54, 34, 26)), BW * 0.86, BH * 0.92, 3, 0.8, 2, "p2")]
    return {"bg": _tex(img, seed), "sprites": sp, "rope": None,
            "glows": [(cx - 330, base, 340, (255, 190, 90), 120), (cx + 330, base, 340, (255, 190, 90), 120), (cx, base + 120, 260, (255, 230, 150), 90)],
            "fx": {"embers": (255, 210, 120), "fog": ((255, 210, 140), 0.14), "flash": False, "rays": True}}


def scene_ghat(seed):
    rng = random.Random(seed)
    img = vgrad(BW, BH, [(0, (250, 176, 120)), (0.4, (255, 220, 170)), (0.55, (200, 214, 226)), (1, (120, 110, 100))])
    d = ImageDraw.Draw(img, "RGBA")
    d.ellipse((BW * 0.5 - 200, BH * 0.30 - 200, BW * 0.5 + 200, BH * 0.30 + 200), fill=(255, 236, 170, 120))
    d.rectangle((0, int(BH * 0.46), BW, int(BH * 0.62)), fill=(110, 150, 180))
    for k in range(40):
        y = rng.uniform(BH * 0.47, BH * 0.61)
        x = rng.uniform(-60, BW)
        d.line([(x, y), (x + rng.uniform(60, 200), y)], fill=(236, 246, 255, 150), width=4)
    dunes(d, BW, BH, int(BH * 0.46), [((70, 100, 80), 30, -8)], rng)
    for k in range(7):
        d.rectangle((0, BH * 0.62 + k * 118, BW, BH * 0.62 + (k + 1) * 118), fill=lerp((170, 150, 130), (110, 98, 90), k / 7), outline=INK, width=3)
    p = P((BW, BH), 1)
    p.ell((BW * 0.5 - 260, BH * 0.80, BW * 0.5 + 260, BH * 0.89), (40, 110, 60), INK, 4)
    p.ell((BW * 0.5 - 60, BH * 0.795, BW * 0.5 + 60, BH * 0.84), (250, 246, 232), INK, 3)
    for k in range(6):
        p.ell((BW * 0.5 - 40 + k * 14, BH * 0.80 + (k % 2) * 8, BW * 0.5 - 34 + k * 14, BH * 0.806 + (k % 2) * 8), (90, 70, 50))
    diya(p, BW * 0.5 + 330, BH * 0.86, 2.0)
    img = Image.alpha_composite(img.convert("RGBA"), p.done()).convert("RGB")
    sp = [_sprite(person_silhouette(sit=True, scale=1.9, col=(60, 40, 30)), BW * 0.16, BH * 0.62, 3, 0.8, 0, "p1")]
    return {"bg": _tex(img, seed), "sprites": sp, "rope": None,
            "glows": [(BW * 0.5 + 330, BH * 0.80, 260, (255, 190, 90), 110)],
            "fx": {"embers": (255, 220, 150), "fog": ((255, 236, 210), 0.18), "flash": False, "rays": True}}


def scene_light(seed):
    rng = random.Random(seed)
    img = vgrad(BW, BH, [(0, (255, 238, 180)), (0.5, (255, 200, 110)), (1, (220, 130, 60))])
    d = ImageDraw.Draw(img, "RGBA")
    for k in range(9):
        a0 = math.radians(60 + k * 7.5)
        d.polygon([(BW * 0.5, -80), (BW * 0.5 + math.cos(a0) * 3000, math.sin(a0) * 3000),
                   (BW * 0.5 + math.cos(a0 + 0.06) * 3000, math.sin(a0 + 0.06) * 3000)], fill=(255, 250, 220, 70))
    for k in range(14):
        x, y = rng.uniform(-80, BW), rng.uniform(BH * 0.55, BH)
        for dx, dy, r in ((0, 0, 120), (110, 20, 90), (-110, 24, 80)):
            d.ellipse((x + dx - r * 1.6, y + dy - r * 0.6, x + dx + r * 1.6, y + dy + r * 0.6), fill=(255, 240, 210, 190))
    sp = [
        _sprite(_scaled(vishnudoot(), 1.55), BW * 0.20, BH * 0.86, 9, 1.0, 0, "v1"),
        _sprite(_scaled(vishnudoot(), 1.55), BW * 0.80, BH * 0.86, 9, 1.0, 2, "v2", flip=True),
        _sprite(_scaled(soul(1.5, "stand"), 1.0), BW * 0.5, BH * 0.70, 16, 1.0, 1, "soul"),
    ]
    return {"bg": _tex(img, seed, 0.04), "sprites": sp, "rope": None,
            "glows": [(BW * 0.5, BH * 0.58, 520, (255, 250, 220), 150)],
            "fx": {"embers": (255, 246, 200), "fog": ((255, 240, 200), 0.18), "flash": False, "rays": True}}


def scene_heaven(seed):
    rng = random.Random(seed)
    img = vgrad(BW, BH, [(0, (150, 190, 240)), (0.45, (255, 226, 170)), (1, (255, 200, 120))])
    d = ImageDraw.Draw(img, "RGBA")
    cx = BW * 0.5
    d.rectangle((cx - 220, BH * 0.30, cx + 220, BH * 0.62), fill=(255, 238, 190), outline=INK, width=4)
    for k in range(4):
        d.rectangle((cx - 190 + k * 100, BH * 0.34, cx - 150 + k * 100, BH * 0.62), fill=(236, 190, 90), outline=INK, width=3)
    d.polygon([(cx - 250, BH * 0.30), (cx + 250, BH * 0.30), (cx, BH * 0.20)], fill=(240, 190, 70), outline=INK)
    d.polygon([(cx - 60, BH * 0.20), (cx + 60, BH * 0.20), (cx, BH * 0.14)], fill=(240, 190, 70), outline=INK)
    for k in range(8):
        d.rectangle((cx - 300 + k * 6, BH * 0.62 + k * 36, cx + 300 - k * 6, BH * 0.62 + (k + 1) * 36), fill=(255, 244, 220, 230), outline=(200, 160, 90, 255), width=3)
    for k in range(16):
        x, y = rng.uniform(-80, BW), rng.uniform(BH * 0.6, BH)
        for dx, dy, r in ((0, 0, 130), (120, 22, 100), (-120, 26, 90)):
            d.ellipse((x + dx - r * 1.6, y + dy - r * 0.6, x + dx + r * 1.6, y + dy + r * 0.6), fill=(255, 250, 240, 220))
    sp = [_sprite(_scaled(vishnudoot(), 1.1), BW * 0.38, BH * 0.78, 7, 1.0, 0, "v1"),
          _sprite(_scaled(soul(1.2, "stand"), 1.0), BW * 0.58, BH * 0.78, 7, 1.0, 1, "soul")]
    return {"bg": _tex(img, seed, 0.04), "sprites": sp, "rope": None,
            "glows": [(BW * 0.5, BH * 0.45, 600, (255, 240, 190), 130)],
            "fx": {"embers": (255, 240, 180), "fog": ((255, 244, 220), 0.16), "flash": False, "rays": True}}


def scene_banyan(seed):
    rng = random.Random(seed)
    img = vgrad(BW, BH, [(0, (170, 140, 190)), (0.4, (250, 190, 150)), (0.62, (230, 220, 200)), (1, (70, 120, 60))])
    d = ImageDraw.Draw(img, "RGBA")
    d.rectangle((BW * 0.5, BH * 0.50, BW, BH * 0.66), fill=(120, 170, 200))
    for k in range(30):
        y = rng.uniform(BH * 0.51, BH * 0.65)
        x = rng.uniform(BW * 0.5, BW)
        d.line([(x, y), (x + rng.uniform(60, 160), y)], fill=(240, 250, 255, 150), width=4)
    d.rectangle((0, int(BH * 0.66), BW, BH), fill=(78, 130, 66))
    tx = BW * 0.30
    d.polygon([(tx - 90, BH * 0.70), (tx - 50, BH * 0.34), (tx + 50, BH * 0.34), (tx + 110, BH * 0.70)], fill=(116, 82, 56), outline=INK)
    for k in range(7):
        rx = tx - 300 + k * 100
        d.line([(rx, BH * 0.32), (rx + rng.uniform(-20, 20), BH * 0.66)], fill=(96, 66, 44), width=10)
    for k in range(60):
        a = k * 0.55
        lx, ly = tx + math.cos(a) * rng.uniform(100, 480), BH * 0.27 + math.sin(a) * rng.uniform(40, 170)
        d.ellipse((lx - 70, ly - 36, lx + 70, ly + 36), fill=(44 + (k % 4) * 10, 120 + (k % 5) * 12, 52), outline=INK)
    for k in range(90):
        x, y = rng.uniform(0, BW), rng.uniform(BH * 0.68, BH)
        d.ellipse((x - 5, y - 5, x + 5, y + 5), fill=rng.choice([(255, 230, 120), (250, 250, 250), (240, 130, 120)]))
    sp = [_sprite(_scaled(soul(1.4, "stand"), 1.0), BW * 0.20, BH * 0.78, 5, 1.0, 0, "soul")]
    return {"bg": _tex(img, seed, 0.05), "sprites": sp, "rope": None, "glows": [],
            "fx": {"embers": (255, 240, 170), "fog": ((255, 226, 200), 0.14), "flash": False, "rays": False}}


def scene_earth(seed, text=""):
    """Everyday-life scene: reuse the cartoon village engine, extended to full 9:16."""
    try:
        from scenes import make_scene, story_profile
        sq = make_scene(story_profile([text or "गाँव"]), 0, 1, text or "गाँव").convert("RGB")
    except Exception:
        sq = vgrad(1080, 1080, [(0, (150, 200, 240)), (0.6, (255, 226, 180)), (1, (150, 110, 70))])
    big = sq.resize((BW, BW), Image.LANCZOS)
    bgb = sq.resize((BW // 8, BH // 8)).filter(ImageFilter.GaussianBlur(3)).resize((BW, BH), Image.BICUBIC)
    bgb = Image.blend(bgb, Image.new("RGB", (BW, BH), (20, 14, 10)), 0.35)
    bgb.paste(big, (0, (BH - BW) // 2))
    return {"bg": bgb, "sprites": [], "rope": None, "glows": [],
            "fx": {"embers": (255, 226, 150), "fog": ((255, 230, 190), 0.10), "flash": False, "rays": False}}


SCENES = {"home": scene_home, "tulsi": scene_tulsi, "arrive": scene_arrive, "march": scene_march,
          "river": scene_river, "forest": scene_forest, "gate": scene_gate, "court": scene_court,
          "ghat": scene_ghat, "light": scene_light, "heaven": scene_heaven, "banyan": scene_banyan}


def make_myth_scene(kind, seed=1, text=""):
    if kind == "earth":
        return scene_earth(seed, text)
    return SCENES.get(kind, scene_march)(seed)
