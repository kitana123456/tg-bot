import asyncio
import hashlib
import html
import json
import os
import re
import random
import shutil
import sqlite3
import urllib.parse
import urllib.request
from http.cookies import SimpleCookie
import aiohttp
import yt_dlp
from aiohttp_socks import ProxyConnector
from yarl import URL
from datetime import datetime
from typing import List, Optional, Dict, Union
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import CommandStart, Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.exceptions import TelegramBadRequest

from aiogram.client.telegram import TelegramAPIServer
from aiogram.client.session.aiohttp import AiohttpSession

from telethon import TelegramClient
from telethon.tl.functions.channels import JoinChannelRequest, GetFullChannelRequest, InviteToChannelRequest
from telethon.tl.functions.messages import ImportChatInviteRequest, CheckChatInviteRequest, AddChatUserRequest
from telethon.tl.functions.contacts import ImportContactsRequest, DeleteContactsRequest, GetContactsRequest, AddContactRequest, ResolveUsernameRequest, ResetSavedRequest
from telethon.tl.functions.users import GetUsersRequest, GetFullUserRequest
from telethon.tl.functions.folders import EditPeerFoldersRequest
from telethon.tl.functions.account import UpdateProfileRequest, UpdateUsernameRequest
from telethon.tl.functions.photos import UploadProfilePhotoRequest
from telethon.tl.types import InputPhoneContact, InputFolderPeer, User, PeerUser, InputUser, Channel

try:
    from telethon.tl.functions.stories import GetPeerStoriesRequest, ReadStoriesRequest, SendReactionRequest, GetStoriesByIDRequest
    from telethon.tl.types import ReactionEmoji
except ImportError:
    GetPeerStoriesRequest = None
    ReadStoriesRequest = None
    GetStoriesByIDRequest = None

try:
    from telethon.tl.functions.payments import GetSavedStarGiftsRequest
except ImportError:
    GetSavedStarGiftsRequest = None

from telethon.errors import (
    PeerFloodError,
    UserAlreadyParticipantError,
    InviteHashInvalidError,
    InviteHashExpiredError,
    SessionPasswordNeededError,
    FloodWaitError,
    RPCError,
    UsernameOccupiedError,
    UsernameInvalidError,
    UserPrivacyRestrictedError,
    UserNotMutualContactError,
    UserChannelsTooMuchError,
)
from telethon.sessions import StringSession

# =========================================================
# АВТО-ПОДКЛЮЧЕНИЕ FFMPEG
# =========================================================

_FFMPEG_BIN = "ffmpeg"
_FFPROBE_BIN = "ffprobe"

try:
    from static_ffmpeg import add_paths as _sf_add_paths
    _sf_add_paths()
    import static_ffmpeg
    _ff, _fp = static_ffmpeg.run.get_or_fetch_platform_executables_else_raise()
    _FFMPEG_BIN = _ff
    _FFPROBE_BIN = _fp
    print(f"[startup] static-ffmpeg: ffmpeg={_ff}, ffprobe={_fp}")
except Exception as _e:
    print(f"[startup] static-ffmpeg недоступен ({_e}), использую системный ffmpeg/ffprobe")
    _FFMPEG_BIN = shutil.which("ffmpeg") or "ffmpeg"
    _FFPROBE_BIN = shutil.which("ffprobe") or "ffprobe"

try:
    import socks  # noqa
    _PYSOCKS_AVAILABLE = True
except ImportError:
    _PYSOCKS_AVAILABLE = False
    print("[startup] PySocks НЕ УСТАНОВЛЕН — добавь 'PySocks>=1.7.1' в requirements.txt")

print(f"[startup] FFMPEG_BIN={_FFMPEG_BIN}, FFPROBE_BIN={_FFPROBE_BIN}, PySocks={_PYSOCKS_AVAILABLE}")

# =========================================================
# ИНИЦИАЛИЗАЦИЯ И НАСТРОЙКИ
# =========================================================

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
API_ID = int(os.getenv("API_ID", 0))
API_HASH = os.getenv("API_HASH")
ADMIN_ID = int(os.getenv("ADMIN_ID", 0))
SYSTEM_SESSION_ENV = os.getenv("SYSTEM_SESSION", "")
DEFAULT_PROXY_ENV = os.getenv("DEFAULT_PROXY", "")
PROXIES_RAW_ENV = os.getenv("PROXIES_RAW", "")
VK_TOKEN = os.getenv("VK_TOKEN", "")
VK_COOKIES_ENV = os.getenv("VK_COOKIES", "")
LOCAL_SERVER_URL = os.getenv("LOCAL_BOT_API_URL")
POT_PROVIDER_URL = os.getenv("POT_PROVIDER_URL", "")

MAX_ACCOUNTS_PER_USER = 50

bot_session = AiohttpSession(timeout=3600)

if LOCAL_SERVER_URL:
    if not LOCAL_SERVER_URL.startswith("http"):
        LOCAL_SERVER_URL = f"https://{LOCAL_SERVER_URL}"
    bot_session.api = TelegramAPIServer.from_base(LOCAL_SERVER_URL)

bot = Bot(token=BOT_TOKEN, session=bot_session)

if not BOT_TOKEN or not API_ID or not API_HASH or not ADMIN_ID:
    raise ValueError("Проверьте BOT_TOKEN, API_ID, API_HASH и ADMIN_ID в Variables!")

dp = Dispatcher(storage=MemoryStorage())

DB_PATH = os.getenv("DB_PATH", "accounts.db")
TEMP_PHOTOS_DIR = os.getenv("TEMP_PHOTOS_DIR", "temp_photos")
BOT_USERNAME = ""
VK_FIXED_PROXY_URL = None

if os.path.dirname(DB_PATH):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
os.makedirs(TEMP_PHOTOS_DIR, exist_ok=True)

_youtube_cookies_env = os.getenv("YOUTUBE_COOKIES", "")
if _youtube_cookies_env and not os.path.exists("cookies.txt"):
    try:
        with open("cookies.txt", "w", encoding="utf-8") as f:
            f.write(_youtube_cookies_env)
        print("[startup] cookies.txt создан из YOUTUBE_COOKIES")
    except Exception as e:
        print(f"[startup] не удалось создать cookies.txt: {e}")

if VK_COOKIES_ENV and not os.path.exists("vk_cookies.txt"):
    try:
        with open("vk_cookies.txt", "w", encoding="utf-8") as f:
            f.write(VK_COOKIES_ENV)
        print("[startup] vk_cookies.txt создан из VK_COOKIES")
    except Exception as e:
        print(f"[startup] не удалось создать vk_cookies.txt: {e}")

if os.path.exists("cookies.txt"):
    print(f"[startup] cookies.txt найден, размер={os.path.getsize('cookies.txt')} байт")
else:
    print("[startup] cookies.txt НЕ найден")

if POT_PROVIDER_URL:
    print(f"[startup] POT_PROVIDER_URL={POT_PROVIDER_URL}")
else:
    print("[startup] POT_PROVIDER_URL НЕ задан — YouTube будет часто падать")

active_mailing_tasks: Dict[int, bool] = {}
active_inviting_tasks: Dict[int, bool] = {}
media_lock = asyncio.Lock()

# =========================================================
# РАБОТА С ПРОКСИ
# =========================================================

def parse_proxy(proxy_str: Optional[str]) -> Optional[tuple]:
    if not proxy_str or not proxy_str.strip():
        return None
    s = proxy_str.strip().replace("\r", "").replace("\n", "")
    m = re.match(r'^(socks5|socks5h|socks4|socks4a|http|https)://(?:([^:@/\s]+):([^:@/\s]+)@)?([^:@/\s]+):(\d+)/?$', s, re.IGNORECASE)
    if m:
        proto, user, password, ip, port = m.groups()
        proto = proto.lower()
        if proto == "socks5h":
            proto = "socks5"
        elif proto == "socks4a":
            proto = "socks4"
        elif proto == "https":
            proto = "http"
        return (proto, ip, int(port), True, user or None, password or None)
    m = re.match(r'^([^:@/\s]+):([^:@/\s]+)@([^:@/\s]+):(\d+)$', s)
    if m:
        user, password, ip, port = m.groups()
        return ("socks5", ip, int(port), True, user, password)
    m = re.match(r'^([^:@/\s]+):(\d+):([^:@/\s]+):([^:@/\s]+)$', s)
    if m:
        ip, port, user, password = m.groups()
        return ("socks5", ip, int(port), True, user, password)
    m = re.match(r'^([^:@/\s]+):(\d+)$', s)
    if m:
        ip, port = m.groups()
        return ("socks5", ip, int(port), True, None, None)
    return None


def proxy_tuple_to_url(p: tuple) -> str:
    proto, ip, port, _, user, password = p
    auth = f"{user}:{password}@" if user and password else ""
    return f"{proto}://{auth}{ip}:{port}"


def _all_proxy_strings() -> List[str]:
    lines = []
    if DEFAULT_PROXY_ENV:
        lines.append(DEFAULT_PROXY_ENV.strip())
    if PROXIES_RAW_ENV:
        lines.extend([l.strip() for l in PROXIES_RAW_ENV.splitlines() if l.strip() and not l.startswith("#")])
    if os.path.exists("proxies.txt"):
        try:
            with open("proxies.txt", "r", encoding="utf-8") as f:
                lines.extend([l.strip() for l in f if l.strip() and not l.startswith("#")])
        except Exception:
            pass
    return list(dict.fromkeys(lines))


def get_random_proxy() -> Optional[tuple]:
    lines = _all_proxy_strings()
    if not lines:
        return None
    random.shuffle(lines)
    for l in lines:
        p = parse_proxy(l)
        if p:
            return p
    return None


def get_vk_proxy_url(rotate: bool = False) -> Optional[str]:
    global VK_FIXED_PROXY_URL
    lines = _all_proxy_strings()
    if not lines:
        return None
    if rotate or VK_FIXED_PROXY_URL is None:
        start_idx = 0
        if VK_FIXED_PROXY_URL:
            for idx, l in enumerate(lines):
                p = parse_proxy(l)
                if p and proxy_tuple_to_url(p) == VK_FIXED_PROXY_URL:
                    start_idx = (idx + 1) % len(lines)
                    break
        for off in range(len(lines)):
            idx = (start_idx + off) % len(lines)
            p = parse_proxy(lines[idx])
            if p:
                VK_FIXED_PROXY_URL = proxy_tuple_to_url(p)
                print(f"[VK proxy] using {VK_FIXED_PROXY_URL}")
                return VK_FIXED_PROXY_URL
        return None
    return VK_FIXED_PROXY_URL


def get_ytdlp_proxy_str() -> Optional[str]:
    return get_vk_proxy_url()

# =========================================================
# НАДЕЖНЫЙ ЗАГРУЗЧИК ФАЙЛОВ TELEGRAM
# =========================================================

def _extract_relative_path(remote_path: str) -> str:
    if not remote_path:
        return ""
    p = remote_path.strip()
    if not p.startswith("/"):
        return p.lstrip("/")
    for marker in ("/documents/", "/photos/", "/videos/", "/audio/", "/voice/", "/stickers/", "/animations/", "/files/"):
        idx = p.find(marker)
        if idx != -1:
            return p[idx+1:]
    parts = [x for x in p.split("/") if x]
    if len(parts) >= 2:
        return "/".join(parts[-2:])
    return parts[-1] if parts else ""


async def download_tg_file(file_obj: Union[types.Document, types.PhotoSize, str], destination: str) -> bool:
    file_id = file_obj.file_id if hasattr(file_obj, 'file_id') else str(file_obj)
    print(f"[download_tg_file] START file_id={file_id[:40]}... dest={destination}")

    if not LOCAL_SERVER_URL:
        try:
            await bot.download(file_obj, destination=destination)
            if os.path.exists(destination) and os.path.getsize(destination) > 0:
                print(f"[download_tg_file] OK via bot.download, size={os.path.getsize(destination)}")
                return True
        except Exception as e:
            print(f"[download_tg_file] bot.download FAILED: {type(e).__name__}: {e}")

    try:
        file_info = await bot.get_file(file_id)
        raw_path = file_info.file_path or ""
        remote_path = _extract_relative_path(raw_path)
        print(f"[download_tg_file] get_file: raw={raw_path} -> rel={remote_path}")

        for cand in (raw_path, f"/var/lib/telegram-bot-api/{BOT_TOKEN}/{remote_path}", remote_path):
            if cand and os.path.exists(cand):
                try:
                    shutil.copyfile(cand, destination)
                    if os.path.getsize(destination) > 0:
                        print(f"[download_tg_file] OK via local copy from {cand}")
                        return True
                except Exception:
                    pass

        if LOCAL_SERVER_URL:
            base_url = LOCAL_SERVER_URL.rstrip('/')
            urls_to_try = []
            if remote_path:
                urls_to_try.append(f"{base_url}/file/bot{BOT_TOKEN}/{remote_path}")
            if BOT_TOKEN in raw_path:
                rel2 = raw_path.split(BOT_TOKEN, 1)[-1].lstrip("/")
                if rel2:
                    urls_to_try.append(f"{base_url}/file/bot{BOT_TOKEN}/{rel2}")
            if raw_path.startswith("http"):
                urls_to_try.append(raw_path)

            seen = set()
            urls_to_try = [u for u in urls_to_try if u not in seen and not seen.add(u)]

            async with aiohttp.ClientSession() as sess:
                for u in urls_to_try:
                    try:
                        print(f"[download_tg_file] trying URL: {u}")
                        async with sess.get(u, timeout=90) as resp:
                            if resp.status == 200:
                                data = await resp.read()
                                if data:
                                    with open(destination, "wb") as f:
                                        f.write(data)
                                    print(f"[download_tg_file] OK via URL, size={len(data)}")
                                    return True
                            else:
                                print(f"[download_tg_file] URL HTTP {resp.status}")
                    except Exception as e:
                        print(f"[download_tg_file] URL FAILED: {e}")

        try:
            if remote_path:
                official_url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{remote_path}"
                async with aiohttp.ClientSession() as sess:
                    async with sess.get(official_url, timeout=90) as resp:
                        if resp.status == 200:
                            data = await resp.read()
                            if data:
                                with open(destination, "wb") as f:
                                    f.write(data)
                                print(f"[download_tg_file] OK via official API, size={len(data)}")
                                return True
        except Exception as e:
            print(f"[download_tg_file] official API FAILED: {e}")

    except Exception as e:
        print(f"[download_tg_file] get_file FAILED: {type(e).__name__}: {e}")

    ok = os.path.exists(destination) and os.path.getsize(destination) > 0
    print(f"[download_tg_file] FINAL result={ok}")
    return ok

# =========================================================
# ПРОВЕРКА ПРИ СТАРТЕ
# =========================================================

async def check_vk_proxy_at_startup():
    proxy_url = get_vk_proxy_url()
    msg_lines = ["<b>Проверка при старте:</b>"]
    if not proxy_url:
        msg_lines.append("Прокси НЕ задан.")
    else:
        msg_lines.append(f"Прокси: <code>{html.escape(proxy_url)}</code>")
    ff_ok = bool(_FFMPEG_BIN and (os.path.exists(_FFMPEG_BIN) or shutil.which("ffmpeg")))
    fp_ok = bool(_FFPROBE_BIN and (os.path.exists(_FFPROBE_BIN) or shutil.which("ffprobe")))
    vk_c_cnt = len(parse_netscape_cookies(get_vk_cookies_raw()))
    msg_lines.append(f"ffmpeg: <b>{'OK' if ff_ok else 'НЕТ'}</b>")
    msg_lines.append(f"ffprobe: <b>{'OK' if fp_ok else 'НЕТ'}</b>")
    msg_lines.append(f"PySocks: <b>{'OK' if _PYSOCKS_AVAILABLE else 'НЕТ'}</b>")
    msg_lines.append(f"cookies.txt (YT): <b>{'OK' if os.path.exists('cookies.txt') else 'НЕТ'}</b>")
    msg_lines.append(f"VK_TOKEN: <b>{'OK' if VK_TOKEN else 'НЕТ'}</b> | VK_COOKIES: <b>{vk_c_cnt} шт.</b>")
    msg_lines.append(f"POT provider: <b>{'OK' if POT_PROVIDER_URL else 'НЕТ'}</b>")
    try:
        await bot.send_message(ADMIN_ID, "\n".join(msg_lines), parse_mode="HTML")
    except Exception:
        pass

# =========================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# =========================================================

def apply_spintax(text: str) -> str:
    pattern = r'\{([^{}]+)\}'
    while re.search(pattern, text):
        text = re.sub(pattern, lambda m: random.choice(m.group(1).split('|')), text)
    return text


def get_bot_handle() -> str:
    if not BOT_USERNAME:
        return ""
    return f"@{BOT_USERNAME.lstrip('@')}"


def normalize_phone_number(raw_str: str) -> Optional[str]:
    digits = re.sub(r'[^\d]', '', raw_str)
    if not digits:
        return None
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    elif len(digits) == 11 and digits.startswith("80"):
        digits = "375" + digits[2:]
    if 7 <= len(digits) <= 15:
        return digits
    return None


def normalize_surname_stem(surname: str) -> str:
    s = surname.strip().lower()
    suffixes = ['ова', 'ева', 'ина', 'ына', 'ская', 'цкая', 'ая', 'яя', 'ов', 'ев', 'ин', 'ын', 'ский', 'цкий', 'ий', 'ый']
    for suffix in suffixes:
        if s.endswith(suffix) and len(s) > len(suffix) + 2:
            return s[:-len(suffix)]
    return s


async def fetch_telegram_login_code(client) -> Optional[tuple[str, str]]:
    try:
        msgs = await client.get_messages(777000, limit=3)
        for m in msgs:
            if not m or not m.text:
                continue
            match = re.search(r'\b(\d{5,6})\b', m.text)
            if match:
                msg_time = m.date.timestamp() if m.date else 0
                now = datetime.now().timestamp()
                if (now - msg_time) < 300:
                    return match.group(1), m.text
        return None
    except Exception as e:
        print(f"Ошибка получения кода 777000: {e}")
        return None

# =========================================================
# БАЗА ДАННЫХ И ОБЩИЙ ПУЛ
# =========================================================

def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS user_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER NOT NULL,
                phone TEXT NOT NULL,
                session_string TEXT NOT NULL,
                last_mailed_at TIMESTAMP,
                first_name TEXT,
                last_name TEXT,
                username TEXT,
                status_emoji TEXT DEFAULT '[OK]',
                is_shared INTEGER DEFAULT 1,
                last_used_at TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS allowed_users (
                user_id INTEGER PRIMARY KEY,
                status TEXT DEFAULT 'pending',
                access_source TEXT DEFAULT 'manual',
                full_name TEXT DEFAULT '',
                username TEXT DEFAULT '',
                last_active_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS mailings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                account_phone TEXT NOT NULL,
                status TEXT NOT NULL,
                total_targets INTEGER NOT NULL,
                success_count INTEGER DEFAULT 0,
                failed_count INTEGER DEFAULT 0,
                text_preview TEXT,
                started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                ended_at TIMESTAMP,
                targets_json TEXT,
                current_index INTEGER DEFAULT 0,
                media_ids_json TEXT,
                mail_text TEXT,
                auto_rotate INTEGER DEFAULT 0
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS bot_settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS action_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                user_display TEXT,
                action_type TEXT NOT NULL,
                account_label TEXT,
                target TEXT,
                details TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        cursor.execute("PRAGMA table_info(user_accounts)")
        acc_cols = [c[1] for c in cursor.fetchall()]
        if 'status_emoji' not in acc_cols:
            cursor.execute("ALTER TABLE user_accounts ADD COLUMN status_emoji TEXT DEFAULT '[OK]'")
        if 'is_shared' not in acc_cols:
            cursor.execute("ALTER TABLE user_accounts ADD COLUMN is_shared INTEGER DEFAULT 1")
            cursor.execute("UPDATE user_accounts SET is_shared = 1 WHERE is_shared IS NULL")
        if 'last_used_at' not in acc_cols:
            cursor.execute("ALTER TABLE user_accounts ADD COLUMN last_used_at TIMESTAMP")

        cursor.execute("PRAGMA table_info(allowed_users)")
        usr_cols = [c[1] for c in cursor.fetchall()]
        if 'access_source' not in usr_cols:
            cursor.execute("ALTER TABLE allowed_users ADD COLUMN access_source TEXT DEFAULT 'manual'")
        if 'full_name' not in usr_cols:
            cursor.execute("ALTER TABLE allowed_users ADD COLUMN full_name TEXT DEFAULT ''")
        if 'username' not in usr_cols:
            cursor.execute("ALTER TABLE allowed_users ADD COLUMN username TEXT DEFAULT ''")
        if 'last_active_at' not in usr_cols:
            cursor.execute("ALTER TABLE allowed_users ADD COLUMN last_active_at TIMESTAMP")

        cursor.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('admin_notify', '1')")
        cursor.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('vk_auth_mode', 'auto')")
        cursor.execute("INSERT OR IGNORE INTO bot_settings (key, value) VALUES ('vk_cookies', '')")
        conn.commit()


def format_datetime(dt_str: Optional[str]) -> str:
    if not dt_str:
        return "Никогда"
    try:
        dt = datetime.strptime(dt_str, "%Y-%m-%d %H:%M:%S")
        return dt.strftime("%d.%m.%Y %H:%M")
    except Exception:
        return dt_str


def format_account_display_name(phone: str, first_name: Optional[str] = None, last_name: Optional[str] = None, username: Optional[str] = None, emoji: Optional[str] = None) -> str:
    name_parts = [p for p in [first_name, last_name] if p]
    full_name = " ".join(name_parts).strip()
    name_str = ""
    if full_name and username:
        name_str = f"({full_name} | @{username})"
    elif full_name:
        name_str = f"({full_name})"
    elif username:
        name_str = f"(@{username})"
    prefix = f"{emoji} " if emoji else ""
    return f"{prefix}{phone} {name_str}".strip()


def format_tg_user_short(user_id: int, full_name: Optional[str] = None, username: Optional[str] = None) -> str:
    fn = (full_name or "").strip()
    un = (username or "").strip().lstrip("@")
    if fn and un:
        return f"{fn} (@{un})"
    elif fn:
        return f"{fn} (ID:{user_id})"
    elif un:
        return f"@{un} (ID:{user_id})"
    return f"ID {user_id}"


def get_bot_setting(key: str, default: str = "") -> str:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT value FROM bot_settings WHERE key = ?", (key,))
        row = cursor.fetchone()
        return row[0] if row and row[0] is not None else default


def set_bot_setting(key: str, value: str):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO bot_settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """, (key, value))
        conn.commit()


def is_admin_notify_enabled() -> bool:
    return get_bot_setting("admin_notify", "1") == "1"


def log_action_to_db(user_id: int, user_display: str, action_type: str, account_label: str = "", target: str = "", details: str = ""):
    try:
        with sqlite3.connect(DB_PATH) as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO action_logs (user_id, user_display, action_type, account_label, target, details)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (user_id, user_display[:120], action_type[:80], account_label[:120], target[:250], details[:300]))
            conn.commit()
    except Exception as e:
        print(f"[log_action_to_db] {e}")


def get_recent_action_logs(limit: int = 50, offset: int = 0):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, user_id, user_display, action_type, account_label, target, details, created_at
            FROM action_logs
            ORDER BY id DESC LIMIT ? OFFSET ?
        """, (limit, offset))
        return cursor.fetchall()


def count_action_logs() -> int:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM action_logs")
        return cursor.fetchone()[0]


def upsert_user_profile(user_id: int, full_name: Optional[str] = None, username: Optional[str] = None):
    if not user_id:
        return
    fn = (full_name or "").strip()
    un = (username or "").strip().lstrip("@")
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT status, full_name, username FROM allowed_users WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        if row:
            new_fn = fn if fn else (row[1] or "")
            new_un = un if un else (row[2] or "")
            cursor.execute("""
                UPDATE allowed_users
                SET full_name = ?, username = ?, last_active_at = CURRENT_TIMESTAMP
                WHERE user_id = ?
            """, (new_fn, new_un, user_id))
        else:
            if user_id == ADMIN_ID:
                cursor.execute("""
                    INSERT INTO allowed_users (user_id, status, access_source, full_name, username, last_active_at)
                    VALUES (?, 'approved', 'manual', ?, ?, CURRENT_TIMESTAMP)
                """, (user_id, fn, un))
        conn.commit()


async def notify_admin(
    actor: Union[types.User, int],
    action_title: str,
    target: str = "",
    account_label: str = "",
    details: str = "",
    acc_id: Optional[int] = None
):
    if isinstance(actor, int):
        uid = actor
        u_rec = get_user_record_admin(uid)
        u_name = u_rec[3] if u_rec else ""
        u_username = u_rec[4] if u_rec else ""
    else:
        uid = actor.id
        u_name = actor.full_name or ""
        u_username = actor.username or ""
        upsert_user_profile(uid, u_name, u_username)

    user_disp = format_tg_user_short(uid, u_name, u_username)
    log_action_to_db(uid, user_disp, action_title, account_label=account_label, target=target, details=details)

    if not is_admin_notify_enabled():
        return

    role_tag = " (Главный админ)" if uid == ADMIN_ID else ""
    lines = [
        f"<b>Уведомление: {html.escape(action_title)}</b>",
        f"Пользователь: <b>{html.escape(user_disp)}</b>{role_tag}",
        f"ID: <code>{uid}</code>"
    ]
    if account_label:
        lines.append(f"Аккаунт пула: <code>{html.escape(account_label)}</code>")
    if target:
        lines.append(f"Цель / Ссылка: <code>{html.escape(target[:220])}</code>")
    if details:
        lines.append(f"Детали: {html.escape(details[:300])}")

    kb_rows = []
    row_btns = []
    if uid != ADMIN_ID:
        row_btns.append(InlineKeyboardButton(text="Профиль юзера", callback_data=f"adm_user:{uid}"))
    if acc_id and acc_id > 0:
        row_btns.append(InlineKeyboardButton(text="Аккаунт пула", callback_data=f"adm_acc:{acc_id}"))
    if row_btns:
        kb_rows.append(row_btns)
    kb_rows.append([InlineKeyboardButton(text="Скрыть", callback_data="menu:close")])

    try:
        await bot.send_message(
            ADMIN_ID,
            "\n".join(lines),
            reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows),
            parse_mode="HTML",
            disable_web_page_preview=True
        )
    except Exception as e:
        print(f"[notify_admin error] {e}")


def update_account_status_in_db(acc_id: int, emoji: str):
    if acc_id == 0:
        return
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("UPDATE user_accounts SET status_emoji = ? WHERE id = ?", (emoji, acc_id))
        conn.commit()


def update_account_last_used(acc_id: int):
    if not acc_id or acc_id == 0:
        return
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("UPDATE user_accounts SET last_used_at = CURRENT_TIMESTAMP WHERE id = ?", (acc_id,))
        conn.commit()


def create_mailing_record(user_id: int, account_phone: str, targets: List[str], mail_text: str, media_ids: List[int], auto_rotate: int = 0) -> int:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO mailings (
                user_id, account_phone, status, total_targets, text_preview, 
                targets_json, media_ids_json, mail_text, auto_rotate
            ) VALUES (?, ?, 'running', ?, ?, ?, ?, ?, ?)
        """, (
            user_id, account_phone, len(targets), mail_text[:100],
            json.dumps(targets), json.dumps(media_ids), mail_text, auto_rotate
        ))
        conn.commit()
        return cursor.lastrowid


def update_mailing_progress(mailing_id: int, success: int, failed: int, current_index: int, status: str = 'running', account_phone: Optional[str] = None):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        if account_phone:
            cursor.execute("""
                UPDATE mailings
                SET success_count = ?, failed_count = ?, current_index = ?, status = ?, account_phone = ?
                WHERE id = ?
            """, (success, failed, current_index, status, account_phone, mailing_id))
        else:
            cursor.execute("""
                UPDATE mailings
                SET success_count = ?, failed_count = ?, current_index = ?, status = ?
                WHERE id = ?
            """, (success, failed, current_index, status, mailing_id))
        conn.commit()


def finish_mailing_record(mailing_id: int, success: int, failed: int, status: str):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE mailings
            SET success_count = ?, failed_count = ?, status = ?, ended_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (success, failed, status, mailing_id))
        conn.commit()


def delete_mailing_record(mailing_id: int, user_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM mailings WHERE id = ? AND user_id = ?", (mailing_id, user_id))
        conn.commit()


def clear_user_mailings(user_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM mailings WHERE user_id = ?", (user_id,))
        conn.commit()


def get_user_mailings(user_id: int, limit: int = 20):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, account_phone, status, total_targets, success_count, failed_count, text_preview, started_at, ended_at
            FROM mailings WHERE user_id = ?
            ORDER BY id DESC LIMIT ?
        """, (user_id, limit))
        return cursor.fetchall()


def get_mailing_by_id(mailing_id: int, user_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, account_phone, status, total_targets, success_count, failed_count, text_preview, started_at, ended_at, targets_json, current_index, media_ids_json, mail_text, auto_rotate
            FROM mailings WHERE id = ? AND user_id = ?
        """, (mailing_id, user_id))
        return cursor.fetchone()


async def auto_clean_temp_files():
    while True:
        try:
            await asyncio.sleep(600)
            now = datetime.now().timestamp()
            if os.path.exists(TEMP_PHOTOS_DIR):
                for filename in os.listdir(TEMP_PHOTOS_DIR):
                    filepath = os.path.join(TEMP_PHOTOS_DIR, filename)
                    if os.path.isfile(filepath):
                        if now - os.path.getmtime(filepath) > 3600:
                            try:
                                os.remove(filepath)
                            except Exception:
                                pass
        except Exception:
            pass


def get_user_access_status(user_id: int) -> str:
    if user_id == ADMIN_ID:
        return "approved"
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT status FROM allowed_users WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        return row[0] if row else "not_requested"


def set_user_access_status(
    user_id: int,
    status: str,
    access_source: Optional[str] = None,
    full_name: Optional[str] = None,
    username: Optional[str] = None,
    preserve_manual: bool = False
):
    fn = (full_name or "").strip()
    un = (username or "").strip().lstrip("@")
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT status, access_source, full_name, username FROM allowed_users WHERE user_id = ?", (user_id,))
        existing = cursor.fetchone()
        if existing:
            cur_status, cur_source, cur_fn, cur_un = existing
            if preserve_manual and cur_status == "approved" and cur_source == "manual":
                new_source = "manual"
            else:
                new_source = access_source if access_source is not None else (cur_source or "manual")
            new_fn = fn if fn else (cur_fn or "")
            new_un = un if un else (cur_un or "")
            cursor.execute("""
                UPDATE allowed_users
                SET status = ?, access_source = ?, full_name = ?, username = ?
                WHERE user_id = ?
            """, (status, new_source, new_fn, new_un, user_id))
        else:
            new_source = access_source if access_source is not None else "manual"
            cursor.execute("""
                INSERT INTO allowed_users (user_id, status, access_source, full_name, username, last_active_at)
                VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """, (user_id, status, new_source, fn, un))
        conn.commit()


def get_all_managed_users():
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT u.user_id, u.status, COALESCE(u.access_source, 'manual'),
                   COALESCE(u.full_name, ''), COALESCE(u.username, ''),
                   u.created_at, u.last_active_at,
                   (SELECT COUNT(*) FROM user_accounts a WHERE a.owner_id = u.user_id) AS acc_count
            FROM allowed_users u
            WHERE u.user_id != ?
            ORDER BY u.last_active_at DESC, u.created_at DESC
        """, (ADMIN_ID,))
        return cursor.fetchall()


def get_user_record_admin(user_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT u.user_id, u.status, COALESCE(u.access_source, 'manual'),
                   COALESCE(u.full_name, ''), COALESCE(u.username, ''),
                   u.created_at, u.last_active_at,
                   (SELECT COUNT(*) FROM user_accounts a WHERE a.owner_id = u.user_id) AS acc_count
            FROM allowed_users u
            WHERE u.user_id = ?
        """, (user_id,))
        return cursor.fetchone()


def search_users_admin(query: str):
    q = f"%{query.strip().lstrip('@')}%"
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT u.user_id, u.status, COALESCE(u.access_source, 'manual'),
                   COALESCE(u.full_name, ''), COALESCE(u.username, ''),
                   u.created_at, u.last_active_at,
                   (SELECT COUNT(*) FROM user_accounts a WHERE a.owner_id = u.user_id) AS acc_count
            FROM allowed_users u
            WHERE u.user_id != ?
              AND (CAST(u.user_id AS TEXT) LIKE ? OR LOWER(COALESCE(u.full_name, '')) LIKE LOWER(?) OR LOWER(COALESCE(u.username, '')) LIKE LOWER(?))
            ORDER BY u.last_active_at DESC
            LIMIT 25
        """, (ADMIN_ID, q, q, q))
        return cursor.fetchall()


def add_account_to_db(owner_id: int, phone: str, session_string: str, first_name: str = "", last_name: str = "", username: str = "", is_shared: int = 1) -> int:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO user_accounts (owner_id, phone, session_string, first_name, last_name, username, is_shared) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (owner_id, phone, session_string, first_name or "", last_name or "", username or "", is_shared)
        )
        conn.commit()
        return cursor.lastrowid


