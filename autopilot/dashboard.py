"""Web dashboard: status, schedule, videos with Approve / Skip, new source channels, AI spend, disk, backups, events.
Everything Telegram does for approvals works here too, so Telegram is optional.
Listens on 127.0.0.1 only: no public port. Open it through SSH from your laptop:
    ssh -N -L 8080:127.0.0.1:8080 ubuntu@<server IP>     then browse http://localhost:8080"""
import html
import json
import os
import secrets
import shutil
import subprocess
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from . import bot, brain
from . import db as dbm
from .config import DATA

TOKEN = secrets.token_urlsafe(16)  # in every form: another website can't read this page, so it can't post to it
MEDIA = {"preview": "preview", "video": "file"}
CSS = """
:root{--bg:#f6f7f9;--card:#fff;--text:#1d2330;--muted:#5f6b7a;--line:#e3e6eb;--accent:#2563eb;--ok:#15803d;--bad:#b91c1c;--warn:#a16207}
@media (prefers-color-scheme:dark){:root{--bg:#0f1318;--card:#171c23;--text:#e6e9ee;--muted:#98a2b3;--line:#262d37;--accent:#60a5fa;--ok:#4ade80;--bad:#f87171;--warn:#facc15}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.45 system-ui,sans-serif}
main{max-width:1200px;margin:0 auto;padding:16px}h1{font-size:20px;margin:4px 0 12px}h2{font-size:15px;margin:0 0 8px}
.grid{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(260px,1fr))}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin-bottom:12px;overflow-x:auto}
pre{margin:0;white-space:pre-wrap;font:12px/1.4 ui-monospace,monospace;color:var(--text)}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:6px 8px;border-top:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-weight:600;border-top:0}.muted{color:var(--muted)}.ok{color:var(--ok)}.bad{color:var(--bad)}.warn{color:var(--warn)}
button{font:inherit;padding:4px 10px;border-radius:6px;border:1px solid var(--line);background:var(--card);color:var(--text);cursor:pointer}
button.primary{background:var(--accent);border-color:var(--accent);color:#fff}form{display:inline}
video,img.thumb{max-width:180px;border-radius:6px;display:block;margin-bottom:6px}.msg{padding:8px 12px;border-radius:8px;background:var(--card);border:1px solid var(--accent);margin-bottom:12px}
a{color:var(--accent)}"""


def esc(x):
    return html.escape("" if x is None else str(x))


def when(ts):
    return datetime.fromtimestamp(ts).astimezone().strftime("%d %b %H:%M") if ts else ""


def systemctl(*args):
    try:
        out = subprocess.run(["systemctl", *args, "--no-pager"], capture_output=True, text=True, timeout=10)
        return (out.stdout or out.stderr).strip() or "(none)"
    except Exception as e:  # e.g. the laptop, where the jobs don't run under systemd
        return f"(systemd not available here: {e})"


def button(data, label, primary=False):
    return (f'<form method="post" action="/action"><input type="hidden" name="token" value="{TOKEN}">'
            f'<input type="hidden" name="data" value="{esc(data)}">'
            f'<button{" class=primary" if primary else ""}>{esc(label)}</button></form> ')


def video_row(v):
    plan = json.loads(v["plan"] or "{}")
    titles = plan.get("titles") or []
    title = v["custom_title"] or (titles[v["title_idx"] or 0] if titles else "")
    status_cls = {"uploaded": "ok", "failed": "bad", "rejected": "muted", "pending": "warn"}.get(v["status"], "")
    media = ""
    if v["status"] == "pending":
        thumbs = json.loads(v["thumbs"] or "[]")
        if v["preview"] or v["file"]:
            media += f'<video controls preload="none" src="/media?v={v["id"]}&f={"preview" if v["preview"] else "video"}"></video>'
        if thumbs and thumbs[v["thumb_idx"] or 0]:
            media += f'<img class="thumb" src="/media?v={v["id"]}&f=thumb" alt="thumbnail">'
    actions = ""
    if v["status"] == "pending":
        actions = button(f"v:{v['id']}:ok", "Approve", True) + button(f"v:{v['id']}:rj", "Skip") + button(f"v:{v['id']}:rd", "Redo")
        if len(titles) > 1:
            actions += "<div class=muted>Title: " + "".join(
                button(f"v:{v['id']}:t:{i}", "ABC"[i] if i < 3 else str(i)) for i in range(min(len(titles), 3))) + "</div>"
            actions += "".join(f'<div class=muted>{"ABC"[i]}: {esc(t)}</div>' for i, t in enumerate(titles[:3]))
    elif v["status"] == "approved":
        actions = button(f"v:{v['id']}:rj", "Cancel")
    link = f'<a href="https://youtu.be/{esc(v["yt_id"])}" target="_blank" rel="noopener">YouTube</a>' if v["yt_id"] else ""
    return (f"<tr><td>#{v['id']}<div class=muted>{esc(v['channel'])} · {esc(v['kind'])}</div></td>"
            f"<td><b>{esc(title)}</b>{media and '<div>' + media + '</div>'}</td>"
            f"<td class={status_cls}>{esc(v['status'])}<div class=muted>{esc(when(v['slot']))}</div>{link}"
            f"{'<div class=bad>' + esc(v['error']) + '</div>' if v['error'] else ''}</td><td>{actions}</td></tr>")


