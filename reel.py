"""Hindi katha reel generator (cartoon-scene style) + Instagram auto-poster.

Look copied from the reference reel:
  * 1080x1920, 30 fps, black top bar with a two-tone title (white + gold keyword)
  * square cartoon scene in the middle, changes with every spoken line
    (slow zoom/pan, soft cross-fade, glowing floating particles, vignette)
  * black bottom bar with the spoken line, key words in gold
  * @handle watermark that hops between corners, big Instagram end card
  * warm Hindi storyteller voice (edge-tts) with calm, continuous pacing
"""
import asyncio, base64, bisect, glob, json, math, os, random, re, tempfile, time, wave
from pathlib import Path
from urllib.parse import quote

import edge_tts, numpy as np, requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
from moviepy.editor import AudioFileClip, CompositeAudioClip, VideoClip

# ----------------------------------------------------------------- settings
W, H, FPS = 1080, 1920, 30
TOP_H, SC = 420, 1080            # top bar height, square scene size
BIG = 1240                       # scene is rendered a bit larger so it can zoom/pan
TITLE_CY, CAPTION_CY = 210, 1690
GOLD = (248, 176, 40)
WHITE = (255, 255, 255)

VOICE = os.getenv("VOICE", "hi-IN-MadhurNeural")   # female: hi-IN-SwaraNeural
HANDLE = os.getenv("HANDLE", "garud_puran_vani")      # shown as @handle on the reel
IMAGE_PROVIDER = os.getenv("IMAGE_PROVIDER", "auto")  # auto | gemini | pollinations | procedural
TTS_PROVIDER = os.getenv("TTS_PROVIDER", "auto")      # auto | edge | gemini | gtts
GEMINI_VOICE = os.getenv("GEMINI_VOICE", "Charon")    # Gemini TTS voice (e.g. Kore, Aoede = female)
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
DRY_RUN = os.getenv("DRY_RUN") == "1"
GRAPH = "https://graph.facebook.com/v21.0"

STYLE = ("flat 2D vector cartoon illustration, Indian village, warm earthy colours, simple "
         "characters with round heads and small black dot eyes, soft golden light, clean shapes, "
         "no text, no watermark, square composition")


# -------------------------------------------------- Gemini model auto-picker
_models = {}


def gemini_model(kind):
    """Google retires model names often (gemini-2.5-flash now gives 404), so instead of a
    hard-coded name we ask the API which models this key can use and take the newest one.
    kind: text | image | tts.  You can still force a name with GEMINI_MODEL /
    GEMINI_IMAGE_MODEL / GEMINI_TTS_MODEL."""
    env = {"text": "GEMINI_MODEL", "image": "GEMINI_IMAGE_MODEL", "tts": "GEMINI_TTS_MODEL"}[kind]
    if os.getenv(env):
        return os.environ[env]
    if kind in _models:
        return _models[kind]
    key = os.environ["GEMINI_API_KEY"]
    names, token = [], None
    while True:
        r = requests.get(f"{GEMINI_BASE}/models", headers={"x-goog-api-key": key}, timeout=30,
                         params={"pageSize": 1000, **({"pageToken": token} if token else {})})
        r.raise_for_status()
        j = r.json()
        names += [m["name"].split("/")[-1] for m in j.get("models", [])
                  if "generateContent" in m.get("supportedGenerationMethods", [])]
        token = j.get("nextPageToken")
        if not token:
            break

    def ver(n):
        m = re.search(r"gemini-(\d+(?:\.\d+)*)", n)
        return tuple(int(x) for x in m.group(1).split(".")) if m else (0,)

    bad = ("image", "tts", "live", "audio", "omni", "robotics", "computer", "transcribe", "translate", "lite")
    if kind == "text":
        c = [n for n in names if re.fullmatch(r"gemini-[\d.]+-flash", n)] or \
            [n for n in names if "flash" in n and not any(b in n for b in bad)]
    elif kind == "image":
        c = [n for n in names if "image" in n and "flash" in n] or [n for n in names if "image" in n]
    else:
        c = [n for n in names if "tts" in n and "flash" in n and "lite" not in n] or [n for n in names if "tts" in n]
    if not c:
        raise RuntimeError(f"no Gemini {kind} model available for this API key")
    c.sort(key=lambda n: (ver(n), "preview" not in n), reverse=True)   # newest, stable first
    _models[kind] = c[0]
    print(f"using Gemini {kind} model: {c[0]}")
    return c[0]


