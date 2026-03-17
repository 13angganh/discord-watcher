"""
DiscordWatcher Bot
Polling Telegram channel/grup → deteksi Discord invite link → kirim notif ke chat pribadi
"""

import os
import re
import time
import logging
import requests

# ── Logging ──────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S"
)
log = logging.getLogger("DiscordWatcher")

# ── Config dari Environment Variables ────────────────────────
BOT_TOKEN    = os.environ.get("BOT_TOKEN", "")       # Token dari @BotFather
WATCH_CHAT   = os.environ.get("WATCH_CHAT", "")      # Channel/grup yang dipantau, contoh: @guaremperor
NOTIFY_CHAT  = os.environ.get("NOTIFY_CHAT", "")     # Chat ID pribadi kamu (dapat dari @userinfobot)
POLL_INTERVAL = int(os.environ.get("POLL_INTERVAL", "2"))  # Detik antar polling (default 2)

# ── Validasi config ───────────────────────────────────────────
def validate_config():
    missing = []
    if not BOT_TOKEN:   missing.append("BOT_TOKEN")
    if not WATCH_CHAT:  missing.append("WATCH_CHAT")
    if not NOTIFY_CHAT: missing.append("NOTIFY_CHAT")
    if missing:
        log.error(f"Environment variables belum diset: {', '.join(missing)}")
        log.error("Set di Railway/Render dashboard → Environment Variables")
        raise SystemExit(1)

# ── Discord link regex ────────────────────────────────────────
DISCORD_RE = re.compile(
    r"(?:https?://)?(?:www\.)?discord(?:\.gg|app\.com/invite|\.com/invite)/([a-zA-Z0-9\-_]+)",
    re.IGNORECASE
)

def extract_discord_links(text: str) -> list:
    if not text:
        return []
    matches = DISCORD_RE.findall(text)
    return list(dict.fromkeys(f"https://discord.gg/{m}" for m in matches))

# ── Telegram API helpers ──────────────────────────────────────
BASE = f"https://api.telegram.org/bot{BOT_TOKEN}"

def tg_get(method, params=None, timeout=10):
    try:
        r = requests.get(f"{BASE}/{method}", params=params, timeout=timeout)
        return r.json()
    except Exception as e:
        log.warning(f"TG GET {method} error: {e}")
        return None

def tg_post(method, data, timeout=10):
    try:
        r = requests.post(f"{BASE}/{method}", json=data, timeout=timeout)
        return r.json()
    except Exception as e:
        log.warning(f"TG POST {method} error: {e}")
        return None

def send_notification(links: list, source_chat: str, source_text: str):
    """Kirim notifikasi ke chat pribadi dengan tombol join"""
    for link in links:
        # Preview text dari pesan asli (maks 80 char)
        preview = source_text[:80].replace("\n", " ") if source_text else ""
        if len(source_text or "") > 80:
            preview += "..."

        text = (
            f"🚨 *DISCORD INVITE DETECTED*\n\n"
            f"📢 Dari: `{source_chat}`\n"
            f"🔗 Link: `{link}`\n"
            f"💬 Pesan: _{preview}_\n\n"
            f"⚡ Tap tombol di bawah untuk langsung join\\!"
        )

        payload = {
            "chat_id": NOTIFY_CHAT,
            "text": text,
            "parse_mode": "MarkdownV2",
            "reply_markup": {
                "inline_keyboard": [[
                    {"text": "⚡ JOIN DISCORD", "url": link}
                ]]
            }
        }
        result = tg_post("sendMessage", payload)
        if result and result.get("ok"):
            log.info(f"✅ Notifikasi terkirim: {link}")
        else:
            log.warning(f"❌ Gagal kirim notif: {result}")
            # Fallback: kirim plain text tanpa markdown
            tg_post("sendMessage", {
                "chat_id": NOTIFY_CHAT,
                "text": f"🚨 Discord invite ditemukan!\n\n{link}\n\nDari: {source_chat}",
                "reply_markup": {
                    "inline_keyboard": [[
                        {"text": "⚡ JOIN DISCORD", "url": link}
                    ]]
                }
            })

# ── Main polling loop ─────────────────────────────────────────
def get_initial_offset() -> int:
    """Ambil offset terbaru agar tidak proses pesan lama"""
    result = tg_get("getUpdates", {"limit": 1, "offset": -1})
    if result and result.get("ok") and result["result"]:
        return result["result"][-1]["update_id"] + 1
    return 0

