import json
import threading
import time
from http.server import ThreadingHTTPServer

import pytest
import requests

from autopilot import dashboard
from autopilot import db as dbm
from autopilot.config import DATA


@pytest.fixture
def site(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    con = dbm.connect()
    con.execute("DELETE FROM videos")
    vdir = DATA / "gaming" / "videos" / "9"
    vdir.mkdir(parents=True, exist_ok=True)
    (vdir / "preview.mp4").write_bytes(b"fake-mp4")
    plan = {"titles": ["<b>Clutch</b> & win", "B", "C"], "duration": 30}
    con.execute("INSERT INTO videos(channel, kind, source_ids, plan, status, thumbs, preview, created) "
                "VALUES('gaming','short','[]',?,'pending','[]',?,?)", (json.dumps(plan), str(vdir / "preview.mp4"), time.time()))
    con.execute("INSERT INTO videos(channel, kind, source_ids, plan, status, thumbs, preview, created) "
                "VALUES('gaming','short','[]',?,'pending','[]','/etc/passwd',?)", (json.dumps(plan), time.time()))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", con
    srv.shutdown()


def test_page_shows_videos_escaped_with_buttons(site):
    url, con = site
    r = requests.get(url)
    assert r.status_code == 200 and "&lt;b&gt;Clutch&lt;/b&gt; &amp; win" in r.text and "<b>Clutch</b>" not in r.text
    assert "Approve" in r.text and dashboard.TOKEN in r.text and "off (use this page)" in r.text


def test_only_localhost_and_only_with_the_token(site):
    url, con = site
    assert requests.get(url, headers={"Host": "evil.example"}).status_code == 403  # DNS rebinding
    vid = con.execute("SELECT MIN(id) FROM videos").fetchone()[0]
    r = requests.post(url + "/action", data={"token": "wrong", "data": f"v:{vid}:ok"}, allow_redirects=False)
    assert r.status_code == 403 and con.execute("SELECT status FROM videos WHERE id=?", (vid,)).fetchone()[0] == "pending"


def test_approve_and_pause_from_the_page(site):
    url, con = site
    vid = con.execute("SELECT MIN(id) FROM videos").fetchone()[0]
    r = requests.post(url + "/action", data={"token": dashboard.TOKEN, "data": f"v:{vid}:ok"}, allow_redirects=False)
    assert r.status_code == 303 and "Approved" in requests.utils.unquote(r.headers["Location"])
    row = con.execute("SELECT status, slot FROM videos WHERE id=?", (vid,)).fetchone()
    assert row["status"] == "approved" and row["slot"] > time.time()
    requests.post(url + "/action", data={"token": dashboard.TOKEN, "data": "pause"})
    assert dbm.get(con, "paused") is True
    requests.post(url + "/action", data={"token": dashboard.TOKEN, "data": "resume"})
    assert dbm.get(con, "paused") is None


def test_media_only_from_the_data_folder(site):
    url, con = site
    good, bad = [r[0] for r in con.execute("SELECT id FROM videos ORDER BY id")]
    r = requests.get(f"{url}/media?v={good}&f=preview")
    assert r.status_code == 200 and r.content == b"fake-mp4" and r.headers["Content-Type"] == "video/mp4"
    assert requests.get(f"{url}/media?v={bad}&f=preview").status_code == 404  # /etc/passwd is outside data/
    assert requests.get(f"{url}/media?v={good}&f=../../x").status_code == 404
