"""Audio + video helpers (ffmpeg).

Everything the bot offers - trim, tempo, pitch, effects, tags, cover art, the
output format - is applied in ONE ffmpeg pass wherever possible, so a
free-tier CPU spends its time on a single encode.
"""
import os
import subprocess
import time

MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024   # Telegram bot getFile cap (hard limit)
MAX_SEND_BYTES = 49 * 1024 * 1024       # stay under the 50 MB send cap
FFMPEG_TIMEOUT = 420                    # seconds
SR = 44100

EFFECTS = ("bass", "8d", "slowed", "spedup", "louder", "noise",
           "echo", "nightcore", "lofi", "vocal", "karaoke")
SPEEDS = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0)
FORMATS = ("mp3", "m4a", "ogg", "wav", "voice")
BITRATES = (128, 192, 320)
COVER_MODES = ("auto", "none", "frame", "mine")

VOICE_BITRATE = 64
OGG_BITRATE = 192


class ConvertError(Exception):
    """Message is safe to show the user as-is."""


# ---------------------------------------------------------------- running
def _run_ffmpeg(cmd, timeout=None, cancel=None):
    """Run ffmpeg so a job can be cancelled while it is still encoding.

    Returns (returncode, stderr_text). Raises ConvertError("cancelled") when
    the cancel flag is set, and a timeout error when it runs too long.
    """
    timeout = FFMPEG_TIMEOUT if timeout is None else timeout
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, text=True)
    started = time.time()
    while proc.poll() is None:
        if cancel is not None and cancel.is_set():
            proc.kill()
            proc.communicate()
            raise ConvertError("cancelled")
        if time.time() - started > timeout:
            proc.kill()
            proc.communicate()
            raise ConvertError("conversion took too long (try a shorter file)")
        time.sleep(0.15)
    _, err = proc.communicate()
    return proc.returncode, (err or "")


# ---------------------------------------------------------------- probing
def _run(cmd, timeout=60):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def has_audio_stream(path: str) -> bool:
    out = _run(["ffprobe", "-v", "error", "-select_streams", "a",
                "-show_entries", "stream=codec_type", "-of", "csv=p=0", path])
    return bool(out.stdout.strip())