def normalize_chat_id(chat_id: str) -> str:
    """Normalisasi chat ID — bisa @username atau angka"""
    return chat_id.strip()

def match_chat(msg_chat: dict, target: str) -> bool:
    """Cek apakah pesan dari chat yang dipantau"""
    target_clean = target.lstrip("@").lower()
    chat_id      = str(msg_chat.get("id", ""))
    chat_username = msg_chat.get("username", "").lower()
    return chat_id == target or chat_username == target_clean

def extract_text_from_update(msg: dict) -> str:
    """Ambil semua teks + URL dari pesan termasuk entity links"""
    parts = []
    if msg.get("text"):       parts.append(msg["text"])
    if msg.get("caption"):    parts.append(msg["caption"])

    # URL dari entities (link preview, hyperlink tersembunyi)
    for entity in msg.get("entities", []) + msg.get("caption_entities", []):
        if entity.get("url"):
            parts.append(entity["url"])

    return " ".join(parts)

def run():
    validate_config()

    watch  = normalize_chat_id(WATCH_CHAT)
    log.info(f"🚀 DiscordWatcher mulai")
    log.info(f"   Memantau : {WATCH_CHAT}")
    log.info(f"   Notif ke : {NOTIFY_CHAT}")
    log.info(f"   Interval : {POLL_INTERVAL} detik")

    # Test koneksi bot
    me = tg_get("getMe")
    if not me or not me.get("ok"):
        log.error("❌ Bot token tidak valid atau tidak bisa konek ke Telegram")
        raise SystemExit(1)
    log.info(f"   Bot      : @{me['result']['username']}")

    # Kirim pesan startup ke chat pribadi
    tg_post("sendMessage", {
        "chat_id": NOTIFY_CHAT,
        "text": f"✅ *DiscordWatcher aktif\\!*\n\nMemantau: `{WATCH_CHAT}`\nInterval: {POLL_INTERVAL} detik",
        "parse_mode": "MarkdownV2"
    })

    # Skip pesan lama
    offset = get_initial_offset()
    log.info(f"   Offset   : {offset} (skip pesan lama)")

    # Set untuk deduplikasi link yang sudah dikirim
    sent_links: set = set()

    consecutive_errors = 0

    while True:
        try:
            result = tg_get("getUpdates", {
                "offset": offset,
                "limit": 50,
                "timeout": 5
            }, timeout=15)

            if result is None:
                consecutive_errors += 1
                if consecutive_errors >= 5:
                    log.warning("⚠ 5 error berturut — tunggu 30 detik")
                    time.sleep(30)
                    consecutive_errors = 0
                else:
                    time.sleep(POLL_INTERVAL)
                continue

            if not result.get("ok"):
                err = result.get("description", "Unknown error")
                log.warning(f"⚠ Telegram API error: {err}")
                time.sleep(10)
                continue

            consecutive_errors = 0

            for upd in result["result"]:
                offset = upd["update_id"] + 1

                msg = (
                    upd.get("message") or
                    upd.get("channel_post") or
                    upd.get("edited_message") or
                    upd.get("edited_channel_post")
                )
                if not msg:
                    continue

                # Filter: hanya dari chat yang dipantau
                if not match_chat(msg.get("chat", {}), watch):
                    continue

                text  = extract_text_from_update(msg)
                links = extract_discord_links(text)

                if links:
                    chat_name = (
                        msg["chat"].get("title") or
                        msg["chat"].get("username") or
                        str(msg["chat"].get("id"))
                    )
                    log.info(f"🎯 Link ditemukan di [{chat_name}]: {links}")

                    # Deduplikasi — jangan kirim link yang sama dalam 1 jam
                    new_links = [l for l in links if l not in sent_links]
                    if new_links:
                        send_notification(new_links, chat_name, text)
                        sent_links.update(new_links)
                        # Bersihkan cache setelah 1000 link agar tidak memory leak
                        if len(sent_links) > 1000:
                            sent_links.clear()

            time.sleep(POLL_INTERVAL)

        except KeyboardInterrupt:
            log.info("Bot dihentikan manual")
            break
        except Exception as e:
            log.error(f"Unexpected error: {e}")
            time.sleep(5)

if __name__ == "__main__":
    run()