# --------------------------------------------------------------------- fonts
def find_font():
    if os.getenv("FONT_PATH"):
        return os.environ["FONT_PATH"]
    for pat in ["fonts/NotoSansDevanagari*Bold*.ttf", "fonts/*.ttf",
                "/usr/share/fonts/**/NotoSansDevanagari-Bold.ttf",
                "/usr/share/fonts/**/NotoSansDevanagari*.ttf",
                "C:/Windows/Fonts/Nirmala*.ttf", "/Library/Fonts/*Devanagari*.ttf"]:
        hits = glob.glob(pat, recursive=True)
        if hits:
            return hits[0]
    raise SystemExit("Devanagari font not found. Put NotoSansDevanagari-Bold.ttf in ./fonts or set FONT_PATH.")


def font(size):
    return ImageFont.truetype(find_font(), size, layout_engine=ImageFont.Layout.RAQM)


def latin_font(size):
    for p in ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "C:/Windows/Fonts/arialbd.ttf",
              "/Library/Fonts/Arial Bold.ttf", "/System/Library/Fonts/Helvetica.ttc"]:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return font(size)


# ------------------------------------------------------- text sprites (gold words)
PUNCT = ",।?.!\"'“”‘’:;-–—…"


def norm(w):
    return w.strip(PUNCT)


def text_sprite(text, highlights, size, max_lines, line_gap=1.45, maxw=W - 150):
    """Centered white text, words listed in `highlights` in gold. Shrinks to fit max_lines."""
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
    """Fallback when a story has no highlight list: gold = the two longest words."""
    ws = sorted({norm(w) for w in line.split() if len(norm(w)) > 3}, key=len, reverse=True)
    return ws[:2]


