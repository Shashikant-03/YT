"""Google APIs: login, Creative Commons search, Drive inbox + Zapier bridge, direct upload, metadata, stats."""
import os
from datetime import datetime, timezone
from pathlib import Path

from . import db as dbm
from .config import SECRETS

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/gmail.send",  # email previews (approval without Telegram)
    "https://www.googleapis.com/auth/gmail.readonly",  # read your replies to them
]
CHUNK = 16 * 1024 * 1024


def token_path(ch):
    return SECRETS / f"{ch['name']}-token.json"


def login(ch):
    """One-time, on a machine with a browser. Copy secrets/<channel>-token.json to the server afterwards."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(str(SECRETS / "client_secret.json"), SCOPES)
    creds = flow.run_local_server(port=0, open_browser=True)
    path = token_path(ch)
    path.write_text(creds.to_json())
    os.chmod(path, 0o600)
    return path


def _creds(ch):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    path = token_path(ch)
    if not path.exists():
        raise RuntimeError(f"No Google login for '{ch['name']}'. Run: python -m autopilot login --channel {ch['name']}")
    creds = Credentials.from_authorized_user_file(str(path), SCOPES)
    if not creds.valid:
        creds.refresh(Request())
        path.write_text(creds.to_json())
    return creds


def svc(ch, name, version):
    from googleapiclient.discovery import build

    return build(name, version, credentials=_creds(ch), cache_discovery=False)


def ts(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def search_cc(ch, query, published_after):
    """Creative Commons videos only (search filter), with full details for the licence re-check."""
    yt = svc(ch, "youtube", "v3")
    res = yt.search().list(part="id", q=query, type="video", videoLicense="creativeCommon", order="viewCount",
                           publishedAfter=iso(published_after), maxResults=25).execute()
    ids = [it["id"]["videoId"] for it in res.get("items", [])]
    if not ids:
        return []
    return yt.videos().list(part="snippet,contentDetails,status,statistics", id=",".join(ids)).execute().get("items", [])


def _folder(ch, con, drive, kind):
    name = ch["drive_folders"].get(kind) or f"autopilot-{ch['name']}-{kind}"
    key = f"drive_folder:{ch['name']}:{kind}"
    fid = dbm.get(con, key)
    if not fid:
        q = f"mimeType='application/vnd.google-apps.folder' and name='{name}' and trashed=false"
        found = drive.files().list(q=q, fields="files(id)").execute()["files"]
        fid = found[0]["id"] if found else drive.files().create(
            body={"name": name, "mimeType": "application/vnd.google-apps.folder"}, fields="id").execute()["id"]
        dbm.put(con, key, fid)
    return fid


def pull_inbox(ch, con, dest_dir):
    """Your own recordings dropped in Drive inbox/: download, then move to Drive's bin (recoverable 30 days)."""
    from googleapiclient.http import MediaIoBaseDownload

    drive = svc(ch, "drive", "v3")
    fid = _folder(ch, con, drive, "inbox")
    files = drive.files().list(q=f"'{fid}' in parents and trashed=false and mimeType contains 'video/'",
                               fields="files(id,name)").execute()["files"]
    for f in files:
        path = Path(dest_dir) / f"own_{f['id']}{Path(f['name']).suffix or '.mp4'}"
        with open(path, "wb") as fh:
            dl = MediaIoBaseDownload(fh, drive.files().get_media(fileId=f["id"]), chunksize=CHUNK)
            done = False
            while not done:
                _, done = dl.next_chunk()
        drive.files().update(fileId=f["id"], body={"trashed": True}).execute()
        yield f["name"], path


def bridge_upload(ch, con, file, title, description):
    """Zapier bridge: Drive file name = YouTube title, file description = YouTube description."""
    from googleapiclient.http import MediaFileUpload

    drive = svc(ch, "drive", "v3")
    media = MediaFileUpload(str(file), mimetype="video/mp4", resumable=True, chunksize=CHUNK)
    req = drive.files().create(body={"name": title, "description": description,
                                     "parents": [_folder(ch, con, drive, "upload")]}, media_body=media, fields="id")
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    return resp["id"]


def drive_delete(ch, file_id):
    from googleapiclient.errors import HttpError

    try:
        svc(ch, "drive", "v3").files().delete(fileId=file_id).execute()
    except HttpError as e:
        if e.resp.status != 404:
            raise