def has_video_stream(path: str) -> bool:
    out = _run(["ffprobe", "-v", "error", "-select_streams", "v",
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
    info = {"duration": probe_duration(path),
            "size": os.path.getsize(path) if os.path.exists(path) else 0,
            "codec": probe_audio_codec(path)}
    out = _run(["ffprobe", "-v", "error", "-show_entries",
                "stream=codec_type:stream_disposition=attached_pic",
                "-of", "csv=p=0", path])
    info["cover"] = any(line.strip() == "video,1"
                        for line in out.stdout.splitlines())
    return info


def probe_loudness(path: str) -> dict:
    """Integrated loudness and true peak (analysis only, no re-encode)."""
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path,
                        "-af", "loudnorm=print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True)
    import json
    import re
    m = re.findall(r"\{[^{}]*\}", p.stderr or "", re.S)
    if not m:
        return {}
    try:
        d = json.loads(m[-1])
    except Exception:
        return {}
    return {"lufs": d.get("input_i"), "tp": d.get("input_tp"),
            "lra": d.get("input_lra")}


# ---------------------------------------------------------------- filters
def atempo_chain(factor: float) -> list:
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
    if "nightcore" in eff:
        t *= 1.25
    return t * float(speed or 1.0)


def build_filter_chain(effects=(), speed=1.0, pitch_change=False,
                       pitch_semitones=0.0, fade_in=0.0, fade_out=0.0,
                       remove_silence=False, duration=0.0, sr=SR) -> str:
    """One audio filtergraph.

    Order: pitch/tempo -> silence -> denoise -> karaoke -> colour effects
    -> fade -> loudness -> limiter.
    """
    eff = set(effects or ())
    chain = []

    tempo = effective_tempo(eff, speed)
    semis = float(pitch_semitones or 0.0)
    if "nightcore" in eff:
        semis += 3.0          # nightcore = faster AND higher

    if semis and abs(semis) > 1e-6:
        factor = 2.0 ** (semis / 12.0)
        chain.append(f"asetrate={int(sr * factor)}")
        chain.append(f"aresample={sr}")
        # undo the speed change asetrate introduced, then apply the tempo
        chain += atempo_chain(tempo / factor)
    elif pitch_change and abs(tempo - 1.0) > 1e-6:
        chain.append(f"asetrate={int(sr * tempo)}")
        chain.append(f"aresample={sr}")
    else:
        chain += atempo_chain(tempo)

    if remove_silence:
        chain.append("silenceremove=start_periods=1:start_threshold=-40dB:"
                     "start_silence=0.1:stop_periods=-1:stop_threshold=-40dB:"
                     "stop_silence=0.3")
    if "noise" in eff:
        chain.append("afftdn=nr=12:nf=-25")
    if "karaoke" in eff:
        # centre-channel cancellation: the lead vocal sits in the middle
        chain.append("pan=stereo|c0=c0-c1|c1=c1-c0")
        chain.append("volume=1.4")
    if "slowed" in eff:
        chain.append("aecho=0.8:0.85:60:0.35")
    if "echo" in eff:
        chain.append("aecho=0.8:0.9:120|240:0.3|0.2")
    if "lofi" in eff:
        chain.append("lowpass=f=3200")
        chain.append("acrusher=bits=10:mode=log:mix=0.25")
        chain.append("aecho=0.7:0.6:40:0.2")
    if "vocal" in eff:
        chain.append("equalizer=f=2500:t=q:w=1.5:g=4")
        chain.append("equalizer=f=320:t=q:w=1:g=-2")
    if "bass" in eff:
        chain.append("bass=g=7:f=95:width_type=o:width=2")
    if "8d" in eff:
        chain.append("apulsator=hz=0.09:amount=1:width=1:mode=sine")
        chain.append("volume=1.6")
    if fade_in:
        chain.append(f"afade=t=in:st=0:d={float(fade_in):.2f}")
    if fade_out:
        if duration:
            start = max(0.0, float(duration) - float(fade_out))
            chain.append(f"afade=t=out:st={start:.2f}:d={float(fade_out):.2f}")
        else:
            chain.append(f"afade=t=out:st=0:d={float(fade_out):.2f}")
    if "louder" in eff:
        chain.append("loudnorm=I=-9:TP=-1.5:LRA=11")
        chain.append(f"aresample={sr}")
    chain.append("alimiter=limit=0.89:level=0")   # -1 dBFS, zero clipping
    return ",".join(chain)


def describe_steps(effects=(), speed=1.0, pitch_change=False, trim=None,
                   fmt="mp3", bitrate=192, pitch_semitones=0.0,
                   fade_in=0.0, fade_out=0.0, remove_silence=False) -> str:
    eff = set(effects or ())
    parts = []
    if trim and (trim[0] or trim[1]):
        parts.append("Trim")
    tempo = effective_tempo(eff, speed)
    if abs(tempo - 1.0) > 1e-6:
        parts.append(f"Speed x{tempo:g}")
    if pitch_semitones:
        parts.append(f"Pitch {pitch_semitones:+g} semitone")
    labels = {"slowed": "Reverb", "echo": "Echo", "lofi": "LoFi",
              "vocal": "Vocal boost", "karaoke": "Karaoke", "bass": "Bass",
              "8d": "8D", "louder": "Louder", "noise": "Noise clean"}
    for key in ("slowed", "echo", "lofi", "vocal", "karaoke", "bass", "8d",
                "louder", "noise"):
        if key in eff:
            parts.append(labels[key])
    if remove_silence:
        parts.append("Silence cut")
    if fade_in or fade_out:
        parts.append("Fade")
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
    if fmt == "ogg":
        return ["-c:a", "libvorbis", "-b:a", f"{min(int(bitrate), OGG_BITRATE)}k"]
    if fmt == "wav":
        return ["-c:a", "pcm_s16le"]
    if fmt == "voice":
        return ["-c:a", "libopus", "-b:a", f"{VOICE_BITRATE}k",
                "-ar", "48000", "-ac", "1"]
    raise ConvertError(f"unsupported format {fmt}")


def extract_cover(src: str, dst: str, at: float = 0.0) -> bool:
    """Grab one video frame as a JPEG cover. False when there is no video."""
    if not has_video_stream(src):
        return False
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
           "-ss", f"{max(0.0, float(at)):.2f}", "-i", src,
           "-frames:v", "1", "-q:v", "3", dst]
    p = _run(cmd, timeout=120)
    return p.returncode == 0 and os.path.exists(dst) and os.path.getsize(dst) > 0


def convert(src: str, dst: str, effects=(), speed=1.0, pitch_change=False,
            pitch_semitones=0.0, fmt="mp3", bitrate=192, trim_start=None,
            trim_end=None, fade_in=0.0, fade_out=0.0, remove_silence=False,
            title=None, artist=None, album=None, cover=None,
            cancel=None) -> dict:
    """Encode src's audio to dst with every selected option in one pass."""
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

    # -t is an OUTPUT duration, so a tempo change has to be divided out of it
    tempo = effective_tempo(effects, speed)

    def _out_len(seconds: float) -> float:
        return max(0.1, float(seconds) / (tempo if tempo > 0 else 1.0))

    out_dur = 0.0
    if trim_start and trim_end:
        out_dur = _out_len(trim_end - trim_start)
    elif trim_end:
        out_dur = _out_len(trim_end)
    elif trim_start:
        out_dur = _out_len(max(0.1, probe_duration(src) - trim_start))
    else:
        out_dur = _out_len(probe_duration(src))

    # voice notes, WAV and OGG carry no cover art (ogg/vorbis cannot hold an
    # attached picture stream; asking for one makes ffmpeg write no packets)
    use_cover = (bool(cover) and os.path.exists(cover)
                 and fmt not in ("voice", "wav", "ogg"))

    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    if trim_start:
        cmd += ["-ss", f"{trim_start:.3f}"]
    cmd += ["-i", src]
    if use_cover:
        cmd += ["-i", cover]

    # -t is an OUTPUT option: after every -i
    if trim_start and trim_end:
        cmd += ["-t", f"{_out_len(trim_end - trim_start):.3f}"]
    elif trim_end:
        cmd += ["-t", f"{_out_len(trim_end):.3f}"]

    cmd += ["-map", "0:a:0", "-sn", "-dn"]
    if use_cover:
        cmd += ["-map", "1:v:0", "-c:v", "mjpeg", "-disposition:v",
                "attached_pic"]
    else:
        cmd += ["-vn"]

    cmd += ["-af", build_filter_chain(
        effects, speed, pitch_change, pitch_semitones, fade_in, fade_out,
        remove_silence, out_dur)]
    cmd += _audio_args(fmt, bitrate)

    if title:
        cmd += ["-metadata", f"title={title}"]
    if artist:
        cmd += ["-metadata", f"artist={artist}"]
    if album:
        cmd += ["-metadata", f"album={album}"]
    if use_cover:
        cmd += ["-metadata:s:v", "title=Album cover",
                "-metadata:s:v", "comment=Cover (front)"]
    cmd.append(dst)

    rc, err = _run_ffmpeg(cmd, cancel=cancel)
    if rc != 0:
        msg = (err or "").strip().splitlines()
        detail = msg[-1][:160] if msg else "ffmpeg failed"
        raise ConvertError(f"ffmpeg could not process this file ({detail})")
    if not os.path.exists(dst) or os.path.getsize(dst) == 0:
        raise ConvertError("conversion produced an empty file")
    size = os.path.getsize(dst)
    if size > MAX_SEND_BYTES:
        raise ConvertError("the result is too large for Telegram to send back")
    return {"size": size, "duration": probe_duration(dst),
            "codec": probe_audio_codec(dst)}


def convert_join(sources, dst: str, **kw) -> dict:
    """Join 2-3 files into one, then apply the usual options in one pass."""
    fmt = kw.get("fmt", "mp3")
    if fmt not in FORMATS:
        raise ConvertError("unsupported format")
    sources = [s for s in sources if s]
    if len(sources) < 2:
        raise ConvertError("need at least two files to join")
    for s in sources:
        if not has_audio_stream(s):
            raise ConvertError("one of the files has no audio track")

    chain = build_filter_chain(
        kw.get("effects") or (), kw.get("speed") or 1.0,
        kw.get("pitch_change") or False, kw.get("pitch_semitones") or 0.0,
        kw.get("fade_in") or 0.0, kw.get("fade_out") or 0.0,
        bool(kw.get("remove_silence")), 0.0)

    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    for s in sources:
        cmd += ["-i", s]
    parts = []
    labels = ""
    for i in range(len(sources)):
        parts.append(f"[{i}:a]aresample={SR},"
                     f"aformat=sample_fmts=fltp:channel_layouts=stereo[a{i}]")
        labels += f"[a{i}]"
    graph = ";".join(parts) + f";{labels}concat=n={len(sources)}:v=0:a=1[cat]"
    graph += f";[cat]{chain}[out]"
    cmd += ["-filter_complex", graph, "-map", "[out]", "-sn", "-dn"]
    cmd += _audio_args(fmt, int(kw.get("bitrate") or 192))
    if kw.get("title"):
        cmd += ["-metadata", f"title={kw['title']}"]
    if kw.get("artist"):
        cmd += ["-metadata", f"artist={kw['artist']}"]
    cmd.append(dst)

    rc, err = _run_ffmpeg(cmd, cancel=kw.get("cancel"))
    if rc != 0:
        msg = (err or "").strip().splitlines()
        detail = msg[-1][:160] if msg else "ffmpeg failed"
        raise ConvertError(f"ffmpeg could not process these files ({detail})")
    if not os.path.exists(dst) or os.path.getsize(dst) == 0:
        raise ConvertError("join produced an empty file")
    return {"size": os.path.getsize(dst), "duration": probe_duration(dst),
            "codec": probe_audio_codec(dst), "parts": len(sources)}


def convert_split(src: str, dst_a: str, dst_b: str, **kw) -> dict:
    """Cut src in two halves in a single ffmpeg pass (same options both sides).

    Returns {"a": {...}, "b": {...}, "mid": seconds}.
    """
    fmt = kw.get("fmt", "mp3")
    if fmt not in FORMATS:
        raise ConvertError("unsupported format")
    if not has_audio_stream(src):
        raise ConvertError("this file has no audio track")
    total = probe_duration(src)
    if not total or total < 1.0:
        raise ConvertError("this file is too short to split")
    mid = round(total / 2.0, 3)

    tempo = effective_tempo(kw.get("effects") or (), kw.get("speed") or 1.0)
    def _len(seconds):
        return max(0.1, float(seconds) / (tempo if tempo > 0 else 1.0))

    chain = build_filter_chain(
        kw.get("effects") or (), kw.get("speed") or 1.0,
        kw.get("pitch_change") or False, kw.get("pitch_semitones") or 0.0,
        kw.get("fade_in") or 0.0, kw.get("fade_out") or 0.0,
        bool(kw.get("remove_silence")), _len(mid))
    audio_args = _audio_args(fmt, int(kw.get("bitrate") or 192))

    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", src,
           "-map", "0:a:0", "-sn", "-dn", "-vn"]
    for dst, length in ((dst_a, mid), (dst_b, total - mid)):
        cmd += ["-t", f"{_len(length):.3f}", "-af", chain] + audio_args + [dst]

    rc, err = _run_ffmpeg(cmd, cancel=kw.get("cancel"))
    if rc != 0:
        msg = (err or "").strip().splitlines()
        detail = msg[-1][:160] if msg else "ffmpeg failed"
        raise ConvertError(f"ffmpeg could not process this file ({detail})")
    out = {"mid": mid}
    for key, dst in (("a", dst_a), ("b", dst_b)):
        if not os.path.exists(dst) or os.path.getsize(dst) == 0:
            raise ConvertError("split produced an empty file")
        out[key] = {"size": os.path.getsize(dst), "duration": probe_duration(dst),
                    "codec": probe_audio_codec(dst)}
    return out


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


