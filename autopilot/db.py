import json
import sqlite3
import time

from .config import DATA

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources(
  id TEXT PRIMARY KEY, channel TEXT NOT NULL,
  src_channel_id TEXT, src_channel_title TEXT, title TEXT, url TEXT,
  license TEXT, duration REAL, status TEXT NOT NULL DEFAULT 'new',
  path TEXT, note TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS allow(
  channel TEXT NOT NULL, src_channel_id TEXT NOT NULL, title TEXT,
  status TEXT NOT NULL, note TEXT, created REAL NOT NULL,
  PRIMARY KEY(channel, src_channel_id));
CREATE TABLE IF NOT EXISTS videos(
  id INTEGER PRIMARY KEY AUTOINCREMENT, channel TEXT NOT NULL, kind TEXT NOT NULL,
  source_ids TEXT NOT NULL, plan TEXT NOT NULL, status TEXT NOT NULL,
  file TEXT, preview TEXT, thumbs TEXT, title_idx INTEGER DEFAULT 0, thumb_idx INTEGER DEFAULT 0,
  custom_title TEXT, tg_message_id INTEGER, slot REAL, yt_id TEXT, drive_id TEXT,
  error TEXT, created REAL NOT NULL, updated REAL);
CREATE TABLE IF NOT EXISTS spend(
  ts REAL NOT NULL, channel TEXT, job TEXT, model TEXT, batch_id TEXT,
  input_tokens INTEGER, output_tokens INTEGER, cost REAL NOT NULL);
CREATE TABLE IF NOT EXISTS stats(
  yt_id TEXT NOT NULL, day TEXT NOT NULL, views INTEGER, minutes REAL, avg_pct REAL,
  subs INTEGER, likes INTEGER, comments INTEGER, PRIMARY KEY(yt_id, day));
CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS events(ts REAL NOT NULL, text TEXT NOT NULL);
"""


def connect(path=None):
    if path is None:
        DATA.mkdir(parents=True, exist_ok=True)
        path = DATA / "autopilot.db"
    # The bot and the timers write at the same time: WAL + a busy timeout avoid "database is locked".
    con = sqlite3.connect(path, isolation_level=None, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def get(con, key, default=None):
    row = con.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def put(con, key, value):
    if value is None:
        con.execute("DELETE FROM kv WHERE key=?", (key,))
    else:
        con.execute("INSERT OR REPLACE INTO kv(key, value) VALUES(?, ?)", (key, json.dumps(value)))


def update_video(con, vid, **fields):
    fields["updated"] = time.time()
    cols = ", ".join(f"{k}=?" for k in fields)
    con.execute(f"UPDATE videos SET {cols} WHERE id=?", (*fields.values(), vid))
