"""All user-facing strings, in Hinglish (default), English and Hindi."""

LANGS = ("hn", "en", "hi")
LANG_NAMES = {"hn": "Hinglish", "en": "English", "hi": "हिंदी"}

T = {
    "hn": {
        "start": ("Namaste {name}! 🎵\n\n"
                  "Video ya audio file bhejo — main uska MP3 / M4A bana dunga.\n"
                  "Trim, effects, speed, title aur cover — sab free, koi daily "
                  "limit nahi.\n\nBas file bhej do."),
        "btn_settings": "⚙️ Settings",
        "btn_files": "📁 My files",
        "btn_how": "❓ Kaise kaam karta hai",
        "btn_lang": "🌐 Language",
        "btn_free": "✅ Sab free hai",
        "btn_invite": "👥 Dost ko bhejo",
        "free_text": ("Koi premium nahi, koi daily limit nahi. 320 kbps, saare "
                      "effects — jitni baar chahe."),
        "invite_text": "Is bot ko doston ko bhejo: https://t.me/vid2mp3_conv_bot",
        "how_text": ("1. Video / audio file bhejo (Telegram bot limit: 20 MB "
                     "tak).\n2. Main MP3 bana kar bhej dunga.\n3. Neeche ke "
                     "buttons se Trim, Effects, Speed, Title/cover aur Format "
                     "badal sakte ho — phir Create dabao.\n4. Jo file bani wo "
                     "'My files' me 90 din tak rahegi."),
        "send_file": "Video ya audio file bhejo (max 20 MB).",
        "too_big": ("Ye file 20 MB se badi hai. Telegram bots 20 MB se badi "
                    "file download nahi kar sakte — isliye main ise convert "
                    "nahi kar paunga. Chhoti file bhejo."),
        "busy": "Abhi ek conversion chal raha hai. Ek minute baad try karo.",
        "downloading": "⬇️ Downloading…",
        "converting": "🎛 Converting… {steps}",
        "uploading": "⬆️ Uploading…",
        "done": "✅ Ho gaya — {dur} · {fmt}",
        "failed": "Sorry, convert nahi hua: {err}",
        "result_hint": "Kuch badalna hai? Neeche se chuno, phir Create dabao.",
        "btn_trim": "✂️ Trim",
        "btn_effects": "🎛 Effects",
        "btn_title": "🏷 Title, cover",
        "btn_format": "💾 Format",
        "btn_all": "⚙️ All options",
        "btn_create": "✅ Create",
        "btn_back": "⬅️ Back",
        "btn_reset": "♻️ Reset",
        "trim_title": ("✂️ Trim\n\nAbhi: {range}\n\n"
                       "Time bhejo is tarah: 0:30-1:45 (ya 30-105 seconds).\n"
                       "Ya neeche se 1 second aage-peeche karo."),
        "trim_ask": "Trim ka time bhejo: 0:30-1:45",
        "trim_bad": ("Samajh nahi aaya. Aise bhejo: 0:30-1:45 ya 30-105. "
                     "Sirf start: 0:30. Sirf end: -1:45."),
        "trim_none": "koi trim nahi",
        "start_m": "Start −1s",
        "start_p": "Start +1s",
        "end_m": "End −1s",
        "end_p": "End +1s",
        "effects_title": ("🎛 Effects\n\nEk se zyada chun sakte ho — tick lagte "
                          "rahenge. Phir Create dabao.\n\nAbhi: {on}"),
        "eff_bass": "Bass boost",
        "eff_8d": "8D audio",
        "eff_slowed": "Slowed + reverb",
        "eff_spedup": "Sped up",
        "eff_louder": "Louder",
        "eff_noise": "Less noise",
        "eff_echo": "Echo / delay",
        "eff_nightcore": "Nightcore",
        "eff_lofi": "LoFi",
        "eff_vocal": "Vocal boost",
        "eff_karaoke": "Karaoke (vocal hatao)",
        "btn_ringtone": "🔔 Ringtone (30s)",
        "cover_frame": "🎞 Video frame: {sec}s",
        "ask_cover_frame": "Video ke kis second ka frame cover bane? Number likho (jaise 5):",
        "frame_bad": "Ye second video me nahi hai. Video ki length ke andar koi number bhejo.",
        "ring_set": "Ringtone ban gayi - 30 second. Aur kuch badalna hai?",
        "silence_off": "Beech ki silence hatao",
        "ask_album": "Album ka naam likho (ya /skip):",
        "btn_cancel": "⏹ Cancel",
        "cancel_sent": "Cancel kar raha hoon...",
        "nothing_to_cancel": "Abhi koi conversion nahi chal raha.",
        "queued": "Line me lag gaya (#{n}). Pehla kaam khatam hote hi shuru karunga.",
        "queue_full": "Line bhar gayi (3 kaam pehle se hain). Thoda ruk ke try karo.",
        "btn_join": "🔗 2-3 file jodo",
        "btn_join_now": "✅ Jodo",
        "join_ask": "2 ya 3 files bhejo (video ya audio). Sab bhejne ke baad 'Jodo' dabao.",
        "join_got": "{n} file mili - {name}. Aur bhejo, ya 'Jodo' dabao.",
        "join_full": "3 file ho gayi. Ab 'Jodo' dabao.",
        "join_need_two": "Kam se kam 2 file chahiye. Aur bhejo.",
        "join_done": "{n} file jodi - {dur} · {fmt}",
        "btn_split": "✂️ Do hisson me todo",
        "split_part": "Hissa {part}/2 · {dur} · {fmt}",
        "split_done": "Do hisse taiyar - upar dono bhej diye.",
        "cover_frame_btn": "🎞 Cover: video ka frame (second chuno)",

        "speed_row": "Speed (pitch same rahega): {speed}",
        "pitch_on": "Pitch bhi badle: ON",
        "pitch_off": "Pitch bhi badle: OFF",
        "none_on": "kuch nahi",
        "title_title": ("🏷 Title aur cover\n\nTitle: {title}\nArtist: {artist}\n"
                        "Cover: {cover}"),
        "ask_title": "Title bhejo (ya 'skip' likho).",
        "ask_artist": "Artist ka naam bhejo (ya 'skip' likho).",
        "ask_cover": "Cover ke liye photo bhejo (ya 'skip' likho).",
        "cover_auto": "automatic (gaane ki photo)",
        "cover_none": "nahi",
        "cover_mine": "meri photo",
        "cover_auto_btn": "Cover: Automatic",
        "cover_none_btn": "Cover: None",
        "cover_mine_btn": "Cover: Meri photo",
        "no_title": "nahi",
        "format_title": ("💾 Format\n\nAbhi: {fmt} · {bitrate} kbps\n\n"
                         "MP3 sab jagah chalta hai, M4A chhota hota hai, "
                         "Voice telegram voice note ban jayega."),
        "fmt_mp3": "MP3",
        "fmt_m4a": "M4A",
        "fmt_voice": "Voice",
        "all_title": ("⚙️ All options\n\nFile: {name}\nTrim: {trim}\n"
                      "Effects: {effects}\nSpeed: {speed}\nTitle: {title}\n"
                      "Artist: {artist}\nCover: {cover}\nFormat: {fmt} · "
                      "{bitrate} kbps"),
        "settings_title": ("⚙️ Settings\n\nNaya video aane par: {mode}\n"
                           "Default format: {fmt}\nDefault bitrate: {bitrate} "
                           "kbps\nDefault artist: {artist}\nDefault cover: "
                           "{cover}\nLanguage: {lang}"),
        "mode_auto": "seedha MP3 bane (Audio right away)",
        "mode_edit": "pehle menu dikhe (Edit first)",
        "btn_mode_auto": "Audio right away",
        "btn_mode_edit": "Edit first",
        "btn_def_fmt": "Format: {fmt}",
        "btn_def_bit": "Bitrate: {bitrate}",
        "btn_def_artist": "Artist",
        "btn_def_cover": "Cover",
        "ask_def_artist": "Default artist ka naam bhejo (ya 'skip' likho).",
        "saved": "Save ho gaya.",
        "files_title": "📁 My files (90 din)\n\nJo file banayi wo dabao — "
                       "main wapas bhej dunga.",
        "files_empty": "Abhi koi file nahi hai. Ek video bhejo, main MP3 bana dunga.",
        "files_line": "{i}. {name} · {dur} · {fmt} {bitrate}k · {when}",
        "sent_again": "Ye file phir bhej raha hoon.",
        "not_found": "Ye file nahi mili — dobara banao.",
        "lang_title": "🌐 Language chuno:",
        "lang_set": "Language set: {lang}",
        "unknown": "Samajh nahi aaya. /start dabao ya file bhejo.",
        "premium_none": "Koi premium nahi — sab free hai.",
        "voice_hint": "Voice note bana diya.",
    },
    "en": {
        "start": ("Hi {name}! 🎵\n\nSend a video or audio file and I'll turn it "
                  "into MP3 / M4A.\nTrim, effects, speed, title and cover — all "
                  "free, no daily limit.\n\nJust send the file."),
        "btn_settings": "⚙️ Settings",
        "btn_files": "📁 My files",
        "btn_how": "❓ How it works",
        "btn_lang": "🌐 Language",
        "btn_free": "✅ All free",
        "btn_invite": "👥 Invite a friend",
        "free_text": ("No premium, no daily limit. 320 kbps, every effect, "
                      "as many times as you like."),
        "invite_text": "Share this bot with friends: https://t.me/vid2mp3_conv_bot",
        "how_text": ("1. Send a video / audio file (Telegram bot limit: 20 MB).\n"
                     "2. I send back the MP3.\n3. Use the buttons to change Trim, "
                     "Effects, Speed, Title/cover and Format, then tap Create.\n"
                     "4. Results stay in 'My files' for 90 days."),
        "send_file": "Send a video or audio file (max 20 MB).",
        "too_big": ("This file is over 20 MB. Telegram bots cannot download "
                    "files larger than 20 MB, so I cannot convert it. Send a "
                    "smaller file."),
        "busy": "Another conversion is running. Try again in a minute.",
        "downloading": "⬇️ Downloading…",
        "converting": "🎛 Converting… {steps}",
        "uploading": "⬆️ Uploading…",
        "done": "✅ Done — {dur} · {fmt}",
        "failed": "Sorry, conversion failed: {err}",
        "result_hint": "Want changes? Pick below, then tap Create.",
        "btn_trim": "✂️ Trim",
        "btn_effects": "🎛 Effects",
        "btn_title": "🏷 Title, cover",
        "btn_format": "💾 Format",
        "btn_all": "⚙️ All options",
        "btn_create": "✅ Create",
        "btn_back": "⬅️ Back",
        "btn_reset": "♻️ Reset",
        "trim_title": ("✂️ Trim\n\nNow: {range}\n\nSend the time like "
                       "0:30-1:45 (or 30-105 seconds).\nOr nudge by one second "
                       "below."),
        "trim_ask": "Send the trim time: 0:30-1:45",
        "trim_bad": ("Didn't get that. Send it like 0:30-1:45 or 30-105. "
                     "Start only: 0:30. End only: -1:45."),
        "trim_none": "no trim",
        "start_m": "Start −1s",
        "start_p": "Start +1s",
        "end_m": "End −1s",
        "end_p": "End +1s",
        "effects_title": ("🎛 Effects\n\nYou can combine several — ticks stay "
                          "on. Then tap Create.\n\nNow: {on}"),
        "eff_bass": "Bass boost",
        "eff_8d": "8D audio",
        "eff_slowed": "Slowed + reverb",
        "eff_spedup": "Sped up",
        "eff_louder": "Louder",
        "eff_noise": "Less noise",
        "eff_echo": "Echo / delay",
        "eff_nightcore": "Nightcore",
        "eff_lofi": "LoFi",
        "eff_vocal": "Vocal boost",
        "eff_karaoke": "Karaoke (remove vocal)",
        "btn_ringtone": "🔔 Ringtone (30s)",
        "cover_frame": "🎞 Video frame: {sec}s",
        "ask_cover_frame": "Which second of the video should the cover come from? Send a number (e.g. 5):",
        "frame_bad": "That second is not in the video. Send a number inside the video's length.",
        "ring_set": "Ringtone ready - 30 seconds. Anything else to change?",
        "silence_off": "Remove silence in the middle",
        "ask_album": "Album name (or /skip):",
        "btn_cancel": "⏹ Cancel",
        "cancel_sent": "Cancelling...",
        "nothing_to_cancel": "Nothing is converting right now.",
        "queued": "Queued (#{n}). I will start as soon as the current job finishes.",
        "queue_full": "The queue is full (3 jobs waiting). Try again in a bit.",
        "btn_join": "🔗 Join 2-3 files",
        "btn_join_now": "✅ Join",
        "join_ask": "Send 2 or 3 files (video or audio). Tap Join when you are done.",
        "join_got": "{n} file in - {name}. Send more, or tap Join.",
        "join_full": "That is 3 files. Tap Join now.",
        "join_need_two": "I need at least 2 files. Send more.",
        "join_done": "{n} files joined - {dur} · {fmt}",
        "btn_split": "✂️ Split in two",
        "split_part": "Part {part}/2 · {dur} · {fmt}",
        "split_done": "Both halves are ready - sent above.",
        "cover_frame_btn": "🎞 Cover: a frame from the video",

        "speed_row": "Speed (pitch stays same): {speed}",
        "pitch_on": "Change pitch too: ON",
        "pitch_off": "Change pitch too: OFF",
        "none_on": "nothing",
        "title_title": ("🏷 Title and cover\n\nTitle: {title}\nArtist: {artist}\n"
                        "Cover: {cover}"),
        "ask_title": "Send the title (or type 'skip').",
        "ask_artist": "Send the artist name (or type 'skip').",
        "ask_cover": "Send a photo for the cover (or type 'skip').",
        "cover_auto": "automatic",
        "cover_none": "none",
        "cover_mine": "my photo",
        "cover_auto_btn": "Cover: Automatic",
        "cover_none_btn": "Cover: None",
        "cover_mine_btn": "Cover: My photo",
        "no_title": "none",
        "format_title": ("💾 Format\n\nNow: {fmt} · {bitrate} kbps\n\n"
                         "MP3 plays everywhere, M4A is smaller, Voice becomes a "
                         "Telegram voice note."),
        "fmt_mp3": "MP3",
        "fmt_m4a": "M4A",
        "fmt_voice": "Voice",
        "all_title": ("⚙️ All options\n\nFile: {name}\nTrim: {trim}\n"
                      "Effects: {effects}\nSpeed: {speed}\nTitle: {title}\n"
                      "Artist: {artist}\nCover: {cover}\nFormat: {fmt} · "
                      "{bitrate} kbps"),
        "settings_title": ("⚙️ Settings\n\nWhen a new video arrives: {mode}\n"
                           "Default format: {fmt}\nDefault bitrate: {bitrate} "
                           "kbps\nDefault artist: {artist}\nDefault cover: "
                           "{cover}\nLanguage: {lang}"),
        "mode_auto": "convert right away",
        "mode_edit": "show the menu first",
        "btn_mode_auto": "Audio right away",
        "btn_mode_edit": "Edit first",
        "btn_def_fmt": "Format: {fmt}",
        "btn_def_bit": "Bitrate: {bitrate}",
        "btn_def_artist": "Artist",
        "btn_def_cover": "Cover",
        "ask_def_artist": "Send the default artist name (or 'skip').",
        "saved": "Saved.",
        "files_title": "📁 My files (90 days)\n\nTap one and I'll send it again.",
        "files_empty": "Nothing yet. Send a video and I'll make the MP3.",
        "files_line": "{i}. {name} · {dur} · {fmt} {bitrate}k · {when}",
        "sent_again": "Sending that file again.",
        "not_found": "That file is gone — create it again.",
        "lang_title": "🌐 Choose a language:",
        "lang_set": "Language set: {lang}",
        "unknown": "Didn't get that. Tap /start or send a file.",
        "premium_none": "No premium — everything is free.",
        "voice_hint": "Made a voice note.",
    },
}

