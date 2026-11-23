"""Pure rules (no I/O) so they are easy to test: source eligibility, clip fixes, repetition, credits, slots."""
import difflib
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

CC_LICENSE_URL = "https://creativecommons.org/licenses/by/3.0/"  # YouTube's "Creative Commons" option is CC BY 3.0


def iso_duration(s):
    """'PT1H2M3S' -> 3723 seconds."""
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    if not m:
        return 0
    d, h, mi, se = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + se


def eligible(item, ch):
    """A YouTube videos.list item -> (ok, reason). Only Creative Commons videos, never live streams."""
    if item.get("status", {}).get("license") != "creativeCommon":
        return False, "not Creative Commons"
    if item.get("snippet", {}).get("liveBroadcastContent", "none") != "none":
        return False, "live or upcoming"
    secs = iso_duration(item.get("contentDetails", {}).get("duration"))
    s = ch["search"]
    if not s["min_minutes"] * 60 <= secs <= s["max_minutes"] * 60:
        return False, f"length {secs}s outside {s['min_minutes']}-{s['max_minutes']} min"
    return True, "ok"


def fix_clip(clip, src_dur, min_len=15, max_len=60):
    """Clamp a Short to the source; push the start past graphic violence (first 7 s rule); drop spoilers.
    Returns the fixed clip or None."""
    if clip.get("spoiler"):
        return None
    start, end = max(0.0, float(clip["start"])), min(float(src_dur), float(clip["end"]))
    if clip.get("graphic_first_7s"):
        start += 7.0
    if end - start > max_len:
        end = start + max_len
    if end - start < min_len:
        return None
    return dict(clip, start=round(start, 2), end=round(end, 2), graphic_first_7s=False)


def overlap(a, b):
    """Share of the shorter range covered by both ranges."""
    inter = min(a[1], b[1]) - max(a[0], b[0])
    return max(inter, 0) / max(min(a[1] - a[0], b[1] - b[0]), 1e-6)


def similar(a, b):
    return difflib.SequenceMatcher(None, a.lower().strip(), b.lower().strip()).ratio()


def pick_titles(titles, recent, limit=0.8):
    """Keep only titles that aren't near-copies of recent uploads (repetition guard)."""
    return [t for t in titles if t.strip() and all(similar(t, r) < limit for r in recent)]


def clean_title(t):
    # YouTube rejects < and > in titles; 100 chars max.
    return re.sub(r"[<>]", "", " ".join(t.split()))[:100]


def credit_lines(sources):
    lines = []
    for s in sources:
        if s["license"] == "creativeCommon":
            lines.append(f'Clip: "{s["title"]}" by {s["src_channel_title"]} - https://youtu.be/{s["id"]} '
                         f"(CC BY 3.0, {CC_LICENSE_URL})")
        elif s["license"] == "permission":
            lines.append(f'Clip: "{s["title"]}" by {s["src_channel_title"]} - used with permission')
        elif s["license"] == "pexels":
            lines.append("Stock footage: Pexels (pexels.com)")
    return lines


def description(text, hashtags, sources, music_credits=(), footer=""):
    """Text, then your fixed footer (affiliate links, sponsor email), hashtags and credits."""
    credits = credit_lines(sources) + [c for c in music_credits if c]
    parts = [text.strip(), footer.strip(), " ".join(hashtags)]
    if credits:
        parts.append("Credits:\n" + "\n".join(credits))
    return re.sub(r"[<>]", "", "\n\n".join(p for p in parts if p))[:5000]


def has_credits(desc, sources):
    return all(line in desc for line in credit_lines(sources))


def next_slot(ch, taken, now):
    """Next free upload time from the channel's daily slots, at least 5 min ahead."""
    tz = ZoneInfo(ch["timezone"])
    local = datetime.fromtimestamp(now, tz)
    for day in range(30):
        d = (local + timedelta(days=day)).date()
        for hhmm in sorted(ch["upload_slots"]):
            h, m = (int(x) for x in hhmm.split(":"))
            t = datetime(d.year, d.month, d.day, h, m, tzinfo=tz).timestamp()
            if t >= now + 300 and all(abs(t - x) > 60 for x in taken):
                return t
    raise RuntimeError("no free upload slot in the next 30 days")


# Titles that are almost always someone else's footage, even when the uploader ticked Creative Commons.
REUPLOAD = re.compile(
    r"full match|highlights|extended|episode|\bep\.?\s*\d|full movie|movie clip|trailer|official (video|audio)|lyric|"
    r"audio song|video song|\bnews\b|bulletin|live stream|\blive\b|premier league|la ?liga|uefa|champions league|"
    r"fifa|\bisl\b|\bipl\b|world cup|serie a|bundesliga|wwe|ufc|netflix|bigg boss|web ?series|tv show|full show", re.I)


def suspicious_source(title, channel_title=""):
    """Reason to skip a 'Creative Commons' video without asking, or None."""
    m = REUPLOAD.search(f"{title} | {channel_title}")
    return f"looks like re-uploaded content ('{m.group(0)}')" if m else None


def pexels_file(video, portrait=True):
    """Best mp4 rendition from a Pexels API video: at least 720 px wide-side, at most 1920."""
    files = [f for f in video.get("video_files", []) if f.get("file_type") == "video/mp4" and f.get("width") and f.get("height")]
    if portrait:
        files = [f for f in files if f["height"] > f["width"]] or files
    good = [f for f in files if 720 <= max(f["width"], f["height"]) <= 1920]
    pool = good or files
    return max(pool, key=lambda f: f["width"] * f["height"]) if pool else None


def mail_command(text):
    """First line of an email reply -> (action, arg). Unknown text is ignored (the video still auto-approves)."""
    line = next((ln.strip() for ln in (text or "").splitlines() if ln.strip() and not ln.startswith(">")), "")
    low = line.lower().rstrip(".! ")
    if low in ("no", "stop", "reject", "cancel", "don't", "dont", "nahi", "na"):
        return "reject", None
    if low in ("yes", "ok", "okay", "approve", "post", "go", "haan", "ha"):
        return "approve", None
    if low in ("a", "b", "c"):
        return "title", "abc".index(low)
    if low.startswith("title:"):
        return "custom", clean_title(line.split(":", 1)[1])
    return None, None
