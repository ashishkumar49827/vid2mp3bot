"""End-to-end tests of the bot's UI + conversion, with a fake Telegram API.

Runs the real handlers and the real ffmpeg encode; only the network is faked.
Every produced file is measured (duration, size, codec, cover, LUFS, true
peak) and printed as a table.

    python3 tests/run_tests.py [path/to/source.mp4]
"""
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

TMP = tempfile.mkdtemp(prefix="v2m-test-")
os.environ["DATA_DIR"] = TMP
os.environ.setdefault("BOT_TOKEN", "test-token")

import bot                       # noqa: E402
from store import Store          # noqa: E402

SRC = sys.argv[1] if len(sys.argv) > 1 else "/tmp/testvid.mp4"
OUT = os.path.join(TMP, "out")
os.makedirs(OUT, exist_ok=True)

RESULTS = []
FAILS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    if not cond:
        FAILS.append(f"{name}: {detail}")


def measure(path):
    def run(cmd):
        return subprocess.run(cmd, capture_output=True, text=True).stdout.strip()
    dur = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
               "-of", "csv=p=0", path])
    size = os.path.getsize(path)
    codec = run(["ffprobe", "-v", "error", "-select_streams", "a:0",
                 "-show_entries", "stream=codec_name", "-of", "csv=p=0", path])
    streams = run(["ffprobe", "-v", "error", "-show_entries",
                   "stream=codec_type:stream_disposition=attached_pic",
                   "-of", "csv=p=0", path])
    tags = run(["ffprobe", "-v", "error", "-show_entries",
                "format_tags=title,artist", "-of", "json", path])
    loud = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path,
                           "-af", "loudnorm=print_format=json", "-f", "null", "-"],
                          capture_output=True, text=True).stderr
    m = re.findall(r"\{[^{}]*\}", loud, re.S)
    lj = json.loads(m[-1]) if m else {}
    try:
        tg = json.loads(tags).get("format", {}).get("tags", {})
    except Exception:
        tg = {}
    return {"dur": round(float(dur or 0), 2), "kb": round(size / 1024, 1),
            "codec": codec,
            "cover": any(line.strip() == "video,1"
                         for line in streams.splitlines()),
            "lufs": lj.get("input_i"), "tp": lj.get("input_tp"),
            "title": tg.get("title"), "artist": tg.get("artist")}


class FakeApi(bot.Api):
    """Records calls, serves local files, saves sent audio for measuring."""

    FILES = {}          # file_id -> local path

    def __init__(self):
        super().__init__(None)
        self.calls = []
        self.sent = []
        self._mid = 100
        self.panels = {}

    async def call(self, method, **kw):
        self.calls.append((method, kw))
        self._mid += 1
        if method == "sendMessage":
            self.panels[kw.get("chat_id")] = self._mid
            return {"message_id": self._mid}
        return {"message_id": self._mid}

    async def send(self, chat_id, text, kb=None, reply_to=None):
        self._mid += 1
        self.panels[chat_id] = self._mid
        self.calls.append(("sendMessage", {"chat_id": chat_id, "text": text,
                                           "kb": kb}))
        return {"message_id": self._mid}

    async def edit(self, chat_id, message_id, text, kb=None):
        self.calls.append(("editMessageText", {"chat_id": chat_id,
                                               "message_id": message_id,
                                               "text": text, "kb": kb}))
        return True

    async def ack(self, cb_id, text=None, alert=False):
        self.calls.append(("answerCallbackQuery", {"id": cb_id}))
        return True

    async def get_file(self, file_id):
        if file_id not in self.FILES:
            raise RuntimeError(f"unknown file {file_id}")
        return {"file_path": file_id}

    async def download(self, file_path, dest):
        shutil.copy(self.FILES[file_path], dest)
        return dest

    async def send_audio(self, chat_id, path, filename, title, performer,
                         duration, caption, fmt="mp3"):
        i = len(self.sent)
        keep = os.path.join(OUT, f"{i:02d}_{filename}")
        shutil.copy(path, keep)
        self.sent.append({"path": keep, "fmt": fmt, "title": title,
                          "performer": performer, "dur": duration,
                          "caption": caption})
        self.calls.append(("sendVoice" if fmt == "voice" else "sendAudio",
                           {"chat_id": chat_id, "title": title}))
        key = "voice" if fmt == "voice" else "audio"
        return {key: {"file_id": f"OUT{i}", "duration": duration,
                      "file_size": os.path.getsize(keep)}}

    async def send_document(self, chat_id, path, filename, caption):
        i = len(self.sent)
        keep = os.path.join(OUT, f"{i:02d}_{filename}")
        shutil.copy(path, keep)
        self.sent.append({"path": keep, "fmt": "m4a", "title": filename,
                          "dur": 0, "caption": caption})
        self.calls.append(("sendDocument", {"chat_id": chat_id}))
        return {"document": {"file_id": f"OUT{i}"}}

    async def resend_audio(self, chat_id, file_id, caption, kind="audio"):
        self.calls.append(("sendAudio(resend)", {"file_id": file_id,
                                                 "kind": kind}))
        return {"audio": {"file_id": file_id}}

    # ---- helpers for the tests
    def texts(self):
        return [c[1].get("text", "") for c in self.calls
                if c[0] in ("sendMessage", "editMessageText")]

    def last_kb(self):
        for c in reversed(self.calls):
            if c[0] in ("sendMessage", "editMessageText") and c[1].get("kb"):
                return [[b["callback_data"] for b in row] for row in c[1]["kb"]]
        return []

    def reset(self):
        self.calls = []
        self.sent = []


