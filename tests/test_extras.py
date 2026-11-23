import json
import time

from autopilot import db as dbm
from autopilot import extras, guards

CH = {"name": "t", "title": "Test", "language": "en"}


def test_pick_comments_skips_own_answered_and_done():
    threads = [{"id": "a", "replies": 0, "author_channel": "UCme"}, {"id": "b", "replies": 1, "author_channel": "UCx"},
               {"id": "c", "replies": 0, "author_channel": "UCx"}, {"id": "d", "replies": 0, "author_channel": "UCy"},
               {"id": "e", "replies": 0, "author_channel": "UCz"}]
    assert [t["id"] for t in extras.pick_comments(threads, "UCme", {"d"}, limit=5)] == ["c", "e"]
    assert len(extras.pick_comments(threads, "UCme", set(), limit=1)) == 1


def test_comment_replies_never_post_links_or_unknown_ids(monkeypatch):
    con = dbm.connect(":memory:")
    posted = []
    monkeypatch.setattr(extras.youtube, "reply", lambda ch, tid, text: posted.append((tid, text)))
    monkeypatch.setattr(extras.bot, "notify", lambda text: None)
    plan = {"replies": [{"id": "a", "reply": "Thanks, glad you liked it!"}, {"id": "b", "reply": "Check www.scam.example"},
                        {"id": "c", "reply": ""}, {"id": "zzz", "reply": "Not one of ours"}]}
    extras.apply_comments(CH, con, plan, ["a", "b", "c"])
    assert posted == [("a", "Thanks, glad you liked it!")]


def test_daily_reply_cap(monkeypatch):
    con = dbm.connect(":memory:")
    dbm.put(con, "reply_times:t", [time.time()] * extras.MAX_REPLIES_PER_DAY)
    posted = []
    monkeypatch.setattr(extras.youtube, "reply", lambda ch, tid, text: posted.append(tid))
    extras.apply_comments(CH, con, {"replies": [{"id": "a", "reply": "hi"}]}, ["a"])
    assert posted == []


def test_translation_keeps_credits_untouched():
    desc = guards.description("Wild chase.", ["#GTA6"], [{"id": "abcdefghijk", "license": "creativeCommon",
                                                          "title": "T", "src_channel_title": "C"}], footer="Gear: example")
    assert extras.head(desc) == "Wild chase."
    out = extras.localized_description(desc, "Persecución salvaje.")
    assert out.startswith("Persecución salvaje.\n\nGear: example\n\n#GTA6") and "youtu.be/abcdefghijk" in out


def test_cleanup_keeps_files_in_use(tmp_path, monkeypatch):
    monkeypatch.setattr(extras, "DATA", tmp_path)
    con = dbm.connect(":memory:")
    old = time.time() - 20 * 86400
    files = {}
    for sid in ("old_done", "in_pool", "busy", "fresh"):
        files[sid] = tmp_path / f"{sid}.mp4"
        files[sid].write_bytes(b"x")
        created = old if sid != "fresh" else time.time()
        con.execute("INSERT INTO sources(id, channel, status, path, created) VALUES(?,?,?,?,?)",
                    (sid, "t", "done", str(files[sid]), created))
    dbm.put(con, "long_pool:t", [{"source_id": "in_pool"}])
    con.execute("INSERT INTO videos(channel, kind, source_ids, plan, status, created) VALUES('t','short',?,'{}','pending',?)",
                (json.dumps(["busy"]), old))
    assert extras.cleanup(CH, con) == 1
    assert not files["old_done"].exists() and files["in_pool"].exists() and files["busy"].exists() and files["fresh"].exists()


def test_report_image(tmp_path):
    con = dbm.connect(":memory:")
    con.execute("INSERT INTO videos(channel, kind, source_ids, plan, status, yt_id, created) VALUES('t','short','[]','{}','uploaded','y1',0)")
    for i, views in enumerate([10, 50, 120]):
        con.execute("INSERT INTO stats(yt_id, day, views, minutes) VALUES('y1', ?, ?, 1)", (f"2026-11-{20 + i}", views))
    dbm.put(con, "progress:t", {"subscribers": 120, "watch_hours_365": 30.5})
    out = extras.report_image(CH, con, tmp_path / "r.png")
    assert out.read_bytes()[:4] == b"\x89PNG"


def test_footer_order():
    d = guards.description("Text.", ["#A"], [], footer="Affiliate: link")
    assert d == "Text.\n\nAffiliate: link\n\n#A"
