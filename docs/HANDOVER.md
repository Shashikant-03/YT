# Handover: Claude + Gemini, direct YouTube uploads, Oracle deployment

Branch `feature/gemini-direct-youtube-deployment`. Status on 2026-11-30: **code done and tested on a laptop; not deployed.** Deployment needs an Oracle VM and the account logins listed at the end.

## Architecture

```
            Oracle VM (Ubuntu 24.04, ARM) - systemd only, no open ports besides SSH
 ┌──────────────────────────────────────────────────────────────────────────────┐
 │ timers (Persistent=true: missed runs catch up after a reboot)                │
 │  find 3h ─ run 1h ─ upload 5min ─ stats ─ review ─ comments ─ songs ─ maint  │
 │      │ each: autopilot@<channel>_<job>.service (oneshot) + a per-job lock    │
 │      ▼                                                                       │
 │  autopilot (Python) ── data/autopilot.db (SQLite, WAL) ── data/<ch>/videos   │
 │      │   brain.py: AI_ORDER = claude → gemini → ollama (each if configured)  │
 │      │   render: ffmpeg, Kokoro voice, Whisper captions, YAMNet audio check  │
 │  autopilot-bot.service (Restart=always): Telegram, obeys TELEGRAM_CHAT_ID    │
 └──────┬───────────────┬───────────────┬──────────────┬─────────────┬─────────┘
        │               │               │              │             │
   Anthropic API   Gemini API     YouTube Data API   Drive/Gmail   Pexels, ccMixter,
   (optional)      (free tier)    (upload, captions, (backup,      Kaggle, Google
                                   thumbnails, stats) previews)    Trends RSS
```

Flow per video: trends → find CC/own/Pexels footage → analyse → AI plan → render Short/long → guards (licence, 7-second rule, repetition, credits) → preview (Telegram/email) → approval → upload at the next IST slot → captions, thumbnail, translations → stats → weekly review.

## What changed from the original

| Area | Before | Now |
|---|---|---|
| AI | Claude only (`ANTHROPIC_API_KEY` required) | `brain.py` provider chain: Claude first if its key is set (Batch API, half price, original caps), then Gemini (`gemini-3.8-flash`, free tier), then optional local Ollama. Errors, outages or a reached cap pass the job to the next one. All prompts, schemas and callers unchanged. |
| Gemini specifics | - | Official `google-genai` SDK; JSON-schema output; thinking level from each job's effort; retries with backoff on 429/5xx; 10-min timeout. Free tier counts $0 and has no Google Search (Google doesn't offer it there), so research uses only the trend data; `GEMINI_TIER=paid` enables search and pricing. |
| Failure handling | Batch errors crashed or dropped jobs | Rate limits, outages and network errors leave the remaining jobs for the next run and send a message; an invalid request is dropped like a failed batch item; Claude batch results that can't be fetched are retried next run. |
| Uploads | Zapier by default | Official YouTube Data API by default (resumable upload, thumbnail, captions, playlists, synthetic-media flag). Zapier kept as an option. |
| Privacy | Public | `"youtube_privacy": "private"` by default; `public` only after the API audit. |
| Duplicates | - | An upload that didn't finish cleanly is looked up on the channel before any retry, so a crash can't upload twice. Each job takes an exclusive lock per channel (`data/locks/`), so a manual run and a timer never overlap. |
| Approval | Auto-approve after 60 min | Manual (mode B) by default: `auto_approve_minutes: null`. A number switches to automatic (mode A). |
| Config | - | `.env.example` (placeholders only), copied to `secrets/env`. |
| CI | - | `.github/workflows/tests.yml`: tests, ruff (syntax/undefined names), secret scan, JSON check. No auto-deploy. |
| Server | - | `setup.sh` installs Ollama only when `OLLAMA_MODEL` is set (listens on 127.0.0.1). |

Modified: `autopilot/brain.py`, `__main__.py`, `pipeline.py`, `youtube.py`, `bot.py`, `extras.py`, `clipper.py`, `aiclips.py`, `channels/*.json`, `requirements.txt`, `deploy/setup.sh`, `README.md`, `SETUP.md`, `docs/privacy.md`, `.gitignore`, tests. New: `.env.example`, `.github/workflows/tests.yml`, `tests/test_upload.py`, this file.

## Environment variables (`secrets/env`, see `.env.example`)

`AI_ORDER`, `ANTHROPIC_API_KEY`, `CLAUDE_MODEL`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_TIER`, `OLLAMA_MODEL`, `OLLAMA_URL`, `AUTOPILOT_DAILY_CAP`, `AUTOPILOT_30D_CAP`, `AUTOPILOT_TOTAL_BUDGET`, `PEXELS_API_KEY`, `KAGGLE_USERNAME`, `KAGGLE_KEY`, `AUTOPILOT_EMAIL`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`. Plus `secrets/client_secret.json` (Google OAuth client) and `secrets/<channel>-token.json` (created by `login`).

