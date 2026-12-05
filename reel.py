"""Hindi katha reel generator (cartoon-scene style) + Instagram & YouTube Shorts auto-poster."""

import asyncio
import base64
import bisect
import glob
import json
import math
import os
import random
import re
import subprocess
import tempfile
import time
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import edge_tts
import numpy as np
import requests
from moviepy.editor import AudioFileClip, CompositeAudioClip, VideoClip
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from scenes import make_scene as draw_scene
from scenes import story_profile
from mythic import BH as MBH
from mythic import BW as MBW
from mythic import KINDS as MYTH_KINDS
from mythic import make_myth_scene, radial

# ----------------------------------------------------------------- settings
W, H, FPS = 1080, 1920, 30
TOP_H, SC = 420, 1080
BIG = 1320
TITLE_CY, CAPTION_CY = 210, 1690
GOLD = (248, 176, 40)
WHITE = (255, 255, 255)
INK = (32, 22, 16)

VOICE = os.getenv("VOICE", "hi-IN-MadhurNeural")
HANDLE = os.getenv("HANDLE", "garud_puran_vani")
IMAGE_PROVIDER = os.getenv("IMAGE_PROVIDER", "procedural")   # procedural (default) | auto | gemini | pollinations
TTS_PROVIDER = os.getenv("TTS_PROVIDER", "auto")       # auto | sarvam | gemini | edge | gtts
SARVAM_SPEAKER = os.getenv("SARVAM_SPEAKER", "shubh")   # male: shubh, rehan, soham, mohit | female: priya, roopa, kavitha, rupali
SARVAM_MODEL = os.getenv("SARVAM_MODEL", "bulbul:v3")
GEMINI_VOICE = os.getenv("GEMINI_VOICE", "Charon")
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
DRY_RUN = os.getenv("DRY_RUN") == "1"
STORY_MODE = os.getenv("STORY_MODE", "mythic")      # mythic (Garuda Purana yatra) | katha (moral stories) | mix
NARRATION = "katha"                                   # switched to "mythic" while a mythic reel is built
GRAPH = "https://graph.facebook.com/v21.0"

STYLE = (
    "flat 2D Indian storybook cartoon illustration, warm earthy colors, clean thin black outlines, "
    "simple friendly faces, natural anatomically accurate hands, soft golden sunlight, "
    "Indian village or temple or courtyard background, consistent art style across scenes, "
    "no anime, no realistic photo, no 3D render, no text, no watermark, square composition"
)

# -------------------------------------------------- Gemini model auto-picker
_models = {}
_cands = {}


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
        "image", "tts", "live", "audio", "omni", "robotics",
        "computer", "transcribe", "translate", "lite",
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
    _cands[kind] = c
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


def text_sprite(text, highlights, size, max_lines, line_gap=1.35, maxw=W - 140):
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
        if len(lines) <= max_lines or size <= 38:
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


KEYWORDS = {
    "दान", "कर्म", "सच", "सत्य", "क्षमा", "माफ़ी", "धैर्य", "साहस", "मेहनत", "परिश्रम", "ईमानदारी",
    "विनम्रता", "संतोष", "लोभ", "लालच", "अहंकार", "घमंड", "प्रेम", "दया", "सेवा", "भक्ति", "मित्र",
    "विश्वास", "समय", "पुण्य", "धर्म", "वचन", "वादा", "आशीर्वाद", "धन", "सुख", "शांति", "मदद", "गरुड़",
}


def auto_highlights(line):
    skip = {
        "था", "थी", "थे", "है", "हैं", "और", "पर", "से", "को", "का", "की", "के", "में", "एक", "वह",
        "यह", "जो", "तो", "ही", "भी", "नहीं", "कहा", "बोला", "बोली", "कमेंट", "बताइए", "लिखिए",
    }
    ws = [norm(w) for w in line.split()]
    for w in ws:
        if w in KEYWORDS:
            return [w]
    ws = [w for w in ws if len(w) > 2 and w not in skip]
    ws.sort(key=len, reverse=True)
    return ws[:1]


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
        (size - p - int(size * 0.12), p + int(size * 0.05), size - p - int(size * 0.05), p + int(size * 0.12)),
        fill=WHITE,
    )
    return ic


def handle_sprite(size=30):
    f = latin_font(size)
    t = f"@{HANDLE}"
    tw = int(ImageDraw.Draw(Image.new("L", (10, 10))).textlength(t, font=f))
    ic = instagram_icon(size + 6)
    img = Image.new("RGBA", (tw + ic.width + 14, ic.height + 4), (0, 0, 0, 0))
    img.paste(ic, (0, 2), ic)
    ImageDraw.Draw(img).text((ic.width + 12, 2), t, font=f, fill=(255, 255, 255, 235))
    return img


# --------------------------------------------------- upgraded story cartoon scene
PALETTES = [
    ((56, 40, 28), (126, 90, 56), (186, 122, 68), (242, 192, 112)),
    ((44, 42, 48), (86, 88, 98), (168, 108, 66), (246, 196, 116)),
    ((58, 38, 26), (112, 78, 48), (194, 132, 74), (250, 206, 124)),
    ((42, 48, 38), (82, 104, 78), (174, 114, 68), (240, 192, 116)),
]
KURTAS = [(218, 154, 52), (74, 108, 148), (174, 78, 56), (92, 136, 90), (188, 126, 62)]


def draw_character(d, cx, gy, s, kurta, prop=None, happy=True):
    skin, hair = (228, 178, 130), (36, 24, 18)
    d.ellipse((cx - 34 * s, gy - 6 * s, cx + 34 * s, gy + 8 * s), fill=(24, 16, 10))
    for dx in (-13, 13):
        d.rounded_rectangle(
            (cx + (dx - 9) * s, gy - 76 * s, cx + (dx + 9) * s, gy - 4 * s),
            radius=int(6 * s),
            fill=(224, 212, 192),
            outline=INK,
            width=max(2, int(3 * s)),
        )
    d.rounded_rectangle(
        (cx - 28 * s, gy - 152 * s, cx + 28 * s, gy - 68 * s),
        radius=int(14 * s),
        fill=kurta,
        outline=INK,
        width=max(2, int(3 * s)),
    )
    for sx in (-1, 1):
        ax1, ay1 = cx + sx * 26 * s, gy - 140 * s
        ax2, ay2 = cx + sx * 46 * s, gy - 92 * s
        d.line((ax1, ay1, ax2, ay2), fill=INK, width=max(4, int(14 * s)))
        d.line((ax1, ay1, ax2, ay2), fill=kurta, width=max(2, int(9 * s)))
        d.ellipse(
            (ax2 - 7 * s, ay2 - 7 * s, ax2 + 7 * s, ay2 + 7 * s),
            fill=skin,
            outline=INK,
            width=max(2, int(2.5 * s)),
        )
    hy = gy - 188 * s
    d.ellipse(
        (cx - 30 * s, hy - 32 * s, cx + 30 * s, hy + 32 * s),
        fill=skin,
        outline=INK,
        width=max(2, int(3 * s)),
    )
    d.pieslice(
        (cx - 31 * s, hy - 34 * s, cx + 31 * s, hy + 8 * s),
        180, 360, fill=hair, outline=INK, width=max(2, int(2.5 * s)),
    )
    for ex in (-11, 11):
        d.ellipse((cx + ex * s - 2.5 * s, hy + 2 * s, cx + ex * s + 2.5 * s, hy + 7 * s), fill=INK)
    if happy:
        d.arc((cx - 8 * s, hy + 10 * s, cx + 8 * s, hy + 20 * s), 15, 165, fill=INK, width=max(2, int(2.5 * s)))
    else:
        d.line((cx - 7 * s, hy + 16 * s, cx + 7 * s, hy + 16 * s), fill=INK, width=max(2, int(2.5 * s)))

    if prop == "pot":
        px, py = cx + 66 * s, gy - 26 * s
        d.ellipse((px - 22 * s, py - 24 * s, px + 22 * s, py + 24 * s), fill=(172, 94, 54), outline=INK, width=max(2, int(3 * s)))
        d.rectangle((px - 12 * s, py - 30 * s, px + 12 * s, py - 20 * s), fill=(142, 74, 42), outline=INK, width=max(2, int(2.5 * s)))
    elif prop == "offering":
        ox, oy = cx + 68 * s, gy - 18 * s
        d.ellipse((ox - 28 * s, oy - 12 * s, ox + 28 * s, oy + 12 * s), fill=(202, 154, 92), outline=INK, width=max(2, int(3 * s)))
        d.ellipse((ox - 14 * s, oy - 18 * s, ox + 14 * s, oy - 4 * s), fill=(246, 202, 120), outline=INK, width=max(2, int(2.5 * s)))


