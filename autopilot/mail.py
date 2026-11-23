"""Approval by email (Gmail of the channel's Google account) - an alternative to Telegram.
Each preview arrives as an email with a Drive link. Reply NO to cancel, A/B/C to pick a title,
"title: ..." for your own, YES to post at the next slot. No reply = it goes live by itself."""
import base64
import json
import os
from email.message import EmailMessage

from . import bot, guards, youtube
from . import db as dbm


def recipient(ch):
    return os.environ.get("AUTOPILOT_EMAIL") or ch.get("approval_email", "")


def _send(ch, to, subject, body, attachment=None):
    msg = EmailMessage()
    msg["To"], msg["Subject"] = to, subject
    msg.set_content(body)
    if attachment:
        with open(attachment, "rb") as f:
            msg.add_attachment(f.read(), maintype="image", subtype="jpeg", filename="thumbnail.jpg")
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    return youtube.svc(ch, "gmail", "v1").users().messages().send(userId="me", body={"raw": raw}).execute()


def send_text(ch, subject, text):
    if recipient(ch):
        _send(ch, recipient(ch), subject, text)


def send_preview(ch, con, vid):
    from googleapiclient.http import MediaFileUpload

    v = con.execute("SELECT * FROM videos WHERE id=?", (vid,)).fetchone()
    drive = youtube.svc(ch, "drive", "v3")
    f = drive.files().create(body={"name": f"#{vid} preview.mp4", "parents": [youtube._folder(ch, con, drive, "previews")]},
                             media_body=MediaFileUpload(v["preview"], mimetype="video/mp4", resumable=True),
                             fields="id,webViewLink").execute()
    body = (f"{bot.caption(v)}\n\nWatch: {f['webViewLink']}\n\n"
            "Reply with one word:\n  NO  - don't post it\n  A / B / C  - use that title\n"
            "  title: your own title\n  YES - post at the next slot\nNo reply = it goes live by itself.")
    thumbs = json.loads(v["thumbs"] or "[]")
    sent = _send(ch, recipient(ch), f"[autopilot #{vid}] {bot.title_of(v)}", body, thumbs[0] if thumbs else None)
    dbm.put(con, f"mail:{vid}", {"thread": sent["threadId"], "drive": f["id"], "seen": [sent["id"]]})


def _text(message):
    """Plain text of a Gmail API message (first text/plain part), else its snippet."""
    stack = [message.get("payload", {})]
    while stack:
        part = stack.pop()
        if part.get("mimeType") == "text/plain" and part.get("body", {}).get("data"):
            return base64.urlsafe_b64decode(part["body"]["data"]).decode("utf-8", "replace")
        stack += part.get("parts", [])
    return message.get("snippet", "")


def poll(ch, con):
    """Apply email replies to pending previews; delete Drive previews once a video is decided."""
    gmail = None
    for row in con.execute("SELECT key FROM kv WHERE key LIKE 'mail:%'").fetchall():
        vid, meta = int(row["key"][5:]), dbm.get(con, row["key"])
        v = con.execute("SELECT * FROM videos WHERE id=?", (vid,)).fetchone()
        if v is None or v["channel"] != ch["name"]:
            continue
        if v["status"] != "pending":
            youtube.drive_delete(ch, meta["drive"])
            dbm.put(con, row["key"], None)
            continue
        gmail = gmail or youtube.svc(ch, "gmail", "v1")
        thread = gmail.users().threads().get(userId="me", id=meta["thread"], format="full").execute()
        for m in thread.get("messages", []):
            if m["id"] in meta["seen"]:
                continue
            meta["seen"].append(m["id"])
            apply_reply(con, vid, _text(m))
        dbm.put(con, row["key"], meta)


def apply_reply(con, vid, text):
    action, arg = guards.mail_command(text)
    if action == "reject":
        dbm.update_video(con, vid, status="rejected", slot=None)
        bot.refresh(con, vid)
    elif action == "approve":
        bot.approve(con, vid)
    elif action == "title":
        dbm.update_video(con, vid, title_idx=arg, custom_title=None)
        bot.refresh(con, vid)
    elif action == "custom" and arg:
        dbm.update_video(con, vid, custom_title=arg)
        bot.refresh(con, vid)
    return action
