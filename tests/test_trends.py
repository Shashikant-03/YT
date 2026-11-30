import json
import time

import pytest

from autopilot import bot, guards, mail, pipeline, songs
from autopilot import db as dbm

CH = {"name": "trends", "title": "Trending Now", "timezone": "Asia/Kolkata", "upload_slots": ["12:30", "18:30", "21:00"],
      "auto_approve_minutes": 60, "stock_per_day": 2, "auto_allow_sources": True, "shorts_per_source": 2,
      "search": {"queries": ["football"], "published_within_hours": 72, "min_minutes": 1, "max_minutes": 90}}


def test_reupload_titles_are_skipped():
    assert guards.suspicious_source("Barcelona vs Real Madrid | Extended Highlights")
    assert guards.suspicious_source("Kalki Full Movie HD")
    assert guards.suspicious_source("Some clip", "Sky Sports News")
    assert guards.suspicious_source("Insane freestyle football skills in the park") is None
    assert guards.suspicious_source("GTA 5 no copyright gameplay 4K") is None


def test_pexels_file_prefers_portrait_hd():
    video = {"video_files": [
        {"file_type": "video/mp4", "width": 1920, "height": 1080, "link": "land"},
        {"file_type": "video/mp4", "width": 1080, "height": 1920, "link": "portrait-hd"},
        {"file_type": "video/mp4", "width": 2160, "height": 3840, "link": "portrait-4k"},
        {"file_type": "video/mp4", "width": 360, "height": 640, "link": "tiny"}]}
    assert guards.pexels_file(video)["link"] == "portrait-hd"
    assert guards.pexels_file({"video_files": []}) is None


@pytest.mark.parametrize("text, expected", [
    ("No", ("reject", None)), ("stop!", ("reject", None)), ("B", ("title", 1)), ("yes", ("approve", None)),
    ("title: Messi's <wild> goal", ("custom", "Messi's wild goal")), ("> no\nnice video", (None, None)), ("", (None, None))])
def test_mail_commands(text, expected):
    assert guards.mail_command(text) == expected


def test_music_licences():
    assert songs.commercial_ok("http://creativecommons.org/licenses/by/3.0/")
    assert songs.commercial_ok("https://creativecommons.org/publicdomain/zero/1.0/")
    assert not songs.commercial_ok("http://creativecommons.org/licenses/by-nc/3.0/")
    assert not songs.commercial_ok("http://creativecommons.org/licenses/by-nd/4.0/")
    assert not songs.commercial_ok("http://creativecommons.org/licenses/by-sa/3.0/")
    assert not songs.commercial_ok(None)


def test_prune_keeps_your_own_tracks(tmp_path, monkeypatch):
    monkeypatch.setattr(songs, "MUSIC", tmp_path)
    lib = [{"file": "mine.mp3"}] + [{"file": f"cc_{i}.mp3", "origin": "ccmixter", "added": i} for i in range(5)]
    for t in lib:
        (tmp_path / t["file"]).write_bytes(b"x")
    kept = songs.prune(lib, keep=3)
    assert [t["file"] for t in kept] == ["mine.mp3", "cc_3.mp3", "cc_4.mp3"]
    assert not (tmp_path / "cc_0.mp3").exists() and (tmp_path / "mine.mp3").exists()