def procedural_scene(i, n, seed, line_text=""):
    rng = random.Random(seed * 131 + i)
    S = BIG
    wall_c, trim_c, floor_c, glow_c = PALETTES[(i + seed) % len(PALETTES)]
    img = Image.new("RGB", (S, S), wall_c)
    d = ImageDraw.Draw(img)

    gy = int(S * 0.75)
    d.rectangle((0, gy, S, S), fill=floor_c)
    d.line((0, gy, S, gy), fill=INK, width=6)

    ax = rng.choice([260, 680, 920])
    d.rounded_rectangle(
        (ax - 95, gy - 340, ax + 95, gy),
        radius=90,
        fill=(28, 20, 16),
        outline=INK,
        width=6,
    )

    lx, ly = ax + (155 if ax < 650 else -155), gy - 210
    beam = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    bd = ImageDraw.Draw(beam)
    bd.polygon([(lx, ly), (lx - 170, gy), (lx + 170, gy)], fill=glow_c + (65,))
    bd.ellipse((lx - 110, ly - 110, lx + 110, ly + 110), fill=glow_c + (85,))
    beam = beam.filter(ImageFilter.GaussianBlur(28))
    img = Image.alpha_composite(img.convert("RGBA"), beam).convert("RGB")
    d = ImageDraw.Draw(img)
    d.ellipse((lx - 18, ly - 12, lx + 18, ly + 12), fill=(255, 226, 132), outline=INK, width=4)

    tx = ax
    d.rectangle((tx - 12, gy - 220, tx + 12, gy), fill=(82, 54, 36), outline=INK, width=4)
    d.ellipse((tx - 72, gy - 310, tx + 72, gy - 170), fill=trim_c, outline=INK, width=5)

    has_second = (i % 2 == 1) or ("और" in line_text) or ("ने" in line_text)
    prop1 = (
        "offering"
        if ("रोटी" in line_text or "दान" in line_text or "पानी" in line_text or "प्रसाद" in line_text)
        else ("pot" if i % 3 == 0 else None)
    )
    c1 = rng.randint(420, 560)
    draw_character(
        d, c1, gy + 110, 1.55, KURTAS[i % len(KURTAS)],
        prop=prop1, happy=("दुख" not in line_text and "बंद" not in line_text and "शर्मिंदा" not in line_text),
    )
    if has_second:
        c2 = c1 + rng.randint(240, 320)
        draw_character(d, c2, gy + 110, 1.5, KURTAS[(i + 2) % len(KURTAS)], prop=None, happy=True)

    return img


# ------------------------------------------------------------ AI scene images
def gen_image_gemini(prompt, path, aspect=None):
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        return False
    first = gemini_model("image")
    models = (_cands.get("image") or [first])[:3]
    for model in models:
        cfg = {"responseModalities": ["TEXT", "IMAGE"]}
        if aspect:
            cfg["imageConfig"] = {"aspectRatio": aspect}
        for attempt in range(2):
            r = requests.post(
                f"{GEMINI_BASE}/models/{model}:generateContent",
                headers={"x-goog-api-key": key},
                timeout=120,
                json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": cfg},
            )
            if r.status_code == 400 and "imageConfig" in cfg:
                cfg.pop("imageConfig")                      # this model does not accept aspect ratio
                continue
            if r.status_code == 429:
                print(f"  gemini image {model}: rate/quota limit -> {r.text[:160]}")
                if "limit: 0" in r.text or attempt == 1:
                    break                                   # no free quota for this model, try the next
                time.sleep(20)
                continue
            if not r.ok:
                print(f"  gemini image {model}: HTTP {r.status_code} {r.text[:200]}")
                break
            for p in r.json().get("candidates", [{}])[0].get("content", {}).get("parts", []):
                dat = p.get("inlineData") or p.get("inline_data")
                if dat:
                    Path(path).write_bytes(base64.b64decode(dat["data"]))
                    return True
            print(f"  gemini image {model}: no image in reply")
            break
    return False


def gen_image_pollinations(prompt, path, seed, w=1024, h=1024):
    r = requests.get(
        f"https://image.pollinations.ai/prompt/{quote(prompt)}",
        params={"width": w, "height": h, "nologo": "true", "seed": seed, "model": "flux"},
        timeout=120,
    )
    if r.ok and r.headers.get("content-type", "").startswith("image"):
        Path(path).write_bytes(r.content)
        return True
    return False