def instagram_icon(size):
    yy, xx = np.mgrid[0:size, 0:size]
    t = np.clip((xx + (size - yy)) / (2.0 * size), 0, 1)[..., None]
    stops = np.array([(253, 200, 48), (238, 42, 123), (98, 40, 215)], dtype=float)
    col = np.where(t < 0.5, stops[0] + (stops[1] - stops[0]) * (t * 2),
                   stops[1] + (stops[2] - stops[1]) * ((t - 0.5) * 2))
    ic = Image.fromarray(col.astype("uint8"), "RGB").convert("RGBA")
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, size - 1, size - 1), radius=int(size * .26), fill=255)
    ic.putalpha(m)
    d, p, lw = ImageDraw.Draw(ic), int(size * .2), max(3, size // 20)
    d.rounded_rectangle((p, p, size - p, size - p), radius=int(size * .17), outline=WHITE, width=lw)
    c, r = size // 2, int(size * .19)
    d.ellipse((c - r, c - r, c + r, c + r), outline=WHITE, width=lw)
    d.ellipse((size - p - int(size * .12), p + int(size * .05),
               size - p - int(size * .05), p + int(size * .12)), fill=WHITE)
    return ic


def handle_sprite(size=34):
    """Small Instagram icon + @handle watermark (like the reference reel)."""
    f = latin_font(size)
    t = f"@{HANDLE}"
    tw = int(ImageDraw.Draw(Image.new("L", (10, 10))).textlength(t, font=f))
    ic = instagram_icon(size + 6)
    img = Image.new("RGBA", (tw + ic.width + 14, ic.height + 4), (0, 0, 0, 0))
    img.paste(ic, (0, 2), ic)
    ImageDraw.Draw(img).text((ic.width + 12, 2), t, font=f, fill=(255, 255, 255, 235))
    return img


# ----------------------------------------------------------- procedural cartoon scene
SKIES = [((255, 222, 170), (247, 160, 98)), ((250, 205, 150), (232, 120, 84)),
         ((135, 185, 230), (252, 228, 182)), ((46, 48, 104), (206, 118, 96))]
KURTAS = [(240, 172, 44), (62, 104, 164), (182, 62, 62), (72, 142, 92), (150, 84, 160)]


def draw_person(d, cx, gy, s, kurta, smile=True):
    skin, dark = (238, 188, 140), (28, 20, 18)
    d.ellipse((cx - 38 * s, gy - 10 * s, cx + 38 * s, gy + 8 * s), fill=(0, 0, 0, 60) if d.im.mode == "RGBA" else (150, 110, 70))
    for dx in (-14, 14):                                              # legs / dhoti
        d.rounded_rectangle((cx + (dx - 11) * s, gy - 82 * s, cx + (dx + 11) * s, gy - 8 * s), radius=int(8 * s), fill=(246, 240, 228))
        d.ellipse((cx + (dx - 13) * s, gy - 16 * s, cx + (dx + 15) * s, gy), fill=dark)
    d.rounded_rectangle((cx - 34 * s, gy - 160 * s, cx + 34 * s, gy - 70 * s), radius=int(20 * s), fill=kurta)
    for sx in (-1, 1):                                                # arms
        d.line((cx + sx * 32 * s, gy - 148 * s, cx + sx * 50 * s, gy - 96 * s), fill=kurta, width=int(15 * s))
        d.ellipse((cx + sx * 50 * s - 8 * s, gy - 104 * s, cx + sx * 50 * s + 8 * s, gy - 88 * s), fill=skin)
    d.rectangle((cx - 8 * s, gy - 176 * s, cx + 8 * s, gy - 158 * s), fill=skin)   # neck
    hy = gy - 200 * s
    d.ellipse((cx - 36 * s, hy - 38 * s, cx + 36 * s, hy + 38 * s), fill=skin)      # head
    d.pieslice((cx - 38 * s, hy - 42 * s, cx + 38 * s, hy + 30 * s), 180, 360, fill=dark)  # hair
    for ex in (-13, 13):
        d.ellipse((cx + ex * s - 3.5 * s, hy - 2 * s, cx + ex * s + 3.5 * s, hy + 6 * s), fill=dark)
    if smile:
        d.arc((cx - 12 * s, hy + 8 * s, cx + 12 * s, hy + 24 * s), 20, 160, fill=dark, width=max(2, int(3 * s)))
    else:
        d.line((cx - 8 * s, hy + 18 * s, cx + 8 * s, hy + 18 * s), fill=dark, width=max(2, int(3 * s)))


def procedural_scene(i, n, seed):
    """Flat village scene used when no AI image is available."""
    rng = random.Random(seed * 131 + i)
    S = BIG
    top, bot = SKIES[1] if i == n - 1 else SKIES[(i * 2 + seed) % len(SKIES)]
    y = np.linspace(0, 1, S)[:, None, None]
    sky = (np.array(top) + (np.array(bot) - np.array(top)) * y) * np.ones((S, S, 3))
    img = Image.fromarray(sky.astype("uint8"))
    d = ImageDraw.Draw(img)
    gy = int(S * .74)
    sx, sy = rng.randint(250, 950), rng.randint(150, 330)
    glow = Image.new("RGB", (S, S))
    ImageDraw.Draw(glow).ellipse((sx - 150, sy - 150, sx + 150, sy + 150), fill=(255, 235, 190))
    img = Image.blend(img, glow.filter(ImageFilter.GaussianBlur(70)), .35)
    d = ImageDraw.Draw(img)
    d.ellipse((sx - 55, sy - 55, sx + 55, sy + 55), fill=(255, 240, 200))
    for k, col in enumerate([(120, 96, 120), (92, 108, 86)]):         # hills
        pts = [(0, gy)] + [(x, gy - 120 + k * 50 - int(70 * math.sin(x / 190 + k * 2 + seed))) for x in range(0, S + 60, 60)] + [(S, gy)]
        d.polygon(pts, fill=col)
    d.rectangle((0, gy, S, S), fill=(176, 120, 76))
    d.rectangle((0, gy, S, gy + 14), fill=(142, 94, 58))
    hx = rng.choice([140, 760])                                       # house
    d.rectangle((hx, gy - 330, hx + 340, gy), fill=(206, 112, 78))
    d.polygon([(hx - 30, gy - 330), (hx + 370, gy - 330), (hx + 300, gy - 410), (hx + 40, gy - 410)], fill=(98, 56, 40))
    d.rectangle((hx + 40, gy - 230, hx + 130, gy), fill=(52, 34, 28))
    d.rectangle((hx + 205, gy - 250, hx + 295, gy - 160), fill=(255, 218, 130), outline=(98, 56, 40), width=8)
    tx = S - hx - 200 if hx < 500 else 120                             # tree
    d.rectangle((tx - 18, gy - 250, tx + 18, gy), fill=(92, 60, 40))
    for ox, oy, r in [(0, -300, 110), (-70, -240, 80), (70, -240, 80)]:
        d.ellipse((tx + ox - r, gy + oy - r, tx + ox + r, gy + oy + r), fill=(74, 130, 76))
    for px in rng.sample(range(40, S - 40, 90), 2):                    # clay pots
        d.ellipse((px - 26, gy + 40, px + 26, gy + 100), fill=(166, 82, 52))
    a = rng.randint(380, 560)
    draw_person(d, a, gy + 120, 1.55, rng.choice(KURTAS), smile=(i % 3 != 1))
    if rng.random() < .65:
        draw_person(d, a + rng.randint(230, 330), gy + 120, 1.4, rng.choice(KURTAS), smile=True)
    return img


# ------------------------------------------------------------ AI scene images
def gen_image_gemini(prompt, path):
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        return False
    model = gemini_model("image")
    r = requests.post(f"{GEMINI_BASE}/models/{model}:generateContent",
                      headers={"x-goog-api-key": key}, timeout=120,
                      json={"contents": [{"parts": [{"text": prompt}]}],
                            "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]}})
    r.raise_for_status()
    for p in r.json()["candidates"][0]["content"]["parts"]:
        dat = p.get("inlineData") or p.get("inline_data")
        if dat:
            Path(path).write_bytes(base64.b64decode(dat["data"]))
            return True
    return False


def gen_image_pollinations(prompt, path, seed):
    r = requests.get(f"https://image.pollinations.ai/prompt/{quote(prompt)}",
                     params={"width": 1024, "height": 1024, "nologo": "true", "seed": seed}, timeout=120)
    if r.ok and r.headers.get("content-type", "").startswith("image"):
        Path(path).write_bytes(r.content)
        return True
    return False


def fetch_scene(prompt, path, seed):
    """Returns a PIL image or None. Tries Gemini image model, then Pollinations (free, no key)."""
    order = {"auto": ["gemini", "pollinations"], "gemini": ["gemini"],
             "pollinations": ["pollinations"], "procedural": []}.get(IMAGE_PROVIDER, [])
    for prov in order:
        for _ in range(2):
            try:
                ok = gen_image_gemini(prompt, path) if prov == "gemini" else gen_image_pollinations(prompt, path, seed)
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
    """Warm storyteller delivery. Returns (rate, pitch, pause_after_seconds).
    Pauses are short so the narration flows like the reference reel."""
    if i == 0:
        return "-4%", "+2Hz", 0.35       # curious hook
    if i == n - 1:
        return "-8%", "+3Hz", 0.5        # friendly closing question
    if i == n - 2:
        return "-14%", "-3Hz", 0.45      # slow, serious lesson
    r, p = [("-9%", "+0Hz"), ("-11%", "-2Hz"), ("-7%", "+1Hz"), ("-12%", "-1Hz")][i % 4]
    return r, p, 0.25


def style_hint(i, n):
    if i == 0:
        return "curious and energetic, pulling the listener in"
    if i == n - 1:
        return "warm and friendly, asking the listener a question"
    if i == n - 2:
        return "slow, calm and serious, like a wise elder stating the lesson"
    return "like a warm village storyteller, calm and expressive"


def tts_gemini(text, path, i, n):
    """Gemini text-to-speech (uses the same GEMINI_API_KEY). Writes a .wav file.
    Only the Hindi sentence is sent (no English instructions), because the TTS model reads
    out anything it is given. Audio that is far too long for the sentence (extra words
    spoken) is thrown away and generated again."""
    key = os.environ["GEMINI_API_KEY"]
    model = gemini_model("tts")
    body = {"contents": [{"parts": [{"text": text}]}],
            "generationConfig": {"responseModalities": ["AUDIO"],
                                 "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": GEMINI_VOICE}}}}}
    for attempt in range(5):
        r = requests.post(f"{GEMINI_BASE}/models/{model}:generateContent",
                          headers={"x-goog-api-key": key}, json=body, timeout=120)
        if r.status_code == 429:                       # free-tier rate limit: wait and retry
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
        if secs > len(text) * 0.17 + 3 and attempt < 4:  # too long = extra (English) speech
            print(f"  line {i + 1}: audio too long ({secs:.1f}s), retrying")
            continue
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(pcm)
        return
    raise RuntimeError("Gemini TTS failed")


