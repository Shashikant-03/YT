# YT Autopilot

[![tests](https://github.com/Shashikant-03/YT/actions/workflows/tests.yml/badge.svg)](https://github.com/Shashikant-03/YT/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A YouTube channel that runs itself on a free cloud server. It follows what is trending (games, sports, tech, viral moments), makes Shorts and longer compilations only from footage it may legally use, sends you a preview, and uploads at fixed times through the official YouTube Data API. After a one-time setup it needs no laptop: the server runs every job on a schedule, recovers from crashes and reboots, and updates itself from this repository.

**Setting it up? Follow [SETUP.md](SETUP.md) step by step.**

## How it works

```
trends   YouTube most-popular charts + Google's hottest searches + most-viewed videos of the last 36 h
         -> the AI picks 5 topics a day (news, hype like an upcoming movie, sports, games, viral)
find     Creative Commons clips for those topics (+ your own recordings from Google Drive)
make     CC clips -> the AI picks moments, hooks, voice-over and titles -> Shorts + long compilations
         no CC clip (football, movie hype...) -> a script from the trend data -> stock footage + AI voice + captions
songs    free CC BY songs from ccMixter + weekly AI songs in trending styles (free Kaggle GPU)
check    licence, re-upload, logo/watermark, 7-second violence, repetition and credit checks
approve  preview in the dashboard, Telegram or email -> Approve / Skip / Redo / pick a title
upload   at the next slot (12:30, 18:30, 21:00 IST) -> thumbnail, captions, playlists, 5 translations
learn    daily stats -> weekly AI review rewrites the strategy -> report image + "make these next"
```

Everything runs on one Ubuntu server under systemd: timers start each job, a lock stops the same job from running twice, the dashboard and Telegram bot restart if they crash, and missed runs catch up after a reboot.

## What it will never do (so the channel isn't deleted)

- **No other people's videos.** Matches, TV, movies and music videos belong to leagues, broadcasters and labels; three strikes delete a channel. Footage comes only from:
  - videos marked **Creative Commons (CC BY)**;
  - creators who gave written permission (`allow --permission`);
  - your own footage;
  - **Pexels** stock footage.
- **Re-uploads are caught twice.** Titles that look re-uploaded ("highlights", "full match", "trailer"...) are skipped, and the AI checks every source for broadcaster logos, score bugs and other channels' watermarks. A channel caught once is blocked for good.
- **No chart songs.** Only ccMixter CC BY songs (credited), AI songs, and anything you add to `music/`.
- **Audio rule:** game sound stays; music or speech in a clip is replaced by one of our songs.
- **Other safeguards:** no graphic violence in the first 7 seconds, no copied titles, credit lines in every description, and stock Shorts state only facts from the trend data. AI-generated clips get YouTube's "altered or synthetic content" label automatically.

Creative Commons or stock footage does not by itself guarantee monetization: YouTube's reused-content policy still asks for original value, which is why every video gets its own edit, hooks, captions and voice-over.

## AI: Claude first, free Gemini when Claude can't

Each provider is used only if it is configured in `secrets/env`, in the order set by `AI_ORDER` (default `claude,gemini,ollama`):

| Provider | When | Cost |
|---|---|---|
| **Claude** (`ANTHROPIC_API_KEY`, optional) | first choice; Batch API at half price | capped at $0.70 a day and $20 per 30 days |
| **Gemini** (`GEMINI_API_KEY`, free) | when Claude isn't set up, errors, is down or reaches its cap | $0 on the free tier |
| **Ollama** (`OLLAMA_MODEL`, optional) | local model on the server, the last fallback | $0 |

A free Gemini key alone is enough. When no provider can take a job (caps, daily limits, an outage), it waits for the next run and you get a message; nothing fails. Gemini's free tier has no Google Search grounding, so there the trend scripts use only the trend data; with billing on (`GEMINI_TIER=paid`) Gemini searches the web, priced and capped like Claude.

## Approving and publishing

- **Manual approval by default** (`"auto_approve_minutes": null`): every video waits for your OK. Set a number of minutes for automatic mode: no reply in that time and it approves itself.
- **Uploads are private by default** (`"youtube_privacy": "private"`), so you can check the first ones in YouTube Studio. Switch to `"public"` when you're happy (SETUP Part 15). Google's upload docs (checked 2026-11-30) say videos from unverified API projects are no longer restricted to private, so neither Zapier nor the API audit is needed; both remain as fallbacks.
- **An upload is never repeated:** if a run is cut off mid-upload, the next one finds the video on the channel instead of uploading it again.

## Dashboard, Telegram and email

All three show previews and let you approve; use any of them. Telegram and email are optional.

- **Dashboard:** status, next and running jobs, failures, every video with its preview and Approve / Skip / Redo / title buttons, new source channels to allow, AI calls and spend, disk space, last backup and upload, and recent events. It listens on `127.0.0.1` only, so nothing is exposed to the internet; open it through SSH:
  ```bash
  ssh -N -L 8080:127.0.0.1:8080 ubuntu@<server IP>    # then browse http://localhost:8080
  ```
- **Telegram:** buttons on each preview, plus `/status`, `/budget`, `/ideas`, `/pause`, `/resume`, `/skip 12`. Obeys only your `TELEGRAM_CHAT_ID`.
- **Email:** reply `NO`, `YES`, `A`/`B`/`C`, or `title: my own title` to a preview.

## No laptop after setup

The server runs GitHub's `main` branch. Every hour it checks for a new commit; if that commit's GitHub check passed, it updates, re-runs setup, and tells you. To change a setting, edit `channels/<name>.json` on github.com, even from your phone, and commit to `main`. Only secrets (API keys, the Google login) stay off GitHub; they live in `secrets/` on the server.

## What it costs

Everything below is free for this use. Checked on the providers' own pages on 2026-11-30, except where noted.

| Service | Used for | Cost and limits |
|---|---|---|
| Oracle Cloud Always Free | the server (Ampere A1, Ubuntu 24.04) | $0 for **2 OCPUs and 12 GB** (halved from 4 and 24 on 15 June 2026), 200 GB of disk and 10 TB of outbound data a month. Above that, on a Pay As You Go account: $0.01 per OCPU-hour and $0.0015 per GB-hour. Idle servers can be reclaimed after 7 days |
| Google Gemini API | AI | $0 on the free tier; per-day limits are shown in AI Studio. On the free tier Google may use prompts to improve its products |
| Claude API (optional) | AI, first choice | Opus 5.5: $4 / $20 per million input / output tokens, half price in batches, web search $10 per 1,000. Capped by the tool |
| Ollama (optional) | local AI | $0, uses the server's CPU |
| YouTube Data API | uploads, thumbnails, captions, stats, comments | $0. Per day: 100 uploads, 100 searches, 10,000 units for the rest |
| Google Drive and Gmail APIs | backups, preview emails | $0: the standard tier "never produces charges" |
| Pexels API (optional) | stock footage | $0, 200 requests an hour and 20,000 a month. **New keys are paused for now**; without one, stock-footage Shorts are skipped |
| ccMixter | songs | $0, CC BY tracks only, credited in every description |
| Kaggle (optional) | weekly AI songs and clips on a free GPU | $0. 30 GPU-hours a week ("sometimes higher"), up to 12 hours per run, on 2 × T4 (the P100 is retired). The two weekly jobs use roughly 2–4 hours |
| Telegram Bot API (optional) | previews and control | $0 |
| GitHub and GitHub Actions | code, tests, self-update | $0 for a public repository |

## Setup in short

1. A Google account and YouTube channel for the channel itself.
2. A Google Cloud project with the YouTube Data, YouTube Analytics, Drive and Gmail APIs, and an OAuth client.
3. A free Gemini key (optionally a Claude key, a Pexels key, a Telegram bot).
4. `secrets/env` from [`.env.example`](.env.example), then a one-time `python -m autopilot login` in a browser.
5. An Oracle Cloud Always Free VM, then `sh deploy/deploy.sh ubuntu@<server IP>`.

[SETUP.md](SETUP.md) walks through each step. [docs/HANDOVER.md](docs/HANDOVER.md) has the architecture, test report and recovery steps.

## Schedule (Asia/Kolkata)

| Job | When | What |
|---|---|---|
| find | every 3 h at :40 | Creative Commons clips for today's trends (at most 6 searches a run) |
| run | hourly at :50 | analyse, AI plans, render, previews |
| upload | every 5 min | email replies, approvals, uploads, thumbnails, captions |
| stats | 06:00 | YouTube Analytics and today's trend topics |
| review | Monday 07:00 | weekly strategy review, report image, best-of-the-week video |
| comments | every 2 h at :10 | short replies to real comments, at most 20 a day, never with links |
| songs | 08:45 | ccMixter top-up; AI songs on Kaggle weekly |
| maint | 04:15 | Drive backup, cleanup, "alive" message |
| update | hourly at :05 | newest `main` from GitHub whose check passed |

Times are in `deploy/systemd/*.timer`.

## Commands

```bash
.venv/bin/python -m autopilot doctor                     # check everything, including one real call per AI provider
.venv/bin/python -m autopilot try <file or CC YouTube URL> [--fake-ai]   # test on one video
.venv/bin/python -m autopilot songs | trends | find | run [--now] | upload | stats | review [--now] | comments | maint
.venv/bin/python -m autopilot dashboard                  # the web dashboard (the server runs it as a service)
.venv/bin/python -m autopilot allow <channelId> --permission "email 2026-11-20"   # a creator who said yes
.venv/bin/python -m autopilot campaign <name> <video links...> --rules "text they require" --hashtags "#tag #ad"
```

`campaign` is for paid clipping campaigns: it clips the creator's videos, keeps their voice with word captions, and adds the campaign's rules and hashtags to every description.

**Channel profiles:** `channels/gaming.json` is the default (gaming moments). `trends.json` (any trending topic), `gta6.json` and `bgmi.json` are ready-made and switched off. **Branding:** a logo at `assets/<channel>/logo.png` watermarks the videos; `description_footer` adds affiliate links to every description.

## Configuration

Secrets and AI settings go in `secrets/env`: copy [`.env.example`](.env.example), which explains every line. The main channel settings, in `channels/<name>.json`:

| Setting | Default | Meaning |
|---|---|---|
| `auto_approve_minutes` | `null` | `null`: every video waits for your OK. A number: automatic approval after that many minutes |
| `youtube_privacy` | `private` | `public` once you've checked the first uploads |
| `upload_via` | `api` | `zapier` only as a fallback (SETUP Part 9) |
| `upload_slots` | 12:30, 18:30, 21:00 | go-live times in the channel's `timezone` |
| `stock_per_day` | 1 | stock-footage trend Shorts per day (needs Pexels) |
| `max_queue` | 6 | stop making videos when this many are waiting |
| `language`, `voice` | `en`, `am_michael` | Hindi: `hi`, `hm_omega`, plus `"caption_font": "Noto Sans Devanagari"` |

## Project layout

```
autopilot/
  __main__.py   command line, doctor, job locks       brain.py     AI providers, prompts, spend caps
  pipeline.py   find -> plan -> render -> upload       dashboard.py web dashboard
  clipper.py    loudness, scene cuts, transcript       render.py    ffmpeg Shorts, captions, thumbnails
  guards.py     licence, 7-second, repetition, slots   youtube.py   YouTube, Analytics and Drive APIs, OAuth
  bot.py        Telegram and alerts                    mail.py      preview emails and replies
  extras.py     trends, best-of, comments, translations, report, backup
  songs.py, aiclips.py, stock.py, source.py, db.py, config.py
channels/       channel profiles                       deploy/      server setup, systemd units, self-update
tests/          unit tests (no real API calls)         docs/        privacy policy, handover
```

## Development

```bash
uv venv .venv --python 3.12 && uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/python -m pytest -q
```

Tests fake every external service, so they need no keys. GitHub Actions runs them, a lint and a secret scan on every push; the server only updates to commits that pass.

## License

[MIT](LICENSE). Footage, songs and models the tool downloads keep their own licences (CC BY, Pexels, Apache-2.0 for the Kokoro and YAMNet models).
