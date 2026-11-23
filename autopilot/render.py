"""ffmpeg rendering: Shorts, long compilations, voice-over, song remixes, captions, thumbnails, previews."""
import json
import os
import random
import re
import subprocess
import wave
from pathlib import Path

import numpy as np

from .clipper import keyframe, run
from .config import FFMPEG, MODELS, MUSIC, ROOT

FONTS = os.environ.get("AUTOPILOT_FONTS", "/usr/share/fonts/truetype/noto")
FONT_FILES = {"Noto Sans": "NotoSans-Bold.ttf", "Noto Sans Devanagari": "NotoSansDevanagari-Bold.ttf"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".opus"}
LOUDNORM = "loudnorm=I=-14:TP=-1.5:LRA=11"  # YouTube plays back at about -14 LUFS
STEREO = "aformat=sample_rates=44100:channel_layouts=stereo"
X264 = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart"]

# Speed/pitch changes go through asetrate; 44100 * factor.
PRESETS = {
    "slowed_reverb": "aresample=44100,asetrate=38808,aresample=44100,aecho=0.8:0.85:60|120:0.35|0.25",
    "sped_up": "aresample=44100,asetrate=52920,aresample=44100",
    "bass_boost": "aresample=44100,bass=g=9:f=90",
    "clean": "aresample=44100",
}


def remix(preset, dur):
    chain = PRESETS.get(preset, PRESETS["clean"])
    return f"{chain},atrim=0:{dur:.2f},afade=t=in:d=0.5,afade=t=out:st={max(dur - 1.5, 0):.2f}:d=1.5,{STEREO}"


def reframe(mode, facecam=None):
    """Filter chain turning the source picture into 1080x1920."""
    if mode == "split" and facecam and len(facecam) == 4:
        x, y, w, h = (min(max(float(v), 0.0), 1.0) for v in facecam)
        return (f"split[a][b];[a]crop=iw*{w:.4f}:ih*{h:.4f}:iw*{x:.4f}:ih*{y:.4f},"
                "scale=1080:640:force_original_aspect_ratio=increase,crop=1080:640[top];"
                "[b]scale=1080:1280:force_original_aspect_ratio=increase,crop=1080:1280[bot];[top][bot]vstack")
    if mode == "fit":
        return ("split[a][b];[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=20:2[bg];"
                "[b]scale=1080:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2")
    return "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920"


def songs():
    """Tracks in music/. music/library.json (written by songs.py, or by you) adds mood and credit per track;
    audio files dropped in without an entry are used too."""
    lib_file = MUSIC / "library.json"
    lib = json.loads(lib_file.read_text()) if lib_file.exists() else []
    known = {t["file"] for t in lib}
    lib += [{"file": p.name, "mood": "", "credit": ""} for p in sorted(MUSIC.glob("*"))
            if p.suffix.lower() in AUDIO_EXT and p.name not in known]
    return [dict(t, file=str(MUSIC / t["file"])) for t in lib if (MUSIC / t["file"]).exists()]


def pick_song(mood, presets, seed):
    tracks = songs()
    if not tracks:
        raise RuntimeError(f"No songs in {MUSIC}/ - add tracks you have rights to (see README, 'Music').")
    rng = random.Random(seed)
    matching = [t for t in tracks if t.get("mood") == mood] or tracks
    names, weights = zip(*presets.items())
    return rng.choice(matching), rng.choices(names, weights=weights)[0]


