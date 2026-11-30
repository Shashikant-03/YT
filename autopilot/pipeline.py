"""The daily loop: find -> run (analyse, plan, render, preview) -> upload -> stats -> review."""
import hashlib
import json
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from . import bot, brain, clipper, extras, guards, mail, render, source, stock, youtube
from . import db as dbm
from .config import DEFAULT_STRATEGY, strategy, workdir


def paused(con):
    return bool(dbm.get(con, "paused"))


def _insert_source(con, ch, sid, src_cid, src_title, title, license, duration, status, path=None, note=None):
    con.execute("INSERT OR IGNORE INTO sources(id, channel, src_channel_id, src_channel_title, title, url, license, "
                "duration, status, path, note, created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (sid, ch["name"], src_cid, src_title, title, f"https://youtu.be/{sid}", license, duration, status,
                 path, note, time.time()))


# ---------- 1. find ----------

def _preview(ch, con, vid):
    """Telegram (if set up) and/or email preview; the video is 'pending' from now on."""
    bot.send_preview(con, vid)
    if mail.recipient(ch):
        try:
            mail.send_preview(ch, con, vid)
        except Exception as e:
            bot.notify(f"Preview email for #{vid} failed: {e}")


def find(ch, con, max_downloads=4):
    st, now = strategy(ch), time.time()
    if (ch.get("regions") or ch.get("trend_seeds")) and not dbm.get(con, f"trend_topics:{ch['name']}"):
        extras.trends(ch, con)  # first run: today's trends arrive with the next batch
    after = now - ch["search"]["published_within_hours"] * 3600
    queries = list(dict.fromkeys(ch["search"]["queries"] + st.get("search_queries", [])
                                 + dbm.get(con, f"trend_queries:{ch['name']}", [])))
    # YouTube allows 100 searches a day: rotate through at most 6 queries per run (8 runs a day).
    pos = dbm.get(con, f"query_pos:{ch['name']}", 0)
    batch = [queries[(pos + i) % len(queries)] for i in range(min(6, len(queries)))]
    dbm.put(con, f"query_pos:{ch['name']}", pos + len(batch))
    for q in batch:
        for item in youtube.search_cc(ch, q, after):
            if con.execute("SELECT 1 FROM sources WHERE id=?", (item["id"],)).fetchone():
                continue
            ok, why = guards.eligible(item, ch)
            sn = item["snippet"]
            _insert_source(con, ch, item["id"], sn["channelId"], sn["channelTitle"], sn["title"],
                           item["status"]["license"], guards.iso_duration(item["contentDetails"]["duration"]),
                           "new" if ok else "skipped", note=why)
    # Gate: titles that are almost always re-uploads are skipped. A new channel is allowed automatically
    # (auto_allow_sources) or waits for your OK in Telegram; the AI's ownership check can still block it later.
    for s in con.execute("SELECT * FROM sources WHERE channel=? AND status='new' AND license='creativeCommon'", (ch["name"],)).fetchall():
        reason = guards.suspicious_source(s["title"], s["src_channel_title"])
        if reason:
            con.execute("UPDATE sources SET status='skipped', note=? WHERE id=?", (reason, s["id"]))
            continue
        a = con.execute("SELECT status FROM allow WHERE channel=? AND src_channel_id=?", (ch["name"], s["src_channel_id"])).fetchone()
        if a is None and ch.get("auto_allow_sources"):
            con.execute("INSERT INTO allow(channel, src_channel_id, title, status, note, created) VALUES(?,?,?,'allowed','auto',?)",
                        (ch["name"], s["src_channel_id"], s["src_channel_title"], now))
            continue
        if a is None:
            con.execute("INSERT INTO allow(channel, src_channel_id, title, status, created) VALUES(?,?,?,'pending',?)",
                        (ch["name"], s["src_channel_id"], s["src_channel_title"], now))
            bot.ask_channel(ch["name"], s["src_channel_id"], s["src_channel_title"], s["id"], s["title"])
        if a is None or a["status"] == "pending":
            con.execute("UPDATE sources SET status='waiting_channel' WHERE id=?", (s["id"],))
        elif a["status"] == "blocked":
            con.execute("UPDATE sources SET status='skipped', note='channel blocked' WHERE id=?", (s["id"],))
    dest = workdir(ch, "sources")
    rows = con.execute("SELECT s.* FROM sources s LEFT JOIN allow a ON a.channel=s.channel AND a.src_channel_id=s.src_channel_id "
                       "WHERE s.channel=? AND s.status='new' AND (a.status='allowed' OR s.license='permission') "
                       "ORDER BY s.created LIMIT ?", (ch["name"], max_downloads)).fetchall()
    for s in rows:
        try:
            path, info = source.download(s["id"], dest)
            lic = info.get("license") or ""
            if s["license"] == "creativeCommon" and lic and "creative commons" not in lic.lower():
                Path(path).unlink(missing_ok=True)
                con.execute("UPDATE sources SET status='skipped', note='licence changed' WHERE id=?", (s["id"],))
                continue
            con.execute("UPDATE sources SET status='downloaded', path=? WHERE id=?", (path, s["id"]))
        except Exception as e:
            con.execute("UPDATE sources SET status='failed', note=? WHERE id=?", (str(e)[:500], s["id"]))
            bot.notify(f"Download failed for https://youtu.be/{s['id']}: {e}")
    for name, path in youtube.pull_inbox(ch, con, dest):
        sid = Path(path).stem
        _insert_source(con, ch, sid, None, ch["title"], Path(name).stem, "own", clipper.probe(path)["duration"],
                       "downloaded", path=str(path))


