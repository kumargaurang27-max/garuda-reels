"""Garuda Purana Hindi reel generator + Instagram auto-poster."""
import asyncio, glob, json, math, os, random, tempfile, time, wave
from pathlib import Path

import edge_tts, numpy as np, requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
from moviepy.editor import (AudioFileClip, CompositeAudioClip, VideoClip,
                            concatenate_videoclips)

W, H = 1080, 1920
VOICE = os.getenv("VOICE", "hi-IN-MadhurNeural")  # female: hi-IN-SwaraNeural
DRY_RUN = os.getenv("DRY_RUN") == "1"
GRAPH = "https://graph.facebook.com/v21.0"


def find_font():
    if os.getenv("FONT_PATH"):
        return os.environ["FONT_PATH"]
    for pat in ["/usr/share/fonts/**/NotoSansDevanagari-Bold.ttf",
                "/usr/share/fonts/**/NotoSansDevanagari*.ttf",
                "C:/Windows/Fonts/Nirmala*.ttf", "fonts/*.ttf"]:
        hits = glob.glob(pat, recursive=True)
        if hits:
            return hits[0]
    raise SystemExit("Devanagari font not found. Set FONT_PATH.")


def font(size):
    return ImageFont.truetype(find_font(), size, layout_engine=ImageFont.Layout.RAQM)


FPS = 24
GOLD = (255, 214, 120)
PALETTES = [
    ((22, 6, 4), (120, 45, 8), (255, 170, 60)),     # saffron
    ((8, 8, 30), (45, 30, 95), (150, 170, 255)),    # night indigo
    ((30, 4, 10), (125, 25, 30), (255, 150, 90)),   # maroon
]
GROUND = 1700
ZOOM = 1.12  # slow camera push-in over the whole reel


