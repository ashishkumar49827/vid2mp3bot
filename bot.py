"""Video / audio to MP3 Telegram bot - with Trim, Effects, Speed, Title+cover
and Format, all free.

Webhook mode (default; for free hosts such as Render) or long-poll mode
(--poll) for local runs. Raw Bot API over aiohttp; conversion via
ffmpeg/libmp3lame (real MP3 encode).

Delivery semantics (explicit, no stronger claim is made):
- At-least-once per update while the service is up. An in-memory per-update
  state machine (processing/done/failed) drives webhook answers:
  processing -> 503 (Telegram keeps retrying), done -> 200, failed ->
  re-run once. The conversion job runs as a tracked task that survives the
  webhook connection closing, so Telegram's ~60s response timeout cannot
  kill a long conversion.
- NOT durable across instance restarts: if the host kills the instance
  after the audio was sent but before Telegram's final ack is consumed,
  one duplicate can be sent after restart.
- Chat state (settings, the edit session, file history) is a JSON file on
  local disk: it survives a process restart but not a redeploy on a host
  with ephemeral disk.
"""
import asyncio
import os
import re
import subprocess
import sys
import tempfile
import threading
import time

from aiohttp import web, ClientSession, FormData, ClientTimeout

import converter
import downloader
from converter import (MAX_DOWNLOAD_BYTES, ConvertError, convert,
                       convert_join, convert_split, describe_steps,
                       extract_cover, probe_duration)
from store import Store
from remote_store import UpstashState, restore
from texts import LANG_NAMES, LANGS, t

TOKEN = os.environ.get("BOT_TOKEN", "")
API = f"https://api.telegram.org/bot{TOKEN}"
FILE_API = f"https://api.telegram.org/file/bot{TOKEN}"
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")
PORT = int(os.environ.get("PORT", "8080"))
MAX_PARALLEL = int(os.environ.get("MAX_PARALLEL", "2"))
ACK_DEADLINE = 45          # answer Telegram within this many seconds
JOB_TIMEOUT = 600          # hard cap for one conversion job
VIDEO_MAX_MB = 6           # free Render: bigger videos are too slow to fetch
ASR_DIR = os.environ.get("ASR_DIR", "/app/models")
ASR_TIMEOUT = 240          # seconds for one transcription
DOWNLOAD_TIMEOUT = ClientTimeout(total=300)
UPLOAD_TIMEOUT = ClientTimeout(total=300)
DATA_DIR = os.environ.get("DATA_DIR", "/tmp/vid2mp3")
LINK_SUPPORT = os.environ.get("LINK_SUPPORT", "1") == "1"
WEBHOOK_URL = os.environ.get("WEBHOOK_URL", "").strip()
CACHE_TTL = 2 * 3600

REMOTE = UpstashState()


def _mark_dirty():
    REMOTE.dirty = True


STORE = Store(on_change=_mark_dirty)

# update_id -> [state, ts]; state in {"processing", "done", "failed"}
_seen: dict = {}
_jobs = asyncio.Semaphore(MAX_PARALLEL)
_cancel: dict = {}          # chat_id -> threading.Event of the running job
_queue: dict = {}           # chat_id -> list of pending job specs
_groups: dict = {}          # (chat_id, media_group_id) -> {"items": [...], "task": ...}
_chat_busy: dict = {}


class FinalAnswer(Exception):
    """Job concluded with a user-visible answer; mark update done."""