def write_wav(path, samples, rate):
    pcm16 = (np.clip(samples, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm16.tobytes())


_kokoro, _tts_cache = None, {}


def tts(text, voice, lang):
    """Returns (samples, rate) from the free Kokoro voice. Cached: stock Shorts time beats first, then render."""
    global _kokoro
    key = (text, voice, lang)
    if key not in _tts_cache:
        if _kokoro is None:
            from kokoro_onnx import Kokoro

            # int8 model: 88 MB instead of 311 MB, same speed, near-identical speech (spectrogram corr. 0.76)
            model = MODELS / "kokoro-v1.0.int8.onnx"
            _kokoro = Kokoro(str(model if model.exists() else MODELS / "kokoro-v1.0.onnx"), str(MODELS / "voices-v1.0.bin"))
        if len(_tts_cache) > 64:
            _tts_cache.clear()
        _tts_cache[key] = _kokoro.create(text, voice=voice, speed=1.05, lang=lang)
    return _tts_cache[key]


def voice_track(lines, total, ch, path):
    """Place TTS lines [(start_seconds, text)] on one track; returns caption chunks [(start, end, text)]."""
    rate, track, chunks = 24000, None, []
    for start, text in lines:
        if not text.strip():
            continue
        samples, rate = tts(text, ch["voice"], ch["voice_lang"])
        if track is None:
            track = np.zeros(int(total * rate) + rate, np.float32)
        i = int(start * rate)
        samples = samples[: max(len(track) - i, 0)]
        track[i:i + len(samples)] += samples
        chunks += caption_chunks(text, start, len(samples) / rate)
    if track is None:
        return None, []
    write_wav(path, track[: int(total * rate)], rate)
    return path, chunks


def caption_chunks(text, start, dur, words_per=3):
    """Time 3-word chunks by their share of the characters (TTS gives no word timings)."""
    words = text.split()
    groups = [" ".join(words[i:i + words_per]) for i in range(0, len(words), words_per)]
    total = sum(len(g) for g in groups) or 1
    out, t = [], start
    for g in groups:
        d = dur * len(g) / total
        out.append((t, t + d, g))
        t += d
    return out


def _ass_time(t):
    t = max(t, 0)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def ass_file(path, events, font, w, h, upper=True):
    """events: (start, end, text, style) with style cap | hook | chapter | credit."""
    s = 78 if h > w else 58
    margin = int(h * 0.22) if h > w else 70  # keep Shorts captions above YouTube's bottom buttons
    head = (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {w}\nPlayResY: {h}\nWrapStyle: 0\n\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding\n"
        f"Style: cap,{font},{s},&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,6,2,2,60,60,{margin},1\n"
        f"Style: hook,{font},{int(s * 1.2)},&H0000E5FF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,2,8,60,60,{int(h * 0.1)},1\n"
        f"Style: chapter,{font},{s},&H00FFFFFF,&H000000FF,&H00000000,&H96000000,-1,0,0,0,100,100,0,0,3,4,0,7,50,50,50,1\n"
        f"Style: credit,{font},{int(s * 0.4)},&H00FFFFFF,&H000000FF,&H00000000,&H64000000,0,0,0,0,100,100,0,0,1,2,0,1,30,30,24,1\n"
        f"Style: end,{font},{int(s * 1.1)},&H0000E5FF,&H000000FF,&H00000000,&H96000000,-1,0,0,0,100,100,0,0,3,8,0,5,60,60,0,1\n"
        "\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines = []
    for start, end, text, style in events:
        text = text.replace("{", "(").replace("}", ")").replace("\n", " ")
        if upper and style in ("cap", "hook"):
            text = text.upper()
        lines.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},{style},,0,0,0,,{text}")
    Path(path).write_text(head + "\n".join(lines) + "\n", encoding="utf-8")
    return path


def srt_file(path, chunks):
    def ts(t):
        ms = int(round(t * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"

    body = [f"{i}\n{ts(a)} --> {ts(b)}\n{t}\n" for i, (a, b, t) in enumerate(chunks, 1)]
    Path(path).write_text("\n".join(body), encoding="utf-8")
    return path


def _subs(ass):
    return f"subtitles=filename='{ass}':fontsdir='{FONTS}'"


def font_path(ch):
    return str(Path(FONTS) / FONT_FILES.get(ch.get("caption_font", "Noto Sans"), FONT_FILES["Noto Sans"]))


def _video_tail(ch, width, ass):
    """[pre] -> logo watermark (only if assets/<channel>/logo.png exists) -> captions -> [v]"""
    logo = ROOT / "assets" / ch["name"] / "logo.png"
    if logo.exists():
        return (f"movie='{logo}',scale={int(width * 0.12)}:-1,format=rgba,colorchannelmixer=aa=0.85[logo];"
                f"[pre][logo]overlay=W-w-30:30,{_subs(ass)}[v]")
    return f"[pre]{_subs(ass)}[v]"


def _end_card(ch, total):
    text = ch.get("end_card", "")
    return [(max(total - 3.0, 0), total, text, "end")] if text and total > 10 else []


def _mix(bed, voice_idx, dur):
    """Duck the bed under the voice-over, then normalise loudness. Returns filter text ending in [a]."""
    if voice_idx is None:
        return f"{bed};[bed]{LOUDNORM},aresample=48000[a]"
    return (f"{bed};[{voice_idx}:a]{STEREO},apad=whole_dur={dur:.2f},asplit[vo1][vo2];"
            "[bed][vo1]sidechaincompress=threshold=0.03:ratio=10:attack=15:release=350[duck];"
            f"[duck][vo2]amix=inputs=2:duration=first:normalize=0,{LOUDNORM},aresample=48000[a]")


def render_short(src, short, decision, song, preset, ch, out_dir, facecam=None, voice=True, captions=()):
    """One vertical Short. Returns (mp4, srt or None, music credit)."""
    start, dur = short["start"], short["end"] - short["start"]
    font = ch.get("caption_font", "Noto Sans")
    vo_path, chunks = (None, [])
    if voice and short.get("voiceover", "").strip():
        vo_path, chunks = voice_track([(0.4, short["voiceover"])], dur, ch, out_dir / "voice.wav")
    chunks = sorted(chunks + list(captions))
    events = [(0, 2.5, short["hook"], "hook")] + [(a, b, t, "cap") for a, b, t in chunks if a < dur] + _end_card(ch, dur)
    ass = ass_file(out_dir / "captions.ass", events, font, 1080, 1920, upper=ch.get("language") == "en")
    inputs = ["-ss", f"{start:.2f}", "-t", f"{dur:.2f}", "-i", src]
    if decision == "song":
        inputs += ["-stream_loop", "-1", "-i", song["file"]]
        bed, nxt = f"[1:a]{remix(preset, dur)}[bed]", 2
    else:
        bed, nxt = f"[0:a]{STEREO},atrim=0:{dur:.2f},apad=whole_dur={dur:.2f}[bed]", 1
    if vo_path:
        inputs += ["-i", vo_path]
    graph = (f"[0:v]{reframe(short.get('reframe', 'full'), facecam)},fps=30[pre];{_video_tail(ch, 1080, ass)};"
             + _mix(bed, nxt if vo_path else None, dur))
    out = out_dir / "short.mp4"
    run([FFMPEG, "-v", "error", "-y", *inputs, "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
         *X264, "-maxrate", "8M", "-bufsize", "16M", "-t", f"{dur:.2f}", out])
    fix_loudness(out)
    srt = srt_file(out_dir / "captions.srt", chunks) if chunks else None
    return out, srt, (song or {}).get("credit", "") if decision == "song" else ""


def render_long(segments, intro, ch, out_dir):
    """Compilation at 1920x1080. segments: dicts with src, start, end, decision, song, preset, chapter, voiceover.
    Returns (mp4, srt or None, chapter start times)."""
    inputs, parts, starts, t, k = [], [], [], 0.0, 0
    for i, s in enumerate(segments):
        d = s["end"] - s["start"]
        inputs += ["-ss", f"{s['start']:.2f}", "-t", f"{d:.2f}", "-i", s["src"]]
        vi, k = k, k + 1
        fade = f"fade=t=in:st=0:d=0.3,fade=t=out:st={max(d - 0.3, 0):.2f}:d=0.3"
        parts.append(f"[{vi}:v]scale=1920:1080:force_original_aspect_ratio=decrease,"
                     f"pad=1920:1080:(ow-iw)/2:(oh-ih)/2,fps=30,setsar=1,format=yuv420p,{fade}[v{i}]")
        afade = f"afade=t=in:d=0.3,afade=t=out:st={max(d - 0.3, 0):.2f}:d=0.3"
        if s["decision"] == "song":
            inputs += ["-stream_loop", "-1", "-i", s["song"]["file"]]
            parts.append(f"[{k}:a]{remix(s['preset'], d)},{afade}[a{i}]")
            k += 1
        else:
            parts.append(f"[{vi}:a]{STEREO},atrim=0:{d:.2f},apad=whole_dur={d:.2f},{afade}[a{i}]")
        starts.append(t)
        t += d
    total = t
    lines = [(0.5, intro)] + [(st + 0.6, s.get("voiceover", "")) for st, s in zip(starts, segments)]
    vo_path, chunks = voice_track(lines, total, ch, out_dir / "voice.wav")
    events = [(st, st + 3.5, s["chapter"], "chapter") for st, s in zip(starts, segments)]
    events += [(a, b, txt, "cap") for a, b, txt in chunks] + _end_card(ch, total)
    ass = ass_file(out_dir / "captions.ass", events, ch.get("caption_font", "Noto Sans"), 1920, 1080,
                   upper=ch.get("language") == "en")
    n = len(segments)
    parts.append("".join(f"[v{i}][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[pre][bed]")
    parts.append(_video_tail(ch, 1920, ass))
    if vo_path:
        inputs += ["-i", vo_path]
    graph = ";".join(parts) + _mix("", k if vo_path else None, total)
    out = out_dir / "long.mp4"
    # maxrate keeps 10-12 min well under the ~1 GB the Zapier bridge can carry.
    run([FFMPEG, "-v", "error", "-y", *inputs, "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
         *X264, "-maxrate", "6M", "-bufsize", "12M", out])
    fix_loudness(out)
    srt = srt_file(out_dir / "captions.srt", chunks) if chunks else None
    return out, srt, starts


def beat_times(beats, ch, min_len=3.0, pad=0.5):
    """Each beat lasts as long as its voice line (+pad), at least min_len. Returns (starts, durations)."""
    starts, durs, t = [], [], 0.0
    for b in beats:
        d = min_len
        if b.get("voice", "").strip():
            samples, rate = tts(b["voice"], ch["voice"], ch["voice_lang"])
            d = max(min_len, len(samples) / rate + pad)
        starts.append(t)
        durs.append(round(d, 2))
        t += d
    return starts, durs


def render_stock(clips, beats, hook, song, preset, ch, out_dir):
    """Vertical Short from stock clips (one per beat): beat text on top, voice + captions, song under the voice."""
    starts, durs = beat_times(beats, ch)
    total = sum(durs)
    vo_path, chunks = voice_track([(st + 0.2, b.get("voice", "")) for st, b in zip(starts, beats)], total, ch, out_dir / "voice.wav")
    events = [(0, min(2.5, durs[0]), hook, "hook")]
    events += [(st + (2.5 if i == 0 else 0), st + d, b["text"], "hook") for i, (st, d, b) in enumerate(zip(starts, durs, beats))
               if b.get("text") and (i or d > 2.6)]
    events += [(a, b, t, "cap") for a, b, t in chunks] + _end_card(ch, total)
    ass = ass_file(out_dir / "captions.ass", events, ch.get("caption_font", "Noto Sans"), 1080, 1920, upper=ch.get("language") == "en")
    inputs, parts = [], []
    for i, (clip, d) in enumerate(zip(clips, durs)):
        inputs += ["-stream_loop", "-1", "-t", f"{d:.2f}", "-i", str(clip)]  # loop short clips to fill the beat
        parts.append(f"[{i}:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,setsar=1,"
                     f"format=yuv420p,trim=0:{d:.2f},setpts=PTS-STARTPTS[v{i}]")
    n = len(clips)
    parts.append("".join(f"[v{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[pre]")
    parts.append(_video_tail(ch, 1080, ass))
    inputs += ["-stream_loop", "-1", "-i", song["file"]]
    bed = f"[{n}:a]{remix(preset, total)}[bed]"
    if vo_path:
        inputs += ["-i", vo_path]
    graph = ";".join(parts) + ";" + _mix(bed, n + 1 if vo_path else None, total)
    out = out_dir / "short.mp4"
    run([FFMPEG, "-v", "error", "-y", *inputs, "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
         *X264, "-maxrate", "8M", "-bufsize", "16M", "-t", f"{total:.2f}", out])
    fix_loudness(out)
    srt = srt_file(out_dir / "captions.srt", chunks) if chunks else None
    return out, srt, total


def integrated_loudness(path):
    p = subprocess.run([FFMPEG, "-hide_banner", "-nostats", "-i", str(path), "-vn", "-af", "ebur128=framelog=quiet",
                        "-f", "null", "-"], capture_output=True, text=True)
    m = re.findall(r"I:\s+(-?[\d.]+) LUFS", p.stderr)
    return float(m[-1]) if m else None


def fix_loudness(path, target=-14.0):
    """One-pass loudnorm misses on short, bursty clips (measured -17.4 on a test Short): measure and correct the gain."""
    level = integrated_loudness(path)
    if level is None or abs(level - target) <= 1.0 or level < -60:
        return level
    tmp = Path(path).with_suffix(".fix.mp4")
    run([FFMPEG, "-v", "error", "-y", "-i", path, "-c:v", "copy", "-af",
         f"volume={target - level:.2f}dB,alimiter=limit=0.89:level=disabled", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
         "-movflags", "+faststart", tmp])
    os.replace(tmp, path)
    return integrated_loudness(path)


def thumbnail(src, t, text, out, variant=0, font_file=None):
    from PIL import Image, ImageDraw, ImageEnhance, ImageFont
    import io

    img = Image.open(io.BytesIO(keyframe(src, t, 1280))).convert("RGB")
    scale = max(1280 / img.width, 720 / img.height)
    img = img.resize((int(img.width * scale) + 1, int(img.height * scale) + 1))
    left, top = (img.width - 1280) // 2, (img.height - 720) // 2
    img = img.crop((left, top, left + 1280, top + 720))
    img = ImageEnhance.Color(ImageEnhance.Contrast(img).enhance(1.15)).enhance(1.3)
    draw = ImageDraw.Draw(img)
    font_path = font_file or str(Path(FONTS) / FONT_FILES["Noto Sans"])
    words = text.upper().split()
    lines = [" ".join(words[: (len(words) + 1) // 2]), " ".join(words[(len(words) + 1) // 2:])] if len(words) > 2 else [" ".join(words)]
    size = 170
    while size > 60:
        font = ImageFont.truetype(font_path, size)
        if max(draw.textlength(ln, font=font) for ln in lines) <= 1180:
            break
        size -= 10
    colors = [(255, 230, 0), (255, 255, 255), (255, 70, 70)]
    block_h = len(lines) * size * 1.1
    y = {0: 720 - block_h - 40, 1: 40, 2: (720 - block_h) / 2}[variant % 3]
    for ln in lines:
        draw.text((50, y), ln, font=font, fill=colors[variant % 3], stroke_width=10, stroke_fill=(0, 0, 0))
        y += size * 1.1
    img.save(out, "JPEG", quality=88)  # YouTube's thumbnail limit is 2 MB
    return out


def preview(src, out, limit_mb=45):
    """Small copy for Telegram (bots can send up to 50 MB)."""
    for height, crf in ((480, 30), (360, 34), (240, 38)):
        run([FFMPEG, "-v", "error", "-y", "-i", src, "-vf", f"scale=-2:{height}", "-c:v", "libx264", "-preset",
             "veryfast", "-crf", str(crf), "-c:a", "aac", "-b:a", "64k", "-movflags", "+faststart", out])
        if Path(out).stat().st_size <= limit_mb * 1024 * 1024:
            return out
    return out
