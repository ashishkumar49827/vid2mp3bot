"""Per-chat state: settings, the live edit session, and the file history.

Everything lives in one JSON file on local disk, and a copy is pushed to a
free Upstash Redis (see remote_store.py) so a redeploy on a host with an
ephemeral disk does not wipe settings, language or the file list.
"""
import json
import os
import threading
import time

DATA_DIR = os.environ.get("DATA_DIR", "/tmp/vid2mp3")
MAX_FILES = 50
FILE_DAYS = 90
SESSION_TTL = 6 * 3600        # an untouched edit session expires
CHAT_TTL = 30 * 24 * 3600     # drop chats nobody touched for a month

DEFAULT_SETTINGS = {
    "mode": "auto",           # auto = convert on arrival, edit = show menu first
    "fmt": "mp3",
    "bitrate": 192,
    "artist": "",
    "cover": "auto",          # auto | none
    "lang": "hn",
}


def new_session() -> dict:
    return {
        "file_id": None, "file_name": None, "file_size": 0, "src_dur": 0.0,
        "trim_start": None, "trim_end": None,
        "effects": [], "speed": 1.0, "pitch": False,
        "fmt": None, "bitrate": None,
        "title": None, "artist": None,
        "cover": "auto", "cover_file_id": None,
        "step": None,              # trim | title | artist | cover | def_artist
        "msg_id": None,            # last panel message, edited in place
        "updated": 0.0,
    }


class Store:
    def __init__(self, path: str = None, on_change=None):
        self.path = path or os.path.join(DATA_DIR, "state.json")
        self.on_change = on_change      # called after every successful save
        self.lock = threading.RLock()
        self.data = {"chats": {}}
        self._load()

    # ---------------------------------------------------------------- io
    def _load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                self.data = json.load(f)
            if not isinstance(self.data.get("chats"), dict):
                self.data = {"chats": {}}
        except Exception:
            self.data = {"chats": {}}

    def save(self):
        with self.lock:
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(self.data, f, ensure_ascii=False)
                os.replace(tmp, self.path)
                if self.on_change:
                    try:
                        self.on_change()
                    except Exception:
                        pass
            except Exception as e:      # disk problems must never break a job
                print("store save failed:", e, flush=True)

    # ---------------------------------------------------------------- chat
    def chat(self, chat_id) -> dict:
        key = str(chat_id)
        with self.lock:
            now = time.time()
            for k, v in list(self.data["chats"].items()):
                if now - v.get("touched", 0) > CHAT_TTL:
                    self.data["chats"].pop(k, None)
            c = self.data["chats"].get(key)
            if not c:
                c = {"touched": now, "settings": dict(DEFAULT_SETTINGS),
                     "session": new_session(), "files": []}
                self.data["chats"][key] = c
            c["touched"] = now
            s = c.setdefault("settings", dict(DEFAULT_SETTINGS))
            for k, v in DEFAULT_SETTINGS.items():
                s.setdefault(k, v)
            sess = c.setdefault("session", new_session())
            for k, v in new_session().items():
                sess.setdefault(k, v)
            if sess.get("updated") and now - sess["updated"] > SESSION_TTL:
                c["session"] = new_session()
            c.setdefault("files", [])
            return c

    def settings(self, chat_id) -> dict:
        return self.chat(chat_id)["settings"]

    def session(self, chat_id) -> dict:
        return self.chat(chat_id)["session"]

    def touch_session(self, chat_id):
        self.chat(chat_id)["session"]["updated"] = time.time()

    def reset_session(self, chat_id):
        c = self.chat(chat_id)
        c["session"] = new_session()
        self.save()

    # ---------------------------------------------------------------- files
    def add_file(self, chat_id, entry: dict):
        c = self.chat(chat_id)
        entry = dict(entry)
        entry["ts"] = time.time()
        c["files"].insert(0, entry)
        cutoff = time.time() - FILE_DAYS * 24 * 3600
        c["files"] = [f for f in c["files"]
                      if f.get("ts", 0) > cutoff][:MAX_FILES]
        self.save()

    def files(self, chat_id) -> list:
        c = self.chat(chat_id)
        cutoff = time.time() - FILE_DAYS * 24 * 3600
        return [f for f in c["files"] if f.get("ts", 0) > cutoff]