# ------------------------------------------------------------------ video out
VIDEO_FORMATS = ("video", "gif", "thumb")


def compress_video(src: str, dst: str, crf: int = 28, max_height: int = 720,
                   cancel=None) -> dict:
    """Re-encode a video smaller (H.264/AAC) in one pass."""
    if not has_video_stream(src):
        raise ConvertError("this file has no video track")
    scale = (f"scale=-2:'min({max_height},ih)'")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", src,
           "-vf", scale, "-c:v", "libx264", "-preset", "veryfast",
           "-crf", str(crf), "-pix_fmt", "yuv420p", "-c:a", "aac",
           "-b:a", "96k", "-movflags", "+faststart", dst]
    _run_ffmpeg(cmd, cancel=cancel)
    info = probe_summary(dst)
    info["video"] = True
    return info


def video_to_gif(src: str, dst: str, start: float = 0.0, seconds: float = 6.0,
                 width: int = 480, fps: int = 12, cancel=None) -> dict:
    """One-pass GIF: palettegen + paletteuse through a split filter."""
    if not has_video_stream(src):
        raise ConvertError("this file has no video track")
    total = probe_duration(src)
    seconds = max(1.0, min(seconds, total - start)) if total else seconds
    vf = (f"fps={fps},scale={width}:-2:flags=lanczos,"
          "split[a][b];[a]palettegen[p];[b][p]paletteuse")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
           "-ss", f"{max(0.0, start):.2f}", "-t", f"{seconds:.2f}", "-i", src,
           "-vf", vf, "-loop", "0", dst]
    _run_ffmpeg(cmd, cancel=cancel)
    info = probe_summary(dst)
    info["video"] = True
    return info


def video_thumbnail(src: str, dst: str, at: float = 1.0, cancel=None) -> dict:
    """Grab one frame as a JPEG."""
    if not has_video_stream(src):
        raise ConvertError("this file has no video track")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
           "-ss", f"{max(0.0, at):.2f}", "-i", src, "-frames:v", "1",
           "-q:v", "3", dst]
    _run_ffmpeg(cmd, cancel=cancel)
    return {"duration": 0.0, "size": os.path.getsize(dst), "codec": "mjpeg",
            "video": True}