# Hindi (Devanagari) - only the strings that matter most; the rest fall back
# to Hinglish so the bot is never blank in any language.
T["hi"] = dict(T["hn"])
T["hi"].update({
    "start": ("नमस्ते {name}! 🎵\n\nवीडियो या ऑडियो फ़ाइल भेजो — मैं उसका MP3 / "
              "M4A बना दूँगा।\nTrim, effects, speed, title और cover — सब फ्री, "
              "कोई डेली लिमिट नहीं।\n\nबस फ़ाइल भेज दो।"),
    "btn_settings": "⚙️ सेटिंग्स",
    "btn_files": "📁 मेरी फ़ाइलें",
    "btn_how": "❓ कैसे काम करता है",
    "btn_lang": "🌐 भाषा",
    "btn_free": "✅ सब फ्री है",
    "btn_invite": "👥 दोस्त को भेजो",
    "send_file": "वीडियो या ऑडियो फ़ाइल भेजो (max 20 MB)।",
    "too_big": ("यह फ़ाइल 20 MB से बड़ी है। Telegram bots 20 MB से बड़ी फ़ाइल "
                "डाउनलोड नहीं कर सकते — छोटी फ़ाइल भेजो।"),
    "downloading": "⬇️ डाउनलोड हो रहा है…",
    "converting": "🎛 कन्वर्ट हो रहा है… {steps}",
    "uploading": "⬆️ भेज रहा हूँ…",
    "btn_trim": "✂️ ट्रिम",
    "btn_effects": "🎛 इफ़ेक्ट्स",
    "btn_title": "🏷 टाइटल, कवर",
    "btn_format": "💾 फ़ॉर्मेट",
    "btn_all": "⚙️ सभी विकल्प",
    "btn_create": "✅ बनाओ",
    "btn_back": "⬅️ वापस",
    "trim_ask": "ट्रिम का समय भेजो: 0:30-1:45",
    "trim_bad": ("समझ नहीं आया। ऐसे भेजो: 0:30-1:45 या 30-105। सिर्फ़ शुरू: "
                 "0:30। सिर्फ़ अंत: -1:45।"),
    "ask_title": "टाइटल भेजो (या 'skip' लिखो)।",
    "ask_artist": "आर्टिस्ट का नाम भेजो (या 'skip' लिखो)।",
    "ask_cover": "कवर के लिए फ़ोटो भेजो (या 'skip' लिखो)।",
    "unknown": "समझ नहीं आया। /start दबाओ या फ़ाइल भेजो।",
    "silence_off": "बीच की साइलेंस हटाओ",
    "eff_echo": "इको / डिले",
    "eff_nightcore": "नाइटकोर",
    "eff_lofi": "लो-फ़ाई",
    "eff_vocal": "वोकल बूस्ट",
    "eff_karaoke": "कराओके (आवाज़ हटाओ)",
    "btn_ringtone": "🔔 रिंगटोन (30s)",
    "cover_frame": "🎞 वीडियो फ्रेम: {sec}s",
    "ask_cover_frame": "वीडियो के किस सेकंड का फ्रेम कवर बने? नंबर भेजो (जैसे 5):",
    "frame_bad": "ये सेकंड वीडियो में नहीं है। वीडियो की लंबाई के अंदर नंबर भेजो।",
    "ring_set": "रिंगटोन बन गई - 30 सेकंड। और कुछ बदलना है?",
    "silence_off": "बीच की साइलेंस हटाओ",
    "ask_album": "एल्बम का नाम लिखो (या /skip):",
    "btn_cancel": "⏹ रोको",
    "cancel_sent": "रोक रहा हूँ...",
    "nothing_to_cancel": "अभी कोई कन्वर्ज़न नहीं चल रहा।",
    "queued": "लाइन में लग गया (#{n})। पहला काम खत्म होते ही शुरू करूँगा।",
    "queue_full": "लाइन भर गई (3 काम पहले से हैं)। थोड़ा रुक कर कोशिश करो।",
    "btn_join": "🔗 2-3 फ़ाइल जोड़ो",
    "btn_join_now": "✅ जोड़ो",
    "join_ask": "2 या 3 फ़ाइल भेजो (वीडियो या ऑडियो)। सब भेजने के बाद 'जोड़ो' दबाओ।",
    "join_got": "{n} फ़ाइल मिली - {name}। और भेजो, या 'जोड़ो' दबाओ।",
    "join_full": "3 फ़ाइल हो गईं। अब 'जोड़ो' दबाओ।",
    "join_need_two": "कम से कम 2 फ़ाइल चाहिए। और भेजो।",
    "join_done": "{n} फ़ाइल जोड़ी - {dur} · {fmt}",
    "btn_split": "✂️ दो हिस्सों में तोड़ो",
    "split_part": "हिस्सा {part}/2 · {dur} · {fmt}",
    "split_done": "दोनों हिस्से तैयार - ऊपर भेज दिए।",
    "cover_frame_btn": "🎞 कवर: वीडियो का फ्रेम (सेकंड चुनो)",

    "btn_ringtone": "🔔 रिंगटोन (30s)",
    "ring_set": "रिंगटोन बना रहा हूँ — पहले 30 सेकंड, MP3 192k।",
    "ask_album": "एल्बम का नाम भेजो (या 'skip' लिखो)।",
    "cover_frame_btn": "कवर: वीडियो का फ़्रेम",
    "cover_frame": "वीडियो का {sec}s फ़्रेम",
    "ask_cover_frame": "वीडियो के किस सेकंड का फ़्रेम कवर बने? नंबर भेजो (जैसे 12 या 12.5)।",
    "frame_bad": "नंबर समझ नहीं आया। जैसे 12 या 12.5 भेजो।",
})


def t(lang: str, key: str) -> str:
    return (T.get(lang) or T["hn"]).get(key) or T["hn"].get(key) or key