def temple(img):
    d = ImageDraw.Draw(img)
    c = (12, 4, 3)
    d.rectangle((0, GROUND, W, H), fill=c)

    def tower(cx, w, h, tiers):
        y, tw, step = GROUND, w, h // tiers
        for _ in range(tiers):
            d.polygon([(cx - tw // 2, y), (cx + tw // 2, y),
                       (cx + tw // 2 - 14, y - step), (cx - tw // 2 + 14, y - step)], fill=c)
            y -= step
            tw = int(tw * 0.8)
        d.polygon([(cx - tw // 2, y), (cx + tw // 2, y), (cx, y - int(step * 1.3))], fill=c)
        top = y - int(step * 1.3)
        d.ellipse((cx - 9, top - 18, cx + 9, top), fill=c)
        d.line((cx, top - 18, cx, top - 60), fill=c, width=4)
        d.polygon([(cx, top - 60), (cx + 34, top - 48), (cx, top - 36)], fill=c)

    tower(W // 2, 300, 300, 6)
    tower(W // 2 - 330, 190, 190, 5)
    tower(W // 2 + 330, 190, 190, 5)
    tower(W // 2 - 520, 120, 110, 4)
    tower(W // 2 + 520, 120, 110, 4)
    d.rounded_rectangle((W // 2 - 26, GROUND - 90, W // 2 + 26, GROUND), radius=26,
                        fill=(255, 190, 90))


def make_base(pal):
    files = [f for e in ("jpg", "jpeg", "png") for f in Path("backgrounds").glob(f"*.{e}")]
    if files:
        img = ImageOps.fit(Image.open(random.choice(files)).convert("RGB"), (W, H))
        img = Image.blend(img, Image.new("RGB", (W, H)), 0.55)
    else:
        top, bot, glow = (np.array(p) for p in pal)
        y = np.linspace(0, 1, H)[:, None, None]
        img = Image.fromarray(((top + (bot - top) * y) * np.ones((H, W, 3))).astype("uint8"))
        g = Image.new("RGB", (W, H))
        ImageDraw.Draw(g).ellipse((W // 2 - 400, 160, W // 2 + 400, 960), fill=tuple(int(v) for v in glow))
        img = Image.blend(img, g.filter(ImageFilter.GaussianBlur(160)), 0.40)
    temple(img)
    return img


def make_stars(n=70):
    """Twinkling stars: (x, y, radius, speed, phase). Drawn live, so they animate."""
    rng = random.Random(7)
    return [(rng.randint(0, W), rng.randint(0, 900), rng.choice([1, 1, 2, 3]),
             rng.uniform(1.5, 4.0), rng.uniform(0, 6.28)) for _ in range(n)]


def make_mandala(size=700):
    c = size // 2
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))

    def ring(n, r_in, r_out, pw, alpha):
        layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        for k in range(n):
            p = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            ImageDraw.Draw(p).ellipse((c - pw, c - r_out, c + pw, c - r_in),
                                      outline=GOLD + (alpha,), width=4)
            layer = Image.alpha_composite(layer, p.rotate(k * 360 / n, resample=Image.BICUBIC, center=(c, c)))
        return layer

    for n, ri, ro, pw, a in [(24, 225, 345, 26, 140), (16, 150, 270, 36, 190), (12, 80, 180, 34, 230)]:
        out = Image.alpha_composite(out, ring(n, ri, ro, pw, a))
    d = ImageDraw.Draw(out)
    for r, w in [(348, 5), (334, 2), (70, 3)]:
        d.ellipse((c - r, c - r, c + r, c + r), outline=GOLD + (200,), width=w)
    return out


def make_om(size=360):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    f = font(260)
    bb = d.textbbox((0, 0), "ॐ", font=f)
    d.text(((size - (bb[2] - bb[0])) / 2 - bb[0], (size - (bb[3] - bb[1])) / 2 - bb[1]),
           "ॐ", font=f, fill=GOLD + (255,))
    return img


def wrap(draw, text, fnt, maxw):
    lines, cur = [], ""
    for word in text.split():
        t = f"{cur} {word}".strip()
        if draw.textlength(t, font=fnt) <= maxw:
            cur = t
        else:
            lines.append(cur)
            cur = word
    return lines + [cur]


def caption_sprite(text):
    """Returns (render(k), word_weights, y). render(k) draws the first k words, the newest
    one in gold, so the caption is revealed word by word like a karaoke line."""
    f, lh = font(74), 112
    tmp = ImageDraw.Draw(Image.new("RGBA", (W, 10)))
    lines = wrap(tmp, text, f, W - 220)
    bh = len(lines) * lh + 70
    box = Image.new("RGBA", (W, bh), (0, 0, 0, 0))
    ImageDraw.Draw(box).rounded_rectangle((50, 0, W - 50, bh - 1), radius=44,
                                          fill=(0, 0, 0, 130), outline=GOLD + (120,), width=3)
    words = []
    for li, ln in enumerate(lines):
        ws = ln.split()
        x0 = (W - tmp.textlength(ln, font=f)) / 2
        for j, w in enumerate(ws):
            x = x0 + tmp.textlength(" ".join(ws[:j + 1]), font=f) - tmp.textlength(w, font=f)
            words.append((w, x, 35 + li * lh))

    def render(k):
        img = box.copy()
        d = ImageDraw.Draw(img)
        for idx, (w, x, y) in enumerate(words[:k]):
            col = GOLD + (255,) if idx == k - 1 else (255, 246, 228, 255)
            d.text((x, y), w, font=f, fill=col)
        return img

    return render, [max(1, len(w)) for w, _, _ in words], 1150 - bh // 2


def title_sprite(text="।। गरुड़ पुराण ।।"):
    img = Image.new("RGBA", (W, 130), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    f, t = font(64), text
    d.text(((W - d.textlength(t, font=f)) / 2, 20), t, font=f, fill=GOLD + (255,))
    return img


def glow_array(size=360, radius=105, peak=190):
    yy, xx = np.mgrid[0:size, 0:size] - size / 2
    return peak * np.exp(-((xx ** 2 + yy ** 2) / radius ** 2))


def draw_diya(img, cx, cy, t, seed, glow):
    k = 1 + 0.12 * math.sin(t * 9 + seed) + 0.06 * math.sin(t * 17 + seed * 2)
    rgba = np.zeros(glow.shape + (4,), dtype="uint8")
    rgba[..., 0], rgba[..., 1], rgba[..., 2] = 255, 170, 60
    rgba[..., 3] = np.clip(glow * k, 0, 255).astype("uint8")
    s = Image.fromarray(rgba, "RGBA")
    img.paste(s, (cx - s.width // 2, cy - 40 - s.height // 2), s)
    d = ImageDraw.Draw(img)
    d.chord((cx - 62, cy - 14, cx + 62, cy + 46), 0, 180, fill=(170, 80, 22))
    d.ellipse((cx - 16, cy - int(66 * k), cx + 16, cy + 4), fill=(255, 196, 60))
    d.ellipse((cx - 8, cy - int(40 * k), cx + 8, cy + 2), fill=(255, 246, 205))


def make_particles(n=48):
    rng = random.Random(11)
    return [(rng.uniform(0, W), rng.uniform(0, GROUND), rng.uniform(28, 75),
             rng.uniform(2, 5), rng.uniform(0, 6.28)) for _ in range(n)]


async def tts(text, path, rate="-8%", pitch="+0Hz"):
    await edge_tts.Communicate(text, VOICE, rate=rate, pitch=pitch).save(path)


def prosody(i, n):
    """Storyteller delivery: lively hook, varied middle, solemn lesson, warm question.
    Returns (rate, pitch, pause_after_seconds)."""
    if i == 0:
        return "-2%", "+3Hz", 0.8          # curious, energetic hook
    if i == n - 1:
        return "-6%", "+4Hz", 0.5          # friendly closing question
    if i == n - 2:
        return "-16%", "-4Hz", 1.0         # slow, serious lesson
    wave_ = [("-9%", "+0Hz"), ("-12%", "-2Hz"), ("-7%", "+2Hz"), ("-13%", "-1Hz")]
    r, p = wave_[i % 4]
    return r, p, 0.6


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


def build_video(lines, out, title_text="।। गरुड़ पुराण ।।"):
    tmp = tempfile.mkdtemp()
    pal = random.choice(PALETTES)
    base, mandala, om = make_base(pal), make_mandala(), make_om()
    mandala_in = mandala.resize((430, 430), Image.LANCZOS)      # counter-rotating inner mandala
    big = base.resize((int(W * ZOOM), int(H * ZOOM)), Image.BICUBIC)  # for the slow push-in
    title, glow, parts = title_sprite(title_text), glow_array(), make_particles()
    stars = make_stars()
    voices, starts, pauses, total = [], [], [], 0.0
    for i, line in enumerate(lines):
        mp3 = f"{tmp}/{i}.mp3"
        rate, pitch, pause = prosody(i, len(lines))
        asyncio.run(tts(line, mp3, rate, pitch))
        a = AudioFileClip(mp3)
        voices.append(a)
        starts.append(total)
        pauses.append(pause)
        total += a.duration + pause
    TOTAL = max(total, 1.0)

    def make_clip(i, line, a, s0, pause):
        render, weights, cap_y = caption_sprite(line)
        span, wsum = max(0.3, a.duration * 0.9), sum(weights)
        word_t, acc = [], 0
        for w in weights:                      # when each word appears (proportional to length)
            word_t.append(span * acc / wsum)
            acc += w
        last = {"k": -1, "img": None}

        def frame(t):
            T = t + s0
            # 1) camera: slow push-in with a gentle sideways drift
            s = 1 + (ZOOM - 1) * (T / TOTAL)
            cw, ch = big.width / s, big.height / s
            left = (big.width - cw) / 2 + 14 * math.sin(T * 0.35)
            left = min(max(left, 0), big.width - cw)
            top = (big.height - ch) / 2
            img = big.crop((int(left), int(top), int(left + cw), int(top + ch))).resize(
                (W, H), Image.BILINEAR)
            d = ImageDraw.Draw(img)
            # 2) twinkling stars
            for x, y, r, sp, ph in stars:
                b = int(150 + 100 * math.sin(T * sp + ph))
                d.ellipse((x - r, y - r, x + r, y + r), fill=(b, b - 10, max(0, b - 50)))
            # 3) mandalas: outer clockwise, inner counter-clockwise
            rot = mandala.rotate(-T * 5, resample=Image.BICUBIC)
            img.paste(rot, (W // 2 - rot.width // 2, 560 - rot.height // 2), rot)
            rot2 = mandala_in.rotate(T * 9, resample=Image.BICUBIC)
            img.paste(rot2, (W // 2 - rot2.width // 2, 560 - rot2.height // 2), rot2)
            # 4) breathing Om
            k_om = 1 + 0.05 * math.sin(T * 1.6)
            om_s = om.resize((int(om.width * k_om), int(om.height * k_om)), Image.BICUBIC)
            img.paste(om_s, (W // 2 - om_s.width // 2, 560 - om_s.height // 2), om_s)
            # 5) rising embers
            d = ImageDraw.Draw(img)
            for x, y0, sp, r, ph in parts:
                x2, y2 = x + 25 * math.sin(T * 0.8 + ph), (y0 - sp * T) % GROUND
                d.ellipse((x2 - r, y2 - r, x2 + r, y2 + r), fill=(255, 225, 150))
            draw_diya(img, 190, 1800, T, 0, glow)
            draw_diya(img, 890, 1800, T, 3, glow)
            # 6) title + progress bar
            img.paste(title, (0, 90), title)
            d.rectangle((60, 52, W - 60, 57), fill=(70, 45, 25))
            d.rectangle((60, 52, 60 + int((W - 120) * min(1, T / TOTAL)), 57), fill=GOLD)
            # 7) caption: slides up + fades in, words appear one by one
            k = sum(1 for wt in word_t if t >= wt)
            if k:
                if last["k"] != k:
                    last["k"], last["img"] = k, render(k)
                c = last["img"]
                e = min(1.0, t / 0.4)
                e = 1 - (1 - e) ** 3
                if e < 1:
                    c = c.copy()
                    c.putalpha(c.getchannel("A").point(lambda v: int(v * e)))
                img.paste(c, (0, cap_y + int(50 * (1 - e))), c)
            return np.array(img)

        return VideoClip(frame, duration=a.duration + pause).set_audio(a)

    video = concatenate_videoclips(
        [make_clip(i, ln, a, s, p) for i, (ln, a, s, p) in enumerate(zip(lines, voices, starts, pauses))],
        method="compose")
    music_path = f"{tmp}/music.wav"
    songs = list(Path("music").glob("*.mp3"))
    if songs:
        music_path = str(random.choice(songs))
    else:
        make_music(music_path, video.duration + 1)
    m = AudioFileClip(music_path).volumex(0.14)
    m = m.subclip(0, min(m.duration, video.duration))
    video = video.set_audio(CompositeAudioClip([video.audio, m]))
    video.write_videofile(out, fps=FPS, codec="libx264", audio_codec="aac",
                          ffmpeg_params=["-pix_fmt", "yuv420p"], logger=None)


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
    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    prompt = f"""Write a short original Hindi moral story for an Instagram reel (45-60 seconds when spoken).
Theme: {theme}. Moral: {moral}.
Main character: {who}. Setting: {where}.
Rules:
- Natural spoken Hindi in Devanagari only. No English words.
- 7 or 8 lines. Each line is ONE short sentence (under 90 characters).
- Line 1 is a curiosity hook. Then a simple story: character, problem, turning point, result.
- The last 2 lines: the lesson, mentioning "गरुड़ पुराण की सीख", then a short question for viewers to answer in comments.
- Give the characters simple Indian names. Gentle and positive. NO hell, punishment, violence, death scenes, or graphic content.
- Do not claim to quote the Garuda Purana. It is an original story inspired by its teachings.
- Also write an Instagram caption in Hindi (2-3 short lines) and 7 hashtags mixing Hindi and English, including #गरुड़पुराण and #garudapuran.
Return ONLY JSON: {{"line_list": ["..."], "caption": "..."}}"""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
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
            ok = (6 <= len(lines) <= 10 and all(0 < len(x) <= 130 for x in lines)
                  and all(any("\u0900" <= ch <= "\u097f" for ch in x) for x in lines)
                  and not any(b in " ".join(lines) for b in BANNED))
            if not ok:
                raise ValueError("story failed checks")
            return {"title": "।। गरुड़ पुराण कथा ।।", "line_list": lines,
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
    build_video(item["line_list"], out, item.get("title", "।। गरुड़ पुराण कथा ।।"))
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