def tts_gtts(text, path):
    from gtts import gTTS                              # last resort: Google Translate voice
    gTTS(text, lang="hi", tld="co.in").save(path)


def synth(prov, text, path, i, n):
    if prov == "edge":
        rate, pitch, _ = prosody(i, n)
        asyncio.run(tts(text, path, rate, pitch))
    elif prov == "gemini":
        tts_gemini(text, path, i, n)
    else:
        tts_gtts(text, path)


def make_voice(lines, tmp):
    """One voice for the whole reel. Tries edge-tts first (free). If Microsoft refuses
    (it often blocks GitHub servers) it switches to Gemini TTS, then gTTS, and re-records
    every line with that same provider so the voice never changes mid-story."""
    provs = [TTS_PROVIDER] if TTS_PROVIDER != "auto" else \
        ["edge"] + (["gemini"] if os.getenv("GEMINI_API_KEY") else []) + ["gtts"]
    n = len(lines)
    for prov in provs:
        try:
            clips, starts, durs, t = [], [], [], 0.0
            for i, line in enumerate(lines):
                path = f"{tmp}/v{i}_{prov}.{'wav' if prov == 'gemini' else 'mp3'}"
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
            print("voice provider:", prov)
            return clips, starts, durs
        except Exception as e:
            print(f"-> giving up on {prov} voice, trying next ({str(e)[:80]})")
    raise RuntimeError("All voice providers failed")


