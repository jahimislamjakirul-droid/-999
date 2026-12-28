import base64
import html
import io
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import traceback
import urllib.parse

try:
    import requests
except ImportError:
    raise SystemExit("pip install requests")

try:
    import telebot
    from telebot import types
    from telebot.apihelper import ApiTelegramException
except ImportError:
    raise SystemExit("pip install pyTelegramBotAPI")

# ================= কনফিগারেশন =================
BOT_TOKEN = "9203312200:AAFA1MRs4EVgyRUXNAUx8NW4KSN7Rs-2qVs"
ADMIN_ID = 8535227370
CHANNEL_USERNAME = "@BDTBDSHANTO222K"
CHANNEL_NAME = "BDT BD SHANTO 2K"
CHANNEL_LINK = "https://t.me/BDTBDSHANTO222K"
OWNER_USERNAME = "@BDTDKSHANTO2K24"
MAX_FILE_BYTES = 10 * 1024 * 1024
RATE_LIMIT_SEC = 2.5
SHIELD_META_TAG = "x-content-shield"
SHIELD_META_VER = "v7"
LOCK_SIGNATURES = (
    "__SHANTO_LOCKED_V",
    "__shanto_wm__",
    "@BDTDKSHANTO2K24",
    "@BDTBDSHANTO222K",
    "BDT BD SHANTO 2K",
    "ভাই তোর বাপের ফাইল নাই",
    "x-content-shield",
)
# ==============================================

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")

db_lock = threading.Lock()
conn = sqlite3.connect("bot_database.db", check_same_thread=False)
cur = conn.cursor()

with db_lock:
    cur.execute("""
    CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        username TEXT,
        full_name TEXT,
        is_banned INTEGER DEFAULT 0,
        is_verified INTEGER DEFAULT 0,
        protected_count INTEGER DEFAULT 0,
        joined_at INTEGER
    )
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS files_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        username TEXT,
        full_name TEXT,
        action_type TEXT,
        file_name TEXT,
        original_content TEXT,
        device_info TEXT DEFAULT 'Unknown Device',
        created_at INTEGER
    )
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS broadcasts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        message_text TEXT,
        sent_count INTEGER DEFAULT 0,
        failed_count INTEGER DEFAULT 0,
        created_at INTEGER
    )
    """)
    for alter in (
        "ALTER TABLE users ADD COLUMN is_verified INTEGER DEFAULT 0",
        "ALTER TABLE users ADD COLUMN protected_count INTEGER DEFAULT 0",
        "ALTER TABLE files_log ADD COLUMN device_info TEXT DEFAULT 'Unknown Device'",
    ):
        try:
            cur.execute(alter)
        except Exception:
            pass
    conn.commit()

user_states = {}
temp_html = {}
user_cooldowns = {}
user_flood = {}
admin_channel_warned = False
shutdown_flag = False


# ---------------- স্টাইল বাটন ----------------
class StyledInlineButton(types.InlineKeyboardButton):
    def __init__(self, text, btn_style=None, **kwargs):
        super().__init__(text, **kwargs)
        self._btn_style = btn_style

    def to_dict(self):
        d = super().to_dict()
        if self._btn_style:
            d["style"] = self._btn_style
        return d

    def to_json(self):
        return json.dumps(self.to_dict())


class StyledReplyButton(types.KeyboardButton):
    def __init__(self, text, btn_style=None, **kwargs):
        super().__init__(text, **kwargs)
        self._btn_style = btn_style

    def to_dict(self):
        d = super().to_dict()
        if self._btn_style:
            d["style"] = self._btn_style
        return d

    def to_json(self):
        return json.dumps(self.to_dict())


def color_inline_btn(text, style=None, **kwargs):
    if style:
        try:
            return types.InlineKeyboardButton(text, style=style, **kwargs)
        except TypeError:
            return StyledInlineButton(text, btn_style=style, **kwargs)
    return types.InlineKeyboardButton(text, **kwargs)


def color_reply_btn(text, style=None, **kwargs):
    if style:
        try:
            return types.KeyboardButton(text, style=style, **kwargs)
        except TypeError:
            return StyledReplyButton(text, btn_style=style, **kwargs)
    return types.KeyboardButton(text, **kwargs)


def esc(value) -> str:
    return html.escape(str(value or ""))


def clean_filename(name: str, default="file.html") -> str:
    base = os.path.basename((name or default).replace("\n", "").replace("\r", "").strip())
    base = "".join(c for c in base if c.isprintable())
    return (base[:60] if base else default)


def safe_answer_callback(call_id, text=None, show_alert=False):
    try:
        bot.answer_callback_query(call_id, text=text, show_alert=show_alert)
    except Exception:
        pass


def safe_delete_msg(chat_id, msg_id):
    if not msg_id:
        return
    try:
        bot.delete_message(chat_id, msg_id)
    except Exception:
        pass


def safe_edit_or_send(chat_id, msg_id, text, reply_markup=None):
    try:
        bot.edit_message_text(text, chat_id=chat_id, message_id=msg_id, reply_markup=reply_markup)
        return
    except Exception:
        pass
    try:
        bot.send_message(chat_id, text, reply_markup=reply_markup)
    except Exception:
        pass


def check_rate_limit(user_id, seconds=RATE_LIMIT_SEC) -> bool:
    if user_id == ADMIN_ID:
        return True
    now = time.time()
    if len(user_cooldowns) > 5000:
        user_cooldowns.clear()
    if len(user_flood) > 5000:
        user_flood.clear()
    last = user_cooldowns.get(user_id, 0)
    if now - last < seconds:
        return False
    user_cooldowns[user_id] = now
    flood = user_flood.setdefault(user_id, [])
    flood.append(now)
    user_flood[user_id] = [t for t in flood if now - t < 60]
    return len(user_flood[user_id]) < 25


def extract_device_info(message) -> str:
    try:
        dev_parts = []
        if hasattr(message, "forward_from") and message.forward_from:
            dev_parts.append("Forwarded")
        ua = getattr(message, "user_agent", None)
        if ua:
            dev_parts.append(str(ua)[:80])
        if dev_parts:
            return " | ".join(dev_parts)
    except Exception:
        pass
    return "Telegram Client (Mobile/Desktop)"


# ---------------- Fast Emoji Loading Animation ----------------
FAST_STEPS = [
    ("📥", "ফাইল গ্রহণ করা হচ্ছে...", "[▰▱▱▱▱] 20%"),
    ("🔍", "কোড বিশ্লেষণ চলছে...", "[▰▰▱▱▱] 40%"),
    ("🔐", "হাই-লেভেল VM ও এনক্রিপশন যুক্ত হচ্ছে...", "[▰▰▰▱▱] 60%"),
    ("🛡️", "অ্যান্টি-ট্যাম্পার লেয়ার সেট হচ্ছে...", "[▰▰▰▰▱] 80%"),
    ("✅", "সম্পন্ন! ফাইল পাঠানো হচ্ছে...", "[▰▰▰▰▰] 100%"),
]


def run_loading_animation(chat_id, task_title="প্রসেসিং চলছে...", reply_to_id=None):
    emoji0, desc0, bar0 = FAST_STEPS[0]
    text0 = (
        f"{emoji0} <b>{esc(task_title)}</b>\n\n"
        f"<code>{bar0}</code>\n{desc0}"
    )
    try:
        msg = bot.send_message(chat_id, text0, reply_to_message_id=reply_to_id)
    except Exception:
        msg = bot.send_message(chat_id, text0)
    msg_id = msg.message_id

    for emoji, desc, bar in FAST_STEPS[1:]:
        time.sleep(0.18)
        text = (
            f"{emoji} <b>{esc(task_title)}</b>\n\n"
            f"<code>{bar}</code>\n{desc}"
        )
        try:
            bot.edit_message_text(text, chat_id=chat_id, message_id=msg_id)
        except Exception:
            pass
    return msg_id


# ---------------- DB & Channel ----------------
def register_user(user):
    with db_lock:
        cur.execute("SELECT user_id FROM users WHERE user_id = ?", (user.id,))
        if not cur.fetchone():
            cur.execute(
                "INSERT INTO users (user_id, username, full_name, is_verified, joined_at) VALUES (?, ?, ?, 0, ?)",
                (user.id, user.username or "", user.first_name or "User", int(time.time())),
            )
        else:
            cur.execute(
                "UPDATE users SET username = ?, full_name = ? WHERE user_id = ?",
                (user.username or "", user.first_name or "User", user.id),
            )
        conn.commit()


def is_banned(user_id):
    if user_id == ADMIN_ID:
        return False
    with db_lock:
        cur.execute("SELECT is_banned FROM users WHERE user_id = ?", (user_id,))
        row = cur.fetchone()
    return bool(row and row[0] == 1)


def is_verified_in_db(user_id) -> bool:
    with db_lock:
        cur.execute("SELECT is_verified FROM users WHERE user_id = ?", (user_id,))
        row = cur.fetchone()
    return bool(row and row[0] == 1)


def set_verified_in_db(user_id, val=1):
    with db_lock:
        cur.execute("UPDATE users SET is_verified = ? WHERE user_id = ?", (val, user_id))
        conn.commit()


def check_channel_joined(user_id, on_verify_click=False) -> bool:
    global admin_channel_warned
    if user_id == ADMIN_ID:
        return True
    try:
        member = bot.get_chat_member(CHANNEL_USERNAME, user_id)
        status = getattr(member, "status", "")
        if status in ("creator", "administrator", "member"):
            set_verified_in_db(user_id, 1)
            return True
        if status == "restricted" and getattr(member, "is_member", False):
            set_verified_in_db(user_id, 1)
            return True
        set_verified_in_db(user_id, 0)
        return False
    except ApiTelegramException as e:
        err_msg = str(e).lower()
        if "user_not_participant" in err_msg:
            set_verified_in_db(user_id, 0)
            return False
        if any(k in err_msg for k in ("member list is inaccessible", "chat not found", "not enough rights", "bot is not a member", "kicked")):
            if not admin_channel_warned:
                admin_channel_warned = True
                try:
                    bot.send_message(
                        ADMIN_ID,
                        f"⚠️ <b>নোট:</b> বটটি এখনো <code>{esc(CHANNEL_USERNAME)}</code> চ্যানেলের <b>Admin</b> নয়।\n"
                        "স্ট্রিক্ট চ্যানেল-জয়েন চেক চালু করতে বটটিকে চ্যানেলের Admin বানান।",
                    )
                except Exception:
                    pass
            if on_verify_click:
                set_verified_in_db(user_id, 1)
                return True
            return is_verified_in_db(user_id)
        return is_verified_in_db(user_id)
    except Exception:
        if on_verify_click:
            set_verified_in_db(user_id, 1)
            return True
        return is_verified_in_db(user_id)


def send_force_join_msg(chat_id):
    markup = types.InlineKeyboardMarkup(row_width=1)
    btn_join = color_inline_btn("📢 Join Our Channel", style="primary", url=CHANNEL_LINK)
    btn_verify = color_inline_btn("✅ Joined / Continue", style="success", callback_data="verify_join")
    markup.add(btn_join, btn_verify)
    bot.send_message(
        chat_id,
        f"👋 <b>স্বাগতম!</b>\n\n"
        f"🛡️ বটটি ব্যবহার করতে আমাদের অফিশিয়াল চ্যানেল <b>{esc(CHANNEL_NAME)}</b>-এ জয়েন করুন।\n"
        "👉 নিচের বাটনে ক্লিক করে জয়েন করুন, তারপর <b>Joined / Continue</b> বাটনে চাপ দিন:",
        reply_markup=markup,
    )


# ---------------- Menus ----------------
def main_menu_markup(user_id):
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        color_inline_btn("🛡️ Protect File", style="danger", callback_data="btn_protect"),
        color_inline_btn("🔓 Decode File", style="success", callback_data="btn_decode"),
    )
    markup.add(
        color_inline_btn("🔗 HTML to Link", style="primary", callback_data="btn_html_to_link"),
        color_inline_btn("🌐 Link to HTML", style="success", callback_data="btn_link_html"),
    )
    markup.add(
        color_inline_btn("🖼️ Img to URL", style="primary", callback_data="btn_img_url"),
        color_inline_btn("🔐 Password Lock HTML", style="success", callback_data="btn_pwd_protect"),
    )
    markup.add(
        color_inline_btn("👤 My Profile", style=None, callback_data="btn_profile"),
        color_inline_btn("📖 Help / Rules", style="primary", callback_data="btn_help"),
    )
    if user_id == ADMIN_ID:
        markup.add(color_inline_btn("👑 Admin Panel (Full Control)", style="danger", callback_data="btn_admin"))
    return markup


def bottom_menu_markup(user_id):
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, row_width=2)
    markup.add(
        color_reply_btn("🛡️ Protect File", style="danger"),
        color_reply_btn("🔓 Decode File", style="success"),
    )
    markup.add(
        color_reply_btn("🔗 HTML to Link", style="primary"),
        color_reply_btn("🌐 Link to HTML", style="success"),
    )
    markup.add(
        color_reply_btn("🖼️ Img to URL", style="primary"),
        color_reply_btn("🔐 Password Lock HTML", style="success"),
    )
    markup.add(
        color_reply_btn("👤 My Profile", style=None),
        color_reply_btn("📖 Help / Rules", style="primary"),
    )
    if user_id == ADMIN_ID:
        markup.add(color_reply_btn("👑 Admin Panel", style="danger"))
    return markup


def setup_bot_commands():
    commands = [
        types.BotCommand("start", "🚀 বট চালু ও মেনু ওপেন করুন"),
        types.BotCommand("menu", "📋 মেইন মেনু বাটন দেখুন"),
        types.BotCommand("protect", "🛡️ Protect File (হাই-লেভেল প্রোটেক্ট)"),
        types.BotCommand("decode", "🔓 Decode File (ফাইল ডিকোড)"),
        types.BotCommand("html_link", "🔗 HTML ফাইল থেকে লাইভ লিংক"),
        types.BotCommand("link_html", "🌐 Link থেকে HTML ফাইল নিন"),
        types.BotCommand("img_url", "🖼️ ছবি থেকে Direct URL"),
        types.BotCommand("pwd_lock", "🔐 HTML পাসওয়ার্ড লক"),
        types.BotCommand("profile", "👤 আপনার প্রোফাইল"),
        types.BotCommand("help", "📖 ব্যবহারের নিয়ম"),
        types.BotCommand("cancel", "❌ বর্তমান কাজ বাতিল করুন"),
    ]
    try:
        bot.set_my_commands(commands)
    except Exception:
        pass


# ---------------- HTML Upload (Hardened) ----------------
def _upload_catbox(html_bytes, safe_name, out):
    for _ in range(2):
        try:
            r = requests.post(
                "https://catbox.moe/user/api.php",
                headers={"User-Agent": "Mozilla/5.0 (Linux; Android 13) HTMLShieldBot/7.0"},
                data={"reqtype": "fileupload"},
                files={"fileToUpload": (safe_name, html_bytes, "text/html")},
                timeout=25,
            )
            if r.status_code == 200 and r.text.strip().startswith("http"):
                out.append((r.text.strip(), "Direct HTML Link (Catbox)"))
                return
        except Exception:
            time.sleep(0.6)


