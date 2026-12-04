# Complete setup: from zero to a channel that runs itself

Follow the parts in order. The whole setup takes about **2 hours**, once. After Part 12 you don't need to touch anything: previews arrive by email or Telegram, and anything you don't answer within 1 hour posts by itself.

**You need:**
- this laptop (the project is in `~/Documents/yt-autopilot`);
- your phone, for verification codes;
- a debit or credit card, for Oracle's identity check only, with no charge;
- optionally, Claude API credit. Without it, Google Gemini's free tier does all the AI work.

Do Parts 11–12 on **home Wi-Fi or a phone hotspot**. Office networks often block the connection to the server.

Every command below goes in a terminal, in the project folder (your clone of this repository):
```bash
cd ~/Documents/yt   # or wherever you cloned it
```
The laptop is needed only for this setup: afterwards the server runs and updates itself (Part 12), and you approve videos from your phone (Telegram or email) or the dashboard (Part 14).

---

## Part 1 – A Google account just for the channel (10 min)
1. Open https://accounts.google.com/signup and create a new account, e.g. `trendingnow.auto@gmail.com`. Use your phone for the code.
2. Stay signed in to this new account in your browser for Parts 2, 3, 7 and 9.

> Why a new account: the tool needs this account's **Gmail** (preview emails) and **Drive** (upload folder). A YouTube "Brand Account" has neither, so the channel must live directly on a normal Gmail account.

## Part 2 – The YouTube channel (10 min)
1. Signed in as the new account, open https://www.youtube.com → profile picture → **Create a channel**.
   - Choose **"Use your name"** or type a channel name (e.g. "Trending Now").
   - Do **not** choose the Brand Account / "custom name with different account" option.
2. Open https://www.youtube.com/verify and verify with your phone. This unlocks custom thumbnails and videos longer than 15 minutes.
3. Optional: in YouTube Studio → **Customisation**, add a profile picture, a banner and a short description.

## Part 3 – Google Cloud: the "keys" that let the tool use YouTube, Drive and Gmail (20 min)
Still signed in as the channel account:
1. Open https://console.cloud.google.com. Accept the terms.
2. Top bar → project picker → **New project** → name `yt-autopilot` → **Create** → select it.
3. Left menu → **APIs & Services → Library**. Search for and **Enable** each of these four:
   - **YouTube Data API v3**
   - **YouTube Analytics API**
   - **Google Drive API**
   - **Gmail API**
4. Left menu → **Google Auth Platform** → **Get started**:
   - App name: `yt-autopilot`; support email: the channel account → Next.
   - Audience: **External** → Next.
   - Contact email: the channel account → Next → agree → **Create**.
5. **Google Auth Platform → Audience** → **Publish app** → Confirm. Status should say **In production**.
   - Skipping this makes the login expire every 7 days.
6. **Google Auth Platform → Clients** → **Create client** → Application type: **Desktop app** → name `autopilot` → **Create** → **Download JSON**.
7. Put that file into the project:
   ```bash
   mkdir -p secrets
   mv ~/Downloads/client_secret_*.json secrets/client_secret.json
   ```

## Part 4 – Free API keys (15 min)
**Gemini** (writes titles, scripts, picks moments; free, no card):
1. Open https://aistudio.google.com/apikey, signed in with any Google account (the channel account is fine).
2. Click **Create API key** → pick or create a project → copy the key.
3. Leave billing **off** for that project: then it can never charge you. The free tier has daily limits and no web search; when the limits run out, the jobs wait for the next run. With billing on, set `GEMINI_TIER=paid`: then Gemini is priced and capped like Claude, and it researches with Google Search.

**Claude** (optional, paid: used first when its key is set, with Gemini taking over when Claude errors or reaches its cap):
1. Open https://console.anthropic.com → **Settings → API keys** → **Create key** → copy it (it starts with `sk-ant-`).
2. Under **Settings → Limits**, set a **monthly spend limit of $20**. The tool also caps itself at $0.70/day and $20/30 days.