def page(con, msg=""):
    paused = dbm.get(con, "paused")
    order = brain.order()
    free = shutil.disk_usage(DATA).free / 1e9
    backups = {r["key"][12:]: dbm.get(con, r["key"]) for r in con.execute("SELECT key FROM kv WHERE key LIKE 'last_backup:%'")}
    last_up = con.execute("SELECT MAX(COALESCE(updated, created)) FROM videos WHERE status='uploaded'").fetchone()[0]
    counts = dict(con.execute("SELECT status, COUNT(*) FROM videos GROUP BY status").fetchall())
    spend = con.execute("SELECT COALESCE(model, '?'), COUNT(*), COALESCE(SUM(input_tokens),0), COALESCE(SUM(output_tokens),0), "
                        "SUM(cost) FROM spend WHERE ts > ? AND job != 'reserve' GROUP BY model ORDER BY 5 DESC",
                        (time.time() - 30 * 86400,)).fetchall()
    videos = con.execute("SELECT * FROM videos ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'approved' THEN 1 ELSE 2 END, "
                         "id DESC LIMIT 60").fetchall()
    waiting = con.execute("SELECT channel, src_channel_id, MAX(src_channel_title) AS title, COUNT(*) AS n FROM sources "
                          "WHERE status='waiting_channel' GROUP BY channel, src_channel_id").fetchall()
    events = con.execute("SELECT ts, text FROM events ORDER BY ts DESC LIMIT 40").fetchall()

    def stat(label, value, cls=""):
        return f"<div><div class=muted>{esc(label)}</div><div class='{cls}'><b>{esc(value)}</b></div></div>"

    overview = "".join([
        stat("Automation", "Paused" if paused else "Running", "warn" if paused else "ok"),
        stat("AI order", " → ".join(order) or "none configured", "" if order else "bad"),
        stat("Telegram", "on" if bot.configured() else "off (use this page)"),
        stat("Waiting for you", counts.get("pending", 0), "warn" if counts.get("pending") else ""),
        stat("Queued to upload", counts.get("approved", 0)),
        stat("Uploaded", counts.get("uploaded", 0), "ok"),
        stat("Failed", counts.get("failed", 0), "bad" if counts.get("failed") else ""),
        stat("Disk free", f"{free:.0f} GB", "bad" if free < 15 else ""),
        stat("Last upload", when(last_up) or "never"),
        stat("Last backup", ", ".join(f"{k} {when(t)}" for k, t in backups.items()) or "never", "" if backups else "warn"),
    ])
    pause = button("resume", "Resume", True) if paused else button("pause", "Pause new work")
    spend_rows = "".join(f"<tr><td>{esc(m)}</td><td>{n}</td><td>{ti:,}</td><td>{to:,}</td><td>${c or 0:.2f}</td></tr>"
                         for m, n, ti, to, c in spend) or "<tr><td colspan=5 class=muted>No AI calls in the last 30 days</td></tr>"
    channel_rows = "".join(
        f"<tr><td>{esc(w['title'] or w['src_channel_id'])}<div class=muted>{esc(w['channel'])} · {w['n']} video(s)</div></td><td>"
        + button(f"c:{w['channel']}:{w['src_channel_id']}:a", "Allow", True) + button(f"c:{w['channel']}:{w['src_channel_id']}:b", "Block")
        + "</td></tr>" for w in waiting)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="120"><title>YT Autopilot</title><style>{CSS}</style></head><body><main>
