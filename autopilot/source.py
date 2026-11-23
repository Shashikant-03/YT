"""Download licensed source videos with yt-dlp."""
import shutil

from .config import ROOT, SECRETS


def ydl_opts(**extra):
    opts = {
        "quiet": True,
        "noprogress": True,
        "noplaylist": True,
        # Office network re-signs TLS (Cloudflare WARP): use the system CA store instead of certifi's bundle.
        "compat_opts": {"no-certifi"},
    }
    # YouTube needs a JS runtime (+ yt-dlp-ejs) to unlock all formats. deno is yt-dlp's default (the VM installs it);
    # this laptop only has node.
    if not shutil.which("deno") and shutil.which("node"):
        opts["js_runtimes"] = {"node": {}}
    if (ROOT / "bin" / "ffmpeg").exists():
        opts["ffmpeg_location"] = str(ROOT / "bin")
    cookies = SECRETS / "cookies.txt"  # helps when YouTube bot-checks a server IP
    if cookies.exists():
        opts["cookiefile"] = str(cookies)
    return dict(opts, **extra)


class NotCreativeCommons(Exception):
    pass


def download(video_id, dest_dir, require_cc=False, url=None):
    """Returns (mp4 path, yt-dlp info: license, title, channel...). require_cc checks the licence before downloading."""
    import yt_dlp

    opts = ydl_opts(
        format="bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080][ext=mp4]/bv*[height<=1080]+ba/b",
        merge_output_format="mp4",
        outtmpl=str(dest_dir / f"{video_id}.%(ext)s"),
        max_filesize=3 * 1024**3,
    )
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url or f"https://www.youtube.com/watch?v={video_id}", download=False)
        lic = info.get("license") or ""
        if require_cc and "creative commons" not in lic.lower():
            raise NotCreativeCommons(lic or "standard YouTube licence")
        info = ydl.process_ie_result(info, download=True)
        return ydl.prepare_filename(info).rsplit(".", 1)[0] + ".mp4", info