def transcript_captions(transcript, start, end):
    """The speaker's words inside [start, end], as 3-word caption chunks timed relative to the clip."""
    out = []
    for seg in transcript:
        if seg["end"] > start and seg["start"] < end and seg["text"]:
            s, e = max(seg["start"], start), min(seg["end"], end)
            out += render.caption_chunks(seg["text"], s - start, e - s)
    return out


def campaign_of(con, ch, src):
    note = src["note"] or ""
    return dbm.get(con, f"campaign:{ch['name']}:{note[9:]}") if note.startswith("campaign:") else None


def add_campaign(ch, con, name, urls, rules="", hashtags=""):
    """A paid clipping campaign: the owner wants these videos clipped and posted. Downloads them as sources
    (licence 'permission'); the next run clips them like any other source."""
    tags = [t if t.startswith("#") else f"#{t}" for t in hashtags.split()]
    dbm.put(con, f"campaign:{ch['name']}:{name}", {"name": name, "rules": rules.strip(), "hashtags": tags})
    added = []
    for url in urls:
        m = re.search(r"(?:v=|youtu\.be/|shorts/)([\w-]{11})", url)
        sid = m.group(1) if m else "cmp_" + hashlib.sha1(url.encode()).hexdigest()[:12]
        path, info = source.download(sid, workdir(ch, "sources"), url=url)
        con.execute("DELETE FROM sources WHERE id=?", (sid,))
        _insert_source(con, ch, sid, info.get("channel_id"), info.get("channel") or info.get("uploader") or name,
                       info.get("title") or sid, "permission", clipper.probe(path)["duration"], "downloaded",
                       path=path, note=f"campaign:{name}")
        added.append(sid)
    return added


def allow_channel(ch, con, src_channel_id, permission=None):
    """Allow a CC source channel; with `permission` (a note of the creator's written OK) their latest uploads
    become sources too, even without a CC licence."""
    con.execute("INSERT OR REPLACE INTO allow(channel, src_channel_id, title, status, note, created) VALUES(?,?,?,?,?,?)",
                (ch["name"], src_channel_id, "", "allowed", f"permission: {permission}" if permission else None, time.time()))
    con.execute("UPDATE sources SET status='new' WHERE channel=? AND src_channel_id=? AND status='waiting_channel'",
                (ch["name"], src_channel_id))
    if not permission:
        return
    yt = youtube.svc(ch, "youtube", "v3")
    me = yt.channels().list(part="contentDetails,snippet", id=src_channel_id).execute()["items"][0]
    pl = me["contentDetails"]["relatedPlaylists"]["uploads"]
    ids = [i["snippet"]["resourceId"]["videoId"] for i in
           yt.playlistItems().list(part="snippet", playlistId=pl, maxResults=5).execute().get("items", [])]
    for item in yt.videos().list(part="snippet,contentDetails", id=",".join(ids)).execute().get("items", []):
        sn = item["snippet"]
        _insert_source(con, ch, item["id"], src_channel_id, sn["channelTitle"], sn["title"], "permission",
                       guards.iso_duration(item["contentDetails"]["duration"]), "new", note=permission)


# ---------- 2. run ----------

def _fake_plan(analysis):
    """--fake-ai: a fixed plan from the candidates, to test rendering without spending money."""
    cands = analysis["candidates"]
    dur = analysis["info"]["duration"]
    shorts = [{"candidate": c["id"], "start": c["start"], "end": min(c["start"] + 25, dur), "score": 5, "why": "test",
               "hook": "Test hook", "voiceover": "This is a test of the voice over." if i == 0 else "",
               "titles": [f"Test clip {c['id']} A", f"Test clip {c['id']} B", f"Test clip {c['id']} C"],
               "description": "Test description.", "tags": ["test"], "thumb_time": c["start"] + 3,
               "thumb_text": "TEST THUMB", "reframe": ["full", "fit"][i % 2], "mood": "hype",
               "graphic_first_7s": False, "spoiler": False} for i, c in enumerate(cands[:2])]
    segs = [{"start": c["start"], "end": c["end"], "chapter": f"Moment {c['id']}", "voiceover": "Next up." if c["id"] else "",
             "mood": "epic", "graphic_first_7s": False, "spoiler": False} for c in cands]
    return {"commentary": False, "facecam": [], "shorts": shorts, "long_segments": segs}


def _fake_long(segments):
    return {"order": list(range(len(segments))), "titles": ["Test long A", "Test long B", "Test long C"],
            "description": "Test compilation.", "tags": ["test"], "thumb_segment": 0, "thumb_text": "TEST LONG",
            "intro_voiceover": "Welcome to the test compilation."}


