"""Hindi katha reel generator (cartoon-scene style) + Instagram auto-poster.

Look matched to reference reel:
- 1080x1920, 30 fps, black top bar with a two-tone title (white + gold keyword)
- square cartoon scene in the middle, changes with every spoken line
  (smooth zoom/pan, soft cross-fade, glowing floating particles, vignette)
- black bottom bar with the spoken line, key words in gold
- @handle watermark that hops between corners, big Instagram end card
- calm, warm Hindi storyteller voice with steady pacing
"""

import asyncio
import base64
import bisect
import glob
import json
import math
import os
import random
import re
import tempfile
import time
import wave
from pathlib import Path
from urllib.parse import quote

import edge_tts
import numpy as np
import requests
from moviepy.editor import AudioFileClip, CompositeAudioClip, VideoClip
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

# ----------------------------------------------------------------- settings
W, H, FPS = 1080, 1920, 30
TOP_H, SC = 420, 1080            # top bar height, square scene size
BIG = 1320                       # larger canvas so zoom + pan have clean travel
TITLE_CY, CAPTION_CY = 210, 1690
GOLD = (248, 176, 40)
WHITE = (255, 255, 255)

VOICE = os.getenv("VOICE", "hi-IN-MadhurNeural")       # female: hi-IN-SwaraNeural
HANDLE = os.getenv("HANDLE", "garud_puran_vani")       # page handle on reel & end card
IMAGE_PROVIDER = os.getenv("IMAGE_PROVIDER", "auto")   # auto | gemini | pollinations | procedural
TTS_PROVIDER = os.getenv("TTS_PROVIDER", "auto")       # auto | edge | gemini | gtts
GEMINI_VOICE = os.getenv("GEMINI_VOICE", "Charon")     # Gemini TTS voice (e.g. Kore, Aoede = female)
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
DRY_RUN = os.getenv("DRY_RUN") == "1"
GRAPH = "https://graph.facebook.com/v21.0"

STYLE = (
    "flat 2D vector cartoon illustration, Indian village, warm earthy colours, simple "
    "characters with round heads and small black dot eyes, soft golden light, clean shapes, "
    "no text, no watermark, square composition"
)


# -------------------------------------------------- Gemini model auto-picker
_models = {}


def gemini_model(kind):
    env = {"text": "GEMINI_MODEL", "image": "GEMINI_IMAGE_MODEL", "tts": "GEMINI_TTS_MODEL"}[kind]
    if os.getenv(env):
        return os.environ[env]
    if kind in _models:
        return _models[kind]
    key = os.environ["GEMINI_API_KEY"]
    names, token = [], None
    while True:
        r = requests.get(
            f"{GEMINI_BASE}/models",
            headers={"x-goog-api-key": key},
            timeout=30,
            params={"pageSize": 1000, **({"pageToken": token} if token else {})},
        )
        r.raise_for_status()
        j = r.json()
        names += [
            m["name"].split("/")[-1]
            for m in j.get("models", [])
            if "generateContent" in m.get("supportedGenerationMethods", [])
        ]
        token = j.get("nextPageToken")
        if not token:
            break

    def ver(n):
        m = re.search(r"gemini-(\d+(?:\.\d+)*)", n)
        return tuple(int(x) for x in m.group(1).split(".")) if m else (0,)

    bad = (
        "image",
        "tts",
        "live",
        "audio",
        "omni",
        "robotics",
        "computer",
        "transcribe",
        "translate",
        "lite",
    )
    if kind == "text":
        c = [n for n in names if re.fullmatch(r"gemini-[\d.]+-flash", n)] or [
            n for n in names if "flash" in n and not any(b in n for b in bad)
        ]
    elif kind == "image":
        c = [n for n in names if "image" in n and "flash" in n] or [n for n in names if "image" in n]
    else:
        c = [n for n in names if "tts" in n and "flash" in n and "lite" not in n] or [
            n for n in names if "tts" in n
        ]
    if not c:
        raise RuntimeError(f"no Gemini {kind} model available for this API key")
    c.sort(key=lambda n: (ver(n), "preview" not in n), reverse=True)
    _models[kind] = c[0]
    print(f"using Gemini {kind} model: {c[0]}")
    return c[0]


# --------------------------------------------------------------------- fonts
def find_font():
    if os.getenv("FONT_PATH"):
        return os.environ["FONT_PATH"]
    for pat in [
        "fonts/NotoSansDevanagari*Bold*.ttf",
        "fonts/*.ttf",
        "/usr/share/fonts/**/NotoSansDevanagari-Bold.ttf",
        "/usr/share/fonts/**/NotoSansDevanagari*.ttf",
        "C:/Windows/Fonts/Nirmala*.ttf",
        "/Library/Fonts/*Devanagari*.ttf",
    ]:
        hits = glob.glob(pat, recursive=True)
        if hits:
            return hits[0]
    raise SystemExit("Devanagari font not found. Put NotoSansDevanagari-Bold.ttf in ./fonts or set FONT_PATH.")