def update_account_profile_info(acc_id: int, first_name: str, last_name: str, username: str):
    if acc_id == 0:
        return
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE user_accounts
            SET first_name = ?, last_name = ?, username = ?
            WHERE id = ?
        """, (first_name or "", last_name or "", username or "", acc_id))
        conn.commit()


def update_account_last_mailed(acc_id: int):
    if acc_id == 0:
        return
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("UPDATE user_accounts SET last_mailed_at = CURRENT_TIMESTAMP WHERE id = ?", (acc_id,))
        conn.commit()


def count_user_accounts(owner_id: int) -> int:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        if owner_id == ADMIN_ID:
            cursor.execute("SELECT COUNT(*) FROM user_accounts")
        else:
            cursor.execute("SELECT COUNT(*) FROM user_accounts WHERE owner_id = ?", (owner_id,))
        return cursor.fetchone()[0]


def get_user_accounts(owner_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        if owner_id == ADMIN_ID:
            cursor.execute("SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username, status_emoji FROM user_accounts ORDER BY id DESC")
        else:
            cursor.execute("SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username, status_emoji FROM user_accounts WHERE owner_id = ? ORDER BY id DESC", (owner_id,))
        return cursor.fetchall()


def get_accounts_by_owner(owner_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username, status_emoji, COALESCE(is_shared, 1), last_used_at, created_at
            FROM user_accounts WHERE owner_id = ? ORDER BY id DESC
        """, (owner_id,))
        return cursor.fetchall()


def delete_user_accounts_by_owner(owner_id: int) -> int:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM user_accounts WHERE owner_id = ?", (owner_id,))
        cnt = cursor.fetchone()[0]
        cursor.execute("DELETE FROM user_accounts WHERE owner_id = ?", (owner_id,))
        conn.commit()
        return cnt


def get_all_pool_accounts():
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT a.id, a.owner_id, a.phone, a.session_string, a.last_mailed_at,
                   a.first_name, a.last_name, a.username, a.status_emoji,
                   COALESCE(a.is_shared, 1), a.last_used_at, a.created_at,
                   COALESCE(u.full_name, ''), COALESCE(u.username, '')
            FROM user_accounts a
            LEFT JOIN allowed_users u ON u.user_id = a.owner_id
            ORDER BY CASE a.status_emoji WHEN '[OK]' THEN 0 WHEN '[WARN]' THEN 1 ELSE 2 END, a.id DESC
        """)
        return cursor.fetchall()


def get_pool_account_by_id_admin(acc_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT a.id, a.owner_id, a.phone, a.session_string, a.last_mailed_at,
                   a.first_name, a.last_name, a.username, a.status_emoji,
                   COALESCE(a.is_shared, 1), a.last_used_at, a.created_at,
                   COALESCE(u.full_name, ''), COALESCE(u.username, '')
            FROM user_accounts a
            LEFT JOIN allowed_users u ON u.user_id = a.owner_id
            WHERE a.id = ?
        """, (acc_id,))
        return cursor.fetchone()


def toggle_account_shared_db(acc_id: int) -> int:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COALESCE(is_shared, 1) FROM user_accounts WHERE id = ?", (acc_id,))
        row = cursor.fetchone()
        if not row:
            return 1
        new_val = 0 if row[0] == 1 else 1
        cursor.execute("UPDATE user_accounts SET is_shared = ? WHERE id = ?", (new_val, acc_id))
        conn.commit()
        return new_val