def _audio(path, info, start, end, commentary, mood, st, seed):
    """The audio rule for one range -> (decision, song, preset, (music_share, speech_share))."""
    audio = clipper.pcm(path, start, end - start) if info["has_audio"] else np.zeros(0, np.float32)
    shares = clipper.audio_kinds(audio) if len(audio) else (0.0, 0.0)
    decision = clipper.decide_audio(*shares, commentary, info["has_audio"])
    song = preset = None
    if decision == "song":
        song, preset = render.pick_song(mood, st["presets"], seed)
    return decision, song, preset, shares


def _new_video(con, ch, kind, source_ids):
    cur = con.execute("INSERT INTO videos(channel, kind, source_ids, plan, status, created) VALUES(?,?,?,?,?,?)",
                      (ch["name"], kind, json.dumps(source_ids), "{}", "rendering", time.time()))
    return cur.lastrowid


def _recent_titles(con, ch, n=30):
    rows = con.execute("SELECT * FROM videos WHERE channel=? AND status NOT IN ('rendering','failed') ORDER BY id DESC LIMIT ?",
                       (ch["name"], n)).fetchall()
    return [bot.title_of(v) for v in rows if v["plan"] != "{}"]


def make_short(ch, con, st, src, analysis, plan, short, vid=None, seed=0):
    vid = vid or _new_video(con, ch, "short", [src["id"]])
    out = workdir(ch, "videos", str(vid))
    info = analysis["info"]
    flags = list(short.pop("_flags", []))
    camp = campaign_of(con, ch, src)
    try:
        decision, song, preset, shares = _audio(src["path"], info, short["start"], short["end"], plan["commentary"],
                                                short["mood"], st, seed=vid * 7 + seed)
        voice, captions = bool(short["voiceover"].strip()), []
        if camp:  # campaign clips: the creator's own words are the content - keep them, caption them, no AI voice
            decision, song, preset, voice = ("keep", None, None, False) if info["has_audio"] else (decision, song, preset, False)
            captions = transcript_captions(analysis["transcript"], short["start"], short["end"])
        mp4, srt, music_credit = render.render_short(src["path"], short, decision, song, preset, ch, out,
                                                     facecam=plan["facecam"], voice=voice, captions=captions)
        t = min(max(short["thumb_time"], short["start"]), short["end"] - 0.5)
        thumb = render.thumbnail(src["path"], t, short["thumb_text"] or short["hook"], out / "thumb1.jpg",
                                 font_file=render.font_path(ch))
        prev = render.preview(mp4, out / "preview.mp4")
    except Exception as e:
        dbm.update_video(con, vid, status="failed", error=str(e)[:500])
        bot.notify(f"Render failed for a Short from {src['title']}: {e}")
        return None
    meta = {"kind": "short", "duration": short["end"] - short["start"], "titles": short["titles"][:3],
            "description": guards.description(short["description"], ch["hashtags"] + ["#Shorts"] + (camp or {}).get("hashtags", []),
                                              [dict(src)], [music_credit],
                                              "\n\n".join(x for x in (ch.get("description_footer", ""), (camp or {}).get("rules", "")) if x)),
            "campaign": (camp or {}).get("name"),
            "tags": short["tags"][:15], "audio": decision, "song": Path(song["file"]).name if song else None,
            "preset": preset, "voice": voice, "srt": str(srt) if srt else None, "flags": flags,
            "credits": [src["src_channel_title"]] if src["license"] != "own" else [],
            "clip": {"source": src["id"], "start": short["start"], "end": short["end"]},
            "music_share": round(shares[0], 2), "speech_share": round(shares[1], 2), "why": short.get("why", ""),
            "short": short, "commentary": plan["commentary"], "facecam": plan["facecam"]}
    dbm.update_video(con, vid, plan=json.dumps(meta), status="rendered", file=str(mp4), preview=str(prev),
                     thumbs=json.dumps([str(thumb)]), error=None)
    _preview(ch, con, vid)
    return vid


