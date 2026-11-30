"""AI B-roll: once a week, ~10 short vertical clips made with the open Wan 2.1 model (Apache-2.0) on a free Kaggle
GPU, from the week's trend visuals. Stock Shorts use a matching AI clip before falling back to Pexels.
Videos with AI footage are labelled as altered/synthetic on YouTube (its rule for realistic AI content)."""
import json
import re
import shutil
import tempfile
import time
from pathlib import Path

from . import bot, songs
from . import db as dbm
from .config import workdir

KERNEL = "yt-autopilot-aiclips"
STOP = {"a", "an", "the", "of", "in", "on", "at", "with", "and", "for", "to", "shot", "video", "footage"}

GEN = r'''
# Runs on Kaggle (free GPU). Diffusers Wan 2.1 text-to-video, 1.3B (fits a 16 GB T4 with CPU offload).
import json, os, subprocess
subprocess.run("pip install -q -U diffusers transformers accelerate ftfy imageio imageio-ffmpeg", shell=True, check=True)
import torch
from diffusers import AutoencoderKLWan, WanPipeline
from diffusers.utils import export_to_video
PROMPTS = json.loads(%(prompts)r)
model = "Wan-AI/Wan2.1-T2V-1.3B-Diffusers"
vae = AutoencoderKLWan.from_pretrained(model, subfolder="vae", torch_dtype=torch.float32)
pipe = WanPipeline.from_pretrained(model, vae=vae, torch_dtype=torch.float16)  # T4/P100: no fast bfloat16
pipe.enable_model_cpu_offload()
neg = "text, watermark, logo, subtitles, blurry, low quality, distorted, deformed hands, real celebrity"
out = "/kaggle/working/aiclips"; os.makedirs(out, exist_ok=True); made = []
for i, p in enumerate(PROMPTS):
    try:
        frames = pipe(prompt=p + ", cinematic, vertical framing, high detail", negative_prompt=neg,
                      height=832, width=480, num_frames=81, guidance_scale=5.0).frames[0]
        name = f"clip_{i:02d}.mp4"
        export_to_video(frames, f"{out}/{name}", fps=16)
        made.append({"file": name, "prompt": p})
    except Exception as e:
        print("failed", p, e)
json.dump(made, open(f"{out}/aiclips.json", "w"))
'''


def words(text):
    return {w for w in re.findall(r"[a-z]+", text.lower()) if w not in STOP and len(w) > 2}


def match(query, library):
    """Best unused AI clip for a stock beat (most shared words), or None."""
    q = words(query)
    best = max((c for c in library if not c["used"] and Path(c["file"]).exists()), key=lambda c: len(q & words(c["prompt"])), default=None)
    return best if best and q & words(best["prompt"]) else None


def prompts(con, ch, n=10):
    """The week's trend visuals (Gemini's stock queries) as generation prompts."""
    topics = (dbm.get(con, f"trend_topics:{ch['name']}") or {}).get("topics", [])
    out = [q for t in topics for q in t.get("stock_queries", [])]
    return list(dict.fromkeys(out))[:n]


def start(con, ch):
    import os

    todo = prompts(con, ch)
    if not todo:
        return False
    d = Path(tempfile.mkdtemp())
    (d / "gen.py").write_text(GEN % {"prompts": json.dumps(todo)})
    (d / "kernel-metadata.json").write_text(json.dumps({
        "id": f"{os.environ['KAGGLE_USERNAME']}/{KERNEL}", "title": KERNEL, "code_file": "gen.py", "language": "python",
        "kernel_type": "script", "is_private": True, "enable_gpu": True, "enable_internet": True}))
    songs._kaggle("kernels", "push", "-p", str(d))
    dbm.put(con, f"aiclips_run:{ch['name']}", {"started": time.time()})
    return True


def collect(con, ch):
    import os

    run = dbm.get(con, f"aiclips_run:{ch['name']}")
    if not run:
        return 0
    ref = f"{os.environ['KAGGLE_USERNAME']}/{KERNEL}"
    status = songs._kaggle("kernels", "status", ref).lower()
    if "error" in status or "cancel" in status or time.time() - run["started"] > 14 * 3600:
        dbm.put(con, f"aiclips_run:{ch['name']}", None)
        bot.notify(f"AI clip run on Kaggle didn't finish ({status.strip()[:200]}). Pexels footage is used instead.")
        return 0
    if "complete" not in status:
        return 0
    d = Path(tempfile.mkdtemp())
    songs._kaggle("kernels", "output", ref, "-p", str(d))
    made = json.loads(next(d.rglob("aiclips.json")).read_text())
    dest, stamp = workdir(ch, "aiclips"), time.strftime("%Y%m%d")
    library = dbm.get(con, f"ai_clips:{ch['name']}", [])
    for c in made:
        src = next(d.rglob(c["file"]), None)
        if src:
            path = dest / f"ai_{stamp}_{c['file']}"
            shutil.move(str(src), path)
            library.append({"file": str(path), "prompt": c["prompt"], "used": False})
    dbm.put(con, f"ai_clips:{ch['name']}", library[-200:])
    dbm.put(con, f"aiclips_run:{ch['name']}", None)
    dbm.put(con, f"aiclips_last:{ch['name']}", time.time())
    bot.notify(f"{len(made)} new AI clips ready for {ch['title']}.")
    return len(made)


def refresh(ch, con):
    """Daily check; a new weekly batch once the last one is 7 days old. Needs the Kaggle key (optional feature)."""
    if not songs.kaggle_ready() or not ch.get("ai_clips", True):
        return
    collect(con, ch)
    if not dbm.get(con, f"aiclips_run:{ch['name']}") and time.time() - dbm.get(con, f"aiclips_last:{ch['name']}", 0) > 7 * 86400:
        try:
            start(con, ch)
        except RuntimeError as e:  # e.g. Kaggle busy with the song run: try again tomorrow
            print(f"AI clips not started: {e}")