**Ollama** (optional, local and free, slower; the last fallback): set `OLLAMA_MODEL=gemma3:4b` in Part 6, and the deploy installs Ollama on the server, reachable only from the server itself.

**Pexels** (optional: free stock footage for trends like football, where no reusable clips exist):
1. Open https://www.pexels.com/api → sign up → **Your API key** → copy it.
2. As of 2026-11-30 Pexels says *"New API key issuance is currently paused"*. If you can't get a key, skip it: the channel still runs on Creative Commons clips and your own footage, and only the stock-footage trend Shorts are left out. Add the key later if issuance reopens.

**Kaggle** (optional: free GPU for weekly AI songs and AI video clips; without it you still get free ccMixter songs and Pexels footage):
1. Create an account at https://www.kaggle.com.
2. Go to **Settings → Phone verification** and verify. Kaggle only gives GPUs and internet to verified accounts.
3. Go to **Settings → API → Create New Token**. It downloads `kaggle.json`; open it to see your `username` and `key`.

## Part 5 – Where you get previews (5–10 min)
Pick any: email, Telegram, or neither. Every preview also appears in the **dashboard** (Part 14) with Approve / Skip buttons, so Telegram and email are both optional.

**Email (simplest):** decide which address should receive previews, e.g. your normal Gmail. The channel's Gmail sends them. To act on a preview, reply with one word:

| Reply | Effect |
|---|---|
| `NO` | don't post it |
| `A`, `B` or `C` | use that title |
| `title: My own title` | use your title |
| `YES` | post at the next slot |
| *(no reply)* | posts by itself after 60 minutes |

**Telegram (buttons, plus `/status`, `/budget`, `/ideas`, `/pause`, `/resume`):**
1. In Telegram, open **@BotFather** → `/newbot` → give it a name → copy the **token**.
2. Open your new bot and send `/start`.
3. In a browser, open `https://api.telegram.org/bot<TOKEN>/getUpdates` (paste your token). Copy the number after `"chat":{"id":`.

## Part 6 – The secrets file (5 min)
```bash
nano secrets/env
```
Paste this, fill in your values, delete the lines you don't use, then save (Ctrl+O, Enter, Ctrl+X):
```
GEMINI_API_KEY=...
PEXELS_API_KEY=...
AUTOPILOT_EMAIL=you@gmail.com
TELEGRAM_BOT_TOKEN=123456:ABC...
TELEGRAM_CHAT_ID=123456789
KAGGLE_USERNAME=...
KAGGLE_KEY=...
AUTOPILOT_DAILY_CAP=0.70
AUTOPILOT_30D_CAP=20
AUTOPILOT_TOTAL_BUDGET=100
```
```bash
chmod 600 secrets/*
```
Never share or commit the `secrets/` folder. `.gitignore` already keeps it out of git.

## Part 7 – Log the tool in to the channel account (5 min)
```bash
.venv/bin/python -m autopilot login
```
1. A browser opens. Pick the **channel's Gmail account**.
2. "Google hasn't verified this app" → **Advanced** → **Go to yt-autopilot (unsafe)**. It's your own app, so this is expected.
3. **Tick every permission box** (YouTube, Drive, Gmail) → **Continue**.
4. "The authentication flow has completed" means it worked. The login is saved in `secrets/gaming-token.json`.

