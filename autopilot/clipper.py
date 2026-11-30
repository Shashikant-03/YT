"""Source analysis: probe, loudness, scene cuts, transcript, music/speech detection, candidate moments, keyframes."""
import json
import os
import re
import subprocess
import zipfile

import numpy as np

from .config import FFMPEG, FFPROBE, MODELS

RATE = 16000
# Audio rule thresholds (tune on real clips): share of ~1 s frames YAMNet calls music / speech.
MUSIC_FRAME, MUSIC_MAX = 0.35, 0.10
SPEECH_FRAME, SPEECH_MAX = 0.50, 0.15


def run(cmd):
    return subprocess.run([str(c) for c in cmd], check=True, capture_output=True)


def probe(path):
    info = json.loads(run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path]).stdout)
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    if v is None:
        raise ValueError(f"{path}: no video stream")
    num, den = (v.get("avg_frame_rate") or "30/1").split("/")
    return {
        "duration": float(info["format"]["duration"]),
        "width": int(v["width"]),
        "height": int(v["height"]),
        "fps": float(num) / float(den) if float(den) else 30.0,
        "has_audio": any(s["codec_type"] == "audio" for s in info["streams"]),
    }


def pcm(path, start=None, dur=None, rate=RATE):
    cmd = [FFMPEG, "-v", "error"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    if dur is not None:
        cmd += ["-t", f"{dur:.3f}"]
    cmd += ["-i", path, "-vn", "-ac", "1", "-ar", rate, "-f", "f32le", "-"]
    return np.frombuffer(run(cmd).stdout, dtype=np.float32)


def loudness(audio, rate=RATE):
    """Per-second RMS level in dB."""
    n = len(audio) // rate
    if n == 0:
        return np.zeros(0)
    frames = audio[: n * rate].reshape(n, rate)
    return 20 * np.log10(np.sqrt((frames**2).mean(axis=1)) + 1e-6)


SCENE_RE = re.compile(r"lavfi\.scd\.time:\s*([\d.]+)")


def scenes(path, threshold=12.0):
    # Downscaled + no loop filter: scene detection doesn't need full-quality decoding.
    p = subprocess.run(
        [FFMPEG, "-hide_banner", "-skip_loop_filter", "all", "-i", str(path), "-an",
         "-vf", f"scale=320:-2,scdet=threshold={threshold}", "-f", "null", "-"],
        capture_output=True, text=True)
    return [float(t) for t in SCENE_RE.findall(p.stderr)]


def keyframe(path, t, width=512):
    return run([FFMPEG, "-v", "error", "-ss", f"{max(t, 0):.2f}", "-i", path, "-frames:v", "1",
                "-vf", f"scale={width}:-2", "-q:v", "4", "-f", "image2pipe", "-vcodec", "mjpeg", "-"]).stdout


def transcribe(audio, model_name, language=None):
    """audio: 16 kHz mono float32 from pcm(); passing samples avoids faster-whisper's PyAV decoder
    (faster-whisper 1.2.1 calls av.open with an argument newer PyAV removed)."""
    from faster_whisper import WhisperModel  # heavy import, only when a transcript is needed

    model = WhisperModel(model_name, device="cpu", compute_type="int8", download_root=str(MODELS / "whisper"))
    segs, _ = model.transcribe(np.array(audio, dtype=np.float32), language=language, vad_filter=True, beam_size=1)
    return [{"start": round(s.start, 1), "end": round(s.end, 1), "text": s.text.strip()} for s in segs]


_yamnet = None


def audio_kinds(audio):
    """(music_share, speech_share) of ~1 s frames, from the YAMNet audio tagger."""
    global _yamnet
    if _yamnet is None:
        from ai_edge_litert.interpreter import Interpreter

        path = MODELS / "yamnet.tflite"
        it = Interpreter(model_path=str(path))
        it.allocate_tensors()
        labels = zipfile.ZipFile(path).read("yamnet_label_list.txt").decode().splitlines()
        _yamnet = (it, labels.index("Music"), labels.index("Speech"))
    it, music_i, speech_i = _yamnet
    inp, out = it.get_input_details()[0], it.get_output_details()[0]
    n = int(inp["shape"][-1])
    music = speech = frames = 0
    for i in range(0, len(audio) - n + 1, n):
        it.set_tensor(inp["index"], np.ascontiguousarray(audio[i:i + n], dtype=np.float32))
        it.invoke()
        scores = it.get_tensor(out["index"]).reshape(-1)
        music += scores[music_i] > MUSIC_FRAME
        speech += scores[speech_i] > SPEECH_FRAME
        frames += 1
    return (music / frames, speech / frames) if frames else (0.0, 0.0)


def decide_audio(music_share, speech_share, commentary, has_audio):
    """The user's rule: keep the original audio only when it is game sound; music or creator talk -> our song."""
    if not has_audio or music_share > MUSIC_MAX:
        return "song"
    if commentary and speech_share > SPEECH_MAX:
        return "song"
    return "keep"


def candidates(duration, loud_db, scene_times, win=50, hop=5, n=None):
    """Loud, busy windows (many cuts) are where gameplay highlights usually are; Gemini makes the final pick."""
    secs = len(loud_db)
    if secs <= win:
        return [{"id": 0, "start": 0.0, "end": round(duration, 1), "score": 0.0}]
    score = np.clip((loud_db - loud_db.mean()) / (loud_db.std() + 1e-6), 0, 3)
    for t in scene_times:
        if int(t) < secs:
            score[int(t)] += 1.0
    windows = sorted(((float(score[s:s + win].mean()), s) for s in range(0, secs - win + 1, hop)), reverse=True)
    n = n or int(np.clip(duration / 90, 6, 16))
    picked = []
    for sc, st in windows:
        if all(abs(st - p) >= win for _, p in picked):
            picked.append((sc, st))
            if len(picked) == n:
                break
    picked.sort(key=lambda x: x[1])
    return [{"id": i, "start": float(st), "end": float(min(st + win, duration)), "score": round(sc, 2)}
            for i, (sc, st) in enumerate(picked)]


def analyze(path, ch, workdir, with_transcript=True):
    info = probe(path)
    audio = pcm(path) if info["has_audio"] else np.zeros(0, np.float32)
    cuts = scenes(path)
    transcript = []
    if with_transcript and info["has_audio"]:
        model = os.environ.get("AUTOPILOT_WHISPER_MODEL") or ch.get("whisper_model", "small")
        transcript = transcribe(audio, model, ch.get("language"))
    cands = candidates(info["duration"], loudness(audio), cuts)
    for c in cands:
        mid, span = (c["start"] + c["end"]) / 2, c["end"] - c["start"]
        c["frames"] = []
        for t in (c["start"] + min(5, span / 4), mid, c["end"] - min(5, span / 4)):
            f = workdir / f"c{c['id']}_{t:.0f}.jpg"
            f.write_bytes(keyframe(path, t))
            c["frames"].append({"t": round(t, 1), "file": str(f)})
    result = {"info": info, "scenes": cuts, "transcript": transcript, "candidates": cands}
    (workdir / "analysis.json").write_text(json.dumps(result))
    return result
