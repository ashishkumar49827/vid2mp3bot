"""Audio conversion helpers (ffmpeg).

Everything the bot offers - trim, tempo/speed, effects, tags, cover art and
the output format - is applied in ONE ffmpeg pass, so a free-tier CPU spends
its time on a single encode.
"""
import os
import subprocess

MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024   # Telegram bot getFile cap (hard limit)
MAX_SEND_BYTES = 49 * 1024 * 1024       # stay under the 50 MB send cap
FFMPEG_TIMEOUT = 420                    # seconds
SR = 44100

EFFECTS = ("bass", "8d", "slowed", "spedup", "louder", "noise")
SPEEDS = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0)
FORMATS = ("mp3", "m4a", "voice")
BITRATES = (128, 192, 320)
COVER_MODES = ("auto", "none")

VOICE_BITRATE = 64


class ConvertError(Exception):
    """Message is safe to show the user as-is."""


# ---------------------------------------------------------------- probing
def _run(cmd, timeout=60):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def has_audio_stream(path: str) -> bool:
    out = _run(["ffprobe", "-v", "error", "-select_streams", "a",
                "-show_entries", "stream=codec_type", "-of", "csv=p=0", path])
    return bool(out.stdout.strip())


def probe_duration(path: str) -> float:
    out = _run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "csv=p=0", path])
    try:
        return max(0.0, float(out.stdout.strip()))
    except ValueError:
        return 0.0


def probe_audio_codec(path: str) -> str:
    out = _run(["ffprobe", "-v", "error", "-select_streams", "a:0",
                "-show_entries", "stream=codec_name", "-of", "csv=p=0", path])
    return out.stdout.strip()


def probe_format(path: str) -> str:
    out = _run(["ffprobe", "-v", "error", "-show_entries", "format=format_name",
                "-of", "csv=p=0", path])
    return out.stdout.strip()


def probe_summary(path: str) -> dict:
    """duration / size / codec / cover presence, for tests and logs."""
    info = {"duration": probe_duration(path),
            "size": os.path.getsize(path) if os.path.exists(path) else 0,
            "codec": probe_audio_codec(path)}
    out = _run(["ffprobe", "-v", "error", "-show_entries",
                "stream=codec_type:stream_disposition=attached_pic",
                "-of", "csv=p=0", path])
    info["cover"] = any(line.strip() == "video,1"
                        for line in out.stdout.splitlines())
    return info


# ---------------------------------------------------------------- filters
def atempo_chain(factor: float) -> list:
    """atempo takes 0.5-2.0 per instance; chain the rest."""
    f = float(factor)
    out = []
    while f > 2.0:
        out.append(2.0)
        f /= 2.0
    while f < 0.5:
        out.append(0.5)
        f /= 0.5
    if abs(f - 1.0) > 1e-6:
        out.append(f)
    return [f"atempo={x:.6f}" for x in out]


def effective_tempo(effects, speed=1.0) -> float:
    eff = set(effects or ())
    t = 1.0
    if "slowed" in eff:
        t *= 0.85
    if "spedup" in eff:
        t *= 1.15
    return t * float(speed or 1.0)


def build_filter_chain(effects=(), speed=1.0, pitch_change=False, sr=SR) -> str:
    """One audio filtergraph. Order matters:
    tempo -> denoise -> reverb -> bass -> 8D -> loudness -> limiter."""
    eff = set(effects or ())
    chain = []
    tempo = effective_tempo(eff, speed)
    if pitch_change and abs(tempo - 1.0) > 1e-6:
        chain.append(f"asetrate={int(sr * tempo)}")   # pitch moves with speed
        chain.append(f"aresample={sr}")
    else:
        chain += atempo_chain(tempo)
    if "noise" in eff:
        chain.append("afftdn=nr=12:nf=-25")
    if "slowed" in eff:
        chain.append("aecho=0.8:0.85:60:0.35")
    if "bass" in eff:
        chain.append("bass=g=7:f=95:width_type=o:width=2")
    if "8d" in eff:
        chain.append("apulsator=hz=0.09:amount=1:width=1:mode=sine")
        chain.append("volume=1.6")        # panning costs ~4 dB of level
    if "louder" in eff:
        chain.append("loudnorm=I=-9:TP=-1.5:LRA=11")
        chain.append(f"aresample={sr}")   # loudnorm resamples to 48 kHz
    chain.append("alimiter=limit=0.89:level=0")   # -1 dBFS, zero clipping
    return ",".join(chain)