## Part 8 – Test on this laptop (15 min)
```bash
.venv/bin/python -m autopilot doctor
```
Everything except "Telegram" or "Email" (whichever you skipped) should be ✅ or ⚪. Then:
```bash
.venv/bin/python -m autopilot songs
```
This downloads about 30 free CC BY songs with their credits. Next, a test render with no AI calls:
```bash
AUTOPILOT_WHISPER_MODEL=tiny .venv/bin/python -m autopilot try "https://www.youtube.com/watch?v=8F2ZvtkVUcs" --fake-ai
```
It prints a path like `data/gaming/videos/1/short.mp4`; open it to watch. That video is a Creative Commons GTA clip. Then one **real** test, which uses one free Gemini request (or about $0.05–0.30 of Claude credit if you set a Claude key):
```bash
AUTOPILOT_WHISPER_MODEL=tiny .venv/bin/python -m autopilot try "https://www.youtube.com/watch?v=8F2ZvtkVUcs"
```
A preview should reach your email and/or Telegram. Reply **NO**. Nothing uploads from the laptop: uploading runs only on the server.

## Part 9 – Optional, normally not needed: a Zapier bridge (15 min)
**Skip this part.** Uploads go straight to YouTube through the official YouTube Data API (`"upload_via": "api"`, the default), with no Zapier. Google's upload documentation (checked 2026-11-30) says: *"Videos uploaded from unverified API projects are not restricted to private viewing mode."* The old reason for Zapier, private-only uploads from unaudited apps, no longer applies.

Keep this only as a fallback if YouTube ever locks your API uploads to private: do the steps below, then set `"upload_via": "zapier"` in `channels/gaming.json`.

1. In https://drive.google.com (channel account), create a folder named exactly `autopilot-upload`.
2. Put any short test video in it, e.g. `data/gaming/videos/1/short.mp4` from Part 8.
3. Sign up at https://zapier.com with the **channel's Google account** → **Create → Zaps**.
4. **Trigger:** app **Google Drive** → event **New File in Folder**.
   - Connect the channel account.
   - Drive: My Google Drive; Folder: `autopilot-upload`.
   - **Test trigger**: it should find your test file.
5. **Action:** app **YouTube** → event **Upload Video** → connect the **channel**. Fill the fields:

   | Field | Value |
   |---|---|
   | Video | *File* (from step 1) |
   | Title | *Title* / *Name* (the file name) |
   | Description | *Description* |
   | Privacy Status | Public |
   | Category | Entertainment |
   | Made for Kids | No |
   | Notify Subscribers | Yes |

6. **Test action.** This really uploads the test video. Check YouTube Studio, then **delete that test video** there, and delete the test file from the Drive folder.
7. **Publish** the Zap.

Zapier's free plan allows 100 uploads a month. That's why the channel uses 3 upload slots a day.

## Part 10 – Optional: YouTube API audit (10 min, then you wait)
Google's docs no longer require the audit for public uploads (Part 9), and the default quota allows 100 uploads a day. Submit it anyway if you want more quota, or if your first upload shows **"Locked: private"** in YouTube Studio.

1. Publish the privacy policy:
   - Open `docs/privacy.md` in the project.
   - Copy its text into a new Google Doc in the channel account.
   - **File → Share → Publish to web → Publish**.
   - Copy the link.
2. Open https://support.google.com/youtube/contact/yt_api_form and fill it in:
   - **Project number:** in Google Cloud, go to the project dashboard (Part 3) and copy the "Project number".
   - **Privacy policy URL:** the link from step 1.
   - **Description of the app:** paste:
     > Personal tool used only by me to manage my own YouTube channel. It uploads my edited videos to my channel after I preview them, sets their titles, descriptions, thumbnails, captions and playlists, reads my channel's analytics, and replies to comments on my channel. It is not offered to other users. It does not access other users' data.
   - Answer the other questions honestly: one user, your own channel.
3. Google replies by email. It can take days or weeks. Continue with Part 11 meanwhile; Part 15 says what to change when it's approved.

## Part 11 – The free server: Oracle Cloud Always Free (30 min)
1. Sign up at https://signup.cloud.oracle.com.
   - **Home region:** pick one near you with free ARM capacity, e.g. *India South (Hyderabad)* or *India West (Mumbai)*. It can't be changed later, and free servers only exist in the home region.
   - Card: used for verification only. Some debit cards fail; a credit card works more often.
