# yt-autopilot

**Setting it up? Follow [SETUP.md](SETUP.md) step by step.**

A YouTube channel that runs itself on whatever is trending: football, cricket, games, tech, viral moments.
You get a preview. If you don't reply within an hour, it posts by itself.

```
trends : YouTube's most-popular charts + Google's hottest searches + most-viewed videos of the last 36 h
         -> the AI picks 5 topics a day (news, hype like an upcoming movie, sports, games, viral)
find   : Creative Commons clips for those topics (+ your own recordings from Drive)
make   : CC clips  -> the AI picks moments, hooks, voice-over, titles -> Shorts + long compilations
         no CC clip (football, movie hype...) -> the AI researches the topic on the web (Claude, or Gemini on its paid tier),
         writes the script -> stock footage (Pexels) + AI voice + captions + sources in the description
songs  : free CC BY songs from ccMixter + weekly AI songs in trending styles (free Kaggle GPU), remixed
ai clips: weekly ~10 short AI video clips of the week's trend visuals (Wan 2.1, free Kaggle GPU), used in
         stock Shorts before Pexels; those videos get YouTube's "altered or synthetic content" label automatically
you    : preview in Telegram and/or email -> reply NO / pick a title, or ignore it
upload : 60 min later it approves itself -> straight to YouTube (Data API) at the next slot (12:30, 18:30, 21:00 IST) -> thumbnail, captions, 5 languages
learn  : daily stats -> weekly review rewrites the strategy -> report image + "make these next"
```

## What it will never do (so the channel isn't deleted)
- **No other people's videos.** Football matches, TV, movies and music videos belong to leagues, broadcasters and labels: YouTube blocks them or gives strikes, and 3 strikes delete the channel. The tool uses only:
  - videos marked **Creative Commons (CC BY)**;
  - creators you allow with written permission (`allow --permission`);
  - your own footage;
  - **Pexels** stock footage, free for commercial use.
- **It catches re-uploads twice.**
  - Titles that look re-uploaded ("highlights", "full match", "episode", "trailer"...) are skipped.
  - The AI checks every source for broadcaster logos, score bugs and other channels' watermarks. A channel caught once is blocked for good.
- **No chart songs.** Labels claim the money or block the video. Songs come only from ccMixter (CC BY, credited) and AI songs, plus anything you add to `music/`.
- **Audio rule:** clip audio that is only game or sound effects stays. If there is music or someone talking, it gets one of our songs.
- **Other safeguards:**
  - no graphic violence in the first 7 s;
  - no copied titles;
  - credit lines are always added;
  - stock Shorts state only facts from the trending videos themselves.
- **AI: Claude first, free Gemini when Claude can't (optional local Ollama last):**
  - Each one is used only if its key is in `secrets/env`. A free Gemini key alone is enough: no Claude needed.
  - With a Claude key, Claude does the work (Batch API, half price). When Claude errors, is down, or reaches its spend cap, the job goes to Gemini instead of waiting.
  - Hard caps (Claude, or Gemini with billing on): $0.70 per 24 h and $20 per 30 days, so $100 lasts at least 5 months. Gemini's free tier and Ollama count $0.
  - Gemini's free tier has daily request limits and no web search. When nothing can take a job, it waits for the next run and you get a message.
  - When too many videos are waiting, it stops making new ones, so no money or quota goes to videos the upload slots can't take.
- **Uploads:** straight to YouTube through the official Data API, **private** by default (`"youtube_privacy"`). Set it to `"public"` only after YouTube's API audit passes. Every video waits for your OK unless you set `auto_approve_minutes`.

## One-time setup (about 1 hour, then nothing)

Accounts and logins need you once; after that everything runs by itself.

### 1. A Google account just for the channel
1. Create a new free Gmail account, e.g. `yourchannel.autopilot@gmail.com`.
2. On youtube.com, signed in as that account, create the channel **directly on it, not as a Brand Account**. Brand Accounts have no Gmail or Drive, and the tool needs both.
3. Verify the phone number at youtube.com/verify. This unlocks custom thumbnails and long videos.

### 2. Google Cloud (free)
1. Go to console.cloud.google.com and create a new project called `yt-autopilot`.
2. Open **APIs & Services → Library** and enable **YouTube Data API v3**, **YouTube Analytics API**, **Google Drive API** and **Gmail API**.
3. Open **Google Auth Platform**:
   - **Branding:** name `yt-autopilot`.
   - **Audience:** External → **Publish app** ("In production"). In "Testing" the login expires every 7 days.
   - **Clients:** Create client → **Desktop app** → download the JSON. Save it as `secrets/client_secret.json`.
4. On this laptop, run `.venv/bin/python -m autopilot login`, using the channel's Gmail account. On "Google hasn't verified this app", click **Advanced → Continue**.
5. Submit the **YouTube API audit form**: https://support.google.com/youtube/contact/yt_api_form
   - Say it's a personal tool for your own channel.
   - For the privacy policy, publish `docs/privacy.md` (for example as a Google Doc via File → Share → Publish to web) and paste the link.
   - Uploads go straight to YouTube through the Data API (`"upload_via": "api"`, the default), as **private** videos (`"youtube_privacy": "private"`). YouTube keeps an unaudited app's uploads private anyway. When the audit passes, set `"youtube_privacy": "public"` in `channels/gaming.json` and redeploy.

### 3. Optional: Zapier bridge while the audit is pending
Skip this unless you need public videos before the audit passes. YouTube keeps videos uploaded by an unaudited app private, but Zapier's YouTube app is approved. To use it, set `"upload_via": "zapier"` in `channels/gaming.json`, and switch back to `api` when the audit passes.

