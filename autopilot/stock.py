"""Free stock footage from Pexels (free for commercial use, no attribution required) for trends that have no
Creative Commons footage - e.g. football, where match footage belongs to leagues and broadcasters."""
import os
import shutil
from pathlib import Path

import requests

from . import guards


def ready():
    return bool(os.environ.get("PEXELS_API_KEY"))


def search(query, n=12):
    r = requests.get("https://api.pexels.com/videos/search", timeout=30,
                     headers={"Authorization": os.environ["PEXELS_API_KEY"]},
                     params={"query": query, "orientation": "portrait", "size": "medium", "per_page": n})
    r.raise_for_status()
    return r.json().get("videos", [])


def _download(url, path):
    with requests.get(url, stream=True, timeout=120) as r:
        r.raise_for_status()
        tmp = Path(str(path) + ".part")
        with open(tmp, "wb") as f:
            shutil.copyfileobj(r.raw, f)
        tmp.rename(path)


def clips_for(beats, fallback_queries, dest, used, ai_library=()):
    """One clip per beat: a matching unused AI clip first, else Pexels. `used` holds Pexels ids already in earlier
    videos, so the channel never repeats a shot. Returns (paths, number of AI clips used)."""
    from .aiclips import match

    out, ai = [], 0
    for b in beats:
        clip = match(b["query"], ai_library)
        if clip:
            clip["used"] = True
            out.append(Path(clip["file"]))
            ai += 1
            continue
        pick = None
        for q in [b["query"], *fallback_queries]:
            for v in search(q):
                f = guards.pexels_file(v)
                if f and v["id"] not in used and v.get("duration", 0) >= 3:
                    pick = (v, f)
                    break
            if pick:
                break
        if not pick:
            raise RuntimeError(f"no unused stock footage for '{b['query']}'")
        v, f = pick
        path = Path(dest) / f"px_{v['id']}.mp4"
        if not path.exists():
            _download(f["link"], path)
        used.add(v["id"])
        out.append(path)
    return out, ai