# ------------------------------------------------------------------ helpers
def dur_fmt(sec) -> str:
    try:
        sec = float(sec or 0)
    except (TypeError, ValueError):
        return "0:00"
    m, s = divmod(int(round(sec)), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def parse_time(txt: str):
    txt = txt.strip()
    if not txt:
        return None
    try:
        if ":" in txt:
            v = 0.0
            for part in txt.split(":"):
                v = v * 60 + float(part or 0)
            return v
        return float(txt)
    except ValueError:
        return None


def parse_trim(text: str, dur: float = 0.0):
    """'0:30-1:45' | '30-105' | '0:30' | '-1:45' -> (start, end)."""
    t_ = text.strip().lower().replace(" ", "")
    m = re.fullmatch(r"(?:(?P<a>[\d:.]+))?[-–](?P<b>[\d:.]+)", t_)
    if m:
        start = parse_time(m.group("a")) if m.group("a") else None
        end = parse_time(m.group("b"))
    else:
        if not re.fullmatch(r"[\d:.]+", t_):
            return None
        start, end = parse_time(t_), None
    if start is None and end is None:
        return None
    if start is not None:
        start = max(0.0, start)
    if end is not None:
        end = max(0.1, end)
        if dur:
            end = min(end, dur)
    if start is not None and end is not None and end <= start:
        return None
    return (start, end)


def state(update_id: int):
    now = time.time()
    for k, v in list(_seen.items()):
        if now - v[1] > 24 * 3600:
            _seen.pop(k, None)
    entry = _seen.get(update_id)
    return entry[0] if entry else None


def set_state(update_id: int, st: str):
    _seen[update_id] = [st, time.time()]


# ------------------------------------------------------------------ telegram
class Api:
    """Thin Telegram client. Kept as one object so tests can swap it."""

    def __init__(self, session: ClientSession = None):
        self.session = session
        self.calls = []          # tests inspect this

    async def call(self, method, **kwargs):
        self.calls.append((method, kwargs))
        if self.session is None:
            return {"message_id": 1}
        async with self.session.post(f"{API}/{method}", json=kwargs) as r:
            data = await r.json()
        if not data.get("ok"):
            raise RuntimeError(f"{method} failed: {data}")
        return data["result"]

    async def send(self, chat_id, text, kb=None, reply_to=None):
        kw = {"chat_id": chat_id, "text": text,
              "disable_web_page_preview": True}
        if kb:
            kw["reply_markup"] = {"inline_keyboard": kb}
        if reply_to:
            kw["reply_to_message_id"] = reply_to
        return await self.call("sendMessage", **kw)

    async def edit(self, chat_id, message_id, text, kb=None, clear_kb=False):
        kw = {"chat_id": chat_id, "message_id": message_id, "text": text,
              "disable_web_page_preview": True}
        if kb:
            kw["reply_markup"] = {"inline_keyboard": kb}
        elif clear_kb:
            kw["reply_markup"] = {"inline_keyboard": []}
        return await self.call("editMessageText", **kw)

    async def ack(self, cb_id, text=None, alert=False):
        """Best effort: Telegram rejects ids older than a retry, and that must
        never turn into a failed update (which would be retried forever)."""
        kw = {"callback_query_id": cb_id}
        if text:
            kw["text"] = text
            kw["show_alert"] = alert
        try:
            return await self.call("answerCallbackQuery", **kw)
        except Exception as e:
            print(f"ack skipped: {e}", flush=True)
            return None

    async def get_file(self, file_id):
        return await self.call("getFile", file_id=file_id)

    async def download(self, file_path, dest):
        if self.session is None:
            raise ConvertError("download unavailable")
        async with self.session.get(f"{FILE_API}/{file_path}",
                                    timeout=DOWNLOAD_TIMEOUT) as r:
            if r.status != 200:
                raise ConvertError("could not download the file")
            with open(dest, "wb") as f:
                async for chunk in r.content.iter_chunked(1 << 20):
                    f.write(chunk)
        return dest

    async def send_audio(self, chat_id, path, filename, title, performer,
                         duration, caption, fmt="mp3"):
        form = FormData()
        form.add_field("chat_id", str(chat_id))
        with open(path, "rb") as fh:
            payload = fh.read()
        if fmt == "voice":
            form.add_field("voice", payload, filename=filename,
                           content_type="audio/ogg")
            form.add_field("duration", str(int(duration or 0)))
            if caption:
                form.add_field("caption", caption)
            return await self._post_form("sendVoice", form)
        form.add_field("audio", payload, filename=filename,
                       content_type="audio/mpeg" if fmt == "mp3"
                       else "audio/mp4")
        if title:
            form.add_field("title", title[:64])
        if performer:
            form.add_field("performer", performer[:64])
        form.add_field("duration", str(int(duration or 0)))
        if caption:
            form.add_field("caption", caption)
        return await self._post_form("sendAudio", form)

    async def send_document(self, chat_id, path, filename, caption):
        form = FormData()
        form.add_field("chat_id", str(chat_id))
        with open(path, "rb") as fh:
            payload = fh.read()
        form.add_field("document", payload, filename=filename)
        if caption:
            form.add_field("caption", caption)
        return await self._post_form("sendDocument", form)

    async def resend_audio(self, chat_id, file_id, caption, kind="audio"):
        if kind == "voice":
            return await self.call("sendVoice", chat_id=chat_id, voice=file_id,
                                   caption=caption)
        return await self.call("sendAudio", chat_id=chat_id, audio=file_id,
                               caption=caption)

    async def _post_form(self, method, form):
        if self.session is None:
            self.calls.append((method, {"form": True}))
            return {"audio": {"file_id": "test", "duration": 1, "file_size": 1}}
        async with self.session.post(f"{API}/{method}", data=form,
                                     timeout=UPLOAD_TIMEOUT) as r:
            data = await r.json()
        if not data.get("ok"):
            raise ConvertError("Telegram rejected the upload")
        return data["result"]


# ------------------------------------------------------------------ keyboards
def kb_cancel(lang):
    return kb([[(t(lang, "btn_cancel"), "cx")]])


def kb(rows):
    return [[{"text": txt, "callback_data": data} for txt, data in row]
            for row in rows]


def kb_main(lang):
    return kb([
        [(t(lang, "btn_settings"), "st"), (t(lang, "btn_files"), "fls")],
        [(t(lang, "btn_how"), "how"), (t(lang, "btn_lang"), "lang")],
        [(t(lang, "btn_text"), "asr")],
        [(t(lang, "btn_free"), "free"), (t(lang, "btn_invite"), "inv")],
    ])


def kb_result(lang):
    return kb([
        [(t(lang, "btn_trim"), "tr"), (t(lang, "btn_effects"), "ef")],
        [(t(lang, "btn_title"), "tt"), (t(lang, "btn_format"), "fm")],
        [(t(lang, "btn_ringtone"), "ring"), (t(lang, "btn_all"), "ao")],
        [(t(lang, "btn_join"), "jn")],
        [(t(lang, "btn_create"), "cr")],
    ])


def kb_join(lang, n=0):
    return kb([
        [(t(lang, "btn_join_now") + (f" ({n})" if n else ""), "jng")],
        [(t(lang, "btn_back"), "res")],
    ])


def kb_trim(lang, sess=None):
    sess = sess or {}
    fi = float(sess.get("fade_in") or 0)
    fo = float(sess.get("fade_out") or 0)
    sil = bool(sess.get("remove_silence"))
    return kb([
        [(t(lang, "start_m"), "trm:s-"), (t(lang, "start_p"), "trm:s+")],
        [(t(lang, "end_m"), "trm:e-"), (t(lang, "end_p"), "trm:e+")],
        [((f"✓ Fade in {fi:g}s" if fi else "Fade in 1s"), "fade:in"),
         ((f"✓ Fade out {fo:g}s" if fo else "Fade out 2s"), "fade:out")],
        [(("✓ " if sil else "") + t(lang, "silence_off"), "sil")],
        [(t(lang, "btn_ringtone"), "ring")],
        [(t(lang, "btn_split"), "sp")],
        [(t(lang, "btn_create"), "cr"), (t(lang, "btn_all"), "ao")],
        [(t(lang, "btn_back"), "res")],
    ])


def kb_effects(lang, sess):
    eff = set(sess.get("effects") or [])
    tick = lambda k: ("✓ " if k in eff else "") + t(lang, "eff_" + k)
    speed = float(sess.get("speed") or 1.0)
    sp = lambda v: ("✓ " if abs(speed - v) < 1e-6 else "") + f"x{v:g}"
    return kb([
        [(tick("bass"), "e:bass"), (tick("8d"), "e:8d")],
        [(tick("slowed"), "e:slowed"), (tick("spedup"), "e:spedup")],
        [(tick("nightcore"), "e:nightcore"), (tick("lofi"), "e:lofi")],
        [(tick("echo"), "e:echo"), (tick("vocal"), "e:vocal")],
        [(tick("karaoke"), "e:karaoke"), (tick("louder"), "e:louder")],
        [(tick("noise"), "e:noise")],
        [(sp(0.5), "s:0.5"), (sp(0.75), "s:0.75"), (sp(1.0), "s:1")],
        [(sp(1.25), "s:1.25"), (sp(1.5), "s:1.5"), (sp(2.0), "s:2")],
        [(t(lang, "pitch_on") if sess.get("pitch") else
          t(lang, "pitch_off"), "p")],
        [(t(lang, "btn_create"), "cr"), (t(lang, "btn_all"), "ao")],
        [(t(lang, "btn_back"), "res")],
    ])


def kb_title(lang, sess):
    cover = sess.get("cover") or "auto"
    mark = lambda m, txt: ("✓ " if cover == m else "") + t(lang, txt)
    return kb([
        [(t(lang, "ask_title").split(" (")[0], "ti"),
         (t(lang, "ask_artist").split(" (")[0], "ar")],
        [(t(lang, "ask_album").split(" (")[0], "al")],
        [(mark("auto", "cover_auto_btn"), "cm:auto"),
         (mark("none", "cover_none_btn"), "cm:none")],
        [(mark("mine", "cover_mine_btn"), "cm:mine")],
        [(mark("frame", "cover_frame_btn"), "cm:frame")],
        [(t(lang, "btn_create"), "cr"), (t(lang, "btn_all"), "ao")],
        [(t(lang, "btn_back"), "res")],
    ])


def kb_format(lang, sess):
    fmt = sess.get("fmt") or "mp3"
    bit = int(sess.get("bitrate") or 192)
    m = lambda v, txt: ("✓ " if fmt == v else "") + txt
    mb = lambda v: ("✓ " if bit == v else "") + str(v)
    return kb([
        [(m("mp3", t(lang, "fmt_mp3")), "f:mp3"), (m("m4a", t(lang, "fmt_m4a")), "f:m4a")],
        [(m("ogg", "OGG"), "f:ogg"), (m("wav", "WAV"), "f:wav")],
        [(m("voice", t(lang, "fmt_voice")), "f:voice")],
        [(m("video", t(lang, "fmt_video")), "f:video"),
         (m("gif", t(lang, "fmt_gif")), "f:gif"),
         (m("thumb", t(lang, "fmt_thumb")), "f:thumb")],
        [(mb(128), "b:128"), (mb(192), "b:192"), (mb(320), "b:320")],
        [(t(lang, "btn_create"), "cr"), (t(lang, "btn_all"), "ao")],
        [(t(lang, "btn_back"), "res")],
    ])


def kb_all(lang):
    return kb([
        [(t(lang, "btn_trim"), "tr"), (t(lang, "btn_effects"), "ef")],
        [(t(lang, "btn_title"), "tt"), (t(lang, "btn_format"), "fm")],
        [(t(lang, "btn_create"), "cr")],
        [(t(lang, "btn_reset"), "rs"), (t(lang, "btn_back"), "res")],
    ])


def kb_settings(lang, st):
    return kb([
        [(t(lang, "btn_mode_auto"), "set:mode:auto"),
         (t(lang, "btn_mode_edit"), "set:mode:edit")],
        [(t(lang, "btn_def_fmt").format(fmt=st["fmt"].upper()), "set:fmt")],
        [(t(lang, "btn_def_bit").format(bitrate=st["bitrate"]), "set:bit")],
        [(t(lang, "btn_def_artist"), "set:artist")],
        [(t(lang, "btn_def_cover").format(cover=st.get("cover", "auto")), "set:cover")],
        [(t(lang, "btn_lang") + f": {LANG_NAMES.get(st['lang'], 'Hinglish')}", "lang")],
        [(t(lang, "btn_back"), "m")],
    ])


def kb_lang(lang):
    return kb([[(("✓ " if lang == code else "") + LANG_NAMES[code], f"lg:{code}")
                for code in LANGS], [(t(lang, "btn_back"), "st")]])


def kb_files(lang, files):
    rows = [[(f"{i+1}. {(f.get('title') or 'audio')[:34]}", f"rf:{i}")]
            for i, f in enumerate(files[:20])]
    rows.append([(t(lang, "btn_back"), "m")])
    return kb(rows)


# ------------------------------------------------------------------ panels
def result_text(lang, sess, st):
    fmt = (sess.get("fmt") or st["fmt"]).upper()
    bit = sess.get("bitrate") or st["bitrate"]
    return t(lang, "result_hint") + f"\n\n{fmt} · {bit} kbps"


def trim_range(lang, sess):
    s, e = sess.get("trim_start"), sess.get("trim_end")
    if not s and not e:
        return t(lang, "trim_none")
    return f"{dur_fmt(s or 0)} – {dur_fmt(e) if e else '…'}"


def effects_on(lang, sess):
    eff = sess.get("effects") or []
    if not eff:
        return t(lang, "none_on")
    names = [t(lang, "eff_" + k) for k in
             ("bass", "8d", "slowed", "spedup", "louder", "noise") if k in eff]
    return ", ".join(names)


def cover_label(lang, sess):
    c = sess.get("cover") or "auto"
    if c == "mine":
        return t(lang, "cover_mine")
    if c == "none":
        return t(lang, "cover_none")
    if c == "frame":
        sec = sess.get("cover_frame")
        return t(lang, "cover_frame").format(sec=("?" if sec is None else f"{float(sec):g}"))
    return t(lang, "cover_auto")


def panel_all(lang, sess, st):
    return t(lang, "all_title").format(
        name=(sess.get("file_name") or "-"),
        trim=trim_range(lang, sess),
        effects=effects_on(lang, sess),
        speed=f"x{float(sess.get('speed') or 1):g}",
        title=sess.get("title") or t(lang, "no_title"),
        artist=sess.get("artist") or t(lang, "no_title"),
        cover=cover_label(lang, sess),
        fmt=(sess.get("fmt") or st["fmt"]).upper(),
        bitrate=sess.get("bitrate") or st["bitrate"])


async def show_panel(api: Api, chat_id, sess, text, keyboard):
    """Keep one panel message per chat and edit it in place."""
    mid = sess.get("msg_id")
    if mid:
        try:
            await api.edit(chat_id, mid, text, keyboard)
            return mid
        except Exception:
            pass
    res = await api.send(chat_id, text, keyboard)
    sess["msg_id"] = (res or {}).get("message_id")
    return sess["msg_id"]


# ------------------------------------------------------------------ file cache
def cache_paths(file_id):
    safe = re.sub(r"[^A-Za-z0-9_-]", "", file_id)[:80]
    base = os.path.join(DATA_DIR, "cache")
    return os.path.join(base, safe + ".bin"), os.path.join(base, safe + ".json")


def prune_cache():
    base = os.path.join(DATA_DIR, "cache")
    now = time.time()
    try:
        for name in os.listdir(base):
            p = os.path.join(base, name)
            if now - os.path.getmtime(p) > CACHE_TTL:
                os.unlink(p)
    except Exception:
        pass


async def fetch_source(api: Api, file_id, dest_dir, log=None):
    """Download a Telegram file once; reuse the cached copy for re-edits."""
    bin_path, meta_path = cache_paths(file_id)
    if os.path.exists(bin_path) and os.path.getsize(bin_path) > 0:
        return bin_path
    info = await api.get_file(file_id)
    fpath = info["file_path"]
    os.makedirs(os.path.dirname(bin_path), exist_ok=True)
    tmp = bin_path + ".part"
    await api.download(fpath, tmp)
    os.replace(tmp, bin_path)
    return bin_path


# ------------------------------------------------------------------ job
async def run_join(api: Api, chat_id, sess, st):
    """Join the collected files (2-3) into one and send it."""
    lang = st["lang"]
    files = list(sess.get("join_files") or [])
    if len(files) < 2:
        await api.send(chat_id, t(lang, "join_need_two"), kb_join(lang, len(files)))
        return
    fmt = sess.get("fmt") or st["fmt"]
    bit = int(sess.get("bitrate") or st["bitrate"])
    title = sess.get("title") or "Joined audio"

    if _chat_busy.get(chat_id) or _jobs.locked():
        await api.send(chat_id, t(lang, "busy"))
        return
    await _jobs.acquire()
    _chat_busy[chat_id] = True
    progress_id = None
    try:
        res = await api.send(chat_id, t(lang, "downloading"), kb_cancel(lang))
        progress_id = (res or {}).get("message_id")
        with tempfile.TemporaryDirectory() as td:
            sources = []
            for i, f in enumerate(files, 1):
                sources.append(await fetch_source(api, f["file_id"], td))
            ext = "ogg" if fmt == "voice" else fmt
            dst = os.path.join(td, "joined." + ext)
            try:
                await api.edit(chat_id, progress_id,
                               t(lang, "converting").format(steps="Join"))
            except Exception:
                pass
            loop = asyncio.get_running_loop()
            info = await asyncio.wait_for(
                loop.run_in_executor(
                    None,
                    lambda: convert_join(
                        sources, dst,
                        effects=sess.get("effects") or [],
                        speed=sess.get("speed") or 1.0,
                        pitch_change=sess.get("pitch") or False,
                        fmt=fmt, bitrate=bit, title=title,
                        pitch_semitones=sess.get("pitch_semitones") or 0.0,
                        fade_in=sess.get("fade_in") or 0.0,
                        fade_out=sess.get("fade_out") or 0.0,
                        remove_silence=bool(sess.get("remove_silence")))),
                timeout=JOB_TIMEOUT)
            caption = t(lang, "join_done").format(
                n=len(sources), dur=dur_fmt(info["duration"]),
                fmt=f"{fmt.upper()} {bit}k")
            fname = f"{title}.{ext}"
            if fmt == "voice":
                sent = await api.send_audio(chat_id, dst, fname, title, "",
                                            info["duration"], caption, "voice")
                file_id = (sent or {}).get("voice", {}).get("file_id")
            elif fmt == "mp3":
                sent = await api.send_audio(chat_id, dst, fname, title, "",
                                            info["duration"], caption, "mp3")
                file_id = (sent or {}).get("audio", {}).get("file_id")
            else:
                sent = await api.send_document(chat_id, dst, fname, caption)
                file_id = (sent or {}).get("document", {}).get("file_id")
            if file_id:
                STORE.add_file(chat_id, {"title": title, "fmt": fmt,
                                         "bitrate": bit, "dur": info["duration"],
                                         "file_id": file_id,
                                         "kind": "voice" if fmt == "voice"
                                         else "audio"})
            print(f"join chat={chat_id} parts={info['parts']}"
                  f" dur={info['duration']:.1f} size={info['size']}", flush=True)
        sess["step"] = None
        sess["join_files"] = []
        STORE.save()
        try:
            await api.edit(chat_id, progress_id, caption)
        except Exception:
            pass
    except ConvertError as e:
        await api.send(chat_id, t(lang, "failed").format(err=e))
    except asyncio.TimeoutError:
        await api.send(chat_id, t(lang, "failed").format(err="took too long"))
    except Exception as e:
        print("join error:", e, flush=True)
        await api.send(chat_id, t(lang, "failed").format(err=e))
    finally:
        _chat_busy.pop(chat_id, None)
        _cancel.pop(chat_id, None)
        _jobs.release()
        asyncio.create_task(drain_queue(api, chat_id))


async def drain_queue(api: Api, chat_id):
    """Run the next queued job for this chat, if any."""
    pending = _queue.get(chat_id) or []
    if not pending:
        return
    spec = pending.pop(0)
    try:
        st = STORE.settings(chat_id)
        sess = STORE.session(chat_id)
        sess.update({k: v for k, v in spec["sess"].items()
                     if k in ("trim_start", "trim_end", "effects", "speed",
                              "pitch", "pitch_semitones", "fade_in",
                              "fade_out", "remove_silence", "fmt",
                              "bitrate", "title", "artist", "album",
                              "cover", "cover_frame", "file_id",
                              "file_name", "src_dur", "auto_cover_id")})
        STORE.save()
        await run_job(api, chat_id, sess, st)
    except Exception as e:
        print("queue drain error:", e, flush=True)


async def run_batch(api: Api, chat_id, files, st):
    """Convert every file of a media group, one at a time."""
    lang = st["lang"]
    total = len(files)
    if not total:
        return
    res = await api.send(chat_id, t(lang, "batch_start").format(n=total))
    pid = (res or {}).get("message_id")
    done = 0
    for f in files:
        file_id, _size, fname, _kind, dur, thumb = f
        fmt = st["fmt"]
        bit = int(st["bitrate"])
        title = os.path.splitext(os.path.basename(fname or ""))[0] or "audio"
        await _jobs.acquire()
        _chat_busy[chat_id] = True
        try:
            with tempfile.TemporaryDirectory() as td:
                src = await fetch_source(api, file_id, td)
                ext = "ogg" if fmt == "voice" else fmt
                dst = os.path.join(td, "out." + ext)
                cover = None
                if fmt not in ("voice", "wav", "ogg") and thumb:
                    cover = os.path.join(td, "cover.jpg")
                    info = await api.get_file(thumb)
                    try:
                        await api.download(info["file_path"], cover)
                    except Exception:
                        cover = None
                loop = asyncio.get_running_loop()
                info = await asyncio.wait_for(
                    loop.run_in_executor(
                        None,
                        lambda: convert(src, dst, fmt=fmt, bitrate=bit,
                                        title=title,
                                        artist=st.get("artist") or None,
                                        cover=cover)),
                    timeout=JOB_TIMEOUT)
                caption = t(lang, "done").format(
                    dur=dur_fmt(info["duration"]), fmt=f"{fmt.upper()} {bit}k")
                out_name = f"{title}.{ext}"
                if fmt == "voice":
                    sent = await api.send_audio(chat_id, dst, out_name, title, "",
                                                info["duration"], caption, "voice")
                    fid = (sent or {}).get("voice", {}).get("file_id")
                elif fmt == "mp3":
                    sent = await api.send_audio(chat_id, dst, out_name, title, "",
                                                info["duration"], caption, "mp3")
                    fid = (sent or {}).get("audio", {}).get("file_id")
                else:
                    sent = await api.send_document(chat_id, dst, out_name, caption)
                    fid = (sent or {}).get("document", {}).get("file_id")
                if fid:
                    STORE.add_file(chat_id, {"title": title, "fmt": fmt,
                                             "bitrate": bit,
                                             "dur": info["duration"],
                                             "file_id": fid,
                                             "kind": "voice" if fmt == "voice"
                                             else "audio"})
                done += 1
                print(f"batch chat={chat_id} {done}/{total} fmt={fmt}"
                      f" dur={info['duration']:.1f}", flush=True)
                try:
                    await api.edit(chat_id, pid, t(lang, "batch_progress").format(
                        done=done, total=total))
                except Exception:
                    pass
        except ConvertError as e:
            await api.send(chat_id, t(lang, "failed").format(err=e))
        except Exception as e:
            print("batch item error:", e, flush=True)
            await api.send(chat_id, t(lang, "failed").format(err=e))
        finally:
            _chat_busy.pop(chat_id, None)
            _jobs.release()
    try:
        await api.edit(chat_id, pid, t(lang, "batch_done").format(
            done=done, total=total))
    except Exception:
        pass


async def _group_timer(api: Api, chat_id, gid, st):
    await asyncio.sleep(1.2)
    entry = _groups.pop((chat_id, gid), None)
    if not entry or not entry.get("items"):
        return
    await run_batch(api, chat_id, entry["items"], st)


async def collect_group(api: Api, chat_id, gid, found, st):
    entry = _groups.setdefault((chat_id, gid), {"items": []})
    entry["items"].append(found)
    if entry.get("task"):
        entry["task"].cancel()
    entry["task"] = asyncio.create_task(_group_timer(api, chat_id, gid, dict(st)))


async def run_split(api: Api, chat_id, sess, st):
    """Cut the current file in two halves and send both."""
    lang = st["lang"]
    fmt = sess.get("fmt") or st["fmt"]
    bit = int(sess.get("bitrate") or st["bitrate"])
    title = (sess.get("title") or os.path.splitext(sess.get("file_name") or "")[0]
             or "audio")
    trim = (sess.get("trim_start"), sess.get("trim_end"))

    if _chat_busy.get(chat_id) or _jobs.locked():
        await api.send(chat_id, t(lang, "busy"))
        return
    await _jobs.acquire()
    _chat_busy[chat_id] = True
    progress_id = None
    try:
        res = await api.send(chat_id, t(lang, "downloading"), kb_cancel(lang))
        progress_id = (res or {}).get("message_id")
        with tempfile.TemporaryDirectory() as td:
            src = await fetch_source(api, sess["file_id"], td)
            ext = "ogg" if fmt == "voice" else fmt
            a = os.path.join(td, "part1." + ext)
            b = os.path.join(td, "part2." + ext)
            try:
                await api.edit(chat_id, progress_id, t(lang, "converting").format(
                    steps="Split in 2"))
            except Exception:
                pass
            loop = asyncio.get_running_loop()
            info = await asyncio.wait_for(
                loop.run_in_executor(
                    None,
                    lambda: convert_split(
                        src, a, b,
                        effects=sess.get("effects") or [],
                        speed=sess.get("speed") or 1.0,
                        pitch_change=sess.get("pitch") or False,
                        fmt=fmt, bitrate=bit,
                        pitch_semitones=sess.get("pitch_semitones") or 0.0,
                        fade_in=sess.get("fade_in") or 0.0,
                        fade_out=sess.get("fade_out") or 0.0,
                        remove_silence=bool(sess.get("remove_silence")))),
                timeout=JOB_TIMEOUT)
            for i, (path, key) in enumerate(((a, "a"), (b, "b")), 1):
                caption = t(lang, "split_part").format(
                    part=i, dur=dur_fmt(info[key]["duration"]),
                    fmt=f"{fmt.upper()} {bit}k")
                fname = f"{title} (part {i}).{ext}"
                if fmt == "voice":
                    sent = await api.send_audio(chat_id, path, fname, title, "",
                                                info[key]["duration"], caption,
                                                "voice")
                    file_id = (sent or {}).get("voice", {}).get("file_id")
                elif fmt == "mp3":
                    sent = await api.send_audio(chat_id, path, fname, title, "",
                                                info[key]["duration"], caption,
                                                "mp3")
                    file_id = (sent or {}).get("audio", {}).get("file_id")
                else:
                    sent = await api.send_document(chat_id, path, fname, caption)
                    file_id = (sent or {}).get("document", {}).get("file_id")
                if file_id:
                    STORE.add_file(chat_id, {"title": f"{title} (part {i})",
                                             "fmt": fmt, "bitrate": bit,
                                             "dur": info[key]["duration"],
                                             "file_id": file_id,
                                             "kind": "voice" if fmt == "voice"
                                             else "audio"})
            print(f"split chat={chat_id} fmt={fmt} mid={info['mid']:.1f}"
                  f" a={info['a']['duration']:.1f} b={info['b']['duration']:.1f}",
                  flush=True)
        try:
            await api.edit(chat_id, progress_id, t(lang, "split_done"))
        except Exception:
            pass
    except ConvertError as e:
        await api.send(chat_id, t(lang, "failed").format(err=e))
    except asyncio.TimeoutError:
        await api.send(chat_id, t(lang, "failed").format(err="took too long"))
    except Exception as e:                      # never leave the chat hanging
        print("split error:", e, flush=True)
        await api.send(chat_id, t(lang, "failed").format(err=e))
    finally:
        _chat_busy.pop(chat_id, None)
        _jobs.release()


def _asr_text(raw: str) -> str:
    """Join the JSON arrays tinyasr_cli prints into one plain transcript."""
    import json
    parts = []
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line.startswith("["):
            continue
        try:
            items = json.loads(line)
        except Exception:
            continue
        for it in items:
            word = (it.get("text") or "").strip()
            if word:
                parts.append(word)
    return " ".join(parts).strip()


async def run_transcribe(api: Api, chat_id, sess, st, lang_code):
    """Transcribe the current file with tinyasr (one job at a time)."""
    lang = st["lang"]
    fid = sess.get("file_id")
    if not fid:
        await api.send(chat_id, t(lang, "asr_no_file"))
        return False
    if _chat_busy.get(chat_id):
        await api.send(chat_id, t(lang, "queued").format(n=1))
        return False
    await _jobs.acquire()
    _chat_busy[chat_id] = True
    try:
        await api.send(chat_id, t(lang, "asr_running"))
        loop = asyncio.get_running_loop()
        with tempfile.TemporaryDirectory() as td:
            src = await fetch_source(api, fid, td)
            raw_path = os.path.join(td, "a.f32")
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", src, "-ac", "1",
                            "-ar", "16000", "-f", "f32le", raw_path],
                           capture_output=True, timeout=180)
            model = os.path.join(ASR_DIR, "hi.tzf" if lang_code == "hi" else "en.tzf")
            vad = os.path.join(ASR_DIR, "vad.onnx")
            t0 = time.monotonic()
            proc = await asyncio.wait_for(
                loop.run_in_executor(None, lambda: subprocess.run(
                    ["tinyasr_cli", model, vad, lang_code, raw_path, "1"],
                    capture_output=True, text=True, timeout=ASR_TIMEOUT)),
                timeout=ASR_TIMEOUT + 30)
            secs = time.monotonic() - t0
            text = _asr_text(proc.stdout)
            if proc.returncode != 0 or not text:
                err = (proc.stderr or "no speech").strip().splitlines()[-1][:120]
                print(f"asr chat={chat_id} lang={lang_code} secs={secs:.1f} err={err}",
                      flush=True)
                await api.send(chat_id, t(lang, "asr_empty" if proc.returncode == 0
                                          else "asr_fail").format(err=err))
                return False
            print(f"asr chat={chat_id} lang={lang_code} secs={secs:.1f} chars={len(text)}",
                  flush=True)
            await api.send(chat_id, text[:4000])
            txt_path = os.path.join(td, "text.txt")
            with open(txt_path, "w", encoding="utf-8") as fh:
                fh.write(text)
            await api.send_document(chat_id, txt_path, "text.txt",
                                    t(lang, "asr_done").format(chars=len(text),
                                                               secs=int(secs)))
        return True
    except Exception as e:
        await api.send(chat_id, t(lang, "asr_fail").format(err=str(e)[:120]))
        return False
    finally:
        _chat_busy[chat_id] = False
        _jobs.release()