CHAT = 5550001


def msg(text=None, **kw):
    m = {"chat": {"id": CHAT}, "from": {"id": CHAT, "first_name": "Ashish"}}
    if text:
        m["text"] = text
    m.update(kw)
    return {"update_id": 1, "message": m}


def video_update(file_id="VID1", size=4_000_000, dur=30):
    return msg(video={"file_id": file_id, "file_size": size, "duration": dur,
                      "file_name": "gaana.mp4",
                      "thumbnail": {"file_id": "THUMB1"}})


def cb(data):
    return {"update_id": 2,
            "callback_query": {"id": "cb1", "data": data,
                               "from": {"id": CHAT},
                               "message": {"message_id": 999,
                                           "chat": {"id": CHAT}}}}


async def run(api, update):
    try:
        await bot.process(api, update)
    except bot.FinalAnswer:
        pass


async def main():
    bot.STORE = Store(os.path.join(TMP, "state.json"))
    bot._chat_busy.clear()
    FakeApi.FILES = {"VID1": SRC, "VID2": SRC, "THUMB1": COVER,
                     "PH1": COVER, "BIG": SRC}

    api = FakeApi()

    # 1 - /start
    api.reset()
    await run(api, msg("/start"))
    check("start: greeting sent", any("Namaste" in x for x in api.texts()),
          api.texts()[:1])
    kb0 = api.last_kb()
    check("start: main menu buttons",
          kb0 and kb0[0] == ["st", "fls"], kb0)

    # 2 - plain video -> MP3 right away (old behaviour must survive)
    api.reset()
    await run(api, video_update())
    check("video: one audio sent", len(api.sent) == 1, len(api.sent))
    if api.sent:
        m = measure(api.sent[0]["path"])
        RESULTS.append(("  -> plain mp3 " + json.dumps(m), True, ""))
        check("video: mp3 duration 30s", abs(m["dur"] - 30) < 0.6, m["dur"])
        check("video: mp3 192k size sane", 600 < m["kb"] < 900, m["kb"])
        check("video: title from filename", m["title"] == "gaana", m["title"])
    check("video: result panel with 4 sections",
          any("tr" in row and "ef" in row for row in api.last_kb()),
          api.last_kb())

    # 3 - effects + speed + create
    api.reset()
    await run(api, cb("ef"))
    check("effects: panel shows toggles", "e:bass" in str(api.last_kb()))
    await run(api, cb("e:bass"))
    await run(api, cb("e:8d"))
    await run(api, cb("e:louder"))
    await run(api, cb("s:1.25"))
    kb1 = api.last_kb()
    check("effects: multi-select ticks stay", "e:bass" in str(kb1) and
          "e:8d" in str(kb1) and "s:1.25" in str(kb1), kb1)
    await run(api, cb("cr"))
    check("effects: one audio sent", len(api.sent) == 1, len(api.sent))
    if api.sent:
        m = measure(api.sent[0]["path"])
        RESULTS.append(("  -> bass+8d+louder x1.25 " + json.dumps(m), True, ""))
        check("effects: tempo applied (30/1.25=24s)", abs(m["dur"] - 24) < 0.7,
              m["dur"])
        check("effects: loudness in range", -13 <= float(m["lufs"]) <= -8,
              m["lufs"])
        check("effects: true peak under -1 dBTP", float(m["tp"]) < -1.0, m["tp"])

    # 4 - trim by text
    api.reset()
    await run(api, cb("tr"))
    await run(api, msg("0:05-0:12"))
    await run(api, cb("rs"))          # reset effects/speed back to defaults
    await run(api, cb("tr"))
    await run(api, msg("0:05-0:12"))
    await run(api, cb("cr"))
    check("trim: audio sent", len(api.sent) == 1, len(api.sent))
    if api.sent:
        m = measure(api.sent[0]["path"])
        RESULTS.append(("  -> trim 5-12s " + json.dumps(m), True, ""))
        check("trim: duration 7s", abs(m["dur"] - 7) < 0.4, m["dur"])

    # 4b - bad trim input is rejected, session unchanged
    api.reset()
    await run(api, cb("tr"))
    await run(api, msg("hello"))
    check("trim: bad input answered", any("0:30-1:45" in x for x in api.texts()),
          api.texts())

    # 4c - trim nudges
    api.reset()
    await run(api, cb("trm:s+"))
    await run(api, cb("trm:e+"))
    sess = bot.STORE.session(CHAT)
    check("trim: +1s nudges move start/end",
          sess["trim_start"] == 6.0 and sess["trim_end"] == 13.0,
          (sess["trim_start"], sess["trim_end"]))

    # 5 - format m4a 320
    api.reset()
    await run(api, cb("f:m4a"))
    await run(api, cb("b:320"))
    await run(api, cb("cr"))
    check("m4a: document sent", len(api.sent) == 1 and api.sent[0]["fmt"] == "m4a",
          api.sent)
    if api.sent:
        m = measure(api.sent[0]["path"])
        RESULTS.append(("  -> m4a 320k " + json.dumps(m), True, ""))
        check("m4a: aac codec", m["codec"] == "aac", m["codec"])

    # 5b - every advertised format must actually convert and send
    # (ogg used to fail here: it got a cover attached and ogg cannot hold one)
    import converter as _conv
    for _fmt in _conv.FORMATS:
        api.reset()
        await run(api, cb("f:" + _fmt))
        await run(api, cb("cr"))
        sent = [x for x in api.sent]
        check(f"format {_fmt}: something sent", len(sent) == 1, sent)
        if sent:
            m = measure(sent[0]["path"])
            check(f"format {_fmt}: file has audio",
                  (m.get("dur") or 0) > 0.5, m)

    # 6 - voice format
    api.reset()
    await run(api, cb("f:voice"))
    await run(api, cb("cr"))
    check("voice: sendVoice used", any(s["fmt"] == "voice" for s in api.sent),
          api.sent)
    if api.sent:
        m = measure(api.sent[0]["path"])
        RESULTS.append(("  -> voice opus " + json.dumps(m), True, ""))
        check("voice: opus codec", m["codec"] == "opus", m["codec"])

    # 7 - title / artist / own cover photo
    api.reset()
    await run(api, cb("f:mp3"))
    await run(api, cb("b:320"))
    await run(api, cb("tt"))
    await run(api, cb("ti"))
    await run(api, msg("Mera Gaana"))
    await run(api, cb("ar"))
    await run(api, msg("Ashish"))
    await run(api, cb("cm:mine"))
    await run(api, msg(photo=[{"file_id": "small"}, {"file_id": "PH1"}]))
    await run(api, cb("cr"))
    check("tags: audio sent", len(api.sent) == 1, len(api.sent))
    if api.sent:
        m = measure(api.sent[0]["path"])
        RESULTS.append(("  -> title+artist+cover " + json.dumps(m), True, ""))
        check("tags: title/artist written",
              m["title"] == "Mera Gaana" and m["artist"] == "Ashish", m)
        check("cover: APIC stream present", m["cover"], m)
        check("tags: performer passed to Telegram",
              api.sent[0]["performer"] == "Ashish", api.sent[0])

    # 8 - edit-first mode: no automatic conversion
    api.reset()
    await run(api, cb("set:mode:edit"))
    api.reset()
    await run(api, video_update(file_id="VID2"))
    check("edit mode: nothing converted", len(api.sent) == 0, api.sent)
    check("edit mode: options panel shown",
          any("All options" in x or "सभी" in x for x in api.texts()), api.texts())

    # 8a - fade and silence-cut actually change the audio, not just the label
    def head_rms(path, secs=0.3):
        pr = subprocess.run(["ffmpeg", "-hide_banner", "-i", path, "-t", str(secs),
                             "-af", "astats=metadata=1:reset=0", "-f", "null", "-"],
                            capture_output=True, text=True)
        vals = re.findall(r"RMS level dB:\s*(-?[\d.]+|-inf)", pr.stderr)
        return float(vals[-1]) if vals and vals[-1] != "-inf" else None

    plain = os.path.join(TMP, "plain.mp3")
    faded = os.path.join(TMP, "faded.mp3")
    import converter as _c
    _c.convert(SRC, plain, fmt="mp3", bitrate=192)
    _c.convert(SRC, faded, fmt="mp3", bitrate=192, fade_in=1.5)
    r_plain, r_faded = head_rms(plain), head_rms(faded)
    check("fade in: start is quieter",
          r_plain is not None and r_faded is not None and r_faded < r_plain - 6,
          (r_plain, r_faded))

    gaps = os.path.join(TMP, "gaps.mp3")
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                    "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono:d=2",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
                    "-filter_complex", "[0:a][1:a][2:a]concat=n=3:v=0:a=1[a]",
                    "-map", "[a]", gaps], check=True)
    cut = os.path.join(TMP, "cut.mp3")
    cinfo = _c.convert(gaps, cut, fmt="mp3", bitrate=192, remove_silence=True)
    check("silence cut: file gets shorter",
          cinfo["duration"] < _c.probe_duration(gaps) - 1.0,
          (round(_c.probe_duration(gaps), 2), round(cinfo["duration"], 2)))

    # 8b - every text key the bot uses exists in all three languages
    import texts as _texts
    used = set(re.findall(r't\((?:lang|st\["lang"\]|code),\s*"([a-z0-9_]+)"',
                          open(os.path.join(ROOT, "bot.py")).read()))
    missing = {l: sorted(k for k in used if k not in _texts.T.get(l, {}))
               for l in ("hn", "en", "hi")}
    # "eff_" is a dynamic prefix (t(lang, "eff_" + name)), not a real key
    missing = {l: [k for k in v if k != "eff_"] for l, v in missing.items()}
    check("i18n: every key present in hn/en/hi",
          not any(missing.values()), missing)
    check("i18n: cover_frame formats with {sec}",
          _texts.t("hn", "cover_frame").format(sec=5).endswith("5s"),
          _texts.t("hn", "cover_frame"))

    # 8c - cover from a chosen video frame (used to be swallowed by cm:auto)
    api.reset()
    await run(api, cb("cm:frame"))
    check("cover frame: asks for the second",
          any("second" in x.lower() for x in api.texts()), api.texts())
    await run(api, msg("5"))
    check("cover frame: second stored",
          bot.STORE.session(CHAT).get("cover_frame") == 5.0,
          bot.STORE.session(CHAT).get("cover_frame"))
    api.reset()
    await run(api, cb("cr"))
    check("cover frame: converted with cover", len(api.sent) == 1, api.sent)
    if api.sent:
        m = measure(api.sent[0]["path"])
        check("cover frame: APIC stream present", bool(m.get("cover")), m)

    # 9 - all options summary
    api.reset()
    await run(api, cb("ao"))
    check("all options: summary lists settings",
          any("Trim" in x and "Format" in x for x in api.texts()), api.texts()[:1])

    # 10 - my files + resend
    api.reset()
    await run(api, msg("/files"))
    check("files: history listed", any("My files" in x for x in api.texts()),
          api.texts())
    await run(api, cb("rf:0"))
    check("files: resend used stored file_id",
          any(c[0] == "sendAudio(resend)" for c in api.calls), api.calls[-3:])

    # 11 - language switch
    api.reset()
    await run(api, cb("lg:en"))
    await run(api, msg("/start"))
    check("lang: english greeting", any("Hi Ashish" in x for x in api.texts()),
          api.texts()[:2])
    await run(api, cb("lg:hn"))

    # 12 - oversize file
    api.reset()
    await run(api, video_update(file_id="BIG", size=30 * 1024 * 1024))
    check("oversize: refused with 20 MB note",
          any("20 MB" in x for x in api.texts()), api.texts())
    check("oversize: nothing converted", len(api.sent) == 0, api.sent)

    # 13 - text with no session
    api.reset()
    await run(api, msg("random text"))
    check("stray text: told to send a file",
          any("file" in x.lower() or "फ़ाइल" in x for x in api.texts()),
          api.texts())

    # ---- print the report
    print("\n=== checks ===")
    for name, ok, detail in RESULTS:
        print(("PASS " if ok else "FAIL ") + name +
              ("" if ok else f"   [{detail}]"))
    print(f"\n{len(RESULTS) - len(FAILS)}/{len(RESULTS)} passed")
    if FAILS:
        print("\nFAILURES:")
        for f in FAILS:
            print(" -", f)
    print("\noutputs in", OUT)
    return 0 if not FAILS else 1


if __name__ == "__main__":
    COVER = os.path.join(TMP, "cover.jpg")
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "color=c=teal:s=600x600:d=1",
                    "-frames:v", "1", COVER], check=True)
    sys.exit(asyncio.run(main()))