def font(size):
    return ImageFont.truetype(find_font(), size, layout_engine=ImageFont.Layout.RAQM)


def latin_font(size):
    for p in [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "/Library/Fonts/Arial Bold.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
    ]:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return font(size)


# ------------------------------------------------------- text sprites (gold words)
PUNCT = ",।?.!\"'“”‘’:;-–—…"


def norm(w):
    return w.strip(PUNCT)


def text_sprite(text, highlights, size, max_lines, line_gap=1.45, maxw=W - 150):
    hl = {norm(x) for ph in (highlights or []) for x in str(ph).split()}
    tmp = ImageDraw.Draw(Image.new("RGBA", (W, 10)))
    while True:
        f = font(size)
        space = tmp.textlength(" ", font=f)
        lines, cur = [[]], 0
        for w in text.split():
            ww = tmp.textlength(w, font=f)
            add = ww if not lines[-1] else ww + space
            if cur + add > maxw and lines[-1]:
                lines.append([])
                cur, add = 0, ww
            lines[-1].append((w, ww))
            cur += add
        if len(lines) <= max_lines or size <= 40:
            break
        size -= 4
    lh = int(size * line_gap)
    img = Image.new("RGBA", (W, lh * len(lines) + 20), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for li, ln in enumerate(lines):
        total = sum(ww for _, ww in ln) + space * (len(ln) - 1)
        x = (W - total) / 2
        for w, ww in ln:
            d.text((x, 10 + li * lh), w, font=f, fill=(GOLD if norm(w) in hl else WHITE) + (255,))
            x += ww + space
    return img


def auto_highlights(line):
    ws = sorted({norm(w) for w in line.split() if len(norm(w)) > 3}, key=len, reverse=True)
    return ws[:2]


def instagram_icon(size):
    yy, xx = np.mgrid[0:size, 0:size]
    t = np.clip((xx + (size - yy)) / (2.0 * size), 0, 1)[..., None]
    stops = np.array([(253, 200, 48), (238, 42, 123), (98, 40, 215)], dtype=float)
    col = np.where(
        t < 0.5,
        stops[0] + (stops[1] - stops[0]) * (t * 2),
        stops[1] + (stops[2] - stops[1]) * ((t - 0.5) * 2),
    )
    ic = Image.fromarray(col.astype("uint8"), "RGB").convert("RGBA")
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, size - 1, size - 1), radius=int(size * 0.26), fill=255)
    ic.putalpha(m)
    d, p, lw = ImageDraw.Draw(ic), int(size * 0.2), max(3, size // 20)
    d.rounded_rectangle((p, p, size - p, size - p), radius=int(size * 0.17), outline=WHITE, width=lw)
    c, r = size // 2, int(size * 0.19)
    d.ellipse((c - r, c - r, c + r, c + r), outline=WHITE, width=lw)
    d.ellipse(
        (
            size - p - int(size * 0.12),
            p + int(size * 0.05),
            size - p - int(size * 0.05),
            p + int(size * 0.12),
        ),
        fill=WHITE,
    )
    return ic


def handle_sprite(size=32):
    f = latin_font(size)
    t = f"@{HANDLE}"
    tw = int(ImageDraw.Draw(Image.new("L", (10, 10))).textlength(t, font=f))
    ic = instagram_icon(size + 6)
    img = Image.new("RGBA", (tw + ic.width + 14, ic.height + 4), (0, 0, 0, 0))
    img.paste(ic, (0, 2), ic)
    ImageDraw.Draw(img).text((ic.width + 12, 2), t, font=f, fill=(255, 255, 255, 235))
    return img


# ----------------------------------------------------------- procedural cartoon scene
SKIES = [
    ((255, 222, 170), (247, 160, 98)),
    ((250, 205, 150), (232, 120, 84)),
    ((135, 185, 230), (252, 228, 182)),
    ((46, 48, 104), (206, 118, 96)),
]
KURTAS = [(240, 172, 44), (62, 104, 164), (182, 62, 62), (72, 142, 92), (150, 84, 160)]


def draw_person(d, cx, gy, s, kurta, smile=True):
    skin, dark = (238, 188, 140), (28, 20, 18)
    d.ellipse(
        (cx - 38 * s, gy - 10 * s, cx + 38 * s, gy + 8 * s),
        fill=(0, 0, 0, 60) if d.im.mode == "RGBA" else (150, 110, 70),
    )
    for dx in (-14, 14):
        d.rounded_rectangle(
            (cx + (dx - 11) * s, gy - 82 * s, cx + (dx + 11) * s, gy - 8 * s),
            radius=int(8 * s),
            fill=(246, 240, 228),
        )
        d.ellipse((cx + (dx - 13) * s, gy - 16 * s, cx + (dx + 15) * s, gy), fill=dark)
    d.rounded_rectangle(
        (cx - 34 * s, gy - 160 * s, cx + 34 * s, gy - 70 * s),
        radius=int(20 * s),
        fill=kurta,
    )
    for sx in (-1, 1):
        d.line(
            (cx + sx * 32 * s, gy - 148 * s, cx + sx * 50 * s, gy - 96 * s),
            fill=kurta,
            width=int(15 * s),
        )
        d.ellipse(
            (cx + sx * 50 * s - 8 * s, gy - 104 * s, cx + sx * 50 * s + 8 * s, gy - 88 * s),
            fill=skin,
        )
    d.rectangle((cx - 8 * s, gy - 176 * s, cx + 8 * s, gy - 158 * s), fill=skin)
    hy = gy - 200 * s
    d.ellipse((cx - 36 * s, hy - 38 * s, cx + 36 * s, hy + 38 * s), fill=skin)
    d.pieslice((cx - 38 * s, hy - 42 * s, cx + 38 * s, hy + 30 * s), 180, 360, fill=dark)
    for ex in (-13, 13):
        d.ellipse(
            (cx + ex * s - 3.5 * s, hy - 2 * s, cx + ex * s + 3.5 * s, hy + 6 * s),
            fill=dark,
        )
    if smile:
        d.arc(
            (cx - 12 * s, hy + 8 * s, cx + 12 * s, hy + 24 * s),
            20,
            160,
            fill=dark,
            width=max(2, int(3 * s)),
        )
    else:
        d.line(
            (cx - 8 * s, hy + 18 * s, cx + 8 * s, hy + 18 * s),
            fill=dark,
            width=max(2, int(3 * s)),
        )


def procedural_scene(i, n, seed):
    rng = random.Random(seed * 131 + i)
    S = BIG
    top, bot = SKIES[1] if i == n - 1 else SKIES[(i * 2 + seed) % len(SKIES)]
    y = np.linspace(0, 1, S)[:, None, None]
    sky = (np.array(top) + (np.array(bot) - np.array(top)) * y) * np.ones((S, S, 3))
    img = Image.fromarray(sky.astype("uint8"))
    d = ImageDraw.Draw(img)
    gy = int(S * 0.74)
    sx, sy = rng.randint(250, 950), rng.randint(150, 330)
    glow = Image.new("RGB", (S, S))
    ImageDraw.Draw(glow).ellipse((sx - 150, sy - 150, sx + 150, sy + 150), fill=(255, 235, 190))
    img = Image.blend(img, glow.filter(ImageFilter.GaussianBlur(70)), 0.35)
    d = ImageDraw.Draw(img)
    d.ellipse((sx - 55, sy - 55, sx + 55, sy + 55), fill=(255, 240, 200))
    for k, col in enumerate([(120, 96, 120), (92, 108, 86)]):
        pts = (
            [(0, gy)]
            + [
                (x, gy - 120 + k * 50 - int(70 * math.sin(x / 190 + k * 2 + seed)))
                for x in range(0, S + 60, 60)
            ]
            + [(S, gy)]
        )
        d.polygon(pts, fill=col)
    d.rectangle((0, gy, S, S), fill=(176, 120, 76))
    d.rectangle((0, gy, S, gy + 14), fill=(142, 94, 58))
    hx = rng.choice([140, 760])
    d.rectangle((hx, gy - 330, hx + 340, gy), fill=(206, 112, 78))
    d.polygon(
        [(hx - 30, gy - 330), (hx + 370, gy - 330), (hx + 300, gy - 410), (hx + 40, gy - 410)],
        fill=(98, 56, 40),
    )
    d.rectangle((hx + 40, gy - 230, hx + 130, gy), fill=(52, 34, 28))
    d.rectangle(
        (hx + 205, gy - 250, hx + 295, gy - 160),
        fill=(255, 218, 130),
        outline=(98, 56, 40),
        width=8,
    )
    tx = S - hx - 200 if hx < 500 else 120
    d.rectangle((tx - 18, gy - 250, tx + 18, gy), fill=(92, 60, 40))
    for ox, oy, r in [(0, -300, 110), (-70, -240, 80), (70, -240, 80)]:
        d.ellipse((tx + ox - r, gy + oy - r, tx + ox + r, gy + oy + r), fill=(74, 130, 76))
    for px in rng.sample(range(40, S - 40, 90), 2):
        d.ellipse((px - 26, gy + 40, px + 26, gy + 100), fill=(166, 82, 52))
    a = rng.randint(380, 560)
    draw_person(d, a, gy + 120, 1.55, rng.choice(KURTAS), smile=(i % 3 != 1))
    if rng.random() < 0.65:
        draw_person(d, a + rng.randint(230, 330), gy + 120, 1.4, rng.choice(KURTAS), smile=True)
    return img


# ------------------------------------------------------------ AI scene images
def gen_image_gemini(prompt, path):
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        return False
    model = gemini_model("image")
    r = requests.post(
        f"{GEMINI_BASE}/models/{model}:generateContent",
        headers={"x-goog-api-key": key},
        timeout=120,
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
        },
    )
    r.raise_for_status()
    for p in r.json()["candidates"][0]["content"]["parts"]:
        dat = p.get("inlineData") or p.get("inline_data")
        if dat:
            Path(path).write_bytes(base64.b64decode(dat["data"]))
            return True
    return False


