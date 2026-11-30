"""Songs without manual work: CC BY tracks from ccMixter (immediately) and AI songs in the week's trending
styles made on a free Kaggle GPU (ACE-Step 1.5). Chart songs are never used: their labels claim the money."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests

from . import bot
from . import db as dbm
from .config import MUSIC

LIB = MUSIC / "library.json"
MOOD_TAGS = {"hype": ["hip_hop", "electronic", "dubstep"], "funny": ["funky", "quirky", "ukulele"],
             "chill": ["chill", "ambient", "downtempo"], "tense": ["dark", "cinematic", "experimental"],
             "epic": ["orchestral", "cinematic", "rock"]}
MAX_TRACKS = 150  # oldest downloaded/AI tracks go first; tracks you add yourself are never removed
KERNEL = "yt-autopilot-songs"


def library():
    return json.loads(LIB.read_text()) if LIB.exists() else []


def save(lib):
    MUSIC.mkdir(parents=True, exist_ok=True)
    LIB.write_text(json.dumps(lib, indent=1, ensure_ascii=False))


def commercial_ok(license_url):
    """CC BY or CC0 only: NC forbids monetised use, ND forbids remixing, SA would bind our whole video."""
    u = (license_url or "").lower()
    return ("/licenses/by/" in u or "/publicdomain/zero/" in u) and "-nc" not in u and "-nd" not in u


def _download(url, path, referer=None):
    # ccMixter has hotlink protection: files download only with the track page as Referer.
    path.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(url, stream=True, timeout=60, headers={"Referer": referer} if referer else {}) as r:
        r.raise_for_status()
        tmp = Path(str(path) + ".part")
        with open(tmp, "wb") as f:
            shutil.copyfileobj(r.raw, f)
        tmp.rename(path)


def ccmixter_fill(per_mood=6):
    lib = library()
    have = {t.get("source_url") for t in lib}
    added = 0
    for mood, tags in MOOD_TAGS.items():
        count = sum(1 for t in lib if t.get("mood") == mood)
        for tag in tags:
            if count >= per_mood:
                break
            r = requests.get("https://ccmixter.org/api/query", timeout=30,
                             params={"f": "json", "lic": "by", "tags": f"instrumental,{tag}", "sort": "rank", "limit": 15})
            for t in r.json():
                if count >= per_mood:
                    break
                if not commercial_ok(t.get("license_url")) or t.get("file_page_url") in have:
                    continue
                f = next((x for x in t.get("files", []) if x.get("file_format_info", {}).get("default-ext") == "mp3"
                          and x.get("download_url") and x.get("file_rawsize", 0) < 25_000_000), None)
                if not f:
                    continue
                name = f"cc_{t['upload_id']}.mp3"
                _download(f["download_url"], MUSIC / name, referer=t["file_page_url"])
                artist = t.get("user_real_name") or t.get("user_name")
                lib.append({"file": name, "mood": mood, "origin": "ccmixter", "added": time.time(),
                            "source_url": t["file_page_url"],
                            "credit": f'Music: "{t["upload_name"]}" by {artist} - {t["file_page_url"]} (CC BY)'})
                have.add(t["file_page_url"])
                count += 1
                added += 1
    save(prune(lib))
    return added


def prune(lib, keep=MAX_TRACKS):
    auto = sorted((t for t in lib if t.get("origin")), key=lambda t: t.get("added", 0))
    drop = {id(t) for t in auto[: max(len(lib) - keep, 0)]}
    for t in lib:
        if id(t) in drop:
            (MUSIC / t["file"]).unlink(missing_ok=True)
    return [t for t in lib if id(t) not in drop]


# ---------- AI songs on Kaggle (weekly) ----------

GEN = r'''
# Runs on Kaggle (free GPU). Written by yt-autopilot; API from ACE-Step-1.5 docs/en/INFERENCE.md.
import json, os, random, subprocess, sys
STYLES = json.loads(%(styles)r)
subprocess.run("git clone --depth 1 https://github.com/ACE-Step/ACE-Step-1.5 /kaggle/temp/ace && "
               "pip install -q -e /kaggle/temp/ace", shell=True, check=True)
os.chdir("/kaggle/temp/ace"); sys.path.insert(0, "/kaggle/temp/ace")
from acestep.handler import AceStepHandler
from acestep.llm_inference import LLMHandler
from acestep.inference import GenerationParams, GenerationConfig, generate_music
dit, llm = AceStepHandler(), LLMHandler()
dit.initialize_service(project_root="/kaggle/temp/ace", config_path="acestep-v15-turbo", device="cuda")
llm.initialize(checkpoint_dir="/kaggle/temp/ace/checkpoints", lm_model_path="acestep-5Hz-lm-0.6B", backend="vllm", device="cuda")
out = "/kaggle/working/songs"; os.makedirs(out, exist_ok=True); made = []
for i, s in enumerate(STYLES):
    params = GenerationParams(caption=s["style"] + ", instrumental, no vocals", instrumental=True, duration=random.choice([90, 120]))
    r = generate_music(dit, llm, params, GenerationConfig(batch_size=1, audio_format="flac"), save_dir="/kaggle/temp/flac")
    if not r.success:
        print("failed", s, r.error); continue
    name = f"song_{i:02d}.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", r.audios[0]["path"], "-b:a", "192k", f"{out}/{name}"], check=True)
    made.append({"file": name, "mood": s["mood"], "style": s["style"]})
json.dump(made, open(f"{out}/songs.json", "w"))
'''


def _kaggle(*args):
    exe = Path(sys.executable).parent / "kaggle"
    p = subprocess.run([str(exe if exe.exists() else "kaggle"), *args], capture_output=True, text=True, timeout=900)
    if p.returncode:
        raise RuntimeError(f"kaggle {args[0]} {args[1]}: {p.stderr.strip() or p.stdout.strip()}")
    return p.stdout


def kaggle_ready():
    return bool(os.environ.get("KAGGLE_USERNAME") and os.environ.get("KAGGLE_KEY"))


def kaggle_start(con, styles, per_style=6):
    """Push the generator notebook; Kaggle runs it on a free T4 (the free quota is ~30 GPU-hours a week)."""
    jobs = [s for s in styles for _ in range(per_style)][:30]
    d = Path(tempfile.mkdtemp())
    (d / "gen.py").write_text(GEN % {"styles": json.dumps(jobs)})
    (d / "kernel-metadata.json").write_text(json.dumps({
        "id": f"{os.environ['KAGGLE_USERNAME']}/{KERNEL}", "title": KERNEL, "code_file": "gen.py", "language": "python",
        "kernel_type": "script", "is_private": True, "enable_gpu": True, "enable_internet": True}))
    _kaggle("kernels", "push", "-p", str(d))
    dbm.put(con, "kaggle_run", {"started": time.time()})


def kaggle_collect(con):
    run = dbm.get(con, "kaggle_run")
    if not run:
        return 0
    ref = f"{os.environ['KAGGLE_USERNAME']}/{KERNEL}"
    status = _kaggle("kernels", "status", ref).lower()
    if "error" in status or "cancel" in status or time.time() - run["started"] > 14 * 3600:
        dbm.put(con, "kaggle_run", None)
        bot.notify(f"AI song run on Kaggle didn't finish ({status.strip()[:200]}). ccMixter songs keep things going.")
        return 0
    if "complete" not in status:
        return 0
    d = Path(tempfile.mkdtemp())
    _kaggle("kernels", "output", ref, "-p", str(d))
    made = json.loads(next(d.rglob("songs.json")).read_text())
    lib, stamp = library(), time.strftime("%Y%m%d")
    for t in made:
        src = next(d.rglob(t["file"]), None)
        if src:
            name = f"ai_{stamp}_{t['file']}"
            shutil.move(str(src), MUSIC / name)
            lib.append({"file": name, "mood": t["mood"], "origin": "ai", "added": time.time(), "credit": "", "style": t["style"]})
    save(prune(lib))
    dbm.put(con, "kaggle_run", None)
    dbm.put(con, "kaggle_last", time.time())
    bot.notify(f"{len(made)} new AI songs added ({', '.join(sorted({t['style'] for t in made}))}).")
    return len(made)


def refresh(ch, con):
    """Daily: top up CC songs; weekly: new AI songs in the trending styles."""
    added = ccmixter_fill()
    if kaggle_ready():
        kaggle_collect(con)
        styles = dbm.get(con, f"music_styles:{ch['name']}") or [{"style": "upbeat electronic", "mood": "hype"}]
        if not dbm.get(con, "kaggle_run") and time.time() - dbm.get(con, "kaggle_last", 0) > 7 * 86400:
            kaggle_start(con, styles)
    return added