def handle_plan(ch, con, st, sid, plan):
    src = con.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
    if src is None:
        return
    if not plan:
        con.execute("UPDATE sources SET status='failed', note='no plan from the AI (refused or cut off)' WHERE id=?", (sid,))
        return
    if plan.get("rebroadcast") and src["license"] == "creativeCommon":  # someone else's footage marked CC: drop it, block the channel
        why = plan.get("rebroadcast_reason", "")
        con.execute("UPDATE sources SET status='skipped', note=? WHERE id=?", (f"not the uploader's footage: {why}"[:500], sid))
        if src["src_channel_id"]:
            con.execute("INSERT OR REPLACE INTO allow(channel, src_channel_id, title, status, note, created) VALUES(?,?,?,'blocked',?,?)",
                        (ch["name"], src["src_channel_id"], src["src_channel_title"], why[:200], time.time()))
            bot.notify(f"Blocked source channel {src['src_channel_title']}: {why}")
        return
    analysis = json.loads((workdir(ch, "work", sid) / "analysis.json").read_text())
    dur = analysis["info"]["duration"]
    recent = _recent_titles(con, ch)
    used = [(json.loads(v["plan"])["clip"]["start"], json.loads(v["plan"])["clip"]["end"]) for v in con.execute(
        "SELECT plan FROM videos WHERE channel=? AND kind='short' AND source_ids LIKE ?", (ch["name"], f'%"{sid}"%'))
        if v["plan"] != "{}"]
    for short in sorted(plan["shorts"], key=lambda s: -s.get("score", 0))[: ch["shorts_per_source"]]:
        moved = short.get("graphic_first_7s")
        fixed = guards.fix_clip(short, dur)
        if not fixed or any(guards.overlap((fixed["start"], fixed["end"]), r) > 0.5 for r in used):
            continue
        titles = guards.pick_titles([guards.clean_title(t) for t in fixed["titles"]], recent)
        if not titles:
            continue
        fixed["titles"] = titles
        fixed["_flags"] = ["Start moved 7 s later to skip graphic violence"] if moved else []
        if make_short(ch, con, st, src, analysis, plan, fixed):
            used.append((fixed["start"], fixed["end"]))
            recent += titles
    pool = dbm.get(con, f"long_pool:{ch['name']}", [])
    for seg in plan["long_segments"]:
        start, end = max(0.0, seg["start"]), min(dur, seg["end"])
        if seg["spoiler"] or end - start < 20:
            continue
        pool.append(dict(seg, start=start, end=end, source_id=sid, source_title=src["title"],
                         commentary=plan["commentary"]))
    dbm.put(con, f"long_pool:{ch['name']}", pool)
    con.execute("UPDATE sources SET status='done' WHERE id=?", (sid,))


def make_long(ch, con, st, segments, plan, vid=None, seed=0):
    order = list(dict.fromkeys(i for i in plan["order"] if 0 <= i < len(segments))) or list(range(len(segments)))
    segs = [dict(segments[i], _i=i) for i in order]
    calm = next((i for i, s in enumerate(segs) if not s["graphic_first_7s"]), 0)
    segs.insert(0, segs.pop(calm))  # first 7 s of the whole video must be non-graphic
    sources = {s["source_id"]: con.execute("SELECT * FROM sources WHERE id=?", (s["source_id"],)).fetchone() for s in segs}
    vid = vid or _new_video(con, ch, "long", list(sources))
    out = workdir(ch, "videos", str(vid))
    music_credits, decisions = [], set()
    try:
        for i, s in enumerate(segs):
            src = sources[s["source_id"]]
            info = clipper.probe(src["path"])
            s["src"] = src["path"]
            s["decision"], s["song"], s["preset"], _ = _audio(src["path"], info, s["start"], s["end"], s["commentary"],
                                                              s["mood"], st, seed=vid * 31 + i + seed)
            decisions.add(s["decision"])
            if s["song"]:
                music_credits.append(s["song"].get("credit", ""))
        mp4, srt, starts = render.render_long(segs, plan["intro_voiceover"], ch, out)
        thumb_seg = next((s for s in segs if s["_i"] == plan["thumb_segment"]), segs[0])
        mid = (thumb_seg["start"] + thumb_seg["end"]) / 2
        thumbs = [str(render.thumbnail(thumb_seg["src"], t, plan["thumb_text"], out / f"thumb{k + 1}.jpg", variant=k,
                                       font_file=render.font_path(ch)))
                  for k, t in enumerate((mid, thumb_seg["start"] + 3, thumb_seg["end"] - 3))]
        prev = render.preview(mp4, out / "preview.mp4")
    except Exception as e:
        dbm.update_video(con, vid, status="failed", error=str(e)[:500])
        bot.notify(f"Render failed for the long video: {e}")
        return None
    chapters = "\n".join(f"{int(t // 60)}:{int(t % 60):02d} {s['chapter']}" for t, s in zip(starts, segs))
    text = plan["description"] + ("\n\nChapters:\n" + chapters if len(segs) >= 3 else "")
    titles = guards.pick_titles([guards.clean_title(t) for t in plan["titles"]], _recent_titles(con, ch)) or [guards.clean_title(plan["titles"][0])]
    meta = {"kind": "long", "duration": sum(s["end"] - s["start"] for s in segs), "titles": titles[:3],
            "description": guards.description(text, ch["hashtags"], [dict(r) for r in sources.values()],
                                              list(dict.fromkeys(music_credits)), ch.get("description_footer", "")),
            "tags": plan["tags"][:15], "audio": decisions.pop() if len(decisions) == 1 else "mixed", "song": None,
            "preset": None, "voice": bool(plan["intro_voiceover"].strip()), "srt": str(srt) if srt else None,
            "flags": [], "credits": sorted({r["src_channel_title"] for r in sources.values() if r["license"] != "own"}),
            "segments": [{k: s[k] for k in ("source_id", "start", "end", "chapter")} for s in segs],
            "long_plan": plan, "pool": segments}
    dbm.update_video(con, vid, plan=json.dumps(meta), status="rendered", file=str(mp4), preview=str(prev),
                     thumbs=json.dumps(thumbs), error=None)
    _preview(ch, con, vid)
    return vid


