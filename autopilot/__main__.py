import argparse
import fcntl
import os
import re
import shutil
import sys
import traceback
from pathlib import Path

from . import aiclips, bot, brain, clipper, dashboard, extras, mail, pipeline, render, songs, source, stock, youtube
from . import db as dbm
from .config import DATA, FFMPEG, MODELS, ROOT, channel, load_env, workdir


def try_one(ch, con, target, now, fake):
    """Test the whole chain on one video: a local file (yours) or a Creative Commons YouTube URL."""
    m = re.search(r"(?:v=|youtu\.be/|shorts/)([\w-]{11})", target)
    if m:
        try:
            path, info = source.download(m.group(1), workdir(ch, "sources"), require_cc=True)
        except source.NotCreativeCommons as e:
            sys.exit(f"Refused: {target} is not Creative Commons licensed (YouTube says: {e}). Nothing was downloaded.")
        sid, license = m.group(1), "creativeCommon"
        title, owner = info.get("title") or sid, info.get("channel") or info.get("uploader") or "YouTube creator"
    else:
        path = str(Path(target).resolve())
        sid, title, owner, license = f"own_{Path(path).stem}"[:60], Path(path).stem, ch["title"], "own"
    con.execute("DELETE FROM sources WHERE id=?", (sid,))
    pipeline._insert_source(con, ch, sid, None, owner, title, license, clipper.probe(path)["duration"], "downloaded", path=path)
    pipeline.run(ch, con, now=now, fake=fake, only=[sid])
    for v in con.execute("SELECT id, kind, status, file, error FROM videos WHERE source_ids LIKE ?", (f'%"{sid}"%',)):
        print(f"#{v['id']} {v['kind']} {v['status']} {v['file'] or v['error']}")


LOCK_AS = {"try": "run", "bestof": "review"}  # these do the same work, so they share a lock
UNLOCKED = {"login", "doctor", "allow", "campaign"}