## Test report

| Test | How | Result |
|---|---|---|
| Unit tests (72) | pytest, all external services faked | pass |
| Original Claude tests | unchanged from `af1bf61` | pass |
| Gemini request shape | real `google-genai` SDK against a local fake server, all four job types | correct body: system prompt, schema, thinking level, images, Search only on the paid tier; caught and fixed a client-lifetime bug |
| Provider chain | Claude error / cap → Gemini; all rate-limited → job waits; Claude batch + Gemini for what doesn't fit | pass (faked APIs) |
| Duplicate upload, job lock | faked YouTube; real file locks | pass |
| FFmpeg render | static ffmpeg 7, real models; `try --fake-ai` on a generated 90 s video | 1080×1920 H.264/AAC 25 s Short, captions, Kokoro voice, thumbnail; preview waits for approval |
| Songs | `autopilot songs` against ccMixter | 30 CC BY tracks with credits |
| Backup restore | snapshot like `maint`, restore, compare | integrity ok, all row counts equal, no secrets inside |
| CI checks | ruff, secret scan, JSON | pass locally |
| **Not tested** | real Gemini/Claude calls (no keys), Google OAuth, a real YouTube upload, Telegram, email, the Oracle VM, reboot recovery on the VM | need the accounts below |

## Security

- Secrets only in `secrets/` (git-ignored, `chmod 700/600`); deploy copies them with `F600`. CI fails if a key pattern or secret file is committed.
- The bot obeys only `TELEGRAM_CHAT_ID` and never echoes keys; error messages print exception text only (the SDKs keep keys out of it).
- Nothing listens on a public port: the bot long-polls Telegram, Ollama binds to 127.0.0.1, SQLite is a file. Keep Oracle's security list at SSH only.
- Drive backups hold the database only, no keys or tokens.
- Not done: encrypting `secrets/` at rest (file permissions on a single-user VM instead), a separate service user (jobs run as `ubuntu`).

## Costs

$0 with Gemini's free tier, Oracle Always Free, Pexels, ccMixter, Kaggle, Telegram and Google APIs. With a Claude key: about $10–18 a month, hard-capped at $0.70/day and $20/30 days, after which Gemini takes over. `/budget` in Telegram and the daily "alive" message show the spend.

## Backups and recovery

- Daily `maint` (22:45 UTC): consistent SQLite snapshot → Drive folder `autopilot-backup` (`autopilot-<channel>.db`, replaced each day; Drive keeps old versions).
- Restore: `sudo systemctl stop 'autopilot-*'`, download the file from Drive, copy it to `~/yt-autopilot/data/autopilot.db`, `sudo systemctl start autopilot-bot.service`, `sh deploy/setup.sh` (re-enables timers), `python -m autopilot doctor`.
- Reboot: timers are enabled and `Persistent=true`; the bot has `Restart=always`. Crash mid-job: the next timer run repeats it (AI replies are kept until rendered; uploads are checked before retrying). AI outage or quota: jobs wait for the next run. YouTube upload failure: retried every 5 min with a Telegram message.

## Daily operation

Telegram: `/status`, `/budget`, `/ideas`, `/pause`, `/resume`, `/skip N`, approve buttons on each preview. Server: `python -m autopilot doctor`, `systemctl list-timers 'autopilot-*'`, `journalctl -u 'autopilot@gaming_run' -n 50`.

## Not built, and why

- **Docker**: the repo already uses systemd for restarts, boot start and schedules; Docker would add a layer without a gain on one VM.
- **Web dashboard**: none existed; Telegram `/status`, `/budget` and the daily message cover it without exposing a port.
- **Timers in IST**: they are written in UTC but fire at the documented IST times; upload slots and "today" already use Asia/Kolkata.

## Needed from the owner to deploy

1. Oracle Cloud account and an A1.Flex VM (card and identity check: owner only) → `ubuntu@<IP>`.
2. Free Gemini key; optional Claude key; Pexels key; Telegram bot token + chat id and/or `AUTOPILOT_EMAIL`.
3. Google Cloud OAuth client JSON, then one browser login: `python -m autopilot login`.
4. YouTube API audit form (SETUP Part 10); until it passes, uploads stay private.
5. Then: `sh deploy/deploy.sh ubuntu@<IP>` from a home network, `doctor` all ✅, one private upload checked in YouTube Studio, one reboot test.