async def run_video_job(api: Api, chat_id, sess, st, progress_id=None):
    """Compress a video, cut a GIF, or grab a thumbnail."""
    lang = st["lang"]
    fmt = sess.get("fmt")
    ext = {"video": "mp4", "gif": "gif", "thumb": "jpg"}[fmt]
    if int(sess.get("file_size") or 0) > VIDEO_MAX_MB * 1024 * 1024:
        await api.send(chat_id, t(lang, "video_too_big").format(mb=VIDEO_MAX_MB))
        return False

    async def say(text, kb=None, clear_kb=False):
        nonlocal progress_id
        try:
            if progress_id:
                await api.edit(chat_id, progress_id, text, kb, clear_kb=clear_kb)
            else:
                res = await api.send(chat_id, text, kb)
                progress_id = (res or {}).get("message_id")
        except Exception:
            pass

    if _chat_busy.get(chat_id):
        pending = _queue.setdefault(chat_id, [])
        if len(pending) >= 3:
            await api.send(chat_id, t(lang, "queue_full"))
            return False
        pending.append({"sess": dict(sess), "st": dict(st), "kind": "job"})
        await api.send(chat_id, t(lang, "queued").format(n=len(pending)))
        return False

    await _jobs.acquire()
    _chat_busy[chat_id] = True
    _cancel[chat_id] = threading.Event()
    t0 = time.monotonic()
    try:
        await say(t(lang, "downloading"), kb_cancel(lang))
        with tempfile.TemporaryDirectory() as td:
            t_dl0 = time.monotonic()
            src = await fetch_source(api, sess["file_id"], td)
            t_dl = time.monotonic() - t_dl0
            in_size = os.path.getsize(src) if os.path.exists(src) else 0
            dst = os.path.join(td, "out." + ext)
            at = float(sess.get("cover_frame") or 1.0)
            ev = _cancel.get(chat_id)
            loop = asyncio.get_running_loop()
            t_cv0 = time.monotonic()
            if fmt == "video":
                fn = lambda: converter.compress_video(src, dst, cancel=ev)
            elif fmt == "gif":
                fn = lambda: converter.video_to_gif(src, dst, start=at, cancel=ev)
            else:
                fn = lambda: converter.video_thumbnail(src, dst, at=at, cancel=ev)
            info = await asyncio.wait_for(loop.run_in_executor(None, fn),
                                          timeout=JOB_TIMEOUT)
            t_cv = time.monotonic() - t_cv0
            await say(t(lang, "uploading"), clear_kb=True)
            out_size = info.get("size") or 0
            name = os.path.splitext(sess.get("file_name") or "video")[0] + "." + ext
            if fmt == "video":
                cap = (f"Video chhota: {in_size / 1048576:.1f} MB -> "
                       f"{out_size / 1048576:.1f} MB")
            elif fmt == "gif":
                cap = "GIF bana"
            else:
                cap = "Thumbnail"
            t_up0 = time.monotonic()
            await api.send_document(chat_id, dst, name, cap)
            print(f"vjob chat={chat_id} fmt={fmt} dur={info.get('duration', 0):.1f}"
                  f" in={in_size} out={out_size} secs={time.monotonic() - t0:.1f}"
                  f" dl={t_dl:.1f} conv={t_cv:.1f}"
                  f" up={time.monotonic() - t_up0:.1f}", flush=True)
        try:
            await api.edit(chat_id, progress_id, cap)
        except Exception:
            pass
        sess["msg_id"] = None
        await show_panel(api, chat_id, sess, result_text(lang, sess, st),
                         kb_result(lang))
        return True
    except ConvertError as e:
        await say(t(lang, "failed").format(err=str(e)), clear_kb=True)
        return False
    finally:
        _chat_busy[chat_id] = False
        _jobs.release()
        prune_cache()