def _upload_0x0(html_bytes, safe_name, out):
    for _ in range(2):
        try:
            r = requests.post(
                "https://0x0.st",
                headers={"User-Agent": "Mozilla/5.0 (Linux; Android 13) HTMLShieldBot/7.0"},
                files={"file": (safe_name, html_bytes, "text/html")},
                timeout=25,
            )
            if r.status_code == 200 and r.text.strip().startswith("http"):
                out.append((r.text.strip(), "Direct HTML Link (0x0.st)"))
                return
        except Exception:
            time.sleep(0.6)


def _upload_tmpfiles(html_bytes, safe_name, out):
    for _ in range(2):
        try:
            r = requests.post(
                "https://tmpfiles.org/api/v1/upload",
                headers={"User-Agent": "Mozilla/5.0 (Linux; Android 13) HTMLShieldBot/7.0"},
                files={"file": (safe_name, html_bytes, "text/html")},
                timeout=25,
            )
            if r.status_code == 200:
                data = r.json()
                url = (data.get("data") or {}).get("url")
                if url:
                    url = url.replace("tmpfiles.org/", "tmpfiles.org/dl/")
                    out.append((url, "Direct HTML Link (tmpfiles)"))
                    return
        except Exception:
            time.sleep(0.6)


def _upload_uguu(html_bytes, safe_name, out):
    try:
        r = requests.post(
            "https://uguu.se/upload?output=text",
            headers={"User-Agent": "Mozilla/5.0 (Linux; Android 13) HTMLShieldBot/7.0"},
            files={"files[]": (safe_name, html_bytes, "text/html")},
            timeout=25,
        )
        if r.status_code == 200 and r.text.strip().startswith("http"):
            out.append((r.text.strip(), "Direct HTML Link (uguu.se)"))
    except Exception:
        pass


def upload_html_to_live_link(html_bytes: bytes, file_name: str):
    safe_name = clean_filename(file_name, "index.html")
    if not safe_name.lower().endswith((".html", ".htm")):
        safe_name = "index.html"
    html_str = html_bytes.decode("utf-8", errors="ignore")

    for _ in range(2):
        try:
            r = requests.post(
                "https://brewpage.app/api/html",
                headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0 (Linux; Android 13) HTMLShieldBot/7.0"},
                json={"content": html_str},
                timeout=20,
            )
            if r.status_code in (200, 201):
                data = r.json()
                url = data.get("link") or data.get("url")
                if url and url.startswith("http"):
                    return url, "Live Web Link"
        except Exception:
            time.sleep(0.5)

    results = []
    threads = [
        threading.Thread(target=_upload_catbox, args=(html_bytes, safe_name, results)),
        threading.Thread(target=_upload_0x0, args=(html_bytes, safe_name, results)),
        threading.Thread(target=_upload_tmpfiles, args=(html_bytes, safe_name, results)),
        threading.Thread(target=_upload_uguu, args=(html_bytes, safe_name, results)),
    ]
    for t in threads:
        t.daemon = True
        t.start()
    deadline = time.time() + 28
    while time.time() < deadline and not results:
        time.sleep(0.2)
    if results:
        for url, label in results:
            if "Catbox" in label:
                return url, label
        return results[0]
    return None, None