def gen_image_pollinations(prompt, path, seed):
    r = requests.get(
        f"https://image.pollinations.ai/prompt/{quote(prompt)}",
        params={"width": 1024, "height": 1024, "nologo": "true", "seed": seed},
        timeout=120,
    )
    if r.ok and r.headers.get("content-type", "").startswith("image"):
        Path(path).write_bytes(r.content)
        return True
    return False


def fetch_scene(prompt, path, seed):
    order = {
        "auto": ["gemini", "pollinations"],
        "gemini": ["gemini"],
        "pollinations": ["pollinations"],
        "procedural": [],
    }.get(IMAGE_PROVIDER, [])
    for prov in order:
        for _ in range(2):
            try:
                ok = (
                    gen_image_gemini(prompt, path)
                    if prov == "gemini"
                    else gen_image_pollinations(prompt, path, seed)
                )
                if ok:
                    return Image.open(path).convert("RGB")
            except Exception as e:
                print(f"  {prov} image failed:", str(e)[:120])
                time.sleep(3)
    return None


def prepare_scenes(item, tmp):
    lines = item["line_list"]
    n = len(lines)
    prompts = item.get("scenes") if len(item.get("scenes") or []) == n else None
    seed = int(time.time()) % 1000
    out = []
    for i in range(n):
        img = None
        if prompts:
            full = f"{prompts[i]}. Style: {STYLE}. Same characters as before: {item.get('character', '')}"
            img = fetch_scene(full, f"{tmp}/scene{i}.png", seed + i)
            print(f"scene {i + 1}/{n}:", "AI image" if img else "procedural fallback")
        if img is None:
            img = procedural_scene(i, n, seed)
        out.append(ImageOps.fit(img, (BIG, BIG), Image.LANCZOS))
    return out