def describe_steps(effects=(), speed=1.0, pitch_change=False, trim=None,
                   fmt="mp3", bitrate=192) -> str:
    """Short human list of what will be applied (for the progress message)."""
    eff = set(effects or ())
    parts = []
    if trim and (trim[0] or trim[1]):
        parts.append("Trim")
    tempo = effective_tempo(eff, speed)
    if abs(tempo - 1.0) > 1e-6:
        parts.append(f"Speed x{tempo:g}")
    for key, label in (("slowed", "Reverb"), ("bass", "Bass"), ("8d", "8D"),
                       ("louder", "Louder"), ("noise", "Noise clean")):
        if key in eff:
            parts.append(label)
    if fmt == "voice":
        parts.append("Voice")
    else:
        parts.append(f"{fmt.upper()} {bitrate}k")
    return " + ".join(parts)


# ---------------------------------------------------------------- convert
def _audio_args(fmt: str, bitrate: int) -> list:
    if fmt == "mp3":
        return ["-c:a", "libmp3lame", "-b:a", f"{int(bitrate)}k",
                "-id3v2_version", "3"]
    if fmt == "m4a":
        return ["-c:a", "aac", "-b:a", f"{int(bitrate)}k",
                "-movflags", "+faststart"]
    if fmt == "voice":
        return ["-c:a", "libopus", "-b:a", f"{VOICE_BITRATE}k",
                "-ar", "48000", "-ac", "1"]
    raise ConvertError(f"unsupported format {fmt}")


def convert(src: str, dst: str, effects=(), speed=1.0, pitch_change=False,
            fmt="mp3", bitrate=192, trim_start=None, trim_end=None,
            title=None, artist=None, cover=None) -> dict:
    """Encode src's audio to dst with every selected option in one pass.

    Returns {"size", "duration", "codec"}. Raises ConvertError with a
    user-safe message.
    """
    if fmt not in FORMATS:
        raise ConvertError("unsupported format")
    if not has_audio_stream(src):
        raise ConvertError("this file has no audio track")

    trim_start = float(trim_start) if trim_start else None
    trim_end = float(trim_end) if trim_end else None
    if trim_start:
        total = probe_duration(src)
        if total and trim_start >= total - 0.2:
            raise ConvertError("trim start is after the end of the file")
    if trim_start and trim_end and trim_end <= trim_start:
        raise ConvertError("trim end must be after trim start")

    # voice notes carry no cover art, and an OGG container cannot hold one
    use_cover = bool(cover) and os.path.exists(cover) and fmt != "voice"

    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    if trim_start:
        cmd += ["-ss", f"{trim_start:.3f}"]          # fast input seek
    cmd += ["-i", src]
    if use_cover:
        cmd += ["-i", cover]

    # NOTE: -t is an OUTPUT option, so it must come after every -i
    if trim_start and trim_end:
        cmd += ["-t", f"{max(0.1, trim_end - trim_start):.3f}"]
    elif trim_end:
        cmd += ["-t", f"{trim_end:.3f}"]

    cmd += ["-map", "0:a:0", "-sn", "-dn"]
    if use_cover:
        cmd += ["-map", "1:v:0", "-c:v", "mjpeg"]
        if fmt == "m4a":
            cmd += ["-disposition:v", "attached_pic"]
        else:
            cmd += ["-disposition:v", "attached_pic"]
    else:
        cmd += ["-vn"]

    cmd += ["-af", build_filter_chain(effects, speed, pitch_change)]
    cmd += _audio_args(fmt, bitrate)

    if title:
        cmd += ["-metadata", f"title={title}"]
    if artist:
        cmd += ["-metadata", f"artist={artist}"]
    if use_cover and fmt != "voice":
        cmd += ["-metadata:s:v", "title=Album cover",
                "-metadata:s:v", "comment=Cover (front)"]
    cmd.append(dst)

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=FFMPEG_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise ConvertError("conversion took too long (try a shorter file)")
    if proc.returncode != 0:
        msg = (proc.stderr or "").strip().splitlines()
        detail = msg[-1][:160] if msg else "ffmpeg failed"
        raise ConvertError(f"ffmpeg could not process this file ({detail})")
    if not os.path.exists(dst) or os.path.getsize(dst) == 0:
        raise ConvertError("conversion produced an empty file")
    size = os.path.getsize(dst)
    if size > MAX_SEND_BYTES:
        raise ConvertError("the result is too large for Telegram to send back")
    return {"size": size, "duration": probe_duration(dst),
            "codec": probe_audio_codec(dst)}


def video_to_mp3(src_path: str, dst_path: str) -> int:
    """Legacy plain conversion (kept so the old call path still works)."""
    if not has_audio_stream(src_path):
        raise ConvertError("this video has no audio track")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
           "-i", src_path, "-vn", "-sn", "-dn",
           "-codec:a", "libmp3lame", "-q:a", "2", dst_path]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=FFMPEG_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise ConvertError("conversion took too long (try a shorter video)")
    if proc.returncode != 0:
        raise ConvertError("ffmpeg could not read this file")
    size = os.path.getsize(dst_path) if os.path.exists(dst_path) else 0
    if size == 0:
        raise ConvertError("conversion produced an empty file")
    return size