async def run_job(api: Api, chat_id, sess, st, progress_id=None):
    """Convert the current session and send the result."""
    if (sess.get("fmt") or st["fmt"]) in converter.VIDEO_FORMATS:
        return await run_video_job(api, chat_id, sess, st, progress_id)
    lang = st["lang"]
    fmt = sess.get("fmt") or st["fmt"]
    bit = int(sess.get("bitrate") or st["bitrate"])
    title = (sess.get("title") or os.path.splitext(sess.get("file_name") or "")[0]
             or "audio")
    artist = sess.get("artist") or st.get("artist") or ""
    trim = (sess.get("trim_start"), sess.get("trim_end"))

    cancel_kb = kb_cancel(lang)

    async def say(text, kb=None, clear_kb=False):
        nonlocal progress_id
        try:
            if progress_id:
                await api.edit(chat_id, progress_id, text, kb, clear_kb=clear_kb)
            else:
                res = await api.send(chat_id, text, kb)
                progress_id = (res or {}).get("message_id")
        except Exception:
            pass

    if _chat_busy.get(chat_id):
        pending = _queue.setdefault(chat_id, [])
        if len(pending) >= 3:
            await api.send(chat_id, t(lang, "queue_full"))
            return
        pending.append({"sess": dict(sess), "st": dict(st), "kind": "job"})
        await api.send(chat_id, t(lang, "queued").format(n=len(pending)))
        return

    await _jobs.acquire()
    _chat_busy[chat_id] = True
    _cancel[chat_id] = threading.Event()
    t0 = time.monotonic()
    try:
        steps = describe_steps(sess.get("effects") or [], sess.get("speed") or 1.0,
                               sess.get("pitch") or False, trim, fmt, bit)
        await say(t(lang, "downloading"), cancel_kb)
        t_dl0 = time.monotonic()
        with tempfile.TemporaryDirectory() as td:
            local = sess.get("src_path")
            if local and os.path.exists(local):
                src = local
            else:
                src = await fetch_source(api, sess["file_id"], td)
            t_dl = time.monotonic() - t_dl0
            # cover art
            cover = None
            cid = sess.get("cover_file_id")
            if sess.get("cover") == "mine" and cid:
                cover = os.path.join(td, "cover.jpg")
                info = await api.get_file(cid)
                await api.download(info["file_path"], cover)
            elif sess.get("cover") == "auto" and sess.get("auto_cover_id"):
                cover = os.path.join(td, "cover.jpg")
                info = await api.get_file(sess["auto_cover_id"])
                await api.download(info["file_path"], cover)
            elif sess.get("cover") == "frame" and sess.get("cover_frame") is not None:
                cover = os.path.join(td, "cover.jpg")
                if not extract_cover(src, cover, float(sess["cover_frame"])):
                    cover = None
            elif sess.get("cover") == "auto" and sess.get("link_thumb") \
                    and os.path.exists(sess["link_thumb"]):
                cover = sess["link_thumb"]
            elif sess.get("cover") == "none":
                cover = None

            ext = "ogg" if fmt == "voice" else fmt      # every FORMATS entry maps to its own ext
            dst = os.path.join(td, "output." + ext)
            conv_text = t(lang, "converting").format(steps=steps)
            try:
                if progress_id:
                    await api.edit(chat_id, progress_id, conv_text, cancel_kb)
                else:
                    res = await api.send(chat_id, conv_text, cancel_kb)
                    progress_id = (res or {}).get("message_id")
            except Exception:
                pass
            t_cv0 = time.monotonic()
            loop = asyncio.get_running_loop()
            info = await asyncio.wait_for(
                loop.run_in_executor(
                    None,
                    lambda: convert(src, dst,
                                    effects=sess.get("effects") or [],
                                    speed=sess.get("speed") or 1.0,
                                    pitch_change=sess.get("pitch") or False,
                                    fmt=fmt, bitrate=bit,
                                    trim_start=trim[0], trim_end=trim[1],
                                    pitch_semitones=sess.get("pitch_semitones") or 0.0,
                                    fade_in=sess.get("fade_in") or 0.0,
                                    fade_out=sess.get("fade_out") or 0.0,
                                    remove_silence=bool(sess.get("remove_silence")),
                                    title=title, artist=artist,
                                    album=sess.get("album"), cover=cover,
                                    cancel=_cancel.get(chat_id))),
                timeout=JOB_TIMEOUT)
            t_cv = time.monotonic() - t_cv0
            try:
                if progress_id:
                    await api.edit(chat_id, progress_id, t(lang, "uploading"),
                                   clear_kb=True)
                else:
                    await say(t(lang, "uploading"))
            except Exception:
                pass
            t_up0 = time.monotonic()
            fname = f"{title}.{ext}"
            caption = t(lang, "done").format(dur=dur_fmt(info["duration"]),
                                             fmt=f"{fmt.upper()} {bit}k")
            if fmt == "voice":
                sent = await api.send_audio(chat_id, dst, fname, title, artist,
                                            info["duration"], caption, "voice")
                file_id = (sent or {}).get("voice", {}).get("file_id")
            elif fmt == "mp3":
                sent = await api.send_audio(chat_id, dst, fname, title, artist,
                                            info["duration"], caption, "mp3")
                file_id = (sent or {}).get("audio", {}).get("file_id")
            else:
                sent = await api.send_document(chat_id, dst, fname, caption)
                file_id = (sent or {}).get("document", {}).get("file_id")
            dt = time.monotonic() - t0
            print(f"job chat={chat_id} fmt={fmt} bit={bit} dur={info['duration']:.1f}"
                  f" size={info['size']} effects={sess.get('effects')}"
                  f" speed={sess.get('speed')} pitch={sess.get('pitch')}"
                  f" trim={trim} fade={sess.get('fade_in') or 0}/{sess.get('fade_out') or 0}"
                  f" sil={bool(sess.get('remove_silence'))}"
                  f" cover={sess.get('cover')}"
                  f" secs={dt:.1f} dl={t_dl:.1f}"
                  f" conv={t_cv:.1f} up={time.monotonic() - t_up0:.1f}",
                  flush=True)
        if file_id:
            STORE.add_file(chat_id, {"title": title, "fmt": fmt, "bitrate": bit,
                                     "dur": info["duration"], "file_id": file_id,
                                     "kind": "voice" if fmt == "voice" else "audio"})
        try:
            await api.edit(chat_id, progress_id,
                           t(lang, "done").format(dur=dur_fmt(info["duration"]),
                                                  fmt=f"{fmt.upper()} {bit}k"))
        except Exception:
            pass
        sess["msg_id"] = None
        await show_panel(api, chat_id, sess, result_text(lang, sess, st),
                         kb_result(lang))
        return True
    except ConvertError as e:
        await say(t(lang, "failed").format(err=str(e)), clear_kb=True)
        return False
    finally:
        _chat_busy[chat_id] = False
        _jobs.release()
        prune_cache()