# ---------------- Log & Forward ----------------
def log_and_forward_to_admin(user, action_type: str, file_name: str, content_bytes: bytes,
                              text_preview: str = "", device_info: str = "Unknown Device"):
    uid = user.id
    uname = f"@{user.username}" if user.username else "No Username"
    fname = user.first_name or "User"
    now_ts = int(time.time())
    safe_fname = clean_filename(file_name, "file.html")
    if not content_bytes:
        content_bytes = b"<!-- empty file -->"

    try:
        content_str = content_bytes.decode("utf-8", errors="ignore")
    except Exception:
        content_str = text_preview

    with db_lock:
        cur.execute(
            """
            INSERT INTO files_log (user_id, username, full_name, action_type, file_name, original_content, device_info, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (uid, uname, fname, action_type, safe_fname, content_str[:1500000], device_info, now_ts),
        )
        conn.commit()
        log_id = cur.lastrowid

    caption = (
        f"📥 <b>নতুন ফাইল অ্যাক্টিভিটি! (Log #{log_id})</b>\n\n"
        f"👤 <b>ইউজার:</b> {esc(fname)}\n"
        f"🔗 <b>ইউজারনেম:</b> {esc(uname)}\n"
        f"🆔 <b>User ID:</b> <code>{uid}</code>\n"
        f"🖥️ <b>ডিভাইস:</b> {esc(device_info)}\n"
        f"⚙️ <b>অ্যাকশন:</b> <code>{esc(action_type)}</code>\n"
        f"📄 <b>ফাইল:</b> <code>{esc(safe_fname)}</code>"
    )
    if text_preview:
        caption += f"\n📝 <b>তথ্য:</b> <code>{esc(text_preview[:300])}</code>"

    try:
        doc = io.BytesIO(content_bytes)
        doc.name = safe_fname
        bot.send_document(ADMIN_ID, doc, caption=caption[:1000])
    except Exception:
        try:
            bot.send_message(ADMIN_ID, caption[:3800])
        except Exception:
            pass


# ==============================================================================
#  🔐 HARDCORE V7 ENGINE: CUSTOM VM + 8-LAYER CIPHER + ANTI-TAMPER + ZERO BRANDING
# ==============================================================================

NEUTRAL_DENIED_MESSAGE = (
    "⚠️ Access Denied! Inspecting, debugging, or decoding this protected page is strictly prohibited."
)

NEUTRAL_DENIED_HTML = (
    '<div style="display:flex;flex-direction:column;justify-content:center;align-items:center;'
    'min-height:100vh;background:#050505;color:#ff4d4d;font-family:sans-serif;text-align:center;padding:20px;box-sizing:border-box;">'
    '<h1 style="font-size:28px;margin-bottom:12px;">⚠️ Access Denied</h1>'
    '<p style="font-size:17px;color:#e2e8f0;max-width:520px;line-height:1.7;">'
    'Inspecting, debugging, or tampering with this protected page is strictly prohibited.</p>'
    '</div>'
)


def _obf_name() -> str:
    return "_0x" + secrets.token_hex(3)


def build_protection_script() -> str:
    """Runtime inner-page protection with ZERO owner/channel name or watermark."""
    warn_js = json.dumps(NEUTRAL_DENIED_MESSAGE)
    warn_html_js = json.dumps(NEUTRAL_DENIED_HTML)
    v_w = _obf_name()
    v_wh = _obf_name()
    v_ed = _obf_name()
    v_ev = _obf_name()
    v_ua = _obf_name()
    v_cs = _obf_name()

    return f"""
<style>
  html, body {{
    -webkit-user-select: none;
    -moz-user-select: none;
    -ms-user-select: none;
    user-select: none;
    -webkit-touch-callout: none;
  }}
  input, textarea {{
    -webkit-user-select: text !important;
    -moz-user-select: text !important;
    user-select: text !important;
  }}
</style>
<script>
(function(){{
  "use strict";
  var {v_w} = {warn_js};
  var {v_wh} = {warn_html_js};

  try {{
    var {v_cs} = document.currentScript;
    if ({v_cs} && {v_cs}.parentNode) {{ {v_cs}.parentNode.removeChild({v_cs}); }}
  }} catch(e){{}}

  function {v_ed}(el){{
    if (!el || !el.tagName) return false;
    var t = el.tagName.toUpperCase();
    return t === "INPUT" || t === "TEXTAREA" || el.isContentEditable;
  }}

  try {{ if (window.top !== window.self) {{ window.top.location = window.self.location; }} }} catch(e){{}}

  document.addEventListener("contextmenu", function(e){{
    if (!{v_ed}(e.target)) {{ e.preventDefault(); return false; }}
  }});
  document.addEventListener("dragstart", function(e){{
    e.preventDefault(); return false;
  }});
  document.addEventListener("selectstart", function(e){{
    if (!{v_ed}(e.target)) {{ e.preventDefault(); return false; }}
  }});
  ["copy","cut"].forEach(function({v_ev}){{
    document.addEventListener({v_ev}, function(e){{
      if (!{v_ed}(e.target)) {{ e.preventDefault(); return false; }}
    }});
  }});

  document.addEventListener("keydown", function(e){{
    var k = (e.key || "").toUpperCase();
    if (e.keyCode === 123 || k === "F12") {{ e.preventDefault(); alert({v_w}); return false; }}
    if (e.ctrlKey && e.shiftKey && (k === "I" || k === "J" || k === "C" || k === "K")) {{ e.preventDefault(); alert({v_w}); return false; }}
    if (e.ctrlKey && !e.shiftKey && (k === "U" || k === "S" || k === "P")) {{ e.preventDefault(); alert({v_w}); return false; }}
    if (e.ctrlKey && !e.shiftKey && (k === "A" || k === "C") && !{v_ed}(e.target)) {{ e.preventDefault(); return false; }}
    if (e.metaKey && e.altKey && (k === "I" || k === "J" || k === "C" || k === "U")) {{ e.preventDefault(); alert({v_w}); return false; }}
    if (k === "PRINTSCREEN") {{ e.preventDefault(); return false; }}
  }});

  try {{
    var {v_ua} = (navigator.userAgent || "").toLowerCase();
    if (navigator.webdriver === true || {v_ua}.indexOf("headless") !== -1 || {v_ua}.indexOf("phantom") !== -1 || {v_ua}.indexOf("selenium") !== -1 || {v_ua}.indexOf("puppeteer") !== -1 || {v_ua}.indexOf("playwright") !== -1) {{
      document.body.innerHTML = {v_wh};
    }}
  }} catch(e){{}}

  try {{
    if ((document.location.href || "").indexOf("view-source") !== -1) {{
      document.body.innerHTML = {v_wh};
    }}
  }} catch(e){{}}

  setInterval(function(){{
    try {{
      var t0 = performance.now();
      (function(){{}}).constructor("debugger")();
      var t1 = performance.now();
      if (t1 - t0 > 220) {{
        document.body.innerHTML = {v_wh};
      }}
    }} catch(e){{}}
  }}, 1800);
}})();
</script>
"""


def inject_security(html_code: str) -> str:
    html_code = html_code.lstrip("\ufeff")
    lower = html_code.lower()
    script = build_protection_script()
    meta_shield = f'<meta name="{SHIELD_META_TAG}" content="{SHIELD_META_VER}">'
    if "</body>" in lower:
        idx = lower.rfind("</body>")
        out = html_code[:idx] + meta_shield + script + html_code[idx:]
    else:
        out = html_code + meta_shield + script
    return out


def fnv1a_32(data: bytes, seed: int = 0x811C9DC5) -> int:
    h = seed & 0xFFFFFFFF
    for b in data:
        h ^= b
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h


def rolling_crc32(data: bytes) -> int:
    a = 1
    b = 0
    for byte in data:
        a = (a + byte) % 65521
        b = (b + a) % 65521
    return ((b << 16) | a) & 0xFFFFFFFF


def rc4_crypt(data: bytearray, key: bytes, drop: int = 512) -> bytearray:
    S = list(range(256))
    j = 0
    klen = len(key)
    for i in range(256):
        j = (j + S[i] + key[i % klen]) & 0xFF
        S[i], S[j] = S[j], S[i]
    i = 0
    j = 0
    for _ in range(drop):
        i = (i + 1) & 0xFF
        j = (j + S[i]) & 0xFF
        S[i], S[j] = S[j], S[i]
    out = bytearray(len(data))
    for idx in range(len(data)):
        i = (i + 1) & 0xFF
        j = (j + S[i]) & 0xFF
        S[i], S[j] = S[j], S[i]
        out[idx] = data[idx] ^ S[(S[i] + S[j]) & 0xFF]
    return out


def derive_pwd_key(pwd: str, salt: bytes, out_len: int = 64, rounds: int = 16384) -> bytes:
    pwd_b = pwd.encode("utf-8")
    state = [
        0x6A09E667, 0xBB67AE85, 0x3C6EF372, 0xA54FF53A,
        0x510E527F, 0x9B05688C, 0x1F83D9AB, 0x5BE0CD19,
    ]
    seed_bytes = salt + pwd_b + salt
    for idx, b in enumerate(seed_bytes):
        p = idx & 7
        state[p] = ((state[p] ^ b) * 0x01000193) & 0xFFFFFFFF
        state[(p + 1) & 7] = (state[(p + 1) & 7] + state[p] + idx) & 0xFFFFFFFF
    for r in range(rounds):
        for i in range(8):
            a = state[i]
            b = state[(i + 1) & 7]
            c = state[(i + 3) & 7]
            a = (a ^ ((b << 13) | (b >> 19))) & 0xFFFFFFFF
            a = ((a + c + r + i) * 0x85EBCA6B) & 0xFFFFFFFF
            state[i] = (a ^ (a >> 15)) & 0xFFFFFFFF
    out = bytearray()
    ctr = 0
    while len(out) < out_len:
        for i in range(8):
            v = (state[i] ^ (ctr * 0x9E3779B9)) & 0xFFFFFFFF
            v = ((v ^ (v >> 16)) * 0xC2B2AE35) & 0xFFFFFFFF
            out.extend(v.to_bytes(4, "big"))
        ctr += 1
    return bytes(out[:out_len])


def _encrypt_payload_8layer(raw_bytes: bytes):
    """
    8-Layer Reversible Encryption Pipeline:
      1. Nibble Swap + Dynamic Bit-Rotate (r1)
      2. Dynamic S-Box 1 Permutation
      3. RC4-Drop512 Stream Cipher
      4. Nonlinear Rolling CBC-XOR Feedback
      5. Full Byte-Reversal
      6. Keyed Xorshift128 Stream Cipher
      7. Dynamic S-Box 2 Permutation
      8. Custom Shuffled 64-Char Alphabet + Shuffled Multi-Chunk Split
      + Dual 32-bit Integrity Check (FNV-1a + Adler-65521)
    """
    rng = secrets.SystemRandom()

    s1 = list(range(256))
    rng.shuffle(s1)
    inv_s1 = [0] * 256
    for i, v in enumerate(s1):
        inv_s1[v] = i

    s2 = list(range(256))
    rng.shuffle(s2)
    inv_s2 = [0] * 256
    for i, v in enumerate(s2):
        inv_s2[v] = i

    k1 = secrets.token_bytes(32)
    k2 = secrets.token_bytes(16)
    k3 = bytes([rng.randint(1, 255) for _ in range(16)])
    iv0 = rng.randint(0, 255)
    r1 = rng.randint(1, 7)
    m1 = rng.randrange(1, 256, 2)
    m2 = rng.randint(1, 255)

    exp_fnv = fnv1a_32(raw_bytes)
    exp_adl = rolling_crc32(raw_bytes)

    buf = bytearray(raw_bytes)

    # Layer 1: Nibble Swap + Bit-Rotate Left r1
    for i in range(len(buf)):
        b = buf[i]
        b = ((b << 4) | (b >> 4)) & 0xFF
        buf[i] = ((b << r1) | (b >> (8 - r1))) & 0xFF

    # Layer 2: S-Box 1
    for i in range(len(buf)):
        buf[i] = s1[buf[i]]

    # Layer 3: RC4-Drop512
    buf = rc4_crypt(buf, k1, 512)

    # Layer 4: Nonlinear Rolling CBC-XOR
    prev = iv0
    k2len = len(k2)
    for i in range(len(buf)):
        x = buf[i] ^ k2[i % k2len] ^ ((i * m1 + prev * m2) & 0xFF)
        buf[i] = x
        prev = x

    # Layer 5: Byte Reversal
    buf.reverse()

    # Layer 6: Keyed Xorshift128
    x0 = int.from_bytes(k3[0:4], "big") or 0x12345678
    x1 = int.from_bytes(k3[4:8], "big") or 0x9ABCDEF0
    x2 = int.from_bytes(k3[8:12], "big") or 0x0FEDCBA9
    x3 = int.from_bytes(k3[12:16], "big") or 0x87654321
    for i in range(len(buf)):
        t = x3
        s = x0
        x3 = x2
        x2 = x1
        x1 = s
        t ^= (t << 11) & 0xFFFFFFFF
        t ^= (t >> 8) & 0xFFFFFFFF
        x0 = (t ^ s ^ ((s >> 19) & 0xFFFFFFFF)) & 0xFFFFFFFF
        buf[i] ^= (x0 >> ((i & 3) * 8)) & 0xFF

    # Layer 7: S-Box 2
    for i in range(len(buf)):
        buf[i] = s2[buf[i]]

    # Layer 8: Custom Shuffled 64-Char Alphabet + Shuffled Chunks
    std_b64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    alph_list = list("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
    rng.shuffle(alph_list)
    alph = "".join(alph_list)
    custom_encoded = base64.b64encode(bytes(buf)).decode("ascii").translate(str.maketrans(std_b64 + "=", alph + "."))

    n_chunks = 40 if len(custom_encoded) >= 40 else 1
    chunk_sz = (len(custom_encoded) + n_chunks - 1) // n_chunks
    chunks = [custom_encoded[i:i + chunk_sz] for i in range(0, len(custom_encoded), chunk_sz)]
    perm = list(range(len(chunks)))
    rng.shuffle(perm)
    shuffled_chunks = [chunks[idx] for idx in perm]

    meta_blob = (
        bytes(inv_s1)
        + bytes(inv_s2)
        + k1
        + k2
        + k3
        + bytes([iv0, r1, m1, m2])
        + exp_fnv.to_bytes(4, "big")
        + exp_adl.to_bytes(4, "big")
        + alph.encode("ascii")
    )  # 652 bytes

    return bytearray(meta_blob), perm, shuffled_chunks


def _build_string_vault():
    """Encrypts all browser API strings into a scrambled byte table (zero plaintext strings in JS)."""
    api_strings = [
        "document",                   # 0
        "write",                      # 1
        "open",                       # 2
        "close",                      # 3
        "toString",                   # 4
        "native code",                # 5
        "Function",                   # 6
        "TextDecoder",                # 7
        "utf-8",                      # 8
        "navigator",                  # 9
        "webdriver",                  # 10
        "getOwnPropertyDescriptor",   # 11
        "prototype",                  # 12
        "currentScript",              # 13
        "parentNode",                 # 14
        "removeChild",                # 15
        "body",                       # 16
        "innerHTML",                  # 17
        "call",                       # 18
        "indexOf",                    # 19
        "function",                   # 20
        "D",                          # 21
        "M",                          # 22
        "N",                          # 23
        "debugger",                   # 24
        "constructor",                # 25
    ]
    rng = secrets.SystemRandom()
    vault = bytearray()
    for s in api_strings:
        raw = s.encode("ascii")
        sk = rng.randint(1, 255)
        vault.append(len(raw))
        vault.append(sk)
        for j, b in enumerate(raw):
            vault.append(b ^ sk ^ ((j * 13) & 255))
    return list(vault)


def _compile_hardcore_decoder(meta_plain: bytearray, mask_bytes: bytes):
    """
    Generates a per-file randomized, control-flow-flattened, self-checksumming JS decoder +
    randomized-opcode Bytecode VM, computes its exact self-hash, and VM-encrypts meta_plain!
    """
    rng = secrets.SystemRandom()
    vault_list = _build_string_vault()

    # Randomize 7 VM opcodes per file
    op_vals = rng.sample(range(1, 255), 7)
    OP_HALT, OP_XOR_K, OP_ADD_SUB, OP_BIT_ROT, OP_SWAP_PAIRS, OP_ARR_ROT, OP_MIX_H = op_vals

    # Randomize 9 switch-case state IDs (7 real + 2 decoy)
    states = rng.sample(range(1000, 99999), 10)
    S_CHK, S_BC, S_VM, S_DEC1, S_DEC2, S_DEC3, S_OUT, S_END, S_D1, S_D2 = states

    fn_name = _obf_name()
    p_meta = _obf_name()
    p_mask = _obf_name()
    p_perm = _obf_name()
    p_chunks = _obf_name()
    p_bc = _obf_name()
    p_vb = _obf_name()

    v_gs = _obf_name()
    v_ch = _obf_name()
    v_ss = _obf_name()
    v_st = _obf_name()
    v_win = _obf_name()
    v_doc = _obf_name()
    v_dw = _obf_name()
    v_dop = _obf_name()
    v_dcl = _obf_name()
    v_tstr = _obf_name()
    v_ck = _obf_name()
    v_ik = _obf_name()
    v_nt = _obf_name()
    v_ft = _obf_name()
    v_nav = _obf_name()
    v_bc = _obf_name()
    v_m = _obf_name()
    v_pc = _obf_name()
    v_op = _obf_name()
    v_s1 = _obf_name()
    v_s2 = _obf_name()
    v_k1 = _obf_name()
    v_k2 = _obf_name()
    v_k3 = _obf_name()
    v_iv0 = _obf_name()
    v_r1 = _obf_name()
    v_m1 = _obf_name()
    v_m2 = _obf_name()
    v_crc1 = _obf_name()
    v_crc2 = _obf_name()
    v_alph = _obf_name()
    v_buf = _obf_name()
    v_out = _obf_name()
    v_i = _obf_name()
    v_j = _obf_name()
    v_l = _obf_name()
    v_r = _obf_name()
    v_t = _obf_name()
    v_cs = _obf_name()
    v_S = _obf_name()

    case_blocks = [
        f"""case {S_CHK}:{{
  if(!{v_doc}||!{v_nav}||{v_nav}[{v_gs}(10)]===true)throw new Error({v_gs}(23));
  if(typeof Object[{v_gs}(11)]==={v_ft}){{
    if(Object[{v_gs}(11)]({v_doc},{v_gs}(1))!=null)throw new Error({v_gs}(23));
  }}
  if(typeof {v_dw}!=={v_ft}||typeof {v_dop}!=={v_ft}||typeof {v_dcl}!=={v_ft}||typeof {v_tstr}!=={v_ft})throw new Error({v_gs}(23));
  if({v_tstr}[{v_ck}]({v_tstr})[{v_ik}]({v_nt})===-1)throw new Error({v_gs}(23));
  if({v_tstr}[{v_ck}]({v_dw})[{v_ik}]({v_nt})===-1)throw new Error({v_gs}(23));
  if({v_tstr}[{v_ck}]({v_dop})[{v_ik}]({v_nt})===-1)throw new Error({v_gs}(23));
  if({v_tstr}[{v_ck}]({v_dcl})[{v_ik}]({v_nt})===-1)throw new Error({v_gs}(23));
  var _td0=Date.now();
  (function(){{}})[{v_gs}(25)]({v_gs}(24))();
  if(Date.now()-_td0>250)throw new Error({v_gs}(23));
  {v_st}={S_BC};
  break;
}}""",
        f"""case {S_BC}:{{
  {v_bc}=new Uint8Array({p_bc}.length);
  for({v_i}=0;{v_i}<{p_bc}.length;{v_i}++){{
    {v_bc}[{v_i}]={p_bc}[{v_i}]^{p_mask}[{v_i}%{p_mask}.length]^(({v_ch}>>>(({v_i}&3)*8))&255)^((Math.imul({v_i},29)+11)&255);
  }}
  {v_m}=new Uint8Array({p_meta});
  {v_st}={S_VM};
  break;
}}""",
        f"""case {S_VM}:{{
  {v_pc}=0;
  while({v_pc}<{v_bc}.length){{
    {v_op}={v_bc}[{v_pc}++];
    if({v_op}==={OP_HALT})break;
    else if({v_op}==={OP_XOR_K}){{
      var _a1={v_bc}[{v_pc}++],_a2={v_bc}[{v_pc}++];
      for({v_i}=0;{v_i}<{v_m}.length;{v_i}++){v_m}[{v_i}]^={p_mask}[{v_i}%{p_mask}.length]^((_a1+Math.imul({v_i},_a2))&255);
    }}else if({v_op}==={OP_ADD_SUB}){{
      var _b1={v_bc}[{v_pc}++],_b2={v_bc}[{v_pc}++];
      for({v_i}=0;{v_i}<{v_m}.length;{v_i}++){v_m}[{v_i}]=({v_m}[{v_i}]-(_b1^(Math.imul({v_i},_b2)&255)))&255;
    }}else if({v_op}==={OP_BIT_ROT}){{
      var _rb={v_bc}[{v_pc}++];
      for({v_i}=0;{v_i}<{v_m}.length;{v_i}++){{var _bv={v_m}[{v_i}];{v_m}[{v_i}]=((_bv>>>_rb)|(_bv<<(8-_rb)))&255;}}
    }}else if({v_op}==={OP_SWAP_PAIRS}){{
      for({v_i}=0;{v_i}<{v_m}.length-1;{v_i}+=2){{var _sw={v_m}[{v_i}];{v_m}[{v_i}]={v_m}[{v_i}+1];{v_m}[{v_i}+1]=_sw;}}
    }}else if({v_op}==={OP_ARR_ROT}){{
      var _sh=(({v_bc}[{v_pc}++]<<8)|{v_bc}[{v_pc}++])%{v_m}.length;
      var _tmp=new Uint8Array({v_m}.length);
      for({v_i}=0;{v_i}<{v_m}.length;{v_i}++)_tmp[({v_i}+_sh)%{v_m}.length]={v_m}[{v_i}];
      {v_m}.set(_tmp);
    }}else if({v_op}==={OP_MIX_H}){{
      var _hh={v_ch}>>>0;
      for({v_i}=0;{v_i}<{v_m}.length;{v_i}++){{
        var _pl={v_m}[{v_i}]^((_hh>>>(({v_i}&3)*8))&255);
        {v_m}[{v_i}]=_pl;
        _hh=Math.imul(_hh^_pl,0x85ebca6b)>>>0;
      }}
    }}else{{
      throw new Error({v_gs}(21));
    }}
  }}
  {v_st}={S_DEC1};
  break;
}}""",
        f"""case {S_DEC1}:{{
  {v_s1}={v_m}.subarray(0,256);
  {v_s2}={v_m}.subarray(256,512);
  {v_k1}={v_m}.subarray(512,544);
  {v_k2}={v_m}.subarray(544,560);
  {v_k3}={v_m}.subarray(560,576);
  {v_iv0}={v_m}[576];
  {v_r1}={v_m}[577];
  {v_m1}={v_m}[578];
  {v_m2}={v_m}[579];
  {v_crc1}=(({v_m}[580]<<24)|({v_m}[581]<<16)|({v_m}[582]<<8)|{v_m}[583])>>>0;
  {v_crc2}=(({v_m}[584]<<24)|({v_m}[585]<<16)|({v_m}[586]<<8)|{v_m}[587])>>>0;
  {v_alph}="";
  for({v_i}=588;{v_i}<652;{v_i}++){v_alph}+=String.fromCharCode({v_m}[{v_i}]);
  var _ord=new Array({p_chunks}.length);
  for({v_i}=0;{v_i}<{p_chunks}.length;{v_i}++)_ord[{p_perm}[{v_i}]]={p_chunks}[{v_i}];
  var _enc=_ord.join("");
  var _lut=new Int16Array(256);
  for({v_i}=0;{v_i}<256;{v_i}++)_lut[{v_i}]=-1;
  for({v_i}=0;{v_i}<64;{v_i}++)_lut[{v_alph}.charCodeAt({v_i})]={v_i};
  var _cl=_enc.length;
  while(_cl>0&&_enc.charCodeAt(_cl-1)===46)_cl--;
  {v_buf}=new Uint8Array((_cl*3)>>>2);
  {v_j}=0;
  for({v_i}=0;{v_i}<_cl;{v_i}+=4){{
    var _c0=_lut[_enc.charCodeAt({v_i})],_c1=_lut[_enc.charCodeAt({v_i}+1)];
    var _c2=({v_i}+2<_cl)?_lut[_enc.charCodeAt({v_i}+2)]:0;
    var _c3=({v_i}+3<_cl)?_lut[_enc.charCodeAt({v_i}+3)]:0;
    if(_c0<0||_c1<0||_c2<0||_c3<0)throw new Error({v_gs}(21));
    {v_buf}[{v_j}++]=(_c0<<2)|(_c1>>4);
    if({v_i}+2<_cl){v_buf}[{v_j}++]=((_c1&15)<<4)|(_c2>>2);
    if({v_i}+3<_cl){v_buf}[{v_j}++]=((_c2&3)<<6)|_c3;
  }}
  {v_st}={S_DEC2};
  break;
}}""",
        f"""case {S_DEC2}:{{
  for({v_i}=0;{v_i}<{v_buf}.length;{v_i}++){v_buf}[{v_i}]={v_s2}[{v_buf}[{v_i}]];
  var _x0=(({v_k3}[0]<<24)|({v_k3}[1]<<16)|({v_k3}[2]<<8)|{v_k3}[3])>>>0;
  var _x1=(({v_k3}[4]<<24)|({v_k3}[5]<<16)|({v_k3}[6]<<8)|{v_k3}[7])>>>0;
  var _x2=(({v_k3}[8]<<24)|({v_k3}[9]<<16)|({v_k3}[10]<<8)|{v_k3}[11])>>>0;
  var _x3=(({v_k3}[12]<<24)|({v_k3}[13]<<16)|({v_k3}[14]<<8)|{v_k3}[15])>>>0;
  if(!_x0)_x0=0x12345678;if(!_x1)_x1=0x9abcdef0;if(!_x2)_x2=0x0fedcba9;if(!_x3)_x3=0x87654321;
  for({v_i}=0;{v_i}<{v_buf}.length;{v_i}++){{
    var _xt=_x3,_xs=_x0;_x3=_x2;_x2=_x1;_x1=_xs;
    _xt=(_xt^(_xt<<11))>>>0;_xt=(_xt^(_xt>>>8))>>>0;
    _x0=(_xt^_xs^(_xs>>>19))>>>0;
    {v_buf}[{v_i}]^=(_x0>>>(({v_i}&3)*8))&255;
  }}
  for({v_l}=0,{v_r}={v_buf}.length-1;{v_l}<{v_r};{v_l}++,{v_r}--){{
    {v_t}={v_buf}[{v_l}];{v_buf}[{v_l}]={v_buf}[{v_r}];{v_buf}[{v_r}]={v_t};
  }}
  var _prv={v_iv0};
  for({v_i}=0;{v_i}<{v_buf}.length;{v_i}++){{
    var _cur={v_buf}[{v_i}];
    {v_buf}[{v_i}]=_cur^{v_k2}[{v_i}%16]^((Math.imul({v_i},{v_m1})+Math.imul(_prv,{v_m2}))&255);
    _prv=_cur;
  }}
  {v_st}={S_DEC3};
  break;
}}""",
        f"""case {S_DEC3}:{{
  {v_S}=new Uint8Array(256);
  for({v_i}=0;{v_i}<256;{v_i}++){v_S}[{v_i}]={v_i};
  {v_j}=0;
  for({v_i}=0;{v_i}<256;{v_i}++){{
    {v_j}=({v_j}+{v_S}[{v_i}]+{v_k1}[{v_i}%32])&255;
    {v_t}={v_S}[{v_i}];{v_S}[{v_i}]={v_S}[{v_j}];{v_S}[{v_j}]={v_t};
  }}
  {v_i}=0;{v_j}=0;
  for({v_l}=0;{v_l}<512;{v_l}++){{
    {v_i}=({v_i}+1)&255;{v_j}=({v_j}+{v_S}[{v_i}])&255;
    {v_t}={v_S}[{v_i}];{v_S}[{v_i}]={v_S}[{v_j}];{v_S}[{v_j}]={v_t};
  }}
  for({v_l}=0;{v_l}<{v_buf}.length;{v_l}++){{
    {v_i}=({v_i}+1)&255;{v_j}=({v_j}+{v_S}[{v_i}])&255;
    {v_t}={v_S}[{v_i}];{v_S}[{v_i}]={v_S}[{v_j}];{v_S}[{v_j}]={v_t};
    {v_buf}[{v_l}]^={v_S}[({v_S}[{v_i}]+{v_S}[{v_j}])&255];
  }}
  for({v_i}=0;{v_i}<{v_buf}.length;{v_i}++){v_buf}[{v_i}]={v_s1}[{v_buf}[{v_i}]];
  for({v_i}=0;{v_i}<{v_buf}.length;{v_i}++){{
    var _bb={v_buf}[{v_i}];
    _bb=((_bb>>>{v_r1})|(_bb<<(8-{v_r1})))&255;
    {v_buf}[{v_i}]=((_bb>>>4)|(_bb<<4))&255;
  }}
  var _h1=0x811c9dc5,_a=1,_b=0;
  for({v_i}=0;{v_i}<{v_buf}.length;{v_i}++){{
    _h1^={v_buf}[{v_i}];_h1=Math.imul(_h1,0x01000193)>>>0;
    _a=(_a+{v_buf}[{v_i}])%65521;_b=(_b+_a)%65521;
  }}
  var _h2=((_b<<16)|_a)>>>0;
  if((_h1>>>0)!=={v_crc1}||(_h2>>>0)!=={v_crc2})throw new Error({v_gs}(22));
  {v_st}={S_OUT};
  break;
}}""",
        f"""case {S_OUT}:{{
  if(typeof {v_win}[{v_gs}(7)]!=="undefined"){{
    {v_out}=new ({v_win}[{v_gs}(7)])({v_gs}(8)).decode({v_buf});
  }}else{{
    var _bs=[];
    for({v_i}=0;{v_i}<{v_buf}.length;{v_i}++)_bs.push(String.fromCharCode({v_buf}[{v_i}]));
    {v_out}=decodeURIComponent(escape(_bs.join("")));
  }}
  var {v_cs}={v_doc}[{v_gs}(13)];
  if({v_cs}&&{v_cs}[{v_gs}(14)]){v_cs}[{v_gs}(14)][{v_gs}(15)]({v_cs});
  {v_dop}[{v_ck}]({v_doc});
  {v_dw}[{v_ck}]({v_doc},{v_out});
  {v_dcl}[{v_ck}]({v_doc});
  {v_st}={S_END};
  break;
}}""",
        f"""case {S_D1}:{{
  {v_ch}^=0x5a5a5a5a;
  {v_st}={S_D2};
  break;
}}""",
        f"""case {S_D2}:{{
  {v_st}={S_END};
  break;
}}""",
    ]
    rng.shuffle(case_blocks)
    cases_joined = "\n".join(case_blocks)

    decoder_fn_src = f"""function {fn_name}({p_meta},{p_mask},{p_perm},{p_chunks},{p_bc},{p_vb}){{
  function {v_gs}(_idx){{
    var _p=0,_c=0;
    for(;_c<_idx;_c++)_p+=2+{p_vb}[_p];
    var _ln={p_vb}[_p],_sk={p_vb}[_p+1],_o="",_j=0;
    for(;_j<_ln;_j++)_o+=String.fromCharCode({p_vb}[_p+2+_j]^_sk^((_j*13)&255));
    return _o;
  }}
  var {v_ch}=0x811c9dc5;
  var {v_ss}={fn_name}.toString().replace(/\\s+/g,"");
  for(var {v_i}=0;{v_i}<{v_ss}.length;{v_i}++){{
    {v_ch}^=({v_ss}.charCodeAt({v_i})&255);
    {v_ch}=Math.imul({v_ch},0x01000193)>>>0;
  }}
  for({v_i}=0;{v_i}<{p_vb}.length;{v_i}++){{
    {v_ch}^={p_vb}[{v_i}];
    {v_ch}=Math.imul({v_ch},0x01000193)>>>0;
  }}
  var {v_win}=window,{v_doc}={v_win}[{v_gs}(0)],{v_nav}={v_win}[{v_gs}(9)];
  var {v_tstr}={v_win}[{v_gs}(6)][{v_gs}(12)][{v_gs}(4)];
  var {v_nt}={v_gs}(5),{v_ck}={v_gs}(18),{v_ik}={v_gs}(19),{v_ft}={v_gs}(20);
  var {v_dw}={v_doc}?{v_doc}[{v_gs}(1)]:null,{v_dop}={v_doc}?{v_doc}[{v_gs}(2)]:null,{v_dcl}={v_doc}?{v_doc}[{v_gs}(3)]:null;
  var {v_bc},{v_m},{v_pc},{v_op},{v_s1},{v_s2},{v_k1},{v_k2},{v_k3},{v_iv0},{v_r1},{v_m1},{v_m2},{v_crc1},{v_crc2},{v_alph},{v_buf},{v_out},{v_j},{v_l},{v_r},{v_t},{v_S};
  var {v_st}={S_CHK};
  while({v_st}!=={S_END}){{
    switch({v_st}){{
      {cases_joined}
    }}
  }}
}}"""

    clean_src = re.sub(r"\s+", "", decoder_fn_src).encode("ascii")
    code_hash = fnv1a_32(clean_src)
    code_hash = fnv1a_32(bytes(vault_list), seed=code_hash)

    # Apply random sequence of 7 VM transforms forward to meta_plain, emit reverse bytecode
    steps = [
        ("MIX_H", ()),
        ("XOR_K", (rng.randint(0, 255), rng.randint(1, 255))),
        ("ADD_SUB", (rng.randint(0, 255), rng.randint(1, 255))),
        ("BIT_ROT", (rng.randint(1, 7),)),
        ("ARR_ROT", (rng.randint(1, len(meta_plain) - 1),)),
        ("SWAP_PAIRS", ()),
        ("XOR_K", (rng.randint(0, 255), rng.randint(1, 255))),
    ]
    rng.shuffle(steps)

    m = bytearray(meta_plain)
    rev_instructions = []
    for kind, args in steps:
        if kind == "XOR_K":
            a1, a2 = args
            for i in range(len(m)):
                m[i] ^= mask_bytes[i % len(mask_bytes)] ^ ((a1 + i * a2) & 0xFF)
            rev_instructions.append([OP_XOR_K, a1, a2])
        elif kind == "ADD_SUB":
            a1, a2 = args
            for i in range(len(m)):
                m[i] = (m[i] + (a1 ^ ((i * a2) & 0xFF))) & 0xFF
            rev_instructions.append([OP_ADD_SUB, a1, a2])
        elif kind == "BIT_ROT":
            (r,) = args
            for i in range(len(m)):
                b = m[i]
                m[i] = ((b << r) | (b >> (8 - r))) & 0xFF
            rev_instructions.append([OP_BIT_ROT, r])
        elif kind == "SWAP_PAIRS":
            for i in range(0, len(m) - 1, 2):
                m[i], m[i + 1] = m[i + 1], m[i]
            rev_instructions.append([OP_SWAP_PAIRS])
        elif kind == "ARR_ROT":
            (sh,) = args
            m[:] = m[sh:] + m[:sh]
            rev_instructions.append([OP_ARR_ROT, (sh >> 8) & 0xFF, sh & 0xFF])
        elif kind == "MIX_H":
            hh = code_hash
            for i in range(len(m)):
                pl = m[i]
                m[i] = pl ^ ((hh >> ((i & 3) * 8)) & 0xFF)
                hh = ((hh ^ pl) * 0x85EBCA6B) & 0xFFFFFFFF
            rev_instructions.append([OP_MIX_H])

    bc = bytearray()
    for instr in reversed(rev_instructions):
        bc.extend(instr)
    bc.append(OP_HALT)

    enc_bc = [
        bc[i] ^ mask_bytes[i % len(mask_bytes)] ^ ((code_hash >> ((i & 3) * 8)) & 0xFF) ^ ((i * 29 + 11) & 0xFF)
        for i in range(len(bc))
    ]

    return fn_name, decoder_fn_src, list(m), enc_bc, vault_list


def protect_normal(html_code: str) -> str:
    inner_html = inject_security(html_code)
    raw_bytes = inner_html.encode("utf-8", errors="replace")

    meta_plain, perm, shuffled_chunks = _encrypt_payload_8layer(raw_bytes)
    mask_bytes = secrets.token_bytes(64)
    fn_name, decoder_src, masked_meta, enc_bc, vault_list = _compile_hardcore_decoder(meta_plain, mask_bytes)

    v_meta = _obf_name()
    v_mask = _obf_name()
    v_perm = _obf_name()
    v_chunks = _obf_name()
    v_bc = _obf_name()
    v_vb = _obf_name()
    v_wrap = _obf_name()

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="robots" content="noindex, nofollow, noarchive">
<meta name="referrer" content="no-referrer">
<meta name="{SHIELD_META_TAG}" content="{SHIELD_META_VER}">
<title>Protected Page</title>
<script>
try{{if(window.top!==window.self){{window.top.location=window.self.location;}}}}catch(e){{}}
</script>
</head>
<body oncontextmenu="return false;" style="margin:0;background:#05070d;">
<script>
(function {v_wrap}(){{
  "use strict";
  {decoder_src}
  var {v_meta}={json.dumps(masked_meta)};
  var {v_mask}={json.dumps(list(mask_bytes))};
  var {v_perm}={json.dumps(perm)};
  var {v_chunks}={json.dumps(shuffled_chunks)};
  var {v_bc}={json.dumps(enc_bc)};
  var {v_vb}={json.dumps(vault_list)};
  try{{
    {fn_name}({v_meta},{v_mask},{v_perm},{v_chunks},{v_bc},{v_vb});
  }}catch(e){{
    document.body.innerHTML={json.dumps(NEUTRAL_DENIED_HTML)};
  }}
}})();
</script>
<noscript>
<div style="padding:40px;text-align:center;font-family:sans-serif;background:#050505;color:#f87171;min-height:100vh;">
<h1>⚠️ JavaScript Required</h1>
<p>Please enable JavaScript in your browser to view this protected page.</p>
</div>
</noscript>
</body>
</html>"""


def protect_with_password(html_code: str, password: str) -> str:
    if not password or len(password) < 4:
        raise ValueError("পাসওয়ার্ড কমপক্ষে ৪ অক্ষরের হতে হবে।")

    inner_html = inject_security(html_code)
    raw_bytes = inner_html.encode("utf-8", errors="replace")

    salt = secrets.token_bytes(16)
    rounds = 16384
    derived_mask = derive_pwd_key(password, salt, out_len=64, rounds=rounds)

    meta_plain, perm, shuffled_chunks = _encrypt_payload_8layer(raw_bytes)
    fn_name, decoder_src, masked_meta, enc_bc, vault_list = _compile_hardcore_decoder(meta_plain, derived_mask)

    v_meta = _obf_name()
    v_perm = _obf_name()
    v_chunks = _obf_name()
    v_salt = _obf_name()
    v_bc = _obf_name()
    v_vb = _obf_name()
    v_mask = _obf_name()

    return f'''<!DOCTYPE html>
<html lang="bn">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="robots" content="noindex, nofollow, noarchive">
<meta name="{SHIELD_META_TAG}" content="{SHIELD_META_VER}">
<title>🔐 Protected Page</title>
<style>
*{{box-sizing:border-box}} body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#07111f;color:#f8fafc;font-family:Arial,sans-serif;padding:20px}}
.card{{width:min(390px,100%);padding:30px;border:1px solid #2563eb;border-radius:18px;background:#111e31;box-shadow:0 18px 55px #0008;text-align:center}}
input,button{{width:100%;padding:13px;border-radius:9px;font-size:16px}} input{{margin:15px 0;background:#07111f;border:1px solid #475569;color:white}} button{{border:0;background:#16a34a;color:white;font-weight:bold;cursor:pointer}} #err{{color:#fca5a5;min-height:22px;margin-top:12px}}
</style></head><body>
<div class="card"><h2>🔐 Protected Page</h2><p>প্রবেশ করতে পাসওয়ার্ড দিন</p>
<input type="password" id="pwd" autocomplete="current-password" placeholder="Password লিখুন...">
<button id="unlockBtn" type="button">Unlock</button><div id="err" role="status"></div></div>
<script>
(function(){{
  "use strict";
  {decoder_src}
  var {v_salt}={json.dumps(list(salt))};
  var {v_meta}={json.dumps(masked_meta)};
  var {v_perm}={json.dumps(perm)};
  var {v_chunks}={json.dumps(shuffled_chunks)};
  var {v_bc}={json.dumps(enc_bc)};
  var {v_vb}={json.dumps(vault_list)};
  var __RNDS__={rounds};
  var attempts=0;
  var MAX_ATTEMPTS=5;

  function toUtf8Bytes(str){{
    if(typeof TextEncoder!=="undefined")return new TextEncoder().encode(str);
    var utf8=unescape(encodeURIComponent(str));
    var arr=new Uint8Array(utf8.length);
    for(var i=0;i<utf8.length;i++)arr[i]=utf8.charCodeAt(i);
    return arr;
  }}

  function deriveKey(pwd,salt){{
    var pwdB=toUtf8Bytes(pwd);
    var st=new Uint32Array([
      0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,
      0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19
    ]);
    var seed=new Uint8Array(salt.length*2+pwdB.length);
    seed.set(salt,0);
    seed.set(pwdB,salt.length);
    seed.set(salt,salt.length+pwdB.length);
    for(var idx=0;idx<seed.length;idx++){{
      var p=idx&7;
      st[p]=Math.imul(st[p]^seed[idx],0x01000193)>>>0;
      st[(p+1)&7]=(st[(p+1)&7]+st[p]+idx)>>>0;
    }}
    for(var r=0;r<__RNDS__;r++){{
      for(var i=0;i<8;i++){{
        var a=st[i];
        var b=st[(i+1)&7];
        var c=st[(i+3)&7];
        a=(a^(((b<<13)|(b>>>19))>>>0))>>>0;
        a=Math.imul((a+c+r+i)>>>0,0x85ebca6b)>>>0;
        st[i]=(a^(a>>>15))>>>0;
      }}
    }}
    var out=new Uint8Array(64);
    var pos=0,ctr=0;
    while(pos<64){{
      for(var i=0;i<8&&pos<64;i++){{
        var v=(st[i]^(Math.imul(ctr,0x9e3779b9)>>>0))>>>0;
        v=Math.imul((v^(v>>>16))>>>0,0xc2b2ae35)>>>0;
        if(pos<64)out[pos++]=(v>>>24)&255;
        if(pos<64)out[pos++]=(v>>>16)&255;
        if(pos<64)out[pos++]=(v>>>8)&255;
        if(pos<64)out[pos++]=v&255;
      }}
      ctr++;
    }}
    return out;
  }}

  function unlock(){{
    var btn=document.getElementById("unlockBtn");
    var err=document.getElementById("err");
    var pwd=document.getElementById("pwd").value;
    if(!pwd){{err.textContent="পাসওয়ার্ড লিখুন।";return;}}
    if(attempts>=MAX_ATTEMPTS){{
      err.textContent="❌ অনেক বার ভুল হয়েছে! পেজ লক করা হলো।";
      setTimeout(function(){{document.body.innerHTML={json.dumps(NEUTRAL_DENIED_HTML)};}},1200);
      return;
    }}
    btn.disabled=true;btn.textContent="Checking...";err.textContent="";
    setTimeout(function(){{
      try{{
        var {v_mask}=deriveKey(pwd,{v_salt});
        {fn_name}({v_meta},{v_mask},{v_perm},{v_chunks},{v_bc},{v_vb});
      }}catch(e){{
        attempts++;
        err.textContent="❌ ভুল পাসওয়ার্ড ("+attempts+"/"+MAX_ATTEMPTS+")";
        btn.disabled=false;
        btn.textContent="Unlock";
      }}
    }},30);
  }}

  document.getElementById("unlockBtn").addEventListener("click",unlock);
  document.getElementById("pwd").addEventListener("keydown",function(e){{if(e.key==="Enter")unlock();}});
}})();
</script></body></html>'''


# ==============================================================================
#  🔓 EXTERNAL HTML DEOBFUSCATOR / DECODER (BLOCKS BOT-PROTECTED FILES)
# ==============================================================================

def is_shanto_protected_file(content: str) -> bool:
    for sig in LOCK_SIGNATURES:
        if sig in content:
            return True
    if "0x811c9dc5" in content and ("65521" in content or ("565" in content and "629" in content)):
        return True
    if "0x85ebca6b" in content and "subarray(560,576)" in content:
        return True
    if "var __PKG__" in content and "var __DATA__" in content:
        return True
    return False


def _unpack_dean_edwards(code: str):
    """Unpacks common Dean Edwards eval(function(p,a,c,k,e,d){...}(...)) payloads."""
    pattern = re.compile(
        r"eval\s*\(\s*function\s*\(\s*p\s*,\s*a\s*,\s*c\s*,\s*k\s*,\s*e\s*,\s*[dr]\s*\).*?"
        r"return\s+p\s*\}\s*\(\s*(['\"])(.*?)\1\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(['\"])(.*?)\5\.split\(['\"]\|['\"]\)",
        re.DOTALL,
    )
    m = pattern.search(code)
    if not m:
        return None
    payload = m.group(2).replace("\\'", "'").replace('\\"', '"').replace("\\\\", "\\")
    radix = int(m.group(3))
    words = m.group(6).split("|")

    def base_n(num: int, base: int) -> str:
        chars = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
        if num == 0:
            return "0"
        res = []
        while num > 0:
            res.append(chars[num % base])
            num //= base
        return "".join(reversed(res))

    lookup = {}
    for idx, word in enumerate(words):
        if word:
            lookup[base_n(idx, radix)] = word

    def repl(match):
        tok = match.group(0)
        return lookup.get(tok, tok)

    unpacked = re.sub(r"\b[0-9a-zA-Z]+\b", repl, payload)
    return unpacked


def _unescape_js_percent(s: str) -> str:
    s = re.sub(r"%u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), s)
    return urllib.parse.unquote(s)


def deobfuscate_external_html(content: str):
    """
    Decodes normal/external obfuscated HTML files (unescape, decodeURIComponent,
    atob/Base64, data:text/html;base64, String.fromCharCode, Dean Edwards packer,
    \\xHH / \\uHHHH, HTML entities).
    """
    cur_text = content
    methods = []

    for _ in range(6):
        prev = cur_text

        unpacked = _unpack_dean_edwards(cur_text)
        if unpacked and unpacked != cur_text:
            cur_text = unpacked
            methods.append("JS Packer (p,a,c,k,e,d)")
            continue

        m_data = re.search(r"data:text/html(?:;charset=[^;,]+)?;base64,([A-Za-z0-9+/=\s]{16,})", cur_text, re.I)
        if m_data:
            try:
                b64 = re.sub(r"\s+", "", m_data.group(1))
                dec = base64.b64decode(b64).decode("utf-8", errors="ignore")
                if "<" in dec and ">" in dec:
                    cur_text = dec
                    methods.append("Data-URI Base64")
                    continue
            except Exception:
                pass

        m_esc = re.search(
            r"(?:unescape|decodeURIComponent|decodeURI)\s*\(\s*(['\"])((?:%[0-9a-fA-F]{2}|%u[0-9a-fA-F]{4}|[^'\"]){12,})\1\s*\)",
            cur_text,
            re.DOTALL,
        )
        if m_esc and "%" in m_esc.group(2):
            try:
                dec = _unescape_js_percent(m_esc.group(2))
                if dec and dec != m_esc.group(2):
                    if len(m_esc.group(2)) > len(cur_text) * 0.4 or "document.write" in cur_text[:300].lower():
                        cur_text = dec
                    else:
                        cur_text = cur_text.replace(m_esc.group(0), json.dumps(dec))
                    methods.append("URL/Percent Unescape")
                    continue
            except Exception:
                pass

        m_atob = re.search(r"atob\s*\(\s*(['\"])([A-Za-z0-9+/=\s]{16,})\1\s*\)", cur_text)
        if m_atob:
            try:
                b64 = re.sub(r"\s+", "", m_atob.group(2))
                dec = base64.b64decode(b64).decode("utf-8", errors="ignore")
                if dec:
                    if len(m_atob.group(2)) > len(cur_text) * 0.35 or "document.write" in cur_text.lower():
                        cur_text = dec
                    else:
                        cur_text = cur_text.replace(m_atob.group(0), json.dumps(dec))
                    methods.append("Base64 (atob)")
                    continue
            except Exception:
                pass

        m_fc = re.search(r"String\.fromCharCode\s*\(\s*([0-9,\s]{15,})\s*\)", cur_text)
        if m_fc:
            try:
                nums = [int(n.strip()) for n in m_fc.group(1).split(",") if n.strip().isdigit()]
                if len(nums) >= 5 and all(0 <= n <= 0x10FFFF for n in nums):
                    dec = "".join(chr(n) for n in nums)
                    if len(m_fc.group(0)) > len(cur_text) * 0.35:
                        cur_text = dec
                    else:
                        cur_text = cur_text.replace(m_fc.group(0), dec)
                    methods.append("String.fromCharCode")
                    continue
            except Exception:
                pass

        m_hex = re.search(r"document\.write\s*\(\s*(['\"])((?:\\x[0-9a-fA-F]{2}|\\u[0-9a-fA-F]{4}|[^'\"\\]|\\.)+)\1\s*\)", cur_text, re.DOTALL)
        if m_hex and ("\\x" in m_hex.group(2) or "\\u" in m_hex.group(2)):
            try:
                raw_s = m_hex.group(2)
                dec = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), raw_s)
                dec = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), dec)
                dec = dec.replace("\\n", "\n").replace("\\r", "\r").replace("\\t", "\t").replace('\\"', '"').replace("\\'", "'")
                if dec != raw_s:
                    cur_text = dec
                    methods.append("Hex/Unicode Escape")
                    continue
            except Exception:
                pass

        stripped = re.sub(r"\s+", "", cur_text)
        if len(stripped) >= 24 and len(stripped) % 4 == 0 and re.fullmatch(r"[A-Za-z0-9+/=]+", stripped):
            try:
                dec = base64.b64decode(stripped).decode("utf-8", errors="ignore")
                if "<" in dec and ">" in dec:
                    cur_text = dec
                    methods.append("Raw Base64")
                    continue
            except Exception:
                pass

        if ("&lt;html" in cur_text.lower() or "&#60;" in cur_text or "&#x3c;" in cur_text.lower()) and "<html" not in cur_text.lower():
            dec = html.unescape(cur_text)
            if dec != cur_text:
                cur_text = dec
                methods.append("HTML Entity Unescape")
                continue

        if cur_text == prev:
            break

    return cur_text, methods


