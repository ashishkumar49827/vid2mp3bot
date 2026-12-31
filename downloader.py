"""Optional: accept a link instead of a file, using yt-dlp (free, self-hosted).

Telegram's Bot API caps bot downloads at 20 MB, so a link is the only way to
handle long songs/videos. yt-dlp runs as a subprocess on the server.

Nothing here promises a download will work: YouTube routinely answers a
datacenter IP with "Sign in to confirm you're not a bot", and that is reported
to the user in plain words instead of a stack trace.
"""
import json
import os
import re
import shutil
import subprocess

MAX_DURATION = 900                    # 15 minutes
MAX_BYTES = 80 * 1024 * 1024          # hard stop for the audio download
PROBE_TIMEOUT = 90
DOWNLOAD_TIMEOUT = 420

URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)

_BOT_CHECK = ("sign in to confirm", "not a bot", "confirm you're not a bot",
              "cookies", "captcha")


class LinkError(Exception):
    """Message is safe to show the user as-is."""


def looks_like_url(text: str) -> bool:
    return bool(text) and bool(URL_RE.search(text.strip()))


def find_url(text: str):
    m = URL_RE.search(text or "")
    return m.group(0) if m else None


def available() -> bool:
    return shutil.which("yt-dlp") is not None


def _reason(stderr: str) -> str:
    low = (stderr or "").lower()
    if any(k in low for k in _BOT_CHECK):
        return ("ye site server se bot check maang rahi hai (YouTube aksar "
                "aisa karta hai) — file bhej do")
    if "private" in low:
        return "ye video private hai"
    if "unavailable" in low or "removed" in low:
        return "ye video available nahi hai"
    if "country" in low or "geo" in low:
        return "ye video aapke region me block hai"
    if "unsupported url" in low:
        return "ye link support nahi karta"
    if "max-filesize" in low or "file is larger" in low:
        return "file bahut badi hai"
    if "timed out" in low or "timeout" in low:
        return "download me bahut time laga"
    return "link se audio nahi mila"


def probe(url: str) -> dict:
    """Title + duration before downloading anything heavy."""
    exe = shutil.which("yt-dlp")
    if not exe:
        raise LinkError("link support server par installed nahi hai")
    cmd = [exe, "--no-playlist", "--no-warnings", "--no-progress",
           "--skip-download", "-J", url]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=PROBE_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise LinkError("link check me bahut time laga")
    if p.returncode != 0:
        raise LinkError(_reason(p.stderr))
    try:
        info = json.loads(p.stdout)
    except Exception:
        raise LinkError("link ka data samajh nahi aaya")
    dur = float(info.get("duration") or 0)
    if dur and dur > MAX_DURATION:
        raise LinkError(
            f"ye {int(dur // 60)} minute ka hai — abhi {MAX_DURATION // 60} "
            "minute tak hi le sakta hoon")
    return {"title": info.get("title") or "audio", "duration": dur,
            "uploader": info.get("uploader") or ""}


def download(url: str, dest_dir: str) -> dict:
    """Fetch the audio (and thumbnail) into dest_dir.

    Returns {"path", "thumb", "title", "duration"}.
    """
    exe = shutil.which("yt-dlp")
    if not exe:
        raise LinkError("link support server par installed nahi hai")
    os.makedirs(dest_dir, exist_ok=True)
    out_tpl = os.path.join(dest_dir, "src.%(ext)s")
    cmd = [exe, "--no-playlist", "--no-warnings", "--no-progress",
           "-f", "bestaudio/best", "-x", "--audio-format", "m4a",
           "--audio-quality", "0",
           "--write-thumbnail", "--convert-thumbnails", "jpg",
           "--max-filesize", str(MAX_BYTES),
           "-o", out_tpl, url]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=DOWNLOAD_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise LinkError("download me bahut time laga")
    if p.returncode != 0:
        raise LinkError(_reason(p.stderr))
    audio = None
    thumb = None
    for name in os.listdir(dest_dir):
        full = os.path.join(dest_dir, name)
        if name.startswith("src.") and name.endswith((".jpg", ".jpeg",
                                                      ".webp", ".png")):
            thumb = full
        elif name.startswith("src."):
            audio = full
    if not audio or not os.path.exists(audio) or os.path.getsize(audio) == 0:
        raise LinkError("link se audio file nahi mili")
    if os.path.getsize(audio) > MAX_BYTES:
        raise LinkError("file bahut badi hai")
    return {"path": audio, "thumb": thumb}
