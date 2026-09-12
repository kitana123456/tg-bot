import asyncio
import html
import json
import os
import re
import random
import shutil
import sqlite3
import urllib.parse
import urllib.request
import aiohttp
import yt_dlp
from aiohttp_socks import ProxyConnector
from datetime import datetime
from typing import List, Optional, Dict, Union
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import CommandStart, Command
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
from telethon.tl.functions.users import GetUsersRequest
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
# АВТО-ПОДКЛЮЧЕНИЕ FFMPEG ЧЕРЕЗ static-ffmpeg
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
LOCAL_SERVER_URL = os.getenv("LOCAL_BOT_API_URL")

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
# НАДЕЖНЫЙ ЗАГРУЗЧИК ФАЙЛОВ TELEGRAM (ФИКС ЛОКАЛЬНОГО BOT API)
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
# ПРОВЕРКА ПРОКСИ ПРИ СТАРТЕ
# =========================================================

async def check_vk_proxy_at_startup():
    proxy_url = get_vk_proxy_url()
    msg_lines = ["<b>Проверка VK-прокси при старте:</b>"]
    if not proxy_url:
        msg_lines.append("Прокси НЕ задан. VK не будет работать без прокси!")
        msg_lines.append("Добавь DEFAULT_PROXY или PROXIES_RAW в Variables.")
        try:
            await bot.send_message(ADMIN_ID, "\n".join(msg_lines), parse_mode="HTML")
        except Exception:
            pass
        return

    msg_lines.append(f"Прокси: <code>{html.escape(proxy_url)}</code>")
    ff_ok = bool(_FFMPEG_BIN and (os.path.exists(_FFMPEG_BIN) or shutil.which("ffmpeg")))
    fp_ok = bool(_FFPROBE_BIN and (os.path.exists(_FFPROBE_BIN) or shutil.which("ffprobe")))
    msg_lines.append(f"ffmpeg: <b>{'OK' if ff_ok else 'НЕ УСТАНОВЛЕН'}</b> <code>{html.escape(str(_FFMPEG_BIN))}</code>")
    msg_lines.append(f"ffprobe: <b>{'OK' if fp_ok else 'НЕ УСТАНОВЛЕН'}</b> <code>{html.escape(str(_FFPROBE_BIN))}</code>")
    msg_lines.append(f"PySocks: <b>{'OK' if _PYSOCKS_AVAILABLE else 'НЕ УСТАНОВЛЕН'}</b>")

    ok = False
    err_text = ""
    try:
        connector = ProxyConnector.from_url(proxy_url)
    except Exception as e:
        err_text = f"ProxyConnector error: {e}"
        connector = None

    if connector:
        try:
            async with aiohttp.ClientSession(connector=connector, timeout=aiohttp.ClientTimeout(total=20)) as sess:
                async with sess.get("https://api.vk.com/method/users.get", params={"user_ids": 1, "v": "5.131"}) as r:
                    if r.status == 200:
                        data = await r.json()
                        if "response" in data or "error" in data:
                            ok = True
                        else:
                            err_text = f"unexpected: {str(data)[:80]}"
                    else:
                        err_text = f"HTTP {r.status}"
        except Exception as e:
            err_text = f"{type(e).__name__}: {e}"

    msg_lines.append(f"VK API через прокси: <b>{'OK' if ok else 'FAIL'}</b>" + (f" — {html.escape(err_text)}" if err_text else ""))

    try:
        await bot.send_message(ADMIN_ID, "\n".join(msg_lines), parse_mode="HTML")
    except Exception:
        pass
    print(f"[startup] VK proxy check: {'OK' if ok else f'FAIL ({err_text})'}")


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
# БАЗА ДАННЫХ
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
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS allowed_users (
                user_id INTEGER PRIMARY KEY,
                status TEXT DEFAULT 'pending',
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
        cursor.execute("PRAGMA table_info(user_accounts)")
        acc_cols = [c[1] for c in cursor.fetchall()]
        if 'status_emoji' not in acc_cols:
            cursor.execute("ALTER TABLE user_accounts ADD COLUMN status_emoji TEXT DEFAULT '[OK]'")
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


def update_account_status_in_db(acc_id: int, emoji: str):
    if acc_id == 0:
        return
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("UPDATE user_accounts SET status_emoji = ? WHERE id = ?", (emoji, acc_id))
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


def set_user_access_status(user_id: int, status: str):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO allowed_users (user_id, status) VALUES (?, ?)
            ON CONFLICT(user_id) DO UPDATE SET status = excluded.status
        """, (user_id, status))
        conn.commit()


def get_all_managed_users():
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT user_id, status FROM allowed_users")
        return [row for row in cursor.fetchall() if row[0] != ADMIN_ID]


def add_account_to_db(owner_id: int, phone: str, session_string: str, first_name: str = "", last_name: str = "", username: str = ""):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO user_accounts (owner_id, phone, session_string, first_name, last_name, username) VALUES (?, ?, ?, ?, ?, ?)",
            (owner_id, phone, session_string, first_name or "", last_name or "", username or "")
        )
        conn.commit()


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


async def get_parser_client(owner_id: int):
    if SYSTEM_SESSION_ENV:
        client = TelegramClient(StringSession(SYSTEM_SESSION_ENV), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
        try:
            await client.connect()
            if await client.is_user_authorized():
                return client, True
            await client.disconnect()
        except Exception:
            pass
    rows = get_user_accounts(owner_id)
    for row in rows:
        session_str = row[2]
        client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
        try:
            await client.connect()
            if await client.is_user_authorized():
                me = await client.get_me()
                if me and not getattr(me, 'bot', False):
                    return client, True
            await client.disconnect()
        except Exception:
            pass
    if owner_id != ADMIN_ID:
        admin_rows = get_user_accounts(ADMIN_ID)
        for row in admin_rows:
            session_str = row[2]
            client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
            try:
                await client.connect()
                if await client.is_user_authorized():
                    me = await client.get_me()
                    if me and not getattr(me, 'bot', False):
                        return client, True
                await client.disconnect()
            except Exception:
                pass
    return None, False


# =========================================================
# VK: ПАРСЕР ДРУЗЕЙ
# =========================================================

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


async def fetch_vk_user_details_via_execute(session, token: str, user_ids_chunk: List[Union[int, str]]) -> List[dict]:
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
            async with session.post('https://api.vk.com/method/execute', data=params, timeout=25) as resp:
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


async def fetch_vk_friends(vk_token: str, target_raw: str) -> tuple[bool, str, Optional[dict]]:
    token = vk_token.strip().strip('"').strip("'") if vk_token else ""
    if not token:
        return False, "Не указан VK_TOKEN в настройках.", None
    candidates = extract_vk_candidates(target_raw)
    if not candidates or not candidates[0]:
        return False, "Введен пустой запрос VK.", None
    proxy_url = get_vk_proxy_url()
    if proxy_url:
        try:
            connector = ProxyConnector.from_url(proxy_url)
        except Exception as e:
            return False, f"Ошибка коннектора прокси: {e}", None
    else:
        connector = aiohttp.TCPConnector(ssl=False)
    async with aiohttp.ClientSession(connector=connector) as session:
        target_user = None
        last_api_error = None

        async def call_vk_method(method_name: str, method_params: dict, max_retries: int = 3):
            url = f"https://api.vk.com/method/{method_name}"
            method_params['access_token'] = token
            method_params['v'] = '5.131'
            method_params['lang'] = 'ru'
            for attempt in range(max_retries):
                try:
                    async with session.get(url, params=method_params, timeout=20) as resp:
                        data = await resp.json()
                        if 'error' in data:
                            err = data['error']
                            code = err.get('error_code')
                            msg = err.get('error_msg')
                            if code == 9:
                                await asyncio.sleep((attempt + 1) * 2)
                                continue
                            return None, f"VK API Error ({code}): {msg}"
                        return data.get('response'), None
                except Exception as e:
                    print(f"[VK method {method_name} attempt {attempt+1}] {type(e).__name__}: {e}")
                    if attempt == max_retries - 1:
                        return None, f"Ошибка сети: {e}"
                    await asyncio.sleep(1.5)
            return None, "Превышено число попыток обращения к VK."

        for cand in candidates:
            response_data, err_msg = await call_vk_method('users.get', {'user_ids': cand, 'fields': 'last_name,first_name,deactivated'})
            if err_msg:
                last_api_error = err_msg
            elif response_data and isinstance(response_data, list) and len(response_data) > 0:
                target_user = response_data[0]
                break

        if not target_user:
            for cand in candidates:
                response_data, err_msg = await call_vk_method('utils.resolveScreenName', {'screen_name': cand})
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

        if not target_user:
            return False, f"Пользователь VK не найден. {last_api_error or ''}".strip(), None
        if 'deactivated' in target_user:
            return False, f"Пользователь VK (ID {target_user.get('id')}) заблокирован или удален.", None

        target_id = target_user['id']
        target_first_name = target_user.get('first_name', '')
        target_last_name = target_user.get('last_name', '')
        target_full_name = f"{target_first_name} {target_last_name}".strip()

        friends_response, err_msg = await call_vk_method('friends.get', {'user_id': target_id})
        if err_msg:
            if "15" in err_msg or "30" in err_msg:
                return False, f"Список друзей пользователя ID {target_id} закрыт приватностью VK.", None
            if "5" in err_msg or "28" in err_msg:
                return False, "Ошибка VK_TOKEN. Нужен пользовательский токен с правами 'friends'.", None
            return False, err_msg, None
        friend_ids = friends_response.get('items', []) if isinstance(friends_response, dict) else []
        if not friend_ids:
            return False, f"У пользователя ID {target_id} нет друзей или список скрыт.", None

        chunk_size = 25
        chunks = [friend_ids[j:j + chunk_size] for j in range(0, len(friend_ids), chunk_size)]
        sem = asyncio.Semaphore(3)

        async def fetch_sub(c):
            async with sem:
                await asyncio.sleep(0.35)
                return await fetch_vk_user_details_via_execute(session, token, c)

        chunk_results = await asyncio.gather(*[fetch_sub(c) for c in chunks])
        friends_data = []
        for res_item in chunk_results:
            if isinstance(res_item, list):
                friends_data.extend(res_item)

    report_text, stats = build_vk_sorted_report(
        friends_data,
        header_line=f"{target_full_name} https://vk.com/id{target_id}",
        target_last_name=target_last_name
    )
    stats['target_name'] = target_full_name
    stats['target_id'] = target_id
    return True, report_text, stats


async def fetch_vk_users_from_id_list(vk_token: str, raw_id_list: List[str], file_title: str = "База пользователей") -> tuple[bool, str, Optional[dict]]:
    token = vk_token.strip().strip('"').strip("'") if vk_token else ""
    if not token:
        return False, "Не указан VK_TOKEN в настройках.", None
    if not raw_id_list:
        return False, "Список пользователей пуст.", None
    proxy_url = get_vk_proxy_url()
    if proxy_url:
        try:
            connector = ProxyConnector.from_url(proxy_url)
        except Exception as e:
            return False, f"Ошибка коннектора прокси: {e}", None
    else:
        connector = aiohttp.TCPConnector(ssl=False)
    async with aiohttp.ClientSession(connector=connector) as session:
        chunk_size = 25
        chunks = [raw_id_list[j:j + chunk_size] for j in range(0, len(raw_id_list), chunk_size)]
        sem = asyncio.Semaphore(3)

        async def fetch_sub(c):
            async with sem:
                await asyncio.sleep(0.35)
                return await fetch_vk_user_details_via_execute(session, token, c)

        chunk_results = await asyncio.gather(*[fetch_sub(c) for c in chunks])
        users_data = []
        for res_item in chunk_results:
            if isinstance(res_item, list):
                users_data.extend(res_item)

    if not users_data:
        return False, "Не удалось получить данные пользователей по списку.", None

    report_text, stats = build_vk_sorted_report(
        users_data,
        header_line=f"{file_title} (Загружено: {len(raw_id_list)}, Обработано: {len(users_data)})"
    )
    stats['target_name'] = file_title
    stats['target_id'] = "file"
    return True, report_text, stats


# =========================================================
# НОВОЕ: парсинг с обновлением прогресса в сообщении
# =========================================================

async def _vk_parse_with_progress(status_msg, token: str, ids: List[str], file_title: str) -> tuple[bool, str, Optional[dict]]:
    token = token.strip().strip('"').strip("'") if token else ""
    if not token:
        return False, "Не указан VK_TOKEN.", None
    if not ids:
        return False, "Список пользователей пуст.", None

    proxy_url = get_vk_proxy_url()
    if proxy_url:
        try:
            connector = ProxyConnector.from_url(proxy_url)
        except Exception as e:
            return False, f"Ошибка коннектора прокси: {e}", None
    else:
        connector = aiohttp.TCPConnector(ssl=False)

    total = len(ids)
    users_data = []
    processed_count = 0
    last_ui_update = [asyncio.get_event_loop().time()]

    async with aiohttp.ClientSession(connector=connector) as session:
        chunk_size = 25
        chunks = [ids[j:j + chunk_size] for j in range(0, len(ids), chunk_size)]
        sem = asyncio.Semaphore(3)
        lock = asyncio.Lock()

        async def fetch_sub(chunk):
            nonlocal processed_count
            async with sem:
                await asyncio.sleep(0.35)
                result = await fetch_vk_user_details_via_execute(session, token, chunk)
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
                                f"Парсинг VK-профилей...\n\n"
                                f"Обработано: {processed_count} / {total} ({pct}%)\n"
                                f"Получено данных: {len(users_data)}",
                                parse_mode="HTML"
                            )
                        except Exception:
                            pass
                return result

        try:
            await asyncio.gather(*[fetch_sub(c) for c in chunks])
        except Exception as e:
            print(f"[VK parse] exception: {e}")

    if not users_data:
        return False, "Не удалось получить данные ни по одному профилю.", None

    report_text, stats = build_vk_sorted_report(
        users_data,
        header_line=f"{file_title} (Запрошено: {total}, Обработано: {len(users_data)})"
    )
    stats['target_name'] = file_title
    stats['target_id'] = "file"
    return True, report_text, stats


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
    en_match = re.search(r'until\s+([0-9]{1,2}\s+[a-zA-A]+(?:\s+[0-9]{4})?(?:[^\.\n,\n]*?)(?:utc)?)', text, re.IGNORECASE)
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
            InlineKeyboardButton(text="Управление профилями", callback_data="menu:profiles")
        ]
    ]
    if user_id == ADMIN_ID:
        kb.append([InlineKeyboardButton(text="Админ-панель", callback_data="menu:admin")])
    return InlineKeyboardMarkup(inline_keyboard=kb)


async def check_access(event: Union[types.Message, types.CallbackQuery]) -> bool:
    user_id = event.from_user.id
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
    status = get_user_access_status(user_id)
    rm_msg = await message.answer("...", reply_markup=types.ReplyKeyboardRemove())
    await rm_msg.delete()
    if status == "approved":
        await message.answer("<b>Главная панель управления:</b>", reply_markup=main_inline_keyboard(user_id), parse_mode="HTML")
        return
    if status == "denied":
        await message.answer("<b>Доступ запрещен.</b>", parse_mode="HTML")
        return
    set_user_access_status(user_id, "pending")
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
# АДМИН-ПАНЕЛЬ
# =========================================================

@dp.callback_query(F.data.startswith("adm_app:"))
async def approve_user_callback(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "approved")
    await callback.message.edit_text(f"Доступ разрешен <code>{target_user_id}</code>", parse_mode="HTML")
    try:
        await bot.send_message(target_user_id, "<b>Доступ разрешен!</b>", reply_markup=main_inline_keyboard(target_user_id), parse_mode="HTML")
    except Exception: pass


@dp.callback_query(F.data.startswith("adm_den:"))
async def deny_user_callback(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "denied")
    await callback.message.edit_text(f"Доступ запрещен <code>{target_user_id}</code>", parse_mode="HTML")


@dp.callback_query(F.data == "menu:admin")
async def admin_panel_callback(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if callback.from_user.id != ADMIN_ID: return
    users = get_all_managed_users()
    if not users:
        await callback.message.answer("Список пользователей пуст.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]))
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for uid, status in users:
        label = "Разрешен" if status == "approved" else ("Заблокирован" if status == "denied" else "Ожидает")
        kb.inline_keyboard.append([InlineKeyboardButton(text=f"ID {uid} ({label})", callback_data=f"adm_user:{uid}")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])
    await callback.message.answer("<b>Панель Администратора:</b>", reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("adm_user:"))
async def process_adm_user_manage(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    target_user_id = int(callback.data.split(":")[1])
    status = get_user_access_status(target_user_id)
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    if status == "approved":
        kb.inline_keyboard.append([InlineKeyboardButton(text="Заблокировать", callback_data=f"adm_revoke:{target_user_id}")])
    else:
        kb.inline_keyboard.append([InlineKeyboardButton(text="Выдать доступ", callback_data=f"adm_grant:{target_user_id}")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Назад", callback_data="menu:admin")])
    await callback.message.edit_text(f"Пользователь: <code>{target_user_id}</code>\nСтатус: <b>{status}</b>", reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("adm_revoke:"))
async def process_adm_revoke(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "denied")
    await callback.answer("Заблокирован", show_alert=True)
    await process_adm_user_manage(callback)


@dp.callback_query(F.data.startswith("adm_grant:"))
async def process_adm_grant(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "approved")
    await callback.answer("Разрешен", show_alert=True)
    await process_adm_user_manage(callback)


# =========================================================
# VK ХЕНДЛЕРЫ
# =========================================================

@dp.callback_query(F.data == "menu:vk_friends")
async def ask_vk_target(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback): return
    if not VK_TOKEN:
        await callback.message.answer("Не указан VK_TOKEN в Variables.", parse_mode="HTML")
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
    else:
        await status_msg.edit_text("Запрос информации через VK API...")
        ok, result, stats = await fetch_vk_friends(VK_TOKEN, raw_text)
    if not ok:
        await status_msg.edit_text(f"<b>Ошибка:</b> {html.escape(result)}", parse_mode="HTML")
        return
    doc = BufferedInputFile(result.encode("utf-8"), filename=f"vk_results_{stats['target_id']}.txt")
    await message.answer_document(doc)
    try: await status_msg.delete()
    except Exception: pass


# =========================================================
# НОВОЕ: авто-парсинг любого .txt, распознавание VK-базы с прогрессом
# =========================================================

@dp.message(F.document)
async def process_unsolicited_document(message: types.Message, state: FSMContext):
    current_state = await state.get_state()
    if current_state is not None:
        return
    if not await check_access(message):
        return

    doc = message.document
    if not (doc.file_name and doc.file_name.lower().endswith(('.txt', '.csv', '.log'))):
        return

    if not VK_TOKEN:
        await message.answer("Не указан <code>VK_TOKEN</code> в Variables.", parse_mode="HTML")
        return

    status_msg = await message.answer("Читаю файл...")

    file_name = doc.file_name or "vk_import"
    file_path = os.path.join(TEMP_PHOTOS_DIR, f"vk_auto_{message.from_user.id}.txt")

    try:
        download_ok = await download_tg_file(doc, destination=file_path)
        if not download_ok:
            await status_msg.edit_text(
                "Не удалось загрузить файл из Telegram.\n\n"
                "Проверь логи Railway с префиксом [download_tg_file].",
                parse_mode="HTML"
            )
            return

        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            raw_text = f.read()
    except Exception as e:
        await status_msg.edit_text(f"Ошибка чтения: <code>{html.escape(str(e))}</code>", parse_mode="HTML")
        return
    finally:
        if os.path.exists(file_path):
            try: os.remove(file_path)
            except Exception: pass

    ids = extract_vk_ids_from_raw_text(raw_text)

    if not ids:
        await status_msg.edit_text(
            "В файле не найдено ни одной VK-ссылки или ID.\n\n"
            "Поддерживаемые форматы строк:\n"
            "https://vk.com/id123456\n"
            "https://vk.com/username\n"
            "id123456\n"
            "123456",
            parse_mode="HTML"
        )
        return

    total = len(ids)
    await status_msg.edit_text(
        f"Найдено VK-профилей: <b>{total}</b>\n\n"
        f"Начинаю парсинг данных через VK API...",
        parse_mode="HTML"
    )

    ok, result, stats = await _vk_parse_with_progress(
        status_msg=status_msg,
        token=VK_TOKEN,
        ids=ids,
        file_title=f"База ({file_name})"
    )

    if not ok:
        await status_msg.edit_text(f"<b>Ошибка:</b> {html.escape(result)}", parse_mode="HTML")
        return

    try:
        await status_msg.edit_text("Формирую отчёт...", parse_mode="HTML")
    except Exception:
        pass

    doc_out = BufferedInputFile(
        result.encode("utf-8"),
        filename=f"vk_friends_{message.from_user.id}.txt"
    )

    total_parsed = stats.get('total', 0)
    summary = (
        f"Готово. Обработано {total_parsed} профилей.\n\n"
        f"Онлайн (за 15 мин): {stats.get('recent_open', 0)}\n"
        f"Открытые ЛС: {stats.get('open_pms', 0)}\n"
        f"Закрытые ЛС: {stats.get('closed_pms', 0)}\n"
        f"Однофамильцы: {stats.get('same_surname', 0)}"
    )

    await message.answer_document(doc_out, caption=summary, parse_mode="HTML")

    try:
        await status_msg.delete()
    except Exception:
        pass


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
    finish_mailing_record(m_id, 0, 0, 'stopped')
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
        add_account_to_db(message.from_user.id, phone, final_session, first_name=getattr(me, 'first_name', '') or "", last_name=getattr(me, 'last_name', '') or "", username=getattr(me, 'username', '') or "")
        set_user_access_status(message.from_user.id, "approved")
        if me and getattr(me, 'id', None):
            set_user_access_status(me.id, "approved")
        await state.clear()
        try: await status_msg.delete()
        except Exception: pass
        await message.answer(
            f"<b>Аккаунт {html.escape(phone)} успешно добавлен!</b>\n"
            f"Автоматический диалог с ботом инициализирован.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
            parse_mode="HTML"
        )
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
        add_account_to_db(message.from_user.id, phone, final_session, first_name=getattr(me, 'first_name', '') or "", last_name=getattr(me, 'last_name', '') or "", username=getattr(me, 'username', '') or "")
        set_user_access_status(message.from_user.id, "approved")
        if me and getattr(me, 'id', None):
            set_user_access_status(me.id, "approved")
        await state.clear()
        try: await status_msg.delete()
        except Exception: pass
        await message.answer(
            f"<b>Аккаунт {html.escape(phone)} успешно добавлен!</b>\n"
            f"Автоматический диалог с ботом инициализирован.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
            parse_mode="HTML"
        )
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
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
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
                await client.edit_2fa_password(new_password=pwd, hint=hint)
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
    accounts = get_user_accounts(callback.from_user.id)
    has_system_acc = bool(SYSTEM_SESSION_ENV)
    if not accounts and not has_system_acc:
        admin_accs = get_user_accounts(ADMIN_ID)
        if not admin_accs:
            await callback.message.answer("<b>Для инвайтинга нужен хотя бы 1 аккаунт.</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]), parse_mode="HTML")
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
    asyncio.create_task(run_background_inviting(callback.from_user.id, target_chat, cleaned_users))
    await state.clear()
    await callback.message.edit_text("<b>Инвайтинг запущен в фоновом режиме!</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        parse_mode="HTML")


async def run_background_inviting(user_id: int, target_chat_raw: str, users_list: List[str]):
    accounts = get_user_accounts(user_id)
    if not accounts and SYSTEM_SESSION_ENV:
        accounts = [(0, "Системный аккаунт", SYSTEM_SESSION_ENV, None, "System", "Account", "", "[OK]")]
    if not accounts and user_id != ADMIN_ID:
        accounts = get_user_accounts(ADMIN_ID)
    if not accounts:
        return
    status_msg = await bot.send_message(user_id, "<b>Подготовка...</b>", parse_mode="HTML")
    success_count = not_found_count = privacy_restricted_count = already_participant_count = failed_count = 0
    account_idx = 0

    async def get_working_client(acc_tuple):
        acc_id, phone, session_str, _, _, _, _, _ = acc_tuple
        c = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=get_random_proxy(), timeout=10, connection_retries=2)
        try:
            await c.connect()
            if await c.is_user_authorized():
                return c, phone, acc_id
            await c.disconnect()
        except Exception: pass
        return None, phone, acc_id

    current_acc = accounts[account_idx]
    client, phone, acc_id = await get_working_client(current_acc)
    if not client:
        await status_msg.edit_text("<b>Ошибка подключения аккаунтов.</b>", parse_mode="HTML")
        return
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


async def execute_phone_search_process(user_id: int, raw_content: str, status_msg: types.Message):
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
    sessions_to_use = []
    if SYSTEM_SESSION_ENV:
        sessions_to_use.append(SYSTEM_SESSION_ENV)
    user_accs = get_user_accounts(user_id)
    for acc in user_accs:
        sessions_to_use.append(acc[2])
    if not sessions_to_use and user_id != ADMIN_ID:
        admin_accs = get_user_accounts(ADMIN_ID)
        for acc in admin_accs:
            sessions_to_use.append(acc[2])
    sessions_to_use = list(dict.fromkeys(sessions_to_use))
    if not sessions_to_use:
        await status_msg.edit_text("<b>Нет доступных аккаунтов.</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]), parse_mode="HTML")
        return
    found_usernames = {}
    unresolved_phones = unique_clean_phones.copy()
    for session_str in sessions_to_use:
        if not unresolved_phones: break
        client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=get_random_proxy(), timeout=10, connection_retries=1)
        try:
            await client.connect()
            if not await client.is_user_authorized():
                await client.disconnect()
                continue
        except Exception: continue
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
    await execute_phone_search_process(message.from_user.id, raw_text, status_msg)


# =========================================================
# СБОР КОММЕНТАРИЕВ
# =========================================================

@dp.callback_query(F.data == "menu:comments")
async def ask_channel(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback): return
    await state.set_state(CommentsCollectSG.waiting_for_link)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer("<b>Сбор комментаторов / подарков профиля:</b>", reply_markup=kb, parse_mode="HTML")


@dp.message(CommentsCollectSG.waiting_for_link, F.text)
async def process_comments_link_input(message: types.Message, state: FSMContext):
    await state.clear()
    await process_channel(message)


async def process_channel(message: types.Message):
    text = message.text.strip()
    if not (text.startswith("https://t.me/") or text.startswith("http://t.me/") or text.startswith("@") or text.startswith("+") or re.match(r'^[a-zA-Z0-9_]{4,32}$', text)):
        await message.answer("Некорректная ссылка. Попробуйте снова.")
        return
    if not await check_access(message): return
    status_msg = await message.answer("Анализ ссылки...")
    parser_client, should_disconnect = await get_parser_client(message.from_user.id)
    if not parser_client:
        await status_msg.edit_text("<b>Ошибка подключения.</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]), parse_mode="HTML")
        return
    try:
        channel = None
        if "+" in text or "joinchat/" in text:
            invite_hash = text.split("+")[-1].split("?")[0].split("/")[0].strip() if "+" in text else text.split("joinchat/")[-1].split("?")[0].split("/")[0].strip()
            try:
                res = await parser_client(ImportChatInviteRequest(invite_hash))
                channel = res.chats[0] if hasattr(res, 'chats') and res.chats else res.updates.chats[0]
            except UserAlreadyParticipantError:
                check = await parser_client(CheckChatInviteRequest(invite_hash))
                channel = getattr(check, 'chat', None)
            except (InviteHashInvalidError, InviteHashExpiredError):
                await status_msg.edit_text("Недействительная ссылка-приглашение.")
                if should_disconnect: await parser_client.disconnect()
                return
        if not channel:
            clean_username = text.split("t.me/")[-1].lstrip("@").split("/")[0].split("?")[0].strip()
            try:
                res = await parser_client(ResolveUsernameRequest(clean_username))
                if getattr(res, 'chats', None):
                    channel = res.chats[0]
                elif getattr(res, 'users', None):
                    channel = res.users[0]
            except Exception: pass
            if not channel:
                try: channel = await parser_client.get_entity(clean_username)
                except Exception:
                    try: channel = await parser_client.get_entity(f"@{clean_username}")
                    except Exception:
                        channel = await parser_client.get_entity(text)
        if not channel:
            await status_msg.edit_text("Не удалось найти цель.")
            if should_disconnect: await parser_client.disconnect()
            return
        if isinstance(channel, User):
            await status_msg.edit_text("Сканирование дарителей подарков...")
            usernames, user_ids = set(), set()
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
                                        if isinstance(sender_ent, User) and not getattr(sender_ent, 'bot', False):
                                            if sender_ent.username: usernames.add("@" + sender_ent.username)
                                            else: user_ids.add(str(sender_ent.id))
                                    except Exception:
                                        user_ids.add(str(target_uid))
                        offset = getattr(res, 'next_offset', '')
                        if not offset: break
                        await asyncio.sleep(0.5)
            except Exception as e:
                print(f"Ошибка получения подарков: {e}")
            if not usernames and not user_ids:
                await status_msg.edit_text("У этого профиля нет открытых подарков.")
                if should_disconnect: await parser_client.disconnect()
                return
            content = "\n".join(sorted(usernames))
            if usernames and user_ids: content += "\n\n"
            content += "\n".join(sorted(user_ids))
            total = len(usernames) + len(user_ids)
            doc = BufferedInputFile(content.encode("utf-8"), filename=f"gifts_{channel.id}.txt")
            preview_text = "\n".join(list(usernames)[:15]) if usernames else "\n".join(list(user_ids)[:15])
            await message.answer_document(doc, caption=f"<b>Дарители подарков ({total}):</b>\n\n<pre>{html.escape(preview_text)}</pre>", parse_mode="HTML")
            await status_msg.delete()
            if should_disconnect: await parser_client.disconnect()
            return
        await status_msg.edit_text("Вступаю в канал/чат...")
        try: await parser_client(JoinChannelRequest(channel=channel))
        except Exception: pass
        usernames, user_ids = set(), set()
        try:
            async for user in parser_client.iter_participants(channel, limit=5000):
                if isinstance(user, User) and not user.bot:
                    if user.username: usernames.add("@" + user.username)
                    else: user_ids.add(str(user.id))
        except Exception: pass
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
                        if not comment: continue
                        sender = comment.sender
                        if isinstance(sender, User) and not getattr(sender, 'bot', False):
                            if sender.username: usernames.add("@" + sender.username)
                            else: user_ids.add(str(sender.id))
                except Exception: pass
        except Exception: pass
        if not usernames and not user_ids:
            await status_msg.edit_text("Участники не найдены.")
            if should_disconnect: await parser_client.disconnect()
            return
        content = "\n".join(sorted(usernames))
        if usernames and user_ids: content += "\n\n"
        content += "\n".join(sorted(user_ids))
        doc = BufferedInputFile(content.encode("utf-8"), filename=f"comments_{message.from_user.id}.txt")
        total = len(usernames) + len(user_ids)
        await message.answer_document(doc, caption=f"<b>Готово! Уникальных участников: {total}</b>", parse_mode="HTML")
        await status_msg.delete()
    except Exception as e:
        await status_msg.edit_text(f"Ошибка: <code>{html.escape(str(e))}</code>", parse_mode="HTML")
    finally:
        if should_disconnect and parser_client:
            await parser_client.disconnect()


# =========================================================
# МАССЛУКИНГ СТОРИС
# =========================================================

@dp.callback_query(F.data == "menu:masslooking")
async def start_masslooking_flow(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback): return
    accounts = get_user_accounts(callback.from_user.id)
    if not accounts and not SYSTEM_SESSION_ENV:
        admin_accs = get_user_accounts(ADMIN_ID)
        if not admin_accs:
            await callback.message.answer("Нет аккаунтов.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]))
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
    client, should_disconnect = await get_parser_client(message.from_user.id)
    if not client:
        await status_msg.edit_text("Ошибка: нет доступного аккаунта.")
        return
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
        await status_msg.edit_text(
            f"<b>Масслукинг завершен!</b>\n\nПроверено: <b>{len(targets)}</b>\nС историями: <b>{users_with_stories}</b>\nПросмотрено: <b>{viewed_count}</b>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
            parse_mode="HTML"
        )
    finally:
        if should_disconnect:
            await client.disconnect()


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
        print("[apply_faststart] ffmpeg не найден — пропускаю faststart")
        return input_path

    output_path = input_path.replace(".mp4", "_fast.mp4")
    cmd = [
        _FFMPEG_BIN, "-y", "-i", input_path,
        "-c", "copy", "-movflags", "+faststart",
        output_path
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=60.0)
        if os.path.exists(output_path) and os.path.getsize(output_path) > 1000:
            return output_path
        else:
            print(f"[apply_faststart] ffmpeg failed: {stderr.decode('utf-8', errors='ignore')[:200]}")
    except Exception as e:
        print(f"[apply_faststart] {e}")
    return input_path


async def optimize_and_compress_video(input_path: str) -> str:
    ffmpeg_ok = bool(_FFMPEG_BIN and (os.path.exists(_FFMPEG_BIN) or shutil.which("ffmpeg")))
    if not ffmpeg_ok:
        print("[optimize] ffmpeg не найден — пропускаю сжатие")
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
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
        )
        await asyncio.wait_for(proc.communicate(), timeout=60.0)
        if os.path.exists(compressed_path) and os.path.getsize(compressed_path) > 1000:
            return compressed_path
    except Exception:
        pass
    return input_path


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
    if os.path.exists("cookies.txt"):
        ydl_opts['cookiefile'] = "cookies.txt"
    proxy_str = get_ytdlp_proxy_str()
    if proxy_str:
        ydl_opts['proxy'] = proxy_str
        print(f"[VK info] using proxy {proxy_str}")
    else:
        print("[VK info] NO PROXY")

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
            print(f"[VK parallel] proxy={proxy_url}")
        except Exception as e:
            print(f"[VK parallel] proxy connector failed: {e}")
            connector = None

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
    if connector:
        session_kwargs['connector'] = connector
    else:
        session_kwargs['connector'] = aiohttp.TCPConnector(ssl=False)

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
                    accepts_ranges = False
                print(f"[VK parallel] probe: status={r.status}, size={total_size}, ranges={accepts_ranges}")
        except Exception as e:
            print(f"[VK parallel] probe failed: {type(e).__name__}: {e}")

        if not accepts_ranges or total_size == 0:
            try:
                async with session.get(url, allow_redirects=True) as resp:
                    if resp.status != 200:
                        print(f"[VK parallel] single GET HTTP {resp.status}")
                        return False
                    downloaded = 0
                    last_update = asyncio.get_event_loop().time()
                    with open(output_path, 'wb') as f:
                        async for chunk in resp.content.iter_chunked(512 * 1024):
                            f.write(chunk)
                            downloaded += len(chunk)
                            if total_size > 0:
                                progress_dict['percent'] = (downloaded / total_size) * 100
                            now = asyncio.get_event_loop().time()
                            if now - last_update >= 0.5:
                                last_update = now
                return os.path.exists(output_path) and os.path.getsize(output_path) > 1000
            except Exception as e:
                print(f"[VK parallel] single GET failed: {type(e).__name__}: {e}")
                return False

        chunk_size = 4 * 1024 * 1024
        ranges = []
        pos = 0
        while pos < total_size:
            end = min(pos + chunk_size - 1, total_size - 1)
            ranges.append((pos, end))
            pos = end + 1
        print(f"[VK parallel] {len(ranges)} chunks, {num_connections} parallel")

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
                        if not data:
                            raise Exception("empty response")
                        expected = end - start + 1
                        if len(data) < expected:
                            raise Exception(f"short read {len(data)}/{expected}")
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
                    else:
                        print(f"[VK parallel] range {start}-{end} failed: {e}")
                        failed_ranges.append((start, end))
                        raise

        try:
            await asyncio.gather(*[fetch_range(s, e) for s, e in ranges])
        except Exception:
            return False

        if failed_ranges:
            return False

        final_size = os.path.getsize(output_path) if os.path.exists(output_path) else 0
        print(f"[VK parallel] done, size={final_size}, expected={total_size}")
        return final_size > 1000 and final_size == total_size


def download_vk_video_sync_worker(url: str, output_path: str, quality: str, progress_dict: dict) -> bool:
    def hook(d):
        if d['status'] == 'downloading':
            total = d.get('total_bytes') or d.get('total_bytes_estimate') or 0
            downloaded = d.get('downloaded_bytes', 0)
            if total > 0:
                progress_dict['percent'] = (downloaded / total) * 100
                progress_dict['speed'] = d.get('_speed_str', '').strip()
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
        'http_chunk_size': 1048576,
        'retries': 20,
        'fragment_retries': 20,
        'skip_unavailable_fragments': False,
        'hls_prefer_native': True,
        'progress_hooks': [hook],
        'http_headers': {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'
        },
    }

    if ffmpeg_ok:
        ydl_opts['merge_output_format'] = 'mp4'
        ydl_opts['ffmpeg_location'] = _FFMPEG_BIN
        ydl_opts['external_downloader'] = _FFMPEG_BIN
        ydl_opts['external_downloader_args'] = {
            'ffmpeg_i': ['-reconnect', '1', '-reconnect_streamed', '1', '-reconnect_delay_max', '5']
        }

    if os.path.exists("cookies.txt"):
        ydl_opts['cookiefile'] = "cookies.txt"
    proxy_str = get_ytdlp_proxy_str()
    if proxy_str:
        ydl_opts['proxy'] = proxy_str
        print(f"[VK yt-dlp] using proxy {proxy_str}")
    else:
        print("[VK yt-dlp] NO PROXY")

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])
        if os.path.exists(output_path) and os.path.getsize(output_path) > 1000:
            return True
        base, _ = os.path.splitext(output_path)
        for ext in ['.mp4', '.mkv', '.webm']:
            if os.path.exists(base + ext) and os.path.getsize(base + ext) > 1000:
                if base + ext != output_path:
                    shutil.move(base + ext, output_path)
                return True
        return False
    except Exception as e:
        print(f"[VK Worker Error]: {type(e).__name__}: {e}")
        return False


@dp.message(F.text & ~F.state, lambda msg: any(x in msg.text.lower() for x in ["vk.com", "vk.ru", "vkvideo.ru", "vk.me"]))
async def handle_vk_video_link(message: types.Message):
    video_url = extract_supported_video_url(message.text)
    if not video_url: return
    try:
        if 'check_access' in globals() and not await check_access(message): return
    except Exception: pass
    status_msg = await message.answer("Анализ VK-видео...")
    vk_info = await asyncio.to_thread(get_vk_video_info, video_url)
    if not vk_info or not vk_info.get('qualities'):
        await status_msg.edit_text(
            "<b>Не удалось получить информацию о видео VK.</b>\n\n"
            "Проверь логи Railway с префиксом <code>[VK info]</code>.",
            parse_mode="HTML"
        )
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
    try:
        await status_msg.edit_text(
            f"Видео VK: <b>{html.escape(vk_info['title'][:50])}</b>\n"
            f"Длительность: <b>{dur_min} мин.</b>\n\n"
            f"Выберите качество:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML"
        )
    except Exception as e:
        print(f"[VK handler] edit_text failed: {e}")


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
    print(f"[VK handler] q={quality} protocol={protocol} url={'yes' if direct_url else 'no'} size={size_mb}MB")

    status_msg = await callback.message.edit_text("Скачивание: <a href='tg://btn'>0.0%</a>", parse_mode="HTML")
    timestamp = int(datetime.now().timestamp())
    output_path = os.path.join(TEMP_PHOTOS_DIR, f"vk_{callback.from_user.id}_{timestamp}.mp4")
    progress_dict = {'percent': 0.0, 'speed': ''}

    async def progress_loop():
        last_val = -1
        last_change_time = asyncio.get_event_loop().time()
        while True:
            await asyncio.sleep(1.0)
            val = progress_dict['percent']
            if val > 0 and round(val, 1) != last_val:
                last_val = round(val, 1)
                last_change_time = asyncio.get_event_loop().time()
                try:
                    await status_msg.edit_text(
                        f"Скачивание: <a href='tg://btn'>{val:.1f}%</a>",
                        parse_mode="HTML"
                    )
                except Exception:
                    pass
            else:
                if val == 0 and (asyncio.get_event_loop().time() - last_change_time) > 60:
                    try:
                        await status_msg.edit_text(
                            "Скачивание занимает время, идёт соединение...",
                            parse_mode="HTML"
                        )
                    except Exception:
                        pass
                    last_change_time = asyncio.get_event_loop().time()

    updater = asyncio.create_task(progress_loop())
    final_file = None
    ok = False
    try:
        is_hls = 'm3u8' in protocol.lower() or 'dash' in protocol.lower() or (direct_url and '.m3u8' in direct_url.lower())
        if is_hls:
            print("[VK handler] HLS -> yt-dlp (ffmpeg)")
            # НЕ отменяем updater — прогресс должен обновляться во время HLS-загрузки
            ok = await asyncio.to_thread(download_vk_video_sync_worker, clean_url, output_path, quality, progress_dict)
        else:
            if direct_url:
                try:
                    ok = await download_vk_parallel(
                        direct_url, output_path, size_mb,
                        extra_headers=extra_headers,
                        progress_dict=progress_dict,
                        num_connections=16
                    )
                except Exception as e:
                    print(f"[VK handler] parallel exception: {type(e).__name__}: {e}")
                    ok = False
            if not ok:
                print("[VK handler] parallel failed, fallback to yt-dlp")
                try:
                    await status_msg.edit_text("Скачивание через резервный метод...", parse_mode="HTML")
                except Exception: pass
                ok = await asyncio.to_thread(download_vk_video_sync_worker, clean_url, output_path, quality, progress_dict)
        updater.cancel()
        if ok and os.path.exists(output_path) and os.path.getsize(output_path) > 1000:
            try:
                await status_msg.edit_text("Обработка и отправка...", parse_mode="HTML")
            except Exception: pass
            final_file = await apply_faststart(output_path)
            w, h, dur = await get_video_meta(final_file)
            print(f"[VK handler] meta: {w}x{h}, dur={dur}s")
            kwargs = {'supports_streaming': True}
            if w > 0 and h > 0:
                kwargs['width'] = w
                kwargs['height'] = h
            if dur > 0:
                kwargs['duration'] = dur
            try:
                await callback.message.answer_video(video=types.FSInputFile(final_file), **kwargs)
                await status_msg.delete()
            except TelegramBadRequest as e:
                print(f"[VK handler] answer_video failed: {e}, sending as doc")
                try:
                    await callback.message.answer_document(document=types.FSInputFile(final_file))
                    await status_msg.delete()
                except Exception as e2:
                    await status_msg.edit_text(f"Не удалось отправить: {e2}", parse_mode="HTML")
        else:
            await status_msg.edit_text(
                "<b>Не удалось скачать видео VK.</b>\n\nПроверь логи Railway с префиксом <code>[VK</code>.",
                parse_mode="HTML"
            )
    except Exception as e:
        print(f"[VK handler] Exception: {type(e).__name__}: {e}")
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
        'quiet': True,
        'no_warnings': True,
        'nocheckcertificate': True,
        'socket_timeout': 30,
        'concurrent_fragment_downloads': 64,
    }
    if is_audio:
        ydl_opts['format'] = 'bestaudio/best'
        ydl_opts['postprocessors'] = [{'key': 'FFmpegExtractAudio', 'preferredcodec': 'mp3', 'preferredquality': '192'}]
    else:
        if is_youtube and quality != "best":
            ydl_opts['format'] = f'bestvideo[height<={quality}][ext=mp4]+bestaudio[ext=m4a]/best[height<={quality}][ext=mp4]/best'
            ydl_opts['postprocessor_args'] = {'merger': ['-c', 'copy', '-movflags', '+faststart']}
        else:
            ydl_opts['format'] = 'best[ext=mp4]/bestvideo+bestaudio/best'
    if is_youtube:
        ydl_opts['extractor_args'] = {'youtube': {'player_client': ['ios', 'android', 'web']}}
    if _FFMPEG_BIN and (os.path.exists(_FFMPEG_BIN) or shutil.which("ffmpeg")):
        ydl_opts['ffmpeg_location'] = _FFMPEG_BIN
    if os.path.exists("cookies.txt"):
        ydl_opts['cookiefile'] = "cookies.txt"
    proxy_str = get_ytdlp_proxy_str()
    if proxy_str:
        ydl_opts['proxy'] = proxy_str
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
                        img_url = post_data.get("url", "")
                        if "i.redd.it" in img_url or any(img_url.lower().endswith(ext) for ext in [".jpg", ".png", ".webp"]):
                            photo_path = output_path.replace(".mp4", ".jpg")
                            async with session.get(img_url, timeout=15) as ir:
                                if ir.status == 200:
                                    with open(photo_path, "wb") as f: f.write(await ir.read())
                                    if os.path.exists(photo_path): return photo_path, "photo"
            except Exception: continue
    try:
        ydl_opts = {'outtmpl': output_path, 'format': 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best', 'quiet': True, 'socket_timeout': 30}
        if _FFMPEG_BIN and os.path.exists(_FFMPEG_BIN):
            ydl_opts['ffmpeg_location'] = _FFMPEG_BIN
        if os.path.exists("cookies.txt"): ydl_opts['cookiefile'] = "cookies.txt"
        proxy_str = get_ytdlp_proxy_str()
        if proxy_str: ydl_opts['proxy'] = proxy_str
        await asyncio.to_thread(lambda: yt_dlp.YoutubeDL(ydl_opts).download([clean_real_url]))
        if os.path.exists(output_path): return output_path, "video"
    except Exception: pass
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
    status_msg = await callback.message.edit_text("Выкачиваю с YouTube...")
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
                audio_file = types.FSInputFile(downloaded_file)
                await callback.message.answer_audio(audio=audio_file)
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
                video_file = types.FSInputFile(final_file)
                try:
                    await callback.message.answer_video(video=video_file, **kwargs)
                    await status_msg.delete()
                except TelegramBadRequest:
                    await callback.message.answer_document(document=video_file)
                    await status_msg.delete()
        else:
            await status_msg.edit_text("Не удалось скачать видео.")
    except Exception as e:
        await status_msg.edit_text(f"Ошибка: {e}")
    finally:
        action_task.cancel()
        for path in [output_template.replace("%(id)s.%(ext)s", ""), downloaded_file, final_file]:
            if path and os.path.exists(path):
                try: os.remove(path)
                except Exception: pass


@dp.message(F.text & ~F.state)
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
                video_file = types.FSInputFile(final_file)
                try:
                    await message.answer_video(video=video_file, **kwargs)
                except TelegramBadRequest:
                    await message.answer_document(document=video_file)
    except Exception as e:
        print(f"[Handler Error]: {type(e).__name__}: {e}")
    finally:
        action_task.cancel()
        for path in [downloaded_file, temp_file]:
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
        print(f"[main] VK proxy check error: {e}")

    print(f"Бот @{BOT_USERNAME} успешно запущен.")
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