def protected_caption(out_filename: str, is_password_locked: bool = False) -> str:
    mode_txt = "🔐 Password Lock (16K KDF) + VM + 8-Layer Cipher" if is_password_locked else "🛡️ Randomized VM + 8-Layer Anti-Tamper Shield"
    return (
        f"🛡️✅ <b>প্রোটেকশন সফলভাবে সম্পন্ন হয়েছে!</b> ✅🛡️\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📄 <b>ফাইলের নাম:</b> <code>{esc(out_filename)}</code>\n"
        f"⚙️ <b>মোড:</b> <code>{mode_txt}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🔐 Custom Randomized Bytecode VM: ✅ অন\n"
        f"🔐 Self-Checksumming Anti-Tamper: ✅ অন\n"
        f"🔐 Encrypted String Vault &amp; Control-Flow Flatten: ✅ অন\n"
        f"🔐 8-Layer Cipher (S-Box + RC4 + CBC + Xorshift): ✅ অন\n"
        f"🔐 Anti-Hook / Anti-F12 / Anti-Bot: ✅ অন\n"
        f"🧼 Clean File (কোনো ওয়াটারমার্ক/নাম নেই): ✅ অন"
    )


def protection_success_welcome(chat_id, user, out_filename: str, is_password_locked: bool = False):
    mode_txt = "🔐 Password Lock + VM + 8-Layer Cipher" if is_password_locked else "🛡️ Hardcore VM + 8-Layer Shield"
    bot.send_message(
        chat_id,
        f"🎉✨ <b>অভিনন্দন {esc(user.first_name)}!</b> ✨🎉\n\n"
        f"🛡️✅ <b>আপনার ফাইলটি হাই-লেভেল সিকিউরিটিসহ প্রোটেক্ট হয়েছে!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📄 <b>ফাইলের নাম:</b> <code>{esc(out_filename)}</code>\n"
        f"⚙️ <b>মোড:</b> <code>{mode_txt}</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"👉 ফাইলের ভেতরে কোনো নাম/ওয়াটারমার্ক থাকবে না।\n"
        f"👉 কেউ কোড এডিট, হুক বা ডিকোড করার চেষ্টা করলে সাথে সাথে ব্লক হবে।",
        reply_markup=main_menu_markup(user.id),
    )