def _long_ready(ch, con):
    pool = dbm.get(con, f"long_pool:{ch['name']}", [])
    if sum(s["end"] - s["start"] for s in pool) < ch["long_min_minutes"] * 60:
        return None
    chosen, total = [], 0.0
    for s in pool:  # cap one compilation at ~15 min; the rest waits for the next one
        if total >= 15 * 60:
            break
        chosen.append(s)
        total += s["end"] - s["start"]
    dbm.put(con, f"long_pool:{ch['name']}", pool[len(chosen):])
    return chosen


def _collect(ch, con, st):
    for row in con.execute("SELECT key FROM kv WHERE key LIKE 'batch:%'").fetchall():
        meta = dbm.get(con, row["key"])
        if meta["channel"] != ch["name"]:
            continue
        results = brain.collect(con, ch["name"], row["key"][6:], meta["jobs"])
        if results is None:
            continue
        for cid, plan in results.items():
            if cid.startswith("src-"):
                handle_plan(ch, con, st, cid[4:], plan)
            elif cid.startswith("long-") and plan:
                make_long(ch, con, st, meta["segments"], plan)
            elif cid.startswith("long-"):  # refused or cut off: put the segments back
                dbm.put(con, f"long_pool:{ch['name']}", meta["segments"] + dbm.get(con, f"long_pool:{ch['name']}", []))
            elif cid.startswith("review-"):
                apply_review(ch, con, plan)
            elif cid.startswith("stock-"):
                if plan:
                    make_stock_short(ch, con, st, meta["context"][cid], plan)
            else:
                extras.apply(ch, con, cid, plan, meta)
        dbm.put(con, row["key"], None)


def _redo(ch, con, st):
    for v in con.execute("SELECT * FROM videos WHERE channel=? AND status='redo'", (ch["name"],)).fetchall():
        meta = json.loads(v["plan"])
        seed = int(time.time())
        if meta.get("format") == "stock":
            make_stock_short(ch, con, st, meta["topic"], meta["stock_plan"], vid=v["id"], seed=seed, clips=meta["clips"],
                             redo_ai=meta.get("ai_footage", False))
        elif v["kind"] == "short":
            src = con.execute("SELECT * FROM sources WHERE id=?", (meta["clip"]["source"],)).fetchone()
            analysis = json.loads((workdir(ch, "work", src["id"]) / "analysis.json").read_text())
            short = dict(meta["short"], titles=meta["titles"], _flags=meta["flags"])
            plan = {"commentary": meta["commentary"], "facecam": meta["facecam"]}
            make_short(ch, con, st, src, analysis, plan, short, vid=v["id"], seed=seed)
        else:
            make_long(ch, con, st, meta["pool"], meta["long_plan"], vid=v["id"], seed=seed)


def run(ch, con, now=False, fake=False, limit=3, only=None):
    """only: process just these source ids (the `try` command)."""
    st = strategy(ch)
    if not fake:
        _collect(ch, con, st)
    _redo(ch, con, st)
    queue = con.execute("SELECT COUNT(*) FROM videos WHERE channel=? AND status IN ('rendering','rendered','pending','approved','redo')",
                        (ch["name"],)).fetchone()[0]
    full = not only and queue >= ch.get("max_queue", 6)  # don't spend money on videos the upload slots can't take
    if full:
        print(f"Queue full ({queue} videos waiting) - nothing new this run.")
        todo = []
    elif only:
        todo = [con.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone() for sid in only]
    else:
        todo = con.execute("SELECT * FROM sources WHERE channel=? AND status='downloaded' ORDER BY created LIMIT ?",
                           (ch["name"], limit)).fetchall()
    items = []
    for s in todo:
        try:
            analysis = clipper.analyze(s["path"], ch, workdir(ch, "work", s["id"]))
        except Exception as e:
            con.execute("UPDATE sources SET status='failed', note=? WHERE id=?", (f"analysis: {e}"[:500], s["id"]))
            bot.notify(f"Could not analyse {s['title']}: {e}")
            continue
        if fake:
            handle_plan(ch, con, st, s["id"], _fake_plan(analysis))
        else:
            items.append((f"src-{s['id']}", "plan_source", brain.source_request(ch, st, s, analysis)))
    segments = None if full else _long_ready(ch, con)
    stock_ctx = {} if full or fake or only else _stock_topics(ch, con, st)
    items += [(cid, "plan_stock", brain.stock_request(ch, st, t)) for cid, t in stock_ctx.items()]
    if segments and fake:
        make_long(ch, con, st, segments, _fake_long(segments))
    elif segments:
        items.append((f"long-{int(time.time())}", "plan_long", brain.long_request(ch, st, segments)))
    if not now and not fake:
        items += extras.translation_items(ch, con)
    if not items:
        return
    if now:
        for k, (cid, job, req) in enumerate(items):
            try:
                plan = brain.ask_now(con, ch["name"], job, req)
            except brain.BudgetExceeded:
                bot.notify(f"AI budget cap or rate limit reached - {len(items) - k} job(s) wait for the next run.")
                if segments and any(c.startswith("long-") for c, _, _ in items[k:]):
                    dbm.put(con, f"long_pool:{ch['name']}", segments + dbm.get(con, f"long_pool:{ch['name']}", []))
                return
            if cid.startswith("src-"):
                handle_plan(ch, con, st, cid[4:], plan)
            elif cid.startswith("stock-"):
                if plan:
                    make_stock_short(ch, con, st, stock_ctx[cid], plan)
            elif plan:
                make_long(ch, con, st, segments, plan)
            else:
                dbm.put(con, f"long_pool:{ch['name']}", segments + dbm.get(con, f"long_pool:{ch['name']}", []))
        return
    batch_id, sent = brain.submit(con, ch["name"], items)
    if batch_id:
        dbm.put(con, f"batch:{batch_id}", {"channel": ch["name"], "jobs": {c: j for c, j, _ in items if c in sent},
                                           "segments": segments or [], "context": stock_ctx})
        for cid in sent:
            if cid.startswith("src-"):
                con.execute("UPDATE sources SET status='planning' WHERE id=?", (cid[4:],))
    left = [c for c, _, _ in items if c not in sent]
    if segments and not any(c.startswith("long-") for c in sent):
        dbm.put(con, f"long_pool:{ch['name']}", segments + dbm.get(con, f"long_pool:{ch['name']}", []))
    for c in left:
        if c.startswith("tr-"):
            extras.queue_translation(con, ch, int(c[3:]))
    if left:
        bot.notify(f"AI budget cap or rate limit: {len(left)} job(s) wait for the next run.")