2. Optional: **Billing & Cost Management → Upgrade and Manage Payment → Upgrade to Pay As You Go**.
   - Oracle charges nothing inside the Always Free limits after upgrading, and a paid account gets support and more server capacity ("Out of host capacity" happens less).
   - Oracle can reclaim an Always Free server it deems idle for 7 days (CPU below 20% at the 95th percentile, network below 20%, memory below 20%). Oracle's docs don't say whether upgrading exempts you; users report it does.
   - Upgrading may put a temporary authorisation hold on your card.
3. **Billing & Cost Management → Budgets → Create budget**: amount `1`, alert at 100%, your email. You'll hear about any charge immediately.
4. Copy your SSH key. Run this on the laptop and copy the whole line it prints:
   ```bash
   cat ~/.ssh/id_rsa.pub
   ```
5. **Compute → Instances → Create instance**:
   - Name: `autopilot`.
   - **Image:** Change image → **Canonical Ubuntu 24.04**.
   - **Shape:** Change shape → **Ampere** → **VM.Standard.A1.Flex** → **2 OCPUs, 12 GB memory**.
     - That's the whole free allowance since 15 June 2026 (it was 4 and 24). Anything bigger is billed on a Pay As You Go account: 4 OCPUs and 24 GB would cost about $28 a month.
   - Networking: defaults. "Assign a public IPv4 address" must be **on**.
   - **Add SSH keys:** "Paste public keys" → paste the line from step 4.
   - **Boot volume:** "Specify a custom boot volume size" → **150 GB**.
   - **Create.**
   - If it says **"Out of host capacity"**, Oracle has no free Arm machine in your region right now. Try another *availability domain* if the list has one (the India regions have only AD-1), or let the laptop keep retrying for you:
     1. Profile menu (top right) → **User settings** → **API keys** → **Add API key** → **Download private key** → **Add**.
     2. On the laptop, save the private key as `~/.oci/oci_api_key.pem`, then paste the "Configuration file preview" text into `~/.oci/config` and change its `key_file=` line to `key_file=~/.oci/oci_api_key.pem`. Then run `chmod 600 ~/.oci/*`.
     3. If **Networking → Virtual cloud networks** is empty: **Start VCN Wizard** → **Create VCN with Internet Connectivity** → keep the defaults → **Create**.
     4. Run this and leave the laptop on (Ctrl+C stops it):
        ```bash
        uv pip install --python .venv/bin/python oci
        .venv/bin/python deploy/oracle-retry.py
        ```
        It asks every ~2 minutes for the same server as above (2 OCPUs, 12 GB, Ubuntu 24.04, 150 GB disk, your `id_rsa.pub` key) and prints `ubuntu@<IP>` once Oracle has room. That can take hours or days. Add `--ocpus 1 --memory 6` to ask for half the size, which gets through more often; the autopilot runs on it, with slower renders. It never asks for more than the free limit.
6. When it shows **Running**, copy the **Public IP address**.
7. Test the connection (type `yes` the first time):
   ```bash
   ssh ubuntu@<PUBLIC_IP>
   exit
   ```
   If it hangs, you're on a network that blocks SSH: switch to a hotspot or home Wi-Fi.

## Part 12 – Put the autopilot on the server (20 min, mostly waiting)
```bash
sh deploy/deploy.sh ubuntu@<PUBLIC_IP>
```
This clones the code from GitHub (`main`) onto the server, copies only your `secrets/` from the laptop, then on the server:
- installs ffmpeg, fonts and git;
- installs Python packages;
- downloads the free models;
- downloads the first songs;
- starts all the timers, the dashboard, the bot (only if Telegram is set up) and the hourly self-update.

**From now on the laptop isn't needed.** Every hour the server checks GitHub: when `main` has a new commit whose GitHub check passed, it updates itself, re-runs this setup, and tells you. To change a setting, edit the channel file on github.com (from your phone if you like) and commit it to `main`. The repository must stay public for this, or give the server its own read-only deploy key.