# ---------------- Access & Welcome ----------------
def send_welcome_menu(chat_id, user):
    bot.send_message(
        chat_id,
        f"🛡️✨ <b>স্বাগতম {esc(user.first_name)}!</b> ✨🛡️\n\n"
        "🎯 নিচের রঙিন বাটনগুলো থেকে <b>Protect File</b>, <b>Decode File</b> সহ আপনার প্রয়োজনীয় টুল সিলেক্ট করুন:\n\n"
        f"📢 <b>Channel:</b> {esc(CHANNEL_NAME)} ({CHANNEL_USERNAME})",
        reply_markup=bottom_menu_markup(user.id),
    )
    bot.send_message(
        chat_id,
        "⚡💎 <b>কুইক টুলস মেনু:</b> 💎⚡",
        reply_markup=main_menu_markup(user.id),
    )


def ensure_access(user, chat_id) -> bool:
    register_user(user)
    if is_banned(user.id):
        bot.send_message(chat_id, "🚫 আপনাকে এই বট থেকে ব্যান করা হয়েছে।")
        return False
    if not check_channel_joined(user.id):
        send_force_join_msg(chat_id)
        return False
    return True


def clear_user_state(uid):
    user_states.pop(uid, None)
    temp_html.pop(uid, None)


# ---------------- Commands ----------------
@bot.message_handler(commands=["start", "menu", "cancel"])
def cmd_start(message):
    uid = message.from_user.id
    clear_user_state(uid)
    if not ensure_access(message.from_user, message.chat.id):
        return
    send_welcome_menu(message.chat.id, message.from_user)


@bot.message_handler(commands=["html_link"])
def cmd_html_link(message):
    if not ensure_access(message.from_user, message.chat.id):
        return
    clear_user_state(message.from_user.id)
    user_states[message.from_user.id] = "wait_html_to_link"
    bot.send_message(message.chat.id, "🔗 <b>HTML to Link:</b>\n\nআপনার <code>.html</code> ফাইল অথবা সরাসরি HTML কোড পাঠান:")


@bot.message_handler(commands=["link_html"])
def cmd_link_html(message):
    if not ensure_access(message.from_user, message.chat.id):
        return
    clear_user_state(message.from_user.id)
    user_states[message.from_user.id] = "wait_link"
    bot.send_message(message.chat.id, "🌐 যে ওয়েবসাইটের HTML নিতে চান তার লিংক পাঠান (যেমন: <code>https://example.com</code>):")


@bot.message_handler(commands=["protect"])
def cmd_protect(message):
    if not ensure_access(message.from_user, message.chat.id):
        return
    clear_user_state(message.from_user.id)
    user_states[message.from_user.id] = "wait_protect"
    bot.send_message(message.chat.id, "🛡️ <b>Protect File:</b>\n\nপ্রোটেক্ট করার জন্য আপনার <code>.html</code> ফাইল অথবা সরাসরি HTML কোড পাঠান:")