def find_upload(ch, con, title, since):
    """A video already on the channel with this title, uploaded since `since` (by Zapier, or by an API upload whose
    run was cut short before it was recorded): newest uploads with the same title."""
    yt = svc(ch, "youtube", "v3")
    key = f"uploads_playlist:{ch['name']}"
    pl = dbm.get(con, key)
    if not pl:
        me = yt.channels().list(part="contentDetails", mine=True).execute()["items"][0]
        pl = me["contentDetails"]["relatedPlaylists"]["uploads"]
        dbm.put(con, key, pl)
    items = yt.playlistItems().list(part="snippet", playlistId=pl, maxResults=15).execute().get("items", [])
    for it in items:
        sn = it["snippet"]
        if sn["title"].strip() == title.strip() and ts(sn["publishedAt"]) >= since - 600:
            return sn["resourceId"]["videoId"]
    return None


def direct_upload(ch, file, title, description, tags, lang, publish_at=None, synthetic=False):
    """Privacy comes from the channel's "youtube_privacy" (default "private"). Set it to "public" only after the API
    project passed YouTube's audit: before that, YouTube locks API uploads to private anyway."""
    from googleapiclient.http import MediaFileUpload

    status = {"privacyStatus": "private" if publish_at else ch.get("youtube_privacy", "private"), "selfDeclaredMadeForKids": False,
              "containsSyntheticMedia": bool(synthetic)}
    if publish_at:
        status["publishAt"] = iso(publish_at)
    body = {"snippet": {"title": title, "description": description, "tags": tags, "categoryId": ch.get("category_id", "20"),
                        "defaultLanguage": lang, "defaultAudioLanguage": lang}, "status": status}
    req = svc(ch, "youtube", "v3").videos().insert(
        part="snippet,status", body=body, media_body=MediaFileUpload(str(file), mimetype="video/mp4", resumable=True, chunksize=CHUNK))
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    return resp["id"]


def apply_metadata(ch, yt_id, kind, title, description, tags, lang, thumb=None, srt=None, set_snippet=True, synthetic=False):
    """Everything after the upload. Each optional step fails on its own; returns a list of problems."""
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    yt, problems = svc(ch, "youtube", "v3"), []
    if set_snippet:
        yt.videos().update(part="snippet", body={"id": yt_id, "snippet": {
            "title": title, "description": description, "tags": tags, "categoryId": ch.get("category_id", "20"),
            "defaultLanguage": lang, "defaultAudioLanguage": lang}}).execute()
    steps = []
    if thumb:
        steps.append(("thumbnail", lambda: yt.thumbnails().set(
            videoId=yt_id, media_body=MediaFileUpload(str(thumb), mimetype="image/jpeg")).execute()))
    if srt:
        steps.append(("captions", lambda: yt.captions().insert(
            part="snippet", body={"snippet": {"videoId": yt_id, "language": lang, "name": "", "isDraft": False}},
            media_body=MediaFileUpload(str(srt), mimetype="application/octet-stream")).execute()))
    if synthetic:  # YouTube's label for realistic AI footage; keep the other status fields as they are
        def label():
            status = yt.videos().list(part="status", id=yt_id).execute()["items"][0]["status"]
            keep = {k: status[k] for k in ("privacyStatus", "embeddable", "license", "publicStatsViewable",
                                           "selfDeclaredMadeForKids", "publishAt") if k in status}
            yt.videos().update(part="status", body={"id": yt_id, "status": dict(keep, containsSyntheticMedia=True)}).execute()
        steps.append(("AI label", label))
    playlist = ch.get("playlists", {}).get(kind)
    if playlist:
        steps.append(("playlist", lambda: yt.playlistItems().insert(part="snippet", body={"snippet": {
            "playlistId": playlist, "resourceId": {"kind": "youtube#video", "videoId": yt_id}}}).execute()))
    for name, step in steps:
        try:
            step()
        except HttpError as e:
            problems.append(f"{name}: {e.reason if hasattr(e, 'reason') else e}")
    return problems


def video_stats(ch, ids, start_day, end_day):
    """Per-video totals from YouTube Analytics for the date range (YYYY-MM-DD)."""
    if not ids:
        return []
    an = svc(ch, "youtubeAnalytics", "v2")
    rows = []
    for i in range(0, len(ids), 50):
        res = an.reports().query(ids="channel==MINE", startDate=start_day, endDate=end_day, dimensions="video",
                                 metrics="views,estimatedMinutesWatched,averageViewPercentage,subscribersGained,likes,comments",
                                 filters="video==" + ",".join(ids[i:i + 50]), maxResults=200).execute()
        rows += res.get("rows", [])
    return rows


