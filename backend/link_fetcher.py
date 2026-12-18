import os
import tempfile
from urllib.parse import urlparse

import audio_processor

SUPPORTED_HOSTS = (
    "youtube.com", "youtu.be", "instagram.com", "instagr.am",
    "facebook.com", "fb.watch", "fb.com",
)


def is_supported_url(url):
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in SUPPORTED_HOSTS)


def download_audio(url, cfg, temp_dir):
    if not is_supported_url(url):
        raise ValueError("Unsupported link. Use a YouTube, Instagram or Facebook URL.")
    try:
        import yt_dlp
    except ImportError as exc:
        raise RuntimeError("yt-dlp is not installed. Run: pip install -r requirements.txt") from exc

    os.makedirs(temp_dir, exist_ok=True)
    workdir = tempfile.mkdtemp(prefix="link_", dir=temp_dir)
    opts = {
        "format": "bestaudio/best",
        "outtmpl": os.path.join(workdir, "%(id)s.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": 30,
        "retries": 2,
    }
    ffmpeg = audio_processor.ffmpeg_bin(cfg)
    if ffmpeg:
        opts["ffmpeg_location"] = os.path.dirname(ffmpeg) or ffmpeg
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            path = ydl.prepare_filename(info)
            if not os.path.isfile(path):
                downloads = info.get("requested_downloads") or []
                if downloads and os.path.isfile(downloads[0].get("filepath", "")):
                    path = downloads[0]["filepath"]
            if not os.path.isfile(path):
                for name in sorted(os.listdir(workdir)):
                    candidate = os.path.join(workdir, name)
                    if os.path.isfile(candidate) and not name.endswith((".part", ".ytdl")):
                        path = candidate
                        break
    except Exception as exc:  # noqa: BLE001 - surface yt-dlp errors to the client
        raise RuntimeError(str(exc)) from exc
    if not os.path.isfile(path):
        raise RuntimeError("Could not fetch audio from the link")
    return path, workdir