def make_music(path, dur, sr=22050):
    """Original ambient drone + soft bells, synthesized (no copyright)."""
    t = np.arange(int(dur * sr)) / sr
    sig = np.zeros_like(t)
    for f, a in [(130.81, 1.0), (196.0, 0.7), (261.63, 0.5)]:
        for h, ha in [(1, 1), (2, 0.5), (3, 0.35), (4, 0.2), (5, 0.12)]:
            lfo = 0.75 + 0.25 * np.sin(2 * np.pi * (0.11 + 0.03 * h) * t + h)
            sig += a * ha * lfo * np.sin(2 * np.pi * f * h * t)
    rng = np.random.default_rng(3)
    for st in np.arange(1.5, dur - 1, 5.5):
        f = rng.choice([523.25, 587.33, 659.25, 783.99])
        i = int(st * sr)
        n = min(len(t) - i, int(4 * sr))
        tt = np.arange(n) / sr
        sig[i:i + n] += 2.2 * np.exp(-tt * 1.3) * (np.sin(2 * np.pi * f * tt) + 0.4 * np.sin(2 * np.pi * f * 2.01 * tt))
    sig /= np.max(np.abs(sig))
    sig *= np.minimum(1, t / 2) * np.minimum(1, (dur - t) / 2)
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

    title = re.sub(r"[।|]+", "", item.get("title", "गरुड़ पुराण कथा")).strip()
    t_hl = item.get("title_highlight") or title.split()[-1]
    title_img = text_sprite(title, [t_hl], 74, 2, line_gap=1.35, maxw=W - 140)
    cap_imgs = [text_sprite(l, hls[i], 62, 3) for i, l in enumerate(lines)]

    scenes = prepare_scenes(item, tmp)
    voice, starts, durs = make_voice(lines, tmp)
    OUTRO, XF = 1.8, 0.4
    speech_end = starts[-1] + durs[-1]
    total = speech_end + OUTRO

    # fixed overlays
    vig = Image.radial_gradient("L").resize((SC, SC)).point(lambda v: int(max(0, v - 120) * 1.5))  # dark corners
    warm = Image.radial_gradient("L").resize((SC, SC)).point(lambda v: int(max(0, 255 - v * 1.2) * 0.16))
    dots = {r: soft_dot(r) for r in (3, 4, 6)}
    rng = random.Random(5)
    parts = [(rng.uniform(0, SC), rng.uniform(0, SC), rng.uniform(35, 90), rng.choice([3, 4, 6]),
              rng.uniform(0, 6.28)) for _ in range(34)]
    mark = handle_sprite()
    ic_big, big_f = instagram_icon(200), latin_font(46)
    base = Image.new("RGB", (W, H), (0, 0, 0))

    def scene_frame(i, tl):
        prog = min(1.0, max(0.0, tl / (durs[i] + XF)))
        z = 1 + 0.10 * (prog if i % 2 == 0 else 1 - prog)
        cs = SC / z
        dx = (-30 + 60 * prog) * (1 if i % 3 else -1)
        l = min(max((BIG - cs) / 2 + dx, 0), BIG - cs)
        t = (BIG - cs) / 2 + 10 * math.sin(prog * 3 + i)
        return scenes[i].resize((SC, SC), Image.BILINEAR, box=(l, t, l + cs, t + cs))

    def frame(T):
        T = min(T, total - 1e-3)
        i = min(max(bisect.bisect_right(starts, T) - 1, 0), n - 1)
        x = T - starts[i]
        img = scene_frame(i, x)
        if i > 0 and x < XF:
            img = Image.blend(scene_frame(i - 1, durs[i - 1] + x), img, x / XF)
        img.paste((255, 205, 120), (0, 0), warm)
        img.paste((0, 0, 0), (0, 0), vig)
        for px, py, sp, r, ph in parts:                                   # glowing floating specks
            xx = px + 28 * math.sin(T * 0.7 + ph)
            yy = (py - sp * T) % (SC + 60) - 30
            b = 0.55 + 0.45 * math.sin(T * 2.2 + ph)
            col = (int(255 * b), int(222 * b), int(150 * b))
            m = dots[r]
            img.paste(col, (int(xx - m.width / 2), int(yy - m.height / 2)), m)
        mx = SC - mark.width - 36 if i % 2 == 0 else 36                    # watermark hops corners
        my = 30 if i % 2 == 0 else SC - mark.height - 30
        img.paste(mark, (mx, my), mark)

        o = max(0.0, (T - speech_end) / OUTRO)                            # end card
        if o > 0:
            img = Image.blend(img, Image.new("RGB", (SC, SC), (10, 8, 8)), min(0.9, o * 0.9))
            e = min(1, o * 1.5)
            ic = ic_big.copy()
            ic.putalpha(ic.getchannel("A").point(lambda v: int(v * e)))
            img.paste(ic, ((SC - 200) // 2, SC // 2 - 150), ic)
            d = ImageDraw.Draw(img)
            tx = f"@{HANDLE}"
            d.text(((SC - d.textlength(tx, font=big_f)) / 2, SC // 2 + 90), tx, font=big_f,
                   fill=(int(255 * e), int(255 * e), int(255 * e)))

        canvas = base.copy()
        canvas.paste(img, (0, TOP_H))
        canvas.paste(title_img, (0, TITLE_CY - title_img.height // 2), title_img)
        if o < 0.6:                                                       # caption fades in per line
            c = cap_imgs[i]
            e = 1 - (1 - min(1.0, x / 0.35)) ** 3
            e *= 1 - o / 0.6
            if e < 1:
                c = c.copy()
                c.putalpha(c.getchannel("A").point(lambda v: int(v * e)))
            canvas.paste(c, (0, CAPTION_CY - c.height // 2 + int(24 * (1 - e))), c)
        return np.array(canvas)

    video = VideoClip(frame, duration=total)

    songs = list(Path("music").glob("*.mp3"))
    music_path = str(random.choice(songs)) if songs else f"{tmp}/music.wav"
    if not songs:
        make_music(music_path, total + 1)
    m = AudioFileClip(music_path).volumex(0.11)
    m = m.subclip(0, min(m.duration, total)).audio_fadeout(1.5)
    audio = CompositeAudioClip(voice + [m]).set_duration(total)
    video.set_audio(audio).write_videofile(out, fps=FPS, codec="libx264", audio_codec="aac",
                                           audio_fps=44100, audio_bitrate="128k", preset="medium",
                                           ffmpeg_params=["-pix_fmt", "yuv420p", "-crf", "24",
                                                          "-maxrate", "4M", "-bufsize", "8M",
                                                          "-movflags", "+faststart"], logger=None)
    print(f"reel length: {total:.0f}s, size: {os.path.getsize(out) / 1e6:.1f} MB")


# ----------------------------------------------------------- Instagram posting
def post_instagram(path, caption):
    """Upload the video file straight to Instagram (no hosting needed)."""
    ig, token = os.environ["IG_USER_ID"], os.environ["IG_TOKEN"]
    r = requests.post(f"{GRAPH}/{ig}/media", data={
        "media_type": "REELS", "upload_type": "resumable",
        "caption": caption, "access_token": token})
    if not r.ok:
        raise SystemExit(f"Container error: {r.text}")
    cid, uri = r.json()["id"], r.json()["uri"]
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        up = requests.post(uri, headers={
            "Authorization": f"OAuth {token}",
            "offset": "0", "file_size": str(size)}, data=f)
    print("upload:", up.status_code, up.text)
    if not up.ok:
        raise SystemExit("Video upload failed")
    for _ in range(40):
        s = requests.get(f"{GRAPH}/{cid}", params={
            "fields": "status_code", "access_token": token}).json()
        print("status:", s)
        if s.get("status_code") == "FINISHED":
            break
        if s.get("status_code") == "ERROR":
            raise SystemExit(f"Processing failed: {s}")
        time.sleep(15)
    r = requests.post(f"{GRAPH}/{ig}/media_publish",
                      data={"creation_id": cid, "access_token": token})
    if not r.ok:
        raise SystemExit(f"Publish error: {r.text}")
    print("Published:", r.json())


# ---------------------------------------------------------------------------
# Story engine: 365 unique (theme x character) premises, written daily by the
# free Gemini API. No two premises repeat within the year.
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
SETTINGS = ["गाँव", "नगर", "जंगल के किनारे", "नदी के तट", "पर्वत की तलहटी",
            "मंदिर के पास", "राजदरबार", "बाज़ार", "तीर्थ मार्ग", "खेत",
            "आश्रम", "समुद्र किनारा"]
BANNED = ["नरक", "यमदूत", "खून", "यातना", "मांस", "शराब"]
YEAR = 365


def premise(n):
    """Premise number n (0..364): unique theme+character pair."""
    pairs = [(t, c) for t in range(len(THEMES)) for c in range(len(CHARACTERS))]
    random.Random(2026).shuffle(pairs)
    t, c = pairs[n % YEAR]
    return THEMES[t], CHARACTERS[c], SETTINGS[n % len(SETTINGS)]


def generate_story(n, key):
    (theme, moral), who, where = premise(n)
    model = gemini_model("text")
    prompt = f"""Write a short original Hindi moral story for an Instagram reel (35-45 seconds when spoken),
told like a warm village storyteller (katha). It will be shown as a cartoon video, one scene per line.
Theme: {theme}. Moral: {moral}.
Main character: {who}. Setting: {where}.
Rules:
- Natural spoken Hindi in Devanagari only. No English words in the story lines.
- 8 or 9 lines. Each line is ONE short sentence (under 80 characters).
- Line 1 is a curiosity hook or a direct question to the viewer. Then a simple story: character, problem, turning point, result.
- The last 2 lines: the lesson, mentioning "गरुड़ पुराण की सीख", then a short question for viewers to answer in comments.
- Give the characters simple Indian names. Gentle and positive. NO hell, punishment, violence, death scenes, or graphic content.
- Do not claim to quote the Garuda Purana. It is an original story inspired by its teachings.
- "title": a catchy Hindi title of 2-4 words about the lesson. "title_highlight": the 1 word of the title to show in gold.
- "highlights": for EVERY line, a list of 1-3 important words copied exactly from that line (they are shown in gold).
- "character": ONE English sentence describing how the main characters look (age, clothes colours, hair) so every picture matches.
- "scenes": for EVERY line, ONE English sentence describing the picture for that line (who, where, what they do, mood).
  Show the characters from a distance in a village/temple/forest setting. No text in the picture.
- Also write an Instagram caption in Hindi (2-3 short lines) and 7 hashtags mixing Hindi and English, including #गरुड़पुराण and #garudapuran.
Return ONLY JSON: {{"title": "...", "title_highlight": "...", "character": "...", "line_list": ["..."], "highlights": [["..."]], "scenes": ["..."], "caption": "..."}}"""
    url = f"{GEMINI_BASE}/models/{model}:generateContent"
    last = None
    for _ in range(3):
        try:
            # key goes in a header (not the URL) so it never shows up in error messages/logs
            r = requests.post(url, headers={"x-goog-api-key": key}, timeout=90, json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 1.0, "responseMimeType": "application/json"}})
            r.raise_for_status()
            text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            data = json.loads(text.strip().strip("`").replace("json\n", "", 1))
            lines = [str(x).strip() for x in data["line_list"]]
            ok = (6 <= len(lines) <= 10 and all(0 < len(x) <= 120 for x in lines)
                  and all(any("\u0900" <= ch <= "\u097f" for ch in x) for x in lines)
                  and not any(b in " ".join(lines) for b in BANNED))
            if not ok:
                raise ValueError("story failed checks")
            hl = data.get("highlights")
            scenes = data.get("scenes")
            return {"title": str(data.get("title") or "गरुड़ पुराण कथा").strip(),
                    "title_highlight": str(data.get("title_highlight") or "").strip(),
                    "character": str(data.get("character") or "").strip(),
                    "line_list": lines,
                    "highlights": hl if isinstance(hl, list) and len(hl) == len(lines) else None,
                    "scenes": [str(s) for s in scenes] if isinstance(scenes, list) and len(scenes) == len(lines) else None,
                    "caption": str(data["caption"]).strip(),
                    "meta": f"{theme} | {who} | {where}"}
        except Exception as e:  # retry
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
    post_instagram(out, item["caption"])
    state["next"] = n + 1
    state.setdefault("log", []).append({"n": n, "meta": item.get("meta", "backup"),
                                         "first_line": item["line_list"][0]})
    json.dump(state, open("posted.json", "w", encoding="utf-8"), ensure_ascii=False)


if __name__ == "__main__":
    main()
