import json
import time

import pytest

from autopilot import bot
from autopilot import db as dbm

ME = 111


@pytest.fixture
def con(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", str(ME))
    monkeypatch.setattr(bot, "call", lambda method, files=None, **kw: {"message_id": 5})
    monkeypatch.setattr(bot, "load_channel", lambda name: {"timezone": "Asia/Kolkata", "upload_slots": ["12:30", "18:30", "21:00"]})
    c = dbm.connect(":memory:")
    plan = {"titles": ["A title", "B title", "C title"], "duration": 30, "audio": "keep", "voice": False}
    c.execute("INSERT INTO videos(channel, kind, source_ids, plan, status, thumbs, created) VALUES('gta6','short','[]',?,'pending','[]',?)",
              (json.dumps(plan), time.time()))
    return c


def press(con, data, chat=ME):
    return bot.handle(con, {"callback_query": {"id": "q", "data": data, "message": {"chat": {"id": chat}}}})


def status(con):
    return con.execute("SELECT * FROM videos WHERE id=1").fetchone()


def test_strangers_are_ignored(con):
    assert press(con, "v:1:ok", chat=999) == "ignored"
    assert bot.handle(con, {"message": {"chat": {"id": 999}, "text": "/pause"}}) == "ignored"
    assert status(con)["status"] == "pending" and not dbm.get(con, "paused")


def test_approve_gets_a_slot(con):
    assert press(con, "v:1:t:2") == "Title chosen"
    assert bot.title_of(status(con)) == "C title"
    assert press(con, "v:1:ok").startswith("Approved")
    v = status(con)
    assert v["status"] == "approved" and v["slot"] > time.time()
    assert press(con, "v:1:t:0") == "Already approved"  # no edits after approval...
    assert press(con, "v:1:rj") == "Rejected"           # ...but it can still be cancelled
    assert status(con)["status"] == "rejected"


def test_edit_title_flow(con):
    assert press(con, "v:1:ed") == "Waiting for your title"
    assert bot.handle(con, {"message": {"chat": {"id": ME}, "text": "My <own> title"}}) == "Title set"
    assert bot.title_of(status(con)) == "My own title"


def test_channel_allowlist_button(con):
    con.execute("INSERT INTO allow VALUES('gta6','UC1','Creator','pending',NULL,0)")
    con.execute("INSERT INTO sources(id, channel, src_channel_id, status, created) VALUES('vid1','gta6','UC1','waiting_channel',0)")
    assert press(con, "c:gta6:UC1:a") == "Channel allowed"
    assert con.execute("SELECT status FROM sources WHERE id='vid1'").fetchone()[0] == "new"


def test_commands(con):
    assert "Paused" in bot.handle(con, {"message": {"chat": {"id": ME}, "text": "/pause"}})
    assert dbm.get(con, "paused") is True
    bot.handle(con, {"message": {"chat": {"id": ME}, "text": "/resume"}})
    assert dbm.get(con, "paused") is None
    assert "Last 24 h" in bot.handle(con, {"message": {"chat": {"id": ME}, "text": "/budget"}})
    assert "/status" in bot.handle(con, {"message": {"chat": {"id": ME}, "text": "/help"}})