# ------------------------------------------------------------------ handlers
def extract_file(msg: dict):
    """(file_id, size, name, kind, duration, thumb_id) for a video or audio."""
    for key in ("video", "video_note", "animation"):
        if key in msg:
            v = msg[key]
            thumb = v.get("thumbnail") or v.get("thumb") or {}
            return (v["file_id"], v.get("file_size", 0),
                    v.get("file_name") or f"{key}.mp4", "video",
                    v.get("duration", 0), thumb.get("file_id"))
    for key in ("audio", "voice"):
        if key in msg:
            a = msg[key]
            thumb = a.get("thumbnail") or a.get("thumb") or {}
            return (a["file_id"], a.get("file_size", 0),
                    a.get("file_name") or a.get("title") or "audio.mp3",
                    "audio", a.get("duration", 0), thumb.get("file_id"))
    doc = msg.get("document")
    if doc:
        mime = str(doc.get("mime_type", ""))
        if mime.startswith("video/") or mime.startswith("audio/"):
            return (doc["file_id"], doc.get("file_size", 0),
                    doc.get("file_name") or "file", mime.split("/")[0],
                    0, (doc.get("thumbnail") or {}).get("file_id"))
    return None


def largest_photo(msg: dict):
    photos = msg.get("photo") or []
    if not photos:
        return None
    return photos[-1].get("file_id")


async def on_start(api, chat_id, st, msg=None):
    name = ((msg or {}).get("from") or {}).get("first_name") or "boss"
    await api.send(chat_id, t(st["lang"], "start").format(name=name),
                   kb_main(st["lang"]))


async def on_settings(api, chat_id, st):
    lang = st["lang"]
    text = t(lang, "settings_title").format(
        mode=t(lang, "mode_auto" if st["mode"] == "auto" else "mode_edit"),
        fmt=st["fmt"].upper(), bitrate=st["bitrate"],
        artist=st.get("artist") or t(lang, "no_title"),
        cover=st.get("cover", "auto"), lang=LANG_NAMES.get(lang, "Hinglish"))
    await api.send(chat_id, text, kb_settings(lang, st))


