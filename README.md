# Video to MP3 Telegram bot (@vid2mp3_conv_bot)

Small self-contained Telegram bot. Send it a video (or an audio file) and it
replies with the audio as a real MP3/M4A/voice note (ffmpeg). On top of that
it offers a full edit panel — Trim, Effects, Speed, Title+cover, Format — all
free, no premium tier and no daily limit.

No n8n, no third-party conversion API, no paid service.

## Files
- `bot.py` - aiohttp service: webhook mode (default) + `--poll` long-poll mode,
  the whole inline-button UI, per-chat sessions
- `converter.py` - ffmpeg filtergraph (trim, tempo, effects, tags, cover),
  one encode per job
- `store.py` - settings / session / 90-day file history, JSON on local disk
- `texts.py` - Hinglish (default), English, Hindi strings
- `tests/run_tests.py` - end-to-end tests: real handlers, real ffmpeg, fake
  Telegram API
- `Dockerfile` - python:3.12-slim + ffmpeg
- `requirements.txt` - aiohttp only

## What the user can do
| Control | Options |
|---|---|
| Trim | `0:30-1:45` typed, or Start/End ±1 s buttons |
| Effects (combinable) | Bass boost, 8D audio, Slowed + reverb, Sped up, Louder, Less noise |
| Speed | x0.5, x0.75, x1, x1.25, x1.5, x2 (pitch preserved), plus a "change pitch too" toggle |
| Title / cover | title, artist, cover = automatic (video thumbnail) / none / own photo |
| Format | MP3, M4A, Voice note · 128 / 192 / 320 kbps |
| Settings | Audio right away vs Edit first, default format, bitrate, artist, cover, language |
| My files | last 90 days, tap to resend |

Effects are applied in one ffmpeg pass, so a free-tier CPU does a single
encode:

```
tempo -> denoise -> reverb -> bass -> 8D pan -> loudness -> limiter
```

`atempo` keeps the pitch when speeding up or slowing down; the "change pitch"
toggle uses `asetrate` instead. `loudnorm` targets -9 LUFS / -1.5 dBTP for
"Louder", and `alimiter` at -1 dBFS is always the last stage so nothing clips.

## Environment variables
- `BOT_TOKEN` (required) - Telegram bot token
- `WEBHOOK_SECRET` (required in webhook mode) - webhook path + header secret
- `PORT` (default 8080)
- `MAX_PARALLEL` (default 2) - concurrent conversion cap
- `DATA_DIR` (default `/tmp/vid2mp3`) - where state.json and the source cache live

## Deploy (Render free web service, Docker or Python runtime)
1. Push these files to a public git repo.
2. Render: New Web Service from the public repo URL. Dockerfile detected
   automatically (or: build `pip install -r requirements.txt`, start
   `python bot.py`).
3. Set env vars `BOT_TOKEN` and `WEBHOOK_SECRET`.
4. Register the webhook:
   `curl "https://api.telegram.org/bot$BOT_TOKEN/setWebhook?url=https://<service>.onrender.com/webhook/$WEBHOOK_SECRET&secret_token=$WEBHOOK_SECRET"`
5. `/health` returns `{"ok": true}`; `/version` prints the ffmpeg build.

## Hard limit that no code can change
Telegram's cloud Bot API lets a bot download files of **up to 20 MB**
("For the moment, bots can download files of up to 20MB in size" —
https://core.telegram.org/bots/api/methods/getfile). Larger inputs would need a
self-hosted local Bot API server, which a free Render instance cannot run.
The bot says this plainly instead of failing silently.

## Reliability policy (free hosting)
- At-least-once while the service is up: Telegram retries unanswered webhook
  deliveries; a per-update state machine (processing/done/failed) answers 503
  while a job runs so a retry is never acked prematurely.
- Telegram's retries are finite. If the instance stays down past its retry
  window, that job is lost - the user gets no reply and resends.
- Chat state is a JSON file on local disk: it survives a process restart, not
  a redeploy on a host with ephemeral disk. Stored `file_id`s in "My files"
  are Telegram-side, so they still work after a restart.
- No queue: at most MAX_PARALLEL conversions run at once; anything beyond gets
  an immediate "busy" reply.

## Tests
```
python3 tests/run_tests.py /path/to/a/video.mp4
```
Runs the real handlers against a fake Telegram API, converts real files and
prints duration / size / codec / cover / LUFS / true peak for every output.

## License

Is project me TinyASR (GPL-3.0) use hua hai, isliye ye project bhi GPL-3.0 hai.
This project uses TinyASR (https://github.com/dkaraush/tinyasr), licensed under GPL-3.0, so this project is licensed under GPL-3.0 as well. See LICENSE.
