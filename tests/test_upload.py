import json
import time

from autopilot import __main__ as cli
from autopilot import bot, mail, pipeline, youtube
from autopilot import db as dbm

CH = {"name": "t", "title": "T", "language": "en", "upload_via": "api", "timezone": "Asia/Kolkata"}


def approved_video(con):
    plan = {"titles": ["My title"], "description": "d", "tags": [], "srt": None, "duration": 30}
    con.execute("INSERT INTO videos(channel, kind, source_ids, plan, status, thumbs, file, slot, created) "
                "VALUES('t','short','[]',?,'approved','[null]','v.mp4',?,?)", (json.dumps(plan), time.time() - 60, time.time()))


def test_an_upload_cut_short_is_never_repeated(monkeypatch):
    con, sent, uploads = dbm.connect(":memory:"), [], []
    approved_video(con)
    monkeypatch.setattr(mail, "recipient", lambda ch: None)
    monkeypatch.setattr(bot, "notify", sent.append)
    monkeypatch.setattr(youtube, "apply_metadata", lambda *a, **k: [])

    def upload_then_die(*a, **k):  # YouTube got the whole file, then the connection dropped
        uploads.append(a)
        raise ConnectionError("reset")

    monkeypatch.setattr(youtube, "direct_upload", upload_then_die)
    monkeypatch.setattr(youtube, "find_upload", lambda *a, **k: "abc123")
    pipeline.upload(CH, con)
    assert con.execute("SELECT status FROM videos").fetchone()[0] == "approved" and len(uploads) == 1
    pipeline.upload(CH, con)  # next run finds it on the channel instead of uploading again
    row = con.execute("SELECT status, yt_id, error FROM videos").fetchone()
    assert tuple(row) == ("uploaded", "abc123", None) and len(uploads) == 1
    assert sent[-1].startswith("Uploaded (private): https://youtu.be/abc123")


def test_first_try_does_not_search(monkeypatch):
    con = dbm.connect(":memory:")
    approved_video(con)
    monkeypatch.setattr(mail, "recipient", lambda ch: None)
    monkeypatch.setattr(bot, "notify", lambda t: None)
    monkeypatch.setattr(youtube, "apply_metadata", lambda *a, **k: [])
    monkeypatch.setattr(youtube, "find_upload", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no search")))
    monkeypatch.setattr(youtube, "direct_upload", lambda *a, **k: "new1")
    pipeline.upload(dict(CH, youtube_privacy="public"), con)
    assert con.execute("SELECT yt_id FROM videos").fetchone()[0] == "new1"


def test_jobs_never_overlap(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "DATA", tmp_path)
    held = cli.lock(CH, "run")
    assert held and cli.lock(CH, "run") is None and cli.lock(CH, "try") is None  # try does run's work
    other = cli.lock(CH, "upload")
    assert other  # different jobs may run side by side
    held.close()
    assert cli.lock(CH, "run")  # free again once the holder exits