1. In the channel's Google Drive, create a folder named `autopilot-upload`.
2. In Zapier, create a Zap:
   - **Trigger:** Google Drive → *New File in Folder* → `autopilot-upload`.
   - **Action:** YouTube → *Upload Video*.
3. Map these fields in the action:
   - Video = the file
   - Title = File Name / Title
   - Description = Description
   - Privacy = Public
   - Category = Entertainment
   - Made for kids = No
4. Test, then **Publish**.

Zapier's free plan allows 100 uploads a month, which is why there are 3 upload slots a day.

### 4. API keys (2 minutes each)
- **Gemini (free):** on aistudio.google.com/apikey, signed in with any Google account, click **Create API key**. No card needed.
- **Claude (optional, paid):** on console.anthropic.com, create an API key. Under Settings → Limits, set $20 a month. Without it, Gemini does everything.
- **Pexels** (stock footage for trends without CC clips): pexels.com/api → your API key.
- **Kaggle** (optional, weekly AI songs): kaggle.com → Settings → API → **Create New Token**. That downloads `kaggle.json`, which holds your username and key. Without it you still get ccMixter songs.

### 5. Where previews go: Telegram, email, or both
- **Email:** set `AUTOPILOT_EMAIL` to the address where you want previews, such as your normal Gmail. They are sent from the channel's Gmail. Reply to a preview with one of these:
  - `NO` – don't post it
  - `A` / `B` / `C` – use that title
  - `title: your own title`
  - `YES` – post at the next slot
- **Telegram:**
  1. Open @BotFather, send `/newbot` and copy the token.
  2. Send `/start` to your bot.
  3. Open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy your chat id.
  4. You get buttons, plus `/status`, `/budget`, `/ideas` and `/pause`.

**Approval mode.** By default (`"auto_approve_minutes": null`) every video waits for your OK. For automatic mode, set a number of minutes: no reply within that time means it approves itself, and `0` posts without previews.

### 6. `secrets/env`
Copy `.env.example` to `secrets/env`; it explains every line. The short version:
```
GEMINI_API_KEY=...                  # free
ANTHROPIC_API_KEY=sk-ant-...        # optional: Claude first, Gemini when it can't
PEXELS_API_KEY=...
AUTOPILOT_EMAIL=you@gmail.com
TELEGRAM_BOT_TOKEN=123:abc          # optional
TELEGRAM_CHAT_ID=123456789          # optional
KAGGLE_USERNAME=...                 # optional
KAGGLE_KEY=...                      # optional
AUTOPILOT_DAILY_CAP=0.70
AUTOPILOT_30D_CAP=20
AUTOPILOT_TOTAL_BUDGET=100
```

### 7. Free server (Oracle Cloud Always Free)
1. Sign up at cloud.oracle.com. A card is needed for verification only.
2. **Upgrade to Pay As You Go.** It stays $0 inside the free limits, and it stops Oracle reclaiming idle VMs.
3. Add a $1 budget alert.
4. Go to Compute → Create instance:
   - Image: **Ubuntu 24.04**
   - Shape: **VM.Standard.A1.Flex**, 4 OCPU, 24 GB
   - Boot volume: 150 GB
   - SSH key: paste `~/.ssh/id_ed25519.pub`
   - If it says "Out of capacity", try another availability domain or try later.
5. From this laptop: `sh deploy/deploy.sh ubuntu@<public IP>`

`doctor` runs at the end of the deploy. When everything is ✅, you're done: the first trends, songs and videos arrive within a few hours.

## What runs when (server timers, UTC)
| Job | When | What |
|---|---|---|
| find | every 3 h | Creative Commons clips for today's trends (at most 6 searches per run: YouTube allows 100 a day) |
| run | hourly | analyse, AI plans (Claude Batch API at half price, or Gemini), render, previews |
| upload | every 5 min | email replies, approve-by-itself, uploads, thumbnails/captions |
| stats | 00:30 (06:00 IST) | YouTube Analytics + today's trend topics |
| review | Mon 01:30 | weekly strategy review, report image, best-of-the-week video |
| comments | every 2 h | short replies to real comments, at most 20 a day, never with links |
| songs | 03:15 | ccMixter top-up; AI songs on Kaggle weekly |
| maint | 22:45 | Drive backup, cleanup, "alive" message |

## Commands
```
.venv/bin/python -m autopilot doctor                     # check everything
.venv/bin/python -m autopilot try <file or CC YouTube URL> [--fake-ai]   # test on one video
.venv/bin/python -m autopilot songs | trends | find | run [--now] | upload | stats | review [--now] | comments | maint
.venv/bin/python -m autopilot allow <channelId> --permission "email 2026-11-20"   # a creator who said yes
.venv/bin/python -m autopilot campaign <name> <video links...> --rules "text they require" --hashtags "#tag #ad"
#   paid clipping campaign (e.g. contentrewards.com): the tool clips the videos, keeps the creator's voice with
#   word captions, adds the rules + hashtags to every description, and the "Live" message reminds you to submit the link
```

**Channel profiles:**
- `channels/gaming.json` is the default: gaming moments. `trends.json` (any trending topic) is switched off.
- `gta6.json` and `bgmi.json` are ready-made niche channels, switched off.

**Branding:** put a logo at `assets/<channel>/logo.png` to watermark the videos. To add affiliate links to every description, set `description_footer` in the channel file.

## Tests
`.venv/bin/python -m pytest -q`