async def on_files(api, chat_id, st):
    lang = st["lang"]
    files = STORE.files(chat_id)
    if not files:
        await api.send(chat_id, t(lang, "files_empty"), kb_main(lang))
        return
    lines = [t(lang, "files_title")]
    for i, f in enumerate(files[:20]):
        when = time.strftime("%d %b", time.localtime(f.get("ts", 0)))
        lines.append(t(lang, "files_line").format(
            i=i + 1, name=(f.get("title") or "audio")[:30],
            dur=dur_fmt(f.get("dur")), fmt=(f.get("fmt") or "mp3").upper(),
            bitrate=f.get("bitrate", ""), when=when))
    await api.send(chat_id, "\n".join(lines), kb_files(lang, files))


async def start_link(api: Api, chat_id, sess, st, url):
    """Probe -> download -> normal session, with progress in one message."""
    lang = st["lang"]
    res = await api.send(chat_id, t(lang, "link_check"))
    pid = (res or {}).get("message_id")
    loop = asyncio.get_running_loop()

    async def say(text):
        try:
            await api.edit(chat_id, pid, text)
        except Exception:
            pass

    try:
        info = await asyncio.wait_for(
            loop.run_in_executor(None, lambda: downloader.probe(url)), timeout=120)
    except downloader.LinkError as e:
        await say(t(lang, "link_failed").format(err=str(e)))
        return False
    except Exception:
        await say(t(lang, "link_failed").format(err="link check fail ho gaya"))
        return False

    await say(t(lang, "link_downloading").format(title=info["title"][:60]))
    dest = os.path.join(DATA_DIR, "links", str(abs(hash(url)) % (10 ** 12)))
    try:
        got = await asyncio.wait_for(
            loop.run_in_executor(None, lambda: downloader.download(url, dest)),
            timeout=JOB_TIMEOUT)
    except downloader.LinkError as e:
        await say(t(lang, "link_failed").format(err=str(e)))
        return False
    except Exception:
        await say(t(lang, "link_failed").format(err="download fail ho gaya"))
        return False

    sess.clear()
    sess.update({
        "file_id": None, "file_name": (info["title"] or "audio")[:80] + ".m4a",
        "file_size": os.path.getsize(got["path"]),
        "src_dur": info["duration"], "src_path": got["path"],
        "link_thumb": got.get("thumb"),
        "trim_start": None, "trim_end": None, "effects": [], "speed": 1.0,
        "pitch": False, "fmt": st["fmt"], "bitrate": st["bitrate"],
        "title": info["title"][:64], "artist": st.get("artist") or None,
        "cover": st.get("cover") or "auto", "cover_file_id": None,
        "auto_cover_id": None, "step": None, "msg_id": None,
        "updated": time.time(),
    })
    STORE.save()
    if st["mode"] == "edit":
        await show_panel(api, chat_id, sess, panel_all(lang, sess, st), kb_all(lang))
    else:
        await run_job(api, chat_id, sess, st, pid)
    return True


async def on_message(api: Api, msg: dict):
    chat_id = (msg.get("chat") or {}).get("id")
    if not chat_id:
        raise FinalAnswer()
    c = STORE.chat(chat_id)
    st = c["settings"]
    sess = c["session"]
    lang = st["lang"]
    text = (msg.get("text") or "").strip()
    step = sess.get("step")

    # ---- commands
    if text.startswith("/start") or text.startswith("/help"):
        sess["step"] = None
        STORE.save()
        await on_start(api, chat_id, st, msg)
        raise FinalAnswer()
    if text.startswith("/settings"):
        await on_settings(api, chat_id, st)
        raise FinalAnswer()
    if text.startswith("/files"):
        await on_files(api, chat_id, st)
        raise FinalAnswer()
    if text.startswith("/lang"):
        await api.send(chat_id, t(lang, "lang_title"), kb_lang(lang))
        raise FinalAnswer()

    # ---- photo: cover art
    if msg.get("photo"):
        fid = largest_photo(msg)
        if step == "cover":
            sess["cover"] = "mine"
            sess["cover_file_id"] = fid
            sess["step"] = None
            STORE.save()
            await show_panel(api, chat_id, sess,
                             t(lang, "title_title").format(
                                 title=sess.get("title") or t(lang, "no_title"),
                                 artist=sess.get("artist") or t(lang, "no_title"),
                                 cover=cover_label(lang, sess)),
                             kb_title(lang, sess))
        else:
            await api.send(chat_id, t(lang, "send_file"))
        raise FinalAnswer()

    # ---- an image sent as a file also works as the cover photo
    if step == "cover":
        _doc = msg.get("document") or {}
        _mime = str(_doc.get("mime_type") or "")
        _name = str(_doc.get("file_name") or "").lower()
        print(f"cover-doc mime={_mime!r} name={_name!r}", flush=True)
        if _mime.startswith("image/") or _name.endswith((".jpg", ".jpeg", ".png", ".webp")):
            sess["cover"] = "mine"
            sess["cover_file_id"] = _doc.get("file_id")
            sess["step"] = None
            STORE.save()
            await show_panel(api, chat_id, sess,
                             t(lang, "title_title").format(
                                 title=sess.get("title") or t(lang, "no_title"),
                                 artist=sess.get("artist") or t(lang, "no_title"),
                                 cover=cover_label(lang, sess)),
                             kb_title(lang, sess))
            raise FinalAnswer()

    # ---- a media group (3-4 files at once): batch convert
    found = extract_file(msg)
    if found and msg.get("media_group_id"):
        await collect_group(api, chat_id, msg["media_group_id"], found, st)
        raise FinalAnswer()

    # ---- collecting files for a join
    found = extract_file(msg)
    if found and step == "join":
        files = sess.setdefault("join_files", [])
        if len(files) >= 3:
            await api.send(chat_id, t(lang, "join_full"), kb_join(lang, len(files)))
            raise FinalAnswer()
        files.append({"file_id": found[0], "name": found[2],
                      "dur": found[4] or 0})
        STORE.save()
        await api.send(chat_id, t(lang, "join_got").format(
            n=len(files), name=found[2]), kb_join(lang, len(files)))
        raise FinalAnswer()

    # ---- a new video / audio file
    found = extract_file(msg)
    if found:
        file_id, fsize, fname, kind, dur, thumb = found
        if fsize and fsize > MAX_DOWNLOAD_BYTES:
            await api.send(chat_id, t(lang, "too_big"))
            raise FinalAnswer()
        # fresh session for the new file, keeping the chat's defaults
        sess.clear()
        sess.update({
            "file_id": file_id, "file_name": fname, "file_size": fsize,
            "src_dur": dur or 0, "trim_start": None, "trim_end": None,
            "effects": [], "speed": 1.0, "pitch": False,
            "pitch_semitones": 0.0, "fade_in": 0.0, "fade_out": 0.0,
            "remove_silence": False, "album": None, "cover_frame": None,
            "fmt": st["fmt"], "bitrate": st["bitrate"],
            "title": os.path.splitext(os.path.basename(fname or ""))[0] or None,
            "artist": st.get("artist") or None,
            "cover": st.get("cover") or "auto", "cover_file_id": None,
            "auto_cover_id": thumb, "step": None, "msg_id": None,
            "updated": time.time(),
        })
        STORE.save()
        if st["mode"] == "edit":
            await show_panel(api, chat_id, sess, panel_all(lang, sess, st),
                             kb_all(lang))
        else:
            res = await api.send(chat_id, t(lang, "downloading"), kb_cancel(lang))
            pid = (res or {}).get("message_id")
            ok = await run_job(api, chat_id, sess, st, pid)
            if not ok:
                raise FinalAnswer()
        raise FinalAnswer()

    # ---- a link instead of a file (only when link support is on)
    if text and step is None and LINK_SUPPORT and downloader.looks_like_url(text):
        url = downloader.find_url(text)
        await start_link(api, chat_id, sess, st, url)
        raise FinalAnswer()

    # ---- text input steps
    if text:
        if step == "trim":
            parsed = parse_trim(text, sess.get("src_dur") or 0)
            if not parsed:
                await api.send(chat_id, t(lang, "trim_bad"))
                raise FinalAnswer()
            sess["trim_start"], sess["trim_end"] = parsed
            sess["step"] = None
            STORE.save()
            await show_panel(api, chat_id, sess,
                             t(lang, "trim_title").format(
                                 range=trim_range(lang, sess)),
                             kb_trim(lang, sess))
            raise FinalAnswer()
        if step == "album":
            sess["album"] = None if text.lower() in ("skip", "-", "no") else text[:64]
            sess["step"] = None
            STORE.save()
            await show_panel(api, chat_id, sess,
                             t(lang, "title_title").format(
                                 title=sess.get("title") or t(lang, "no_title"),
                                 artist=sess.get("artist") or t(lang, "no_title"),
                                 cover=cover_label(lang, sess)),
                             kb_title(lang, sess))
            raise FinalAnswer()
        if step == "cover_frame":
            try:
                sec = float(text.replace(":", ".").strip())
            except ValueError:
                sec = None
            if sec is None or sec < 0:
                await api.send(chat_id, t(lang, "frame_bad"))
                raise FinalAnswer()
            sess["cover"] = "frame"
            sess["cover_frame"] = sec
            sess["step"] = None
            STORE.save()
            await show_panel(api, chat_id, sess,
                             t(lang, "title_title").format(
                                 title=sess.get("title") or t(lang, "no_title"),
                                 artist=sess.get("artist") or t(lang, "no_title"),
                                 cover=cover_label(lang, sess)),
                             kb_title(lang, sess))
            raise FinalAnswer()
        if step in ("title", "artist"):
            if text.lower() in ("skip", "-", "no"):
                value = None
            else:
                value = text[:64]
            sess["title" if step == "title" else "artist"] = value
            sess["step"] = None
            STORE.save()
            await show_panel(api, chat_id, sess,
                             t(lang, "title_title").format(
                                 title=sess.get("title") or t(lang, "no_title"),
                                 artist=sess.get("artist") or t(lang, "no_title"),
                                 cover=cover_label(lang, sess)),
                             kb_title(lang, sess))
            raise FinalAnswer()
        if step == "def_artist":
            st["artist"] = "" if text.lower() in ("skip", "-") else text[:64]
            sess["step"] = None
            STORE.save()
            await on_settings(api, chat_id, st)
            raise FinalAnswer()
        if step == "cover":
            sess["step"] = None
            STORE.save()
            await api.send(chat_id, t(lang, "ask_cover"))
            raise FinalAnswer()
        await api.send(chat_id, t(lang, "unknown"))
        raise FinalAnswer()

    await api.send(chat_id, t(lang, "send_file"))
    raise FinalAnswer()


