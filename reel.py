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
    "2D illustrated story scene in warm earthy tones, thin black outlines, small expressive eyes, "
    "soft golden light beam, Indian village or temple or courtyard setting, clear visual storytelling, "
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
    total =