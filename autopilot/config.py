import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("AUTOPILOT_DATA", ROOT / "data"))
MODELS = Path(os.environ.get("AUTOPILOT_MODELS", ROOT / "models"))
SECRETS = Path(os.environ.get("AUTOPILOT_SECRETS", ROOT / "secrets"))
MUSIC = Path(os.environ.get("AUTOPILOT_MUSIC", ROOT / "music"))


def _bin(name):
    # Laptop has no sudo, so a static build lives in bin/; the VM uses apt's ffmpeg on PATH.
    p = ROOT / "bin" / name
    return str(p) if p.exists() else name


FFMPEG, FFPROBE = _bin("ffmpeg"), _bin("ffprobe")


def load_env():
    """Read secrets/env (KEY=VALUE lines) without overriding real env vars; systemd uses the same file."""
    f = SECRETS / "env"
    if f.exists():
        for line in f.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def channel(name):
    cfg = json.loads((ROOT / "channels" / f"{name}.json").read_text())
    cfg["name"] = name
    return cfg


def workdir(ch, *parts):
    p = DATA / ch["name"]
    for part in parts:
        p = p / part
    p.mkdir(parents=True, exist_ok=True)
    return p


DEFAULT_STRATEGY = {
    "notes": "No channel data yet. Favour clear funny, skilful or surprising moments with a strong hook in the first 2 seconds.",
    "short_seconds": [20, 45],
    "voice_share": 0.6,
    "moods": ["hype", "funny", "chill", "tense", "epic"],
    "presets": {"slowed_reverb": 1, "sped_up": 1, "bass_boost": 1, "clean": 1},
    "title_patterns": [],
    "avoid": [],
    "search_queries": [],
}


def strategy(ch):
    f = workdir(ch) / "strategy.json"
    s = dict(DEFAULT_STRATEGY)
    if f.exists():
        s.update(json.loads(f.read_text()))
    return s
