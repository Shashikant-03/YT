"""Telegram: previews with approval buttons, source-channel prompts, commands. Obeys only TELEGRAM_CHAT_ID."""
import contextlib
import json
import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

from . import brain, guards
from . import db as dbm
from .config import channel as load_channel

HELP = ("/status - queue and next uploads\n/budget - AI spend and runway\n/ideas - what to make next\n"
        "/pause, /resume - stop or restart the autopilot\n/skip <id> - drop a video")


def configured():
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))


def chat_id():
    return int(os.environ["TELEGRAM_CHAT_ID"])


def call(method, files=None, **params):
    url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/{method}"
    if files:
        data = {k: json.dumps(v) if isinstance(v, (dict, list)) else v for k, v in params.items()}
        r = requests.post(url, data=data, files=files, timeout=300)
    else:
        r = requests.post(url, json=params, timeout=70)
    body = r.json()
    if not body.get("ok"):
        raise RuntimeError(f"Telegram {method}: {body.get('description')}")
    return body["result"]


def notify(text):
    """Alerts go to the dashboard's event list, and to Telegram; without Telegram, to AUTOPILOT_EMAIL.
    A failed alert never stops the pipeline."""
    print(text)
    try:
        con = dbm.connect()
        con.execute("INSERT INTO events(ts, text) VALUES(?, ?)", (time.time(), text[:4000]))
        con.execute("DELETE FROM events WHERE ts < ?", (time.time() - 30 * 86400,))  # a month of history
        con.close()
    except Exception as e:
        print("event log failed:", e)
    try:
        if configured():
            call("sendMessage", chat_id=chat_id(), text=text[:4000], disable_web_page_preview=True)
        elif os.environ.get("AUTOPILOT_EMAIL"):
            from . import mail

            ch = load_channel(os.environ.get("AUTOPILOT_CHANNEL", "gaming"))
            mail.send_text(ch, "[autopilot] " + text.split("\n", 1)[0][:80], text)
    except Exception as e:
        print("notify failed:", e)


def title_of(v):
    return v["custom_title"] or json.loads(v["plan"])["titles"][v["title_idx"] or 0]


def _when(v):
    tz = ZoneInfo(load_channel(v["channel"])["timezone"])
    return datetime.fromtimestamp(v["slot"], tz).strftime("%a %d %b %H:%M")


def caption(v):
    p = json.loads(v["plan"])
    lines = [f"#{v['id']} {'Short' if v['kind'] == 'short' else 'Long video'} · {p['duration']:.0f}s · {v['status']}"]
    for i, t in enumerate(p["titles"]):
        mark = "★" if not v["custom_title"] and i == (v["title_idx"] or 0) else "·"
        lines.append(f"{mark} {'ABC'[i]}: {t}")
    if v["custom_title"]:
        lines.append(f"★ Yours: {v['custom_title']}")
    audio = {"keep": "original game sound", "mixed": "game sound + songs (per segment)"}.get(
        p["audio"], f"song {p['song']} ({p['preset']})" if p.get("song") else "our songs")
    lines.append("Audio: " + audio + (" + AI voice" if p.get("voice") else ""))
    thumbs = json.loads(v["thumbs"] or "[]")
    if len(thumbs) > 1:
        lines.append(f"Thumbnail: {(v['thumb_idx'] or 0) + 1} of {len(thumbs)}")
    lines += ["⚠️ " + f for f in p.get("flags", [])]
    if p.get("credits"):
        lines.append("Source: " + ", ".join(p["credits"]))
    if v["slot"] and v["status"] in ("approved", "uploading", "uploaded"):
        lines.append("Goes live: " + _when(v))
    minutes = load_channel(v["channel"]).get("auto_approve_minutes")
    if v["status"] == "pending" and minutes is not None:
        tz = ZoneInfo(load_channel(v["channel"])["timezone"])
        at = datetime.fromtimestamp((v["updated"] or v["created"]) + minutes * 60, tz).strftime("%H:%M")
        lines.append(f"⏱ Approves itself at {at} unless you tap Reject")
    return "\n".join(lines)[:1024]