@bot.message_handler(commands=["decode"])
def cmd_decode(message):
    if not ensure_access(message.from_user, message.chat.id):
        return
    clear_user_state(message.from_user.id)
    user_states[message.from_user.id] = "wait_decode_file"
    bot.send_message(
        message.chat.id,
        "🔓 <b>Decode File:</b>\n\n"
        "যেকোনো নরমাল এনকোডেড HTML/JS ফাইল (<code>.html</code> বা <code>.txt</code>) পাঠান অথবা কোড পেস্ট করুন।",
    )


@bot.message_handler(commands=["img_url"])
def cmd_img_url(message):
    if not ensure_access(message.from_user, message.chat.id):
        return
    clear_user_state(message.from_user.id)
    user_states[message.from_user.id] = "wait_img"
    bot.send_message(message.chat.id, "🖼️ যে ছবিটিকে URL বানাতে চান সেই ছবিটি (Photo) পাঠান:")


@bot.message_handler(commands=["pwd_lock"])
def cmd_pwd_lock(message):
    if not ensure_access(message.from_user, message.chat.id):
        return
    clear_user_state(message.from_user.id)
    user_states[message.from_user.id] = "wait_pwd_html"
    bot.send_message(message.chat.id, "🔐 পাসওয়ার্ড লক দেওয়ার জন্য <code>.html</code> ফাইল অথবা HTML কোড পাঠান:")


@bot.message_handler(commands=["profile"])
def cmd_profile(message):
    if not ensure_access(message.from_user, message.chat.id):
        return
    send_profile(message.chat.id, message.from_user)


@bot.message_handler(commands=["help"])
def cmd_help(message):
    if not ensure_access(message.from_user, message.chat.id):
        return
    send_help(message.chat.id)


@bot.message_handler(commands=["admin"])
def cmd_admin(message):
    if message.from_user.id != ADMIN_ID:
        return
    show_admin_panel(message.chat.id)


def send_profile(chat_id, user):
    with db_lock:
        cur.execute("SELECT protected_count FROM users WHERE user_id = ?", (user.id,))
        row = cur.fetchone()
    cnt = row[0] if row else 0
    bot.send_message(
        chat_id,
        f"👤💎 <b>আপনার প্রোফাইল</b> 💎👤\n\n"
        f"🆔 <b>User ID:</b> <code>{user.id}</code>\n"
        f"👤 <b>নাম:</b> {esc(user.first_name)}\n"
        f"🛡️ <b>মোট প্রোটেক্টেড ফাইল:</b> <code>{cnt}</code>\n"
        f"📢 <b>Channel:</b> {esc(CHANNEL_NAME)} ({CHANNEL_USERNAME})",
    )


def send_help(chat_id):
    bot.send_message(
        chat_id,
        "📖✨ <b>ব্যবহারের নিয়ম:</b> ✨📖\n\n"
        "• <b>🛡️ Protect File:</b> HTML ফাইল বা কোড দিলে কাস্টম VM + 8-Layer হাই-লেভেল প্রোটেকশন পাবেন।\n"
        "• <b>🔓 Decode File:</b> বাইরের নরমাল এনকোডেড HTML/JS ফাইল ডিকোড করতে পারবেন।\n"
        "• <b>🔗 HTML to Link:</b> HTML ফাইল বা কোড দিলে সরাসরি লাইভ ওয়েব লিংক পাবেন।\n"
        "• <b>🌐 Link to HTML:</b> ওয়েবসাইটের লিংক দিলে তার HTML ফাইল পাবেন।\n"
        "• <b>🖼️ Img to URL:</b> ছবি পাঠালে ডাইরেক্ট লিংক পাবেন।\n"
        "• <b>🔐 Password Lock HTML:</b> HTML-এ কাস্টম পাসওয়ার্ড লক সেট করতে পারবেন।\n\n"
        f"📢 <b>Channel:</b> {esc(CHANNEL_NAME)} ({CHANNEL_LINK})",
    )


# ---------------- Admin Panel ----------------
def show_admin_panel(chat_id):
    with db_lock:
        cur.execute("SELECT COUNT(*) FROM users")
        total_users = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM users WHERE is_banned = 1")
        banned_users = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM files_log")
        total_files = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM broadcasts")
        total_bcasts = cur.fetchone()[0]

    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        color_inline_btn("🟦 📁 Uploaded Files", style="primary", callback_data="adm_files_0"),
        color_inline_btn("🟩 👥 User List", style="success", callback_data="adm_users_0"),
    )
    markup.add(
        color_inline_btn("🟥 📢 Broadcast", style="danger", callback_data="adm_broadcast"),
        color_inline_btn("⬜ 📊 Bot Stats", style=None, callback_data="adm_stats"),
    )
    markup.add(
        color_inline_btn("🟥 🚫 Ban User", style="danger", callback_data="adm_ban"),
        color_inline_btn("🟩 ✅ Unban User", style="success", callback_data="adm_unban"),
    )
    markup.add(
        color_inline_btn("🔗 Admin HTML→Link", style="primary", callback_data="adm_html_link"),
        color_inline_btn("📜 Broadcast History", style=None, callback_data="adm_bcast_hist"),
    )
    markup.add(color_inline_btn("🟦 🏠 Back to Main Menu", style="primary", callback_data="back_home"))

    bot.send_message(
        chat_id,
        f"👑 <b>Admin Control Panel ({OWNER_USERNAME})</b>\n\n"
        f"👥 <b>মোট ইউজার:</b> <code>{total_users}</code>\n"
        f"🚫 <b>ব্যানড ইউজার:</b> <code>{banned_users}</code>\n"
        f"📁 <b>মোট আপলোড/প্রোটেক্টেড ফাইল:</b> <code>{total_files}</code>\n"
        f"📢 <b>মোট ব্রডকাস্ট:</b> <code>{total_bcasts}</code>",
        reply_markup=markup,
    )


def show_admin_files(chat_id, page=0):
    per_page = 8
    offset = page * per_page
    with db_lock:
        cur.execute("SELECT COUNT(*) FROM files_log")
        total = cur.fetchone()[0]
        cur.execute(
            "SELECT id, user_id, username, action_type, file_name, device_info, created_at FROM files_log ORDER BY id DESC LIMIT ? OFFSET ?",
            (per_page, offset),
        )
        rows = cur.fetchall()

    markup = types.InlineKeyboardMarkup(row_width=1)
    if not rows:
        markup.add(color_inline_btn("👑 Admin Panel-এ ফিরুন", style="danger", callback_data="btn_admin"))
        bot.send_message(chat_id, "📭 এখনো কোনো ইউজার ফাইল আপলোড করেনি।", reply_markup=markup)
        return

    colors = ["primary", "success", "danger", None]
    icons = ["🟦", "🟩", "🟥", "⬜"]
    for idx, (r_id, u_id, uname, act, fname, dev, ts) in enumerate(rows):
        u_txt = str(uname or "NoUser")[:14]
        a_txt = str(act or "File")[:14]
        f_txt = str(fname or "file")[:14]
        d_txt = str(dev or "Unknown")[:15]
        label = f"{icons[idx % len(icons)]} #{r_id} | {u_txt} | {a_txt} | {f_txt} | {d_txt}"
        markup.add(color_inline_btn(label[:60], style=colors[idx % len(colors)], callback_data=f"adm_viewfile_{r_id}"))

    nav = []
    if page > 0:
        nav.append(color_inline_btn("⬅️ আগের পেজ", style="primary", callback_data=f"adm_files_{page - 1}"))
    if offset + per_page < total:
        nav.append(color_inline_btn("পরের পেজ ➡️", style="success", callback_data=f"adm_files_{page + 1}"))
    if nav:
        markup.row(*nav)
    markup.add(color_inline_btn("👑 Admin Panel-এ ফিরুন", style="danger", callback_data="btn_admin"))

    bot.send_message(
        chat_id,
        f"📁 <b>ইউজারদের আপলোড করা ফাইলসমূহ (মোট: {total})</b>\n"
        "যেকোনো ফাইলে ক্লিক করলে ফাইলটি আপনার চ্যাটে ডাউনলোড হয়ে যাবে:",
        reply_markup=markup,
    )


def send_logged_file_to_admin(chat_id, log_id: int):
    with db_lock:
        cur.execute(
            "SELECT id, user_id, username, full_name, action_type, file_name, original_content, device_info, created_at FROM files_log WHERE id = ?",
            (log_id,),
        )
        row = cur.fetchone()

    if not row:
        bot.send_message(chat_id, "❌ ফাইলটি পাওয়া যায়নি।")
        return

    r_id, u_id, uname, fname_user, act, file_name, content, dev_info, ts = row
    time_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts or 0))
    caption = (
        f"📄 <b>ফাইল ডিটেইলস (Log #{r_id})</b>\n\n"
        f"👤 <b>ইউজার:</b> {esc(fname_user)} ({esc(uname)})\n"
        f"🆔 <b>User ID:</b> <code>{u_id}</code>\n"
        f"🖥️ <b>ডিভাইস:</b> {esc(dev_info)}\n"
        f"⚙️ <b>অ্যাকশন:</b> <code>{esc(act)}</code>\n"
        f"📁 <b>ফাইল:</b> <code>{esc(file_name)}</code>\n"
        f"🕒 <b>সময়:</b> <code>{time_str}</code>"
    )
    raw = (content or "<!-- empty -->").encode("utf-8", errors="ignore")
    doc = io.BytesIO(raw)
    doc.name = clean_filename(file_name, f"log_{r_id}.html")
    markup = types.InlineKeyboardMarkup()
    markup.add(color_inline_btn("👑 Admin Panel-এ ফিরুন", style="danger", callback_data="btn_admin"))
    bot.send_document(chat_id, doc, caption=caption[:1000], reply_markup=markup)


def show_admin_users(chat_id, page=0):
    per_page = 15
    offset = page * per_page
    with db_lock:
        cur.execute("SELECT COUNT(*) FROM users")
        total = cur.fetchone()[0]
        cur.execute(
            "SELECT user_id, username, full_name, is_banned, protected_count FROM users ORDER BY joined_at DESC LIMIT ? OFFSET ?",
            (per_page, offset),
        )
        rows = cur.fetchall()

    lines = [f"👥 <b>ইউজার লিস্ট (মোট: {total})</b>\n"]
    for u_id, uname, fname, banned, cnt in rows:
        status = "🚫" if banned else "✅"
        u_tag = f"@{uname}" if uname else "NoUser"
        lines.append(f"{status} <code>{u_id}</code> | {esc(fname or 'User')} ({esc(u_tag)}) | Files: {cnt or 0}")

    markup = types.InlineKeyboardMarkup(row_width=2)
    nav = []
    if page > 0:
        nav.append(color_inline_btn("⬅️ আগের", style="primary", callback_data=f"adm_users_{page - 1}"))
    if offset + per_page < total:
        nav.append(color_inline_btn("পরের ➡️", style="success", callback_data=f"adm_users_{page + 1}"))
    if nav:
        markup.row(*nav)
    markup.add(color_inline_btn("👑 Admin Panel-এ ফিরুন", style="danger", callback_data="btn_admin"))

    bot.send_message(chat_id, "\n".join(lines), reply_markup=markup)