def fetch_scene(prompt, path, seed):
    order = {
        "auto": ["gemini"],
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


def fallback_prompts(lines, char_desc):
    base_char = char_desc or "Indian villagers and sadhu in traditional clothes in warm daylight"
    return [
        f"Illustrated scene for this Hindi moral story moment: {line}. Characters: {base_char}."
        for line in lines
    ]


def prepare_scenes(item, tmp):
    """One picture for every two story lines (that is how the video uses them)."""
    lines = item["line_list"]
    n = len(lines)
    groups = [lines[i : i + 2] for i in range(0, n, 2)]
    ng = len(groups)
    prof = story_profile(lines)
    prompts = item.get("scenes") if len(item.get("scenes") or []) == n else None
    seed = int(time.time()) % 1000
    out = []
    for g in range(ng):
        img = None
        if IMAGE_PROVIDER != "procedural":
            what = " ".join(prompts[2 * g : 2 * g + 2]) if prompts else " ".join(groups[g])
            full = f"Illustrated scene for this Hindi moral story moment: {what}. Style: {STYLE}. Characters: {item.get('character', '')}"
            img = fetch_scene(full, f"{tmp}/scene{g}.png", seed + g)
            print(f"scene {g + 1}/{ng}:", "AI image" if img else "drawn scene")
        if img is None:
            img = draw_scene(prof, g, ng, " ".join(groups[g]))
        out.append(ImageOps.fit(img, (BIG, BIG), Image.LANCZOS))
    return out


# --------------------------------------------------------------------- voice
async def tts(text, path, rate, pitch):
    await edge_tts.Communicate(text, VOICE, rate=rate, pitch=pitch).save(path)


def prosody(i, n):
    if NARRATION == "mythic":                       # slower, deeper narrator
        if i == 0:
            return "-8%", "-3Hz", 0.40
        if i == n - 1:
            return "-10%", "-2Hz", 0.50
        if i >= n - 3:
            return "-13%", "-4Hz", 0.45
        return "-12%", "-5Hz", 0.35
    if i == 0:
        return "-7%", "-1Hz", 0.35
    if i == n - 1:
        return "-9%", "+0Hz", 0.45
    if i == n - 2:
        return "-12%", "-2Hz", 0.40
    r, p = [("-9%", "-2Hz"), ("-11%", "-2Hz"), ("-8%", "-1Hz"), ("-10%", "-2Hz")][i % 4]
    return r, p, 0.25


def tts_gemini(text, path, i, n):
    key = os.environ["GEMINI_API_KEY"]
    model = gemini_model("tts")
    body = {
        "contents": [{"parts": [{"text": text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": GEMINI_VOICE}}},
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
        secs = len(pcm) / 2 / rate
        if secs > len(text) * 0.17 + 3 and attempt < 4:
            print(f"  line {i + 1}: audio too long ({secs:.1f}s), retrying")
            continue
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(pcm)
        return
    raise RuntimeError("Gemini TTS failed")


def tts_sarvam(text, path, i, n):
    """Sarvam Bulbul: Hindi-first, expressive voice (free signup credits, then paid)."""
    key = os.environ["SARVAM_API_KEY"]
    pace = (0.9 if i < n - 2 else 0.85) if NARRATION == "mythic" else (1.0 if i == 0 else (0.9 if i >= n - 2 else 0.95))
    base = {"text": text, "model": SARVAM_MODEL, "speaker": SARVAM_SPEAKER, "pace": pace}
    last = None
    for field in ("target_language_code", "language_code"):      # docs show both names
        r = requests.post(
            "https://api.sarvam.ai/text-to-speech",
            headers={"api-subscription-key": key, "Content-Type": "application/json"},
            json={**base, field: "hi-IN"},
            timeout=90,
        )
        if r.status_code == 429:
            time.sleep(5)
            r = requests.post(
                "https://api.sarvam.ai/text-to-speech",
                headers={"api-subscription-key": key, "Content-Type": "application/json"},
                json={**base, field: "hi-IN"},
                timeout=90,
            )
        if r.ok:
            Path(path).write_bytes(base64.b64decode("".join(r.json()["audios"])))
            return
        last = f"{r.status_code} {r.text[:150]}"
        if r.status_code != 422:
            break
    raise RuntimeError(f"Sarvam TTS failed: {last}")


def tts_gtts(text, path):
    from gtts import gTTS

    gTTS(text, lang="hi", tld="co.in").save(path)


def synth(prov, text, path, i, n):
    if prov == "edge":
        rate, pitch, _ = prosody(i, n)
        asyncio.run(tts(text, path, rate, pitch))
    elif prov == "gemini":
        tts_gemini(text, path, i, n)
    elif prov == "sarvam":
        tts_sarvam(text, path, i, n)
    else:
        tts_gtts(text, path)


def make_voice(lines, tmp):
    provs = (
        [TTS_PROVIDER]
        if TTS_PROVIDER != "auto"
        else (["sarvam"] if os.getenv("SARVAM_API_KEY") else [])
        + (["gemini"] if os.getenv("GEMINI_API_KEY") else [])
        + ["edge", "gtts"]
    )
    n = len(lines)
    for prov in provs:
        try:
            clips, starts, durs, t = [], [], [], 0.0
            for i, line in enumerate(lines):
                path = f"{tmp}/v{i}_{prov}.{'wav' if prov in ('gemini', 'sarvam') else 'mp3'}"
                for attempt in range(2 if prov == "edge" else 3):
                    try:
                        synth(prov, line, path, i, n)
                        break
                    except Exception as e:
                        print(f"{prov} voice failed on line {i + 1}: {str(e)[:100]}")
                        if attempt == (1 if prov == "edge" else 2):
                            raise
                        time.sleep(2)
                a = AudioFileClip(path)
                pause = prosody(i, n)[2]
                clips.append(a.set_start(t))
                starts.append(t)
                durs.append(a.duration + pause)
                t += a.duration + pause
            print("voice provider:", prov, "| voice:", SARVAM_SPEAKER if prov == "sarvam" else VOICE)
            return clips, starts, durs
        except Exception as e:
            print(f"-> giving up on {prov} voice, trying next ({str(e)[:80]})")
    raise RuntimeError("All voice providers failed")


def make_music(path, dur, sr=22050):
    t = np.arange(int(dur * sr)) / sr
    sig = np.zeros_like(t)
    for f, a in [(130.81, 1.0), (196.0, 0.7), (261.63, 0.5)]:
        for h, ha in [(1, 1), (2, 0.5), (3, 0.35), (4, 0.2), (5, 0.12)]:
            lfo = 0.75 + 0.25 * np.sin(2 * np.pi * (0.11 + 0.03 * h) * t + h)
            sig += a * ha * lfo * np.sin(2 * np.pi * f * h * t)
    rng = np.random.default_rng(3)
    for st in np.arange(1.2, dur - 1, 4.2):
        f = rng.choice([523.25, 587.33, 659.25, 783.99])
        i = int(st * sr)
        n = min(len(t) - i, int(3.5 * sr))
        tt = np.arange(n) / sr
        sig[i : i + n] += 2.4 * np.exp(-tt * 1.35) * (
            np.sin(2 * np.pi * f * tt) + 0.35 * np.sin(2 * np.pi * f * 2.0 * tt)
        )
    sig /= np.max(np.abs(sig))
    sig *= np.minimum(1, t / 1.5) * np.minimum(1, (dur - t) / 1.5)
    pcm = (np.repeat(sig[:, None], 2, axis=1) * 0.9 * 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


# --------------------------------------------------------------------- video
def soft_dot(r):
    s = r * 7
    m = Image.new("L", (s, s), 0)
    ImageDraw.Draw(m).ellipse((s / 2 - r, s / 2 - r, s / 2 + r, s / 2 + r), fill=255)
    return m.filter(ImageFilter.GaussianBlur(r * 0.9))


def build_video(item, out):
    tmp = tempfile.mkdtemp()
    lines = item["line_list"]
    n = len(lines)
    hls = item.get("highlights")
    if not (isinstance(hls, list) and len(hls) == n):
        hls = [auto_highlights(l) for l in lines]
    else:
        hls = [h[:1] for h in hls]

    title = re.sub(r"[।|]+", "", item.get("title", "गरुड़ पुराण कथा")).strip()
    t_hl = item.get("title_highlight") or title.split()[-1]
    title_img = text_sprite(title, [t_hl], 68, 2, line_gap=1.3, maxw=W - 140)
    cap_imgs = [text_sprite(l, hls[i], 54, 2, line_gap=1.3, maxw=W - 130) for i, l in enumerate(lines)]

    scenes = prepare_scenes(item, tmp)
    voice, starts, durs = make_voice(lines, tmp)
    OUTRO, XF = 1.8, 0.45
    speech_end = starts[-1] + durs[-1]
    total = speech_end + OUTRO

    scene_group = [min(i // 2, len(scenes) - 1) for i in range(n)]

    vig = Image.radial_gradient("L").resize((SC, SC)).point(lambda v: int(max(0, v - 170) * 0.9))
    warm = Image.radial_gradient("L").resize((SC, SC)).point(lambda v: int(max(0, 255 - v * 1.2) * 0.05))
    dots = {r: soft_dot(r) for r in (3, 4, 6)}
    rng = random.Random(5)
    parts = [
        (rng.uniform(0, SC), rng.uniform(0, SC), rng.uniform(35, 85), rng.choice([3, 4, 6]), rng.uniform(0, 6.28))
        for _ in range(28)
    ]
    mark = handle_sprite(30)
    ic_big, big_f = instagram_icon(200), latin_font(46)
    base = Image.new("RGB", (W, H), (0, 0, 0))

    def scene_frame(sg, tl, span):
        raw_p = min(1.0, max(0.0, tl / max(0.5, span)))
        prog = 0.5 - 0.5 * math.cos(math.pi * raw_p)
        zoom_in = (sg % 2 == 0)
        z = (1.02 + 0.12 * prog) if zoom_in else (1.14 - 0.12 * prog)
        cs = SC / z
        max_travel = max(0.0, (BIG - cs) * 0.4)
        dir_x = 1.0 if (sg % 3 != 0) else -1.0
        dx = (-max_travel + 2.0 * max_travel * prog) * dir_x
        dy = 18.0 * math.sin(prog * math.pi + sg * 0.9)
        l = min(max((BIG - cs) / 2.0 + dx, 0.0), BIG - cs)
        t = min(max((BIG - cs) / 2.0 + dy, 0.0), BIG - cs)
        return scenes[sg].resize((SC, SC), Image.BICUBIC, box=(l, t, l + cs, t + cs))

    def frame(T):
        T = min(max(0.0, T), total - 1e-3)
        i = min(max(bisect.bisect_right(starts, T) - 1, 0), n - 1)
        x = T - starts[i]
        sg = scene_group[i]

        g_start_idx = next(idx for idx, g in enumerate(scene_group) if g == sg)
        g_end_idx = max(idx for idx, g in enumerate(scene_group) if g == sg)
        g_start = starts[g_start_idx]
        g_dur = (starts[g_end_idx] + durs[g_end_idx]) - g_start
        img = scene_frame(sg, T - g_start, g_dur + XF)

        if sg > 0 and (T - g_start) < XF:
            prev_g = sg - 1
            prev_start_idx = next(idx for idx, g in enumerate(scene_group) if g == prev_g)
            prev_end_idx = max(idx for idx, g in enumerate(scene_group) if g == prev_g)
            prev_start = starts[prev_start_idx]
            prev_dur = (starts[prev_end_idx] + durs[prev_end_idx]) - prev_start
            prev_img = scene_frame(prev_g, (g_start - prev_start) + (T - g_start), prev_dur + XF)
            img = Image.blend(prev_img, img, max(0.0, min(1.0, (T - g_start) / XF)))

        img.paste((255, 205, 120), (0, 0), warm)
        img.paste((0, 0, 0), (0, 0), vig)

        for px, py, sp, r, ph in parts:
            xx = px + 24 * math.sin(T * 0.7 + ph)
            yy = (py - sp * T) % (SC + 60) - 30
            b = 0.5 + 0.45 * math.sin(T * 2.1 + ph)
            col = (int(255 * b), int(222 * b), int(150 * b))
            m = dots[r]
            img.paste(col, (int(xx - m.width / 2), int(yy - m.height / 2)), m)

        right_side = (T / max(1.0, total)) < 0.55
        mx = SC - mark.width - 34 if right_side else 34
        my = 28
        img.paste(mark, (mx, my), mark)

        o = max(0.0, (T - speech_end) / OUTRO)
        if o > 0:
            img = Image.blend(img, Image.new("RGB", (SC, SC), (10, 8, 8)), min(0.92, o * 0.92))
            e = min(1.0, o * 1.5)
            ic = ic_big.copy()
            ic.putalpha(ic.getchannel("A").point(lambda v: int(v * e)))
            img.paste(ic, ((SC - 200) // 2, SC // 2 - 150), ic)
            d = ImageDraw.Draw(img)
            tx = f"@{HANDLE}"
            d.text(
                ((SC - d.textlength(tx, font=big_f)) / 2, SC // 2 + 90),
                tx,
                font=big_f,
                fill=(int(255 * e), int(255 * e), int(255 * e)),
            )

        canvas = base.copy()
        canvas.paste(img, (0, TOP_H))
        canvas.paste(title_img, (0, TITLE_CY - title_img.height // 2), title_img)
        if o < 0.6:
            c = cap_imgs[i]
            e = 1 - (1 - min(1.0, x / 0.3)) ** 3
            e *= 1 - o / 0.6
            if e < 1:
                c = c.copy()
                c.putalpha(c.getchannel("A").point(lambda v: int(v * e)))
            canvas.paste(c, (0, CAPTION_CY - c.height // 2 + int(18 * (1 - e))), c)
        return np.ascontiguousarray(canvas, dtype=np.uint8)

    video = VideoClip(frame, duration=total)

    songs = list(Path("music").glob("*.mp3"))
    music_path = str(random.choice(songs)) if songs else f"{tmp}/music.wav"
    if not songs:
        make_music(music_path, total + 1)
    music_vol = 0.18 if songs else 0.14
    m = AudioFileClip(music_path).volumex(music_vol)
    m = m.subclip(0, min(m.duration, total)).audio_fadeout(1.5)
    audio = CompositeAudioClip(voice + [m]).set_duration(total)
    video.set_audio(audio).write_videofile(
        out,
        fps=FPS,
        codec="libx264",
        audio_codec="aac",
        audio_fps=44100,
        audio_bitrate="128k",
        preset="medium",
        ffmpeg_params=[
            "-pix_fmt", "yuv420p", "-crf", "24",
            "-maxrate", "4M", "-bufsize", "8M", "-movflags", "+faststart",
        ],
        logger=None,
    )
    print(f"reel length: {total:.0f}s, size: {os.path.getsize(out) / 1e6:.1f} MB")


# ======================================================================= MYTHIC MODE
# Garuda Purana "after-life journey" reels: full-screen 9:16 dark illustrations (AI images if
# available, otherwise drawn in code by mythic.py) + fog, embers, glow, camera moves.
MYTH_FPS = int(os.getenv("MYTH_FPS", "24"))
SUBTITLES = os.getenv("SUBTITLES", "1") != "0"
OUT_W, OUT_H = 1080, 1920
MYTH_STYLE = (
    "dark atmospheric 2D digital illustration, flat shapes with soft gradients and paper texture, "
    "Indian mythological Garuda Purana theme, warm orange and amber with deep blue-violet palette, "
    "cinematic vertical 9:16 composition, huge dark silhouettes of Yamdoot with spiky flame-like hair and "
    "glowing red eyes, a small pale-yellow soul figure in a dhoti, dramatic lighting and mist, "
    "no text, no watermark, no gore, no blood, not a realistic photo"
)
_AI_FAILS = {"n": 0}


def make_music_dark(path, dur, sr=22050):
    """Original ominous ambience: low drone, rumble, slow gong, soft heartbeat (no copyright)."""
    t = np.arange(int(dur * sr)) / sr
    sig = np.zeros_like(t)
    for f, a in [(55.0, 1.0), (82.41, 0.7), (110.0, 0.45), (164.8, 0.22)]:
        for h, ha in [(1, 1), (2, 0.4), (3, 0.2)]:
            lfo = 0.7 + 0.3 * np.sin(2 * np.pi * (0.07 + 0.02 * h) * t + h)
            sig += a * ha * lfo * np.sin(2 * np.pi * f * h * t)
    rng = np.random.default_rng(11)
    nz = rng.standard_normal(len(t))
    cs = np.cumsum(nz)
    k = 300
    low = np.zeros_like(nz)
    low[k:] = (cs[k:] - cs[:-k]) / k
    sig += 5.5 * low / (np.max(np.abs(low)) + 1e-9)
    for st in np.arange(2.0, dur - 2, 9.5):
        f = float(rng.choice([98.0, 130.8, 146.8]))
        i = int(st * sr)
        m = min(len(t) - i, int(6 * sr))
        tt = np.arange(m) / sr
        g = sum(np.sin(2 * np.pi * f * pr * tt) * (0.6 ** j) for j, pr in enumerate((1.0, 2.76, 5.4, 8.9)))
        sig[i : i + m] += 3.2 * np.exp(-tt * 0.8) * g
    for st in np.arange(0.5, dur - 1, 1.5):
        for off, amp in ((0.0, 1.0), (0.3, 0.6)):
            i = int((st + off) * sr)
            m = min(len(t) - i, int(0.35 * sr))
            if m <= 0:
                continue
            tt = np.arange(m) / sr
            sig[i : i + m] += 2.2 * amp * np.exp(-tt * 14) * np.sin(2 * np.pi * 52 * tt)
    sig /= np.max(np.abs(sig))
    sig *= np.minimum(1, t / 2.0) * np.minimum(1, (dur - t) / 2.0)
    pcm = (np.repeat(sig[:, None], 2, axis=1) * 0.9 * 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def master_audio(path):
    """Normalise loudness to about -14 LUFS (Instagram/YouTube standard) so the voice is not too quiet."""
    tmp_out = path + ".norm.mp4"
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", path, "-af", "loudnorm=I=-14:TP=-1.5:LRA=7",
             "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-movflags", "+faststart", tmp_out],
            check=True,
            timeout=300,
        )
        os.replace(tmp_out, path)
        print("audio mastered to about -14 LUFS")
    except Exception as e:
        print("loudnorm skipped:", str(e)[:120])
        if os.path.exists(tmp_out):
            os.remove(tmp_out)


KIND_RULES = [
    ("river", r"वैतरणी|नदी|नाव"),
    ("court", r"चित्रगुप्त|हिसाब|लेखा|बही|न्याय|धर्मराज|यमराज|कटघरे"),
    ("gate", r"द्वार|यमलोक|नगरी|महल|दरवाज़"),
    ("forest", r"जंगल|अँधेरा|अंधेरा|अंधकार|सन्नाटा"),
    ("ghat", r"पिंडदान|पिंड|श्राद्ध|तर्पण|घाट|पितर"),
    ("tulsi", r"तुलसी|गंगाजल|दीपक|दीया"),
    ("home", r"अंतिम समय|मृत्यु-शैया|बिस्तर|परिवार|घर में|साँसें|सांसें"),
    ("arrive", r"यमदूत|लेने आ|दूत"),
    ("march", r"यात्रा|रास्ता|राह|चलना|आग|तप"),
    ("light", r"विष्णु|वैकुंठ|मोक्ष|प्रकाश|उजाला|सहारा"),
    ("heaven", r"स्वर्ग|पुण्य लोक|शांति मिलती"),
    ("banyan", r"बरगद|पेड़|पौधा|वृक्ष"),
]


def infer_kind(text, i, n, last):
    for kind, pat in KIND_RULES:
        if re.search(pat, text):
            return kind
    if i == 0:
        return "home"
    if i >= n - 2:
        return "earth" if i == n - 2 else "heaven"
    return last if last in MYTH_KINDS else "march"


def myth_kinds(item):
    lines = item["line_list"]
    n = len(lines)
    ks = item.get("scenes")
    out = [None] * n
    if isinstance(ks, list) and len(ks) == n:
        out = [str(k).strip().lower() if str(k).strip().lower() in MYTH_KINDS else None for k in ks]
    last = "home"
    for i in range(n):
        if out[i] is None:
            out[i] = infer_kind(lines[i], i, n, last)
        last = out[i]
    return out


def fetch_myth_image(prompt, path, seed):
    """AI picture in portrait 9:16. Gives up on AI after 2 failures so a broken key does not slow the run."""
    if IMAGE_PROVIDER == "procedural" or _AI_FAILS["n"] >= 2:
        return None
    order = {"auto": ["gemini", "pollinations"], "gemini": ["gemini"], "pollinations": ["pollinations"]}.get(
        IMAGE_PROVIDER, ["gemini"]
    )
    for prov in order:
        try:
            ok = (
                gen_image_gemini(prompt, path, aspect="9:16")
                if prov == "gemini"
                else gen_image_pollinations(prompt, path, seed, 768, 1344)
            )
            if ok:
                _AI_FAILS["n"] = 0
                return Image.open(path).convert("RGB")
        except Exception as e:
            print(f"  {prov} image failed:", str(e)[:300])
    _AI_FAILS["n"] += 1
    return None


def prepare_myth_scenes(item, tmp):
    lines = item["line_list"]
    kinds = myth_kinds(item)
    groups = []
    for i, k in enumerate(kinds):
        if groups and groups[-1]["kind"] == k and len(groups[-1]["lines"]) < 2:
            groups[-1]["lines"].append(i)
        else:
            groups.append({"kind": k, "lines": [i]})
    seed = int(time.time()) % 1000
    prompts = item.get("image_prompts") if len(item.get("image_prompts") or []) == len(lines) else None
    scenes = []
    for g, grp in enumerate(groups):
        text = " ".join(lines[i] for i in grp["lines"])
        sc = make_myth_scene(grp["kind"], seed + g, text)
        what = prompts[grp["lines"][0]] if prompts else f"scene about: {text}"
        img = fetch_myth_image(f"{what}. Style: {MYTH_STYLE}", f"{tmp}/mscene{g}.png", seed + g)
        if img is not None:
            sc["bg"] = ImageOps.fit(img, (MBW, MBH), Image.LANCZOS)
            sc["sprites"], sc["rope"], sc["glows"] = [], None, []
        print(f"scene {g + 1}/{len(groups)} [{grp['kind']}]:", "AI image" if img is not None else "drawn scene")
        for sp in sc["sprites"]:
            if sp["alpha"] < 1:
                a = sp["img"].getchannel("A").point(lambda v, al=sp["alpha"]: int(v * al))
                im = sp["img"].copy()
                im.putalpha(a)
                sp["img"] = im
        sc["glow_sprites"] = [
            (x, y, int(r), color, radial(int(2 * r), color, peak, 2.2).getchannel("A"))
            for (x, y, r, color, peak) in sc["glows"]
        ]
        scenes.append(sc)
    group_of = [0] * len(lines)
    for g, grp in enumerate(groups):
        for i in grp["lines"]:
            group_of[i] = g
    return scenes, group_of


def _tile_noise(w, h, seed, scale):
    """Horizontally seamless soft noise (L image) used for scrolling fog."""
    rng = np.random.default_rng(seed)
    cols, rows = max(2, w // scale), max(2, h // scale)
    small = rng.random((rows, cols))
    wrapped = np.pad(small, ((0, 0), (3, 3)), mode="wrap")
    im = Image.fromarray((wrapped * 255).astype("uint8")).resize(((cols + 6) * scale, rows * scale), Image.BICUBIC)
    im = im.crop((3 * scale, 0, 3 * scale + cols * scale, rows * scale)).resize((w, h), Image.BICUBIC)
    arr = np.asarray(im, float)
    arr = (arr - arr.min()) / (arr.max() - arr.min() + 1e-6)
    return Image.fromarray((arr ** 1.6 * 255).astype("uint8"))


def build_mythic_video(item, out):
    global NARRATION
    NARRATION = "mythic"
    tmp = tempfile.mkdtemp()
    lines = item["line_list"]
    n = len(lines)
    hls = item.get("highlights")
    if not (isinstance(hls, list) and len(hls) == n):
        hls = [auto_highlights(l) for l in lines]
    else:
        hls = [h[:1] for h in hls]
    title = re.sub(r"[।|]+", "", item.get("title", "गरुड़ पुराण")).strip()
    t_hl = item.get("title_highlight") or title.split()[-1]
    title_img = text_sprite(title, [t_hl], 72, 2, line_gap=1.3, maxw=W - 140)
    cap_imgs = [text_sprite(l, hls[i], 56, 3, line_gap=1.28, maxw=W - 120) for i, l in enumerate(lines)]

    scenes, group_of = prepare_myth_scenes(item, tmp)
    voice, starts, durs = make_voice(lines, tmp)
    OUTRO, XF = 1.8, 0.5
    speech_end = starts[-1] + durs[-1]
    total = speech_end + OUTRO

    g_first = {g: min(i for i in range(n) if group_of[i] == g) for g in range(len(scenes))}
    g_last = {g: max(i for i in range(n) if group_of[i] == g) for g in range(len(scenes))}

    yy, xx = np.mgrid[0:OUT_H, 0:OUT_W]
    rr = np.sqrt(((xx - OUT_W / 2) / (OUT_W / 2)) ** 2 + ((yy - OUT_H / 2) / (OUT_H / 2)) ** 2)
    vig = Image.fromarray((np.clip((rr - 0.66) / 0.75, 0, 1) ** 1.5 * 150).astype("uint8"))
    sub_grad = Image.fromarray(
        (np.clip((yy[:, :1] - 1330) / 480.0, 0, 1) ** 1.3 * 150 * np.ones((1, OUT_W))).astype("uint8")
    )
    fog_a = _tile_noise(OUT_W, 760, 3, 90)
    fog_b = _tile_noise(OUT_W, 760, 8, 60)
    fog_a2, fog_b2 = Image.new("L", (OUT_W * 2, 760)), Image.new("L", (OUT_W * 2, 760))
    for im2, im1 in ((fog_a2, fog_a), (fog_b2, fog_b)):
        im2.paste(im1, (0, 0))
        im2.paste(im1, (OUT_W, 0))
    ray = Image.new("L", (OUT_W, OUT_H), 0)
    rd = ImageDraw.Draw(ray)
    for k in range(6):
        x0 = 120 + k * 190
        rd.polygon([(x0, 0), (x0 + 70, 0), (x0 + 520, OUT_H), (x0 + 250, OUT_H)], fill=60)
    ray = ray.filter(ImageFilter.GaussianBlur(30))
    dots = {r: soft_dot(r) for r in (3, 4, 6)}
    rng = random.Random(9)
    parts = [
        (rng.uniform(0, OUT_W), rng.uniform(0, OUT_H), rng.uniform(90, 210), rng.choice([3, 4, 6]), rng.uniform(0, 6.28))
        for _ in range(52)
    ]
    mark = handle_sprite(30)
    wmark = handle_sprite(26)
    wmark.putalpha(wmark.getchannel("A").point(lambda v: int(v * 0.32)))
    ic_big, big_f = instagram_icon(200), latin_font(46)

    def ease(x):
        x = min(1.0, max(0.0, x))
        return 0.5 - 0.5 * math.cos(math.pi * x)

    def render_scene(g, T):
        sc = scenes[g]
        tl = T - starts[g_first[g]]
        span = (starts[g_last[g]] + durs[g_last[g]]) - starts[g_first[g]] + XF
        prog = ease(tl / max(0.5, span))
        zin = g % 2 == 0
        z = 1.0 + 0.2 * prog if zin else 1.2 - 0.2 * prog
        cw = MBW / z
        ch = MBH / z
        sgn = 1.0 if g % 3 else -1.0
        l = (MBW - cw) * (0.5 + 0.6 * (prog - 0.5) * sgn)
        t = (MBH - ch) * (0.5 + 0.35 * (0.5 - prog))
        canvas = sc["bg"].copy()
        for (gx, gy, gr, col, mask) in sc["glow_sprites"]:
            pulse = 0.82 + 0.18 * math.sin(T * 3.1 + gx) + 0.05 * math.sin(T * 11 + gy)
            canvas.paste(col, (int(gx - gr), int(gy - gr)), mask.point(lambda v, p=pulse: int(v * p)))
        pos = {}
        for sp in sc["sprites"]:
            im = sp["img"]
            bob = sp["bob"] * (1.0 if sp["name"] == "soul" else 1.8) * math.sin(T * (2.6 if sp["name"] == "soul" else 1.25) + sp["ph"])
            if sp["sway"] and im.width < 500:
                im = im.rotate(sp["sway"] * math.sin(T * 1.1 + sp["ph"]), resample=Image.BICUBIC, center=(im.width / 2, im.height))
            x0, y0 = int(sp["x"] - im.width / 2), int(sp["y"] - im.height + bob)
            pos[sp["name"]] = (x0, y0)
            canvas.paste(im, (x0, y0), im)
        if sc["rope"]:
            a, b = sc["rope"]
            sa = next(s for s in sc["sprites"] if s["name"] == a)
            sb = next(s for s in sc["sprites"] if s["name"] == b)
            x1, y1 = pos[a][0] + sa["hand"][0], pos[a][1] + sa["hand"][1]
            x2, y2 = pos[b][0] + sb["neck"][0], pos[b][1] + sb["neck"][1]
            pts = []
            for k in range(0, 21):
                u = k / 20
                pts.append((x1 + (x2 - x1) * u, y1 + (y2 - y1) * u + 46 * math.sin(math.pi * u) + 6 * math.sin(T * 2 + u * 5)))
            dr = ImageDraw.Draw(canvas)
            dr.line(pts, fill=(60, 40, 22), width=11, joint="curve")
            dr.line(pts, fill=(178, 132, 70), width=6, joint="curve")
        return canvas.resize((OUT_W, OUT_H), Image.BILINEAR, box=(l, t, l + cw, t + ch))

    def frame(T):
        T = min(max(0.0, T), total - 1e-3)
        i = min(max(bisect.bisect_right(starts, T) - 1, 0), n - 1)
        x = T - starts[i]
        g = group_of[i]
        img = render_scene(g, T)
        gs = T - starts[g_first[g]]
        if g > 0 and gs < XF:
            img = Image.blend(render_scene(g - 1, T), img, ease(gs / XF))
        fx = scenes[g]["fx"]
        # fog (two layers scrolling at different speeds)
        fcol, fstr = fx["fog"]
        for lay, sp, k in ((fog_a2, 36.0, 1.0), (fog_b2, -54.0, 0.7)):
            off = int((T * sp) % OUT_W)
            m = lay.crop((off, 0, off + OUT_W, 760)).point(lambda v, s=fstr * k: int(v * s))
            img.paste(fcol, (0, OUT_H - 760 - 120), m)
        if fx.get("rays"):
            a = 0.55 + 0.45 * math.sin(T * 0.6)
            img.paste((255, 236, 170), (0, 0), ray.point(lambda v, s=a: int(v * s)))
        # embers / dust
        ec = fx["embers"]
        for px, py, sp, r, ph in parts:
            xx_ = px + 34 * math.sin(T * 0.7 + ph)
            yy_ = (py - sp * T) % (OUT_H + 80) - 40
            b = 0.45 + 0.5 * math.sin(T * 2.3 + ph)
            m = dots[r]
            img.paste((int(ec[0] * b), int(ec[1] * b), int(ec[2] * b)), (int(xx_ - m.width / 2), int(yy_ - m.height / 2)), m)
        if fx.get("flash"):
            env = max(0.0, math.sin(T * 0.37 + g * 2.3)) ** 60
            if env > 0.02:
                img = Image.blend(img, Image.new("RGB", (OUT_W, OUT_H), (232, 238, 255)), min(0.4, env * 0.4))
        img.paste((0, 0, 0), (0, 0), vig)
        if SUBTITLES:
            img.paste((0, 0, 0), (0, 0), sub_grad)
        img.paste(mark, (34, 34), mark)
        img.paste(wmark, ((OUT_W - wmark.width) // 2, OUT_H - 86), wmark)

        o = max(0.0, (T - speech_end) / OUTRO)
        if o > 0:
            img = Image.blend(img, Image.new("RGB", (OUT_W, OUT_H), (10, 8, 8)), min(0.92, o * 0.92))
            e = min(1.0, o * 1.5)
            ic = ic_big.copy()
            ic.putalpha(ic.getchannel("A").point(lambda v: int(v * e)))
            img.paste(ic, ((OUT_W - 200) // 2, OUT_H // 2 - 150), ic)
            d = ImageDraw.Draw(img)
            tx = f"@{HANDLE}"
            d.text(((OUT_W - d.textlength(tx, font=big_f)) / 2, OUT_H // 2 + 90), tx, font=big_f,
                   fill=(int(255 * e),) * 3)
        if T < 3.6 and o == 0:
            e = min(1.0, T / 0.5) * min(1.0, (3.6 - T) / 0.6)
            t_img = title_img.copy()
            t_img.putalpha(t_img.getchannel("A").point(lambda v: int(v * e)))
            img.paste(t_img, (0, 170 - t_img.height // 2), t_img)
        if SUBTITLES and o < 0.6:
            c = cap_imgs[i]
            e = (1 - (1 - min(1.0, x / 0.3)) ** 3) * (1 - o / 0.6)
            if e < 1:
                c = c.copy()
                c.putalpha(c.getchannel("A").point(lambda v: int(v * e)))
            img.paste(c, (0, 1640 - c.height // 2 + int(16 * (1 - e))), c)
        return np.ascontiguousarray(img, dtype=np.uint8)

    video = VideoClip(frame, duration=total)
    songs = list(Path("music").glob("*.mp3"))
    music_path = str(random.choice(songs)) if songs else f"{tmp}/music.wav"
    if not songs:
        make_music_dark(music_path, total + 1)
    m = AudioFileClip(music_path).volumex(0.17)
    m = m.subclip(0, min(m.duration, total)).audio_fadeout(1.5)
    audio = CompositeAudioClip(voice + [m]).set_duration(total)
    video.set_audio(audio).write_videofile(
        out,
        fps=MYTH_FPS,
        codec="libx264",
        audio_codec="aac",
        audio_fps=44100,
        audio_bitrate="128k",
        preset="medium",
        ffmpeg_params=["-pix_fmt", "yuv420p", "-crf", "23", "-maxrate", "5M", "-bufsize", "10M", "-movflags", "+faststart"],
        logger=None,
    )
    NARRATION = "katha"
    print(f"reel length: {total:.0f}s, size: {os.path.getsize(out) / 1e6:.1f} MB")


# ----------------------------------------------------------- Instagram posting
def post_instagram(path, caption):
    ig, token = os.environ["IG_USER_ID"], os.environ["IG_TOKEN"]
    r = requests.post(
        f"{GRAPH}/{ig}/media",
        data={"media_type": "REELS", "upload_type": "resumable", "caption": caption, "access_token": token},
    )
    if not r.ok:
        raise RuntimeError(f"Container error: {r.text}")
    cid, uri = r.json()["id"], r.json()["uri"]
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        up = requests.post(
            uri,
            headers={"Authorization": f"OAuth {token}", "offset": "0", "file_size": str(size)},
            data=f,
        )
    print("upload:", up.status_code, up.text)
    if not up.ok:
        raise RuntimeError("Video upload failed")
    for _ in range(40):
        s = requests.get(f"{GRAPH}/{cid}", params={"fields": "status_code", "access_token": token}).json()
        print("status:", s)
        if s.get("status_code") == "FINISHED":
            break
        if s.get("status_code") == "ERROR":
            raise RuntimeError(f"Processing failed: {s}")
        time.sleep(15)
    r = requests.post(f"{GRAPH}/{ig}/media_publish", data={"creation_id": cid, "access_token": token})
    if not r.ok:
        raise RuntimeError(f"Publish error: {r.text}")
    print("Published:", r.json())


# ------------------------------------------------------- YouTube Shorts posting
def _get_youtube_access_token() -> str:
    resp = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": os.environ["YT_CLIENT_ID"],
            "client_secret": os.environ["YT_CLIENT_SECRET"],
            "refresh_token": os.environ["YT_REFRESH_TOKEN"],
            "grant_type": "refresh_token",
        },
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()["access_token"]


def post_youtube_short(video_path: str, title: str, description: str, tags: list[str] | None = None) -> str:
    access_token = _get_youtube_access_token()

    clean_title = re.sub(r"[।|]+", "", title or "गरुड़ पुराण कथा").strip()[:88]
    if "#shorts" not in clean_title.lower():
        clean_title = f"{clean_title} #Shorts"[:100]

    clean_desc = f"{(description or '').strip()}\n\n#GarudPuran #HindiKatha #Shorts".strip()[:4900]
    file_size = os.path.getsize(video_path)

    init_resp = requests.post(
        "https://www.googleapis.com/upload/youtube/v3/videos",
        params={"uploadType": "resumable", "part": "snippet,status"},
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": "video/mp4",
            "X-Upload-Content-Length": str(file_size),
        },
        json={
            "snippet": {
                "title": clean_title,
                "description": clean_desc,
                "tags": tags or ["Garud Puran", "Hindi Katha", "Sanatan Dharma", "Shorts"],
                "categoryId": "22",
                "defaultLanguage": "hi",
                "defaultAudioLanguage": "hi",
            },
            "status": {
                "privacyStatus": "public",
                "selfDeclaredMadeForKids": False,
            },
        },
        timeout=30,
    )
    init_resp.raise_for_status()
    upload_url = init_resp.headers["Location"]

    with open(video_path, "rb") as video_file:
        upload_resp = requests.put(
            upload_url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "video/mp4",
            },
            data=video_file,
            timeout=180,
        )
    upload_resp.raise_for_status()

    video_id = upload_resp.json()["id"]
    print(f"YouTube Short uploaded: https://youtube.com/shorts/{video_id}")
    return video_id


# ---------------------------------------------------------------------------
THEMES = [
    ("दान", "सच्चे मन से किया गया दान कभी व्यर्थ नहीं जाता"),
    ("कर्म", "जैसा कर्म वैसा फल, कर्म ही अंत में साथ जाते हैं"),
    ("सत्य", "सत्य बोलने वाले का मन और जीवन दोनों हल्के रहते हैं"),
    ("क्षमा", "क्षमा करने वाला सबसे बड़ा होता है"),
    ("माता-पिता की सेवा", "माता-पिता की सेवा सबसे बड़ा धर्म है"),
    ("अहंकार का अंत", "अहंकार इंसान को गिराता है, विनम्रता उठाती है"),
    ("समय का महत्व", "बीता समय लौटकर नहीं आता, अच्छे काम आज ही करें"),
    ("लोभ का परिणाम", "लालच इंसान से उसका सुख छीन लेता है"),
    ("परोपकार", "दूसरों की भलाई ही सबसे बड़ा पुण्य है"),
    ("गुरु का सम्मान", "गुरु और बड़ों का सम्मान जीवन को राह दिखाता है"),
    ("मित्रता और विश्वास", "सच्चा मित्र और विश्वास जीवन की पूँजी हैं"),
    ("संतोष", "संतोष से बड़ा कोई धन नहीं"),
    ("जीवों पर दया", "हर जीव पर दया करना धर्म है"),
    ("अतिथि सत्कार", "अतिथि का सत्कार करने वाले के घर में सुख बसता है"),
    ("मीठी वाणी", "मीठी वाणी से बड़ा कोई आभूषण नहीं"),
]
CHARACTERS = [
    "गरीब किसान", "धनी सेठ", "युवा विद्यार्थी", "बूढ़ी दादी", "एक राजा",
    "साधु", "लकड़हारा", "कुम्हार", "मछुआरा", "ग्वाला", "वैद्य", "शिल्पकार",
    "सैनिक", "पुजारी", "नाविक", "बुनकर", "किसान की बेटी", "व्यापारी",
    "मंत्री", "चरवाहा", "सुनार", "ब्राह्मण", "माली", "लोहार", "एक बच्चा",
]
SETTINGS = [
    "गाँव", "नगर", "जंगल के किनारे", "नदी के तट", "पर्वत की तलहटी",
    "मंदिर के पास", "राजदरबार", "बाज़ार", "तीर्थ मार्ग", "खेत", "आश्रम", "समुद्र किनारा",
]
BANNED = ["नरक", "यमदूत", "खून", "यातना", "मांस", "शराब"]
YEAR = 365


def premise(n):
    pairs = [(t, c) for t in range(len(THEMES)) for c in range(len(CHARACTERS))]
    random.Random(2026).shuffle(pairs)
    t, c = pairs[n % YEAR]
    return THEMES[t], CHARACTERS[c], SETTINGS[n % len(SETTINGS)]


def generate_story(n, key):
    (theme, moral), who, where = premise(n)
    model = gemini_model("text")
    prompt = f"""Write a short original Hindi moral story for an Instagram reel and YouTube Short (35-45 seconds when spoken),
told like a warm village storyteller (katha). It will be shown as a cartoon video.
Theme: {theme}. Moral: {moral}.
Main character: {who}. Setting: {where}.
Rules:
- Natural spoken Hindi in Devanagari only. No English words in the story lines.
- 7 or 8 lines. Each line is ONE short sentence (under 65 characters).
- Line 1 must be a sharp curiosity hook or direct tension/question (under 12 words) that stops scrolling immediately.
- Middle lines: a simple story with character, problem, turning point, and clear outcome.
- Last 2 lines: mention "गरुड़ पुराण की सीख", then end with a short 1-2 word choice question for comments (for example, asking viewers to reply with one of two Hindi words like "सत्य" or "क्षमा").
- Give the characters simple Indian names. Gentle and positive. NO hell, punishment, violence, death scenes, or graphic content.
- Do not claim to quote the Garuda Purana. It is an original story inspired by its teachings.
- "title": a catchy Hindi title of 2-3 words about the lesson. "title_highlight": the 1 word of the title to show in gold.
- "highlights": for EVERY line, a list of 1 important word copied exactly from that line (shown in gold).
- "character": ONE English sentence describing how the main characters look (age, clothes colours, hair) so every picture matches.
- "scenes": for EVERY line, ONE English sentence describing the picture for that line (who, where, what they do, mood). No text in the picture.
- Also write a Hindi caption (2-3 short lines) that includes a save-worthy rule/checklist line ("सेव करके रखें:") and 7 hashtags mixing Hindi and English, including #गरुड़पुराण and #garudapuran.
Return ONLY JSON: {{"title": "...", "title_highlight": "...", "character": "...", "line_list": ["..."], "highlights": [["..."]], "scenes": ["..."], "caption": "..."}}"""
    url = f"{GEMINI_BASE}/models/{model}:generateContent"
    last = None
    for _ in range(3):
        try:
            r = requests.post(
                url,
                headers={"x-goog-api-key": key},
                timeout=90,
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": 1.0, "responseMimeType": "application/json"},
                },
            )
            r.raise_for_status()
            text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            data = json.loads(text.strip().strip("`").replace("json\n", "", 1))
            lines = [str(x).strip() for x in data["line_list"]]
            ok = (
                6 <= len(lines) <= 10
                and all(0 < len(x) <= 120 for x in lines)
                and all(any("\u0900" <= ch <= "\u097f" for ch in x) for x in lines)
                and not any(b in " ".join(lines) for b in BANNED)
            )
            if not ok:
                raise ValueError("story failed checks")
            hl = data.get("highlights")
            scenes = data.get("scenes")
            return {
                "title": str(data.get("title") or "गरुड़ पुराण कथा").strip(),
                "title_highlight": str(data.get("title_highlight") or "").strip(),
                "character": str(data.get("character") or "").strip(),
                "line_list": lines,
                "highlights": hl if isinstance(hl, list) and len(hl) == len(lines) else None,
                "scenes": (
                    [str(s) for s in scenes]
                    if isinstance(scenes, list) and len(scenes) == len(lines)
                    else None
                ),
                "caption": str(data["caption"]).strip(),
                "meta": f"{theme} | {who} | {where}",
            }
        except Exception as e:
            last = e
            time.sleep(3)
    raise RuntimeError(f"Gemini story failed: {last}")


# ------------------------------------------------------------- mythic story engine
MYTH_TOPICS = [
    ("मृत्यु के समय यमदूत कैसे आते हैं", "जीवन भर के अच्छे कर्म ही अंत में सहारा बनते हैं"),
    ("वैतरणी नदी और गौ-सेवा का महत्व", "दया और सेवा हर राह आसान करती है"),
    ("चित्रगुप्त का लेखा-जोखा", "हर छोटे-बड़े कर्म का हिसाब होता है, इसलिए आज अच्छा कर्म कीजिए"),
    ("मृत्यु के बाद तेरह दिन का रहस्य", "अपनों को जीते जी प्रेम और सम्मान दीजिए"),
    ("पिंडदान और तर्पण क्यों किया जाता है", "श्रद्धा और कृतज्ञता सबसे बड़ा धर्म है"),
    ("अंतिम समय में तुलसी और गंगाजल", "हरि नाम का स्मरण कभी देर से नहीं होता"),
    ("अन्नदान का फल", "भूखे को भोजन कराना सबसे बड़ा पुण्य है"),
    ("माता-पिता की सेवा का फल", "माता-पिता की सेवा सबसे बड़ा धर्म है"),
    ("झूठ और छल का परिणाम", "सत्य का रास्ता कठिन है पर वही हल्का रखता है"),
    ("जल दान और प्याऊ का पुण्य", "प्यासे को पानी पिलाना बड़ा पुण्य माना गया है"),
    ("वृक्ष लगाने का पुण्य", "एक पौधा कई पीढ़ियों को छाँव देता है"),
    ("गौ-सेवा और दया", "हर जीव पर दया करना धर्म है"),
    ("अतिथि सत्कार का महत्व", "अतिथि का सम्मान घर में सुख लाता है"),
    ("क्रोध और अहंकार का फल", "क्रोध और अहंकार इंसान को भीतर से खोखला कर देते हैं"),
    ("लोभ और कंजूसी का परिणाम", "जो धन किसी के काम न आए वह बोझ बन जाता है"),
    ("दूसरों का हक़ मारने का परिणाम", "ईमानदारी की कमाई ही टिकती है"),
    ("सच्चे मन से क्षमा", "क्षमा करने वाला मन से हल्का हो जाता है"),
    ("श्राद्ध और पितरों का स्मरण", "बुज़ुर्गों का सम्मान जीते जी भी कीजिए"),
    ("आत्मा की यात्रा का रहस्य", "इस जीवन के कर्म आगे का रास्ता तय करते हैं"),
    ("धर्मराज के न्याय का सत्य", "न्याय में धन-पद नहीं, कर्म गिने जाते हैं"),
    ("गरुड़ जी का भगवान विष्णु से पहला प्रश्न", "सच्चा ज्ञान जीवन का दृष्टिकोण बदल देता है"),
    ("मनुष्य के साथ अंत में क्या जाता है", "धन नहीं, कर्म साथ जाते हैं"),
    ("विद्या दान का महत्व", "ज्ञान बाँटने से बढ़ता है"),
    ("वाणी के संयम का फल", "मीठी वाणी सबसे बड़ा पुण्य है"),
    ("समय पर किए पुण्य की शक्ति", "अच्छा काम कल पर मत टालिए"),
    ("हरि स्मरण से मिलने वाली शांति", "सच्ची भक्ति मन को निर्भय करती है"),
    ("गुरु और बड़ों के आशीर्वाद की शक्ति", "बड़ों का आशीर्वाद सबसे बड़ी पूँजी है"),
    ("परोपकार का फल", "दूसरों की भलाई ही सच्चा धन है"),
    ("संतोष और सादगी का सुख", "संतोष से बड़ा कोई धन नहीं"),
]
MYTH_BANNED = ["खून", "रक्त", "मांस", "शराब", "अंग काट", "चीख", "बलात्कार", "आत्महत्या"]


def myth_premise(n):
    order = list(range(len(MYTH_TOPICS)))
    random.Random(2027).shuffle(order)
    return MYTH_TOPICS[order[n % len(order)]]


def generate_myth_story(n, key):
    topic, lesson = myth_premise(n)
    model = gemini_model("text")
    kinds = ", ".join(MYTH_KINDS)
    prompt = f"""Write a dramatic, respectful Hindi narration for a 70-85 second Instagram reel / YouTube Short.
Topic: "{topic}", based on popular teachings and traditions associated with the Garuda Purana (as told in Hindu tradition).
Lesson to land at the end: {lesson}.
It will be shown as dark mythological animation (Yamdoot, Vaitarani, Yamlok, Chitragupta, ghats, diyas, light).
Tone: solemn documentary storyteller, like a wise pandit narrating, gripping but never scary-for-the-sake-of-scaring.
Rules:
- Natural spoken Hindi in Devanagari only. No English words in the lines.
- 12 to 14 lines. Each line is ONE short sentence (under 70 characters).
- Line 1: a gripping question or hook (under 12 words) that stops scrolling.
- Lines 2-9: the story of the topic in order, one clear step per line. Say "गरुड़ पुराण के अनुसार", "मान्यता है" or "कहा जाता है" for beliefs. Never state them as proven fact.
- Second-last line: one concrete good deed the viewer can do today. Last line: a short question for comments (reply with one Hindi word).
- NO gore, NO blood, NO torture descriptions, NO threats to the viewer, NO real people, NO religious conflict, NO medical or legal claims.
- Do not quote verses or claim exact quotations. It is a retelling of popular belief.
- "title": a gripping Hindi title of 2-4 words. "title_highlight": the 1 word of the title shown in gold.
- "highlights": for EVERY line, a list of 1 important word copied exactly from that line (shown in gold).
- "scenes": for EVERY line pick ONE key that best fits the picture: {kinds}. (home = deathbed room with family, tulsi = tulsi plant and diyas, arrive = Yamdoots arriving, march = soul led across a burning desert, river = Vaitarani river at night, forest = dark forest, gate = Yamlok palace gate, court = Chitragupta's ledger and Yamraj's court, ghat = river ghat with pind-daan, light = Vishnudoots and golden light, heaven = peaceful golden heaven, earth = ordinary village life and good deeds, banyan = banyan tree by a river.)
- "image_prompts": for EVERY line ONE English sentence describing the illustration (who, where, mood). No text in the picture.
- Also write a Hindi caption (2-3 short lines) with a save-worthy line ("सेव करके रखें:") and 7 hashtags mixing Hindi and English, including #गरुड़पुराण and #garudapuran.
Return ONLY JSON: {{"title": "...", "title_highlight": "...", "line_list": ["..."], "highlights": [["..."]], "scenes": ["..."], "image_prompts": ["..."], "caption": "..."}}"""
    url = f"{GEMINI_BASE}/models/{model}:generateContent"
    last = None
    for _ in range(3):
        try:
            r = requests.post(
                url,
                headers={"x-goog-api-key": key},
                timeout=120,
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": 0.9, "responseMimeType": "application/json"},
                },
            )
            r.raise_for_status()
            text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            data = json.loads(text.strip().strip("`").replace("json\n", "", 1))
            lines = [str(x).strip() for x in data["line_list"]]
            ok = (
                10 <= len(lines) <= 16
                and all(0 < len(x) <= 100 for x in lines)
                and all(any("\u0900" <= ch <= "\u097f" for ch in x) for x in lines)
                and not any(b in " ".join(lines) for b in MYTH_BANNED)
            )
            if not ok:
                raise ValueError("story failed checks")
            hl = data.get("highlights")
            sc = data.get("scenes")
            ip = data.get("image_prompts")
            return {
                "mode": "mythic",
                "title": str(data.get("title") or topic).strip(),
                "title_highlight": str(data.get("title_highlight") or "").strip(),
                "line_list": lines,
                "highlights": hl if isinstance(hl, list) and len(hl) == len(lines) else None,
                "scenes": [str(s) for s in sc] if isinstance(sc, list) and len(sc) == len(lines) else None,
                "image_prompts": [str(s) for s in ip] if isinstance(ip, list) and len(ip) == len(lines) else None,
                "caption": str(data["caption"]).strip(),
                "meta": f"mythic | {topic}",
            }
        except Exception as e:
            last = e
            time.sleep(3)
    raise RuntimeError(f"Gemini mythic story failed: {last}")


def backup_myth_story(n):
    path = Path("myth_scripts.json")
    if not path.exists():
        return None
    scripts = json.load(open(path, encoding="utf-8"))
    item = dict(scripts[n % len(scripts)])
    item["mode"] = "mythic"
    return item


def get_story(n):
    key = os.getenv("GEMINI_API_KEY")
    mode = STORY_MODE
    if mode == "mix":
        mode = "mythic" if n % 2 == 0 else "katha"
    if mode == "mythic":
        if key:
            try:
                return generate_myth_story(n, key)
            except Exception as e:
                print("Gemini mythic story failed, using backup:", e)
        item = backup_myth_story(n)
        if item:
            return item
    if key:
        try:
            return generate_story(n, key)
        except Exception as e:
            print("Gemini failed, using backup story:", e)
    scripts = json.load(open("scripts.json", encoding="utf-8"))
    return scripts[n % len(scripts)]


def main():
    state = json.load(open("posted.json", encoding="utf-8"))
    n = state["next"]
    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%Y-%m-%d")
    if os.getenv("GITHUB_EVENT_NAME") == "schedule" and state.get("last_date") == today and not DRY_RUN:
        print("Already posted today, skipping this scheduled run.")
        return
    item = get_story(n)
    print("Story", n, "|", item.get("meta", "backup story"))
    out = "reel.mp4"
    if item.get("mode") == "mythic":
        build_mythic_video(item, out)
    else:
        build_video(item, out)
    master_audio(out)
    print("Video ready:", out)
    if DRY_RUN:
        print("DRY_RUN=1, skipping posting.")
        return

    ig_posted = False
    ig_error = None
    if os.getenv("IG_USER_ID") and os.getenv("IG_TOKEN"):
        try:
            post_instagram(out, item["caption"])
            ig_posted = True
        except Exception as e:
            ig_error = str(e)
            print(f"Instagram posting failed: {e}")
    else:
        print("Instagram secrets missing, skipping Instagram post.")

    yt_video_id = None
    yt_error = None
    if all(os.getenv(k) for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")):
        try:
            yt_video_id = post_youtube_short(
                video_path=out,
                title=item.get("title", "गरुड़ पुराण कथा"),
                description=item.get("caption", ""),
            )
        except Exception as e:
            yt_error = str(e)
            print(f"YouTube upload failed: {e}")
    else:
        print("YouTube secrets missing, skipping YouTube Short upload.")

    if not ig_posted and not yt_video_id:
        raise RuntimeError(f"Both Instagram and YouTube failed. IG: {ig_error} | YT: {yt_error}")

    state["next"] = n + 1
    state["last_date"] = today
    log_entry = {
        "n": n,
        "meta": item.get("meta", "backup"),
        "first_line": item["line_list"][0],
        "ig_posted": ig_posted,
    }
    if ig_error:
        log_entry["ig_error"] = ig_error
    if yt_video_id:
        log_entry["yt_video_id"] = yt_video_id
        log_entry["yt_url"] = f"https://youtube.com/shorts/{yt_video_id}"
    elif yt_error:
        log_entry["yt_error"] = yt_error

    state.setdefault("log", []).append(log_entry)
    json.dump(state, open("posted.json", "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    main()