def keyboard(v):
    vid = v["id"]
    if v["status"] == "approved":
        return {"inline_keyboard": [[{"text": "↩️ Cancel upload", "callback_data": f"v:{vid}:rj"}]]}
    if v["status"] != "pending":
        return {"inline_keyboard": []}
    p = json.loads(v["plan"])
    rows = [[{"text": "✅ Approve", "callback_data": f"v:{vid}:ok"}],
            [{"text": f"Title {'ABC'[i]}", "callback_data": f"v:{vid}:t:{i}"} for i in range(len(p["titles"]))]]
    thumbs = json.loads(v["thumbs"] or "[]")
    if len(thumbs) > 1:
        rows.append([{"text": f"Thumb {i + 1}", "callback_data": f"v:{vid}:th:{i}"} for i in range(len(thumbs))])
    rows.append([{"text": "✏️ Edit title", "callback_data": f"v:{vid}:ed"},
                 {"text": "🔁 Redo", "callback_data": f"v:{vid}:rd"},
                 {"text": "❌ Reject", "callback_data": f"v:{vid}:rj"}])
    return {"inline_keyboard": rows}


def _video(con, vid):
    return con.execute("SELECT * FROM videos WHERE id=?", (vid,)).fetchone()


def send_preview(con, vid):
    v = _video(con, vid)
    dbm.update_video(con, vid, status="pending")
    v = _video(con, vid)
    if not configured():
        print(f"[Telegram not set up] #{vid} ready for review: {v['file']}")
        return
    thumbs = json.loads(v["thumbs"] or "[]")
    with contextlib.ExitStack() as stack:
        if len(thumbs) > 1:
            files = {f"t{i}": stack.enter_context(open(t, "rb")) for i, t in enumerate(thumbs)}
            media = [{"type": "photo", "media": f"attach://t{i}", "caption": f"#{vid} thumb {i + 1}"} for i in range(len(thumbs))]
            call("sendMediaGroup", files=files, chat_id=chat_id(), media=media)
        msg = call("sendVideo", files={"video": stack.enter_context(open(v["preview"], "rb"))}, chat_id=chat_id(),
                   caption=caption(v), reply_markup=keyboard(v), supports_streaming=True)
    dbm.update_video(con, vid, tg_message_id=msg["message_id"])


def refresh(con, vid):
    v = _video(con, vid)
    if configured() and v["tg_message_id"]:
        try:
            call("editMessageCaption", chat_id=chat_id(), message_id=v["tg_message_id"], caption=caption(v),
                 reply_markup=keyboard(v))
        except RuntimeError as e:
            if "not modified" not in str(e):
                raise


def ask_channel(ch_name, src_channel_id, title, video_id, video_title):
    text = (f"New Creative Commons source for {ch_name}: {title}\nSample: https://youtu.be/{video_id} ({video_title})\n"
            "Allow clips from this channel? Block it if it re-uploads other people's videos.")
    kb = {"inline_keyboard": [[{"text": "✅ Allow", "callback_data": f"c:{ch_name}:{src_channel_id}:a"},
                               {"text": "🚫 Block", "callback_data": f"c:{ch_name}:{src_channel_id}:b"}]]}
    if configured():
        call("sendMessage", chat_id=chat_id(), text=text, reply_markup=kb, disable_web_page_preview=True)
    else:
        print(f"[Telegram not set up] {text}\n  -> python -m autopilot allow --channel {ch_name} {src_channel_id}")


def approve(con, vid):
    """Approve a pending video (button, email reply or the auto-approve timer): next free slot. Returns its time."""
    v = _video(con, vid)
    ch = load_channel(v["channel"])
    taken = [r["slot"] for r in con.execute(
        "SELECT slot FROM videos WHERE channel=? AND slot IS NOT NULL AND status IN ('approved','uploading','uploaded')",
        (v["channel"],))]
    dbm.update_video(con, vid, status="approved", slot=guards.next_slot(ch, taken, time.time()))
    refresh(con, vid)
    return _when(_video(con, vid))


def on_button(con, data):
    parts = data.split(":")
    if parts[0] == "c" and len(parts) == 4:
        _, ch_name, src_cid, choice = parts
        status = "allowed" if choice == "a" else "blocked"
        con.execute("UPDATE allow SET status=? WHERE channel=? AND src_channel_id=?", (status, ch_name, src_cid))
        con.execute("UPDATE sources SET status=? WHERE channel=? AND src_channel_id=? AND status='waiting_channel'",
                    ("new" if status == "allowed" else "skipped", ch_name, src_cid))
        return f"Channel {status}"
    if parts[0] != "v" or len(parts) < 3:
        return "Unknown button"
    vid, action = int(parts[1]), parts[2]
    v = _video(con, vid)
    if v is None:
        return "Unknown video"
    if action == "rj" and v["status"] in ("pending", "approved"):
        dbm.update_video(con, vid, status="rejected", slot=None)
        result = "Rejected"
    elif v["status"] != "pending":
        return f"Already {v['status']}"
    elif action == "t":
        dbm.update_video(con, vid, title_idx=int(parts[3]), custom_title=None)
        result = "Title chosen"
    elif action == "th":
        dbm.update_video(con, vid, thumb_idx=int(parts[3]))
        result = "Thumbnail chosen"
    elif action == "ed":
        dbm.put(con, "await_title", vid)
        notify(f"Send the new title for #{vid} as a normal message.")
        return "Waiting for your title"
    elif action == "rd":
        dbm.update_video(con, vid, status="redo")
        result = "Will re-render with another song/style"
    elif action == "ok":
        return "Approved - " + approve(con, vid)
    else:
        return "Unknown action"
    refresh(con, vid)
    return result


