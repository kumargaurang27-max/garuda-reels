"""Garuda Purana Hindi reel generator + Instagram auto-poster."""
import asyncio, glob, json, os, random, tempfile, time
from pathlib import Path

import boto3, edge_tts, numpy as np, requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
from moviepy.editor import (AudioFileClip, CompositeAudioClip, ImageClip,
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


def make_background():
    files = [f for e in ("jpg", "jpeg", "png") for f in Path("backgrounds").glob(f"*.{e}")]
    if files:
        img = ImageOps.fit(Image.open(random.choice(files)).convert("RGB"), (W, H))
        return Image.blend(img, Image.new("RGB", (W, H)), 0.5)
    y = np.linspace(0, 1, H)[:, None, None]
    top, bot = np.array([40, 12, 8]), np.array([190, 80, 10])
    arr = (top + (bot - top) * y) * np.ones((H, W, 3))
    img = Image.fromarray(arr.astype("uint8"))
    glow = Image.new("RGB", (W, H))
    ImageDraw.Draw(glow).ellipse((W // 2 - 300, 250, W // 2 + 300, 850), fill=(255, 190, 80))
    glow = glow.filter(ImageFilter.GaussianBlur(160))
    return Image.blend(img, glow, 0.35)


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


def frame(bg, text):
    img = bg.copy().convert("RGBA")
    over = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    f = font(76)
    lines = wrap(d, text, f, W - 180)
    lh = 120
    top = H // 2 - len(lines) * lh // 2 + 150
    d.rounded_rectangle((60, top - 50, W - 60, top + len(lines) * lh + 30),
                        radius=40, fill=(0, 0, 0, 120))
    for i, ln in enumerate(lines):
        w = d.textlength(ln, font=f)
        d.text(((W - w) / 2, top + i * lh), ln, font=f, fill=(255, 245, 225, 255))
    t = font(60)
    tt = "।। गरुड़ पुराण ।।"
    d.text(((W - d.textlength(tt, font=t)) / 2, 140), tt, font=t, fill=(255, 215, 120, 255))
    return np.array(Image.alpha_composite(img, over).convert("RGB"))


async def tts(text, path):
    await edge_tts.Communicate(text, VOICE, rate="-8%").save(path)


def build_video(lines, out):
    tmp = tempfile.mkdtemp()
    bg = make_background()
    clips = []
    for i, line in enumerate(lines):
        mp3 = f"{tmp}/{i}.mp3"
        asyncio.run(tts(line, mp3))
        a = AudioFileClip(mp3)
        clip = ImageClip(frame(bg, line)).set_duration(a.duration + 0.5).set_audio(a)
        clips.append(clip)
    video = concatenate_videoclips(clips, method="compose")
    songs = list(Path("music").glob("*.mp3"))
    if songs:
        m = AudioFileClip(str(random.choice(songs))).volumex(0.10)
        m = m.subclip(0, min(m.duration, video.duration))
        video = video.set_audio(CompositeAudioClip([video.audio, m]))
    video.write_videofile(out, fps=24, codec="libx264", audio_codec="aac",
                          ffmpeg_params=["-pix_fmt", "yuv420p"], logger=None)


def upload(path):
    s3 = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"],
                      aws_access_key_id=os.environ["R2_KEY"],
                      aws_secret_access_key=os.environ["R2_SECRET"])
    key = f"reels/{int(time.time())}.mp4"
    s3.upload_file(path, os.environ["R2_BUCKET"], key,
                   ExtraArgs={"ContentType": "video/mp4"})
    return f"{os.environ['R2_PUBLIC_URL'].rstrip('/')}/{key}"


def post_instagram(video_url, caption):
    ig, token = os.environ["IG_USER_ID"], os.environ["IG_TOKEN"]
    r = requests.post(f"{GRAPH}/{ig}/media", data={
        "media_type": "REELS", "video_url": video_url,
        "caption": caption, "access_token": token})
    if not r.ok:
        raise SystemExit(f"Container error: {r.text}")
    cid = r.json()["id"]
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


def main():
    scripts = json.load(open("scripts.json", encoding="utf-8"))
    state = json.load(open("posted.json"))
    item = scripts[state["next"] % len(scripts)]
    out = "reel.mp4"
    build_video(item["line_list"], out)
    print("Video ready:", out)
    if DRY_RUN:
        print("DRY_RUN=1, skipping upload and posting.")
        return
    post_instagram(upload(out), item["caption"])
    state["next"] += 1
    json.dump(state, open("posted.json", "w"))


if __name__ == "__main__":
    main()