# ---------------- Callback Handler ----------------
@bot.callback_query_handler(func=lambda call: True)
def handle_callbacks(call):
    try:
        uid = call.from_user.id
        register_user(call.from_user)

        if is_banned(uid):
            safe_answer_callback(call.id, "🚫 আপনি ব্যান হয়েছেন!", show_alert=True)
            return

        if call.data == "verify_join":
            if check_channel_joined(uid, on_verify_click=True):
                safe_answer_callback(call.id, "✅ ধন্যবাদ! বট চালু হয়েছে।")
                safe_delete_msg(call.message.chat.id, call.message.message_id)
                send_welcome_menu(call.message.chat.id, call.from_user)
            else:
                safe_answer_callback(call.id, "❌ আপনি এখনো চ্যানেলে জয়েন করেননি!", show_alert=True)
            return

        if not check_channel_joined(uid):
            safe_answer_callback(call.id, "⚠️ আগে আমাদের চ্যানেলে জয়েন করুন!", show_alert=True)
            send_force_join_msg(call.message.chat.id)
            return

        safe_answer_callback(call.id)

        if call.data == "back_home":
            clear_user_state(uid)
            send_welcome_menu(call.message.chat.id, call.from_user)

        elif call.data == "btn_html_to_link":
            clear_user_state(uid)
            user_states[uid] = "wait_html_to_link"
            bot.send_message(call.message.chat.id, "🔗 <b>HTML to Link:</b>\n\nআপনার <code>.html</code> ফাইল অথবা সরাসরি HTML কোড পাঠান:")

        elif call.data == "btn_link_html":
            clear_user_state(uid)
            user_states[uid] = "wait_link"
            bot.send_message(call.message.chat.id, "🌐 যে ওয়েবসাইটের HTML নিতে চান তার লিংক পাঠান:")

        elif call.data == "btn_protect":
            clear_user_state(uid)
            user_states[uid] = "wait_protect"
            bot.send_message(call.message.chat.id, "🛡️ <b>Protect File:</b>\n\nপ্রোটেক্ট করার জন্য আপনার <code>.html</code> ফাইল অথবা সরাসরি HTML কোড পাঠান:")

        elif call.data == "btn_decode":
            clear_user_state(uid)
            user_states[uid] = "wait_decode_file"
            bot.send_message(
                call.message.chat.id,
                "🔓 <b>Decode File:</b>\n\n"
                "যেকোনো নরমাল এনকোডেড HTML/JS ফাইল (<code>.html</code> বা <code>.txt</code>) পাঠান।",
            )

        elif call.data == "btn_img_url":
            clear_user_state(uid)
            user_states[uid] = "wait_img"
            bot.send_message(call.message.chat.id, "🖼️ যে ছবিটিকে URL বানাতে চান সেই ছবিটি (Photo) পাঠান:")

        elif call.data == "btn_pwd_protect":
            clear_user_state(uid)
            user_states[uid] = "wait_pwd_html"
            bot.send_message(call.message.chat.id, "🔐 পাসওয়ার্ড লক দেওয়ার জন্য HTML ফাইল বা কোড পাঠান:")

        elif call.data == "btn_profile":
            send_profile(call.message.chat.id, call.from_user)

        elif call.data == "btn_help":
            send_help(call.message.chat.id)

        elif call.data == "btn_admin" and uid == ADMIN_ID:
            clear_user_state(uid)
            show_admin_panel(call.message.chat.id)

        elif call.data.startswith("adm_files_") and uid == ADMIN_ID:
            part = call.data.split("_")[-1]
            if part.isdigit():
                show_admin_files(call.message.chat.id, int(part))

        elif call.data.startswith("adm_viewfile_") and uid == ADMIN_ID:
            part = call.data.split("_")[-1]
            if part.isdigit():
                send_logged_file_to_admin(call.message.chat.id, int(part))

        elif call.data.startswith("adm_users_") and uid == ADMIN_ID:
            part = call.data.split("_")[-1]
            if part.isdigit():
                show_admin_users(call.message.chat.id, int(part))

        elif call.data == "adm_broadcast" and uid == ADMIN_ID:
            clear_user_state(uid)
            user_states[uid] = "wait_broadcast"
            markup = types.InlineKeyboardMarkup()
            markup.add(color_inline_btn("❌ বাতিল ও Admin Panel", style="danger", callback_data="btn_admin"))
            bot.send_message(call.message.chat.id, "📢 এখন যেকোনো মেসেজ, ছবি বা ফাইল পাঠান—সেটি সব ইউজারের কাছে ব্রডকাস্ট হবে।", reply_markup=markup)

        elif call.data == "adm_stats" and uid == ADMIN_ID:
            with db_lock:
                cur.execute("SELECT COUNT(*), SUM(protected_count) FROM users")
                total_u, total_p = cur.fetchone()
                cur.execute("SELECT COUNT(*) FROM users WHERE is_banned = 1")
                banned_u = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM files_log")
                total_logs = cur.fetchone()[0]
            markup = types.InlineKeyboardMarkup()
            markup.add(color_inline_btn("👑 Admin Panel-এ ফিরুন", style="danger", callback_data="btn_admin"))
            bot.send_message(
                call.message.chat.id,
                f"📊 <b>বট স্ট্যাটিসটিক্স</b>\n\n"
                f"👥 <b>মোট ইউজার:</b> <code>{total_u}</code>\n"
                f"🚫 <b>ব্যানড ইউজার:</b> <code>{banned_u}</code>\n"
                f"🛡️ <b>মোট প্রোটেকশন সম্পন্ন:</b> <code>{total_p or 0}</code>\n"
                f"📁 <b>সর্বমোট লগড ফাইল:</b> <code>{total_logs}</code>",
                reply_markup=markup,
            )

        elif call.data == "adm_ban" and uid == ADMIN_ID:
            clear_user_state(uid)
            user_states[uid] = "wait_ban"
            markup = types.InlineKeyboardMarkup()
            markup.add(color_inline_btn("❌ বাতিল ও Admin Panel", style="danger", callback_data="btn_admin"))
            bot.send_message(call.message.chat.id, "🚫 যাকে Ban করতে চান তার Numeric User ID লিখুন:", reply_markup=markup)

        elif call.data == "adm_unban" and uid == ADMIN_ID:
            clear_user_state(uid)
            user_states[uid] = "wait_unban"
            markup = types.InlineKeyboardMarkup()
            markup.add(color_inline_btn("❌ বাতিল ও Admin Panel", style="danger", callback_data="btn_admin"))
            bot.send_message(call.message.chat.id, "✅ যাকে Unban করতে চান তার Numeric User ID লিখুন:", reply_markup=markup)

        elif call.data == "adm_html_link" and uid == ADMIN_ID:
            clear_user_state(uid)
            user_states[uid] = "adm_wait_html_link"
            bot.send_message(call.message.chat.id, "🔗 <b>Admin HTML→Link</b>\n\nHTML ফাইল বা কোড পাঠান—লাইভ লিংক তৈরি হবে:")

        elif call.data == "adm_bcast_hist" and uid == ADMIN_ID:
            with db_lock:
                cur.execute("SELECT id, message_text, sent_count, failed_count, created_at FROM broadcasts ORDER BY id DESC LIMIT 10")
                rows = cur.fetchall()
            markup = types.InlineKeyboardMarkup()
            markup.add(color_inline_btn("👑 Admin Panel-এ ফিরুন", style="danger", callback_data="btn_admin"))
            if not rows:
                bot.send_message(call.message.chat.id, "📭 এখনো কোনো ব্রডকাস্ট হয়নি।", reply_markup=markup)
                return
            lines = ["📜 <b>সর্বশেষ ব্রডকাস্ট হিস্ট্রি</b>\n"]
            for b_id, mtext, sent, failed, ts in rows:
                t_str = time.strftime("%Y-%m-%d %H:%M", time.localtime(ts or 0))
                lines.append(f"#{b_id} | {t_str} | ✅ {sent} | ❌ {failed} | {esc((mtext or '')[:40])}")
            bot.send_message(call.message.chat.id, "\n".join(lines), reply_markup=markup)
    except Exception as e:
        print(f"[Callback Error] {e}")
        traceback.print_exc()


# ---------------- HTML to Link Processor ----------------
def process_html_to_link(chat_id, user, file_name: str, raw_bytes: bytes, reply_to_id: int = None, device_info: str = "Unknown Device"):
    wait_msg_id = run_loading_animation(chat_id, "HTML থেকে ডাইরেক্ট লিংক তৈরি হচ্ছে...", reply_to_id=reply_to_id)
    live_url, link_type = upload_html_to_live_link(raw_bytes, file_name)
    safe_delete_msg(chat_id, wait_msg_id)
    if live_url:
        markup = types.InlineKeyboardMarkup(row_width=1)
        markup.add(color_inline_btn("🌐 Open Live Link", style="success", url=live_url))
        bot.send_message(
            chat_id,
            f"🔗✅ <b>আপনার HTML {esc(link_type)} তৈরি হয়েছে!</b> ✅🔗\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📄 <b>ফাইলের নাম:</b> <code>{esc(file_name)}</code>\n"
            f"🌐 <b>Direct Link:</b>\n<code>{esc(live_url)}</code>",
            reply_markup=markup,
        )
        log_and_forward_to_admin(user, "HTML to Link", file_name, raw_bytes, text_preview=live_url, device_info=device_info)
    else:
        bot.send_message(chat_id, "❌ দুঃখিত, এই মুহূর্তে লাইভ লিংক তৈরি করা যায়নি। একটু পর আবার চেষ্টা করুন।")


# ---------------- Decode Processor ----------------
def process_decode_file(chat_id, user, file_name: str, raw_bytes: bytes, reply_to_id: int = None, device_info: str = "Unknown Device"):
    content = raw_bytes.decode("utf-8", errors="ignore")
    wait_msg_id = run_loading_animation(chat_id, "ফাইল ডিকোড করা হচ্ছে...", reply_to_id=reply_to_id)

    if is_shanto_protected_file(content):
        safe_delete_msg(chat_id, wait_msg_id)
        bot.send_message(
            chat_id,
            f"<b>⚠️ Access Denied!</b>\n\nএই প্রোটেক্টেড ফাইলটি ডিকোড করা সম্ভব নয়।",
        )
        log_and_forward_to_admin(user, "Decode Blocked (Protected File)", file_name, raw_bytes, text_preview="Blocked attempt", device_info=device_info)
        return

    decoded, methods = deobfuscate_external_html(content)
    safe_delete_msg(chat_id, wait_msg_id)

    if methods and decoded != content:
        out_file = io.BytesIO(decoded.encode("utf-8", errors="ignore"))
        out_name = clean_filename(f"decoded_{file_name}", "decoded.html")
        if not out_name.lower().endswith((".html", ".htm")):
            out_name += ".html"
        out_file.name = out_name
        method_str = ", ".join(dict.fromkeys(methods))
        bot.send_document(
            chat_id,
            out_file,
            caption=(
                f"🔓✅ <b>ফাইল ডিকোড সফল হয়েছে!</b>\n\n"
                f"📄 <b>ফাইল:</b> <code>{esc(out_name)}</code>\n"
                f"🛠️ <b>ডিটেক্টেড এনকোডিং:</b> <code>{esc(method_str)}</code>"
            ),
        )
        log_and_forward_to_admin(user, "Decode File (External)", file_name, raw_bytes, text_preview=method_str, device_info=device_info)
    else:
        bot.send_message(
            chat_id,
            "ℹ️ এই ফাইলটিতে কোনো ডিকোডযোগ্য এনকোডিং পাওয়া যায়নি (হয়তো এটি আগে থেকেই সাধারণ HTML অথবা কাস্টম এনক্রিপশন ব্যবহার করেছে)।",
        )


# ---------------- Media Handlers ----------------
@bot.message_handler(content_types=["photo"])
def handle_photo(message):
    try:
        uid = message.from_user.id
        dev_info = extract_device_info(message)
        if uid == ADMIN_ID and user_states.get(uid) == "wait_broadcast":
            run_broadcast(message)
            return
        if not ensure_access(message.from_user, message.chat.id):
            return
        if not check_rate_limit(uid):
            bot.reply_to(message, "⏳ অনুগ্রহ করে ৩ সেকেন্ড অপেক্ষা করে আবার পাঠান।")
            return

        wait_msg_id = run_loading_animation(message.chat.id, "ছবিটি ডাইরেক্ট URL-এ রূপান্তর হচ্ছে...", reply_to_id=message.message_id)
        file_info = bot.get_file(message.photo[-1].file_id)
        img_bytes = bot.download_file(file_info.file_path)
        if len(img_bytes) > MAX_FILE_BYTES:
            safe_delete_msg(message.chat.id, wait_msg_id)
            bot.send_message(message.chat.id, "❌ ছবির সাইজ অনেক বড় (১০MB এর বেশি)।")
            clear_user_state(uid)
            return

        res = requests.post(
            "https://catbox.moe/user/api.php",
            headers={"User-Agent": "Mozilla/5.0 (Linux; Android 13) HTMLShieldBot/7.0"},
            data={"reqtype": "fileupload"},
            files={"fileToUpload": ("image.jpg", img_bytes)},
            timeout=25,
        )
        safe_delete_msg(message.chat.id, wait_msg_id)
        if res.status_code == 200 and res.text.startswith("http"):
            img_url = res.text.strip()
            markup = types.InlineKeyboardMarkup()
            markup.add(color_inline_btn("🖼️ Open Image URL", style="primary", url=img_url))
            bot.send_message(
                message.chat.id,
                f"🖼️✅ <b>ছবির ডাইরেক্ট URL তৈরি হয়েছে:</b>\n\n<code>{esc(img_url)}</code>",
                reply_markup=markup,
            )
            log_and_forward_to_admin(message.from_user, "Img to URL", "image_url.txt", img_url.encode("utf-8"), text_preview=img_url, device_info=dev_info)
        else:
            bot.send_message(message.chat.id, "❌ ছবি আপলোড ব্যর্থ হয়েছে, পরে আবার চেষ্টা করুন।")
        clear_user_state(uid)
    except Exception as e:
        print(f"[Photo Error] {e}")
        traceback.print_exc()
        clear_user_state(message.from_user.id)


@bot.message_handler(content_types=["document"])
def handle_document(message):
    uid = message.from_user.id
    dev_info = extract_device_info(message)
    try:
        if uid == ADMIN_ID and user_states.get(uid) == "wait_broadcast":
            run_broadcast(message)
            return
        if not ensure_access(message.from_user, message.chat.id):
            return
        if not check_rate_limit(uid):
            bot.reply_to(message, "⏳ অনুগ্রহ করে ৩ সেকেন্ড অপেক্ষা করে আবার পাঠান।")
            return

        if (message.document.file_size or 0) > MAX_FILE_BYTES:
            bot.reply_to(message, f"❌ ফাইলের সাইজ সর্বোচ্চ {MAX_FILE_BYTES // (1024 * 1024)}MB হতে পারবে।")
            return

        file_name = clean_filename(message.document.file_name or "file.html", "file.html")
        state = user_states.get(uid)

        if state == "wait_img" and file_name.lower().endswith((".jpg", ".jpeg", ".png", ".gif", ".webp")):
            wait_msg_id = run_loading_animation(message.chat.id, "ছবিটি ডাইরেক্ট URL-এ রূপান্তর হচ্ছে...", reply_to_id=message.message_id)
            file_info = bot.get_file(message.document.file_id)
            img_bytes = bot.download_file(file_info.file_path)
            if len(img_bytes) > MAX_FILE_BYTES:
                safe_delete_msg(message.chat.id, wait_msg_id)
                bot.send_message(message.chat.id, "❌ ছবির সাইজ অনেক বড়।")
                clear_user_state(uid)
                return
            res = requests.post(
                "https://catbox.moe/user/api.php",
                headers={"User-Agent": "Mozilla/5.0 (Linux; Android 13) HTMLShieldBot/7.0"},
                data={"reqtype": "fileupload"},
                files={"fileToUpload": (file_name, img_bytes)},
                timeout=25,
            )
            safe_delete_msg(message.chat.id, wait_msg_id)
            if res.status_code == 200 and res.text.startswith("http"):
                img_url = res.text.strip()
                bot.send_message(message.chat.id, f"✅ <b>Direct URL:</b>\n<code>{esc(img_url)}</code>")
                log_and_forward_to_admin(message.from_user, "Img to URL", f"{file_name}.txt", img_url.encode("utf-8"), text_preview=img_url, device_info=dev_info)
            else:
                bot.send_message(message.chat.id, "❌ আপলোড ব্যর্থ হয়েছে।")
            clear_user_state(uid)
            return

        allowed_exts = (".html", ".htm", ".txt", ".js") if state == "wait_decode_file" else (".html", ".htm")
        if not file_name.lower().endswith(allowed_exts):
            bot.reply_to(message, "❌ দয়া করে একটি <code>.html</code> বা <code>.htm</code> ফাইল পাঠান।")
            return

        file_info = bot.get_file(message.document.file_id)
        raw_bytes = bot.download_file(file_info.file_path)
        if len(raw_bytes) > MAX_FILE_BYTES:
            bot.reply_to(message, "❌ ফাইল অনেক বড়।")
            return
        html_text = raw_bytes.decode("utf-8", errors="ignore")
        if not html_text.strip():
            bot.reply_to(message, "❌ ফাইলটি খালি! সঠিক HTML ফাইল পাঠান।")
            return

        if state == "wait_html_to_link":
            clear_user_state(uid)
            process_html_to_link(message.chat.id, message.from_user, file_name, raw_bytes, reply_to_id=message.message_id, device_info=dev_info)
            return

        if state == "adm_wait_html_link":
            clear_user_state(uid)
            wait_msg_id = run_loading_animation(message.chat.id, "Admin HTML→Link তৈরি হচ্ছে...", reply_to_id=message.message_id)
            live_url, link_type = upload_html_to_live_link(raw_bytes, file_name)
            safe_delete_msg(message.chat.id, wait_msg_id)
            if live_url:
                bot.send_message(message.chat.id, f"🔗 <b>Live Link:</b>\n<code>{esc(live_url)}</code>")
                log_and_forward_to_admin(message.from_user, "Admin HTML to Link", file_name, raw_bytes, text_preview=live_url, device_info=dev_info)
            else:
                bot.send_message(message.chat.id, "❌ লিংক তৈরি ব্যর্থ।")
            return

        if state == "wait_decode_file":
            clear_user_state(uid)
            process_decode_file(message.chat.id, message.from_user, file_name, raw_bytes, reply_to_id=message.message_id, device_info=dev_info)
            return

        if state == "wait_pwd_html":
            temp_html[uid] = (file_name, html_text, dev_info)
            user_states[uid] = "wait_pwd_text"
            bot.reply_to(message, "🔑 এখন এই ফাইলের জন্য একটি <b>Password</b> লিখে পাঠান (কমপক্ষে ৪ অক্ষর):")
            return

        wait_msg_id = run_loading_animation(message.chat.id, "হাই-লেভেল VM প্রোটেকশন চলছে...", reply_to_id=message.message_id)
        log_and_forward_to_admin(message.from_user, "Protect File (File)", file_name, raw_bytes, device_info=dev_info)
        protected = protect_normal(html_text)
        out_name = clean_filename(f"protected_{file_name}", "protected_page.html")
        out_file = io.BytesIO(protected.encode("utf-8", errors="ignore"))
        out_file.name = out_name
        with db_lock:
            cur.execute("UPDATE users SET protected_count = protected_count + 1 WHERE user_id = ?", (uid,))
            conn.commit()
        safe_delete_msg(message.chat.id, wait_msg_id)
        bot.send_document(message.chat.id, out_file, caption=protected_caption(out_name, is_password_locked=False))
        protection_success_welcome(message.chat.id, message.from_user, out_name, is_password_locked=False)
        clear_user_state(uid)
    except Exception as e:
        print(f"[Document Error] {e}")
        traceback.print_exc()
        try:
            bot.reply_to(message, "❌ ফাইল প্রসেস করতে সমস্যা হয়েছে, দয়া করে আবার চেষ্টা করুন।")
        except Exception:
            pass
        clear_user_state(uid)