def get_shared_pool_accounts(preferred_owner_id: Optional[int] = None):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username, status_emoji, owner_id, COALESCE(is_shared, 1), last_used_at
            FROM user_accounts
            WHERE (owner_id = ? OR COALESCE(is_shared, 1) = 1)
            ORDER BY
                CASE WHEN status_emoji = '[ERR]' THEN 2 WHEN status_emoji = '[WARN]' THEN 1 ELSE 0 END ASC,
                CASE WHEN owner_id = ? THEN 0 ELSE 1 END ASC,
                COALESCE(last_used_at, '1970-01-01 00:00:00') ASC,
                id DESC
        """, (preferred_owner_id or 0, preferred_owner_id or 0))
        return cursor.fetchall()


def get_account_by_id(acc_id: int, owner_id: int):
    if acc_id == 0 and SYSTEM_SESSION_ENV:
        return (0, "Системный аккаунт", SYSTEM_SESSION_ENV, None, "System", "Account", "", "[OK]")
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        if owner_id == ADMIN_ID:
            cursor.execute("SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username, status_emoji FROM user_accounts WHERE id = ?", (acc_id,))
        else:
            cursor.execute("SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username, status_emoji FROM user_accounts WHERE id = ? AND owner_id = ?", (acc_id, owner_id))
        return cursor.fetchone()


def delete_account_from_db(acc_id: int, owner_id: int):
    if acc_id == 0:
        return
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        if owner_id == ADMIN_ID:
            cursor.execute("DELETE FROM user_accounts WHERE id = ?", (acc_id,))
        else:
            cursor.execute("DELETE FROM user_accounts WHERE id = ? AND owner_id = ?", (acc_id, owner_id))
        conn.commit()


async def _connect_telethon_with_fallback(session_str: str) -> Optional[TelegramClient]:
    proxy = get_random_proxy()
    if proxy:
        client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=proxy, timeout=6, connection_retries=1)
        try:
            await client.connect()
            return client
        except Exception:
            try:
                await client.disconnect()
            except Exception:
                pass
    client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=None, timeout=10, connection_retries=2)
    try:
        await client.connect()
        return client
    except Exception:
        try:
            await client.disconnect()
        except Exception:
            pass
    return None


async def get_parser_client_with_info(owner_id: int):
    if SYSTEM_SESSION_ENV:
        client = await _connect_telethon_with_fallback(SYSTEM_SESSION_ENV)
        if client:
            try:
                if await client.is_user_authorized():
                    me = await client.get_me()
                    if me and not getattr(me, 'bot', False):
                        label = format_account_display_name("Системный", getattr(me, 'first_name', ''), getattr(me, 'last_name', ''), getattr(me, 'username', ''))
                        return client, True, {'id': 0, 'phone': 'Системный аккаунт', 'label': label, 'owner_id': ADMIN_ID}
                await client.disconnect()
            except Exception:
                try:
                    await client.disconnect()
                except Exception:
                    pass

    pool_rows = get_shared_pool_accounts(preferred_owner_id=owner_id)
    for row in pool_rows:
        acc_id, phone, session_str, _, first_name, last_name, username, status_emoji, acc_owner_id, is_shared, _ = row
        client = await _connect_telethon_with_fallback(session_str)
        if not client:
            continue
        try:
            if await client.is_user_authorized():
                me = await client.get_me()
                if me and not getattr(me, 'bot', False):
                    fn = getattr(me, 'first_name', '') or first_name or ""
                    ln = getattr(me, 'last_name', '') or last_name or ""
                    un = getattr(me, 'username', '') or username or ""
                    update_account_profile_info(acc_id, fn, ln, un)
                    update_account_last_used(acc_id)
                    if status_emoji == '[ERR]':
                        update_account_status_in_db(acc_id, '[OK]')
                    label = format_account_display_name(phone, fn, ln, un)
                    return client, True, {'id': acc_id, 'phone': phone, 'label': label, 'owner_id': acc_owner_id}
            else:
                update_account_status_in_db(acc_id, '[ERR]')
            await client.disconnect()
        except Exception:
            try:
                await client.disconnect()
            except Exception:
                pass
    return None, False, None


async def get_parser_client(owner_id: int):
    client, should_disconnect, _ = await get_parser_client_with_info(owner_id)
    return client, should_disconnect


# =========================================================
# VK: ПАРСЕР ДРУЗЕЙ (ТОКЕН + NETSCAPE КУКИ)
# =========================================================

VK_WEB_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
VK_WEB_TOKEN_CACHE: Dict[str, Union[str, int, float, None]] = {
    "token": None,
    "expires_at": 0.0,
    "cookies_hash": "",
    "user_id": None,
}
VK_TOKEN_DEAD_CODES = {4, 5, 10, 15, 17, 18, 27, 28, 29, 1114, 1116, 1117, 3610}


def get_vk_auth_mode() -> str:
    mode = get_bot_setting("vk_auth_mode", "auto")
    return mode if mode in ("auto", "token", "cookies") else "auto"


def get_vk_cookies_raw() -> str:
    db_cookies = get_bot_setting("vk_cookies", "").strip()
    if db_cookies:
        return db_cookies
    if VK_COOKIES_ENV and VK_COOKIES_ENV.strip():
        return VK_COOKIES_ENV.strip()
    if os.path.exists("vk_cookies.txt"):
        try:
            with open("vk_cookies.txt", "r", encoding="utf-8", errors="ignore") as f:
                return f.read().strip()
        except Exception:
            pass
    return ""


def parse_netscape_cookies(raw_text: str) -> List[tuple]:
    if not raw_text:
        return []
    parsed = []
    seen = set()
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        elif line.startswith("#"):
            continue

        parts = line.split("\t") if "\t" in line else line.split(None, 6)
        if len(parts) < 7:
            continue

        domain = parts[0].strip()
        path = parts[2].strip() or "/"
        name = parts[5].strip()
        value = parts[6].strip()
        if not domain or not name:
            continue

        key = (domain.lower(), name)
        if key not in seen:
            seen.add(key)
            parsed.append((domain, path, name, value))
    return parsed


def has_vk_credentials() -> bool:
    mode = get_vk_auth_mode()
    has_token = bool(VK_TOKEN and VK_TOKEN.strip().strip('"').strip("'"))
    has_cookies = len(parse_netscape_cookies(get_vk_cookies_raw())) > 0
    if mode == "token":
        return has_token
    if mode == "cookies":
        return has_cookies
    return has_token or has_cookies


def build_vk_cookie_jar(raw_text: Optional[str] = None) -> tuple[aiohttp.CookieJar, int]:
    if raw_text is None:
        raw_text = get_vk_cookies_raw()
    entries = parse_netscape_cookies(raw_text)
    jar = aiohttp.CookieJar(unsafe=True)
    if not entries:
        return jar, 0

    existing_keys = {(d.lower(), n) for d, _, n, _ in entries}
    expanded = list(entries)
    for domain, path, name, value in entries:
        d_low = domain.lower()
        if d_low.endswith("vk.ru"):
            alt = domain[:-5] + "vk.com"
            if (alt.lower(), name) not in existing_keys:
                expanded.append((alt, path, name, value))
                existing_keys.add((alt.lower(), name))
        elif d_low.endswith("vk.com"):
            alt = domain[:-6] + "vk.ru"
            if (alt.lower(), name) not in existing_keys:
                expanded.append((alt, path, name, value))
                existing_keys.add((alt.lower(), name))

    for domain, path, name, value in expanded:
        host = domain.lstrip(".")
        if not host:
            continue
        try:
            sc = SimpleCookie()
            sc[name] = value
            sc[name]["domain"] = domain
            sc[name]["path"] = path
            jar.update_cookies(sc, response_url=URL(f"https://{host}/"))
        except Exception:
            pass
    return jar, len(entries)


async def fetch_vk_web_token_from_cookies(session: aiohttp.ClientSession, raw_cookies: str, force_refresh: bool = False) -> tuple[Optional[str], str]:
    c_hash = hashlib.sha256(raw_cookies.encode("utf-8", errors="ignore")).hexdigest()
    now_ts = datetime.now().timestamp()
    if (
        not force_refresh
        and VK_WEB_TOKEN_CACHE["token"]
        and VK_WEB_TOKEN_CACHE["cookies_hash"] == c_hash
        and float(VK_WEB_TOKEN_CACHE["expires_at"] or 0) > now_ts + 60
    ):
        return str(VK_WEB_TOKEN_CACHE["token"]), ""

    attempts = [
        ("https://login.vk.ru/?act=web_token", "https://vk.ru", "6287487"),
        ("https://login.vk.com/?act=web_token", "https://vk.com", "6287487"),
        ("https://login.vk.ru/?act=web_token", "https://vk.ru", "7913379"),
        ("https://login.vk.com/?act=web_token", "https://vk.com", "7913379"),
    ]
    last_err = "Не удалось получить web_token по кукам."
    for url, origin, app_id in attempts:
        headers = {
            "User-Agent": VK_WEB_UA,
            "Origin": origin,
            "Referer": f"{origin}/",
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json, text/plain, */*",
        }
        try:
            async with session.post(url, data={"version": "1", "app_id": app_id}, headers=headers, timeout=15) as resp:
                txt = await resp.text()
                try:
                    data = json.loads(txt)
                except Exception:
                    last_err = f"HTTP {resp.status} (не JSON)"
                    continue
                if data.get("type") == "okay" and isinstance(data.get("data"), dict):
                    token = data["data"].get("access_token")
                    if token:
                        expires = float(data["data"].get("expires") or (now_ts + 1800))
                        VK_WEB_TOKEN_CACHE["token"] = token
                        VK_WEB_TOKEN_CACHE["expires_at"] = expires
                        VK_WEB_TOKEN_CACHE["cookies_hash"] = c_hash
                        VK_WEB_TOKEN_CACHE["user_id"] = data["data"].get("user_id")
                        return token, ""
                err_info = data.get("error_info") or data.get("type") or "unauthorized"
                last_err = f"VK web_token: {err_info}"
        except Exception as e:
            last_err = f"Ошибка сети web_token: {e}"
    return None, last_err


def _make_vk_aiohttp_session(use_cookies: bool = False) -> tuple[aiohttp.ClientSession, Optional[str]]:
    proxy_url = get_vk_proxy_url()
    if proxy_url:
        try:
            connector = ProxyConnector.from_url(proxy_url)
        except Exception as e:
            raise RuntimeError(f"Ошибка коннектора прокси: {e}")
    else:
        connector = aiohttp.TCPConnector(ssl=False)

    if use_cookies:
        jar, cnt = build_vk_cookie_jar()
        if cnt == 0:
            raise RuntimeError("Куки VK не найдены или пусты.")
        return aiohttp.ClientSession(connector=connector, cookie_jar=jar, headers={"User-Agent": VK_WEB_UA}), None
    return aiohttp.ClientSession(connector=connector, headers={"User-Agent": VK_WEB_UA}), None


def extract_vk_candidates(target_raw: str) -> List[str]:
    s = target_raw.strip()
    q_match = re.search(r'[?&](?:id|uid|sel|peer)=([0-9]+)', s, re.IGNORECASE)
    if q_match:
        uid = q_match.group(1)
        return [uid, f"id{uid}"]
    m_match = re.search(r'(?:wall|photo|video|audio|album|story|clip)([0-9]+)_[0-9]+', s, re.IGNORECASE)
    if m_match:
        uid = m_match.group(1)
        return [uid, f"id{uid}"]
    s = re.sub(r'^(?:[a-zA-Z0-9]+://)?(?:[a-zA-Z0-9-]+\.)*(?:vk\.com|vk\.ru|vk\.me|vkontakte\.ru)/', '', s, flags=re.IGNORECASE)
    s = s.lstrip('@').strip('/')
    s = s.split('?')[0].split('#')[0].strip()
    p_match = re.match(r'^(?:id|write|sel|fan|gifts|friends|wall|audios|videos|albums|tag|app|user)([0-9]+)$', s, re.IGNORECASE)
    if p_match:
        uid = p_match.group(1)
        return [uid, f"id{uid}"]
    if s.isdigit():
        return [s, f"id{s}"]
    if s:
        return [s]
    return []


def extract_vk_ids_from_raw_text(raw_text: str) -> List[str]:
    extracted = []
    for line in raw_text.splitlines():
        line = line.strip()
        if not line:
            continue
        vk_urls = re.findall(r'(?:vk\.com|vk\.ru|vk\.me)\/([a-zA-Z0-9_\.]+)', line, re.IGNORECASE)
        if vk_urls:
            for u in vk_urls:
                u_clean = u.split('?')[0].split('#')[0].strip()
                if u_clean:
                    if u_clean.lower().startswith('id') and u_clean[2:].isdigit():
                        extracted.append(u_clean[2:])
                    else:
                        extracted.append(u_clean)
            continue
        id_matches = re.findall(r'\bid(\d{3,12})\b', line, re.IGNORECASE)
        if id_matches:
            extracted.extend(id_matches)
            continue
        digits_matches = re.findall(r'\b(\d{5,12})\b', line)
        if digits_matches:
            extracted.extend(digits_matches)
            continue
        parts = re.split(r'[\s|;,\t]+', line)
        for part in parts:
            p_clean = part.strip().lstrip('@')
            if p_clean and re.match(r'^[a-zA-Z0-9_\.]{3,32}$', p_clean):
                if p_clean.lower().startswith('id') and p_clean[2:].isdigit():
                    extracted.append(p_clean[2:])
                else:
                    extracted.append(p_clean)
                break
    return list(dict.fromkeys([x for x in extracted if x]))


async def fetch_vk_user_details_via_execute(session, token: str, user_ids_chunk: List[Union[int, str]], api_domain: str = "api.vk.com") -> List[dict]:
    code = f"""
    var ids = {json.dumps(user_ids_chunk)};
    var i = 0;
    var res = [];
    while (i < ids.length) {{
        var u = API.users.get({{"user_id": ids[i], "fields": "counters,can_write_private_message,last_seen,first_name,last_name", "lang": "ru"}});
        if (u.length > 0) {{
            res.push(u[0]);
        }}
        i = i + 1;
    }}
    return res;
    """
    params = {'code': code, 'access_token': token, 'v': '5.131', 'lang': 'ru'}
    for attempt in range(3):
        try:
            async with session.post(f'https://{api_domain}/method/execute', data=params, timeout=25) as resp:
                data = await resp.json()
                if 'error' in data:
                    err = data['error']
                    print(f"[VK execute error] code={err.get('error_code')} msg={err.get('error_msg')}")
                    return []
                return data.get('response', []) or []
        except Exception as e:
            print(f"[VK execute attempt {attempt+1}] {type(e).__name__}: {e}")
            await asyncio.sleep(1.0)
    return []


def _parse_vk_html_online_recent(page_html: str) -> bool:
    low = page_html.lower()
    if re.search(r'>\s*online\s*<|>\s*онлайн\s*<|"online"\s*:\s*1|class="[^"]*online[^"]*"', low):
        return True
    m = re.search(r'(?:заходил[аи]?|был[аи]? в сети)\s*(\d+)\s*(?:мин|минут)', low)
    if m and int(m.group(1)) <= 15:
        return True
    if "только что" in low or "минуту назад" in low:
        return True
    return False


async def _fetch_vk_profile_html_fallback(session: aiohttp.ClientSession, cand: str, base_host: str = "m.vk.ru") -> Optional[dict]:
    slug = f"id{cand}" if str(cand).isdigit() else str(cand).lstrip("@")
    url = f"https://{base_host}/{slug}"
    try:
        async with session.get(url, timeout=15, allow_redirects=True) as resp:
            if resp.status != 200:
                return None
            page_html = await resp.text()
    except Exception:
        return None

    low = page_html.lower()
    if "login.vk." in str(resp.url).lower() or "act=security_check" in str(resp.url).lower():
        return None

    uid = None
    for pat in (
        r'friends\?id=(\d+)',
        r'data-owner-id="(\d+)"',
        r'"user_id"\s*:\s*(\d+)',
        r'id(\d+)\?act=',
        r'wall(\d+)_',
    ):
        m = re.search(pat, page_html)
        if m:
            uid = int(m.group(1))
            break
    if not uid and str(cand).isdigit():
        uid = int(cand)
    if not uid:
        return None

    title_m = re.search(r'<title>([^<]+)</title>', page_html, re.IGNORECASE)
    raw_name = html.unescape(title_m.group(1)).strip() if title_m else f"id{uid}"
    raw_name = re.sub(r'\s*\|\s*(?:ВКонтакте|VK).*$', '', raw_name, flags=re.IGNORECASE).strip()
    name_parts = raw_name.split(None, 1)
    first_name = name_parts[0] if name_parts else raw_name
    last_name = name_parts[1] if len(name_parts) > 1 else ""

    friends_cnt = 0
    for fpat in (
        r'friends\?id=\d+[^>]*>.*?(\d+)\s*(?:друз|друг|friend)',
        r'Друзья\s*</span>\s*<[^>]+>\s*(\d+)',
        r'(\d+)\s*(?:друз|друзей|друга)',
    ):
        fm = re.search(fpat, page_html, re.IGNORECASE | re.DOTALL)
        if fm:
            friends_cnt = int(fm.group(1))
            break

    pms_open = 1 if ("написать сообщение" in low or "mail?act=show" in low or ("write" in low and "im?sel=" in low)) else 0
    is_recent = _parse_vk_html_online_recent(page_html)
    last_seen_ts = int(datetime.now().timestamp()) if is_recent else 0

    return {
        "id": uid,
        "first_name": first_name,
        "last_name": last_name,
        "can_write_private_message": pms_open,
        "counters": {"friends": friends_cnt},
        "last_seen": {"time": last_seen_ts},
    }


async def _fetch_vk_friend_ids_html_fallback(session: aiohttp.ClientSession, target_id: int) -> List[int]:
    try:
        headers = {
            "User-Agent": VK_WEB_UA,
            "Origin": "https://vk.ru",
            "Referer": f"https://vk.ru/friends?id={target_id}",
            "X-Requested-With": "XMLHttpRequest",
        }
        async with session.post(
            "https://vk.ru/al_friends.php",
            data={"act": "load_friends_silent", "al": "1", "id": str(target_id)},
            headers=headers,
            timeout=20
        ) as resp:
            txt = await resp.text()
            ids = [int(x) for x in re.findall(r'\[(\d{3,12}),"', txt)]
            if ids:
                return list(dict.fromkeys(ids))
    except Exception:
        pass

    collected = []
    seen = set()
    for offset in range(0, 2000, 20):
        try:
            async with session.get(f"https://m.vk.ru/friends?id={target_id}&offset={offset}", timeout=15) as resp:
                if resp.status != 200:
                    break
                page = await resp.text()
                found = re.findall(r'href="/(?:id(\d+))"', page)
                new_cnt = 0
                for x in found:
                    uid = int(x)
                    if uid != target_id and uid not in seen:
                        seen.add(uid)
                        collected.append(uid)
                        new_cnt += 1
                if new_cnt == 0:
                    break
        except Exception:
            break
    return collected


def build_vk_sorted_report(all_items: List[dict], header_line: str, target_last_name: str = "") -> tuple[str, dict]:
    now_ts = datetime.now().timestamp()
    processed_items = []
    for f in all_items:
        if not isinstance(f, dict):
            continue
        f_id = f.get('id')
        first_name = f.get('first_name', '').strip()
        last_name = f.get('last_name', '').strip()
        full_name = f"{first_name} {last_name}".strip()
        url = f"https://vk.com/id{f_id}"
        pms_open = f.get('can_write_private_message', 0) == 1
        counters = f.get('counters', {})
        friends_cnt = counters.get('friends', 0) if isinstance(counters, dict) else 0
        last_seen_obj = f.get('last_seen', {})
        last_seen_ts = last_seen_obj.get('time', 0) if isinstance(last_seen_obj, dict) else 0
        is_recent_online = (now_ts - last_seen_ts) <= 900 if last_seen_ts > 0 else False
        processed_items.append({
            'id': f_id, 'url': url, 'name': full_name, 'friends_cnt': friends_cnt,
            'pms_open': pms_open, 'is_recent_online': is_recent_online, 'last_name': last_name
        })
    max_url_len = max([len(x['url']) for x in processed_items], default=25)
    max_name_len = max([len(x['name']) for x in processed_items], default=20)
    recent_online, open_pms, closed_pms, same_surname = [], [], [], []
    seen_ids = set()
    for x in processed_items:
        if x['is_recent_online']:
            recent_online.append(x)
            seen_ids.add(x['id'])
    target_stem = normalize_surname_stem(target_last_name) if target_last_name else ""
    target_ln_lower = target_last_name.strip().lower()
    for x in processed_items:
        if x['id'] not in seen_ids:
            if x['pms_open']:
                open_pms.append(x)
            else:
                closed_pms.append(x)
        ln = x['last_name'].strip()
        if ln:
            ln_lower = ln.lower()
            if target_ln_lower and ln_lower == target_ln_lower:
                same_surname.append(x)
            elif target_stem and len(target_stem) >= 3 and normalize_surname_stem(ln) == target_stem:
                same_surname.append(x)
    recent_online.sort(key=lambda x: x['friends_cnt'])
    open_pms.sort(key=lambda x: x['friends_cnt'])
    closed_pms.sort(key=lambda x: x['friends_cnt'])
    same_surname.sort(key=lambda x: x['friends_cnt'])
    lines = [f"{header_line}\n"]
    lines.append("Пользователи онлайн в течение последних 15 минут:")
    if recent_online:
        for x in recent_online:
            lines.append(f"{x['url']:<{max_url_len}} | {x['name']:<{max_name_len}} | {x['friends_cnt']} |")
    else:
        lines.append("Нет пользователей")
    lines.append("\nПользователи с открытым ЛС:")
    if open_pms:
        for x in open_pms:
            lines.append(f"{x['url']:<{max_url_len}} | {x['name']:<{max_name_len}} | {x['friends_cnt']} |")
    else:
        lines.append("Нет пользователей")
    lines.append("\nПользователи с закрытым ЛС:")
    if closed_pms:
        for x in closed_pms:
            lines.append(f"{x['url']:<{max_url_len}} | {x['name']:<{max_name_len}} | {x['friends_cnt']} |")
    else:
        lines.append("Нет пользователей")
    lines.append("\nОднофамильцы:")
    if same_surname:
        for x in same_surname:
            lines.append(f"{x['url']:<{max_url_len}} | {x['name']:<{max_name_len}} | {x['friends_cnt']} |")
    else:
        lines.append("Нет пользователей")
    stats = {
        'total': len(processed_items), 'recent_open': len(recent_online),
        'open_pms': len(open_pms), 'closed_pms': len(closed_pms),
        'same_surname': len(same_surname)
    }
    return "\n".join(lines), stats


async def _resolve_vk_session_and_token(force_cookie_mode: bool = False) -> tuple[Optional[aiohttp.ClientSession], Optional[str], str, str, Optional[str]]:
    mode = "cookies" if force_cookie_mode else get_vk_auth_mode()
    static_token = VK_TOKEN.strip().strip('"').strip("'") if VK_TOKEN else ""
    raw_cookies = get_vk_cookies_raw()
    has_cookies = len(parse_netscape_cookies(raw_cookies)) > 0

    if mode in ("auto", "token") and static_token:
        try:
            sess, _ = _make_vk_aiohttp_session(use_cookies=False)
            return sess, static_token, "api.vk.com", "VK_TOKEN", None
        except Exception as e:
            return None, None, "api.vk.com", "", str(e)

    if mode in ("auto", "cookies") and has_cookies:
        try:
            sess, _ = _make_vk_aiohttp_session(use_cookies=True)
        except Exception as e:
            return None, None, "api.vk.ru", "", str(e)
        web_token, w_err = await fetch_vk_web_token_from_cookies(sess, raw_cookies)
        if web_token:
            return sess, web_token, "api.vk.ru", "VK_COOKIES (Web API)", None
        return sess, None, "m.vk.ru", "VK_COOKIES (HTML)", w_err

    return None, None, "api.vk.com", "", "Не задан ни VK_TOKEN, ни VK_COOKIES."


async def fetch_vk_friends(vk_token: str, target_raw: str) -> tuple[bool, str, Optional[dict]]:
    candidates = extract_vk_candidates(target_raw)
    if not candidates or not candidates[0]:
        return False, "Введен пустой запрос VK.", None

    mode = get_vk_auth_mode()
    has_static_token = bool(VK_TOKEN and VK_TOKEN.strip().strip('"').strip("'"))
    raw_cookies = get_vk_cookies_raw()
    has_cookies = len(parse_netscape_cookies(raw_cookies)) > 0

    try_list = [False, True] if (mode == "auto" and has_static_token and has_cookies) else [False]

    for try_cookies_fallback in try_list:
        can_fallback = (not try_cookies_fallback) and (mode == "auto") and has_cookies
        session, token, api_domain, auth_label, init_err = await _resolve_vk_session_and_token(force_cookie_mode=try_cookies_fallback)
        print(f"[VK friends] mode={mode}, try_cookies={try_cookies_fallback}, auth={auth_label}, has_token={bool(token)}, init_err={init_err}")
        if not session:
            if can_fallback:
                continue
            return False, init_err or "Не удалось инициализировать VK-сессию.", None

        try:
            if token:
                target_user = None
                last_api_error = None
                token_dead = False

                async def call_vk_method(method_name: str, method_params: dict, max_retries: int = 3):
                    nonlocal token_dead
                    url = f"https://{api_domain}/method/{method_name}"
                    req_params = dict(method_params)
                    req_params['access_token'] = token
                    req_params['v'] = '5.131'
                    req_params['lang'] = 'ru'
                    for attempt in range(max_retries):
                        try:
                            async with session.get(url, params=req_params, timeout=20) as resp:
                                data = await resp.json()
                                if 'error' in data:
                                    err = data['error']
                                    code = err.get('error_code')
                                    msg = err.get('error_msg')
                                    print(f"[VK {method_name}] error code={code} msg={msg}")
                                    if code in VK_TOKEN_DEAD_CODES:
                                        token_dead = True
                                    if code == 9:
                                        await asyncio.sleep((attempt + 1) * 2)
                                        continue
                                    return None, f"VK API Error ({code}): {msg}"
                                return data.get('response'), None
                        except Exception as e:
                            if attempt == max_retries - 1:
                                token_dead = True
                                return None, f"Ошибка сети: {e}"
                            await asyncio.sleep(1.5)
                    return None, "Превышено число попыток обращения к VK."

                for cand in candidates:
                    response_data, err_msg = await call_vk_method('users.get', {'user_ids': cand, 'fields': 'last_name,first_name,deactivated'})
                    if token_dead:
                        break
                    if err_msg:
                        last_api_error = err_msg
                    elif response_data and isinstance(response_data, list) and len(response_data) > 0:
                        target_user = response_data[0]
                        break

                if token_dead and can_fallback:
                    print("[VK friends] Токен невалиден на users.get -> переключаюсь на VK_COOKIES")
                    continue

                if not target_user and not token_dead:
                    for cand in candidates:
                        response_data, err_msg = await call_vk_method('utils.resolveScreenName', {'screen_name': cand})
                        if token_dead:
                            break
                        if err_msg:
                            last_api_error = err_msg
                        if response_data and isinstance(response_data, dict):
                            obj = response_data
                            if obj.get('type') == 'user':
                                obj_id = str(obj.get('object_id'))
                                response_data_u, _ = await call_vk_method('users.get', {'user_ids': obj_id, 'fields': 'last_name,first_name,deactivated'})
                                if response_data_u and isinstance(response_data_u, list) and len(response_data_u) > 0:
                                    target_user = response_data_u[0]
                                    break
                            elif obj.get('type') in ['group', 'page', 'event']:
                                return False, f"Ссылка ведет на сообщество VK (ID {obj.get('object_id')}), а не на профиль.", None

                if token_dead and can_fallback:
                    print("[VK friends] Токен невалиден на resolveScreenName -> переключаюсь на VK_COOKIES")
                    continue

                if not target_user:
                    if can_fallback and last_api_error:
                        print(f"[VK friends] Ошибка ({last_api_error}) -> пробую VK_COOKIES")
                        continue
                    return False, f"Пользователь VK не найден. {last_api_error or ''}".strip(), None
                if 'deactivated' in target_user:
                    return False, f"Пользователь VK (ID {target_user.get('id')}) заблокирован или удален.", None

                target_id = target_user['id']
                target_first_name = target_user.get('first_name', '')
                target_last_name = target_user.get('last_name', '')
                target_full_name = f"{target_first_name} {target_last_name}".strip()

                friends_response, err_msg = await call_vk_method('friends.get', {'user_id': target_id})
                if err_msg:
                    if can_fallback:
                        print(f"[VK friends] Ошибка friends.get ({err_msg}) -> переключаюсь на VK_COOKIES")
                        continue
                    if "15" in err_msg or "30" in err_msg:
                        return False, f"Список друзей пользователя ID {target_id} закрыт приватностью VK.", None
                    return False, err_msg, None

                friend_ids = friends_response.get('items', []) if isinstance(friends_response, dict) else []
                if not friend_ids:
                    if can_fallback:
                        continue
                    return False, f"У пользователя ID {target_id} нет друзей или список скрыт.", None

                chunk_size = 25
                chunks = [friend_ids[j:j + chunk_size] for j in range(0, len(friend_ids), chunk_size)]
                sem = asyncio.Semaphore(3)

                async def fetch_sub(c):
                    async with sem:
                        await asyncio.sleep(0.35)
                        return await fetch_vk_user_details_via_execute(session, token, c, api_domain=api_domain)

                chunk_results = await asyncio.gather(*[fetch_sub(c) for c in chunks])
                friends_data = []
                for res_item in chunk_results:
                    if isinstance(res_item, list):
                        friends_data.extend(res_item)

                if not friends_data and can_fallback:
                    print("[VK friends] execute вернул пусто -> переключаюсь на VK_COOKIES")
                    continue
            else:
                target_user = None
                for cand in candidates:
                    target_user = await _fetch_vk_profile_html_fallback(session, cand)
                    if target_user:
                        break
                if not target_user:
                    return False, f"Куки VK недействительны или профиль не найден ({init_err or 'ошибка входа'}).", None

                target_id = target_user['id']
                target_first_name = target_user.get('first_name', '')
                target_last_name = target_user.get('last_name', '')
                target_full_name = f"{target_first_name} {target_last_name}".strip()

                friend_ids = await _fetch_vk_friend_ids_html_fallback(session, target_id)
                if not friend_ids:
                    return False, f"У пользователя ID {target_id} не удалось получить друзей по кукам (список скрыт или куки устарели).", None

                sem = asyncio.Semaphore(4)

                async def fetch_html_one(fid):
                    async with sem:
                        await asyncio.sleep(0.2)
                        return await _fetch_vk_profile_html_fallback(session, str(fid))

                res_list = await asyncio.gather(*[fetch_html_one(fid) for fid in friend_ids])
                friends_data = [r for r in res_list if isinstance(r, dict)]

            report_text, stats = build_vk_sorted_report(
                friends_data,
                header_line=f"{target_full_name} https://vk.com/id{target_id}",
                target_last_name=target_last_name
            )
            stats['target_name'] = target_full_name
            stats['target_id'] = target_id
            stats['auth_label'] = auth_label
            return True, report_text, stats
        finally:
            await session.close()

    return False, "Не удалось выполнить запрос VK ни по токену, ни по кукам.", None


async def fetch_vk_users_from_id_list(vk_token: str, raw_id_list: List[str], file_title: str = "База пользователей") -> tuple[bool, str, Optional[dict]]:
    if not raw_id_list:
        return False, "Список пользователей пуст.", None

    mode = get_vk_auth_mode()
    has_static_token = bool(VK_TOKEN and VK_TOKEN.strip().strip('"').strip("'"))
    raw_cookies = get_vk_cookies_raw()
    has_cookies = len(parse_netscape_cookies(raw_cookies)) > 0

    try_list = [False, True] if (mode == "auto" and has_static_token and has_cookies) else [False]

    for try_cookies_fallback in try_list:
        can_fallback = (not try_cookies_fallback) and (mode == "auto") and has_cookies
        session, token, api_domain, auth_label, init_err = await _resolve_vk_session_and_token(force_cookie_mode=try_cookies_fallback)
        if not session:
            if can_fallback:
                continue
            return False, init_err or "Не удалось инициализировать VK-сессию.", None

        try:
            if token:
                chunk_size = 25
                chunks = [raw_id_list[j:j + chunk_size] for j in range(0, len(raw_id_list), chunk_size)]
                sem = asyncio.Semaphore(3)

                async def fetch_sub(c):
                    async with sem:
                        await asyncio.sleep(0.35)
                        return await fetch_vk_user_details_via_execute(session, token, c, api_domain=api_domain)

                chunk_results = await asyncio.gather(*[fetch_sub(c) for c in chunks])
                users_data = []
                for res_item in chunk_results:
                    if isinstance(res_item, list):
                        users_data.extend(res_item)
            else:
                sem = asyncio.Semaphore(4)

                async def fetch_html_one(uid):
                    async with sem:
                        await asyncio.sleep(0.2)
                        return await _fetch_vk_profile_html_fallback(session, str(uid))

                res_list = await asyncio.gather(*[fetch_html_one(u) for u in raw_id_list])
                users_data = [r for r in res_list if isinstance(r, dict)]

            if not users_data:
                if can_fallback:
                    print("[VK batch] Токен не дал результатов -> переключаюсь на VK_COOKIES")
                    continue
                return False, "Не удалось получить данные пользователей по списку.", None

            report_text, stats = build_vk_sorted_report(
                users_data,
                header_line=f"{file_title} (Загружено: {len(raw_id_list)}, Обработано: {len(users_data)})"
            )
            stats['target_name'] = file_title
            stats['target_id'] = "file"
            stats['auth_label'] = auth_label
            return True, report_text, stats
        finally:
            await session.close()

    return False, "Не удалось получить данные пользователей.", None


async def _vk_parse_with_progress(status_msg, token_unused: str, ids: List[str], file_title: str) -> tuple[bool, str, Optional[dict]]:
    if not ids:
        return False, "Список пользователей пуст.", None

    mode = get_vk_auth_mode()
    has_static_token = bool(VK_TOKEN and VK_TOKEN.strip().strip('"').strip("'"))
    raw_cookies = get_vk_cookies_raw()
    has_cookies = len(parse_netscape_cookies(raw_cookies)) > 0

    try_list = [False, True] if (mode == "auto" and has_static_token and has_cookies) else [False]

    for try_cookies_fallback in try_list:
        can_fallback = (not try_cookies_fallback) and (mode == "auto") and has_cookies
        session, token, api_domain, auth_label, init_err = await _resolve_vk_session_and_token(force_cookie_mode=try_cookies_fallback)
        if not session:
            if can_fallback:
                continue
            return False, init_err or "Не удалось инициализировать VK-сессию.", None

        total = len(ids)
        users_data = []
        processed_count = 0
        last_ui_update = [asyncio.get_event_loop().time()]
        lock = asyncio.Lock()

        try:
            if token:
                chunk_size = 25
                chunks = [ids[j:j + chunk_size] for j in range(0, len(ids), chunk_size)]
                sem = asyncio.Semaphore(3)

                async def fetch_sub(chunk):
                    nonlocal processed_count
                    async with sem:
                        await asyncio.sleep(0.35)
                        result = await fetch_vk_user_details_via_execute(session, token, chunk, api_domain=api_domain)
                        async with lock:
                            if isinstance(result, list):
                                users_data.extend(result)
                            processed_count += len(chunk)
                            now = asyncio.get_event_loop().time()
                            if now - last_ui_update[0] >= 1.5:
                                last_ui_update[0] = now
                                pct = int((processed_count / total) * 100) if total > 0 else 0
                                try:
                                    await status_msg.edit_text(
                                        f"Парсинг VK-профилей ({auth_label})...\n\n"
                                        f"Обработано: {processed_count} / {total} ({pct}%)\n"
                                        f"Получено данных: {len(users_data)}",
                                        parse_mode="HTML"
                                    )
                                except Exception:
                                    pass
                        return result

                await asyncio.gather(*[fetch_sub(c) for c in chunks])
            else:
                sem = asyncio.Semaphore(4)

                async def fetch_html_one(uid):
                    nonlocal processed_count
                    async with sem:
                        await asyncio.sleep(0.2)
                        res = await _fetch_vk_profile_html_fallback(session, str(uid))
                        async with lock:
                            if isinstance(res, dict):
                                users_data.append(res)
                            processed_count += 1
                            now = asyncio.get_event_loop().time()
                            if now - last_ui_update[0] >= 1.5:
                                last_ui_update[0] = now
                                pct = int((processed_count / total) * 100) if total > 0 else 0
                                try:
                                    await status_msg.edit_text(
                                        f"Парсинг VK-профилей ({auth_label})...\n\n"
                                        f"Обработано: {processed_count} / {total} ({pct}%)\n"
                                        f"Получено данных: {len(users_data)}",
                                        parse_mode="HTML"
                                    )
                                except Exception:
                                    pass

                await asyncio.gather(*[fetch_html_one(u) for u in ids])

            if not users_data:
                if can_fallback:
                    print("[VK progress] Токен не дал результатов -> переключаюсь на VK_COOKIES")
                    continue
                return False, "Не удалось получить данные ни по одному профилю.", None

            report_text, stats = build_vk_sorted_report(
                users_data,
                header_line=f"{file_title} (Запрошено: {total}, Обработано: {len(users_data)})"
            )
            stats['target_name'] = file_title
            stats['target_id'] = "file"
            stats['auth_label'] = auth_label
            return True, report_text, stats
        finally:
            await session.close()

    return False, "Не удалось получить данные ни по одному профилю.", None


# =========================================================
# FSM
# =========================================================

class AddAccountSG(StatesGroup):
    waiting_for_phone = State()
    waiting_for_code = State()
    waiting_for_2fa = State()


class MailingSG(StatesGroup):
    selecting_account = State()
    selecting_mode = State()
    waiting_for_media = State()
    waiting_for_text = State()
    waiting_for_targets = State()
    confirm = State()


class InvitingSG(StatesGroup):
    waiting_for_target_chat = State()
    waiting_for_users_list = State()
    confirm = State()


class PhoneSearchSG(StatesGroup):
    waiting_for_phones = State()


class MassEditSG(StatesGroup):
    selecting_scope = State()
    choosing_action = State()
    waiting_for_names_bio = State()
    waiting_for_photos = State()
    waiting_for_usernames = State()
    waiting_for_2fa = State()


class CommentsCollectSG(StatesGroup):
    waiting_for_link = State()


class VKFriendsSG(StatesGroup):
    waiting_for_vk_target = State()


class MasslookingSG(StatesGroup):
    selecting_account = State()
    waiting_for_targets = State()


class AdminSearchSG(StatesGroup):
    waiting_for_query = State()


class AdminVKCookiesSG(StatesGroup):
    waiting_for_cookies = State()

# =========================================================
# SPAMBOT АВТОПИЛОТ
# =========================================================

def extract_captcha_url(resp) -> Optional[str]:
    if not resp:
        return None
    urls = []
    if hasattr(resp, 'buttons') and resp.buttons:
        for row in resp.buttons:
            for button in row:
                if hasattr(button, 'url') and button.url:
                    urls.append(button.url)
                btn_obj = getattr(button, 'button', None)
                if btn_obj:
                    if getattr(btn_obj, 'url', None):
                        urls.append(btn_obj.url)
                    web_app = getattr(btn_obj, 'web_app', None)
                    if web_app and getattr(web_app, 'url', None):
                        urls.append(web_app.url)
    if hasattr(resp, 'text') and resp.text:
        found_urls = re.findall(r'https?://[^\s<>"]+', resp.text)
        urls.extend(found_urls)
    for u in set(urls):
        u_clean = u.strip().rstrip(".,);")
        u_lower = u_clean.lower()
        if any(ignore in u_lower for ignore in ["telegram.org/faq", "t.me/share", "t.me/spambot?start="]):
            continue
        if any(target in u_lower for target in ["spambot", "verify", "captcha", "telegram.org", "t.me"]):
            return u_clean
    for u in set(urls):
        u_clean = u.strip().rstrip(".,);")
        if not any(ignore in u_clean.lower() for ignore in ["telegram.org/faq", "t.me/share"]):
            return u_clean
    return None


def parse_spambot_expiration(text: str) -> str:
    text_lower = text.lower()
    perm_keywords = ["dura lex", "не будут сняты", "permanent", "навсегда", "cannot be removed", "не подлежит разблокировке"]
    if any(kw in text_lower for kw in perm_keywords):
        return "Спам-блок (Навсегда)"
    ru_match = re.search(r'до\s+([0-9]{1,2}\s+[а-яА-Яa-zA-Z]+(?:\s+[0-9]{4})?(?:[^\.\n,\n]*?)(?:utc|г\.?|года)?)', text, re.IGNORECASE)
    if ru_match:
        return f"Спам-блок (до {ru_match.group(1).strip()})"
    en_match = re.search(r'until\s+([0-9]{1,2}\s+[a-zA-Z]+(?:\s+[0-9]{4})?(?:[^\.\n,\n]*?)(?:utc)?)', text, re.IGNORECASE)
    if en_match:
        return f"Спам-блок (до {en_match.group(1).strip()})"
    return "Спам-блок"


def generate_human_appeal_text() -> str:
    greetings = ["Здравствуйте, служба поддержки Telegram!", "Добрый день!", "Здравствуйте!"]
    statements = ["Мой аккаунт был ограничен по ошибке.", "Похоже, ограничения были наложены ошибочно."]
    explanations = [
        "Я использую Telegram только для личного общения и работы. Никакого спама или массовых рассылок не совершалось.",
        "Я никому не рассылал нежелательные сообщения и не нарушал правил платформы, переписывался только по делу."
    ]
    requests = [
        "Пожалуйста, проверьте мой аккаунт и снимите ограничения. Заранее спасибо!",
        "Прошу пересмотреть решение и разблокировать отправку сообщений."
    ]
    return f"{random.choice(greetings)} {random.choice(statements)} {random.choice(explanations)} {random.choice(requests)}"


async def check_account_full_status(session_str: str, acc_id: Optional[int] = None) -> tuple[str, str]:
    client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
    res_emoji, res_desc = "[ERR]", "Ошибка подключения"
    try:
        await client.connect()
    except Exception:
        client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=None, timeout=10, connection_retries=2)
        try:
            await client.connect()
        except Exception:
            if acc_id: update_account_status_in_db(acc_id, "[ERR]")
            return "[ERR]", "Ошибка подключения"
    try:
        if not await client.is_user_authorized():
            res_emoji, res_desc = "[ERR]", "Недействительна"
            if acc_id: update_account_status_in_db(acc_id, "[ERR]")
            return res_emoji, res_desc
        me = await client.get_me()
        if not me or getattr(me, 'restricted', False):
            res_emoji, res_desc = "[ERR]", "Заблокирован"
            if acc_id: update_account_status_in_db(acc_id, "[ERR]")
            return res_emoji, res_desc
        if acc_id and me:
            update_account_profile_info(acc_id, me.first_name, me.last_name, me.username)
        try:
            async with client.conversation('@SpamBot', timeout=6) as conv:
                await conv.send_message('/start')
                resp = await conv.get_response()
                raw_text = resp.text if resp and resp.text else ""
                text = raw_text.lower()
                clean_phrases = ["свободен", "good news", "никаких ограничений", "no limits", "free as a bird"]
                block_phrases = ["ограничен", "limited", "жалоб", "наложены ограничения", "пока не можете", "dura lex"]
                if any(phrase in text for phrase in clean_phrases):
                    res_emoji, res_desc = "[OK]", "Активен"
                elif any(phrase in text for phrase in block_phrases):
                    res_desc = parse_spambot_expiration(raw_text)
                    res_emoji = "[WARN]"
                else:
                    res_emoji, res_desc = "[OK]", "Активен"
        except Exception:
            res_emoji, res_desc = "[OK]", "Активен"
    except Exception:
        res_emoji, res_desc = "[ERR]", "Ошибка / Удален"
    finally:
        if acc_id: update_account_status_in_db(acc_id, res_emoji)
        await client.disconnect()
    return res_emoji, res_desc


async def get_account_status_emoji(session_str: str, acc_id: Optional[int] = None) -> str:
    emoji, _ = await check_account_full_status(session_str, acc_id=acc_id)
    return emoji


async def run_smart_spambot_loop(conv, is_phase2: bool = False) -> tuple[str, str, Optional[str]]:
    clean_phrases = ["свободен", "good news", "никаких ограничений", "no limits", "ограничений нет"]
    completion_phrases = ["заявка уже", "на рассмотрении", "уже отправлена", "reviewing", "pending", "спасибо"]
    await conv.send_message('/start')
    resp = await conv.get_response()
    for step in range(8):
        if not resp or not resp.text:
            break
        text_lower = resp.text.lower()
        if any(p in text_lower for p in clean_phrases):
            return 'clean', "<b>Ограничений нет! Аккаунт полностью свободен.</b>", None
        if any(p in text_lower for p in completion_phrases):
            final_text = resp.text[:350] if resp.text else "Заявка передана поддержке."
            return 'completed', f"<b>Заявка принята и находится на рассмотрении!</b>\n\nОтвет SpamBot:\n<i>{html.escape(final_text)}</i>", None
        captcha_url = extract_captcha_url(resp)
        if captcha_url and not is_phase2:
            return 'needs_verification', resp.text, captcha_url
        clicked = False
        if resp.buttons:
            for r_idx, row in enumerate(resp.buttons):
                for c_idx, button in enumerate(row):
                    btn_txt = (button.text or "").lower()
                    if is_phase2 and any(kw in btn_txt for kw in ["done", "готово", "прошел", "подтвердил"]):
                        await resp.click(r_idx, c_idx)
                        resp = await conv.get_response()
                        clicked = True
                        break
                    elif any(kw in btn_txt for kw in ["ошибка", "mistake", "жалоба", "appeal"]):
                        await resp.click(r_idx, c_idx)
                        resp = await conv.get_response()
                        clicked = True
                        break
                    elif any(kw in btn_txt for kw in ["нет", "no", "не делал", "never"]):
                        await resp.click(r_idx, c_idx)
                        resp = await conv.get_response()
                        clicked = True
                        break
                    elif any(kw in btn_txt for kw in ["да", "yes", "уверен", "confirm"]):
                        await resp.click(r_idx, c_idx)
                        resp = await conv.get_response()
                        clicked = True
                        break
                if clicked: break
            if clicked:
                await asyncio.sleep(1.2)
                continue
        appeal_msg = generate_human_appeal_text()
        await conv.send_message(appeal_msg)
        resp = await conv.get_response()
        await asyncio.sleep(1.2)
    final_resp_text = resp.text[:350] if (resp and resp.text) else "Заявка отправлена."
    return 'completed', f"<b>Апелляция успешно подана!</b>\n\nОтвет SpamBot:\n<i>{html.escape(final_resp_text)}</i>", None


async def run_spambot_dialog_phase1(session_str: str) -> tuple[str, str, Optional[str]]:
    client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
    try:
        await client.connect()
    except Exception:
        client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=None, timeout=10, connection_retries=2)
        try:
            await client.connect()
        except Exception as e:
            return 'error', f"Ошибка подключения: {html.escape(str(e))}", None
    try:
        if not await client.is_user_authorized():
            return 'error', "Сессия недействительна.", None
        async with client.conversation('@SpamBot', timeout=15) as conv:
            return await run_smart_spambot_loop(conv, is_phase2=False)
    except Exception as e:
        return 'error', f"Ошибка: {html.escape(str(e))}", None
    finally:
        await client.disconnect()


async def run_spambot_dialog_phase2(session_str: str) -> tuple[bool, str]:
    client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
    try:
        await client.connect()
    except Exception:
        client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=None, timeout=10, connection_retries=2)
        try:
            await client.connect()
        except Exception as e:
            return False, f"Ошибка подключения: {html.escape(str(e))}"
    try:
        if not await client.is_user_authorized():
            return False, "Сессия недействительна."
        async with client.conversation('@SpamBot', timeout=15) as conv:
            status, text, _ = await run_smart_spambot_loop(conv, is_phase2=True)
            return True, text
    except Exception as e:
        return False, f"Ошибка: {html.escape(str(e))}"
    finally:
        await client.disconnect()


# =========================================================
# ГЛАВНАЯ ПАНЕЛЬ
# =========================================================

def main_inline_keyboard(user_id: int = 0) -> InlineKeyboardMarkup:
    kb = [
        [
            InlineKeyboardButton(text="Собрать комментарии", callback_data="menu:comments"),
            InlineKeyboardButton(text="Поиск по номерам", callback_data="menu:phones")
        ],
        [
            InlineKeyboardButton(text="Собрать друзей VK", callback_data="menu:vk_friends"),
            InlineKeyboardButton(text="Инвайтинг в Канал/Группу", callback_data="menu:inviting")
        ],
        [
            InlineKeyboardButton(text="Масслукинг Сторис", callback_data="menu:masslooking"),
            InlineKeyboardButton(text="Поиск каналов/чатов", callback_data="menu:tg_search")
        ],
        [
            InlineKeyboardButton(text="Управление профилями", callback_data="menu:profiles")
        ]
    ]
    if user_id == ADMIN_ID:
        kb.append([InlineKeyboardButton(text="Админ-панель", callback_data="menu:admin")])
    return InlineKeyboardMarkup(inline_keyboard=kb)


async def check_access(event: Union[types.Message, types.CallbackQuery]) -> bool:
    user_id = event.from_user.id
    upsert_user_profile(user_id, event.from_user.full_name, event.from_user.username)
    status = get_user_access_status(user_id)
    if status == "approved":
        return True
    msg = event.message if isinstance(event, types.CallbackQuery) else event
    if status == "denied":
        await msg.answer("<b>Отказано в доступе.</b>", parse_mode="HTML")
        return False
    await msg.answer("<b>Ожидайте подтверждения доступа администратором.</b>", parse_mode="HTML")
    return False


@dp.message(CommandStart())
@dp.message(Command("menu"))
async def start_cmd(message: types.Message, state: FSMContext):
    await state.clear()
    user_id = message.from_user.id
    upsert_user_profile(user_id, message.from_user.full_name, message.from_user.username)
    status = get_user_access_status(user_id)
    rm_msg = await message.answer("...", reply_markup=types.ReplyKeyboardRemove())
    await rm_msg.delete()
    if status == "approved":
        await message.answer("<b>Главная панель управления:</b>", reply_markup=main_inline_keyboard(user_id), parse_mode="HTML")
        return
    if status == "denied":
        await message.answer("<b>Доступ запрещен.</b>", parse_mode="HTML")
        return
    set_user_access_status(
        user_id,
        "pending",
        access_source="pending",
        full_name=message.from_user.full_name,
        username=message.from_user.username
    )
    user_info = f"Пользователь: {html.escape(message.from_user.full_name)} (@{message.from_user.username or 'нет'})\nID: <code>{user_id}</code>"
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Разрешить", callback_data=f"adm_app:{user_id}"),
        InlineKeyboardButton(text="Запретить", callback_data=f"adm_den:{user_id}")
    ]])
    await bot.send_message(ADMIN_ID, f"<b>Заявка на доступ:</b>\n\n{user_info}", reply_markup=kb, parse_mode="HTML")
    await message.answer("<b>Заявка отправлена администратору.</b>", parse_mode="HTML")


@dp.callback_query(F.data == "menu:close")
async def close_secondary_msg_callback(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    try:
        await callback.message.delete()
    except Exception:
        pass


# =========================================================
# АДМИН-ПАНЕЛЬ (РАСШИРЕННАЯ)
# =========================================================

def _render_admin_hub_data():
    users = get_all_managed_users()
    manual_cnt = sum(1 for u in users if u[1] == "approved" and u[2] == "manual")
    auto_cnt = sum(1 for u in users if u[1] == "approved" and u[2] == "auto")
    other_cnt = sum(1 for u in users if u[1] != "approved")

    pool = get_all_pool_accounts()
    pool_total = len(pool)
    pool_ok = sum(1 for a in pool if a[8] == "[OK]")
    pool_warn = sum(1 for a in pool if a[8] == "[WARN]")
    pool_err = sum(1 for a in pool if a[8] == "[ERR]")
    shared_cnt = sum(1 for a in pool if a[9] == 1)

    notify_on = is_admin_notify_enabled()
    logs_cnt = count_action_logs()
    vk_mode = get_vk_auth_mode()
    vk_c_cnt = len(parse_netscape_cookies(get_vk_cookies_raw()))

    text = (
        "<b>Панель Главного Администратора</b>\n\n"
        "<b>Пользователи:</b>\n"
        f"• Ручной доступ (одобрены вами): <b>{manual_cnt}</b>\n"
        f"• Авто-доступ (добавленные акк.): <b>{auto_cnt}</b>\n"
        f"• Заявки / Заблокированные: <b>{other_cnt}</b>\n\n"
        "<b>Общий пул аккаунтов:</b>\n"
        f"• Всего в базе: <b>{pool_total}</b> (Общих: <b>{shared_cnt}</b>)\n"
        f"• [OK]: <b>{pool_ok}</b> | [WARN]: <b>{pool_warn}</b> | [ERR]: <b>{pool_err}</b>\n\n"
        f"<b>VK:</b> режим <b>{vk_mode}</b> | Токен: <b>{'OK' if VK_TOKEN else 'Нет'}</b> | Куки: <b>{vk_c_cnt} шт.</b>\n"
        f"<b>Уведомления о действиях:</b> {'ВКЛ' if notify_on else 'ВЫКЛ'}\n"
        f"<b>Записей в логе:</b> {logs_cnt}"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=f"Ручной доступ ({manual_cnt})", callback_data="adm_list:manual:0"),
            InlineKeyboardButton(text=f"Авто-доступ ({auto_cnt})", callback_data="adm_list:auto:0")
        ],
        [
            InlineKeyboardButton(text=f"Заявки / Блок ({other_cnt})", callback_data="adm_list:other:0"),
            InlineKeyboardButton(text=f"Пул аккаунтов ({pool_total})", callback_data="adm_pool:0")
        ],
        [
            InlineKeyboardButton(text=f"Лог действий ({logs_cnt})", callback_data="adm_logs:0"),
            InlineKeyboardButton(text="Поиск юзера", callback_data="adm_search")
        ],
        [
            InlineKeyboardButton(text=f"Уведомления: {'ВКЛ' if notify_on else 'ВЫКЛ'}", callback_data="adm_toggle_notify"),
            InlineKeyboardButton(text="VK: Токен/Куки", callback_data="adm_vk_menu")
        ],
        [
            InlineKeyboardButton(text="Состояние системы", callback_data="adm_sys"),
            InlineKeyboardButton(text="Закрыть", callback_data="menu:close")
        ]
    ])
    return text, kb


def _format_user_btn_label(u_row) -> str:
    uid, status, source, full_name, username, _, _, acc_count = u_row
    fn = full_name.strip()
    un = username.strip().lstrip("@")
    if fn and un:
        title = f"{fn} (@{un})"
    elif fn:
        title = fn
    elif un:
        title = f"@{un}"
    else:
        title = f"ID {uid}"

    st_tag = ""
    if status == "pending":
        st_tag = "[ОЖИД] "
    elif status == "denied":
        st_tag = "[БЛОК] "

    acc_tag = f" | Акк:{acc_count}" if acc_count > 0 else ""
    full_label = f"{st_tag}{title}{acc_tag} | {uid}"
    return full_label[:60]


@dp.callback_query(F.data.startswith("adm_app:"))
async def approve_user_callback(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "approved", access_source="manual")
    u_rec = get_user_record_admin(target_user_id)
    disp = format_tg_user_short(target_user_id, u_rec[3] if u_rec else "", u_rec[4] if u_rec else "")
    await callback.message.edit_text(
        f"Доступ разрешен (Ручной): <b>{html.escape(disp)}</b> [<code>{target_user_id}</code>]",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Открыть профиль", callback_data=f"adm_user:{target_user_id}")]]),
        parse_mode="HTML"
    )
    try:
        await bot.send_message(target_user_id, "<b>Доступ разрешен!</b>", reply_markup=main_inline_keyboard(target_user_id), parse_mode="HTML")
    except Exception: pass


@dp.callback_query(F.data.startswith("adm_den:"))
async def deny_user_callback(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "denied")
    u_rec = get_user_record_admin(target_user_id)
    disp = format_tg_user_short(target_user_id, u_rec[3] if u_rec else "", u_rec[4] if u_rec else "")
    await callback.message.edit_text(
        f"Доступ запрещен: <b>{html.escape(disp)}</b> [<code>{target_user_id}</code>]",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Открыть профиль", callback_data=f"adm_user:{target_user_id}")]]),
        parse_mode="HTML"
    )


@dp.callback_query(F.data == "menu:admin")
async def admin_panel_callback(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if callback.from_user.id != ADMIN_ID: return
    text, kb = _render_admin_hub_data()
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except TelegramBadRequest:
        await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data == "adm_toggle_notify")
async def admin_toggle_notify_callback(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    new_val = "0" if is_admin_notify_enabled() else "1"
    set_bot_setting("admin_notify", new_val)
    await callback.answer(f"Уведомления {'включены' if new_val == '1' else 'отключены'}")
    text, kb = _render_admin_hub_data()
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except Exception:
        pass


@dp.callback_query(F.data.startswith("adm_list:"))
async def admin_users_list_callback(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    await callback.answer()
    parts = callback.data.split(":")
    category = parts[1]
    page = int(parts[2]) if len(parts) > 2 else 0

    all_users = get_all_managed_users()
    if category == "manual":
        filtered = [u for u in all_users if u[1] == "approved" and u[2] == "manual"]
        title = "Пользователи с ручным доступом"
    elif category == "auto":
        filtered = [u for u in all_users if u[1] == "approved" and u[2] == "auto"]
        title = "Авто-доступ (добавленные аккаунты)"
    else:
        filtered = [u for u in all_users if u[1] != "approved"]
        title = "Заявки и заблокированные"

    per_page = 10
    total = len(filtered)
    total_pages = max(1, (total + per_page - 1) // per_page)
    page = max(0, min(page, total_pages - 1))
    slice_users = filtered[page * per_page:(page + 1) * per_page]

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    lines = [f"<b>{title} ({total})</b> | Стр. {page + 1}/{total_pages}\n"]
    if not slice_users:
        lines.append("Список пуст.")
    else:
        for idx, u in enumerate(slice_users, start=page * per_page + 1):
            uid, status, source, full_name, username, created_at, last_active, acc_count = u
            disp = format_tg_user_short(uid, full_name, username)
            st_word = "Активен" if status == "approved" else ("Заблокирован" if status == "denied" else "Ожидает")
            lines.append(f"{idx}. <b>{html.escape(disp)}</b> | <code>{uid}</code> | {st_word} | Акк: <b>{acc_count}</b>")
            kb.inline_keyboard.append([InlineKeyboardButton(text=_format_user_btn_label(u), callback_data=f"adm_user:{uid}")])

    nav_row = []
    if page > 0:
        nav_row.append(InlineKeyboardButton(text="<< Назад", callback_data=f"adm_list:{category}:{page - 1}"))
    if page < total_pages - 1:
        nav_row.append(InlineKeyboardButton(text="Вперед >>", callback_data=f"adm_list:{category}:{page + 1}"))
    if nav_row:
        kb.inline_keyboard.append(nav_row)

    kb.inline_keyboard.append([InlineKeyboardButton(text="В админ-панель", callback_data="menu:admin")])
    await callback.message.edit_text("\n".join(lines), reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data == "adm_search")
async def admin_search_start(callback: types.CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID: return
    await callback.answer()
    await state.set_state(AdminSearchSG.waiting_for_query)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Отмена", callback_data="menu:admin")]])
    await callback.message.edit_text(
        "<b>Поиск пользователя</b>\n\nВведите ID, <code>@username</code> или часть имени:",
        reply_markup=kb,
        parse_mode="HTML"
    )


@dp.message(AdminSearchSG.waiting_for_query, F.text)
async def admin_search_process(message: types.Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        await state.clear()
        return
    query = message.text.strip()
    await state.clear()
    results = search_users_admin(query)
    if not results:
        await message.answer(
            f"По запросу <code>{html.escape(query)}</code> ничего не найдено.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="В админ-панель", callback_data="menu:admin")]]),
            parse_mode="HTML"
        )
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    lines = [f"<b>Результаты поиска ({len(results)}):</b>\n"]
    for u in results:
        uid, status, source, full_name, username, _, _, acc_count = u
        disp = format_tg_user_short(uid, full_name, username)
        src_lbl = "Ручной" if source == "manual" else ("Авто" if source == "auto" else source)
        lines.append(f"• <b>{html.escape(disp)}</b> | <code>{uid}</code> | {status} ({src_lbl}) | Акк: {acc_count}")
        kb.inline_keyboard.append([InlineKeyboardButton(text=_format_user_btn_label(u), callback_data=f"adm_user:{uid}")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="В админ-панель", callback_data="menu:admin")])
    await message.answer("\n".join(lines), reply_markup=kb, parse_mode="HTML")


def _build_admin_user_card(target_user_id: int):
    rec = get_user_record_admin(target_user_id)
    if not rec:
        status = get_user_access_status(target_user_id)
        source = "manual"
        full_name = ""
        username = ""
        created_at = None
        last_active = None
    else:
        _, status, source, full_name, username, created_at, last_active, _ = rec

    user_accs = get_accounts_by_owner(target_user_id)
    status_ru = "Разрешен" if status == "approved" else ("Заблокирован" if status == "denied" else "Ожидает")
    source_ru = "Ручной (одобрен админом)" if source == "manual" else ("Авто-доступ (добавление аккаунта)" if source == "auto" else "Заявка")

    lines = [
        "<b>Карточка пользователя</b>\n",
        f"Имя: <b>{html.escape(full_name) if full_name else 'Не указано'}</b>",
        f"Юзернейм: {f'@{html.escape(username)}' if username else 'Нет'}",
        f"ID: <code>{target_user_id}</code>",
        f"Статус: <b>{status_ru}</b>",
        f"Тип доступа: <b>{source_ru}</b>",
        f"Первый вход: <code>{format_datetime(created_at)}</code>",
        f"Активность: <code>{format_datetime(last_active)}</code>",
        f"\n<b>Добавленные аккаунты ({len(user_accs)}):</b>"
    ]
    if not user_accs:
        lines.append("<i>Нет добавленных аккаунтов</i>")
    else:
        for a in user_accs[:15]:
            a_id, phone, _, _, fn, ln, un, st_em, is_sh, _, _ = a
            sh_tag = "[ОБЩ]" if is_sh == 1 else "[ЛИЧ]"
            disp_acc = format_account_display_name(phone, fn, ln, un, emoji=st_em)
            lines.append(f"• {sh_tag} <code>{html.escape(disp_acc)}</code>")
        if len(user_accs) > 15:
            lines.append(f"<i>...и ещё {len(user_accs) - 15}</i>")

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    if status == "approved":
        kb.inline_keyboard.append([InlineKeyboardButton(text="Заблокировать доступ", callback_data=f"adm_revoke:{target_user_id}")])
        if source == "auto":
            kb.inline_keyboard.append([InlineKeyboardButton(text="Перевести в Ручной доступ", callback_data=f"adm_src:{target_user_id}:manual")])
        else:
            kb.inline_keyboard.append([InlineKeyboardButton(text="Перевести в Авто-доступ", callback_data=f"adm_src:{target_user_id}:auto")])
    else:
        kb.inline_keyboard.append([InlineKeyboardButton(text="Выдать Ручной доступ", callback_data=f"adm_grant:{target_user_id}")])

    if user_accs:
        kb.inline_keyboard.append([InlineKeyboardButton(text=f"Сбросить добавленные аккаунты ({len(user_accs)})", callback_data=f"adm_reset_accs_confirm:{target_user_id}")])

    back_cat = "manual" if (status == "approved" and source == "manual") else ("auto" if (status == "approved" and source == "auto") else "other")
    kb.inline_keyboard.append([
        InlineKeyboardButton(text="К списку", callback_data=f"adm_list:{back_cat}:0"),
        InlineKeyboardButton(text="В админ-панель", callback_data="menu:admin")
    ])
    return "\n".join(lines), kb


@dp.callback_query(F.data.startswith("adm_user:"))
async def process_adm_user_manage(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    await callback.answer()
    target_user_id = int(callback.data.split(":")[1])
    text, kb = _build_admin_user_card(target_user_id)
    await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("adm_revoke:"))
async def process_adm_revoke(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "denied")
    await callback.answer("Пользователь заблокирован", show_alert=True)
    text, kb = _build_admin_user_card(target_user_id)
    await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("adm_grant:"))
async def process_adm_grant(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "approved", access_source="manual")
    await callback.answer("Выдан ручной доступ", show_alert=True)
    try:
        await bot.send_message(target_user_id, "<b>Доступ разрешен администратором!</b>", reply_markup=main_inline_keyboard(target_user_id), parse_mode="HTML")
    except Exception:
        pass
    text, kb = _build_admin_user_card(target_user_id)
    await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("adm_src:"))
async def process_adm_switch_source(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    _, uid_str, new_source = callback.data.split(":")
    target_user_id = int(uid_str)
    set_user_access_status(target_user_id, "approved", access_source=new_source)
    await callback.answer(f"Категория изменена на {'Ручной' if new_source == 'manual' else 'Авто'}")
    text, kb = _build_admin_user_card(target_user_id)
    await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("adm_reset_accs_confirm:"))
async def process_adm_reset_accs_confirm(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    await callback.answer()
    target_user_id = int(callback.data.split(":")[1])
    accs = get_accounts_by_owner(target_user_id)
    rec = get_user_record_admin(target_user_id)
    disp = format_tg_user_short(target_user_id, rec[3] if rec else "", rec[4] if rec else "")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"ДА, удалить все ({len(accs)} шт.)", callback_data=f"adm_reset_accs:{target_user_id}")],
        [InlineKeyboardButton(text="Отмена", callback_data=f"adm_user:{target_user_id}")]
    ])
    await callback.message.edit_text(
        f"<b>Подтверждение сброса аккаунтов</b>\n\n"
        f"Пользователь: <b>{html.escape(disp)}</b> (<code>{target_user_id}</code>)\n"
        f"Будет безвозвратно удалено добавленных аккаунтов: <b>{len(accs)}</b>.\n\nПродолжить?",
        reply_markup=kb,
        parse_mode="HTML"
    )


@dp.callback_query(F.data.startswith("adm_reset_accs:"))
async def process_adm_reset_accs(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    target_user_id = int(callback.data.split(":")[1])
    deleted = delete_user_accounts_by_owner(target_user_id)
    log_action_to_db(ADMIN_ID, "Админ", "Сброс аккаунтов пользователя", target=f"ID {target_user_id}", details=f"Удалено: {deleted}")
    await callback.answer(f"Сброшено аккаунтов: {deleted}", show_alert=True)
    text, kb = _build_admin_user_card(target_user_id)
    await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("adm_pool:"))
async def admin_pool_list_callback(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    await callback.answer()
    page = int(callback.data.split(":")[1])
    pool = get_all_pool_accounts()
    per_page = 10
    total = len(pool)
    total_pages = max(1, (total + per_page - 1) // per_page)
    page = max(0, min(page, total_pages - 1))
    slice_pool = pool[page * per_page:(page + 1) * per_page]

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    lines = [f"<b>Общий пул аккаунтов ({total})</b> | Стр. {page + 1}/{total_pages}\n"]
    if not slice_pool:
        lines.append("В пуле пока нет аккаунтов.")
    else:
        for a in slice_pool:
            acc_id, owner_id, phone, _, _, fn, ln, un, st_em, is_sh, last_used, _, own_fn, own_un = a
            sh_tag = "ОБЩ" if is_sh == 1 else "ЛИЧ"
            own_disp = format_tg_user_short(owner_id, own_fn, own_un)
            acc_disp = format_account_display_name(phone, fn, ln, un, emoji=st_em)
            lines.append(f"• [{sh_tag}] <code>{html.escape(acc_disp)}</code>\n  Владелец: {html.escape(own_disp)}")
            btn_text = f"{st_em} {phone} ({sh_tag})"
            if fn:
                btn_text = f"{st_em} {phone} | {fn}"
            kb.inline_keyboard.append([InlineKeyboardButton(text=btn_text[:60], callback_data=f"adm_acc:{acc_id}")])

    nav_row = []
    if page > 0:
        nav_row.append(InlineKeyboardButton(text="<< Назад", callback_data=f"adm_pool:{page - 1}"))
    if page < total_pages - 1:
        nav_row.append(InlineKeyboardButton(text="Вперед >>", callback_data=f"adm_pool:{page + 1}"))
    if nav_row:
        kb.inline_keyboard.append(nav_row)

    if total > 0:
        kb.inline_keyboard.append([
            InlineKeyboardButton(text="Проверить весь пул", callback_data="adm_pool_check"),
            InlineKeyboardButton(text="Удалить [ERR]", callback_data="adm_pool_clean")
        ])
    kb.inline_keyboard.append([InlineKeyboardButton(text="В админ-панель", callback_data="menu:admin")])
    await callback.message.edit_text("\n".join(lines), reply_markup=kb, parse_mode="HTML")


def _build_admin_pool_acc_card(acc_id: int):
    row = get_pool_account_by_id_admin(acc_id)
    if not row:
        return None, None
    _, owner_id, phone, _, last_mailed, fn, ln, un, st_em, is_sh, last_used, created_at, own_fn, own_un = row
    own_disp = format_tg_user_short(owner_id, own_fn, own_un)
    sh_text = "Общий (доступен всем)" if is_sh == 1 else "Личный (только владельцу)"
    text = (
        f"<b>Аккаунт пула #{acc_id}</b>\n\n"
        f"Статус: <b>{st_em}</b>\n"
        f"Режим: <b>{sh_text}</b>\n"
        f"Телефон: <code>{html.escape(phone)}</code>\n"
        f"Имя: {html.escape(fn or '')} {html.escape(ln or '')}\n"
        f"Юзернейм: @{html.escape(un) if un else 'Нет'}\n"
        f"Владелец: <b>{html.escape(own_disp)}</b> [<code>{owner_id}</code>]\n"
        f"Добавлен: <code>{format_datetime(created_at)}</code>\n"
        f"Последний парсинг: <code>{format_datetime(last_used)}</code>\n"
        f"Последняя рассылка: <code>{format_datetime(last_mailed)}</code>"
    )
    toggle_label = "Сделать Личным" if is_sh == 1 else "Сделать Общим"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="Проверить статус", callback_data=f"adm_acc_check:{acc_id}"),
            InlineKeyboardButton(text=toggle_label, callback_data=f"adm_acc_toggle:{acc_id}")
        ],
        [
            InlineKeyboardButton(text="Профиль владельца", callback_data=f"adm_user:{owner_id}"),
            InlineKeyboardButton(text="Удалить из пула", callback_data=f"adm_acc_del:{acc_id}")
        ],
        [InlineKeyboardButton(text="Назад в пул", callback_data="adm_pool:0")]
    ])
    return text, kb


@dp.callback_query(F.data.startswith("adm_acc:"))
async def admin_pool_acc_detail(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    await callback.answer()
    acc_id = int(callback.data.split(":")[1])
    text, kb = _build_admin_pool_acc_card(acc_id)
    if not text:
        await callback.message.edit_text("Аккаунт не найден или удален.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Назад в пул", callback_data="adm_pool:0")]]))
        return
    await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("adm_acc_toggle:"))
async def admin_pool_acc_toggle(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    acc_id = int(callback.data.split(":")[1])
    new_val = toggle_account_shared_db(acc_id)
    await callback.answer("Теперь аккаунт ОБЩИЙ" if new_val == 1 else "Теперь аккаунт ЛИЧНЫЙ")
    text, kb = _build_admin_pool_acc_card(acc_id)
    if text:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("adm_acc_check:"))
async def admin_pool_acc_check(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    acc_id = int(callback.data.split(":")[1])
    row = get_pool_account_by_id_admin(acc_id)
    if not row:
        await callback.answer("Аккаунт не найден", show_alert=True)
        return
    await callback.answer("Проверяю...")
    await callback.message.edit_text(f"Проверка аккаунта <code>{html.escape(row[2])}</code>...", parse_mode="HTML")
    emoji, desc = await check_account_full_status(row[3], acc_id=acc_id)
    text, kb = _build_admin_pool_acc_card(acc_id)
    if text:
        await callback.message.edit_text(f"<i>Результат проверки: {emoji} {html.escape(desc)}</i>\n\n" + text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("adm_acc_del:"))
async def admin_pool_acc_delete(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    acc_id = int(callback.data.split(":")[1])
    delete_account_from_db(acc_id, ADMIN_ID)
    await callback.answer("Аккаунт удален из пула", show_alert=True)
    callback.data = "adm_pool:0"
    await admin_pool_list_callback(callback)


@dp.callback_query(F.data == "adm_pool_check")
async def admin_pool_check_all(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    await callback.answer()
    pool = get_all_pool_accounts()
    if not pool:
        await callback.message.edit_text("Пул пуст.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Назад", callback_data="menu:admin")]]))
        return
    await callback.message.edit_text(f"Проверка всего пула ({len(pool)} акк.)...")
    sem = asyncio.Semaphore(5)

    async def check_one(a):
        acc_id, owner_id, phone, sess, _, fn, ln, un, _, is_sh, _, _, own_fn, own_un = a
        async with sem:
            emoji, desc = await check_account_full_status(sess, acc_id=acc_id)
            return acc_id, phone, emoji, desc, own_fn, own_un, owner_id

    results = await asyncio.gather(*[check_one(a) for a in pool])
    lines = [f"<b>Проверка пула завершена ({len(results)}):</b>\n"]
    for acc_id, phone, emoji, desc, own_fn, own_un, owner_id in results[:30]:
        own_disp = format_tg_user_short(owner_id, own_fn, own_un)
        lines.append(f"{emoji} <code>{html.escape(phone)}</code> — {html.escape(desc)} ({html.escape(own_disp)})")
    if len(results) > 30:
        lines.append(f"<i>...и еще {len(results) - 30}</i>")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Удалить невалид [ERR]", callback_data="adm_pool_clean")],
        [InlineKeyboardButton(text="К пулу аккаунтов", callback_data="adm_pool:0")]
    ])
    await callback.message.edit_text("\n".join(lines), reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data == "adm_pool_clean")
async def admin_pool_clean_dead(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    pool = get_all_pool_accounts()
    deleted = 0
    for a in pool:
        if a[8] == "[ERR]":
            delete_account_from_db(a[0], ADMIN_ID)
            deleted += 1
    await callback.answer(f"Удалено невалидных аккаунтов: {deleted}", show_alert=True)
    callback.data = "adm_pool:0"
    await admin_pool_list_callback(callback)


@dp.callback_query(F.data.startswith("adm_logs:"))
async def admin_logs_view(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    await callback.answer()
    page = int(callback.data.split(":")[1])
    per_page = 10
    total = count_action_logs()
    total_pages = max(1, (total + per_page - 1) // per_page)
    page = max(0, min(page, total_pages - 1))
    rows = get_recent_action_logs(limit=per_page, offset=page * per_page)

    lines = [f"<b>Лог действий ({total})</b> | Стр. {page + 1}/{total_pages}\n"]
    if not rows:
        lines.append("Логов пока нет.")
    else:
        for r in rows:
            _, uid, u_disp, act, acc_lbl, tgt, det, created_at = r
            dt_s = format_datetime(created_at)
            block = f"• <b>{html.escape(act)}</b> [{dt_s}]\n  Кто: {html.escape(u_disp or str(uid))}"
            if acc_lbl:
                block += f"\n  Акк: <code>{html.escape(acc_lbl)}</code>"
            if tgt:
                block += f"\n  Цель: <code>{html.escape(tgt)}</code>"
            if det:
                block += f"\n  Инфо: {html.escape(det)}"
            lines.append(block)

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    nav_row = []
    if page > 0:
        nav_row.append(InlineKeyboardButton(text="<< Назад", callback_data=f"adm_logs:{page - 1}"))
    if page < total_pages - 1:
        nav_row.append(InlineKeyboardButton(text="Вперед >>", callback_data=f"adm_logs:{page + 1}"))
    if nav_row:
        kb.inline_keyboard.append(nav_row)
    if total > 0:
        kb.inline_keyboard.append([
            InlineKeyboardButton(text="Выгрузить .txt", callback_data="adm_logs_export"),
            InlineKeyboardButton(text="Очистить логи", callback_data="adm_logs_clear")
        ])
    kb.inline_keyboard.append([InlineKeyboardButton(text="В админ-панель", callback_data="menu:admin")])
    await callback.message.edit_text("\n".join(lines), reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)


@dp.callback_query(F.data == "adm_logs_export")
async def admin_logs_export_callback(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    await callback.answer()
    rows = get_recent_action_logs(limit=1000, offset=0)
    if not rows:
        await callback.answer("Логов нет", show_alert=True)
        return
    out = []
    for r in rows:
        _, uid, u_disp, act, acc_lbl, tgt, det, created_at = r
        out.append(f"[{created_at}] {act} | User: {u_disp} ({uid}) | Acc: {acc_lbl or '-'} | Target: {tgt or '-'} | {det or ''}")
    doc = BufferedInputFile("\n".join(out).encode("utf-8"), filename="action_logs.txt")
    await callback.message.answer_document(doc, caption=f"Выгрузка логов ({len(out)} записей)")


@dp.callback_query(F.data == "adm_logs_clear")
async def admin_logs_clear_callback(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("DELETE FROM action_logs")
        conn.commit()
    await callback.answer("Логи очищены", show_alert=True)
    callback.data = "adm_logs:0"
    await admin_logs_view(callback)


@dp.callback_query(F.data == "adm_sys")
async def admin_system_status_callback(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    await callback.answer()
    proxies = _all_proxy_strings()
    db_size_kb = round(os.path.getsize(DB_PATH) / 1024, 1) if os.path.exists(DB_PATH) else 0
    temp_count = 0
    temp_size_mb = 0.0
    if os.path.exists(TEMP_PHOTOS_DIR):
        for fn in os.listdir(TEMP_PHOTOS_DIR):
            fp = os.path.join(TEMP_PHOTOS_DIR, fn)
            if os.path.isfile(fp):
                temp_count += 1
                temp_size_mb += os.path.getsize(fp) / (1024 * 1024)
    ff_ok = bool(_FFMPEG_BIN and (os.path.exists(_FFMPEG_BIN) or shutil.which("ffmpeg")))
    vk_c_cnt = len(parse_netscape_cookies(get_vk_cookies_raw()))
    text = (
        "<b>Состояние системы:</b>\n\n"
        f"• Бот: @{html.escape(BOT_USERNAME or 'unknown')}\n"
        f"• Прокси в списке: <b>{len(proxies)}</b>\n"
        f"• SYSTEM_SESSION: <b>{'Задана' if SYSTEM_SESSION_ENV else 'Нет'}</b>\n"
        f"• VK_TOKEN: <b>{'Задан' if VK_TOKEN else 'Нет'}</b>\n"
        f"• VK_COOKIES: <b>{vk_c_cnt} шт.</b> (режим: {get_vk_auth_mode()})\n"
        f"• cookies.txt (YT): <b>{'OK' if os.path.exists('cookies.txt') else 'Нет'}</b>\n"
        f"• POT provider: <b>{'OK' if POT_PROVIDER_URL else 'Нет'}</b>\n"
        f"• ffmpeg: <b>{'OK' if ff_ok else 'Нет'}</b>\n"
        f"• База данных: <b>{db_size_kb} КБ</b>\n"
        f"• Временная папка: <b>{temp_count} файлов ({temp_size_mb:.2f} МБ)</b>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Очистить temp_photos", callback_data="adm_sys_clean_temp")],
        [InlineKeyboardButton(text="В админ-панель", callback_data="menu:admin")]
    ])
    await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data == "adm_sys_clean_temp")
async def admin_system_clean_temp_callback(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    removed = 0
    if os.path.exists(TEMP_PHOTOS_DIR):
        for fn in os.listdir(TEMP_PHOTOS_DIR):
            fp = os.path.join(TEMP_PHOTOS_DIR, fn)
            if os.path.isfile(fp):
                try:
                    os.remove(fp)
                    removed += 1
                except Exception:
                    pass
    await callback.answer(f"Удалено файлов: {removed}", show_alert=True)
    await admin_system_status_callback(callback)


@dp.callback_query(F.data == "adm_vk_menu")
async def admin_vk_menu_callback(callback: types.CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID: return
    await state.clear()
    await callback.answer()
    mode = get_vk_auth_mode()
    mode_ru = {"auto": "Авто (Токен -> Куки)", "token": "Только VK_TOKEN", "cookies": "Только VK_COOKIES"}[mode]
    raw_c = get_vk_cookies_raw()
    c_cnt = len(parse_netscape_cookies(raw_c))
    has_db_c = bool(get_bot_setting("vk_cookies", "").strip())
    c_src = "Из админки (БД)" if has_db_c else ("Railway (VK_COOKIES)" if VK_COOKIES_ENV else ("Файл vk_cookies.txt" if c_cnt > 0 else "Нет"))

    text = (
        "<b>Настройки парсинга VK</b>\n\n"
        f"• Режим работы: <b>{mode_ru}</b>\n"
        f"• VK_TOKEN: <b>{'Задан' if VK_TOKEN else 'Нет'}</b>\n"
        f"• VK_COOKIES: <b>{c_cnt} шт.</b> ({c_src})"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=f"{'[✓] ' if mode == 'auto' else ''}Режим: Авто", callback_data="adm_vk_mode:auto"),
            InlineKeyboardButton(text=f"{'[✓] ' if mode == 'token' else ''}Только Токен", callback_data="adm_vk_mode:token"),
            InlineKeyboardButton(text=f"{'[✓] ' if mode == 'cookies' else ''}Только Куки", callback_data="adm_vk_mode:cookies")
        ],
        [
            InlineKeyboardButton(text="Загрузить VK Cookies (.txt)", callback_data="adm_vk_upload"),
            InlineKeyboardButton(text="Проверить куки", callback_data="adm_vk_test")
        ],
    ])
    if has_db_c:
        kb.inline_keyboard.append([InlineKeyboardButton(text="Сбросить куки из БД (к Railway ENV)", callback_data="adm_vk_reset_db")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="В админ-панель", callback_data="menu:admin")])
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e).lower():
            raise


@dp.callback_query(F.data.startswith("adm_vk_mode:"))
async def admin_vk_mode_switch(callback: types.CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID: return
    new_mode = callback.data.split(":")[1]
    if new_mode == get_vk_auth_mode():
        await callback.answer("Этот режим уже активен")
        return
    set_bot_setting("vk_auth_mode", new_mode)
    await callback.answer(f"Режим VK: {new_mode}")
    await admin_vk_menu_callback(callback, state)


@dp.callback_query(F.data == "adm_vk_upload")
async def admin_vk_upload_start(callback: types.CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID: return
    await callback.answer()
    await state.set_state(AdminVKCookiesSG.waiting_for_cookies)
    await callback.message.edit_text(
        "<b>Загрузка VK Netscape Cookies</b>\n\nОтправьте <code>.txt</code> файл с куками VK или вставьте их текстом:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Отмена", callback_data="adm_vk_menu")]]),
        parse_mode="HTML"
    )


@dp.message(AdminVKCookiesSG.waiting_for_cookies, F.text | F.document)
async def admin_vk_upload_save(message: types.Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        await state.clear()
        return
    raw_text = ""
    if message.document:
        fp = os.path.join(TEMP_PHOTOS_DIR, f"vk_c_up_{message.from_user.id}.txt")
        ok = await download_tg_file(message.document, fp)
        if not ok:
            await message.answer("Не удалось скачать файл.")
            return
        try:
            with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                raw_text = f.read()
        finally:
            if os.path.exists(fp):
                try: os.remove(fp)
                except Exception: pass
    elif message.text:
        raw_text = message.text.strip()

    parsed = parse_netscape_cookies(raw_text)
    if not parsed:
        await message.answer("Не удалось распознать Netscape-куки. Проверьте формат и отправьте снова.")
        return

    set_bot_setting("vk_cookies", raw_text)
    try:
        with open("vk_cookies.txt", "w", encoding="utf-8") as f:
            f.write(raw_text)
    except Exception:
        pass
    VK_WEB_TOKEN_CACHE["token"] = None
    await state.clear()
    await message.answer(
        f"<b>Сохранено VK Cookies: {len(parsed)} шт.</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Настройки VK", callback_data="adm_vk_menu")]]),
        parse_mode="HTML"
    )


@dp.callback_query(F.data == "adm_vk_reset_db")
async def admin_vk_reset_db_cookies(callback: types.CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID: return
    set_bot_setting("vk_cookies", "")
    VK_WEB_TOKEN_CACHE["token"] = None
    await callback.answer("Куки из БД сброшены", show_alert=True)
    await admin_vk_menu_callback(callback, state)


@dp.callback_query(F.data == "adm_vk_test")
async def admin_vk_test_cookies(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    await callback.answer("Проверяю куки...")
    raw_c = get_vk_cookies_raw()
    if not parse_netscape_cookies(raw_c):
        await callback.message.answer("Куки VK не заданы.")
        return
    try:
        sess, _ = _make_vk_aiohttp_session(use_cookies=True)
    except Exception as e:
        await callback.message.answer(f"Ошибка прокси/сессии: {html.escape(str(e))}", parse_mode="HTML")
        return
    try:
        token, err = await fetch_vk_web_token_from_cookies(sess, raw_c, force_refresh=True)
        if token:
            await callback.message.answer(
                f"<b>VK Cookies валидны!</b>\nWeb-токен успешно получен (<code>{token[:14]}...</code>), будет использоваться быстрый Web API.",
                parse_mode="HTML"
            )
        else:
            prof = await _fetch_vk_profile_html_fallback(sess, "1")
            if prof:
                await callback.message.answer(
                    f"<b>Web-токен не выдан</b> ({html.escape(err)}), но <b>HTML-парсинг через куки работает!</b>",
                    parse_mode="HTML"
                )
            else:
                await callback.message.answer(
                    f"<b>Куки VK не сработали:</b> {html.escape(err)}",
                    parse_mode="HTML"
                )
    finally:
        await sess.close()


# =========================================================
# VK ХЕНДЛЕРЫ
# =========================================================

@dp.callback_query(F.data == "menu:vk_friends")
async def ask_vk_target(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback): return
    if not has_vk_credentials():
        await callback.message.answer("Не заданы ни VK_TOKEN, ни VK_COOKIES.", parse_mode="HTML")
        return
    await state.set_state(VKFriendsSG.waiting_for_vk_target)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>Собрать друзей ВКонтакте:</b>\n\n"
        "• Отправьте ссылку на аккаунт VK или ID человека\n"
        "• Или <b>отправьте .txt файл</b> с базой пользователей:",
        reply_markup=kb,
        parse_mode="HTML"
    )


@dp.message(VKFriendsSG.waiting_for_vk_target, F.text | F.document)
async def process_vk_target(message: types.Message, state: FSMContext):
    if not await check_access(message):
        await state.clear()
        return
    status_msg = await message.answer("Принято, считываю данные...")
    await state.clear()
    raw_text = ""
    file_name = "vk_batch"
    is_file_mode = False
    if message.document:
        is_file_mode = True
        file_name = message.document.file_name or "vk_import"
        file_path = os.path.join(TEMP_PHOTOS_DIR, f"vk_import_{message.from_user.id}.txt")
        try:
            download_ok = await download_tg_file(message.document, destination=file_path)
            if not download_ok:
                await status_msg.edit_text("Не удалось загрузить файл из Telegram. Попробуйте еще раз.")
                return
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                raw_text = f.read()
        except Exception as e:
            await status_msg.edit_text(f"Ошибка загрузки файла: {html.escape(str(e))}")
            return
        finally:
            if os.path.exists(file_path):
                try: os.remove(file_path)
                except Exception: pass
    elif message.text:
        raw_text = message.text.strip()
        if "\n" in raw_text:
            is_file_mode = True
    if is_file_mode:
        ids = extract_vk_ids_from_raw_text(raw_text)
        if not ids:
            await status_msg.edit_text("Не найдены корректные ссылки или ID пользователей VK.")
            return
        await status_msg.edit_text(f"Найдено: <b>{len(ids)}</b>. Парсинг...", parse_mode="HTML")
        ok, result, stats = await fetch_vk_users_from_id_list(VK_TOKEN, ids, file_title=f"База ({file_name})")
        target_label = f"Список ({len(ids)} шт., {file_name})"
    else:
        await status_msg.edit_text("Запрос информации через VK...")
        ok, result, stats = await fetch_vk_friends(VK_TOKEN, raw_text)
        target_label = raw_text
    if not ok:
        await status_msg.edit_text(f"<b>Ошибка:</b> {html.escape(result)}", parse_mode="HTML")
        return
    await notify_admin(
        message.from_user,
        "Парсинг VK",
        target=target_label,
        details=f"[{stats.get('auth_label', 'VK')}] Обработано: {stats.get('total', 0)} (онлайн: {stats.get('recent_open', 0)}, открытое ЛС: {stats.get('open_pms', 0)})"
    )
    doc = BufferedInputFile(result.encode("utf-8"), filename=f"vk_results_{stats['target_id']}.txt")
    await message.answer_document(doc)
    try: await status_msg.delete()
    except Exception: pass


@dp.message(StateFilter(None), F.document)
async def process_unsolicited_document(message: types.Message, state: FSMContext):
    current_state = await state.get_state()
    if current_state is not None:
        return
    if not await check_access(message):
        return
    doc = message.document
    if not (doc.file_name and doc.file_name.lower().endswith(('.txt', '.csv', '.log'))):
        return
    if not has_vk_credentials():
        await message.answer("Не заданы ни VK_TOKEN, ни VK_COOKIES.")
        return
    status_msg = await message.answer("Принято, считываю данные из файла...")
    file_name = doc.file_name or "vk_import"
    file_path = os.path.join(TEMP_PHOTOS_DIR, f"vk_auto_{message.from_user.id}.txt")
    try:
        download_ok = await download_tg_file(doc, destination=file_path)
        if not download_ok:
            await status_msg.edit_text("Не удалось загрузить файл из Telegram. Попробуйте еще раз.")
            return
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            raw_text = f.read()
    except Exception as e:
        await status_msg.edit_text(f"Ошибка загрузки: {html.escape(str(e))}")
        return
    finally:
        if os.path.exists(file_path):
            try: os.remove(file_path)
            except Exception: pass
    ids = extract_vk_ids_from_raw_text(raw_text)
    if not ids:
        await status_msg.edit_text("Не найдены корректные ссылки или ID VK.")
        return
    await status_msg.edit_text(f"Найдено: <b>{len(ids)}</b>. Парсинг...", parse_mode="HTML")
    ok, result, stats = await _vk_parse_with_progress(status_msg, VK_TOKEN, ids, file_title=f"База ({file_name})")
    if not ok:
        await status_msg.edit_text(f"<b>Ошибка:</b> {html.escape(result)}", parse_mode="HTML")
        return
    await notify_admin(
        message.from_user,
        "Парсинг VK (файл)",
        target=f"{file_name} ({len(ids)} ID)",
        details=f"[{stats.get('auth_label', 'VK')}] Обработано: {stats.get('total', 0)}"
    )
    doc_out = BufferedInputFile(result.encode("utf-8"), filename=f"vk_results_{stats['target_id']}.txt")
    await message.answer_document(doc_out)
    try: await status_msg.delete()
    except Exception: pass


# =========================================================
# СПИСКИ РАССЫЛОК
# =========================================================

@dp.callback_query(F.data == "menu:mailings_list")
async def show_mailings_list_cmd(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback): return
    mailings = get_user_mailings(callback.from_user.id)
    if not mailings:
        await callback.message.answer("Рассылок пока нет.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Назад в Рассылки", callback_data="menu:mailing")],
            [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]
        ]))
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for m_id, phone, status, total, success, failed, text_prev, _, _ in mailings:
        st_icon = "Работает" if status == 'running' else (
            "Пауза / Блок" if 'paused' in status or 'block' in status else (
                "Завершено" if status == 'completed' else ("Остановлено" if status == 'stopped' else "Ошибка")))
        kb.inline_keyboard.append([
            InlineKeyboardButton(text=f"#{m_id} | {phone} | {success}/{total} [{st_icon}]", callback_data=f"mail_info:{m_id}")
        ])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Очистить историю", callback_data="clear_all_mailings")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Назад в Рассылки", callback_data="menu:mailing")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])
    await callback.message.answer("<b>Ваши рассылки:</b>", reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("mail_info:"))
async def show_mailing_detail_callback(callback: types.CallbackQuery):
    m_id = int(callback.data.split(":")[1])
    m_data = get_mailing_by_id(m_id, callback.from_user.id)
    if not m_data:
        await callback.answer("Рассылка не найдена", show_alert=True)
        return
    m_id, phone, status, total, success, failed, text_prev, start_time, ended_time, _, curr_idx, _, _, _ = m_data
    info_text = (
        f"<b>Рассылка #{m_id}</b>\n"
        f"Аккаунт: <code>{html.escape(phone)}</code>\n"
        f"Статус: <b>{status}</b>\n"
        f"Прогресс: <b>{curr_idx} / {total}</b>\n"
        f"Успешно: <b>{success}</b> | Ошибки: <b>{failed}</b>\n"
        f"Текст: <i>{html.escape(text_prev[:60])}...</i>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    if status == 'running':
        kb.inline_keyboard.append([InlineKeyboardButton(text="Остановить", callback_data=f"stop_mail:{m_id}")])
    elif 'paused' in status or 'block' in status or status == 'stopped':
        kb.inline_keyboard.append([InlineKeyboardButton(text="Возобновить этим же аккаунтом", callback_data=f"resume_mail:same:{m_id}")])
        kb.inline_keyboard.append([InlineKeyboardButton(text="Возобновить ДРУГИМ аккаунтом", callback_data=f"resume_mail:pick:{m_id}")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Удалить эту рассылку", callback_data=f"del_mail:{m_id}")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Назад к списку", callback_data="menu:mailings_list")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])
    await callback.message.edit_text(info_text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("del_mail:"))
async def delete_single_mailing_callback(callback: types.CallbackQuery):
    m_id = int(callback.data.split(":")[1])
    delete_mailing_record(m_id, callback.from_user.id)
    await callback.answer("Рассылка удалена", show_alert=True)
    try:
        await callback.message.delete()
    except Exception:
        pass


@dp.callback_query(F.data == "clear_all_mailings")
async def clear_all_mailings_callback(callback: types.CallbackQuery):
    clear_user_mailings(callback.from_user.id)
    await callback.answer("Вся история рассылок очищена", show_alert=True)
    await callback.message.edit_text("История рассылок очищена.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]))


@dp.callback_query(F.data.startswith("stop_mail:"))
async def stop_specific_mailing_callback(callback: types.CallbackQuery):
    m_id = int(callback.data.split(":")[1])
    if m_id in active_mailing_tasks:
        active_mailing_tasks[m_id] = False
        await callback.answer("Запрос на остановку отправлен", show_alert=True)
    m_data = get_mailing_by_id(m_id, callback.from_user.id)
    cur_success = m_data[4] if m_data else 0
    cur_failed = m_data[5] if m_data else 0
    finish_mailing_record(m_id, cur_success, cur_failed, 'stopped')
    await show_mailing_detail_callback(callback)


# =========================================================
# ЧЕКЕР АККАУНТОВ
# =========================================================

@dp.callback_query(F.data == "menu:checker")
async def run_account_checker(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback): return
    accounts = get_user_accounts(callback.from_user.id)
    if not accounts:
        await callback.message.answer("Нет аккаунтов для проверки.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]))
        return
    status_msg = await callback.message.answer(f"Проверка {len(accounts)} аккаунтов...")
    semaphore = asyncio.Semaphore(5)

    async def check_task(acc):
        acc_id, phone, session_str, last_mailed, first_name, last_name, username, status_emoji = acc
        async with semaphore:
            emoji, desc = await check_account_full_status(session_str, acc_id=acc_id)
            refreshed = get_account_by_id(acc_id, callback.from_user.id) or acc
            return acc_id, phone, emoji, desc, refreshed[4], refreshed[5], refreshed[6]

    results = await asyncio.gather(*[check_task(acc) for acc in accounts])
    report_lines = []
    has_yellow, has_red = False, False
    for acc_id, phone, emoji, desc, first_name, last_name, username in results:
        disp_name = format_account_display_name(phone, first_name, last_name, username, emoji=emoji)
        report_lines.append(f"<code>{html.escape(disp_name)}</code> — {desc}")
        if emoji == "[WARN]": has_yellow = True
        elif emoji == "[ERR]": has_red = True
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    if has_yellow:
        kb.inline_keyboard.append([InlineKeyboardButton(text="Апелляция для всех [WARN]", callback_data="appeal_all_yellow")])
    if has_red:
        kb.inline_keyboard.append([InlineKeyboardButton(text="Удалить невалид [ERR]", callback_data="clean_dead_accs")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Назад в управление", callback_data="menu:profiles")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])
    await status_msg.edit_text("<b>Результаты проверки:</b>\n\n" + "\n".join(report_lines), reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data == "appeal_all_yellow")
async def appeal_all_yellow_callback(callback: types.CallbackQuery):
    if not await check_access(callback): return
    accounts = get_user_accounts(callback.from_user.id)
    await callback.message.edit_text("Запуск ИИ-апелляций для аккаунтов со спам-блоком...")
    semaphore = asyncio.Semaphore(3)

    async def appeal_task(acc):
        acc_id, phone, session_str, _, first_name, last_name, username, _ = acc
        async with semaphore:
            emoji, _ = await check_account_full_status(session_str, acc_id=acc_id)
            if emoji == "[WARN]":
                status, text, verification_url = await run_spambot_dialog_phase1(session_str)
                disp = format_account_display_name(phone, first_name, last_name, username, emoji=emoji)
                return acc_id, disp, status, text, verification_url
            return acc_id, phone, 'skip', None, None

    results = await asyncio.gather(*[appeal_task(acc) for acc in accounts])
    report_lines = []
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for acc_id, disp, status, text, url in results:
        if status == 'needs_verification' and url:
            report_lines.append(f"<code>{html.escape(disp)}</code>:\n <a href=\"{url}\"><b>[ ПРОЙТИ ВЕБ-КАПЧУ ]</b></a>")
            kb.inline_keyboard.append([InlineKeyboardButton(text=f"Пройти капчу ({disp})", url=url)])
            kb.inline_keyboard.append([InlineKeyboardButton(text=f"Я прошёл капчу ({disp})", callback_data=f"finish_appeal:{acc_id}")])
        elif status in ('completed', 'clean', 'pending'):
            report_lines.append(f"<code>{html.escape(disp)}</code>: {text}")
    if not report_lines:
        await callback.message.edit_text("Аккаунты со спам-блоком не найдены.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]))
        return
    kb.inline_keyboard.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])
    await callback.message.edit_text("<b>Результаты запуска ИИ-апелляций:</b>\n\n" + "\n\n".join(report_lines), reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)


@dp.callback_query(F.data == "clean_dead_accs")
async def clean_dead_accounts_callback(callback: types.CallbackQuery):
    if not await check_access(callback): return
    accounts = get_user_accounts(callback.from_user.id)
    await callback.message.edit_text("Очистка...")
    deleted = 0
    for acc in accounts:
        emoji, _ = await check_account_full_status(acc[2], acc_id=acc[0])
        if emoji == "[ERR]":
            delete_account_from_db(acc[0], callback.from_user.id)
            deleted += 1
    await callback.message.edit_text(
        f"Удалено невалидных аккаунтов: <b>{deleted}</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        parse_mode="HTML"
    )


# =========================================================
# ДОБАВЛЕНИЕ АККАУНТА
# =========================================================

@dp.callback_query(F.data == "menu:add_acc")
async def add_account_start(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback): return
    count = count_user_accounts(callback.from_user.id)
    if count >= MAX_ACCOUNTS_PER_USER:
        await callback.message.answer(f"Лимит в {MAX_ACCOUNTS_PER_USER} аккаунтов достигнут.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]))
        return
    await state.set_state(AddAccountSG.waiting_for_phone)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer("<b>Введите номер телефона:</b>\nПример: <code>+380991234567</code> или <code>+79991234567</code>", reply_markup=kb, parse_mode="HTML")


@dp.message(AddAccountSG.waiting_for_phone, F.text)
async def process_phone(message: types.Message, state: FSMContext):
    phone = message.text.strip().replace(" ", "")
    status_msg = await message.answer("Отправка кода...")
    client = TelegramClient(StringSession(), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
    try:
        await client.connect()
    except Exception:
        client = TelegramClient(StringSession(), API_ID, API_HASH, proxy=None, timeout=10, connection_retries=2)
        await client.connect()
    try:
        res = await client.send_code_request(phone)
        session_str = client.session.save()
        await state.update_data(phone=phone, phone_code_hash=res.phone_code_hash, temp_session=session_str)
        await state.set_state(AddAccountSG.waiting_for_code)
        await status_msg.edit_text(f"Введите код из Telegram для <code>{html.escape(phone)}</code>:", parse_mode="HTML")
    except Exception as e:
        await status_msg.edit_text(f"Ошибка:\n<code>{html.escape(str(e))}</code>", parse_mode="HTML")
        await state.clear()
    finally:
        await client.disconnect()


async def _finalize_added_account(message: types.Message, status_msg: types.Message, phone: str, final_session: str, me, state: FSMContext):
    fn = getattr(me, 'first_name', '') or ""
    ln = getattr(me, 'last_name', '') or ""
    un = getattr(me, 'username', '') or ""
    new_acc_id = add_account_to_db(message.from_user.id, phone, final_session, first_name=fn, last_name=ln, username=un, is_shared=1)

    set_user_access_status(
        message.from_user.id,
        "approved",
        access_source="auto",
        full_name=message.from_user.full_name,
        username=message.from_user.username,
        preserve_manual=True
    )
    if me and getattr(me, 'id', None):
        me_full = f"{fn} {ln}".strip()
        set_user_access_status(
            me.id,
            "approved",
            access_source="auto",
            full_name=me_full,
            username=un,
            preserve_manual=True
        )

    acc_label = format_account_display_name(phone, fn, ln, un)
    await notify_admin(
        message.from_user,
        "Добавлен новый аккаунт в общий пул",
        account_label=acc_label,
        details="Аккаунт автоматически отмечен как [ОБЩИЙ]",
        acc_id=new_acc_id
    )

    await state.clear()
    try: await status_msg.delete()
    except Exception: pass
    await message.answer(
        f"<b>Аккаунт {html.escape(phone)} успешно добавлен в общий пул!</b>\n"
        f"Автоматический диалог с ботом инициализирован.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        parse_mode="HTML"
    )


@dp.message(AddAccountSG.waiting_for_code, F.text)
async def process_code(message: types.Message, state: FSMContext):
    code = message.text.strip()
    data = await state.get_data()
    phone, phone_code_hash, temp_session = data["phone"], data["phone_code_hash"], data["temp_session"]
    status_msg = await message.answer("Вход...")
    client = TelegramClient(StringSession(temp_session), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
    try:
        await client.connect()
    except Exception:
        client = TelegramClient(StringSession(temp_session), API_ID, API_HASH, proxy=None, timeout=10, connection_retries=2)
        await client.connect()
    try:
        await client.sign_in(phone=phone, code=code, phone_code_hash=phone_code_hash)
        final_session = client.session.save()
        me = await client.get_me()
        bot_handle = get_bot_handle()
        if bot_handle:
            try:
                bot_peer = await client.get_entity(bot_handle)
                await client.send_message(bot_peer, '/start')
            except Exception as e:
                print(f"Ошибка отправки /start боту: {e}")
        await _finalize_added_account(message, status_msg, phone, final_session, me, state)
    except SessionPasswordNeededError:
        await state.set_state(AddAccountSG.waiting_for_2fa)
        await status_msg.edit_text("<b>Введите пароль 2FA:</b>", parse_mode="HTML")
    except Exception as e:
        await status_msg.edit_text(f"Ошибка: <code>{html.escape(str(e))}</code>", parse_mode="HTML")
        await state.clear()
    finally:
        await client.disconnect()


@dp.message(AddAccountSG.waiting_for_2fa, F.text)
async def process_2fa(message: types.Message, state: FSMContext):
    password = message.text.strip()
    data = await state.get_data()
    phone, temp_session = data["phone"], data["temp_session"]
    status_msg = await message.answer("Проверка 2FA...")
    client = TelegramClient(StringSession(temp_session), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
    try:
        await client.connect()
    except Exception:
        client = TelegramClient(StringSession(temp_session), API_ID, API_HASH, proxy=None, timeout=10, connection_retries=2)
        await client.connect()
    try:
        await client.sign_in(password=password)
        final_session = client.session.save()
        me = await client.get_me()
        bot_handle = get_bot_handle()
        if bot_handle:
            try:
                bot_peer = await client.get_entity(bot_handle)
                await client.send_message(bot_peer, '/start')
            except Exception as e:
                print(f"Ошибка отправки /start боту: {e}")
        await _finalize_added_account(message, status_msg, phone, final_session, me, state)
    except Exception as e:
        await status_msg.edit_text(f"Ошибка: <code>{html.escape(str(e))}</code>", parse_mode="HTML")
        await state.clear()
    finally:
        await client.disconnect()


# =========================================================
# ПРОСМОТР АККАУНТОВ
# =========================================================

@dp.callback_query(F.data == "menu:accounts")
async def show_my_accounts_callback(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback): return
    await show_my_accounts(callback)


async def show_my_accounts(event: Union[types.Message, types.CallbackQuery]):
    if not await check_access(event): return
    user_id = event.from_user.id
    accounts = get_user_accounts(user_id)
    msg_func = event.message.answer if isinstance(event, types.CallbackQuery) else event.answer
    if not accounts:
        await msg_func("У вас нет привязанных аккаунтов.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]))
        return
    target_msg = await msg_func("Загрузка аккаунтов...")

    async def get_acc_btn(acc):
        acc_id, phone, session_str, _, first_name, last_name, username, status_emoji = acc
        emoji = await get_account_status_emoji(session_str, acc_id=acc_id)
        refreshed = get_account_by_id(acc_id, user_id) or acc
        disp_name = format_account_display_name(phone, refreshed[4], refreshed[5], refreshed[6], emoji=emoji)
        return [InlineKeyboardButton(text=disp_name, callback_data=f"acc_info:{acc_id}")]

    buttons = await asyncio.gather(*[get_acc_btn(acc) for acc in accounts])
    buttons.append([InlineKeyboardButton(text="Назад в управление", callback_data="menu:profiles")])
    buttons.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])
    kb = InlineKeyboardMarkup(inline_keyboard=list(buttons))
    await target_msg.edit_text(f"<b>Мои аккаунты ({len(accounts)}/{MAX_ACCOUNTS_PER_USER}):</b>", reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("acc_info:"))
async def process_account_info(callback: types.CallbackQuery):
    if not await check_access(callback): return
    acc_id = int(callback.data.split(":")[1])
    acc_data = get_account_by_id(acc_id, callback.from_user.id)
    if not acc_data:
        await callback.answer("Аккаунт не найден", show_alert=True)
        return
    _, phone, session_str, last_mailed, _, _, _, status_emoji = acc_data
    await callback.message.edit_text("Получение данных...")
    client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
    try:
        await client.connect()
    except Exception:
        client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=None, timeout=10, connection_retries=2)
        await client.connect()
    try:
        if not await client.is_user_authorized():
            update_account_status_in_db(acc_id, "[ERR]")
            await callback.message.edit_text(f"[ERR] Неактивен <code>{html.escape(phone)}</code>",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="Удалить", callback_data=f"acc_del:{acc_id}")],
                    [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]
                ]), parse_mode="HTML")
            return
        me = await client.get_me()
        if me:
            update_account_profile_info(acc_id, me.first_name, me.last_name, me.username)
        info_text = (
            f"Статус: <b>{status_emoji}</b>\n"
            f"Номер: <code>{html.escape(phone)}</code>\n"
            f"Имя: {html.escape(me.first_name or '')} {html.escape(me.last_name or '')}\n"
            f"Юзернейм: @{me.username if me.username else 'Нет'}\n"
            f"ID: <code>{me.id}</code>\n"
            f"Последняя рассылка: <code>{format_datetime(last_mailed)}</code>"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Получить код входа", callback_data=f"get_code:{acc_id}")],
            [InlineKeyboardButton(text="Снять спамблок", callback_data=f"acc_appeal:{acc_id}")],
            [InlineKeyboardButton(text="Удалить", callback_data=f"acc_del:{acc_id}")],
            [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]
        ])
        await callback.message.edit_text(info_text, reply_markup=kb, parse_mode="HTML")
    except Exception as e:
        await callback.message.edit_text(f"Ошибка: {html.escape(str(e))}", parse_mode="HTML")
    finally:
        await client.disconnect()


@dp.callback_query(F.data.startswith("get_code:"))
async def process_get_login_code(callback: types.CallbackQuery):
    if not await check_access(callback): return
    acc_id = int(callback.data.split(":")[1])
    acc_data = get_account_by_id(acc_id, callback.from_user.id)
    if not acc_data:
        await callback.answer("Аккаунт не найден", show_alert=True)
        return
    _, phone, session_str, _, _, _, _, _ = acc_data
    await callback.message.edit_text(f"Подключение к <code>{html.escape(phone)}</code>...", parse_mode="HTML")
    client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
    try:
        await client.connect()
    except Exception:
        client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=None, timeout=10, connection_retries=2)
        try:
            await client.connect()
        except Exception as e:
            await callback.message.edit_text(f"Ошибка подключения: <code>{html.escape(str(e))}</code>", parse_mode="HTML")
            return
    try:
        if not await client.is_user_authorized():
            update_account_status_in_db(acc_id, "[ERR]")
            await callback.message.edit_text("Сессия недействительна.", parse_mode="HTML")
            return
        res = await fetch_telegram_login_code(client)
        if res:
            code, full_text = res
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="К аккаунту", callback_data=f"acc_info:{acc_id}")]])
            await callback.message.edit_text(
                f"<b>Код входа для {html.escape(phone)}:</b>\n\n<code>{code}</code>\n\n<b>Текст:</b>\n<i>{html.escape(full_text)}</i>",
                reply_markup=kb, parse_mode="HTML"
            )
            return
        last_msg_id = None
        msgs = await client.get_messages(777000, limit=1)
        if msgs and msgs[0]:
            last_msg_id = msgs[0].id
        start_time = asyncio.get_event_loop().time()
        timeout = 120
        kb_cancel = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Отмена", callback_data=f"acc_info:{acc_id}")]])
        while (asyncio.get_event_loop().time() - start_time) < timeout:
            remaining = int(timeout - (asyncio.get_event_loop().time() - start_time))
            try:
                await callback.message.edit_text(
                    f"<b>Ожидание кода для {html.escape(phone)} ({remaining} сек)...</b>\n\nЗапросите код входа прямо сейчас.",
                    reply_markup=kb_cancel, parse_mode="HTML"
                )
            except Exception: pass
            await asyncio.sleep(4)
            new_msgs = await client.get_messages(777000, limit=1)
            if new_msgs and new_msgs[0]:
                latest_m = new_msgs[0]
                if latest_m.id != last_msg_id or (latest_m.date and (datetime.now().timestamp() - latest_m.date.timestamp()) < 60):
                    match = re.search(r'\b(\d{5,6})\b', latest_m.text or '')
                    if match:
                        code = match.group(1)
                        kb_done = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="К аккаунту", callback_data=f"acc_info:{acc_id}")]])
                        await callback.message.edit_text(
                            f"<b>КОД ПОЛУЧЕН</b>\n\nКод для <code>{html.escape(phone)}</code>:\n<code>{code}</code>\n\n<b>Сообщение:</b>\n<i>{html.escape(latest_m.text)}</i>",
                            reply_markup=kb_done, parse_mode="HTML"
                        )
                        return
        kb_timeout = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Попробовать снова", callback_data=f"get_code:{acc_id}")],
            [InlineKeyboardButton(text="К аккаунту", callback_data=f"acc_info:{acc_id}")]
        ])
        await callback.message.edit_text("<b>Время ожидания истекло (120 сек).</b>", reply_markup=kb_timeout, parse_mode="HTML")
    except Exception as e:
        await callback.message.edit_text(f"Ошибка: <code>{html.escape(str(e))}</code>", parse_mode="HTML")
    finally:
        await client.disconnect()


@dp.callback_query(F.data.startswith("acc_appeal:"))
async def process_account_appeal(callback: types.CallbackQuery):
    if not await check_access(callback): return
    acc_id = int(callback.data.split(":")[1])
    acc_data = get_account_by_id(acc_id, callback.from_user.id)
    if not acc_data: return
    await callback.message.edit_text("ИИ ведение диалога с @SpamBot...")
    status, text, verification_url = await run_spambot_dialog_phase1(acc_data[2])
    if status == 'needs_verification' and verification_url:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Пройти капчу в браузере", url=verification_url)],
            [InlineKeyboardButton(text="Я прошёл капчу", callback_data=f"finish_appeal:{acc_id}")],
            [InlineKeyboardButton(text="К аккаунту", callback_data=f"acc_info:{acc_id}")]
        ])
        await callback.message.edit_text(
            f"<b>Требуется веб-капча:</b>\n\n <a href=\"{verification_url}\"><b>[ ССЫЛКА ]</b></a>\n\n<i>Пройдите и нажмите «Я прошёл капчу».</i>",
            reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True
        )
    else:
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Назад", callback_data=f"acc_info:{acc_id}")]])
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("finish_appeal:"))
async def process_finish_appeal(callback: types.CallbackQuery):
    if not await check_access(callback): return
    acc_id = int(callback.data.split(":")[1])
    acc_data = get_account_by_id(acc_id, callback.from_user.id)
    if not acc_data:
        await callback.answer("Аккаунт не найден", show_alert=True)
        return
    await callback.message.edit_text("ИИ завершает диалог с @SpamBot...")
    ok, text = await run_spambot_dialog_phase2(acc_data[2])
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="К аккаунту", callback_data=f"acc_info:{acc_id}")]])
    await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("acc_del:"))
async def process_account_delete(callback: types.CallbackQuery):
    if not await check_access(callback): return
    acc_id = int(callback.data.split(":")[1])
    delete_account_from_db(acc_id, callback.from_user.id)
    await callback.answer("Удалено", show_alert=True)
    try: await callback.message.delete()
    except Exception: pass


# =========================================================
# УПРАВЛЕНИЕ ПРОФИЛЯМИ
# =========================================================

@dp.callback_query(F.data == "menu:profiles")
async def profiles_hub_menu(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback): return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Мои аккаунты", callback_data="menu:accounts"), InlineKeyboardButton(text="Добавить аккаунт", callback_data="menu:add_acc")],
        [InlineKeyboardButton(text="Чекер аккаунтов", callback_data="menu:checker"), InlineKeyboardButton(text="Рассылка", callback_data="menu:mailing")],
        [InlineKeyboardButton(text="Массовое редактирование", callback_data="menu:mass_edit_start")],
        [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]
    ])
    await callback.message.answer("<b>Управление профилями и аккаунтами:</b>", reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data == "menu:mass_edit_start")
async def mass_edit_start(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback): return
    accounts = get_user_accounts(callback.from_user.id)
    if not accounts:
        await callback.message.answer("У вас нет аккаунтов.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]))
        return
    await state.set_state(MassEditSG.selecting_scope)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=f"Для ВСЕХ аккаунтов ({len(accounts)} шт)", callback_data="mass_scope:all")]])
    for acc in accounts:
        disp_name = format_account_display_name(acc[1], acc[4], acc[5], acc[6], emoji=acc[7])
        kb.inline_keyboard.append([InlineKeyboardButton(text=disp_name, callback_data=f"mass_scope:{acc[0]}")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Назад в управление", callback_data="menu:profiles")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])
    await callback.message.answer("<b>Массовое редактирование профилей:</b>\nВыберите цель:", reply_markup=kb, parse_mode="HTML")


@dp.callback_query(MassEditSG.selecting_scope, F.data.startswith("mass_scope:"))
async def process_mass_scope_choice(callback: types.CallbackQuery, state: FSMContext):
    scope = callback.data.split(":")[1]
    await state.update_data(target_scope=scope)
    await state.set_state(MassEditSG.choosing_action)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Изменить Имя, Фамилию и Bio", callback_data="mass_action:names_bio")],
        [InlineKeyboardButton(text="Сменить аватарку", callback_data="mass_action:avatars")],
        [InlineKeyboardButton(text="Установить Username", callback_data="mass_action:usernames")],
        [InlineKeyboardButton(text="Установить / Сменить 2FA", callback_data="mass_action:2fa")],
        [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]
    ])
    scope_text = "Все аккаунты" if scope == "all" else "Выбранный аккаунт"
    await callback.message.edit_text(f"<b>Цель: {scope_text}</b>\n\nВыберите действие:", reply_markup=kb, parse_mode="HTML")


@dp.callback_query(MassEditSG.choosing_action, F.data.startswith("mass_action:"))
async def process_mass_action_choice(callback: types.CallbackQuery, state: FSMContext):
    action = callback.data.split(":")[1]
    if action == "names_bio":
        await state.set_state(MassEditSG.waiting_for_names_bio)
        await callback.message.edit_text(
            "<b>Введите Имя, Фамилию и Bio через | </b>\n\nПример: <code>{Алексей|Дмитрий} | {Иванов|Петров} | Менеджер связи</code>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
            parse_mode="HTML"
        )
    elif action == "avatars":
        await state.update_data(photo_paths=[])
        await state.set_state(MassEditSG.waiting_for_photos)
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Запустить смену аватарок", callback_data="start_mass_avatars")],
            [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]
        ])
        await callback.message.edit_text("Отправьте фото для аватарок (1-20 шт), затем нажмите кнопку ниже:", reply_markup=kb, parse_mode="HTML")
    elif action == "usernames":
        await state.set_state(MassEditSG.waiting_for_usernames)
        await callback.message.edit_text("Введите список юзернеймов столбиком или шаблон вида <code>lead_{rand}</code>:", parse_mode="HTML")
    elif action == "2fa":
        await state.set_state(MassEditSG.waiting_for_2fa)
        await callback.message.edit_text("Введите новый пароль 2FA (и подсказку через |):", parse_mode="HTML")


@dp.message(MassEditSG.waiting_for_names_bio, F.text)
async def process_names_bio_input(message: types.Message, state: FSMContext):
    data = await state.get_data()
    scope = data.get("target_scope", "all")
    parts = [p.strip() for p in message.text.split("|")]
    fn = parts[0] if len(parts) > 0 else ""
    ln = parts[1] if len(parts) > 1 else ""
    bio = parts[2] if len(parts) > 2 else ""
    accounts = get_user_accounts(message.from_user.id) if scope == "all" else [get_account_by_id(int(scope), message.from_user.id)]
    accounts = [a for a in accounts if a]
    status_msg = await message.answer(f"Обновление {len(accounts)} аккаунтов...")
    for acc in accounts:
        client = TelegramClient(StringSession(acc[2]), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
        try:
            await client.connect()
            if await client.is_user_authorized():
                await client(UpdateProfileRequest(first_name=apply_spintax(fn) or None, last_name=apply_spintax(ln) or None, about=apply_spintax(bio) or None))
                me = await client.get_me()
                update_account_profile_info(acc[0], me.first_name, me.last_name, me.username)
        except Exception: pass
        finally: await client.disconnect()
        await asyncio.sleep(1.5)
    await status_msg.edit_text("<b>Профили обновлены!</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]), parse_mode="HTML")
    await state.clear()


@dp.message(MassEditSG.waiting_for_photos, F.photo)
async def collect_mass_avatars(message: types.Message, state: FSMContext):
    data = await state.get_data()
    photo_paths = data.get("photo_paths", [])
    if len(photo_paths) >= 20: return
    photo = message.photo[-1]
    file_path = os.path.join(TEMP_PHOTOS_DIR, f"av_{message.from_user.id}_{len(photo_paths)}.jpg")
    await download_tg_file(photo, destination=file_path)
    photo_paths.append(file_path)
    await state.update_data(photo_paths=photo_paths)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Запустить смену аватарок", callback_data="start_mass_avatars")],
        [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]
    ])
    await message.answer(f"Загружено аватарок: <b>{len(photo_paths)}</b>", reply_markup=kb, parse_mode="HTML")


@dp.callback_query(MassEditSG.waiting_for_photos, F.data == "start_mass_avatars")
async def run_mass_avatars_upload(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    photo_paths = data.get("photo_paths", [])
    scope = data.get("target_scope", "all")
    if not photo_paths: return
    accounts = get_user_accounts(callback.from_user.id) if scope == "all" else [get_account_by_id(int(scope), callback.from_user.id)]
    accounts = [a for a in accounts if a]
    await callback.message.edit_text(f"Смена аватарок на {len(accounts)} аккаунтах...")
    for acc in accounts:
        chosen = random.choice(photo_paths)
        client = TelegramClient(StringSession(acc[2]), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
        try:
            await client.connect()
            if await client.is_user_authorized():
                file = await client.upload_file(chosen)
                await client(UploadProfilePhotoRequest(file=file))
        except Exception: pass
        finally: await client.disconnect()
        await asyncio.sleep(2.0)
    for p in photo_paths:
        if os.path.exists(p):
            try: os.remove(p)
            except Exception: pass
    await callback.message.edit_text("<b>Смена аватарок завершена!</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]), parse_mode="HTML")
    await state.clear()


@dp.message(MassEditSG.waiting_for_usernames, F.text)
async def process_usernames_input(message: types.Message, state: FSMContext):
    data = await state.get_data()
    scope = data.get("target_scope", "all")
    text = message.text.strip()
    accounts = get_user_accounts(message.from_user.id) if scope == "all" else [get_account_by_id(int(scope), message.from_user.id)]
    accounts = [a for a in accounts if a]
    is_pattern = "{rand}" in text
    usernames_list = [u.strip().lstrip("@") for u in text.split("\n") if u.strip()]
    status_msg = await message.answer(f"Установка юзернеймов для {len(accounts)} аккаунтов...")
    for idx, acc in enumerate(accounts):
        if is_pattern:
            rand_suffix = "".join(random.choices("abcdefghijklmnopqrstuvwxyz0123456789", k=6))
            target_username = text.replace("{rand}", rand_suffix).strip().lstrip("@")
        elif idx < len(usernames_list):
            target_username = usernames_list[idx]
        else: break
        client = TelegramClient(StringSession(acc[2]), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
        try:
            await client.connect()
            if await client.is_user_authorized():
                await client(UpdateUsernameRequest(username=target_username))
                me = await client.get_me()
                update_account_profile_info(acc[0], me.first_name, me.last_name, me.username)
        except Exception: pass
        finally: await client.disconnect()
        await asyncio.sleep(2.0)
    await status_msg.edit_text("<b>Юзернеймы установлены!</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]), parse_mode="HTML")
    await state.clear()


@dp.message(MassEditSG.waiting_for_2fa, F.text)
async def process_2fa_input(message: types.Message, state: FSMContext):
    data = await state.get_data()
    scope = data.get("target_scope", "all")
    parts = [p.strip() for p in message.text.split("|")]
    pwd = parts[0]
    hint = parts[1] if len(parts) > 1 else ""
    accounts = get_user_accounts(message.from_user.id) if scope == "all" else [get_account_by_id(int(scope), message.from_user.id)]
    accounts = [a for a in accounts if a]
    status_msg = await message.answer(f"Настройка 2FA для {len(accounts)} аккаунтов...")
    for acc in accounts:
        client = TelegramClient(StringSession(acc[2]), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
        try:
            await client.connect()
            if await client.is_user_authorized():
                await client.edit_2fa(new_password=pwd, hint=hint)
        except Exception: pass
        finally: await client.disconnect()
        await asyncio.sleep(1.5)
    await status_msg.edit_text("<b>2FA настроен!</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]), parse_mode="HTML")
    await state.clear()
    # =========================================================
# ИНВАЙТИНГ
# =========================================================

@dp.callback_query(F.data == "menu:inviting")
async def start_inviting_flow(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback): return
    pool_accounts = get_shared_pool_accounts(preferred_owner_id=callback.from_user.id)
    has_system_acc = bool(SYSTEM_SESSION_ENV)
    if not pool_accounts and not has_system_acc:
        await callback.message.answer("<b>Для инвайтинга нужен хотя бы 1 аккаунт в пуле.</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]), parse_mode="HTML")
        return
    await state.set_state(InvitingSG.waiting_for_target_chat)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>Модуль Инвайтинга в Канал/Группу</b>\n\n"
        "Отправьте ссылку или юзернейм целевой группы/Канала:",
        reply_markup=kb, parse_mode="HTML"
    )


@dp.message(InvitingSG.waiting_for_target_chat, F.text)
async def process_inviting_target_chat(message: types.Message, state: FSMContext):
    target_chat = message.text.strip()
    await state.update_data(target_chat=target_chat)
    await state.set_state(InvitingSG.waiting_for_users_list)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await message.answer(
        "<b>Отправьте список юзеров для инвайтинга:</b>\n\nЮзернеймы столбиком или .txt файл.",
        reply_markup=kb, parse_mode="HTML"
    )


@dp.message(InvitingSG.waiting_for_users_list, F.text | F.document)
async def process_inviting_users_input(message: types.Message, state: FSMContext):
    users_raw = []
    if message.document:
        if not (message.document.file_name and message.document.file_name.lower().endswith(('.txt', '.csv'))):
            await message.answer("Пожалуйста, отправьте .txt файл")
            return
        file_path = os.path.join(TEMP_PHOTOS_DIR, f"invite_users_{message.from_user.id}.txt")
        download_ok = await download_tg_file(message.document, destination=file_path)
        if not download_ok:
            await message.answer("Не удалось загрузить файл из Telegram.")
            return
        try:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                users_raw = f.readlines()
        except Exception as e:
            await message.answer(f"Ошибка чтения: {html.escape(str(e))}")
            await state.clear()
            return
        finally:
            if os.path.exists(file_path):
                try: os.remove(file_path)
                except Exception: pass
    elif message.text:
        users_raw = message.text.strip().split("\n")
    cleaned_users = []
    for line in users_raw:
        u = line.strip()
        if u:
            if not u.startswith("@"):
                u = f"@{u}"
            cleaned_users.append(u)
    cleaned_users = list(dict.fromkeys(cleaned_users))
    if not cleaned_users:
        await message.answer("Список пуст. Введите снова:")
        return
    data = await state.get_data()
    target_chat = data.get("target_chat")
    await state.update_data(cleaned_users=cleaned_users)
    await state.set_state(InvitingSG.confirm)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Запустить Инвайтинг", callback_data="start_inviting_now")],
        [InlineKeyboardButton(text="Отмена", callback_data="menu:close")]
    ])
    await message.answer(
        f"<b>Подтверждение:</b>\n\nЦелевой чат: <code>{html.escape(target_chat)}</code>\nУчастников: <b>{len(cleaned_users)}</b>",
        reply_markup=kb, parse_mode="HTML"
    )


@dp.callback_query(InvitingSG.confirm, F.data == "start_inviting_now")
async def process_start_inviting(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    target_chat = data.get("target_chat")
    cleaned_users = data.get("cleaned_users", [])
    asyncio.create_task(run_background_inviting(callback.from_user, target_chat, cleaned_users))
    await state.clear()
    await callback.message.edit_text("<b>Инвайтинг запущен в фоновом режиме!</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        parse_mode="HTML")


async def run_background_inviting(actor: Union[types.User, int], target_chat_raw: str, users_list: List[str]):
    user_id = actor if isinstance(actor, int) else actor.id
    pool_rows = get_shared_pool_accounts(preferred_owner_id=user_id)
    accounts = [(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7]) for r in pool_rows]
    if not accounts and SYSTEM_SESSION_ENV:
        accounts = [(0, "Системный аккаунт", SYSTEM_SESSION_ENV, None, "System", "Account", "", "[OK]")]
    if not accounts:
        return
    status_msg = await bot.send_message(user_id, "<b>Подготовка...</b>", parse_mode="HTML")
    success_count = not_found_count = privacy_restricted_count = already_participant_count = failed_count = 0
    account_idx = 0

    async def get_working_client(acc_tuple):
        acc_id, phone, session_str, _, _, _, _, _ = acc_tuple
        c = await _connect_telethon_with_fallback(session_str)
        if c:
            try:
                if await c.is_user_authorized():
                    update_account_last_used(acc_id)
                    return c, phone, acc_id
                await c.disconnect()
            except Exception:
                try: await c.disconnect()
                except Exception: pass
        return None, phone, acc_id

    client = None
    phone = ""
    acc_id = 0
    for idx_try, acc_try in enumerate(accounts):
        client, phone, acc_id = await get_working_client(acc_try)
        if client:
            account_idx = idx_try
            break

    if not client:
        await status_msg.edit_text("<b>Ошибка подключения аккаунтов.</b>", parse_mode="HTML")
        return

    await notify_admin(
        actor,
        "Запуск инвайтинга",
        target=target_chat_raw,
        account_label=phone,
        details=f"База: {len(users_list)} чел.",
        acc_id=acc_id
    )

    target_entity = None
    try:
        clean_target = target_chat_raw.strip().replace("https://t.me/", "").replace("http://t.me/", "").replace("t.me/", "").lstrip("@").split("/")[0].split("?")[0]
        if "+" in target_chat_raw or "joinchat/" in target_chat_raw:
            invite_hash = target_chat_raw.split("+")[-1].split("?")[0].split("/")[0].strip() if "+" in target_chat_raw else target_chat_raw.split("joinchat/")[-1].split("?")[0].split("/")[0].strip()
            res = await client(ImportChatInviteRequest(invite_hash))
            target_entity = res.chats[0] if hasattr(res, 'chats') and res.chats else res.updates.chats[0]
        else:
            try:
                res = await client(ResolveUsernameRequest(clean_target))
                if getattr(res, 'chats', None):
                    target_entity = res.chats[0]
            except Exception: pass
            if not target_entity:
                target_entity = await client.get_entity(clean_target)
            try:
                await client(JoinChannelRequest(channel=target_entity))
            except Exception: pass
    except Exception as e:
        await status_msg.edit_text(f"<b>Ошибка:</b>\n<code>{html.escape(str(e))}</code>", parse_mode="HTML")
        if client: await client.disconnect()
        return
    invites_per_account = 0
    MAX_INVITES_PER_ACC = 8
    for u_idx, raw_user_str in enumerate(users_list):
        if invites_per_account >= MAX_INVITES_PER_ACC:
            try: await client.disconnect()
            except Exception: pass
            account_idx = (account_idx + 1) % len(accounts)
            current_acc = accounts[account_idx]
            client, phone, acc_id = await get_working_client(current_acc)
            invites_per_account = 0
            if not client: break
            try: await client(JoinChannelRequest(channel=target_entity))
            except Exception: pass
        clean_user = raw_user_str.strip().replace("https://t.me/", "").replace("http://t.me/", "").replace("t.me/", "").lstrip("@").split("/")[0].split("?")[0]
        if not clean_user: continue
        u_entity = None
        try:
            res_u = await client(ResolveUsernameRequest(clean_user))
            if getattr(res_u, 'users', None) and len(res_u.users) > 0:
                u_entity = res_u.users[0]
        except Exception: pass
        if not u_entity:
            try: u_entity = await client.get_entity(clean_user)
            except Exception: pass
        if not u_entity and len(accounts) > 1:
            for alt_acc in accounts:
                if alt_acc[0] == acc_id: continue
                alt_client, _, _ = await get_working_client(alt_acc)
                if alt_client:
                    try:
                        res_alt = await alt_client(ResolveUsernameRequest(clean_user))
                        if getattr(res_alt, 'users', None) and len(res_alt.users) > 0:
                            u_entity = res_alt.users[0]
                    except Exception: pass
                    finally:
                        try: await alt_client.disconnect()
                        except Exception: pass
                if u_entity: break
        if not u_entity:
            not_found_count += 1
            continue
        try:
            if getattr(target_entity, 'broadcast', False) or getattr(target_entity, 'megagroup', False):
                await client(InviteToChannelRequest(channel=target_entity, users=[u_entity]))
            else:
                await client(AddChatUserRequest(chat_id=target_entity.id, user_id=u_entity, fwd_limit=10))
            success_count += 1
            invites_per_account += 1
        except UserPrivacyRestrictedError:
            privacy_restricted_count += 1
        except UserAlreadyParticipantError:
            already_participant_count += 1
        except (UserNotMutualContactError, UserChannelsTooMuchError):
            failed_count += 1
        except (PeerFloodError, FloodWaitError):
            update_account_status_in_db(acc_id, "[WARN]")
            invites_per_account = MAX_INVITES_PER_ACC
            failed_count += 1
        except Exception as e:
            print(f"Ошибка инвайта {clean_user}: {e}")
            failed_count += 1
        if (u_idx + 1) % 3 == 0 or u_idx == len(users_list) - 1:
            try:
                await status_msg.edit_text(
                    f"<b>Инвайтинг ({u_idx + 1}/{len(users_list)})...</b>\n\n"
                    f"Успешно: <b>{success_count}</b>\n"
                    f"Скрыты/Не найдены: <b>{not_found_count}</b>\n"
                    f"Privacy: <b>{privacy_restricted_count}</b>\n"
                    f"Уже в чате: <b>{already_participant_count}</b>\n"
                    f"Ошибки: <b>{failed_count}</b>",
                    parse_mode="HTML"
                )
            except Exception: pass
        await asyncio.sleep(random.uniform(12.0, 22.0))
    if client:
        try: await client.disconnect()
        except Exception: pass
    await status_msg.edit_text(
        f"<b>Инвайтинг завершен!</b>\n\n"
        f"Успешно: <b>{success_count}</b>\n"
        f"Скрыты/Не найдены: <b>{not_found_count}</b>\n"
        f"Privacy: <b>{privacy_restricted_count}</b>\n"
        f"Уже в чате: <b>{already_participant_count}</b>\n"
        f"Ошибки: <b>{failed_count}</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        parse_mode="HTML"
    )


# =========================================================
# ПОИСК ПО НОМЕРАМ
# =========================================================

@dp.callback_query(F.data == "menu:phones")
async def phone_search_cmd(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback): return
    await state.set_state(PhoneSearchSG.waiting_for_phones)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer("Отправьте номера телефонов в столбик или .txt файл.", reply_markup=kb, parse_mode="HTML")


async def execute_phone_search_process(actor: Union[types.User, int], raw_content: str, status_msg: types.Message):
    user_id = actor if isinstance(actor, int) else actor.id
    lines = raw_content.splitlines()
    unique_clean_phones = []
    for line in lines:
        line_clean = line.strip()
        if not line_clean: continue
        digits = normalize_phone_number(line_clean)
        if digits and digits not in unique_clean_phones:
            unique_clean_phones.append(digits)
    if not unique_clean_phones:
        await status_msg.edit_text("<b>Номера не обнаружены.</b>", parse_mode="HTML")
        return

    pool_entries = []
    seen_sessions = set()
    if SYSTEM_SESSION_ENV:
        pool_entries.append((0, "Системный аккаунт", SYSTEM_SESSION_ENV))
        seen_sessions.add(SYSTEM_SESSION_ENV)
    for row in get_shared_pool_accounts(preferred_owner_id=user_id):
        if row[2] not in seen_sessions:
            seen_sessions.add(row[2])
            pool_entries.append((row[0], format_account_display_name(row[1], row[4], row[5], row[6]), row[2]))

    if not pool_entries:
        await status_msg.edit_text("<b>Нет доступных аккаунтов.</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]), parse_mode="HTML")
        return

    found_usernames = {}
    used_accounts_labels = []
    last_acc_id = None
    unresolved_phones = unique_clean_phones.copy()
    for acc_id, acc_label, session_str in pool_entries:
        if not unresolved_phones: break
        client = await _connect_telethon_with_fallback(session_str)
        if not client:
            continue
        try:
            if not await client.is_user_authorized():
                if acc_id > 0:
                    update_account_status_in_db(acc_id, "[ERR]")
                await client.disconnect()
                continue
        except Exception:
            continue
        if acc_id > 0:
            update_account_last_used(acc_id)
        used_accounts_labels.append(acc_label)
        last_acc_id = acc_id
        try: await client(ResetSavedRequest())
        except Exception: pass
        try:
            saved = await client(GetContactsRequest(hash=0))
            if hasattr(saved, 'users') and saved.users:
                await client(DeleteContactsRequest(id=[u.id for u in saved.users]))
        except Exception: pass
        chunk_size = 50
        still_unresolved = []
        for i in range(0, len(unresolved_phones), chunk_size):
            chunk = unresolved_phones[i:i + chunk_size]
            client_id_to_phone = {}
            contacts_to_import = []
            for cid_idx, ph in enumerate(chunk):
                cid = cid_idx + 1000
                client_id_to_phone[cid] = ph
                contacts_to_import.append(InputPhoneContact(client_id=cid, phone=f"+{ph}", first_name=f"C_{cid}", last_name=""))
            try:
                res = await client(ImportContactsRequest(contacts=contacts_to_import))
                users_list = getattr(res, 'users', [])
                imported_list = getattr(res, 'imported', [])
                imported_user_ids = {imp.client_id: imp.user_id for imp in imported_list}
                imported_users_map = {u.id: u for u in users_list if u}
                found_user_objects = []
                for cid, uid in imported_user_ids.items():
                    if cid in client_id_to_phone:
                        ph = client_id_to_phone[cid]
                        u_obj = imported_users_map.get(uid)
                        if u_obj:
                            found_user_objects.append((ph, u_obj))
                for u in users_list:
                    if not u: continue
                    u_phone = getattr(u, 'phone', '') or ''
                    u_phone_clean = normalize_phone_number(u_phone)
                    if u_phone_clean and u_phone_clean in chunk:
                        found_user_objects.append((u_phone_clean, u))
                user_inputs = []
                for ph, u_obj in found_user_objects:
                    username = getattr(u_obj, 'username', None)
                    if username:
                        found_usernames[ph] = f"@{username.lstrip('@')}"
                    elif getattr(u_obj, 'access_hash', None):
                        user_inputs.append((ph, InputUser(user_id=u_obj.id, access_hash=u_obj.access_hash)))
                    else:
                        full_name = f"{getattr(u_obj, 'first_name', '')} {getattr(u_obj, 'last_name', '')}".strip()
                        found_usernames[ph] = f"ID:{u_obj.id} ({full_name})"
                if user_inputs:
                    try:
                        full_users = await client(GetUsersRequest(id=[inp[1] for inp in user_inputs]))
                        for idx_inp, full_u in enumerate(full_users):
                            ph = user_inputs[idx_inp][0]
                            if getattr(full_u, 'username', None):
                                found_usernames[ph] = f"@{full_u.username.lstrip('@')}"
                            else:
                                full_name = f"{getattr(full_u, 'first_name', '')} {getattr(full_u, 'last_name', '')}".strip()
                                found_usernames[ph] = f"ID:{full_u.id} ({full_name})"
                    except Exception: pass
                if users_list:
                    try: await client(DeleteContactsRequest(id=[u.id for u in users_list]))
                    except Exception: pass
                for ph in chunk:
                    if ph not in found_usernames:
                        still_unresolved.append(ph)
            except FloodWaitError:
                still_unresolved.extend(chunk)
                await asyncio.sleep(2)
                break
            except Exception as e:
                print(f"Ошибка импорта контактов: {e}")
                still_unresolved.extend(chunk)
            await asyncio.sleep(random.uniform(1.2, 2.0))
        unresolved_phones = still_unresolved
        try: await client.disconnect()
        except Exception: pass

    await notify_admin(
        actor,
        "Поиск по номерам",
        target=f"Номеров: {len(unique_clean_phones)}",
        account_label=", ".join(used_accounts_labels[:3]) if used_accounts_labels else "Нет",
        details=f"Найдено профилей: {len(found_usernames)} из {len(unique_clean_phones)}",
        acc_id=last_acc_id
    )

    result_lines = []
    for line in lines:
        line_str = line.rstrip()
        line_clean = line_str.strip()
        if not line_clean:
            result_lines.append("")
            continue
        digits = normalize_phone_number(line_clean)
        if digits and digits in found_usernames:
            result_lines.append(f"{line_str} {found_usernames[digits]}")
        else:
            result_lines.append(line_str)
    output_text = "\n".join(result_lines)
    doc = BufferedInputFile(output_text.encode("utf-8"), filename=f"phone_results_{user_id}.txt")
    await status_msg.answer_document(doc)
    try: await status_msg.delete()
    except Exception: pass


@dp.message(PhoneSearchSG.waiting_for_phones, F.text | F.document)
async def process_phone_search_input(message: types.Message, state: FSMContext):
    if not await check_access(message):
        await state.clear()
        return
    raw_text = ""
    if message.document:
        if not (message.document.file_name and message.document.file_name.lower().endswith(('.txt', '.csv'))):
            await message.answer("Отправьте .txt файл")
            return
        file_path = os.path.join(TEMP_PHOTOS_DIR, f"phones_in_{message.from_user.id}.txt")
        download_ok = await download_tg_file(message.document, destination=file_path)
        if not download_ok:
            await message.answer("Не удалось загрузить файл из Telegram.")
            return
        try:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                raw_text = f.read()
        finally:
            if os.path.exists(file_path): os.remove(file_path)
    elif message.text:
        raw_text = message.text
    status_msg = await message.answer("Поиск...")
    await state.clear()
    await execute_phone_search_process(message.from_user, raw_text, status_msg)


# =========================================================
# СБОР КОММЕНТАРИЕВ (ПОСТЫ/КАНАЛЫ, БИО, ЖИВОСТЬ, ОТКР. КОММЕНТЫ)
# =========================================================

comments_pending_requests: Dict[str, dict] = {}
active_comments_tasks: Dict[str, bool] = {}


@dp.callback_query(F.data == "menu:comments")
async def ask_channel(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback): return
    await state.set_state(CommentsCollectSG.waiting_for_link)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>Сбор комментаторов / каналов и подарков:</b>\n\n"
        "Отправьте ссылку на канал, чат, конкретный пост (<code>t.me/канал/123</code>) или профиль (<code>@username</code>):",
        reply_markup=kb,
        parse_mode="HTML"
    )


def _parse_tg_link(raw_text: str) -> dict:
    s = raw_text.strip()
    is_invite = ("+" in s or "joinchat/" in s)
    if is_invite:
        return {"raw": s, "username": "", "post_id": None, "private_chat_id": None, "is_invite": True}

    c_match = re.search(r'(?:t\.me|telegram\.me|telegram\.dog)/c/(\d+)(?:/(\d+))?', s, re.IGNORECASE)
    if c_match:
        cid = int(c_match.group(1))
        pid = int(c_match.group(2)) if c_match.group(2) else None
        return {"raw": s, "username": "", "post_id": pid, "private_chat_id": cid, "is_invite": False}

    cleaned = re.sub(r'^https?://(www\.)?(t\.me|telegram\.me|telegram\.dog)/', '', s, flags=re.IGNORECASE)
    cleaned = re.sub(r'^(t\.me|telegram\.me|telegram\.dog)/', '', cleaned, flags=re.IGNORECASE)
    if cleaned.lower().startswith("s/"):
        cleaned = cleaned[2:]
    cleaned = cleaned.split("?")[0].strip("/")
    parts = [p for p in cleaned.split("/") if p]
    username = parts[0].lstrip("@").strip() if parts else ""
    post_id = None
    if len(parts) >= 2 and parts[1].isdigit():
        post_id = int(parts[1])
    return {"raw": s, "username": username, "post_id": post_id, "private_chat_id": None, "is_invite": False}


def _extract_tg_target(raw_text: str) -> str:
    return _parse_tg_link(raw_text)["username"]


@dp.message(CommentsCollectSG.waiting_for_link, F.text)
async def process_comments_link_input(message: types.Message, state: FSMContext):
    if not await check_access(message):
        await state.clear()
        return
    text = message.text.strip()
    if not (
        text.startswith("https://t.me/")
        or text.startswith("http://t.me/")
        or text.startswith("t.me/")
        or text.startswith("https://telegram.me/")
        or text.startswith("telegram.me/")
        or text.startswith("@")
        or text.startswith("+")
        or re.match(r'^[a-zA-Z0-9_]{4,32}$', text)
    ):
        await message.answer("Некорректная ссылка. Попробуйте снова.")
        return

    parsed = _parse_tg_link(text)
    clean_username = parsed["username"]
    if not parsed["is_invite"] and clean_username and re.search(r'[а-яА-ЯёЁ]', clean_username):
        await message.answer(
            f"<b>Ошибка в ссылке:</b> в юзернейме <code>{html.escape(clean_username)}</code> есть русские буквы (кириллица).\n"
            "Юзернеймы в Telegram бывают только на латинице.",
            parse_mode="HTML"
        )
        return

    await state.clear()
    req_key = f"cm_{message.from_user.id}_{int(datetime.now().timestamp())}"
    comments_pending_requests[req_key] = parsed
    range_mode = "post" if parsed["post_id"] else "all"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Быстрый сбор (только юзеры)", callback_data=f"comments_mode:{req_key}:fast:{range_mode}")],
        [InlineKeyboardButton(text="Сбор + каналы, Био и Живые", callback_data=f"comments_mode:{req_key}:channels:{range_mode}")],
        [InlineKeyboardButton(text="Отмена", callback_data="menu:close")]
    ])
    await message.answer(
        f"<b>Цель:</b> <code>{html.escape(text)}</code>\n\n"
        "Выберите режим сбора:\n"
        "• <b>Быстрый сбор</b> — только юзеры (живые и неактивные, без ботов и удалённых).\n"
        "• <b>Сбор + каналы, Био и Живые</b> — проверяет живых на канал в профиле, ссылки в Био и открытость комментариев.",
        reply_markup=kb,
        parse_mode="HTML"
    )


@dp.callback_query(F.data.startswith("comments_mode:"))
async def process_comments_mode_choice(callback: types.CallbackQuery):
    if not await check_access(callback):
        return
    await callback.answer()
    parts = callback.data.split(":")
    if len(parts) != 4:
        return
    _, req_key, mode, range_mode = parts
    parsed = comments_pending_requests.pop(req_key, None)
    if not parsed:
        await callback.message.edit_text("Запрос устарел. Отправьте ссылку заново.")
        return
    status_msg = await callback.message.edit_text("Запуск сбора...")
    asyncio.create_task(run_comments_collection(callback.message, callback.from_user, parsed, status_msg, mode=mode, range_mode=range_mode))


@dp.callback_query(F.data.startswith("stop_comments:"))
async def stop_comments_collection_callback(callback: types.CallbackQuery):
    task_key = callback.data.split(":", 1)[1]
    if task_key in active_comments_tasks:
        active_comments_tasks[task_key] = False
        await callback.answer("Останавливаю и выгружаю собранное...", show_alert=True)
    else:
        await callback.answer("Задача уже завершена", show_alert=True)


async def _resolve_entity_on_client(client: TelegramClient, parsed: dict):
    text = parsed["raw"]
    clean_username = parsed["username"]
    private_cid = parsed.get("private_chat_id")

    if parsed.get("is_invite"):
        invite_hash = (
            text.split("+")[-1].split("?")[0].split("/")[0].strip()
            if "+" in text
            else text.split("joinchat/")[-1].split("?")[0].split("/")[0].strip()
        )
        try:
            res = await client(ImportChatInviteRequest(invite_hash))
            return res.chats[0] if hasattr(res, 'chats') and res.chats else res.updates.chats[0]
        except UserAlreadyParticipantError:
            check = await client(CheckChatInviteRequest(invite_hash))
            return getattr(check, 'chat', None)

    if private_cid:
        return await client.get_entity(int(f"-100{private_cid}"))

    last_err = None
    try:
        res = await client(ResolveUsernameRequest(clean_username))
        if getattr(res, 'chats', None):
            return res.chats[0]
        if getattr(res, 'users', None):
            return res.users[0]
    except Exception as e:
        last_err = e
        print(f"[ResolveUsernameRequest '{clean_username}'] {type(e).__name__}: {e}")

    for variant in (clean_username, f"@{clean_username}", text):
        try:
            ent = await client.get_entity(variant)
            if ent:
                return ent
        except Exception as e:
            last_err = e

    if last_err:
        raise last_err
    raise ValueError(f'No user has "{clean_username}" as username')


def _is_user_alive(u: User) -> tuple[bool, bool]:
    is_pro = bool(getattr(u, 'premium', False))
    st = getattr(u, 'status', None)
    if isinstance(st, (UserStatusOnline, UserStatusRecently, UserStatusLastWeek)):
        return True, is_pro
    if isinstance(st, UserStatusOffline):
        was_online = getattr(st, 'was_online', None)
        if was_online:
            try:
                if was_online.tzinfo is not None:
                    days_ago = (datetime.now(was_online.tzinfo) - was_online).total_seconds() / 86400.0
                else:
                    days_ago = (datetime.utcnow() - was_online).total_seconds() / 86400.0
                return (days_ago <= 14.0), is_pro
            except Exception:
                return False, is_pro
        return False, is_pro
    if isinstance(st, UserStatusLastMonth):
        return False, is_pro
    return False, is_pro


def _format_user_disp(u: User) -> str:
    is_pro = bool(getattr(u, 'premium', False))
    un = getattr(u, 'username', None)
    if un:
        base = f"@{un}"
    else:
        full_name = f"{getattr(u, 'first_name', '') or ''} {getattr(u, 'last_name', '') or ''}".strip()
        base = f"ID:{u.id} ({full_name})" if full_name else f"ID:{u.id}"
    return f"{base} [PRO]" if is_pro else base


def _extract_bio_refs(about_text: str, own_username: Optional[str] = None) -> tuple[List[str], List[str]]:
    if not about_text:
        return [], []
    own_low = (own_username or "").strip().lstrip("@").lower()
    slugs = []
    seen_slugs = set()
    invites_or_other = []
    seen_other = set()

    for m in re.finditer(r'(?:https?://)?(?:t\.me|telegram\.me)/(\+[a-zA-Z0-9_-]+)', about_text, re.IGNORECASE):
        inv = f"https://t.me/{m.group(1)}"
        if inv not in seen_other:
            seen_other.add(inv)
            invites_or_other.append(inv)

    for m in re.finditer(r'(?:https?://)?(?:t\.me|telegram\.me)/([a-zA-Z0-9_]{4,32})', about_text, re.IGNORECASE):
        slug = m.group(1)
        if slug.lower() in ("joinchat", "s", "c", "share", "addstickers", "proxy"):
            continue
        if slug.lower() != own_low and slug.lower() not in seen_slugs:
            seen_slugs.add(slug.lower())
            slugs.append(slug)

    for m in re.finditer(r'(?<![a-zA-Z0-9._%+-])@([a-zA-Z][a-zA-Z0-9_]{3,31})', about_text):
        slug = m.group(1)
        if slug.lower() != own_low and slug.lower() not in seen_slugs:
            seen_slugs.add(slug.lower())
            slugs.append(slug)

    return slugs, invites_or_other


async def _inspect_channel_cached(
    client: TelegramClient,
    ch_target,
    ch_cache: Dict[str, dict]
) -> Optional[dict]:
    if isinstance(ch_target, Channel):
        cache_key = f"id:{ch_target.id}"
    elif isinstance(ch_target, int):
        cache_key = f"id:{ch_target}"
    else:
        cache_key = f"slug:{str(ch_target).lower()}"

    if cache_key in ch_cache:
        return ch_cache[cache_key]

    try:
        full_ch = await client(GetFullChannelRequest(ch_target))
        chats = getattr(full_ch, 'chats', []) or []
        ch_ent = chats[0] if chats else (ch_target if isinstance(ch_target, Channel) else None)
        if not ch_ent:
            ch_cache[cache_key] = None
            return None
        ch_id = ch_ent.id
        ch_un = getattr(ch_ent, 'username', None)
        ch_title = re.sub(r'\s+', ' ', (getattr(ch_ent, 'title', '') or '')).strip()
        ch_link = f"https://t.me/{ch_un}" if ch_un else f"https://t.me/c/{ch_id}"
        linked_id = getattr(full_ch.full_chat, 'linked_chat_id', None)
        subs = int(getattr(full_ch.full_chat, 'participants_count', 0) or 0)
        info = {
            "id": ch_id,
            "link": ch_link,
            "title": ch_title,
            "comments_open": bool(linked_id),
            "subs": subs,
        }
        ch_cache[cache_key] = info
        ch_cache[f"id:{ch_id}"] = info
        if ch_un:
            ch_cache[f"slug:{ch_un.lower()}"] = info
        return info
    except FloodWaitError:
        raise
    except Exception:
        ch_cache[cache_key] = None
        return None


async def _scan_users_and_channels(
    parser_client: TelegramClient,
    should_disconnect: bool,
    acc_id: Optional[int],
    acc_label: str,
    user_id: int,
    alive_users: Dict[int, User],
    sender_channels: Dict[int, Channel],
    status_msg: types.Message,
    task_key: str
):
    users_list = list(alive_users.values())
    total_u = len(users_list)
    active_comments_tasks[task_key] = True
    stop_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Стоп и выгрузить", callback_data=f"stop_comments:{task_key}")]
    ])

    open_rows = []
    closed_rows = []
    bio_contacts = []
    seen_user_ch_pairs = set()

    ch_cache: Dict[str, dict] = {}
    bio_slug_cache: Dict[str, tuple] = {}

    checked_count = 0
    tried_acc_ids = {acc_id}
    last_ui_ts = asyncio.get_event_loop().time()

    for ch_obj in sender_channels.values():
        if not active_comments_tasks.get(task_key, False):
            break
        try:
            info = await _inspect_channel_cached(parser_client, ch_obj, ch_cache)
            if info:
                pair_key = (f"ch:{info['id']}", info['link'])
                if pair_key not in seen_user_ch_pairs:
                    seen_user_ch_pairs.add(pair_key)
                    row = ("[комм. от канала]", info["link"], info["title"], info["subs"], "коммент")
                    if info["comments_open"]:
                        open_rows.append(row)
                    else:
                        closed_rows.append(row)
            await asyncio.sleep(0.25)
        except FloodWaitError as fw:
            if fw.seconds <= 15:
                await asyncio.sleep(fw.seconds + 1)
        except Exception:
            pass

    try:
        await status_msg.edit_text(
            f"Живых пользователей к проверке: <b>{total_u}</b>\n"
            f"Запуск проверки каналов в профилях и Био (0/{total_u})...",
            reply_markup=stop_kb,
            parse_mode="HTML"
        )
    except Exception:
        pass

    idx = 0
    while idx < total_u:
        if not active_comments_tasks.get(task_key, False):
            break
        u = users_list[idx]
        u_id = getattr(u, 'id', None)
        u_disp = _format_user_disp(u)

        try:
            target_inp = InputUser(user_id=u_id, access_hash=u.access_hash) if (getattr(u, 'access_hash', None) and u_id) else u
            full_res = await parser_client(GetFullUserRequest(target_inp))
            full_u = getattr(full_res, 'full_user', None)

            p_ch_id = getattr(full_u, 'personal_channel_id', None) if full_u else None
            if p_ch_id:
                ch_obj = next((c for c in getattr(full_res, 'chats', []) if getattr(c, 'id', None) == p_ch_id), None)
                ch_target = ch_obj if ch_obj else p_ch_id
                ch_info = await _inspect_channel_cached(parser_client, ch_target, ch_cache)
                if not ch_info and ch_obj:
                    ch_un = getattr(ch_obj, 'username', None)
                    ch_info = {
                        "id": p_ch_id,
                        "link": f"https://t.me/{ch_un}" if ch_un else f"https://t.me/c/{p_ch_id}",
                        "title": re.sub(r'\s+', ' ', (getattr(ch_obj, 'title', '') or '')).strip(),
                        "comments_open": False,
                        "subs": 0,
                    }
                if ch_info:
                    pair_key = (u_disp, ch_info["link"])
                    if pair_key not in seen_user_ch_pairs:
                        seen_user_ch_pairs.add(pair_key)
                        row = (u_disp, ch_info["link"], ch_info["title"], ch_info["subs"], "профиль")
                        if ch_info["comments_open"]:
                            open_rows.append(row)
                        else:
                            closed_rows.append(row)

            about_text = getattr(full_u, 'about', '') or ''
            if about_text:
                slugs, invite_links = _extract_bio_refs(about_text, own_username=getattr(u, 'username', None))
                for inv in invite_links:
                    bio_contacts.append((u_disp, inv))

                for slug in slugs[:3]:
                    s_low = slug.lower()
                    if s_low not in bio_slug_cache:
                        try:
                            res_b = await parser_client(ResolveUsernameRequest(slug))
                            b_chats = getattr(res_b, 'chats', []) or []
                            b_users = getattr(res_b, 'users', []) or []
                            if b_chats and isinstance(b_chats[0], Channel):
                                ch_info = await _inspect_channel_cached(parser_client, b_chats[0], ch_cache)
                                if ch_info:
                                    bio_slug_cache[s_low] = ("channel", ch_info)
                                else:
                                    bio_slug_cache[s_low] = ("contact", f"https://t.me/{slug}")
                            elif b_users:
                                bio_slug_cache[s_low] = ("contact", f"@{slug}")
                            else:
                                bio_slug_cache[s_low] = ("none", None)
                            await asyncio.sleep(0.25)
                        except FloodWaitError:
                            raise
                        except Exception:
                            bio_slug_cache[s_low] = ("contact", f"@{slug}")

                    kind, val = bio_slug_cache.get(s_low, ("none", None))
                    if kind == "channel" and isinstance(val, dict):
                        pair_key = (u_disp, val["link"])
                        if pair_key not in seen_user_ch_pairs:
                            seen_user_ch_pairs.add(pair_key)
                            row = (u_disp, val["link"], val["title"], val["subs"], "био")
                            if val["comments_open"]:
                                open_rows.append(row)
                            else:
                                closed_rows.append(row)
                    elif kind == "contact" and val:
                        bio_contacts.append((u_disp, val))

            checked_count += 1
            idx += 1
        except FloodWaitError as fw:
            if fw.seconds <= 15:
                await asyncio.sleep(fw.seconds + 1)
                continue
            new_c, new_sd, new_id, new_lbl = await _switch_pool_client(parser_client, should_disconnect, tried_acc_ids, user_id)
            if new_c:
                parser_client, should_disconnect, acc_id, acc_label = new_c, new_sd, new_id, new_lbl
                continue
            break
        except Exception:
            checked_count += 1
            idx += 1

        now_ts = asyncio.get_event_loop().time()
        if now_ts - last_ui_ts >= 3.0 or idx == total_u:
            last_ui_ts = now_ts
            pct = int((checked_count / total_u) * 100) if total_u > 0 else 0
            try:
                await status_msg.edit_text(
                    f"<b>Проверка профилей и Био...</b>\n\n"
                    f"Проверено живых: <b>{checked_count} / {total_u}</b> ({pct}%)\n"
                    f"Каналов (комм. открыты): <b>{len(open_rows)}</b>\n"
                    f"Каналов (комм. закрыты): <b>{len(closed_rows)}</b>\n"
                    f"Контактов из Био: <b>{len(bio_contacts)}</b>",
                    reply_markup=stop_kb,
                    parse_mode="HTML"
                )
            except Exception:
                pass

        await asyncio.sleep(random.uniform(0.35, 0.6))

    active_comments_tasks.pop(task_key, None)
    return open_rows, closed_rows, bio_contacts, checked_count, parser_client, should_disconnect, acc_id, acc_label


def _format_aligned_channel_rows(rows: List[tuple]) -> List[str]:
    if not rows:
        return ["Нет"]
    sorted_rows = sorted(rows, key=lambda r: r[3], reverse=True)
    str_rows = []
    for u_disp, ch_link, ch_title, subs, src_tag in sorted_rows:
        subs_s = f"{subs} подп." if subs > 0 else "-"
        title_s = re.sub(r'\s+', ' ', ch_title or '').strip()
        str_rows.append((u_disp, ch_link, subs_s, src_tag, title_s))
    max_u = max(len(r[0]) for r in str_rows)
    max_l = max(len(r[1]) for r in str_rows)
    max_s = max(len(r[2]) for r in str_rows)
    max_t = max(len(r[3]) for r in str_rows)
    out = []
    for u_disp, ch_link, subs_s, src_tag, title_s in str_rows:
        out.append(f"{u_disp:<{max_u}} | {ch_link:<{max_l}} | {subs_s:<{max_s}} | {src_tag:<{max_t}} | {title_s}")
    return out


def _format_aligned_pair_rows(rows: List[tuple]) -> List[str]:
    if not rows:
        return ["Нет"]
    dedup = list(dict.fromkeys(rows))
    max_u = max(len(r[0]) for r in dedup)
    return [f"{u:<{max_u}} | {v}" for u, v in dedup]


def _format_comments_report(
    header_title: str,
    alive_users: Dict[int, User],
    inactive_users: Dict[int, User],
    open_rows: Optional[List[tuple]] = None,
    closed_rows: Optional[List[tuple]] = None,
    bio_contacts: Optional[List[tuple]] = None,
    checked_count: int = 0,
    mode: str = "fast"
) -> str:
    alive_un = sorted([_format_user_disp(u) for u in alive_users.values() if getattr(u, 'username', None)])
    alive_ids = sorted([_format_user_disp(u) for u in alive_users.values() if not getattr(u, 'username', None)])
    inact_un = sorted([_format_user_disp(u) for u in inactive_users.values() if getattr(u, 'username', None)])
    inact_ids = sorted([_format_user_disp(u) for u in inactive_users.values() if not getattr(u, 'username', None)])
    total_all = len(alive_users) + len(inactive_users)

    lines = [
        f"{header_title}",
        f"Всего участников (без ботов и удаленных): {total_all} | Живых: {len(alive_users)} | Неактивных: {len(inactive_users)}",
    ]

    if mode == "channels":
        open_rows = open_rows or []
        closed_rows = closed_rows or []
        bio_contacts = bio_contacts or []

        open_links_unique = list(dict.fromkeys([r[1] for r in sorted(open_rows, key=lambda x: x[3], reverse=True)]))
        closed_links_unique = list(dict.fromkeys([r[1] for r in sorted(closed_rows, key=lambda x: x[3], reverse=True)]))

        lines.append(f"Проверено живых профилей: {checked_count} | Комменты открыты: {len(open_rows)} | Комменты закрыты: {len(closed_rows)}")
        lines.append("")
        lines.append(f"Пользователи с каналом (комментарии открыты) ({len(open_rows)}):")
        lines.extend(_format_aligned_channel_rows(open_rows))

        lines.append("")
        lines.append(f"Пользователи с каналом (комментарии закрыты) ({len(closed_rows)}):")
        lines.extend(_format_aligned_channel_rows(closed_rows))

        lines.append("")
        lines.append(f"Ссылки на каналы с открытыми комментариями ({len(open_links_unique)}):")
        lines.extend(open_links_unique if open_links_unique else ["Нет"])

        lines.append("")
        lines.append(f"Ссылки на каналы с закрытыми комментариями ({len(closed_links_unique)}):")
        lines.extend(closed_links_unique if closed_links_unique else ["Нет"])

        if bio_contacts:
            lines.append("")
            lines.append(f"Контакты и ссылки из Био ({len(bio_contacts)}):")
            lines.extend(_format_aligned_pair_rows(bio_contacts))

    lines.append("")
    lines.append(f"Живые пользователи (@username) ({len(alive_un)}):")
    lines.extend(alive_un if alive_un else ["Нет"])

    if alive_ids:
        lines.append("")
        lines.append(f"Живые пользователи (ID без @username) ({len(alive_ids)}):")
        lines.extend(alive_ids)

    lines.append("")
    lines.append(f"Неактивные / давно не заходили (@username) ({len(inact_un)}):")
    lines.extend(inact_un if inact_un else ["Нет"])

    if inact_ids:
        lines.append("")
        lines.append(f"Неактивные / давно не заходили (ID) ({len(inact_ids)}):")
        lines.extend(inact_ids)

    return "\n".join(lines)


async def run_comments_collection(
    message_target: types.Message,
    actor: types.User,
    parsed: dict,
    status_msg: types.Message,
    mode: str = "fast",
    range_mode: str = "all"
):
    text = parsed["raw"]
    clean_username = parsed["username"]
    post_id = parsed.get("post_id")

    parser_client, should_disconnect, acc_info = await get_parser_client_with_info(actor.id)
    if not parser_client:
        await status_msg.edit_text("<b>Ошибка подключения: нет доступных аккаунтов в общем пуле.</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]))
        return

    acc_label = acc_info.get('label', 'Неизвестный аккаунт') if acc_info else 'Неизвестный аккаунт'
    acc_id = acc_info.get('id') if acc_info else None
    task_key = f"{actor.id}_{int(datetime.now().timestamp())}"

    try:
        channel = None
        resolve_errors = []
        try:
            channel = await _resolve_entity_on_client(parser_client, parsed)
        except (InviteHashInvalidError, InviteHashExpiredError):
            await status_msg.edit_text("Недействительная или истекшая ссылка-приглашение.")
            return
        except Exception as e:
            resolve_errors.append(f"{acc_label}: {type(e).__name__}: {e}")

        if not channel and not parsed.get("is_invite"):
            tried_ids = {acc_id}
            extra_rows = get_shared_pool_accounts(preferred_owner_id=actor.id)
            attempts = 0
            for row in extra_rows:
                if attempts >= 4:
                    break
                alt_id, alt_phone, alt_sess, _, alt_fn, alt_ln, alt_un, alt_em, _, _, _ = row
                if alt_id in tried_ids or alt_em == '[ERR]':
                    continue
                tried_ids.add(alt_id)
                attempts += 1
                alt_client = await _connect_telethon_with_fallback(alt_sess)
                if not alt_client:
                    continue
                try:
                    if not await alt_client.is_user_authorized():
                        update_account_status_in_db(alt_id, '[ERR]')
                        await alt_client.disconnect()
                        continue
                    alt_ent = await _resolve_entity_on_client(alt_client, parsed)
                    if alt_ent:
                        if should_disconnect and parser_client:
                            try: await parser_client.disconnect()
                            except Exception: pass
                        parser_client = alt_client
                        should_disconnect = True
                        acc_id = alt_id
                        acc_label = format_account_display_name(alt_phone, alt_fn, alt_ln, alt_un)
                        update_account_last_used(alt_id)
                        channel = alt_ent
                        break
                except Exception as e:
                    resolve_errors.append(f"{alt_phone}: {type(e).__name__}: {e}")
                try:
                    await alt_client.disconnect()
                except Exception:
                    pass

        if not channel:
            err_detail = resolve_errors[-1] if resolve_errors else "Цель не найдена"
            await notify_admin(actor, "Ошибка поиска канала/профиля", target=text, account_label=acc_label, details=err_detail, acc_id=acc_id)
            await status_msg.edit_text(
                f"<b>Не удалось открыть:</b> <code>{html.escape(clean_username or text)}</code>\n\n"
                f"Причина: <code>{html.escape(err_detail)}</code>\n"
                "<i>Проверьте, что юзернейм публичный и написан без опечаток (либо отправьте инвайт-ссылку t.me/+...).</i>",
                parse_mode="HTML"
            )
            return

        alive_users: Dict[int, User] = {}
        inactive_users: Dict[int, User] = {}
        sender_channels: Dict[int, Channel] = {}

        def _register_sender(sender_obj):
            if not sender_obj:
                return
            if isinstance(sender_obj, Channel):
                if sender_obj.id not in sender_channels:
                    sender_channels[sender_obj.id] = sender_obj
                return
            if isinstance(sender_obj, User):
                if getattr(sender_obj, 'bot', False) or getattr(sender_obj, 'deleted', False):
                    return
                if sender_obj.id in alive_users or sender_obj.id in inactive_users:
                    return
                is_alive, _ = _is_user_alive(sender_obj)
                if is_alive:
                    alive_users[sender_obj.id] = sender_obj
                else:
                    inactive_users[sender_obj.id] = sender_obj

        if isinstance(channel, User):
            await status_msg.edit_text("Сканирование дарителей подарков...")
            try:
                if GetSavedStarGiftsRequest:
                    input_peer = await parser_client.get_input_entity(channel)
                    offset = ""
                    for _ in range(10):
                        res = await parser_client(GetSavedStarGiftsRequest(peer=input_peer, offset=offset, limit=100))
                        gifts = getattr(res, 'gifts', [])
                        if not gifts: break
                        for gift in gifts:
                            from_id = getattr(gift, 'from_id', None)
                            if from_id:
                                target_uid = getattr(from_id, 'user_id', None) or (from_id if isinstance(from_id, int) else None)
                                if target_uid:
                                    try:
                                        sender_ent = await parser_client.get_entity(target_uid)
                                        _register_sender(sender_ent)
                                    except Exception:
                                        pass
                        offset = getattr(res, 'next_offset', '')
                        if not offset: break
                        await asyncio.sleep(0.5)
            except Exception as e:
                print(f"Ошибка получения подарков: {e}")

            total_all = len(alive_users) + len(inactive_users)
            if total_all == 0:
                await notify_admin(actor, "Сбор дарителей подарков", target=text, account_label=acc_label, details="Подарки не найдены (0)", acc_id=acc_id)
                await status_msg.edit_text("У этого профиля нет открытых подарков.")
                return

            open_rows, closed_rows, bio_contacts, checked_cnt = [], [], [], 0
            if mode == "channels" and alive_users:
                open_rows, closed_rows, bio_contacts, checked_cnt, parser_client, should_disconnect, acc_id, acc_label = await _scan_users_and_channels(
                    parser_client, should_disconnect, acc_id, acc_label, actor.id, alive_users, sender_channels, status_msg, task_key
                )

            await notify_admin(
                actor,
                "Сбор дарителей подарков",
                target=text,
                account_label=acc_label,
                details=f"Всего: {total_all} (живых: {len(alive_users)})" + (f" | Каналы откр: {len(open_rows)}, закр: {len(closed_rows)}" if mode == "channels" else ""),
                acc_id=acc_id
            )
            content = _format_comments_report(
                f"Подарки профиля: {text}", alive_users, inactive_users,
                open_rows=open_rows, closed_rows=closed_rows, bio_contacts=bio_contacts,
                checked_count=checked_cnt, mode=mode
            )
            doc = BufferedInputFile(content.encode("utf-8"), filename=f"gifts_{channel.id}.txt")
            caption = f"<b>Дарители подарков ({total_all} | живых: {len(alive_users)}):</b>"
            if mode == "channels":
                caption += f"\nКомменты открыты: <b>{len(open_rows)}</b> | закрыты: <b>{len(closed_rows)}</b>"
            await message_target.answer_document(doc, caption=caption, parse_mode="HTML")
            try: await status_msg.delete()
            except Exception: pass
            return

        await status_msg.edit_text("Вступаю и собираю аудиторию...")
        try: await parser_client(JoinChannelRequest(channel=channel))
        except Exception: pass

        if range_mode == "post" and post_id:
            await status_msg.edit_text(f"Сбор комментаторов под постом #{post_id}...")
            try:
                async for comment in parser_client.iter_messages(channel, reply_to=post_id, limit=2000):
                    if comment and comment.sender:
                        _register_sender(comment.sender)
            except Exception as e:
                print(f"[post #{post_id} comments error] {e}")
        else:
            try:
                async for user in parser_client.iter_participants(channel, limit=5000):
                    _register_sender(user)
            except Exception:
                pass
            try:
                full = await parser_client(GetFullChannelRequest(channel=channel))
                linked_chat_id = getattr(full.full_chat, 'linked_chat_id', None)
                discussion_chat = None
                if linked_chat_id:
                    discussion_chat = next((c for c in full.chats if c.id == linked_chat_id), None)
                    if not discussion_chat:
                        try: discussion_chat = await parser_client.get_entity(linked_chat_id)
                        except Exception: pass
                if discussion_chat:
                    try: await parser_client(JoinChannelRequest(channel=discussion_chat))
                    except Exception: pass
                    try:
                        async for comment in parser_client.iter_messages(discussion_chat, limit=5000):
                            if comment and comment.sender:
                                _register_sender(comment.sender)
                    except Exception:
                        pass
                else:
                    try:
                        async for msg_item in parser_client.iter_messages(channel, limit=5000):
                            if msg_item and msg_item.sender:
                                _register_sender(msg_item.sender)
                    except Exception:
                        pass
            except Exception:
                pass

        total_all = len(alive_users) + len(inactive_users)
        ch_title = getattr(channel, 'title', '') or ''
        target_desc = f"{text} ({ch_title})" if ch_title else text

        if total_all == 0 and not sender_channels:
            await notify_admin(actor, "Сбор комментариев", target=target_desc, account_label=acc_label, details="Участники не найдены (0)", acc_id=acc_id)
            await status_msg.edit_text("Участники или комментаторы не найдены.")
            return

        open_rows, closed_rows, bio_contacts, checked_cnt = [], [], [], 0
        if mode == "channels" and (alive_users or sender_channels):
            open_rows, closed_rows, bio_contacts, checked_cnt, parser_client, should_disconnect, acc_id, acc_label = await _scan_users_and_channels(
                parser_client, should_disconnect, acc_id, acc_label, actor.id, alive_users, sender_channels, status_msg, task_key
            )

        range_label = "конкретный пост" if range_mode == "post" else "весь чат"
        await notify_admin(
            actor,
            f"Сбор комментариев ({range_label})",
            target=target_desc,
            account_label=acc_label,
            details=f"Всего: {total_all} (живых: {len(alive_users)})" + (f" | Каналы откр: {len(open_rows)}, закр: {len(closed_rows)}" if mode == "channels" else ""),
            acc_id=acc_id
        )

        content = _format_comments_report(
            f"Источник: {target_desc} | Режим: {range_label}",
            alive_users, inactive_users,
            open_rows=open_rows, closed_rows=closed_rows, bio_contacts=bio_contacts,
            checked_count=checked_cnt, mode=mode
        )
        doc = BufferedInputFile(content.encode("utf-8"), filename=f"comments_{actor.id}.txt")
        caption = f"<b>Готово ({range_label})!</b>\nВсего: <b>{total_all}</b> | Живых: <b>{len(alive_users)}</b> | Неактивных: <b>{len(inactive_users)}</b>"
        if mode == "channels":
            caption += f"\nКаналы (комменты открыты): <b>{len(open_rows)}</b>\nКаналы (комменты закрыты): <b>{len(closed_rows)}</b>"
        await message_target.answer_document(doc, caption=caption, parse_mode="HTML")
        try: await status_msg.delete()
        except Exception: pass
    except Exception as e:
        await notify_admin(
            actor,
            "Ошибка сбора комментариев",
            target=text,
            account_label=acc_label,
            details=str(e),
            acc_id=acc_id
        )
        try:
            await status_msg.edit_text(f"Ошибка: <code>{html.escape(str(e))}</code>", parse_mode="HTML")
        except Exception:
            pass
    finally:
        active_comments_tasks.pop(task_key, None)
        if should_disconnect and parser_client:
            try: await parser_client.disconnect()
            except Exception: pass
                # =========================================================
# МАССЛУКИНГ СТОРИС
# =========================================================

@dp.callback_query(F.data == "menu:masslooking")
async def start_masslooking_flow(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback): return
    pool_accounts = get_shared_pool_accounts(preferred_owner_id=callback.from_user.id)
    if not pool_accounts and not SYSTEM_SESSION_ENV:
        await callback.message.answer("Нет доступных аккаунтов в пуле.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]))
        return
    await state.set_state(MasslookingSG.waiting_for_targets)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer("<b>Масслукинг историй</b>\n\nОтправьте список @username или ссылок столбиком:", reply_markup=kb, parse_mode="HTML")


@dp.message(MasslookingSG.waiting_for_targets, F.text)
async def process_masslooking_targets(message: types.Message, state: FSMContext):
    raw_lines = message.text.strip().split("\n")
    targets = [line.strip().replace("https://t.me/", "").lstrip("@") for line in raw_lines if line.strip()]
    targets = list(dict.fromkeys(targets))
    if not targets:
        await message.answer("Список пуст.")
        return
    await state.clear()
    status_msg = await message.answer(f"Запуск масслукинга для {len(targets)} пользователей...")
    client, should_disconnect, acc_info = await get_parser_client_with_info(message.from_user.id)
    if not client:
        await status_msg.edit_text("Ошибка: нет доступного аккаунта в общем пуле.")
        return
    acc_label = acc_info.get('label', 'Неизвестный аккаунт') if acc_info else 'Неизвестный аккаунт'
    acc_id = acc_info.get('id') if acc_info else None
    viewed_count = 0
    users_with_stories = 0
    try:
        for idx, username in enumerate(targets):
            try:
                user_entity = await client.get_entity(username)
                if GetPeerStoriesRequest and ReadStoriesRequest:
                    stories_res = await client(GetPeerStoriesRequest(peer=user_entity))
                    stories_obj = getattr(stories_res, 'stories', None)
                    stories_list = getattr(stories_obj, 'stories', []) if stories_obj else []
                    if stories_list:
                        max_id = max([s.id for s in stories_list if hasattr(s, 'id')])
                        await client(ReadStoriesRequest(peer=user_entity, max_id=max_id))
                        viewed_count += len(stories_list)
                        users_with_stories += 1
                await asyncio.sleep(random.uniform(2.0, 4.0))
            except Exception: pass
            if (idx + 1) % 5 == 0 or idx == len(targets) - 1:
                try:
                    await status_msg.edit_text(
                        f"<b>Масслукинг ({idx + 1}/{len(targets)})...</b>\n\n"
                        f"С историями: <b>{users_with_stories}</b>\n"
                        f"Просмотрено: <b>{viewed_count}</b>",
                        parse_mode="HTML"
                    )
                except Exception: pass
        await notify_admin(
            message.from_user,
            "Масслукинг сторис",
            target=f"Юзеров: {len(targets)}",
            account_label=acc_label,
            details=f"С историями: {users_with_stories}, просмотрено: {viewed_count}",
            acc_id=acc_id
        )
        await status_msg.edit_text(
            f"<b>Масслукинг завершен!</b>\n\nПроверено: <b>{len(targets)}</b>\nС историями: <b>{users_with_stories}</b>\nПросмотрено: <b>{viewed_count}</b>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
            parse_mode="HTML"
        )
    finally:
        if should_disconnect:
            await client.disconnect()


# =========================================================
# ПОИСК КАНАЛОВ И ЧАТОВ ПО СЛОВУ / ГОРОДУ (КАК OKSEARCH)
# =========================================================

from telethon.tl.functions.contacts import SearchRequest as TgContactsSearchRequest
try:
    from telethon.tl.functions.channels import GetChannelRecommendationsRequest
except ImportError:
    GetChannelRecommendationsRequest = None


class ChannelSearchSG(StatesGroup):
    waiting_for_keyword = State()


tg_search_sessions: Dict[str, dict] = {}
active_tg_search_tasks: Dict[str, bool] = {}


def _translit_ru_to_lat(text: str) -> str:
    table = {
        'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'e',
        'ж': 'zh', 'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm',
        'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u',
        'ф': 'f', 'х': 'h', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'sch',
        'ъ': '', 'ы': 'y', 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya'
    }
    return "".join(table.get(ch, ch) for ch in text.lower())


def _build_search_queries(keyword: str) -> List[str]:
    q = keyword.strip()
    q_low = q.lower()
    lat = _translit_ru_to_lat(q_low)
    suffixes = [
        "", "новости", "чат", "подслушано", "афиша", "авто", "барахолка",
        "объявления", "работа", "чп", "live", "типичный", "сегодня",
        "жизнь", "знакомства", "недвижимость", "отзывы", "услуги", "24", "топ"
    ]
    queries = []
    for s in suffixes:
        queries.append(q if not s else f"{q} {s}")
    if lat and lat != q_low:
        queries.append(lat)
        queries.append(f"{lat} news")
        queries.append(f"{lat} chat")
    return list(dict.fromkeys(queries))


def _filter_tg_search_items(items: List[dict], flt: str) -> List[dict]:
    if flt == "channels":
        return [x for x in items if not x["is_chat"]]
    if flt == "chats":
        return [x for x in items if x["is_chat"]]
    if flt == "open_comments":
        return [x for x in items if (not x["is_chat"]) and x["comments_open"]]
    return items


def _render_tg_search_page(search_key: str, page: int = 0) -> tuple[str, InlineKeyboardMarkup]:
    sess = tg_search_sessions.get(search_key)
    if not sess:
        return "Результаты поиска устарели. Выполните поиск заново.", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])

    all_items = sess["items"]
    flt = sess.get("filter", "all")
    filtered = _filter_tg_search_items(all_items, flt)

    per_page = 10
    total = len(filtered)
    total_pages = max(1, (total + per_page - 1) // per_page)
    page = max(0, min(page, total_pages - 1))
    sess["page"] = page

    slice_items = filtered[page * per_page:(page + 1) * per_page]

    cnt_all = len(all_items)
    cnt_ch = sum(1 for x in all_items if not x["is_chat"])
    cnt_chat = sum(1 for x in all_items if x["is_chat"])
    cnt_open = sum(1 for x in all_items if (not x["is_chat"]) and x["comments_open"])

    flt_titles = {
        "all": "Все",
        "channels": "Только каналы",
        "chats": "Только чаты",
        "open_comments": "С открытыми комментариями",
    }

    lines = [
        f"<b>Поиск:</b> <code>{html.escape(sess['query'])}</code>",
        f"Фильтр: <b>{flt_titles.get(flt, 'Все')}</b> | Найдено: <b>{total}</b> | Стр. <b>{page + 1}/{total_pages}</b>\n"
    ]

    if not slice_items:
        lines.append("<i>По этому фильтру ничего не найдено.</i>")
    else:
        for idx, item in enumerate(slice_items, start=page * per_page + 1):
            kind = "Чат" if item["is_chat"] else "Канал"
            subs_s = f"{item['subs']:,}".replace(",", " ") if item["subs"] else "0"
            if item["is_chat"]:
                comm_s = "Чат"
            else:
                comm_s = "Комм: Откр." if item["comments_open"] else "Комм: Закр."
            title_esc = html.escape(item["title"][:60] or item["username"])
            link = item["link"]
            contact_part = f" | {html.escape(item['contacts'])}" if item["contacts"] else ""
            lines.append(
                f"{idx}. <a href=\"{link}\"><b>{title_esc}</b></a>\n"
                f"    {kind} | {subs_s} подп. | {comm_s}{contact_part}"
            )

    nav_row = []
    if page > 0:
        nav_row.append(InlineKeyboardButton(text="<< Назад", callback_data=f"tg_s_page:{search_key}:{page - 1}"))
    nav_row.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="tg_s_noop"))
    if page < total_pages - 1:
        nav_row.append(InlineKeyboardButton(text="Вперед >>", callback_data=f"tg_s_page:{search_key}:{page + 1}"))

    kb_rows = []
    if total > per_page:
        kb_rows.append(nav_row)

    kb_rows.append([
        InlineKeyboardButton(text=f"{'[✓] ' if flt == 'all' else ''}Все ({cnt_all})", callback_data=f"tg_s_filt:{search_key}:all"),
        InlineKeyboardButton(text=f"{'[✓] ' if flt == 'channels' else ''}Каналы ({cnt_ch})", callback_data=f"tg_s_filt:{search_key}:channels")
    ])
    kb_rows.append([
        InlineKeyboardButton(text=f"{'[✓] ' if flt == 'chats' else ''}Чаты ({cnt_chat})", callback_data=f"tg_s_filt:{search_key}:chats"),
        InlineKeyboardButton(text=f"{'[✓] ' if flt == 'open_comments' else ''}Откр. комм ({cnt_open})", callback_data=f"tg_s_filt:{search_key}:open_comments")
    ])
    kb_rows.append([
        InlineKeyboardButton(text="Скачать .txt", callback_data=f"tg_s_txt:{search_key}"),
        InlineKeyboardButton(text="Новый поиск", callback_data="menu:tg_search")
    ])
    kb_rows.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])

    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=kb_rows)


@dp.callback_query(F.data == "menu:tg_search")
async def start_tg_channel_search(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback): return
    await state.set_state(ChannelSearchSG.waiting_for_keyword)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>Поиск каналов и чатов Telegram</b>\n\n"
        "Введите город или любое ключевое слово (например: <code>Брянск</code>):",
        reply_markup=kb,
        parse_mode="HTML"
    )


@dp.callback_query(F.data.startswith("stop_tg_search:"))
async def stop_tg_channel_search_callback(callback: types.CallbackQuery):
    task_key = callback.data.split(":", 1)[1]
    if task_key in active_tg_search_tasks:
        active_tg_search_tasks[task_key] = False
        await callback.answer("Останавливаю и показываю найденное...", show_alert=True)
    else:
        await callback.answer("Поиск уже завершён")


@dp.callback_query(F.data == "tg_s_noop")
async def tg_search_noop_callback(callback: types.CallbackQuery):
    await callback.answer()


@dp.callback_query(F.data.startswith("tg_s_page:"))
async def tg_search_page_callback(callback: types.CallbackQuery):
    if not await check_access(callback): return
    await callback.answer()
    _, search_key, page_s = callback.data.split(":")
    text, kb = _render_tg_search_page(search_key, int(page_s))
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
    except TelegramBadRequest:
        pass


@dp.callback_query(F.data.startswith("tg_s_filt:"))
async def tg_search_filter_callback(callback: types.CallbackQuery):
    if not await check_access(callback): return
    await callback.answer()
    _, search_key, flt = callback.data.split(":")
    sess = tg_search_sessions.get(search_key)
    if sess:
        sess["filter"] = flt
    text, kb = _render_tg_search_page(search_key, 0)
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
    except TelegramBadRequest:
        pass


@dp.callback_query(F.data.startswith("tg_s_txt:"))
async def tg_search_export_txt_callback(callback: types.CallbackQuery):
    if not await check_access(callback): return
    await callback.answer()
    search_key = callback.data.split(":", 1)[1]
    sess = tg_search_sessions.get(search_key)
    if not sess or not sess["items"]:
        await callback.answer("Нет данных для выгрузки", show_alert=True)
        return

    filtered = _filter_tg_search_items(sess["items"], sess.get("filter", "all"))
    if not filtered:
        await callback.answer("По текущему фильтру пусто", show_alert=True)
        return

    str_rows = []
    for x in filtered:
        kind = "Чат" if x["is_chat"] else "Канал"
        subs_s = f"{x['subs']} подп."
        comm_s = "чат" if x["is_chat"] else ("откр. комм" if x["comments_open"] else "закр. комм")
        title_s = re.sub(r'\s+', ' ', x["title"] or "").strip()
        cont_s = x["contacts"] or "-"
        str_rows.append((x["link"], kind, subs_s, comm_s, cont_s, title_s))

    max_l = max(len(r[0]) for r in str_rows)
    max_k = max(len(r[1]) for r in str_rows)
    max_s = max(len(r[2]) for r in str_rows)
    max_c = max(len(r[3]) for r in str_rows)
    max_ct = max(len(r[4]) for r in str_rows)

    out_lines = [
        f"Поиск по запросу: {sess['query']} | Фильтр: {sess.get('filter', 'all')} | Всего: {len(filtered)}",
        ""
    ]
    for l, k, s, c, ct, t in str_rows:
        out_lines.append(f"{l:<{max_l}} | {k:<{max_k}} | {s:<{max_s}} | {c:<{max_c}} | {ct:<{max_ct}} | {t}")

    out_lines.append("")
    out_lines.append(f"Только ссылки ({len(filtered)}):")
    for x in filtered:
        out_lines.append(x["link"])

    doc = BufferedInputFile("\n".join(out_lines).encode("utf-8"), filename=f"search_{search_key}.txt")
    await callback.message.answer_document(doc, caption=f"Выгрузка по запросу <b>{html.escape(sess['query'])}</b> ({len(filtered)} шт.)", parse_mode="HTML")


@dp.message(ChannelSearchSG.waiting_for_keyword, F.text)
async def process_tg_search_keyword(message: types.Message, state: FSMContext):
    if not await check_access(message):
        await state.clear()
        return
    keyword = message.text.strip()
    if len(keyword) < 2:
        await message.answer("Введите слово длиной хотя бы 2 символа:")
        return
    await state.clear()
    status_msg = await message.answer(f"Запуск поиска по запросу <code>{html.escape(keyword)}</code>...", parse_mode="HTML")
    asyncio.create_task(run_tg_keyword_search(message, message.from_user, keyword, status_msg))


async def run_tg_keyword_search(message_target: types.Message, actor: types.User, keyword: str, status_msg: types.Message):
    client, should_disconnect, acc_info = await get_parser_client_with_info(actor.id)
    if not client:
        await status_msg.edit_text("<b>Ошибка: нет доступных аккаунтов в общем пуле.</b>", parse_mode="HTML")
        return

    acc_label = acc_info.get("label", "Неизвестный аккаунт") if acc_info else "Неизвестный аккаунт"
    acc_id = acc_info.get("id") if acc_info else None
    search_key = f"s_{actor.id}_{int(datetime.now().timestamp())}"
    active_tg_search_tasks[search_key] = True
    stop_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Стоп и показать найденное", callback_data=f"stop_tg_search:{search_key}")]
    ])

    queries = _build_search_queries(keyword)
    q_low = keyword.strip().lower()
    lat_low = _translit_ru_to_lat(q_low)
    found_chats: Dict[int, Channel] = {}
    tried_acc_ids = {acc_id}

    try:
        for idx, sub_q in enumerate(queries):
            if not active_tg_search_tasks.get(search_key, False):
                break
            try:
                res = await client(TgContactsSearchRequest(q=sub_q, limit=100))
                for ch in getattr(res, "chats", []) or []:
                    if isinstance(ch, Channel) and getattr(ch, "username", None):
                        if ch.id not in found_chats:
                            found_chats[ch.id] = ch
            except FloodWaitError as fw:
                if fw.seconds <= 15:
                    await asyncio.sleep(fw.seconds + 1)
                    try:
                        res = await client(TgContactsSearchRequest(q=sub_q, limit=100))
                        for ch in getattr(res, "chats", []) or []:
                            if isinstance(ch, Channel) and getattr(ch, "username", None):
                                found_chats.setdefault(ch.id, ch)
                    except Exception:
                        pass
                else:
                    new_c, new_sd, new_id, new_lbl = await _switch_pool_client(client, should_disconnect, tried_acc_ids, actor.id)
                    if new_c:
                        client, should_disconnect, acc_id, acc_label = new_c, new_sd, new_id, new_lbl
                    else:
                        break
            except Exception as e:
                print(f"[SearchRequest '{sub_q}'] {e}")

            if (idx + 1) % 3 == 0 or idx == len(queries) - 1:
                try:
                    await status_msg.edit_text(
                        f"<b>Этап 1/2: Глобальный поиск «{html.escape(keyword)}»</b>\n\n"
                        f"Запросов: <b>{idx + 1} / {len(queries)}</b>\n"
                        f"Найдено каналов/чатов: <b>{len(found_chats)}</b>",
                        reply_markup=stop_kb,
                        parse_mode="HTML"
                    )
                except Exception:
                    pass
            await asyncio.sleep(random.uniform(0.75, 1.15))

        if GetChannelRecommendationsRequest and active_tg_search_tasks.get(search_key, False) and found_chats:
            seed_channels = [
                ch for ch in found_chats.values()
                if getattr(ch, "broadcast", False)
                and (q_low in (ch.title or "").lower() or q_low in (ch.username or "").lower() or (lat_low and lat_low in (ch.username or "").lower()))
            ]
            seed_channels.sort(key=lambda c: getattr(c, "participants_count", 0) or 0, reverse=True)
            for s_idx, seed_ch in enumerate(seed_channels[:8]):
                if not active_tg_search_tasks.get(search_key, False):
                    break
                try:
                    rec_res = await client(GetChannelRecommendationsRequest(channel=seed_ch))
                    for r_ch in getattr(rec_res, "chats", []) or []:
                        if isinstance(r_ch, Channel) and getattr(r_ch, "username", None):
                            t_low = (r_ch.title or "").lower()
                            u_low = (r_ch.username or "").lower()
                            if q_low in t_low or q_low in u_low or (lat_low and (lat_low in t_low or lat_low in u_low)):
                                found_chats.setdefault(r_ch.id, r_ch)
                    await asyncio.sleep(0.5)
                except FloodWaitError as fw:
                    if fw.seconds <= 10:
                        await asyncio.sleep(fw.seconds + 1)
                    else:
                        break
                except Exception:
                    pass

        if not found_chats:
            await notify_admin(actor, "Поиск каналов/чатов", target=keyword, account_label=acc_label, details="Ничего не найдено (0)", acc_id=acc_id)
            await status_msg.edit_text(f"По запросу <b>{html.escape(keyword)}</b> публичных каналов/чатов не найдено.", parse_mode="HTML")
            return

        candidates_sorted = sorted(
            found_chats.values(),
            key=lambda c: getattr(c, "participants_count", 0) or 0,
            reverse=True
        )
        to_inspect = candidates_sorted[:80]
        rest_channels = candidates_sorted[80:]

        items = []
        last_ui_ts = asyncio.get_event_loop().time()
        for c_idx, ch in enumerate(to_inspect):
            if not active_tg_search_tasks.get(search_key, False):
                for rem_ch in candidates_sorted[c_idx:]:
                    un = getattr(rem_ch, "username", "")
                    items.append({
                        "id": rem_ch.id,
                        "title": getattr(rem_ch, "title", "") or un,
                        "username": un,
                        "link": f"https://t.me/{un}",
                        "subs": int(getattr(rem_ch, "participants_count", 0) or 0),
                        "is_chat": not bool(getattr(rem_ch, "broadcast", False)),
                        "comments_open": False,
                        "contacts": "",
                    })
                break

            un = getattr(ch, "username", "")
            is_chat = not bool(getattr(ch, "broadcast", False))
            subs = int(getattr(ch, "participants_count", 0) or 0)
            comments_open = False
            contacts_str = ""
            title = getattr(ch, "title", "") or un

            try:
                full_res = await client(GetFullChannelRequest(ch))
                full_chat = full_res.full_chat
                subs = int(getattr(full_chat, "participants_count", 0) or subs)
                comments_open = bool(getattr(full_chat, "linked_chat_id", None))
                about = getattr(full_chat, "about", "") or ""
                if about:
                    slugs, invites = _extract_bio_refs(about, own_username=un)
                    c_list = [f"@{s}" for s in slugs[:2]] + invites[:1]
                    contacts_str = ", ".join(c_list)
            except FloodWaitError as fw:
                if fw.seconds <= 12:
                    await asyncio.sleep(fw.seconds + 1)
                else:
                    new_c, new_sd, new_id, new_lbl = await _switch_pool_client(client, should_disconnect, tried_acc_ids, actor.id)
                    if new_c:
                        client, should_disconnect, acc_id, acc_label = new_c, new_sd, new_id, new_lbl
            except Exception:
                pass

            items.append({
                "id": ch.id,
                "title": re.sub(r'\s+', ' ', title).strip(),
                "username": un,
                "link": f"https://t.me/{un}",
                "subs": subs,
                "is_chat": is_chat,
                "comments_open": comments_open,
                "contacts": contacts_str,
            })

            now_ts = asyncio.get_event_loop().time()
            if now_ts - last_ui_ts >= 2.5 or c_idx == len(to_inspect) - 1:
                last_ui_ts = now_ts
                try:
                    await status_msg.edit_text(
                        f"<b>Этап 2/2: Проверка подписчиков и комментов...</b>\n\n"
                        f"Проверено: <b>{c_idx + 1} / {len(to_inspect)}</b> (всего найдено: {len(candidates_sorted)})",
                        reply_markup=stop_kb,
                        parse_mode="HTML"
                    )
                except Exception:
                    pass
            await asyncio.sleep(0.25)

        if active_tg_search_tasks.get(search_key, False):
            for rem_ch in rest_channels:
                un = getattr(rem_ch, "username", "")
                items.append({
                    "id": rem_ch.id,
                    "title": re.sub(r'\s+', ' ', getattr(rem_ch, "title", "") or un).strip(),
                    "username": un,
                    "link": f"https://t.me/{un}",
                    "subs": int(getattr(rem_ch, "participants_count", 0) or 0),
                    "is_chat": not bool(getattr(rem_ch, "broadcast", False)),
                    "comments_open": False,
                    "contacts": "",
                })

        items.sort(key=lambda x: x["subs"], reverse=True)
        tg_search_sessions[search_key] = {
            "query": keyword,
            "owner_id": actor.id,
            "items": items,
            "filter": "all",
            "page": 0,
        }

        await notify_admin(
            actor,
            "Поиск каналов/чатов",
            target=keyword,
            account_label=acc_label,
            details=f"Найдено всего: {len(items)} (с откр. комментами: {sum(1 for x in items if not x['is_chat'] and x['comments_open'])})",
            acc_id=acc_id
        )

        text, kb = _render_tg_search_page(search_key, 0)
        await status_msg.edit_text(text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
    except Exception as e:
        await notify_admin(actor, "Ошибка поиска каналов/чатов", target=keyword, account_label=acc_label, details=str(e), acc_id=acc_id)
        try:
            await status_msg.edit_text(f"Ошибка поиска: <code>{html.escape(str(e))}</code>", parse_mode="HTML")
        except Exception:
            pass
    finally:
        active_tg_search_tasks.pop(search_key, None)
        if should_disconnect and client:
            try: await client.disconnect()
            except Exception: pass


# =========================================================
# УНИВЕРСАЛЬНЫЙ ЗАГРУЗЧИК ВИДЕО
# =========================================================

SUPPORTED_VIDEO_DOMAINS = [
    "tiktok.com", "douyin.com", "reddit.com", "redd.it",
    "bilibili.com", "b23.tv", "youtube.com", "youtu.be",
    "instagram.com", "instagr.am", "pin.it", "pinterest.com",
    "x.com", "twitter.com", "facebook.com", "fb.watch",
    "threads.net", "kuaishou.com", "vimeo.com",
    "vk.com", "vk.ru", "vk.me", "vkvideo.ru", "t.me"
]

yt_pending_requests: Dict[str, str] = {}
vk_pending_requests: Dict[str, dict] = {}


def extract_supported_video_url(text: str) -> Optional[str]:
    if not text: return None
    url_match = re.search(r'https?://[^\s<>"]+', text)
    if not url_match: return None
    found_url = url_match.group(0)
    if any(domain in found_url.lower() for domain in SUPPORTED_VIDEO_DOMAINS):
        return found_url
    return None


async def keep_upload_action(chat_id: int, action: str = "upload_video"):
    try:
        while True:
            await bot.send_chat_action(chat_id=chat_id, action=action)
            await asyncio.sleep(4)
    except asyncio.CancelledError:
        pass


def _parse_mp4_dimensions_sync(file_path: str) -> tuple[int, int]:
    try:
        with open(file_path, "rb") as f:
            data = f.read(4 * 1024 * 1024)
    except Exception:
        return 0, 0
    idx = data.find(b"tkhd")
    if idx == -1:
        return 0, 0
    try:
        p = idx + 4
        if p + 4 > len(data):
            return 0, 0
        version = data[p]
        p += 4
        if version == 1:
            p += 8 + 8 + 4 + 4 + 8
        else:
            p += 4 + 4 + 4 + 4 + 4
        p += 8 + 2 + 2 + 2 + 2 + 36
        if p + 8 > len(data):
            return 0, 0
        w_raw = int.from_bytes(data[p:p+4], "big")
        h_raw = int.from_bytes(data[p+4:p+8], "big")
        w = w_raw >> 16
        h = h_raw >> 16
        if 0 < w < 100000 and 0 < h < 100000:
            return w, h
    except Exception:
        pass
    return 0, 0


async def get_video_meta(file_path: str) -> tuple[int, int, int]:
    cmd = [
        _FFPROBE_BIN, "-v", "error", "-select_streams", "v:0",
        "-show_entries",
        "stream=width,height,duration:stream_tags=rotate:stream_side_data=rotation:format=duration",
        "-of", "json", file_path
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        stdout, _ = await proc.communicate()
        data = json.loads(stdout.decode('utf-8'))
        streams = data.get('streams', [])
        w, h, dur = 0, 0, 0
        rotation = 0
        if streams:
            s = streams[0]
            w = int(s.get('width', 0) or 0)
            h = int(s.get('height', 0) or 0)
            tags = s.get('tags', {}) or {}
            if 'rotate' in tags:
                try: rotation = int(tags['rotate'])
                except Exception: pass
            side_data = s.get('side_data_list', []) or []
            for sd in side_data:
                if 'rotation' in sd:
                    try: rotation = int(sd['rotation'])
                    except Exception: pass
            if rotation in (90, 270):
                w, h = h, w
            dur = int(float(s.get('duration') or data.get('format', {}).get('duration', 0) or 0))
        if dur == 0:
            dur = int(float(data.get('format', {}).get('duration', 0) or 0))
        if w > 0 and h > 0:
            return w, h, dur
    except FileNotFoundError:
        print("[get_video_meta] ffprobe не найден — парсю MP4 вручную")
    except Exception as e:
        print(f"[get_video_meta] ffprobe error: {e}")

    w, h = await asyncio.to_thread(_parse_mp4_dimensions_sync, file_path)
    return w, h, 0


async def apply_faststart(input_path: str) -> str:
    ffmpeg_ok = bool(_FFMPEG_BIN and (os.path.exists(_FFMPEG_BIN) or shutil.which("ffmpeg")))
    if not ffmpeg_ok:
        return input_path
    output_path = input_path.replace(".mp4", "_fast.mp4")
    cmd = [_FFMPEG_BIN, "-y", "-i", input_path, "-c", "copy", "-movflags", "+faststart", output_path]
    try:
        proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        await asyncio.wait_for(proc.communicate(), timeout=60.0)
        if os.path.exists(output_path) and os.path.getsize(output_path) > 1000:
            return output_path
    except Exception as e:
        print(f"[apply_faststart] {e}")
    return input_path


async def optimize_and_compress_video(input_path: str) -> str:
    ffmpeg_ok = bool(_FFMPEG_BIN and (os.path.exists(_FFMPEG_BIN) or shutil.which("ffmpeg")))
    if not ffmpeg_ok:
        return input_path
    if os.path.getsize(input_path) > 200 * 1024 * 1024:
        return input_path
    compressed_path = input_path.replace(".mp4", "_opt.mp4")
    cmd = [
        _FFMPEG_BIN, "-y", "-i", input_path,
        "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
        "-c:v", "libx264", "-crf", "24", "-preset", "ultrafast",
        "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
        compressed_path
    ]
    try:
        proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        await asyncio.wait_for(proc.communicate(), timeout=60.0)
        if os.path.exists(compressed_path) and os.path.getsize(compressed_path) > 1000:
            return compressed_path
    except Exception:
        pass
    return input_path


def _build_youtube_extractor_args():
    args = {'youtube': {'player_client': ['web', 'tv', 'mweb']}}
    if POT_PROVIDER_URL:
        args['youtubepot-bgutilhttp'] = {'base_url': POT_PROVIDER_URL}
    return args


def get_vk_video_info(url: str) -> Optional[dict]:
    clean_url = url.replace("vkvideo.ru", "vk.com")
    ydl_opts = {
        'quiet': True,
        'no_warnings': True,
        'skip_download': True,
        'socket_timeout': 30,
        'http_headers': {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'
        }
    }
    if os.path.exists("vk_cookies.txt"):
        ydl_opts['cookiefile'] = "vk_cookies.txt"
    elif os.path.exists("cookies.txt"):
        ydl_opts['cookiefile'] = "cookies.txt"
    proxy_str = get_ytdlp_proxy_str()
    if proxy_str:
        ydl_opts['proxy'] = proxy_str
        print(f"[VK info] using proxy {proxy_str}")

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(clean_url, download=False)
            if not info: return None
            formats = info.get('formats', [])
            available_qualities = {}
            for f in formats:
                h = f.get('height')
                if h and h in [1080, 720, 480, 360, 240]:
                    size = f.get('filesize') or f.get('filesize_approx') or 0
                    size_mb = round(size / (1024 * 1024), 1) if size else 0
                    direct_url = f.get('url')
                    protocol = f.get('protocol', '') or ''
                    if not direct_url: continue
                    if h not in available_qualities or (size_mb > 0 and available_qualities[h].get('size_mb', 0) == 0):
                        available_qualities[h] = {
                            'format_id': f.get('format_id'),
                            'size_mb': size_mb,
                            'url': direct_url,
                            'protocol': protocol,
                            'http_headers': f.get('http_headers') or {}
                        }
            return {
                'title': info.get('title', 'VK Video'),
                'duration': info.get('duration', 0),
                'qualities': available_qualities,
                'clean_url': clean_url
            }
    except Exception as e:
        print(f"[get_vk_video_info Error]: {type(e).__name__}: {e}")
        return None


async def download_vk_parallel(url: str, output_path: str, size_mb: float,
                               extra_headers: Optional[dict] = None,
                               progress_dict: Optional[dict] = None,
                               num_connections: int = 16) -> bool:
    if progress_dict is None:
        progress_dict = {}
    proxy_url = get_vk_proxy_url()
    connector = None
    if proxy_url:
        try:
            connector = ProxyConnector.from_url(proxy_url)
        except Exception as e:
            print(f"[VK parallel] proxy connector failed: {e}")

    base_headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36',
        'Accept': '*/*',
        'Accept-Encoding': 'identity',
    }
    if extra_headers:
        for k, v in extra_headers.items():
            if k.lower() not in ('host', 'accept-encoding', 'content-length'):
                base_headers[k] = v

    timeout = aiohttp.ClientTimeout(total=None, sock_connect=20, sock_read=180)
    session_kwargs = {'headers': base_headers, 'timeout': timeout}
    session_kwargs['connector'] = connector or aiohttp.TCPConnector(ssl=False)

    async with aiohttp.ClientSession(**session_kwargs) as session:
        total_size = 0
        accepts_ranges = False
        try:
            async with session.get(url, headers={**base_headers, 'Range': 'bytes=0-0'}, allow_redirects=True) as r:
                cr = r.headers.get('Content-Range')
                if r.status == 206 and cr and '/' in cr:
                    total_size = int(cr.split('/')[-1])
                    accepts_ranges = True
                elif r.status == 200:
                    total_size = int(r.headers.get('Content-Length', 0) or 0)
        except Exception as e:
            print(f"[VK parallel] probe failed: {e}")

        if not accepts_ranges or total_size == 0:
            try:
                async with session.get(url, allow_redirects=True) as resp:
                    if resp.status != 200:
                        return False
                    downloaded = 0
                    with open(output_path, 'wb') as f:
                        async for chunk in resp.content.iter_chunked(512 * 1024):
                            f.write(chunk)
                            downloaded += len(chunk)
                            if total_size > 0:
                                progress_dict['percent'] = (downloaded / total_size) * 100
                return os.path.exists(output_path) and os.path.getsize(output_path) > 1000
            except Exception as e:
                print(f"[VK parallel] single GET failed: {e}")
                return False

        chunk_size = 4 * 1024 * 1024
        ranges = []
        pos = 0
        while pos < total_size:
            end = min(pos + chunk_size - 1, total_size - 1)
            ranges.append((pos, end))
            pos = end + 1

        try:
            with open(output_path, 'wb') as f:
                f.truncate(total_size)
        except Exception as e:
            print(f"[VK parallel] preallocate failed: {e}")
            return False

        sem = asyncio.Semaphore(num_connections)
        downloaded_total = 0
        lock = asyncio.Lock()
        progress_dict['percent'] = 0.0
        failed_ranges = []

        async def fetch_range(start: int, end: int, attempt: int = 0):
            nonlocal downloaded_total
            async with sem:
                try:
                    headers = {**base_headers, 'Range': f'bytes={start}-{end}'}
                    async with session.get(url, headers=headers, allow_redirects=True) as resp:
                        if resp.status not in (200, 206):
                            raise Exception(f"HTTP {resp.status}")
                        data = await resp.read()
                        if len(data) < end - start + 1:
                            raise Exception(f"short read")
                        with open(output_path, 'r+b') as f:
                            f.seek(start)
                            f.write(data)
                        async with lock:
                            downloaded_total += len(data)
                            if total_size > 0:
                                progress_dict['percent'] = (downloaded_total / total_size) * 100
                except Exception as e:
                    if attempt < 4:
                        await asyncio.sleep(1.0 * (attempt + 1))
                        return await fetch_range(start, end, attempt + 1)
                    failed_ranges.append((start, end))
                    raise

        try:
            await asyncio.gather(*[fetch_range(s, e) for s, e in ranges])
        except Exception:
            return False
        if failed_ranges:
            return False
        final_size = os.path.getsize(output_path) if os.path.exists(output_path) else 0
        return final_size > 1000 and final_size == total_size


def download_vk_video_sync_worker(url: str, output_path: str, quality: str, progress_dict: dict) -> bool:
    def hook(d):
        if d['status'] == 'downloading':
            total = d.get('total_bytes') or d.get('total_bytes_estimate') or 0
            downloaded = d.get('downloaded_bytes', 0)
            if total > 0:
                progress_dict['percent'] = (downloaded / total) * 100
        elif d['status'] == 'finished':
            progress_dict['percent'] = 100.0

    ffmpeg_ok = bool(_FFMPEG_BIN and (os.path.exists(_FFMPEG_BIN) or shutil.which("ffmpeg")))
    if ffmpeg_ok:
        fmt = (
            f'bestvideo[height<={quality}][ext=mp4]+bestaudio[ext=m4a]/'
            f'bestvideo[height<={quality}]+bestaudio/'
            f'best[height<={quality}][ext=mp4]/best[height<={quality}]/best'
        )
    else:
        fmt = f'best[height<={quality}][ext=mp4]/best[ext=mp4]/best'

    ydl_opts = {
        'outtmpl': output_path,
        'format': fmt,
        'noplaylist': True,
        'quiet': True,
        'no_warnings': True,
        'nocheckcertificate': True,
        'socket_timeout': 30,
        'concurrent_fragment_downloads': 16,
        'retries': 20,
        'progress_hooks': [hook],
    }
    if ffmpeg_ok:
        ydl_opts['merge_output_format'] = 'mp4'
        ydl_opts['ffmpeg_location'] = _FFMPEG_BIN
        ydl_opts['external_downloader'] = _FFMPEG_BIN
        ydl_opts['external_downloader_args'] = {'ffmpeg_i': ['-reconnect', '1', '-reconnect_streamed', '1', '-reconnect_delay_max', '5']}

    if os.path.exists("vk_cookies.txt"):
        ydl_opts['cookiefile'] = "vk_cookies.txt"
    elif os.path.exists("cookies.txt"):
        ydl_opts['cookiefile'] = "cookies.txt"
    proxy_str = get_ytdlp_proxy_str()
    if proxy_str:
        ydl_opts['proxy'] = proxy_str

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])
        if os.path.exists(output_path) and os.path.getsize(output_path) > 1000:
            return True
        base, _ = os.path.splitext(output_path)
        for ext in ['.mp4', '.mkv', '.webm']:
            if os.path.exists(base + ext):
                if base + ext != output_path:
                    shutil.move(base + ext, output_path)
                return True
        return False
    except Exception as e:
        print(f"[VK Worker Error]: {type(e).__name__}: {e}")
        return False


@dp.message(StateFilter(None), F.text, lambda msg: any(x in msg.text.lower() for x in ["vk.com", "vk.ru", "vkvideo.ru", "vk.me"]))
async def handle_vk_video_link(message: types.Message):
    video_url = extract_supported_video_url(message.text)
    if not video_url: return
    url_lower = video_url.lower()
    is_video = bool(re.search(r'(video|clip)-?\d+_\d+', url_lower)) or 'vkvideo.ru/video' in url_lower
    if not is_video:
        await message.answer(
            "Это ссылка на профиль, а не на видео.\n\n"
            "Чтобы скачать видео — отправь ссылку вида:\n"
            "<code>https://vk.com/video-123_456</code>",
            parse_mode="HTML"
        )
        return
    try:
        if 'check_access' in globals() and not await check_access(message): return
    except Exception: pass

    status_msg = await message.answer("Анализ VK-видео...")
    vk_info = await asyncio.to_thread(get_vk_video_info, video_url)
    if not vk_info or not vk_info.get('qualities'):
        await status_msg.edit_text("Не удалось получить информацию о видео VK.", parse_mode="HTML")
        return
    qualities = vk_info['qualities']
    req_key = f"vk_{message.from_user.id}_{int(datetime.now().timestamp())}"
    vk_pending_requests[req_key] = vk_info
    buttons = []
    for h in sorted(qualities.keys(), reverse=True):
        size_str = f"~{int(qualities[h]['size_mb'])} МБ" if qualities[h]['size_mb'] > 0 else "HD"
        buttons.append([InlineKeyboardButton(text=f"{h}p ({size_str})", callback_data=f"vk_dl:{req_key}:{h}")])
    buttons.append([InlineKeyboardButton(text="Отмена", callback_data="menu:close")])
    dur_min = int((vk_info.get('duration') or 0) // 60)
    await status_msg.edit_text(
        f"Видео VK: <b>{html.escape(vk_info['title'][:50])}</b>\nДлительность: <b>{dur_min} мин.</b>\n\nВыберите качество:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="HTML"
    )


@dp.callback_query(F.data.startswith("vk_dl:"))
async def process_vk_quality_download(callback: types.CallbackQuery):
    await callback.answer()
    parts = callback.data.split(":")
    if len(parts) != 3: return
    _, req_key, quality = parts
    quality_int = int(quality)
    req_data = vk_pending_requests.pop(req_key, None)
    if not req_data:
        await callback.message.edit_text("Ссылка устарела.")
        return
    clean_url = req_data['clean_url']
    qualities = req_data.get('qualities', {})
    q_info = qualities.get(quality_int, {})
    direct_url = q_info.get('url')
    size_mb = q_info.get('size_mb', 0)
    protocol = q_info.get('protocol', '') or ''
    extra_headers = q_info.get('http_headers', {})

    status_msg = await callback.message.edit_text("Скачивание: 0.0%", parse_mode="HTML")
    timestamp = int(datetime.now().timestamp())
    output_path = os.path.join(TEMP_PHOTOS_DIR, f"vk_{callback.from_user.id}_{timestamp}.mp4")
    progress_dict = {'percent': 0.0}

    async def progress_loop():
        last_val = -1
        while True:
            await asyncio.sleep(1.0)
            val = progress_dict['percent']
            if val > 0 and round(val, 1) != last_val:
                last_val = round(val, 1)
                try:
                    await status_msg.edit_text(f"Скачивание: {val:.1f}%", parse_mode="HTML")
                except Exception:
                    pass

    updater = asyncio.create_task(progress_loop())
    final_file = None
    ok = False
    try:
        is_hls = 'm3u8' in protocol.lower() or 'dash' in protocol.lower()
        if is_hls:
            ok = await asyncio.to_thread(download_vk_video_sync_worker, clean_url, output_path, quality, progress_dict)
        else:
            if direct_url:
                try:
                    ok = await download_vk_parallel(direct_url, output_path, size_mb, extra_headers=extra_headers, progress_dict=progress_dict, num_connections=16)
                except Exception as e:
                    print(f"[VK handler] parallel exception: {e}")
                    ok = False
            if not ok:
                ok = await asyncio.to_thread(download_vk_video_sync_worker, clean_url, output_path, quality, progress_dict)
        updater.cancel()
        if ok and os.path.exists(output_path) and os.path.getsize(output_path) > 1000:
            try:
                await status_msg.edit_text("Обработка и отправка...", parse_mode="HTML")
            except Exception: pass
            final_file = await apply_faststart(output_path)
            w, h, dur = await get_video_meta(final_file)
            kwargs = {'supports_streaming': True}
            if w > 0 and h > 0:
                kwargs['width'] = w
                kwargs['height'] = h
            if dur > 0:
                kwargs['duration'] = dur
            try:
                await callback.message.answer_video(video=types.FSInputFile(final_file), **kwargs)
                await status_msg.delete()
            except TelegramBadRequest:
                await callback.message.answer_document(document=types.FSInputFile(final_file))
                await status_msg.delete()
        else:
            await status_msg.edit_text("Не удалось скачать видео VK.", parse_mode="HTML")
    except Exception as e:
        print(f"[VK handler] Exception: {e}")
        await status_msg.edit_text(f"Ошибка: {e}", parse_mode="HTML")
    finally:
        updater.cancel()
        for p in [output_path, final_file]:
            if p and os.path.exists(p) and p != output_path:
                try: os.remove(p)
                except Exception: pass
        if os.path.exists(output_path):
            try: os.remove(output_path)
            except Exception: pass


def download_video_sync(url: str, output_template: str, quality: str = "best") -> tuple[Optional[str], str]:
    is_audio = (quality == "audio")
    is_youtube = any(x in url.lower() for x in ["youtube.com", "youtu.be"])
    ydl_opts = {
        'outtmpl': output_template if not is_audio else output_template.replace(".%(ext)s", ".mp3"),
        'noplaylist': True,
        'quiet': False,
        'no_warnings': False,
        'nocheckcertificate': True,
        'socket_timeout': 60,
        'retries': 5,
        'concurrent_fragment_downloads': 4,
    }
    if is_audio:
        ydl_opts['format'] = 'bestaudio/best'
        ydl_opts['postprocessors'] = [{'key': 'FFmpegExtractAudio', 'preferredcodec': 'mp3', 'preferredquality': '192'}]
    else:
        if is_youtube and quality != "best":
            ydl_opts['format'] = f'bestvideo[height<={quality}][ext=mp4]+bestaudio[ext=m4a]/best[height<={quality}][ext=mp4]/best'
        else:
            ydl_opts['format'] = 'best[ext=mp4]/bestvideo+bestaudio/best'
    if is_youtube:
        ydl_opts['extractor_args'] = _build_youtube_extractor_args()
    if _FFMPEG_BIN and (os.path.exists(_FFMPEG_BIN) or shutil.which("ffmpeg")):
        ydl_opts['ffmpeg_location'] = _FFMPEG_BIN
    if os.path.exists("cookies.txt"):
        ydl_opts['cookiefile'] = "cookies.txt"
        print("[YT-DLP] Using cookies.txt")
    else:
        print("[YT-DLP] cookies.txt NOT FOUND")
    proxy_str = get_ytdlp_proxy_str()
    if proxy_str:
        ydl_opts['proxy'] = proxy_str
        print(f"[YT-DLP] Using proxy {proxy_str}")
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        try:
            info = ydl.extract_info(url, download=True)
            if not info: return None, ""
            filename = ydl.prepare_filename(info)
            base, _ = os.path.splitext(filename)
            for ext in ['.mp4', '.mkv', '.webm', '.jpg', '.png', '.mp3']:
                if os.path.exists(base + ext):
                    m_type = "audio" if ext == ".mp3" else ("photo" if ext in ['.jpg', '.png'] else "video")
                    return base + ext, m_type
            return None, ""
        except Exception as e:
            print(f"[YT-DLP Error]: {type(e).__name__}: {e}")
            return None, ""


download_youtube_with_quality = download_video_sync


async def download_reddit_media(url: str, output_path: str) -> tuple[Optional[str], str]:
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept": "*/*"}
    def resolve_reddit_url(short_url: str) -> str:
        try:
            req = urllib.request.Request(short_url, headers=headers)
            with urllib.request.urlopen(req, timeout=8) as response:
                return response.geturl()
        except Exception: return short_url
    real_url = await asyncio.to_thread(resolve_reddit_url, url)
    clean_real_url = real_url.split("?")[0].rstrip("/")
    redlib_instances = ["https://redlib.tux.pizza", "https://redlib.catsarch.com"]
    async with aiohttp.ClientSession(headers=headers) as session:
        for r_base in redlib_instances:
            try:
                sub_path = clean_real_url.replace("https://www.reddit.com", "").replace("https://reddit.com", "")
                async with session.get(f"{r_base}{sub_path}.json", timeout=7) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        post_data = data[0]["data"]["children"][0]["data"]
                        if post_data.get("is_video") and "secure_media" in post_data and post_data["secure_media"]:
                            hls_url = post_data["secure_media"]["reddit_video"].get("fallback_url") or post_data["secure_media"]["reddit_video"].get("hls_url")
                            if hls_url:
                                base_url = hls_url.split("?")[0].rsplit("/", 1)[0]
                                temp_v, temp_a = output_path.replace(".mp4", "_v.mp4"), output_path.replace(".mp4", "_a.mp4")
                                async with session.get(f"{base_url}/DASH_720.mp4", timeout=15) as vr, session.get(f"{base_url}/DASH_AUDIO_128.mp4", timeout=15) as ar:
                                    if vr.status == 200:
                                        with open(temp_v, "wb") as f: f.write(await vr.read())
                                    if ar.status == 200:
                                        with open(temp_a, "wb") as f: f.write(await ar.read())
                                if os.path.exists(temp_v) and os.path.exists(temp_a):
                                    proc = await asyncio.create_subprocess_exec(_FFMPEG_BIN, "-y", "-i", temp_v, "-i", temp_a, "-c", "copy", output_path, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
                                    await proc.communicate()
                                    for p in [temp_v, temp_a]:
                                        if os.path.exists(p): os.remove(p)
                                    if os.path.exists(output_path): return output_path, "video"
            except Exception: continue
    return None, ""


async def download_instagram_direct(url: str, output_path: str) -> tuple[Optional[str], str]:
    headers = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X)", "Accept": "*/*"}
    clean_url = url.split("?")[0].rstrip("/")
    story_match = re.search(r'/stories/([^/]+)/(\d+)', url)
    async with aiohttp.ClientSession() as session:
        if story_match:
            try:
                api_url = f"https://api.storiesig.info/api/story?username={story_match.group(1)}&media_id={story_match.group(2)}"
                async with session.get(api_url, headers=headers, timeout=8) as resp:
                    if resp.status == 200:
                        s_data = await resp.json()
                        direct_url = s_data.get("video_url") or s_data.get("image_url") or s_data.get("url")
                        if direct_url:
                            target_file = output_path if not any(direct_url.lower().endswith(ext) for ext in [".jpg", ".png", ".webp"]) else output_path.replace(".mp4", ".jpg")
                            async with session.get(direct_url, headers=headers, timeout=25) as v_resp:
                                if v_resp.status == 200:
                                    with open(target_file, "wb") as f: f.write(await v_resp.read())
                                    if os.path.exists(target_file): return target_file, "photo" if target_file.endswith(".jpg") else "video"
            except Exception: pass
        for base in ["https://co.wuk.sh", "https://api.cobalt.tools", "https://cobalt-api.kwiatekm.tokyo"]:
            try:
                async with session.post(f"{base}/", json={"url": clean_url, "videoQuality": "max"}, headers={"Accept": "application/json", "Content-Type": "application/json", "User-Agent": headers["User-Agent"]}, timeout=6) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        direct_url = data.get("url")
                        if not direct_url and isinstance(data.get("picker"), list) and len(data["picker"]) > 0:
                            direct_url = data["picker"][0].get("url")
                        if direct_url:
                            target_file = output_path if not any(direct_url.lower().endswith(ext) for ext in [".jpg", ".png", ".webp"]) else output_path.replace(".mp4", ".jpg")
                            async with session.get(direct_url, headers=headers, timeout=25) as v_resp:
                                if v_resp.status == 200:
                                    with open(target_file, "wb") as f: f.write(await v_resp.read())
                                    if os.path.exists(target_file): return target_file, "photo" if target_file.endswith(".jpg") else "video"
            except Exception: continue
    return None, ""


async def download_tiktok_direct(url: str, output_path: str) -> bool:
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept": "application/json"}
    async with aiohttp.ClientSession() as session:
        try:
            async with session.post("https://www.tikwm.com/api/", data={"url": url, "hd": 1}, headers=headers, timeout=8) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    video_url = data.get("data", {}).get("play") or data.get("data", {}).get("wmplay")
                    if video_url:
                        async with session.get(video_url, headers=headers, timeout=25) as vid_resp:
                            if vid_resp.status == 200:
                                with open(output_path, "wb") as f: f.write(await vid_resp.read())
                                return True
        except Exception: pass
    return False


async def download_telegram_story(user_id: int, url: str, output_path: str) -> tuple[Optional[str], str]:
    match = re.search(r't\.me/([a-zA-Z0-9_]+)/s/(\d+)', url) or re.search(r't\.me/c/(\d+)/s/(\d+)', url)
    if not match: return None, ""
    client, should_disconnect = await get_parser_client(user_id)
    if not client: return None, ""
    try:
        peer_entity = int(match.group(1)) if match.group(1).isdigit() else await client.get_input_entity(match.group(1))
        if GetStoriesByIDRequest:
            res = await client(GetStoriesByIDRequest(peer=peer_entity, id=[int(match.group(2))]))
            if getattr(res, 'stories', []):
                media = getattr(res.stories[0], 'media', None)
                if media:
                    downloaded = await client.download_media(media, file=output_path)
                    if downloaded and os.path.exists(downloaded):
                        return downloaded, "photo" if downloaded.lower().endswith(('.jpg', '.png')) else "video"
    except Exception: pass
    finally:
        if should_disconnect:
            try: await client.disconnect()
            except Exception: pass
    return None, ""


@dp.callback_query(F.data.startswith("yt_dl:"))
async def process_youtube_download_choice(callback: types.CallbackQuery):
    await callback.answer()
    parts = callback.data.split(":")
    if len(parts) != 3: return
    _, req_key, quality = parts
    yt_url = yt_pending_requests.pop(req_key, None)
    if not yt_url:
        await callback.message.edit_text("Ссылка устарела.")
        return
    status_msg = await callback.message.edit_text("Скачиваю с YouTube...")
    action_type = "upload_document" if quality == "audio" else "upload_video"
    action_task = asyncio.create_task(keep_upload_action(callback.message.chat.id, action_type))
    timestamp = int(datetime.now().timestamp())
    output_template = os.path.join(TEMP_PHOTOS_DIR, f"yt_{callback.from_user.id}_{timestamp}_%(id)s.%(ext)s")
    downloaded_file = None
    final_file = None
    try:
        downloaded_file, m_type = await asyncio.to_thread(download_youtube_with_quality, yt_url, output_template, quality)
        if downloaded_file and os.path.exists(downloaded_file):
            if m_type == "audio":
                await callback.message.answer_audio(audio=types.FSInputFile(downloaded_file))
                await status_msg.delete()
            else:
                final_file = await optimize_and_compress_video(downloaded_file)
                w, h, dur = await get_video_meta(final_file)
                kwargs = {'supports_streaming': True}
                if w and h:
                    kwargs['width'] = w
                    kwargs['height'] = h
                if dur:
                    kwargs['duration'] = dur
                try:
                    await callback.message.answer_video(video=types.FSInputFile(final_file), **kwargs)
                    await status_msg.delete()
                except TelegramBadRequest:
                    await callback.message.answer_document(document=types.FSInputFile(final_file))
                    await status_msg.delete()
        else:
            await status_msg.edit_text("Не удалось скачать видео с YouTube. Проверь логи Railway.", parse_mode="HTML")
    except Exception as e:
        await status_msg.edit_text(f"Ошибка: {e}")
    finally:
        action_task.cancel()
        for path in [output_template.replace("%(id)s.%(ext)s", ""), downloaded_file, final_file]:
            if path and os.path.exists(path):
                try: os.remove(path)
                except Exception: pass


@dp.message(StateFilter(None), F.text)
async def handle_video_download_links(message: types.Message):
    video_url = extract_supported_video_url(message.text)
    if not video_url: return
    try:
        if 'check_access' in globals() and not await check_access(message): return
    except Exception: pass
    url_lower = video_url.lower()
    is_youtube = any(x in url_lower for x in ["youtube.com", "youtu.be"])
    if is_youtube:
        req_key = f"yt_{message.from_user.id}_{int(datetime.now().timestamp())}"
        yt_pending_requests[req_key] = video_url
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="1080p", callback_data=f"yt_dl:{req_key}:1080"), InlineKeyboardButton(text="720p", callback_data=f"yt_dl:{req_key}:720")],
            [InlineKeyboardButton(text="480p", callback_data=f"yt_dl:{req_key}:480"), InlineKeyboardButton(text="360p", callback_data=f"yt_dl:{req_key}:360")],
            [InlineKeyboardButton(text="MP3 (Аудио)", callback_data=f"yt_dl:{req_key}:audio")],
            [InlineKeyboardButton(text="Отмена", callback_data="menu:close")]
        ])
        await message.answer("Выберите качество:", reply_markup=kb)
        return
    action_task = asyncio.create_task(keep_upload_action(message.chat.id, "upload_video"))
    timestamp = int(datetime.now().timestamp())
    output_template = os.path.join(TEMP_PHOTOS_DIR, f"vid_{message.from_user.id}_{timestamp}_%(id)s.%(ext)s")
    temp_file = os.path.join(TEMP_PHOTOS_DIR, f"vid_{message.from_user.id}_{timestamp}.mp4")
    downloaded_file = None
    final_file = None
    media_type = "video"
    is_tg_story = "t.me/" in url_lower and "/s/" in url_lower
    is_tiktok = any(x in url_lower for x in ["tiktok.com", "douyin.com"])
    is_instagram = any(x in url_lower for x in ["instagram.com", "instagr.am"])
    is_reddit = any(x in url_lower for x in ["reddit.com", "redd.it"])
    try:
        if is_tg_story:
            downloaded_file, media_type = await download_telegram_story(message.from_user.id, video_url, temp_file)
        elif is_reddit:
            downloaded_file, media_type = await download_reddit_media(video_url, temp_file)
        elif is_instagram:
            downloaded_file, media_type = await download_instagram_direct(video_url, temp_file)
        elif is_tiktok:
            if await download_tiktok_direct(video_url, temp_file):
                downloaded_file = temp_file
        if not downloaded_file:
            result = await asyncio.to_thread(download_video_sync, video_url, output_template)
            if result:
                downloaded_file, media_type = result
        if downloaded_file and os.path.exists(downloaded_file):
            if media_type == "photo":
                await message.answer_photo(photo=types.FSInputFile(downloaded_file))
            else:
                final_file = await optimize_and_compress_video(downloaded_file)
                w, h, dur = await get_video_meta(final_file)
                kwargs = {'supports_streaming': True}
                if w > 0 and h > 0:
                    kwargs['width'] = w
                    kwargs['height'] = h
                if dur > 0:
                    kwargs['duration'] = dur
                try:
                    await message.answer_video(video=types.FSInputFile(final_file), **kwargs)
                except TelegramBadRequest:
                    await message.answer_document(document=types.FSInputFile(final_file))
    except Exception as e:
        print(f"[Handler Error]: {type(e).__name__}: {e}")
    finally:
        action_task.cancel()
        for path in [downloaded_file, final_file, temp_file]:
            if path and os.path.exists(path):
                try: os.remove(path)
                except Exception: pass


# =========================================================
# ЗАПУСК
# =========================================================

async def main():
    try:
        init_db()
    except Exception as e:
        print(f"[main] init_db error: {e}")

    bot_info = await bot.get_me()
    global BOT_USERNAME
    BOT_USERNAME = bot_info.username

    try:
        asyncio.create_task(auto_clean_temp_files())
    except Exception:
        pass

    try:
        await check_vk_proxy_at_startup()
    except Exception as e:
        print(f"[main] startup check error: {e}")

    print(f"Бот @{BOT_USERNAME} успешно запущен.")
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