async def on_callback(api: Api, cb: dict):
    data = cb.get("data") or ""
    msg = cb.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    mid = msg.get("message_id")
    if not chat_id:
        await api.ack(cb.get("id"))
        raise FinalAnswer()
    c = STORE.chat(chat_id)
    st = c["settings"]
    sess = c["session"]
    lang = st["lang"]
    sess["msg_id"] = mid
    await api.ack(cb.get("id"))

    if data == "m":
        sess["step"] = None
        STORE.save()
        await on_start(api, chat_id, st, {"from": cb.get("from") or {}})
        raise FinalAnswer()
    if data == "st":
        await on_settings(api, chat_id, st)
        raise FinalAnswer()
    if data == "fls":
        await on_files(api, chat_id, st)
        raise FinalAnswer()
    if data == "how":
        await api.send(chat_id, t(lang, "how_text"), kb_main(lang))
        raise FinalAnswer()
    if data == "free":
        await api.send(chat_id, t(lang, "free_text"), kb_main(lang))
        raise FinalAnswer()
    if data == "inv":
        await api.send(chat_id, t(lang, "invite_text"), kb_main(lang))
        raise FinalAnswer()
    if data == "lang":
        await show_panel(api, chat_id, sess, t(lang, "lang_title"), kb_lang(lang))
        raise FinalAnswer()
    if data.startswith("lg:"):
        code = data[3:]
        if code in LANGS:
            st["lang"] = code
            lang = code
            STORE.save()
            await api.send(chat_id, t(lang, "lang_set").format(
                lang=LANG_NAMES[code]), kb_main(lang))
        raise FinalAnswer()
    if data.startswith("rf:"):
        try:
            idx = int(data[3:])
            files = STORE.files(chat_id)
            entry = files[idx]
        except (ValueError, IndexError):
            await api.send(chat_id, t(lang, "not_found"))
            raise FinalAnswer()
        await api.resend_audio(chat_id, entry["file_id"],
                               t(lang, "sent_again"),
                               entry.get("kind", "audio"))
        raise FinalAnswer()

    # everything below needs a live session with a source file
    if not (sess.get("file_id") or sess.get("src_path")):
        await api.send(chat_id, t(lang, "send_file"), kb_main(lang))
        raise FinalAnswer()

    if data == "res":
        sess["step"] = None
        STORE.save()
        await show_panel(api, chat_id, sess, result_text(lang, sess, st),
                         kb_result(lang))
    elif data == "tr":
        sess["step"] = "trim"
        STORE.save()
        await show_panel(api, chat_id, sess,
                         t(lang, "trim_title").format(range=trim_range(lang, sess)),
                         kb_trim(lang, sess))
    elif data == "ef":
        sess["step"] = None
        STORE.save()
        await show_panel(api, chat_id, sess,
                         t(lang, "effects_title").format(on=effects_on(lang, sess)),
                         kb_effects(lang, sess))
    elif data == "tt":
        sess["step"] = None
        STORE.save()
        await show_panel(api, chat_id, sess,
                         t(lang, "title_title").format(
                             title=sess.get("title") or t(lang, "no_title"),
                             artist=sess.get("artist") or t(lang, "no_title"),
                             cover=cover_label(lang, sess)),
                         kb_title(lang, sess))
    elif data == "fm":
        sess["step"] = None
        STORE.save()
        await show_panel(api, chat_id, sess,
                         t(lang, "format_title").format(
                             fmt=(sess.get("fmt") or st["fmt"]).upper(),
                             bitrate=sess.get("bitrate") or st["bitrate"]),
                         kb_format(lang, sess))
    elif data == "ao":
        sess["step"] = None
        STORE.save()
        await show_panel(api, chat_id, sess, panel_all(lang, sess, st),
                         kb_all(lang))
    elif data == "rs":
        sess["trim_start"] = sess["trim_end"] = None
        sess["cover_file_id"] = None
        sess["speed"] = 1.0
        sess["pitch"] = False
        sess["effects"] = []
        sess["fmt"] = st["fmt"]
        sess["bitrate"] = st["bitrate"]
        sess["cover"] = st.get("cover") or "auto"
        STORE.save()
        await show_panel(api, chat_id, sess, panel_all(lang, sess, st),
                         kb_all(lang))
    elif data.startswith("e:"):
        key = data[2:]
        eff = list(sess.get("effects") or [])
        if key in eff:
            eff.remove(key)
        elif key in converter.EFFECTS:
            eff.append(key)
        sess["effects"] = eff
        STORE.save()
        await show_panel(api, chat_id, sess,
                         t(lang, "effects_title").format(on=effects_on(lang, sess)),
                         kb_effects(lang, sess))
    elif data.startswith("s:"):
        try:
            sess["speed"] = float(data[2:])
        except ValueError:
            pass
        STORE.save()
        await show_panel(api, chat_id, sess,
                         t(lang, "effects_title").format(on=effects_on(lang, sess)),
                         kb_effects(lang, sess))
    elif data == "p":
        sess["pitch"] = not sess.get("pitch")
        STORE.save()
        await show_panel(api, chat_id, sess,
                         t(lang, "effects_title").format(on=effects_on(lang, sess)),
                         kb_effects(lang, sess))
    elif data.startswith("f:"):
        fmt = data[2:]
        if fmt in converter.FORMATS or fmt in converter.VIDEO_FORMATS:
            sess["fmt"] = fmt
        STORE.save()
        await show_panel(api, chat_id, sess,
                         t(lang, "format_title").format(
                             fmt=(sess.get("fmt") or st["fmt"]).upper(),
                             bitrate=sess.get("bitrate") or st["bitrate"]),
                         kb_format(lang, sess))
    elif data.startswith("b:"):
        try:
            bit = int(data[2:])
            if bit in converter.BITRATES:
                sess["bitrate"] = bit
        except ValueError:
            pass
        STORE.save()
        await show_panel(api, chat_id, sess,
                         t(lang, "format_title").format(
                             fmt=(sess.get("fmt") or st["fmt"]).upper(),
                             bitrate=sess.get("bitrate") or st["bitrate"]),
                         kb_format(lang, sess))
    elif data.startswith("cm:"):
        mode = data[3:]
        if mode == "frame":          # must come before the generic cover modes
            sess["step"] = "cover_frame"
            STORE.save()
            await api.send(chat_id, t(lang, "ask_cover_frame"))
            raise FinalAnswer()
        if mode in ("auto", "none", "mine"):
            sess["cover"] = mode
        STORE.save()
        if mode == "mine":
            sess["step"] = "cover"
            STORE.save()
            await api.send(chat_id, t(lang, "ask_cover"))
            raise FinalAnswer()
        await show_panel(api, chat_id, sess,
                         t(lang, "title_title").format(
                             title=sess.get("title") or t(lang, "no_title"),
                             artist=sess.get("artist") or t(lang, "no_title"),
                             cover=cover_label(lang, sess)),
                         kb_title(lang, sess))
    elif data.startswith("fade:"):
        which = data.split(":")[1]
        key = "fade_in" if which == "in" else "fade_out"
        default = 1.0 if which == "in" else 2.0
        sess[key] = 0.0 if (sess.get(key) or 0) else default
        STORE.save()
        await show_panel(api, chat_id, sess,
                         t(lang, "trim_title").format(range=trim_range(lang, sess)),
                         kb_trim(lang, sess))
    elif data == "sil":
        sess["remove_silence"] = not sess.get("remove_silence")
        STORE.save()
        await show_panel(api, chat_id, sess,
                         t(lang, "trim_title").format(range=trim_range(lang, sess)),
                         kb_trim(lang, sess))
    elif data == "asr":
        await api.send(chat_id, t(lang, "asr_ask"), kb([
            [(t(lang, "asr_hi"), "asrhi"), (t(lang, "asr_en"), "asren")]]))
        raise FinalAnswer()
    elif data in ("asrhi", "asren"):
        await run_transcribe(api, chat_id, sess, st,
                             "hi" if data == "asrhi" else "en")
        raise FinalAnswer()
    elif data == "cx":
        ev = _cancel.get(chat_id)
        if ev is not None:
            ev.set()
            await api.send(chat_id, t(lang, "cancel_sent"))
        else:
            await api.send(chat_id, t(lang, "nothing_to_cancel"))
        raise FinalAnswer()
    elif data == "jn":
        sess["step"] = "join"
        sess["join_files"] = []
        STORE.save()
        await api.send(chat_id, t(lang, "join_ask"), kb_join(lang, 0))
    elif data == "jng":
        await run_join(api, chat_id, sess, st)
    elif data == "sp":
        await run_split(api, chat_id, sess, st)
    elif data == "ring":
        sess["trim_start"] = 0.0
        _dur = float(sess.get("src_dur") or 0)
        # a ringtone is at most 30s, but never longer than the file itself
        sess["trim_end"] = min(30.0, _dur) if _dur else 30.0
        sess["fmt"] = "mp3"
        sess["bitrate"] = 192
        STORE.save()
        # the job's own caption reports the real length, so no "30 second"
        # claim is made up front (a 15s source cannot become a 30s ringtone)
        res = await api.send(chat_id, t(lang, "downloading"), kb_cancel(lang))
        await run_job(api, chat_id, sess, st, (res or {}).get("message_id"))
    elif data == "al":
        sess["step"] = "album"
        STORE.save()
        await api.send(chat_id, t(lang, "ask_album"))
    elif data == "ti":
        sess["step"] = "title"
        STORE.save()
        await api.send(chat_id, t(lang, "ask_title"))
    elif data == "ar":
        sess["step"] = "artist"
        STORE.save()
        await api.send(chat_id, t(lang, "ask_artist"))
    elif data.startswith("trm:"):
        which, sign = data[4], data[5]
        key = "trim_start" if which == "s" else "trim_end"
        cur = sess.get(key) or 0.0
        new = max(0.0, cur + (1 if sign == "+" else -1))
        sess[key] = new
        STORE.save()
        await show_panel(api, chat_id, sess,
                         t(lang, "trim_title").format(range=trim_range(lang, sess)),
                         kb_trim(lang, sess))
    elif data == "cr":
        res = await api.send(chat_id, t(lang, "downloading"), kb_cancel(lang))
        pid = (res or {}).get("message_id")
        await run_job(api, chat_id, sess, st, pid)
    elif data.startswith("set:"):
        parts = data.split(":")
        what = parts[1]
        if what == "mode" and len(parts) > 2:
            st["mode"] = parts[2]
        elif what == "fmt":
            order = list(converter.FORMATS)
            st["fmt"] = order[(order.index(st["fmt"]) + 1) % len(order)]
        elif what == "bit":
            order = list(converter.BITRATES)
            st["bitrate"] = order[(order.index(st["bitrate"]) + 1) % len(order)]
        elif what == "artist":
            sess["step"] = "def_artist"
            STORE.save()
            await api.send(chat_id, t(lang, "ask_def_artist"))
            raise FinalAnswer()
        elif what == "cover":
            st["cover"] = "none" if st.get("cover", "auto") == "auto" else "auto"
        STORE.save()
        await on_settings(api, chat_id, st)
    else:
        await api.send(chat_id, t(lang, "unknown"))
    raise FinalAnswer()