@pytest.fixture
def con(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("AUTOPILOT_EMAIL", raising=False)
    monkeypatch.setattr(bot, "load_channel", lambda name: CH)
    c = dbm.connect(":memory:")
    plan = {"titles": ["A", "B", "C"], "duration": 30, "audio": "song", "voice": True, "song": "x.mp3", "preset": "clean"}
    c.execute("INSERT INTO videos(channel, kind, source_ids, plan, status, thumbs, created, updated) "
              "VALUES('trends','short','[]',?,'pending','[]',?,?)", (json.dumps(plan), time.time(), time.time()))
    return c


def test_auto_approve_after_an_hour(con):
    assert pipeline.auto_approve(CH, con) == []                       # just sent: wait
    assert pipeline.auto_approve(CH, con, now=time.time() + 3601) == [1]
    v = con.execute("SELECT * FROM videos WHERE id=1").fetchone()
    assert v["status"] == "approved" and v["slot"]
    assert pipeline.auto_approve(dict(CH, auto_approve_minutes=None), con, now=time.time() + 99999) == []


def test_email_replies(con):
    assert mail.apply_reply(con, 1, "c\n\nOn Tue someone wrote...") == "title"
    assert bot.title_of(con.execute("SELECT * FROM videos WHERE id=1").fetchone()) == "C"
    assert mail.apply_reply(con, 1, "NO") == "reject"
    assert con.execute("SELECT status FROM videos WHERE id=1").fetchone()[0] == "rejected"


def test_stock_topics_once_a_day(con, monkeypatch):
    monkeypatch.setenv("PEXELS_API_KEY", "k")
    topics = [{"topic": t} for t in ("Messi", "IPL auction", "GTA 6", "New phone")]
    dbm.put(con, "trend_topics:trends", {"topics": topics})
    first = pipeline._stock_topics(CH, con, {})
    assert [t["topic"] for t in first.values()] == ["Messi", "IPL auction"]
    assert pipeline._stock_topics(CH, con, {}) == {}  # today's 2 are done


def test_rebroadcast_blocks_channel(con):
    pipeline._insert_source(con, CH, "vid1", "UCtv", "Some TV", "Match clip", "creativeCommon", 300, "planning")
    plan = {"rebroadcast": True, "rebroadcast_reason": "broadcaster logo and score bug"}
    pipeline.handle_plan(CH, con, {}, "vid1", plan)
    assert con.execute("SELECT status FROM sources WHERE id='vid1'").fetchone()[0] == "skipped"
    assert con.execute("SELECT status FROM allow WHERE src_channel_id='UCtv'").fetchone()[0] == "blocked"


def test_find_auto_allows_clean_channels_and_skips_reuploads(con, monkeypatch, tmp_path):
    item = lambda vid, title, cid: {"id": vid, "status": {"license": "creativeCommon"}, "contentDetails": {"duration": "PT5M"},
                                    "snippet": {"channelId": cid, "channelTitle": cid, "title": title, "liveBroadcastContent": "none"}}
    monkeypatch.setattr(pipeline.youtube, "search_cc", lambda ch, q, after: [
        item("v_ok", "Crazy freestyle skills", "UCcreator"), item("v_bad", "El Clasico Extended Highlights", "UCrip")])
    monkeypatch.setattr(pipeline.youtube, "pull_inbox", lambda ch, con, dest: [])
    monkeypatch.setattr(pipeline, "workdir", lambda ch, *parts: tmp_path)
    monkeypatch.setattr(pipeline.source, "download",
                        lambda vid, dest: (str(tmp_path / f"{vid}.mp4"), {"license": "Creative Commons Attribution license (reuse allowed)"}))
    dbm.put(con, "trend_topics:trends", {"topics": []})
    pipeline.find(CH, con)
    status = dict(con.execute("SELECT id, status FROM sources").fetchall())
    assert status == {"v_ok": "downloaded", "v_bad": "skipped"}
    assert con.execute("SELECT status, note FROM allow WHERE src_channel_id='UCcreator'").fetchone()[:] == ("allowed", "auto")


# ---------- news / hype research ----------
from types import SimpleNamespace as NS

from autopilot import brain, extras

FEED = """<?xml version="1.0" encoding="UTF-8"?>
<rss xmlns:ht="https://trends.google.com/trending/rss" version="2.0"><channel>
<item><title>avengers doomsday</title><ht:approx_traffic>50K+</ht:approx_traffic>
  <ht:news_item><ht:news_item_title>Doomsday teaser drops Monday</ht:news_item_title></ht:news_item>
  <ht:news_item><ht:news_item_title>Russo brothers tease Doom</ht:news_item_title></ht:news_item></item>
<item><title>ind vs aus</title><ht:approx_traffic>2M+</ht:approx_traffic></item>
<item><title>local thing</title><ht:approx_traffic>200+</ht:approx_traffic></item>
</channel></rss>"""


def test_google_trends_feed():
    rows = extras.google_trends("IN", xml_text=FEED)
    assert [r["query"] for r in rows] == ["ind vs aus", "avengers doomsday", "local thing"]  # biggest first
    assert rows[1]["headlines"] == ["Doomsday teaser drops Monday", "Russo brothers tease Doom"] and rows[1]["n"] == 50000


def test_trends_prompt_includes_searches():
    ch = {"title": "T", "style": "s"}
    req = brain.trends_request(ch, {}, [], searches=extras.google_trends("IN", xml_text=FEED))
    assert "avengers doomsday | Doomsday teaser drops Monday" in req["messages"][0]["content"]


def test_parse_json_inside_cited_text():
    cite = NS(url="https://deadline.com/doomsday")
    msg = NS(stop_reason="end_turn", content=[
        NS(type="server_tool_use"), NS(type="text", text="Here you go:\n{\"hook\": \"Doom is", citations=None),
        NS(type="text", text=" here\", \"n\": 1}", citations=[cite]), NS(type="text", text="\nDone.", citations=None)])
    assert brain.parse(msg) == {"hook": "Doom is here", "n": 1, "_sources": ["https://deadline.com/doomsday"]}
    assert brain.parse(NS(stop_reason="pause_turn", content=[NS(type="text", text="{}")])) is None
    assert brain.parse(NS(stop_reason="end_turn", content=[NS(type="text", text="no json here")])) is None


def test_parse_json_inside_grounded_text():
    from google.genai.types import FinishReason

    web = NS(domain="deadline.com", title="deadline.com")
    parts = [NS(text="Here you go:\n{\"hook\": \"Doom is", thought=None), NS(text=" here\", \"n\": 1}\nDone.", thought=None)]
    resp = NS(candidates=[NS(finish_reason=FinishReason.STOP, content=NS(parts=parts),
                             grounding_metadata=NS(grounding_chunks=[NS(web=web), NS(web=web)]))])
    assert brain.parse_gemini(resp) == {"hook": "Doom is here", "n": 1, "_sources": ["deadline.com"]}
    resp.candidates[0].content.parts = [NS(text="no json here", thought=None)]
    assert brain.parse_gemini(resp) is None


def test_valid_stock_plan():
    good = {"hook": "Doom is coming", "beats": [{"text": "Dec 18", "voice": "Mark the date.", "query": "cinema crowd"}],
            "titles": ["A", "B", "C"], "description": "d", "thumb_text": "DOOMSDAY", "mood": "spooky"}
    assert brain.valid_stock(good) and good["mood"] == "hype" and good["tags"] == []
    assert not brain.valid_stock(dict(good, beats=[{"text": "no query"}]))
    assert not brain.valid_stock(dict(good, titles=[]))
    assert not brain.valid_stock(None)


def test_search_costs_count():
    u = NS(input_tokens=0, output_tokens=0, server_tool_use=NS(web_search_requests=2))
    assert brain.usage_cost("claude-opus-5-5", u, batch=True) == 0.02  # searches aren't halved in batches
    req = brain.stock_request({"title": "T", "style": "s", "language": "en"}, {},
                              {"topic": "x", "why": "y", "facts": [], "stock_queries": []})
    assert brain.estimate(req, batch=True) >= 2 * brain.SEARCH_PRICE


# ---------- clipping campaigns ----------

def test_transcript_captions_are_relative_to_the_clip():
    tr = [{"start": 5, "end": 8, "text": "too early"}, {"start": 10, "end": 13, "text": "one two three four five six"},
          {"start": 40, "end": 45, "text": "too late"}]
    caps = pipeline.transcript_captions(tr, 9.0, 30.0)
    assert [c[2] for c in caps] == ["one two three", "four five six"]
    assert caps[0][0] == 1.0 and abs(caps[-1][1] - 4.0) < 1e-9


def test_add_campaign_and_rebroadcast_exempt(con, monkeypatch, tmp_path):
    monkeypatch.setattr(pipeline, "workdir", lambda ch, *parts: tmp_path)
    monkeypatch.setattr(pipeline.source, "download", lambda sid, dest, url=None: (str(tmp_path / f"{sid}.mp4"),
                        {"title": "Big podcast moment", "channel": "Podcaster", "channel_id": "UCpod"}))
    monkeypatch.setattr(pipeline.clipper, "probe", lambda path: {"duration": 600.0})
    ids = pipeline.add_campaign(CH, con, "podx", ["https://youtu.be/abcdefghijk", "https://drive.google.com/file/d/X/view"],
                                rules="Clip of Podcaster - link in bio", hashtags="podx ad")
    assert ids[0] == "abcdefghijk" and ids[1].startswith("cmp_")
    src = con.execute("SELECT * FROM sources WHERE id='abcdefghijk'").fetchone()
    assert src["license"] == "permission" and src["status"] == "downloaded"
    camp = pipeline.campaign_of(con, CH, src)
    assert camp == {"name": "podx", "rules": "Clip of Podcaster - link in bio", "hashtags": ["#podx", "#ad"]}
    # Claude's "not the uploader's footage" check must not block a creator who asked to be clipped
    monkeypatch.setattr(pipeline, "workdir", lambda ch, *parts: tmp_path)
    (tmp_path / "analysis.json").write_text('{"info": {"duration": 600}, "transcript": [], "candidates": []}')
    pipeline.handle_plan(CH, con, {}, "abcdefghijk", {"rebroadcast": True, "rebroadcast_reason": "watermark",
                                                     "commentary": True, "facecam": [], "shorts": [], "long_segments": []})
    assert con.execute("SELECT status FROM sources WHERE id='abcdefghijk'").fetchone()[0] == "done"
    assert con.execute("SELECT COUNT(*) FROM allow WHERE status='blocked'").fetchone()[0] == 0


# ---------- AI clips ----------
from autopilot import aiclips, stock


def test_ai_clip_matching(tmp_path):
    f1, f2 = tmp_path / "a.mp4", tmp_path / "b.mp4"
    f1.write_bytes(b"x"); f2.write_bytes(b"x")
    lib = [{"file": str(f1), "prompt": "neon city night drone shot", "used": False},
           {"file": str(f2), "prompt": "football stadium crowd at night", "used": False},
           {"file": str(tmp_path / "gone.mp4"), "prompt": "stadium crowd cheering", "used": False}]
    assert aiclips.match("stadium crowd cheering", lib)["file"] == str(f2)  # the missing file is skipped
    lib[1]["used"] = True
    assert aiclips.match("stadium crowd", lib) is None
    assert aiclips.match("a shot of the", lib) is None  # only stop-words: no match


def test_stock_uses_ai_clips_first(tmp_path, monkeypatch):
    ai = tmp_path / "ai.mp4"; ai.write_bytes(b"x")
    lib = [{"file": str(ai), "prompt": "gaming setup neon lights", "used": False}]
    monkeypatch.setattr(stock, "search", lambda q: [{"id": 7, "duration": 9, "video_files": [
        {"file_type": "video/mp4", "width": 1080, "height": 1920, "link": "L"}]}])
    monkeypatch.setattr(stock, "_download", lambda url, path: path.write_bytes(b"x"))
    beats = [{"query": "neon gaming setup"}, {"query": "controller close up"}]
    paths, n_ai = stock.clips_for(beats, [], tmp_path, set(), lib)
    assert n_ai == 1 and paths[0] == ai and paths[1].name == "px_7.mp4" and lib[0]["used"]


def test_ai_prompts_come_from_trends(con):
    dbm.put(con, "trend_topics:trends", {"topics": [{"stock_queries": ["gaming setup neon", "city night"]},
                                                    {"stock_queries": ["city night", "racing car"]}]})
    assert aiclips.prompts(con, CH) == ["gaming setup neon", "city night", "racing car"]