def _stock_topics(ch, con, st):
    """Today's trends that get a stock-footage Short (stock_per_day), each topic once a day."""
    if not stock.ready() or not ch.get("stock_per_day"):
        return {}
    topics = (dbm.get(con, f"trend_topics:{ch['name']}") or {}).get("topics", [])
    today = datetime.now(ZoneInfo(ch["timezone"])).strftime("%Y-%m-%d")
    used = {d: t for d, t in dbm.get(con, f"stock_used:{ch['name']}", {}).items() if d >= today}
    done = used.get(today, [])
    picked = [t for t in topics if t["topic"] not in done][: max(ch["stock_per_day"] - len(done), 0)]
    if picked:
        used[today] = done + [t["topic"] for t in picked]
        dbm.put(con, f"stock_used:{ch['name']}", used)
    stamp = int(time.time())
    return {f"stock-{i}-{stamp}": t for i, t in enumerate(picked)}


def make_stock_short(ch, con, st, topic, plan, vid=None, seed=0, clips=None, redo_ai=False):
    """A trend Short from Pexels footage + AI voice + one of our songs (for trends with no CC footage)."""
    if not brain.valid_stock(plan):
        bot.notify(f"Skipped a stock Short about '{topic['topic']}': the AI's reply wasn't a usable plan.")
        return None
    if vid is None:
        sid = f"stock_{int(time.time() * 1000)}"
        _insert_source(con, ch, sid, None, "Pexels", topic["topic"], "pexels", 0, "done")
        vid = _new_video(con, ch, "short", [sid])
    sid = json.loads(con.execute("SELECT source_ids FROM videos WHERE id=?", (vid,)).fetchone()[0])[0]
    out = workdir(ch, "videos", str(vid))
    beats = [b for b in plan["beats"] if b.get("query")][:7]
    try:
        if not beats:
            raise RuntimeError("the AI plan had no usable beats")
        ai = 0
        if clips is None:
            used = set(dbm.get(con, f"pexels_used:{ch['name']}", []))
            library = dbm.get(con, f"ai_clips:{ch['name']}", [])
            clips, ai = stock.clips_for(beats, topic["stock_queries"], workdir(ch, "stock"), used, library)
            dbm.put(con, f"pexels_used:{ch['name']}", sorted(used)[-3000:])
            dbm.put(con, f"ai_clips:{ch['name']}", library)
        song, preset = render.pick_song(plan["mood"], st["presets"], seed=vid * 13 + seed)
        mp4, srt, total = render.render_stock(clips, beats, plan["hook"], song, preset, ch, out)
        thumb = render.thumbnail(str(clips[0]), 1.0, plan["thumb_text"] or plan["hook"], out / "thumb1.jpg",
                                 font_file=render.font_path(ch))
        prev = render.preview(mp4, out / "preview.mp4")
    except Exception as e:
        dbm.update_video(con, vid, status="failed", error=str(e)[:500])
        bot.notify(f"Stock Short about '{topic['topic']}' failed: {e}")
        return None
    titles = guards.pick_titles([guards.clean_title(t) for t in plan["titles"]], _recent_titles(con, ch))
    if not titles:
        dbm.update_video(con, vid, status="failed", error="titles repeat recent uploads")
        return None
    src = dict(con.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone())
    text = plan["description"]
    if plan.get("_sources"):  # the pages (Claude) or sites (Gemini) its web research cited
        text += "\n\nSources: " + " ".join(plan["_sources"][:3])
    ai_footage = bool(ai) or bool(redo_ai)
    if ai_footage:
        text += "\n\nContains AI-generated footage."
    meta = {"kind": "short", "format": "stock", "duration": total, "titles": titles[:3],
            "description": guards.description(text, ch["hashtags"] + ["#Shorts"], [src],
                                              [song.get("credit", "")], ch.get("description_footer", "")),
            "tags": plan["tags"][:15], "audio": "song", "song": Path(song["file"]).name, "preset": preset, "voice": True,
            "srt": str(srt) if srt else None, "flags": [], "credits": ["Pexels"], "clip": None,
            "topic": topic, "stock_plan": plan, "clips": [str(c) for c in clips], "ai_footage": ai_footage}
    dbm.update_video(con, vid, plan=json.dumps(meta), status="rendered", file=str(mp4), preview=str(prev),
                     thumbs=json.dumps([str(thumb)]), error=None)
    _preview(ch, con, vid)
    return vid