At the end you see the `doctor` list (all ✅) and the timers.

Kick off the first round now instead of waiting for the timers:
```bash
ssh ubuntu@<PUBLIC_IP> 'cd yt-autopilot && .venv/bin/python -m autopilot find'
```
What happens next:
- Within about an hour: "Today's trends" arrives (dashboard, email or Telegram).
- Within a few hours: the first previews. By default each one waits for your **Approve** (dashboard button, Telegram button, or a `YES` email reply), then uploads at the next slot as a **private** video (Part 15).

**You're done.** Everything below is for later.

---

## Part 13 – What a normal day looks like
- **Morning:** "Today's trends" (5 topics from YouTube charts and Google's hottest searches: news, hype, sports, games). For each one without free footage, the AI writes the Short from the trend data, after checking the latest facts on the web where it can (Claude, or Gemini's paid tier).
- **During the day:** previews. Look if you want, reply `NO` to stop a bad one, or ignore them.
- **3 times a day (12:30, 18:30, 21:00 IST):** a video goes live and you get the YouTube link.
- **Monday:** the weekly report image with views per day, subscribers vs 1,000 and watch hours vs 8,000, plus "make these next". The strategy updates itself.
- **Daily:** an "alive" message with the queue, the AI spend, and anything wrong (⚠️).
- **Telegram commands:**
  - `/status` – what's queued and when it goes live
  - `/budget` – AI spend against the caps
  - `/ideas` – what to make next
  - `/pause` – stop everything
  - `/resume` – start again
  - `/skip 12` – drop video #12

## Part 14 – The dashboard, and checking on the server
The dashboard shows the status, next and running jobs, failures, every video with its preview and **Approve / Skip / Redo** buttons, new source channels to allow, AI calls and spend, disk space, the last backup and upload, and recent events. It listens only on the server itself, so nothing is exposed to the internet. Open it through SSH:
```bash
ssh -N -L 8080:127.0.0.1:8080 ubuntu@<PUBLIC_IP>     # keep this running, then open http://localhost:8080
```
On a phone, an SSH app with port forwarding (for example Termius) does the same.

Checking by hand:
```bash
ssh ubuntu@<PUBLIC_IP>
cd yt-autopilot
.venv/bin/python -m autopilot doctor                 # health check
systemctl list-timers 'autopilot-*'                  # when each job runs next
journalctl -u 'autopilot@gaming_run' -n 50           # last log lines of a job (also: _find, _upload, _songs)
```

## Part 15 – Going public
Uploads start **private** (`"youtube_privacy": "private"`) so you can check the first ones in YouTube Studio.
1. On github.com, open `channels/gaming.json`, change `"youtube_privacy": "private"` to `"youtube_privacy": "public"`, and commit to `main`.
2. Within about an hour the server updates itself (Part 12). New uploads are public from then on; make the earlier ones public in YouTube Studio if you want them.

If YouTube shows them as "Locked: private" after that, do the audit (Part 10).

If you used the Zapier bridge (Part 9): change `"upload_via": "zapier"` back to `"upload_via": "api"` in `channels/gaming.json`, run `sh deploy/deploy.sh ubuntu@<PUBLIC_IP>`, and turn the Zap **off** in Zapier.

