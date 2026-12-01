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

from scenes import make_scene as draw_scene
from scenes import story_profile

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
GRAPH = "https://graph.facebook.com/v21.0"

STYLE = (
    "flat 2D Indian storybook cartoon illustration, warm earthy colors, clean thin black outlines, "
    "simple friendly faces, natural anatomically accurate hands, soft golden sunlight, "
    "Indian village or temple or courtyard background, consistent art style across scenes, "
    "no anime, no realistic photo, no 3D render, no text, no watermark, square composition"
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
    pace = 1.0 if i == 0 else (0.9 if i >= n - 2 else 0.95)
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


def get_story(n):
    key = os.getenv("GEMINI_API_KEY")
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
    item = get_story(n)
    print("Story", n, "|", item.get("meta", "backup story"))
    out = "reel.mp4"
    build_video(item, out)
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