# ---------- 3. upload ----------

def auto_approve(ch, con, now=None):
    """No reply within auto_approve_minutes -> approve (next free slot). null in the channel file = never."""
    minutes = ch.get("auto_approve_minutes")
    if minutes is None:
        return []
    now = now or time.time()
    due = [r["id"] for r in con.execute("SELECT id FROM videos WHERE channel=? AND status='pending' AND COALESCE(updated, created) <= ?",
                                        (ch["name"], now - minutes * 60))]
    for vid in due:
        bot.notify(f"#{vid} approved itself (no reply in {minutes} min) - goes live {bot.approve(con, vid)}.")
    return due


def upload(ch, con):
    now = time.time()
    if mail.recipient(ch):
        try:
            mail.poll(ch, con)
        except Exception as e:
            bot.notify(f"Checking email replies failed: {e}")
    auto_approve(ch, con, now)
    for v in con.execute("SELECT * FROM videos WHERE channel=? AND status='approved' AND slot<=?", (ch["name"], now)).fetchall():
        meta, title = json.loads(v["plan"]), bot.title_of(v)
        thumb = json.loads(v["thumbs"])[v["thumb_idx"] or 0]
        if not guards.has_credits(meta["description"], [dict(con.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone())
                                                       for sid in json.loads(v["source_ids"])]):
            dbm.update_video(con, v["id"], status="failed", error="credit lines missing")
            bot.notify(f"#{v['id']} not uploaded: credit lines missing.")
            continue
        try:
            if ch["upload_via"] == "api":
                # an earlier try that didn't end cleanly may have finished on YouTube's side: never upload it twice
                yt_id = youtube.find_upload(ch, con, title, since=v["slot"]) if v["error"] else None
                if not yt_id:
                    dbm.update_video(con, v["id"], error="upload started")
                    yt_id = youtube.direct_upload(ch, v["file"], title, meta["description"], meta["tags"], ch["language"],
                                                  synthetic=meta.get("ai_footage", False))
                problems = youtube.apply_metadata(ch, yt_id, v["kind"], title, meta["description"], meta["tags"],
                                                  ch["language"], thumb, meta["srt"], set_snippet=False)
                dbm.update_video(con, v["id"], status="uploaded", yt_id=yt_id, error=None)
                extras.queue_translation(con, ch, v["id"])
                live = "Live" if ch.get("youtube_privacy", "private") == "public" else "Uploaded (private)"
                bot.notify(f"{live}: https://youtu.be/{yt_id} - {title}" + (f"\nSubmit this link to campaign '{meta['campaign']}'." if meta.get("campaign") else "") + ("\n" + "; ".join(problems) if problems else ""))
            else:
                drive_id = youtube.bridge_upload(ch, con, v["file"], title, meta["description"])
                dbm.update_video(con, v["id"], status="uploading", drive_id=drive_id)
        except Exception as e:
            dbm.update_video(con, v["id"], error=str(e)[:500])
            bot.notify(f"Upload of #{v['id']} failed (will retry): {e}")
    for v in con.execute("SELECT * FROM videos WHERE channel=? AND status='uploading'", (ch["name"],)).fetchall():
        meta, title = json.loads(v["plan"]), bot.title_of(v)
        yt_id = youtube.find_upload(ch, con, title, since=v["slot"])
        if yt_id:
            thumb = json.loads(v["thumbs"])[v["thumb_idx"] or 0]
            problems = youtube.apply_metadata(ch, yt_id, v["kind"], title, meta["description"], meta["tags"],
                                              ch["language"], thumb, meta["srt"], synthetic=meta.get("ai_footage", False))
            youtube.drive_delete(ch, v["drive_id"])
            dbm.update_video(con, v["id"], status="uploaded", yt_id=yt_id, error=None)
            extras.queue_translation(con, ch, v["id"])
            bot.notify(f"Live: https://youtu.be/{yt_id} - {title}" + (f"\nSubmit this link to campaign '{meta['campaign']}'." if meta.get("campaign") else "") + ("\nNot set: " + "; ".join(problems) if problems else ""))
        elif now - v["slot"] > 2 * 3600 and not v["error"]:
            dbm.update_video(con, v["id"], error="Zapier has not uploaded it after 2 h")
            bot.notify(f"#{v['id']} is in Drive but Zapier hasn't uploaded it after 2 h - check the Zap.")


# ---------- 4. stats and review ----------