def lock(ch, cmd):
    """An exclusive lock per channel and job (one for the bot), held until the process exits, so a timer and a
    manual run never do the same job twice at once. None if another process holds it."""
    name = cmd if cmd in ("bot", "dashboard") else f"{ch['name']}-{LOCK_AS.get(cmd, cmd)}"
    (DATA / "locks").mkdir(parents=True, exist_ok=True)
    f = open(DATA / "locks" / f"{name}.lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    return f


def doctor(ch, con):
    ok = True

    def check(name, fn):
        nonlocal ok
        try:
            print(f"✅ {name}: {fn() or 'ok'}")
        except Exception as e:
            ok = False
            print(f"❌ {name}: {e}")

    def ffmpeg():
        out = clipper.run([FFMPEG, "-hide_banner", "-filters"]).stdout.decode()
        missing = [f for f in ("subtitles", "scdet", "loudnorm", "sidechaincompress") if f" {f} " not in out]
        if missing:
            raise RuntimeError(f"ffmpeg lacks {missing}")
        return FFMPEG

    def models():
        need = ["yamnet.tflite", "kokoro-v1.0.int8.onnx", "voices-v1.0.bin"]
        missing = [n for n in need if not (MODELS / n).exists()]
        if missing:
            raise RuntimeError(f"missing {missing} - run deploy/get-models.sh")

    def fonts():
        missing = [f for f in render.FONT_FILES.values() if not (Path(render.FONTS) / f).exists()]
        if missing:
            raise RuntimeError(f"missing {missing} in {render.FONTS}")

    def music():
        n = len(render.songs())
        if not n:
            raise RuntimeError("no songs yet - run: python -m autopilot songs")
        return f"{n} tracks"

    def optional(name, ready, how):
        print(f"{'✅' if ready else '⚪'} {name}: {'ok' if ready else 'not set up - ' + how}")

    probe_req = {"model": brain.MODEL, "max_tokens": 500, "messages": [{"role": "user", "content": "Reply with ok = true."}],
                 "output_config": {"effort": "medium", "format": {"type": "json_schema", "schema": brain._obj({"ok": brain.B})}}}

    def probe(p):
        if p == "claude":
            return brain.client().models.retrieve(brain.claude_model()).id
        # one real call in the shape the jobs use (JSON schema, thinking level), so a bad model or config shows here
        reply = getattr(brain, f"_call_{p}")(con, ch["name"], "doctor", probe_req)
        if not reply or reply.get("ok") is not True:
            raise RuntimeError(f"unexpected reply {reply!r}")
        if p == "gemini":
            return brain.gemini_model() + (" (paid tier: priced, capped)" if brain.gemini_paid() else " (free tier: $0)")
        return os.environ["OLLAMA_MODEL"]

    def disk():
        free = shutil.disk_usage(ROOT).free / 1e9
        if free < 10:
            raise RuntimeError(f"only {free:.0f} GB free")
        return f"{free:.0f} GB free"

    check("ffmpeg", ffmpeg)
    check("models", models)
    check("fonts", fonts)
    check("music", music)
    if brain.order():
        print("ℹ️  AI order: " + " → ".join(brain.order()) + " (the next one takes over on errors or a spend cap)")
        for name in brain.order():
            check(f"AI {name}", lambda name=name: probe(name))
    else:
        ok = False
        print("❌ AI: set ANTHROPIC_API_KEY (Claude), GEMINI_API_KEY (free Gemini) or OLLAMA_MODEL in secrets/env")
    check("Google login", lambda: youtube.channel_totals(ch))
    if bot.configured():
        check("Telegram", lambda: "@" + bot.call("getMe")["username"])
    else:
        optional("Telegram", False, "previews go by email only")
    optional("Email approval", bool(mail.recipient(ch)), "set AUTOPILOT_EMAIL in secrets/env")
    if not bot.configured() and not mail.recipient(ch):
        if ch.get("auto_approve_minutes") is not None:
            ok = False
            print("❌ Previews: automatic mode with no Telegram or email means videos go out unseen")
        else:
            print("ℹ️  Previews: no Telegram or email; approve each video in the dashboard")
    optional("Pexels (stock footage for any trend)", stock.ready(), "set PEXELS_API_KEY")
    optional("Kaggle (weekly AI songs)", songs.kaggle_ready(), "set KAGGLE_USERNAME and KAGGLE_KEY")
    check("disk", disk)
    check("upload mode", lambda: f"{ch['upload_via']}, {ch.get('youtube_privacy', 'private')}" + (
        " (public works only once YouTube's API audit passed)" if ch.get("youtube_privacy") == "public" else ""))
    print("ℹ️  Approval: " + (f"automatic after {ch['auto_approve_minutes']} min (mode A)" if ch.get("auto_approve_minutes") is not None
                             else "manual, every video waits for your OK (mode B)"))
    print("\n" + bot.budget_text(con) + "\n\n" + bot.status_text(con))
    return ok


def main():
    load_env()
    try:  # use the system's certificates (the office network re-signs TLS; harmless elsewhere)
        import truststore

        truststore.inject_into_ssl()
    except ImportError:
        pass
    p = argparse.ArgumentParser(prog="autopilot", description="YouTube clip autopilot")
    p.add_argument("--channel", default=os.environ.get("AUTOPILOT_CHANNEL", "gaming"))
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login", help="one-time Google login (needs a browser)")
    sub.add_parser("find", help="search Creative Commons sources, ask about new channels, download")
    r = sub.add_parser("run", help="analyse sources, plan with the AI, render, send previews")
    r.add_argument("--now", action="store_true", help="call the AI immediately instead of Claude's half-price Batch API")
    r.add_argument("--fake-ai", action="store_true", help="no AI calls: fixed test plan")
    t = sub.add_parser("try", help="test on one local file or Creative Commons YouTube URL")
    t.add_argument("target")
    t.add_argument("--fake-ai", action="store_true")
    sub.add_parser("upload", help="upload approved videos that are due")
    sub.add_parser("bot", help="run the Telegram bot (long-running)")
    sub.add_parser("dashboard", help="web dashboard on 127.0.0.1 (long-running; open it through an SSH tunnel)")
    sub.add_parser("stats", help="daily: pull YouTube Analytics, then the trend radar")
    rv = sub.add_parser("review", help="weekly: AI review -> strategy.json + ideas + report, then best-of-the-week")
    rv.add_argument("--now", action="store_true")
    sub.add_parser("trends", help="trend radar only")
    sub.add_parser("bestof", help="best-of-the-week video only")
    sub.add_parser("comments", help="queue replies to new comments")
    sub.add_parser("maint", help="daily: Drive backup, cleanup, heartbeat")
    sub.add_parser("songs", help="daily: top up CC BY songs (ccMixter); weekly AI songs + AI clips on Kaggle")
    c = sub.add_parser("campaign", help="a paid clipping campaign: download its videos to clip and post")
    c.add_argument("name")
    c.add_argument("urls", nargs="+", help="the campaign's video links (YouTube, Google Drive, ...)")
    c.add_argument("--rules", default="", help="text the campaign wants in every description")
    c.add_argument("--hashtags", default="", help="e.g. '#brand #ad'")
    a = sub.add_parser("allow", help="allow a source channel (optionally with written permission)")
    a.add_argument("src_channel_id")
    a.add_argument("--permission", help="note of the creator's written OK, e.g. 'email 2026-11-20'")
    sub.add_parser("doctor", help="check the setup")
    args = p.parse_args()

    ch, con = channel(args.channel), dbm.connect()
    held = None if args.cmd in UNLOCKED else lock(ch, args.cmd)
    if args.cmd not in UNLOCKED and not held:
        print(f"'{args.cmd}' is already running for {ch['name']} - skipped.")
        return
    if args.cmd in ("find", "run", "upload", "comments") and pipeline.paused(con):
        print("Paused (Telegram /resume to restart).")
        return
    try:
        if args.cmd == "login":
            print("Saved", youtube.login(ch))
        elif args.cmd == "find":
            pipeline.find(ch, con)
        elif args.cmd == "run":
            pipeline.run(ch, con, now=args.now, fake=args.fake_ai)
        elif args.cmd == "try":
            try_one(ch, con, args.target, now=not args.fake_ai, fake=args.fake_ai)
        elif args.cmd == "upload":
            pipeline.upload(ch, con)
        elif args.cmd == "bot":
            bot.run_forever(con)
        elif args.cmd == "dashboard":
            dashboard.serve()
        elif args.cmd == "stats":
            print(pipeline.stats(ch, con))
            extras.trends(ch, con)
        elif args.cmd == "review":
            pipeline.review(ch, con, now=args.now)
            extras.bestof(ch, con)
        elif args.cmd == "trends":
            print(extras.trends(ch, con))
        elif args.cmd == "bestof":
            print(extras.bestof(ch, con))
        elif args.cmd == "comments":
            print(extras.comments(ch, con))
        elif args.cmd == "maint":
            extras.maint(ch, con)
        elif args.cmd == "songs":
            print(f"{songs.refresh(ch, con)} new CC songs; library has {len(render.songs())} tracks")
            aiclips.refresh(ch, con)
        elif args.cmd == "campaign":
            print("Added:", pipeline.add_campaign(ch, con, args.name, args.urls, args.rules, args.hashtags))
        elif args.cmd == "allow":
            pipeline.allow_channel(ch, con, args.src_channel_id, args.permission)
        elif args.cmd == "doctor":
            sys.exit(0 if doctor(ch, con) else 1)
    except Exception as e:
        traceback.print_exc()
        bot.notify(f"autopilot {args.cmd} ({ch['name']}) failed: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
