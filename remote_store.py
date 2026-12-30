"""Remote snapshot of the chat state, kept in a free Upstash Redis.

Render's disk is ephemeral, so a redeploy wipes settings, the chosen
language and the "My files" list. This module keeps one JSON blob in Redis
over its plain HTTPS REST API (no extra dependency beyond aiohttp) and the
bot restores it on startup, so state survives redeploys.

Env:
  UPSTASH_REDIS_REST_URL    e.g. https://xxx.upstash.io
  UPSTASH_REDIS_REST_TOKEN  the REST token

If either is missing the bot simply keeps its local file behaviour, so the
same code runs locally without a Redis.
"""
import json
import os
import time

from aiohttp import ClientSession, ClientTimeout

KEY = os.environ.get("STATE_KEY", "vid2mp3:state")
PUSH_EVERY = 3.0          # seconds between pushes at most
TIMEOUT = ClientTimeout(total=10)


class UpstashState:
    def __init__(self, url: str = None, token: str = None):
        self.url = (url or os.environ.get("UPSTASH_REDIS_REST_URL") or "").rstrip("/")
        self.token = token or os.environ.get("UPSTASH_REDIS_REST_TOKEN") or ""
        self.enabled = bool(self.url and self.token)
        self.session = None
        self.dirty = False
        self._task = None
        self.last_error = None

    # ---------------------------------------------------------------- http
    async def _cmd(self, *parts):
        if not self.enabled:
            return None
        if self.session is None or self.session.closed:
            self.session = ClientSession(timeout=TIMEOUT)
        payload = json.dumps([str(p) for p in parts])
        async with self.session.post(
                self.url, data=payload,
                headers={"Authorization": f"Bearer {self.token}",
                         "Content-Type": "application/json"}) as r:
            body = await r.json(content_type=None)
        if isinstance(body, dict) and body.get("error"):
            raise RuntimeError(body["error"])
        return body.get("result") if isinstance(body, dict) else None

    async def pull(self):
        """Return the stored state dict, or None when there is nothing."""
        try:
            raw = await self._cmd("GET", KEY)
            if not raw:
                return None
            return json.loads(raw)
        except Exception as e:
            self.last_error = f"pull: {e}"
            print("remote pull failed:", e, flush=True)
            return None

    async def push(self, data: dict):
        try:
            raw = json.dumps(data, ensure_ascii=False)
            await self._cmd("SET", KEY, raw)
            self.dirty = False
            self.last_error = None
            return True
        except Exception as e:
            self.last_error = f"push: {e}"
            print("remote push failed:", e, flush=True)
            return False

    # ---------------------------------------------------------------- loop
    async def sync_loop(self, store):
        """Push the store shortly after it changes; cheap and lossy-safe."""
        while True:
            try:
                await __import__("asyncio").sleep(PUSH_EVERY)
                if self.dirty:
                    await self.push(store.data)
            except Exception as e:      # never let the loop die
                self.last_error = f"loop: {e}"
                print("remote sync loop error:", e, flush=True)

    async def close(self):
        if self.session and not self.session.closed:
            await self.session.close()


def restore(store, remote_data: dict) -> bool:
    """Replace the in-memory state with the remote copy when it is newer."""
    if not isinstance(remote_data, dict):
        return False
    chats = remote_data.get("chats")
    if not isinstance(chats, dict) or not chats:
        return False
    local = store.data.get("chats") or {}
    remote_stamp = max((c.get("touched", 0) for c in chats.values()), default=0)
    local_stamp = max((c.get("touched", 0) for c in local.values()), default=0)
    if remote_stamp < local_stamp:
        return False
    store.data = {"chats": chats}
    return True


def stamp(store):
    store.data["saved_at"] = time.time()
