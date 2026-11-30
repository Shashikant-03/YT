# Handover: Claude + Gemini, direct YouTube uploads, dashboard, self-updating server

Status on 2026-11-30: **code done, tested on a laptop and on GitHub Actions, merged to `main`; not deployed.** Deployment needs an Oracle VM and the account logins listed at the end.

## Architecture

```
            Oracle VM (Ubuntu 24.04, ARM) - systemd only, no open ports besides SSH
 ┌──────────────────────────────────────────────────────────────────────────────┐
 │ timers, Asia/Kolkata (Persistent=true: missed runs catch up after a reboot)  │
 │  find 3h ─ run 1h ─ upload 5min ─ stats ─ review ─ comments ─ songs ─ maint  │
 │  update 1h: git main from GitHub, only commits whose check passed            │
 │      │ each: autopilot@<channel>_<job>.service (oneshot) + a per-job lock    │
 │      ▼                                                                       │
 │  autopilot (Python) ── data/autopilot.db (SQLite, WAL) ── data/<ch>/videos   │
 │      │   brain.py: AI_ORDER = claude → gemini → ollama (each if configured)  │
 │      │   render: ffmpeg, Kokoro voice, Whisper captions, YAMNet audio check  │
 │  autopilot-dashboard.service (Restart=always): 127.0.0.1:8080, SSH tunnel    │
 │  autopilot-bot.service (only with Telegram): obeys TELEGRAM_CHAT_ID          │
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
| Dashboard | none | `autopilot/dashboard.py` (standard library only): status, jobs, videos with Approve/Skip/Redo/title, source channels, AI spend, disk, backups, events. 127.0.0.1 only, per-start form token, Host check, media only from `data/`. Telegram and email are optional. |
| Server updates | `deploy.sh` rsync from the laptop | The server clones GitHub `main`; `autopilot-update.timer` moves it hourly to the newest commit whose GitHub check passed, re-runs setup and sends a message. No laptop after setup. |
| Timers | UTC on the server clock | Pinned to `Asia/Kolkata`, same moments as before (verified over 12 runs each). |
| Config | - | `.env.example` (placeholders only), copied to `secrets/env`. |
| CI | - | `.github/workflows/tests.yml`: tests, ruff (syntax/undefined names), secret scan, JSON check. No auto-deploy. |
| Server | - | `setup.sh` installs Ollama only when `OLLAMA_MODEL` is set (listens on 127.0.0.1). |

Modified: `autopilot/brain.py`, `__main__.py`, `pipeline.py`, `youtube.py`, `bot.py`, `extras.py`, `db.py`, `clipper.py`, `aiclips.py`, `channels/*.json`, `requirements.txt`, `deploy/setup.sh`, `deploy/deploy.sh`, `deploy/slim.sh`, `deploy/systemd/*.timer`, `README.md` (rewritten), `SETUP.md`, `docs/privacy.md`, `.gitignore`, tests. New: `autopilot/dashboard.py`, `deploy/update.sh`, `deploy/systemd/autopilot-dashboard.service`, `autopilot-update.service/.timer`, `LICENSE` (MIT), `.env.example`, `.github/workflows/tests.yml`, `tests/test_upload.py`, `tests/test_dashboard.py`, `tests/conftest.py`, this file.

## Environment variables (`secrets/env`, see `.env.example`)

`AI_ORDER`, `ANTHROPIC_API_KEY`, `CLAUDE_MODEL`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_TIER`, `OLLAMA_MODEL`, `OLLAMA_URL`, `AUTOPILOT_DAILY_CAP`, `AUTOPILOT_30D_CAP`, `AUTOPILOT_TOTAL_BUDGET`, `PEXELS_API_KEY`, `KAGGLE_USERNAME`, `KAGGLE_KEY`, `AUTOPILOT_EMAIL`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`. Plus `secrets/client_secret.json` (Google OAuth client) and `secrets/<channel>-token.json` (created by `login`).

## Test report

| Test | How | Result |
|---|---|---|
| Unit tests (76) | pytest, all external services faked; on this laptop and on GitHub Actions (Ubuntu 24.04) | pass |
| Original Claude tests | unchanged from `af1bf61` | pass |
| Gemini request shape | real `google-genai` SDK against a local fake server, all four job types | correct body: system prompt, schema, thinking level, images, Search only on the paid tier; caught and fixed a client-lifetime bug |
| Provider chain | Claude error / cap → Gemini; all rate-limited → job waits; Claude batch + Gemini for what doesn't fit | pass (faked APIs) |
| Duplicate upload, job lock | faked YouTube; real file locks | pass |
| FFmpeg render | static ffmpeg 7, real models; `try --fake-ai` on a generated 90 s video | 1080×1920 H.264/AAC 25 s Short, captions, Kokoro voice, thumbnail; preview waits for approval |
| Songs | `autopilot songs` against ccMixter | 30 CC BY tracks with credits |
| Backup restore | snapshot like `maint`, restore, compare | integrity ok, all row counts equal, no secrets inside |
| CI checks | ruff, secret scan, JSON | pass on GitHub Actions |
| Dashboard | real server: escaping, Host check, form token, approve/pause, media path guard; headless Chrome screenshot | pass |
| systemd units | `systemd-analyze verify` on every unit after placeholder substitution; `systemd-analyze calendar` for every timer | valid; IST timers fire at the same 12 next moments as the old UTC ones |
| Shell scripts | shellcheck | clean |
| **Not tested** | real Gemini/Claude calls (no keys), Google OAuth, a real YouTube upload, Telegram, email, the Oracle VM, the self-update on a real server, reboot recovery on the VM | need the accounts below |

## Security

- Secrets only in `secrets/` (git-ignored, `chmod 700/600`); deploy copies them with `F600`. CI fails if a key pattern or secret file is committed.
- The bot obeys only `TELEGRAM_CHAT_ID` and never echoes keys; error messages print exception text only (the SDKs keep keys out of it).
- Nothing listens on a public port: the bot long-polls Telegram, Ollama binds to 127.0.0.1, SQLite is a file. Keep Oracle's security list at SSH only.
- Drive backups hold the database only, no keys or tokens.
- Not done: encrypting `secrets/` at rest (file permissions on a single-user VM instead), a separate service user (jobs run as `ubuntu`).

## Costs

$0 with Gemini's free tier, Oracle Always Free, Pexels, ccMixter, Kaggle, Telegram and Google APIs. With a Claude key: about $10–18 a month, hard-capped at $0.70/day and $20/30 days, after which Gemini takes over. `/budget` in Telegram and the daily "alive" message show the spend.

## Backups and recovery

- Daily `maint` (04:15 IST): consistent SQLite snapshot → Drive folder `autopilot-backup` (`autopilot-<channel>.db`, replaced each day; Drive keeps old versions).
- Restore: `sudo systemctl stop 'autopilot-*'`, download the file from Drive, copy it to `~/yt-autopilot/data/autopilot.db`, `sudo systemctl start autopilot-bot.service`, `sh deploy/setup.sh` (re-enables timers), `python -m autopilot doctor`.
- Reboot: timers are enabled and `Persistent=true`; the bot has `Restart=always`. Crash mid-job: the next timer run repeats it (AI replies are kept until rendered; uploads are checked before retrying). AI outage or quota: jobs wait for the next run. YouTube upload failure: retried every 5 min with a Telegram message.

## Daily operation

Telegram: `/status`, `/budget`, `/ideas`, `/pause`, `/resume`, `/skip N`, approve buttons on each preview. Server: `python -m autopilot doctor`, `systemctl list-timers 'autopilot-*'`, `journalctl -u 'autopilot@gaming_run' -n 50`.

## Not built, and why

- **Docker**: the repo already uses systemd for restarts, boot start and schedules; Docker would add a layer without a gain on one VM.
- **A public dashboard URL**: kept on 127.0.0.1 behind SSH, so there's nothing to secure with HTTPS or passwords on the open internet.

## Findings from the price check (2026-11-30, official pages)

- YouTube: "Videos uploaded from unverified API projects are not restricted to private viewing mode"; uploads have their own quota of 100 a day. So the audit and Zapier are no longer needed; private stays the default only for checking the first uploads.
- Pexels: "New API key issuance is currently paused". Stock-footage Shorts need a key; the rest of the channel doesn't.
- Gemini free tier: no Google Search grounding; free-tier content may be used by Google to improve its products; per-day limits are shown only inside AI Studio.
- Oracle Always Free (docs.oracle.com, Always Free Resources page): A1 is now "the first 1,500 OCPU hours and 9,000 GB hours per month … equivalent to 2 OCPUs and 12 GB of memory". It was 4 and 24 until 15 June 2026; Oracle's price-list API (updated 2026-11-02) still shows the old 3,000 / 18,000 hours. SETUP now says 2 OCPUs / 12 GB, which is free under either reading.
  - Other limits: 200 GB of block storage, 10 TB of outbound data a month.
  - Above the limits on Pay As You Go: $0.01 per OCPU-hour, $0.0015 per GB-hour.
  - Idle servers (7 days with CPU p95, network and memory all below 20%) "may be reclaimed"; the docs don't say whether Pay As You Go is exempt.
  - gemma3:4b (the optional Ollama model) fits in 12 GB.
- Kaggle (docs/notebooks and docs/efficient-gpu-usage, read in headless Chrome because the pages need JavaScript):
  - Quota: "resets weekly and is 30 hours or sometimes higher depending on demand and resources".
  - Each run: "12 hours execution time for CPU and GPU notebook sessions", 20 GB of saved output.
  - Hardware: the docs still list the P100, but Kaggle's own CLI (2.2.5) marks `NvidiaTeslaP100` retired: "Sessions run on the default GPU (NvidiaTeslaT4) instead". Our kernels set no `machine_shape`, so they get the T4 default, which the vLLM backend of the song job needs anyway (it doesn't run on a P100).
  - Our usage, estimated rather than measured: 30 ACE-Step songs plus 10 Wan 2.1 clips (480×832, 81 frames) is roughly 2–4 GPU-hours a week. Each job runs alone, well under 12 hours.
- Not verifiable by automated fetch: Tailscale. Check it in a browser.
- tryselects.com (Selects, by Cutback Corporation) is an AI video editor, not hosting or free API credits. Its free plan has no AI credits, its terms prohibit "bots, scripts or abnormal API usage" and take a perpetual licence to train on your content, so it doesn't fit a fully automated, free pipeline. Not integrated.

## Needed from the owner to deploy

1. Oracle Cloud account and an A1.Flex VM (card and identity check: owner only) → `ubuntu@<IP>`.
2. Free Gemini key; optional Claude key; Pexels key; Telegram bot token + chat id and/or `AUTOPILOT_EMAIL`.
3. Google Cloud OAuth client JSON, then one browser login: `python -m autopilot login`.
4. Optional: YouTube API audit form (SETUP Part 10), only if uploads turn out locked to private or you need more quota.
5. Then: `sh deploy/deploy.sh ubuntu@<IP>` from a home network, `doctor` all ✅, one private upload checked in YouTube Studio, one reboot test, one self-update (commit a small change to `main` and watch the dashboard).