## Part 16 – Settings you can change (`channels/gaming.json`, then redeploy)
| Setting | Now | Meaning |
|---|---|---|
| `auto_approve_minutes` | null | `null` = every video waits for your OK (manual mode). A number = no reply for this long and it approves itself (automatic mode); `0` = no waiting |
| `youtube_privacy` | private | `public` only after YouTube's API audit passes (Part 15) |
| `upload_slots` | 12:30, 18:30, 21:00 | Go-live times (IST). Keep 3 if you use the Zapier bridge |
| `stock_per_day` | 2 | Stock-footage trend Shorts per day |
| `max_queue` | 6 | Stop making videos when this many are waiting (saves AI money and quota) |
| `regions` | IN, US | Countries whose trends to follow |
| `trend_seeds` | football, cricket, gaming… | Topics it also checks for fresh viral videos |
| `language`, `voice`, `voice_lang` | en, am_michael | For Hindi: `hi`, `hm_omega`, `hi`, plus `"caption_font": "Noto Sans Devanagari"` |
| `end_card` | Subscribe for daily trends! | Text shown in the last 3 seconds |
| `description_footer` | (empty) | Added to every description: affiliate links, sponsor email |
| `hashtags` | #Trending #Viral | Added to every description |

- **Logo watermark:** put a PNG at `assets/gaming/logo.png`.
- **Budget:** change `AUTOPILOT_DAILY_CAP` / `AUTOPILOT_30D_CAP` in `secrets/env`.
- **Applying changes:** commit the change to `main` on GitHub; the server picks it up within an hour. Changes to `secrets/env` need SSH: edit `~/yt-autopilot/secrets/env` on the server, then run `sh deploy/setup.sh` there.

## Part 17 – If something goes wrong
| Problem | Fix |
|---|---|
| `doctor`: Google login ❌ / "invalid_grant" | Run `python -m autopilot login` again on a computer with a browser, then copy `secrets/gaming-token.json` to the server (`scp`) |
| Login keeps expiring after a week | Part 3 step 5: the app must be **In production** |
| "Access blocked" on login | You're signed in to the wrong Google account, or a Brand Account. Use the channel's own Gmail |
| Videos sit in Drive and never upload | Check the Zap is **on** in Zapier and its last runs; the free plan may be out of tasks this month |
| Uploaded videos are private | That's the default: set `youtube_privacy` to `public` (Part 15). If YouTube itself locks them, do the audit (Part 10) |
| The server didn't update after a change | The dashboard's "Failed services" or `journalctl -u autopilot-update -n 30`: it waits until the commit's GitHub check passes |
| No previews arriving | Check the dashboard first. Then `doctor` for Email/Telegram, and the spam folder. The queue may be full (`/status`) |
| "AI budget cap or rate limit reached" | Working as intended: no AI could take the job now (Claude's cap, Gemini's free daily limit). The jobs continue in the next runs |
| Downloads fail with "Sign in to confirm you're not a bot" | YouTube is blocking the server: export YouTube cookies from your browser to `secrets/cookies.txt` and redeploy |
| "Out of host capacity" at Oracle | Another availability domain, or try later (often early morning) |
| Disk warning in the daily message | `ssh` in and run `.venv/bin/python -m autopilot maint`; old files are cleaned automatically |
| You want everything to stop | **Pause** in the dashboard, Telegram `/pause`, or `ssh` in and run `sudo systemctl stop 'autopilot-*'` |

## Part 18 – Costs
| Item | Cost |
|---|---|
| Oracle server, Pexels, ccMixter, Kaggle, Telegram, Gmail, Drive, YouTube APIs, GitHub (public repo) | $0 (details and sources: README → What it costs) |
| Gemini free tier (default) or local Ollama | $0 |
| Claude (optional: Opus 5.5, Batch API, incl. web research at $0.01 a search) | ~$10–18 a month. Hard caps: $0.70/day and $20 per 30 days; Gemini takes over when they're reached |

## Rules the autopilot keeps (so the channel isn't deleted)
- **Footage:** only Creative Commons clips, creators who gave written permission, your own footage, or Pexels stock.
  - Never match broadcasts, TV, movies or music videos: they bring copyright strikes, and 3 strikes delete the channel.
- **Songs:** only CC BY (ccMixter), AI-made, or yours. Never chart songs: labels claim the money.
- **Credits:** every description credits the clip creator and the song.
- **Content:** no graphic violence in the first 7 seconds; titles never copy recent ones; stock Shorts state only facts from the trending videos themselves.