<h1>YT Autopilot <span class=muted style="font-size:13px;font-weight:400">updated {esc(datetime.now().astimezone().strftime('%d %b %H:%M:%S'))} · refreshes every 2 min</span></h1>
{f'<div class=msg>{esc(msg)}</div>' if msg else ''}
<section><div class=grid>{overview}</div><div style="margin-top:10px">{pause}</div></section>
<section><h2>Videos</h2><table><tr><th>#</th><th>Title</th><th>Status</th><th></th></tr>
{''.join(video_row(v) for v in videos) or '<tr><td colspan=4 class=muted>No videos yet</td></tr>'}</table></section>
{f'<section><h2>New source channels waiting for your OK</h2><table>{channel_rows}</table></section>' if waiting else ''}
<div class=grid>
<section><h2>Queue and next uploads</h2><pre>{esc(bot.status_text(con))}</pre></section>
<section><h2>AI spend</h2><pre>{esc(bot.budget_text(con))}</pre></section>
</div>
<section><h2>AI calls, last 30 days</h2><table><tr><th>Model</th><th>Calls</th><th>Input tokens</th><th>Output tokens</th><th>Cost</th></tr>{spend_rows}</table></section>
<section><h2>Recent events</h2><table>{''.join(f"<tr><td class=muted style='white-space:nowrap'>{esc(when(e['ts']))}</td><td><pre>{esc(e['text'])}</pre></td></tr>" for e in events) or '<tr><td class=muted>Nothing yet</td></tr>'}</table></section>
<section><h2>Schedule (next runs)</h2><pre>{esc(systemctl('list-timers', 'autopilot-*'))}</pre></section>
<div class=grid>
<section><h2>Running now</h2><pre>{esc(systemctl('list-units', 'autopilot@*', 'autopilot-bot.service', '--state=activating,active', '--no-legend', '--plain'))}</pre></section>
<section><h2>Failed services</h2><pre>{esc(systemctl('list-units', 'autopilot*', '--state=failed', '--no-legend', '--plain'))}</pre></section>
</div></main></body></html>"""


def media_path(con, vid, kind):
    """A video's preview, file or thumbnail, only from inside the data folder."""
    v = con.execute("SELECT file, preview, thumbs, thumb_idx FROM videos WHERE id=?", (vid,)).fetchone()
    if not v:
        return None
    raw = json.loads(v["thumbs"] or "[]")[v["thumb_idx"] or 0] if kind == "thumb" and v["thumbs"] else v[MEDIA.get(kind, "")] if kind in MEDIA else None
    if not raw:
        return None
    p = Path(raw).resolve()
    return p if p.is_file() and p.is_relative_to(DATA.resolve()) else None


def act(con, data):
    if data == "pause":
        dbm.put(con, "paused", True)
        return "Paused: no new finds, renders, uploads or comment replies until you resume."
    if data == "resume":
        dbm.put(con, "paused", None)
        return "Resumed."
    if data.startswith(("v:", "c:")):
        return bot.on_button(con, data)
    return "Unknown action"


class Handler(BaseHTTPRequestHandler):
    def _local(self):
        # only reachable through the SSH tunnel; the Host check also stops DNS-rebinding pages from reading it
        host = urlsplit("//" + (self.headers.get("Host") or "")).hostname
        if host not in ("localhost", "127.0.0.1"):
            self.send_error(403, "Open the dashboard at http://localhost:<port> through an SSH tunnel")
            return False
        return True

    def _send(self, code, body, ctype="text/html; charset=utf-8", extra=()):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cache-Control", "no-store")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._local():
            return
        url = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        con = dbm.connect()
        try:
            if url.path == "/":
                self._send(200, page(con, q.get("msg", "")).encode())
            elif url.path == "/media" and q.get("v", "").isdigit():
                p = media_path(con, int(q["v"]), q.get("f", ""))
                if not p:
                    self.send_error(404)
                    return
                ctype = "image/jpeg" if p.suffix.lower() in (".jpg", ".jpeg") else "image/png" if p.suffix.lower() == ".png" else "video/mp4"
                self._send(200, p.read_bytes(), ctype)  # shortcut: whole file in memory; previews are small, use ranges if that changes
            else:
                self.send_error(404)
        finally:
            con.close()

    def do_POST(self):
        if not self._local():
            return
        length = int(self.headers.get("Content-Length") or 0)
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(min(length, 10_000)).decode()).items()}
        if self.path != "/action" or not secrets.compare_digest(form.get("token", ""), TOKEN):
            self.send_error(403, "Reload the dashboard and try again")
            return
        con = dbm.connect()
        try:
            msg = act(con, form.get("data", ""))
        except Exception as e:
            msg = f"Failed: {e}"
        finally:
            con.close()
        self._send(303, b"", extra=[("Location", "/?msg=" + quote(msg))])

    def log_message(self, fmt, *args):
        pass  # no access log: the journal keeps only what the jobs say


def serve(port=None):
    port = int(port or os.environ.get("AUTOPILOT_DASHBOARD_PORT", "8080"))
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Dashboard on http://127.0.0.1:{port} (open it through: ssh -N -L {port}:127.0.0.1:{port} ubuntu@<server>)")
    srv.serve_forever()