def stats(ch, con):
    tz = ZoneInfo(ch["timezone"])
    today = datetime.now(tz).strftime("%Y-%m-%d")
    vids = con.execute("SELECT yt_id, created FROM videos WHERE channel=? AND yt_id IS NOT NULL", (ch["name"],)).fetchall()
    if vids:
        first = datetime.fromtimestamp(min(v["created"] for v in vids), tz).strftime("%Y-%m-%d")
        for r in youtube.video_stats(ch, [v["yt_id"] for v in vids], first, today):
            con.execute("INSERT OR REPLACE INTO stats VALUES(?,?,?,?,?,?,?,?)", (r[0], today, *r[1:]))
    progress = dict(youtube.channel_totals(ch), watch_hours_365=round(youtube.watch_hours_365(ch, today), 1), day=today)
    dbm.put(con, f"progress:{ch['name']}", progress)
    return progress


REVIEW_SCHEMA = brain._obj({
    "notes": brain.S, "short_seconds": {"type": "array", "items": brain.N}, "voice_share": brain.N,
    "presets": brain._obj({k: brain.N for k in DEFAULT_STRATEGY["presets"]}),
    "title_patterns": brain.STRS, "avoid": brain.STRS, "search_queries": brain.STRS,
    "ideas": brain.STRS, "report": brain.S})

REVIEW_SYSTEM = """You run the strategy for the YouTube channel "{title}". {style}
Below: the current strategy and every uploaded video with its numbers. Work out what earns views, watch time and subscribers, and what doesn't. Then return an updated strategy:
- notes: 3-6 short instructions for the editor that picks clips and writes titles (what to do more of, what to stop).
- short_seconds: [min, max] Short length that retains best (within 15-60).
- voice_share: 0-1, how often Shorts should get an AI voice-over.
- presets: relative weights for the song remix styles.
- title_patterns: up to 5 title patterns that worked. avoid: what to stop doing.
- search_queries: up to 5 YouTube searches to find better source videos.
- ideas: exactly 5 concrete video ideas to make next.
- report: 4-8 sentences for the owner, plain language, with the numbers that matter.
Be careful with little data: with under 10 videos, change things gently."""


def review_request(ch, con):
    rows = []
    for v in con.execute("SELECT * FROM videos WHERE channel=? AND status='uploaded' ORDER BY id DESC LIMIT 60", (ch["name"],)):
        meta = json.loads(v["plan"])
        s = con.execute("SELECT * FROM stats WHERE yt_id=? ORDER BY day DESC LIMIT 1", (v["yt_id"],)).fetchone()
        rows.append({"title": bot.title_of(v), "kind": v["kind"], "format": meta.get("format", "clip"), "seconds": round(meta["duration"]),
                     "uploaded": datetime.fromtimestamp(v["slot"] or v["created"]).strftime("%Y-%m-%d %H:%M"),
                     "audio": meta["audio"], "preset": meta.get("preset"), "voice": meta.get("voice"),
                     "views": s["views"] if s else None, "avg_view_pct": s["avg_pct"] if s else None,
                     "watch_minutes": s["minutes"] if s else None, "subs_gained": s["subs"] if s else None})
    text = json.dumps({"strategy": strategy(ch), "progress": dbm.get(con, f"progress:{ch['name']}"), "videos": rows}, indent=1)
    return {"model": brain.MODEL, "max_tokens": 8000,
            "system": REVIEW_SYSTEM.format(title=ch["title"], style=ch["style"]),
            "messages": [{"role": "user", "content": text}],
            "output_config": {"effort": "medium", "format": {"type": "json_schema", "schema": REVIEW_SCHEMA}}}


def apply_review(ch, con, plan):
    if not plan:
        bot.notify("Weekly review: the AI returned nothing this time.")
        return
    lo, hi = sorted(plan["short_seconds"][:2]) if len(plan["short_seconds"]) >= 2 else DEFAULT_STRATEGY["short_seconds"]
    new = dict(strategy(ch), notes=plan["notes"], short_seconds=[max(15, int(lo)), min(60, int(hi))],
               voice_share=min(max(plan["voice_share"], 0.0), 1.0),
               presets={k: max(float(w), 0.05) for k, w in plan["presets"].items()},
               title_patterns=plan["title_patterns"][:5], avoid=plan["avoid"][:8], search_queries=plan["search_queries"][:5])
    f = workdir(ch) / "strategy.json"
    if f.exists():
        shutil.copy(f, workdir(ch, "strategy-history") / f"{int(time.time())}.json")
    f.write_text(json.dumps(new, indent=1))
    dbm.put(con, f"ideas:{ch['name']}", plan["ideas"][:5])
    text = f"Weekly review for {ch['title']}:\n{plan['report']}\n\nMake next:\n" + "\n".join(f"• {i}" for i in plan["ideas"][:5])
    try:
        extras.send_report(ch, con, text)
    except Exception as e:  # the chart is a nice-to-have; the text must arrive
        bot.notify(text + f"\n(report image failed: {e})")


def review(ch, con, now=False):
    req = review_request(ch, con)
    if now:
        apply_review(ch, con, brain.ask_now(con, ch["name"], "review", req))
        return
    batch_id, sent = brain.submit(con, ch["name"], [(f"review-{int(time.time())}", "review", req)])
    if batch_id:
        dbm.put(con, f"batch:{batch_id}", {"channel": ch["name"], "jobs": {c: "review" for c in sent}, "segments": []})