def channel_totals(ch):
    yt = svc(ch, "youtube", "v3")
    me = yt.channels().list(part="statistics", mine=True).execute()["items"][0]["statistics"]
    return {"subscribers": int(me.get("subscriberCount", 0)), "views": int(me.get("viewCount", 0)),
            "videos": int(me.get("videoCount", 0))}


def watch_hours_365(ch, today):
    an = svc(ch, "youtubeAnalytics", "v2")
    start = datetime.fromtimestamp(datetime.fromisoformat(today).timestamp() - 365 * 86400).strftime("%Y-%m-%d")
    res = an.reports().query(ids="channel==MINE", startDate=start, endDate=today, metrics="estimatedMinutesWatched").execute()
    rows = res.get("rows") or [[0]]
    return rows[0][0] / 60


def my_channel_id(ch, con):
    key = f"channel_id:{ch['name']}"
    cid = dbm.get(con, key)
    if not cid:
        cid = svc(ch, "youtube", "v3").channels().list(part="id", mine=True).execute()["items"][0]["id"]
        dbm.put(con, key, cid)
    return cid


def trending(ch, query, published_after, n=15):
    """Most-viewed recent videos for a topic (any licence: research only, never downloaded)."""
    yt = svc(ch, "youtube", "v3")
    res = yt.search().list(part="id", q=query, type="video", order="viewCount", publishedAfter=iso(published_after),
                           maxResults=n).execute()
    ids = [it["id"]["videoId"] for it in res.get("items", [])]
    if not ids:
        return []
    items = yt.videos().list(part="snippet,statistics", id=",".join(ids)).execute().get("items", [])
    return [_trend_item(i) for i in items]


def comment_threads(ch, con, max_results=50):
    res = svc(ch, "youtube", "v3").commentThreads().list(
        part="snippet", allThreadsRelatedToChannelId=my_channel_id(ch, con), order="time",
        maxResults=max_results, textFormat="plainText").execute()
    out = []
    for t in res.get("items", []):
        top = t["snippet"]["topLevelComment"]["snippet"]
        out.append({"id": t["id"], "video_id": t["snippet"].get("videoId"), "text": top["textDisplay"][:500],
                    "author_channel": top.get("authorChannelId", {}).get("value"),
                    "replies": t["snippet"].get("totalReplyCount", 0)})
    return out


def reply(ch, thread_id, text):
    svc(ch, "youtube", "v3").comments().insert(part="snippet", body={"snippet": {"parentId": thread_id, "textOriginal": text}}).execute()


def set_localizations(ch, yt_id, lang, localizations):
    yt = svc(ch, "youtube", "v3")
    snip = yt.videos().list(part="snippet", id=yt_id).execute()["items"][0]["snippet"]
    body = {"id": yt_id, "localizations": localizations,
            "snippet": {"title": snip["title"], "description": snip.get("description", ""), "tags": snip.get("tags", []),
                        "categoryId": snip["categoryId"], "defaultLanguage": lang}}
    yt.videos().update(part="snippet,localizations", body=body).execute()


def backup(ch, con, path, name):
    """Replace <name> in the Drive backup folder with the file at path."""
    from googleapiclient.http import MediaFileUpload

    drive = svc(ch, "drive", "v3")
    fid = _folder(ch, con, drive, "backup")
    found = drive.files().list(q=f"'{fid}' in parents and name='{name}' and trashed=false", fields="files(id)").execute()["files"]
    media = MediaFileUpload(str(path), mimetype="application/octet-stream", resumable=True)
    if found:
        drive.files().update(fileId=found[0]["id"], media_body=media).execute()
    else:
        drive.files().create(body={"name": name, "parents": [fid]}, media_body=media, fields="id").execute()


def most_popular(ch, region, n=25):
    """YouTube's most-popular chart for a region (since July 2025: trending music, movies and gaming)."""
    res = svc(ch, "youtube", "v3").videos().list(part="snippet,statistics", chart="mostPopular", regionCode=region,
                                                  maxResults=n).execute()
    return [_trend_item(i) for i in res.get("items", [])]


def _trend_item(i):
    sn = i["snippet"]
    return {"title": sn["title"], "channel": sn["channelTitle"], "views": int(i["statistics"].get("viewCount", 0)),
            "tags": sn.get("tags", [])[:8], "about": sn.get("description", "")[:300]}
