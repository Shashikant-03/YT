# Privacy policy – yt-autopilot

yt-autopilot is a private tool used by one person to manage their own YouTube channel. It is not offered to anyone else.

**What it accesses.** With the channel owner's permission (Google OAuth), it uses:
- the YouTube Data API, to upload the owner's videos and set their titles, descriptions, thumbnails, captions and playlists, to read and reply to comments on the owner's channel, and to search public videos;
- the YouTube Analytics API, to read the owner's channel statistics;
- Google Drive, to read and write files in folders the tool uses.
- Gmail, to send the owner preview emails and read the owner's replies to them.

**What it stores.** It stores video metadata, statistics and its own settings on the owner's private server and in the owner's Google Drive. It does not collect data about viewers or commenters beyond the public comment text it replies to.

**Sharing.** No data is sold or shared. To write titles, descriptions and comment replies, it sends video frames, transcripts, statistics and comment text to Anthropic's Claude API (under Anthropic's commercial terms) and, when Claude is not configured or cannot answer, to Google's Gemini API (under the Gemini API Additional Terms of Service). On Gemini's free tier, Google may use this content to improve its products. If a local Ollama model is configured, that content stays on the owner's server.

**Revoking access.** Remove access at any time at https://myaccount.google.com/permissions. YouTube's Terms of Service (https://www.youtube.com/t/terms) and Google's Privacy Policy (https://policies.google.com/privacy) apply.

**Contact:** the channel owner, through the channel's About page.