async def process(api: Api, update: dict):
    if "callback_query" in update:
        await on_callback(api, update["callback_query"])
        raise FinalAnswer()
    msg = update.get("message") or update.get("channel_post") or {}
    await on_message(api, msg)
    raise FinalAnswer()


def _update_chat_id(update: dict):
    if "callback_query" in update:
        return (((update["callback_query"] or {}).get("message") or {})
                .get("chat") or {}).get("id")
    msg = update.get("message") or update.get("channel_post") or {}
    return (msg.get("chat") or {}).get("id")


# ------------------------------------------------------------------ webhook
async def webhook(request: web.Request):
    if WEBHOOK_SECRET:
        if request.headers.get("X-Telegram-Bot-Api-Secret-Token") != WEBHOOK_SECRET:
            return web.Response(status=403)
        if request.match_info.get("secret", "") != WEBHOOK_SECRET:
            return web.Response(status=404)
    try:
        update = await request.json()
    except Exception:
        return web.json_response({"ok": True})
    uid = update.get("update_id", -1)
    ust = state(uid)
    if ust == "done":
        return web.json_response({"ok": True})
    if ust == "processing":
        return web.Response(status=503)   # still working; Telegram retries
    set_state(uid, "processing")
    api = Api(request.app["session"])

    async def run():
        try:
            await process(api, update)
        except FinalAnswer:
            set_state(uid, "done")
        except Exception as e:
            print(f"update {uid} error: {e}", file=sys.stderr, flush=True)
            # A callback query cannot be retried usefully (its id expires and
            # the retry would repeat the same UI action), so finish it.
            set_state(uid, "done" if "callback_query" in update else "failed")
            try:
                chat_id = _update_chat_id(update)
                if chat_id and "callback_query" not in update:
                    lang = STORE.settings(chat_id)["lang"]
                    await api.send(chat_id, t(lang, "failed").format(
                        err="internal error"))
            except Exception:
                pass

    task = asyncio.ensure_future(run())
    try:
        await asyncio.wait_for(asyncio.shield(task), timeout=ACK_DEADLINE)
    except asyncio.TimeoutError:
        if state(uid) == "processing":
            return web.Response(status=503)
    except asyncio.CancelledError:
        pass
    if state(uid) == "failed":
        return web.Response(status=500)
    return web.json_response({"ok": True})


async def health(request):
    return web.json_response({"ok": True})


async def version(request):
    import subprocess
    v = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True)
    return web.json_response({"ffmpeg": (v.stdout or "").splitlines()[:1]})


async def register_webhook(session):
    """Point Telegram at this instance when WEBHOOK_URL is configured.

    Makes a service move (new host, new domain) a one-env-var job: the bot
    registers itself on boot instead of a manual setWebhook call.
    """
    if not WEBHOOK_URL:
        return
    kw = {"url": WEBHOOK_URL, "drop_pending_updates": False,
          "allowed_updates": ["message", "callback_query"]}
    if WEBHOOK_SECRET:
        kw["secret_token"] = WEBHOOK_SECRET
    try:
        async with session.post(f"{API}/setWebhook", json=kw) as r:
            data = await r.json()
        print(f"setWebhook -> {data.get('ok')} {data.get('description', '')}",
              flush=True)
    except Exception as e:
        print("setWebhook failed:", e, flush=True)


KEEPALIVE_EVERY = int(os.environ.get("KEEPALIVE_EVERY", "600"))


async def keepalive_loop(url: str):
    """Ping our own /health so Render's free plan does not spin us down.

    Render sleeps a free service after 15 idle minutes; a 10-minute self-ping
    keeps it warm 24x7 (~720 instance hours a month, inside the 750 budget).
    """
    if not url:
        return
    base = url.rstrip("/")
    if "/webhook/" in base:                 # WEBHOOK_URL = .../webhook/<secret>
        base = base.split("/webhook/", 1)[0]
    elif base.endswith("/webhook"):
        base = base.rsplit("/", 1)[0]
    target = base + "/health"
    while True:
        try:
            await asyncio.sleep(KEEPALIVE_EVERY)
            async with ClientSession(timeout=ClientTimeout(total=25)) as s:
                async with s.get(target) as r:
                    await r.text()
        except Exception as e:      # a failed ping must never kill the loop
            print("keepalive error:", e, flush=True)


async def on_startup(app):
    app["session"] = ClientSession()
    app["keepalive_task"] = asyncio.create_task(
        keepalive_loop(os.environ.get("WEBHOOK_URL", "")))
    if REMOTE.enabled:
        data = await REMOTE.pull()
        if data and restore(STORE, data):
            print("state restored from upstash", flush=True)
        STORE.save()          # mark dirty so the snapshot goes up
        app["remote_task"] = asyncio.create_task(REMOTE.sync_loop(STORE))
    await register_webhook(app["session"])


async def on_cleanup(app):
    for key in ("remote_task", "keepalive_task"):
        t = app.get(key)
        if t:
            t.cancel()
    if REMOTE.enabled and REMOTE.dirty:
        await REMOTE.push(STORE.data)
    await REMOTE.close()
    await app["session"].close()


# ------------------------------------------------------------------ polling
async def poll_loop():
    async with ClientSession() as session:
        api = Api(session)
        offset = 0
        print("polling...", flush=True)
        while True:
            try:
                async with session.get(f"{API}/getUpdates",
                                       params={"offset": offset,
                                               "timeout": 30}) as r:
                    data = await r.json()
                for upd in data.get("result", []):
                    offset = upd["update_id"] + 1
                    uid = upd.get("update_id", -1)
                    if state(uid) is None:
                        set_state(uid, "processing")
                        try:
                            await process(api, upd)
                        except FinalAnswer:
                            set_state(uid, "done")
                        except Exception as e:
                            print(f"update {uid} error: {e}",
                                  file=sys.stderr, flush=True)
                            set_state(uid, "failed")
            except Exception as e:
                print("poll error:", e, file=sys.stderr, flush=True)
                await asyncio.sleep(3)


if __name__ == "__main__":
    if "--poll" in sys.argv:
        asyncio.run(poll_loop())
    else:
        app = web.Application()
        app.on_startup.append(on_startup)
        app.on_cleanup.append(on_cleanup)
        app.router.add_get("/health", health)
        app.router.add_get("/version", version)
        app.router.add_post(f"/webhook/{{secret}}", webhook)
        web.run_app(app, host="0.0.0.0", port=PORT)