def status_text(con):
    rows = con.execute("SELECT status, COUNT(*) n FROM videos GROUP BY status").fetchall()
    lines = ["Paused ⏸" if dbm.get(con, "paused") else "Running ▶️",
             "Videos: " + (", ".join(f"{r['status']} {r['n']}" for r in rows) or "none yet")]
    waiting = con.execute("SELECT COUNT(*) FROM sources WHERE status='waiting_channel'").fetchone()[0]
    if waiting:
        lines.append(f"Sources waiting for your channel OK: {waiting}")
    nxt = con.execute("SELECT * FROM videos WHERE status='approved' ORDER BY slot LIMIT 5").fetchall()
    lines += [f"#{v['id']} {_when(v)} - {title_of(v)}" for v in nxt]
    return "\n".join(lines)


def budget_text(con):
    daily, monthly = brain.caps()
    total = float(os.environ.get("AUTOPILOT_TOTAL_BUDGET", "100"))
    d, m = brain.spent(con, 24), brain.spent(con, 720)
    all_time = con.execute("SELECT COALESCE(SUM(cost), 0) FROM spend").fetchone()[0]
    left = max(total - all_time, 0)
    pace = m / 30 if m > 0 else 0
    runway = f"about {left / pace:.0f} more days at the last 30 days' pace" if pace else "no spend yet"
    return (f"Last 24 h: ${d:.2f} of ${daily:.2f}\nLast 30 days: ${m:.2f} of ${monthly:.2f}\n"
            f"Total so far: ${all_time:.2f} of ${total:.0f} - {runway}\n"
            "(Claude is billed; Gemini's free tier and local Ollama count $0.)")


def on_command(con, text):
    cmd, *args = text.split()
    cmd = cmd.split("@")[0].lower()
    if cmd == "/status":
        reply = status_text(con)
    elif cmd == "/budget":
        reply = budget_text(con)
    elif cmd == "/pause":
        dbm.put(con, "paused", True)
        reply = "Paused. Nothing new is found, rendered or uploaded until /resume."
    elif cmd == "/resume":
        dbm.put(con, "paused", None)
        reply = "Running again."
    elif cmd == "/skip" and args and args[0].lstrip("#").isdigit():
        vid = int(args[0].lstrip("#"))
        dbm.update_video(con, vid, status="rejected", slot=None)
        refresh(con, vid)
        reply = f"#{vid} dropped."
    elif cmd == "/ideas":
        ideas = [i for k in con.execute("SELECT key FROM kv WHERE key LIKE 'ideas:%'") for i in dbm.get(con, k["key"], [])]
        reply = "\n".join(f"• {i}" for i in ideas) or "No ideas yet - they come with the weekly review."
    else:
        reply = HELP
    notify(reply)
    return reply


def handle(con, upd):
    cq = upd.get("callback_query")
    msg = (cq or {}).get("message") or upd.get("message") or {}
    if msg.get("chat", {}).get("id") != chat_id():
        return "ignored"  # someone else found the bot
    if cq:
        result = on_button(con, cq.get("data", ""))
        with contextlib.suppress(Exception):
            call("answerCallbackQuery", callback_query_id=cq["id"], text=result[:190])
        return result
    text = (msg.get("text") or "").strip()
    if text.startswith("/"):
        return on_command(con, text)
    vid = dbm.get(con, "await_title")
    if vid and text:
        dbm.update_video(con, vid, custom_title=guards.clean_title(text))
        dbm.put(con, "await_title", None)
        refresh(con, vid)
        return "Title set"
    return "noop"


def run_forever(con):
    offset = dbm.get(con, "tg_offset", 0)
    print("Bot running.")
    while True:
        try:
            updates = call("getUpdates", offset=offset, timeout=50, allowed_updates=["message", "callback_query"])
        except Exception as e:
            print("getUpdates failed:", e)
            time.sleep(10)
            continue
        for upd in updates:
            offset = upd["update_id"] + 1
            dbm.put(con, "tg_offset", offset)
            try:
                handle(con, upd)
            except Exception as e:
                notify(f"Bot error: {e}")