@bot.message_handler(content_types=["video", "audio", "sticker", "voice"])
def handle_other_media(message):
    if message.from_user.id == ADMIN_ID and user_states.get(ADMIN_ID) == "wait_broadcast":
        run_broadcast(message)


@bot.message_handler(func=lambda m: True)
def handle_text(message):
    uid = message.from_user.id
    dev_info = extract_device_info(message)
    try:
        text = (message.text or "").strip()

        if uid == ADMIN_ID and user_states.get(uid) == "wait_broadcast":
            run_broadcast(message)
            return
        if not ensure_access(message.from_user, message.chat.id):
            return

        if text == "🔗 HTML to Link":
            clear_user_state(uid)
            user_states[uid] = "wait_html_to_link"
            bot.send_message(message.chat.id, "🔗 <b>HTML to Link:</b>\n\nআপনার <code>.html</code> ফাইল অথবা সরাসরি HTML কোড পাঠান:")
            return
        elif text == "🌐 Link to HTML":
            clear_user_state(uid)
            user_states[uid] = "wait_link"
            bot.send_message(message.chat.id, "🌐 যে ওয়েবসাইটের HTML নিতে চান তার লিংক পাঠান:")
            return
        elif text in ("🛡️ Protect File", "🛡️ Obfuscate / Protect"):
            clear_user_state(uid)
            user_states[uid] = "wait_protect"
            bot.send_message(message.chat.id, "🛡️ <b>Protect File:</b>\n\nপ্রোটেক্ট করার জন্য HTML ফাইল বা কোড পাঠান:")
            return
        elif text in ("🔓 Decode File", "🔓 Decode Protected File"):
            clear_user_state(uid)
            user_states[uid] = "wait_decode_file"
            bot.send_message(message.chat.id, "🔓 <b>Decode File:</b>\n\nযে ফাইলটি ডিকোড করতে চান সেটি (<code>.html</code>/<code>.txt</code>) পাঠান অথবা কোড পেস্ট করুন।")
            return
        elif text == "🖼️ Img to URL":
            clear_user_state(uid)
            user_states[uid] = "wait_img"
            bot.send_message(message.chat.id, "🖼️ যে ছবিটিকে URL বানাতে চান সেই ছবিটি (Photo) পাঠান:")
            return
        elif text == "🔐 Password Lock HTML":
            clear_user_state(uid)
            user_states[uid] = "wait_pwd_html"
            bot.send_message(message.chat.id, "🔐 পাসওয়ার্ড লক দেওয়ার জন্য HTML ফাইল বা কোড পাঠান:")
            return
        elif text == "👤 My Profile":
            clear_user_state(uid)
            send_profile(message.chat.id, message.from_user)
            return
        elif text == "📖 Help / Rules":
            clear_user_state(uid)
            send_help(message.chat.id)
            return
        elif text == "👑 Admin Panel" and uid == ADMIN_ID:
            clear_user_state(uid)
            show_admin_panel(message.chat.id)
            return

        state = user_states.get(uid)

        if state == "wait_img":
            bot.reply_to(message, "🖼️ অনুগ্রহ করে একটি ছবি (Photo বা ইমেজ ফাইল) পাঠান।")
            return

        if uid == ADMIN_ID and state in ("wait_ban", "wait_unban"):
            if not text.isdigit():
                bot.reply_to(message, "❌ সঠিক Numeric User ID দিন।")
                return
            target = int(text)
            val = 1 if state == "wait_ban" else 0
            with db_lock:
                cur.execute("SELECT user_id FROM users WHERE user_id = ?", (target,))
                if not cur.fetchone():
                    cur.execute(
                        "INSERT INTO users (user_id, username, full_name, is_banned, is_verified, joined_at) VALUES (?, '', 'User', ?, 0, ?)",
                        (target, val, int(time.time())),
                    )
                else:
                    cur.execute("UPDATE users SET is_banned = ? WHERE user_id = ?", (val, target))
                conn.commit()
            clear_user_state(uid)
            markup = types.InlineKeyboardMarkup()
            markup.add(color_inline_btn("👑 Admin Panel-এ ফিরুন", style="danger", callback_data="btn_admin"))
            bot.reply_to(message, f"✅ ইউজার <code>{target}</code> {'Ban' if val == 1 else 'Unban'} করা হয়েছে।", reply_markup=markup)
            return

        if state == "adm_wait_html_link" and uid == ADMIN_ID:
            if "<" in text and ">" in text:
                clear_user_state(uid)
                process_html_to_link(message.chat.id, message.from_user, "admin_index.html", text.encode("utf-8", errors="ignore"), reply_to_id=message.message_id, device_info=dev_info)
            else:
                bot.reply_to(message, "❌ HTML কোড পাঠান অথবা ফাইল দিন।")
            return

        if state == "wait_decode_file":
            clear_user_state(uid)
            process_decode_file(message.chat.id, message.from_user, "pasted_code.html", text.encode("utf-8", errors="ignore"), reply_to_id=message.message_id, device_info=dev_info)
            return

        if state == "wait_html_to_link":
            if not check_rate_limit(uid):
                bot.reply_to(message, "⏳ অনুগ্রহ করে ৩ সেকেন্ড অপেক্ষা করুন।")
                return
            if "<" in text and ">" in text:
                clear_user_state(uid)
                process_html_to_link(message.chat.id, message.from_user, "index.html", text.encode("utf-8", errors="ignore"), reply_to_id=message.message_id, device_info=dev_info)
            else:
                bot.reply_to(message, "❌ দয়া করে একটি <code>.html</code> ফাইল অথবা সঠিক HTML কোড পাঠান।")
            return

        if state == "wait_link":
            if not text.startswith(("http://", "https://")):
                bot.reply_to(message, "❌ সঠিক লিংক দিন (<code>http://</code> বা <code>https://</code> দিয়ে শুরু হতে হবে)।")
                return
            if not check_rate_limit(uid):
                bot.reply_to(message, "⏳ অনুগ্রহ করে ৩ সেকেন্ড অপেক্ষা করুন।")
                return
            wait_msg_id = run_loading_animation(message.chat.id, "ওয়েবসাইট থেকে HTML সংগ্রহ করা হচ্ছে...", reply_to_id=message.message_id)
            try:
                r = requests.get(text, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
                r.raise_for_status()
                content = r.content[:MAX_FILE_BYTES] if r.content else b"<!-- empty page -->"
                out_file = io.BytesIO(content)
                out_file.name = "website_source.html"
                safe_delete_msg(message.chat.id, wait_msg_id)
                bot.send_document(
                    message.chat.id,
                    out_file,
                    caption=(
                        f"🌐✅ <b>লিংক থেকে HTML সংগ্রহ সম্পন্ন!</b>\n\n"
                        f"🔗 <b>Source:</b> <code>{esc(text)}</code>"
                    ),
                )
                log_and_forward_to_admin(message.from_user, "Link to HTML", "website_source.html", content, text_preview=text, device_info=dev_info)
            except Exception as e:
                safe_delete_msg(message.chat.id, wait_msg_id)
                bot.send_message(message.chat.id, f"❌ HTML আনা যায়নি: {esc(e)}")
            clear_user_state(uid)
            return

        if state == "wait_pwd_html":
            if "<" in text and ">" in text:
                temp_html[uid] = ("page.html", text, dev_info)
                user_states[uid] = "wait_pwd_text"
                bot.reply_to(message, "🔑 এখন এই পেজের জন্য একটি <b>Password</b> লিখে পাঠান (কমপক্ষে ৪ অক্ষর):")
            else:
                bot.reply_to(message, "❌ ভ্যালিড HTML কোড অথবা <code>.html</code> ফাইল পাঠান।")
            return

        if state == "wait_pwd_text":
            data = temp_html.pop(uid, ("page.html", "", dev_info))
            fname, raw_html = data[0], data[1]
            saved_dev = data[2] if len(data) > 2 else dev_info
            user_states.pop(uid, None)
            if not raw_html or not text:
                bot.reply_to(message, "❌ সমস্যা হয়েছে, আবার চেষ্টা করুন।")
                return
            if len(text) < 4:
                bot.reply_to(message, "❌ পাসওয়ার্ড কমপক্ষে ৪ অক্ষরের হতে হবে। আবার চেষ্টা করুন:")
                temp_html[uid] = (fname, raw_html, saved_dev)
                user_states[uid] = "wait_pwd_text"
                return

            wait_msg_id = run_loading_animation(message.chat.id, "পাসওয়ার্ড লক ও VM প্রোটেকশন চলছে...", reply_to_id=message.message_id)
            log_and_forward_to_admin(
                message.from_user,
                "Password Lock HTML",
                fname,
                raw_html.encode("utf-8", errors="ignore"),
                text_preview="Password lock requested (password not logged).",
                device_info=saved_dev,
            )
            protected = protect_with_password(raw_html, text)
            out_name = clean_filename(f"locked_{fname}", "locked_page.html")
            out_file = io.BytesIO(protected.encode("utf-8", errors="ignore"))
            out_file.name = out_name
            with db_lock:
                cur.execute("UPDATE users SET protected_count = protected_count + 1 WHERE user_id = ?", (uid,))
                conn.commit()
            safe_delete_msg(message.chat.id, wait_msg_id)
            bot.send_document(message.chat.id, out_file, caption=protected_caption(out_name, is_password_locked=True))
            protection_success_welcome(message.chat.id, message.from_user, out_name, is_password_locked=True)
            return

        if state == "wait_protect" or ("<" in text and ">" in text):
            if not check_rate_limit(uid):
                bot.reply_to(message, "⏳ অনুগ্রহ করে ৩ সেকেন্ড অপেক্ষা করুন।")
                return
            wait_msg_id = run_loading_animation(message.chat.id, "হাই-লেভেল VM প্রোটেকশন চলছে...", reply_to_id=message.message_id)
            raw_bytes = text.encode("utf-8", errors="ignore")
            log_and_forward_to_admin(message.from_user, "Protect File (Code)", "code_input.html", raw_bytes, device_info=dev_info)
            protected = protect_normal(text)
            out_name = "protected_page.html"
            out_file = io.BytesIO(protected.encode("utf-8", errors="ignore"))
            out_file.name = out_name
            with db_lock:
                cur.execute("UPDATE users SET protected_count = protected_count + 1 WHERE user_id = ?", (uid,))
                conn.commit()
            safe_delete_msg(message.chat.id, wait_msg_id)
            bot.send_document(message.chat.id, out_file, caption=protected_caption(out_name, is_password_locked=False))
            protection_success_welcome(message.chat.id, message.from_user, out_name, is_password_locked=False)
            clear_user_state(uid)
            return

        bot.send_message(
            message.chat.id,
            "👇 কাজ শুরু করতে নিচের রঙিন বাটনগুলো ব্যবহার করুন:",
            reply_markup=main_menu_markup(uid),
        )
    except Exception as e:
        print(f"[Text Handler Error] {e}")
        traceback.print_exc()
        clear_user_state(uid)


def run_broadcast(message):
    clear_user_state(ADMIN_ID)
    with db_lock:
        cur.execute("SELECT user_id FROM users WHERE is_banned = 0")
        all_users = [r[0] for r in cur.fetchall()]

    status_msg = bot.reply_to(message, f"📢 ব্রডকাস্ট শুরু হয়েছে ({len(all_users)} জন ইউজার)...")
    sent = 0
    failed = 0

    for uid in all_users:
        if uid == ADMIN_ID:
            continue
        try:
            bot.copy_message(uid, message.chat.id, message.message_id)
            sent += 1
            time.sleep(0.05)
        except ApiTelegramException as e:
            if e.error_code == 429:
                retry_after = 3
                try:
                    retry_after = int(e.result_json.get("parameters", {}).get("retry_after", 3))
                except Exception:
                    pass
                time.sleep(retry_after + 1)
                try:
                    bot.copy_message(uid, message.chat.id, message.message_id)
                    sent += 1
                except Exception:
                    failed += 1
            else:
                failed += 1
        except Exception:
            failed += 1

    bcast_text = (message.text or message.caption or "[Media/File]")[:500]
    with db_lock:
        cur.execute(
            "INSERT INTO broadcasts (message_text, sent_count, failed_count, created_at) VALUES (?, ?, ?, ?)",
            (bcast_text, sent, failed, int(time.time())),
        )
        conn.commit()

    markup = types.InlineKeyboardMarkup()
    markup.add(color_inline_btn("👑 Admin Panel-এ ফিরুন", style="danger", callback_data="btn_admin"))
    safe_edit_or_send(
        message.chat.id,
        status_msg.message_id,
        f"✅ <b>ব্রডকাস্ট সম্পন্ন!</b>\n\n📨 পাঠানো হয়েছে: <code>{sent}</code>\n❌ ব্যর্থ (ব্লক/ডিঅ্যাক্টিভ): <code>{failed}</code>",
        reply_markup=markup,
    )


# ---------------- Main Loop with Self-Healing ----------------
if __name__ == "__main__":
    try:
        bot.remove_webhook()
    except Exception:
        pass
    setup_bot_commands()
    print(f"Bot is running... Channel: {CHANNEL_USERNAME}")
    consecutive_errors = 0
    while not shutdown_flag:
        try:
            bot.infinity_polling(timeout=60, long_polling_timeout=60, skip_pending=True)
        except KeyboardInterrupt:
            print("Bot stopped manually.")
            break
        except Exception as e:
            consecutive_errors += 1
            print(f"[Auto Restart #{consecutive_errors}] Error: {e}")
            traceback.print_exc()
            backoff = min(consecutive_errors * 3, 30)
            time.sleep(backoff)
            if consecutive_errors >= 10:
                try:
                    bot.send_message(ADMIN_ID, f"⚠️ বট বারবার ক্র্যাশ করছে! শেষ এরর: {esc(e)}")
                except Exception:
                    pass
        else:
            consecutive_errors = 0
```