# --------------------------------------------------------------------- voice
async def tts(text, path, rate, pitch):
    await edge_tts.Communicate(text, VOICE, rate=rate, pitch=pitch).save(path)


def prosody(i, n):
    """Calm, warm Hindi storyteller pacing matching the reference reel."""
    if i == 0:
        return "-8%", "-1Hz", 0.35
    if i == n - 1:
        return "-10%", "+0Hz", 0.50
    if i == n - 2:
        return "-14%", "-3Hz", 0.45
    r, p = [
        ("-10%", "-2Hz"),
        ("-12%", "-3Hz"),
        ("-9%", "-1Hz"),
        ("-11%", "-2Hz"),
    ][i % 4]
    return r, p, 0.25


def tts_gemini(text, path, i, n):
    key = os.environ["GEMINI_API_KEY"]
    model = gemini_model("tts")
    body = {
        "contents": [{"parts": [{"text": text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {
                "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": GEMINI_VOICE}}
            },
        },
    }
    for attempt in range(5):
        r = requests.post(
            f"{GEMINI_BASE}/models/{model}:generateContent",
            headers={"x-goog-api-key": key},
            json=body,
            timeout=120,
        )
        if r.status_code == 429:
            time.sleep(25 * (attempt + 1))
            continue
        r.raise_for_status()
        part = r.json()["candidates"][0]["content"]["parts"][0]
        dat = part.get("inlineData") or part.get("inline_data")
        mime = dat.get("mimeType") or dat.get("mime_type") or ""
        m = re.search(r"rate=(\d+)", mime)
        rate = int(m.group(1)) if m else 24000
        pcm = base64.b64decode(dat["data"])
        secs = len(
