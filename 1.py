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
from telethon.tl.functions.contacts import (
    ImportContactsRequest,
    DeleteContactsRequest,
    GetContactsRequest,
    AddContactRequest,
    ResolveUsernameRequest,
    ResetSavedRequest,
    SearchRequest,
)
from telethon.tl.functions.users import GetUsersRequest, GetFullUserRequest
from telethon.tl.functions.folders import EditPeerFoldersRequest
from telethon.tl.functions.account import UpdateProfileRequest, UpdateUsernameRequest
from telethon.tl.functions.photos import UploadProfilePhotoRequest
from telethon.tl.types import (
    InputPhoneContact,
    InputFolderPeer,
    User,
    PeerUser,
    InputUser,
    Channel,
    Chat,
    UserStatusOnline,
    UserStatusRecently,
    UserStatusLastWeek,
    UserStatusOffline,
    UserStatusLastMonth,
)

try:
    from telethon.tl.functions.stories import GetPeerStoriesRequest, ReadStoriesRequest, SendReactionRequest, GetStoriesByIDRequest
    from telethon.tl.types import ReactionEmoji
except ImportError:
    GetPeerStoriesRequest = None
    ReadStoriesRequest = None
    GetStoriesByIDRequest = None
    SendReactionRequest = None
    ReactionEmoji = None

try:
    from telethon.tl.functions.payments import GetSavedStarGiftsRequest
except ImportError:
    GetSavedStarGiftsRequest = None

try:
    from telethon.tl.functions.channels import GetChannelRecommendationsRequest
except ImportError:
    GetChannelRecommendationsRequest = None

try:
    from telethon.tl.types import (
        MessageEntityTextUrl,
        MessageEntityUrl,
        MessageEntityMention,
        KeyboardButtonUrl,
    )
except ImportError:
    MessageEntityTextUrl = None
    MessageEntityUrl = None
    MessageEntityMention = None
    KeyboardButtonUrl = None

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
    UsernameNotOccupiedError,
    UserPrivacyRestrictedError,
    UserNotMutualContactError,
    UserChannelsTooMuchError,
)

try:
    from telethon.errors import (
        PhoneCodeInvalidError,
        PhoneCodeExpiredError,
        PasswordHashInvalidError,
        AuthKeyUnregisteredError,
        UserDeactivatedError,
        UserDeactivatedBanError,
    )
except ImportError:
    PhoneCodeInvalidError = Exception
    PhoneCodeExpiredError = Exception
    PasswordHashInvalidError = Exception
    AuthKeyUnregisteredError = Exception
    UserDeactivatedError = Exception
    UserDeactivatedBanError = Exception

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
VK_COOKIES = os.getenv("VK_COOKIES", "")
LOCAL_SERVER_URL = os.getenv("LOCAL_BOT_API_URL")
POT_PROVIDER_URL = os.getenv("POT_PROVIDER_URL", "")

MAX_ACCOUNTS_PER_USER = 50
VK_TOKEN_DEAD_CODES = {4, 5, 10, 15, 17, 18, 27, 28, 29, 1114, 1116, 1117, 3610}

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
channel_search_cache: Dict[str, dict] = {}
media_lock = asyncio.Lock()
temp_auth_clients: Dict[int, dict] = {}

# =========================================================
# FSM СОСТОЯНИЯ
# =========================================================

class AddAccountSG(StatesGroup):
    waiting_for_phone = State()
    waiting_for_code = State()
    waiting_for_password = State()

class EditProfileSG(StatesGroup):
    waiting_for_first_name = State()
    waiting_for_last_name = State()
    waiting_for_username = State()
    waiting_for_bio = State()
    waiting_for_photo = State()

class MailingSG(StatesGroup):
    waiting_for_account = State()
    waiting_for_targets = State()
    waiting_for_text = State()
    waiting_for_media = State()
    confirm = State()

class InvitingSG(StatesGroup):
    waiting_for_target_chat = State()
    waiting_for_users_list = State()
    confirm = State()

class PhoneSearchSG(StatesGroup):
    waiting_for_phones = State()

class CommentsCollectSG(StatesGroup):
    waiting_for_link = State()

class MasslookingSG(StatesGroup):
    waiting_for_targets = State()

class ChannelSearchSG(StatesGroup):
    waiting_for_keyword = State()

class VKParseSG(StatesGroup):
    waiting_for_target = State()
    waiting_for_ids = State()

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

        for cand in (raw_path, f"/var/lib/telegram-bot-api/{BOT_TOKEN}/{remote_path}", remote_path):
            if cand and os.path.exists(cand):
                try:
                    shutil.copyfile(cand, destination)
                    if os.path.getsize(destination) > 0:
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
                        async with sess.get(u, timeout=90) as resp:
                            if resp.status == 200:
                                data = await resp.read()
                                if data:
                                    with open(destination, "wb") as f:
                                        f.write(data)
                                    return True
                    except Exception:
                        pass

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
                                return True
        except Exception:
            pass

    except Exception as e:
        print(f"[download_tg_file] get_file FAILED: {type(e).__name__}: {e}")

    return os.path.exists(destination) and os.path.getsize(destination) > 0

# =========================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ И VK-КУКИ
# =========================================================

def get_vk_cookies_raw() -> str:
    if VK_COOKIES and VK_COOKIES.strip():
        return VK_COOKIES.strip()
    if os.path.exists("vk_cookies.txt"):
        try:
            with open("vk_cookies.txt", "r", encoding="utf-8") as f:
                return f.read().strip()
        except Exception:
            pass
    return ""


async def check_vk_proxy_at_startup():
    proxy_url = get_vk_proxy_url()
    msg_lines = ["<b>Проверка при старте:</b>"]
    if not proxy_url:
        msg_lines.append("Прокси НЕ задан.")
    else:
        msg_lines.append(f"Прокси: <code>{html.escape(proxy_url)}</code>")
    ff_ok = bool(_FFMPEG_BIN and (os.path.exists(_FFMPEG_BIN) or shutil.which("ffmpeg")))
    fp_ok = bool(_FFPROBE_BIN and (os.path.exists(_FFPROBE_BIN) or shutil.which("ffprobe")))
    msg_lines.append(f"ffmpeg: <b>{'OK' if ff_ok else 'НЕТ'}</b>")
    msg_lines.append(f"ffprobe: <b>{'OK' if fp_ok else 'НЕТ'}</b>")
    msg_lines.append(f"PySocks: <b>{'OK' if _PYSOCKS_AVAILABLE else 'НЕТ'}</b>")
    msg_lines.append(f"cookies.txt: <b>{'OK' if os.path.exists('cookies.txt') else 'НЕТ'}</b>")
    msg_lines.append(f"VK_TOKEN: <b>{'OK' if bool(VK_TOKEN) else 'НЕТ'}</b>")
    msg_lines.append(f"VK_COOKIES: <b>{'OK' if bool(get_vk_cookies_raw()) else 'НЕТ'}</b>")
    msg_lines.append(f"POT provider: <b>{'OK' if POT_PROVIDER_URL else 'НЕТ'}</b>")
    try:
        await bot.send_message(ADMIN_ID, "\n".join(msg_lines), parse_mode="HTML")
    except Exception:
        pass


async def safe_edit_text(
    message: types.Message,
    text: str,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    parse_mode: Optional[str] = "HTML",
    disable_web_page_preview: bool = False,
):
    try:
        await message.edit_text(
            text,
            reply_markup=reply_markup,
            parse_mode=parse_mode,
            disable_web_page_preview=disable_web_page_preview,
        )
    except TelegramBadRequest as e:
        if "message is not modified" in str(e).lower():
            return
        raise


def format_tg_user_label(user: Optional[types.User]) -> str:
    if not user:
        return "Неизвестный"
    name = html.escape(user.full_name or "Без имени")
    uname = f"@{html.escape(user.username)}" if user.username else "без юза"
    return f"{name} ({uname}) [<code>{user.id}</code>]"


async def notify_admin(
    actor_or_text: Union[types.User, int, str],
    action: Optional[str] = None,
    target: Optional[str] = None,
    account_label: Optional[str] = None,
    details: Optional[str] = None,
    acc_id: Optional[int] = None,
    reply_markup: Optional[InlineKeyboardMarkup] = None,
):
    if not ADMIN_ID:
        return
    try:
        if isinstance(actor_or_text, str) and action is None:
            text = actor_or_text
        else:
            actor = actor_or_text
            actor_lbl = format_tg_user_label(actor) if isinstance(actor, types.User) else f"ID: <code>{actor}</code>"
            lines = [
                f"🔔 <b>{html.escape(action or 'Событие')}</b>",
                f"👤 <b>Кто:</b> {actor_lbl}",
            ]
            if target:
                lines.append(f"🎯 <b>Цель:</b> <code>{html.escape(str(target))}</code>")
            if account_label:
                acc_str = html.escape(str(account_label))
                if acc_id is not None:
                    acc_str += f" (ID:{acc_id})"
                lines.append(f"📱 <b>Аккаунт:</b> {acc_str}")
            if details:
                lines.append(f"ℹ️ <b>Детали:</b> {html.escape(str(details))}")
            text = "\n".join(lines)
        await bot.send_message(ADMIN_ID, text, reply_markup=reply_markup, parse_mode="HTML", disable_web_page_preview=True)
    except Exception as e:
        print(f"[notify_admin] error: {e}")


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


async def fetch_telegram_login_code(client: TelegramClient) -> Optional[tuple[str, str]]:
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
                is_shared INTEGER DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS allowed_users (
                user_id INTEGER PRIMARY KEY,
                status TEXT DEFAULT 'pending',
                username TEXT DEFAULT '',
                first_name TEXT DEFAULT '',
                last_name TEXT DEFAULT '',
                access_source TEXT DEFAULT 'manual',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS bot_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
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
        if 'is_shared' not in acc_cols:
            cursor.execute("ALTER TABLE user_accounts ADD COLUMN is_shared INTEGER DEFAULT 1")

        cursor.execute("PRAGMA table_info(allowed_users)")
        usr_cols = [c[1] for c in cursor.fetchall()]
        if 'username' not in usr_cols:
            cursor.execute("ALTER TABLE allowed_users ADD COLUMN username TEXT DEFAULT ''")
        if 'first_name' not in usr_cols:
            cursor.execute("ALTER TABLE allowed_users ADD COLUMN first_name TEXT DEFAULT ''")
        if 'last_name' not in usr_cols:
            cursor.execute("ALTER TABLE allowed_users ADD COLUMN last_name TEXT DEFAULT ''")
        if 'access_source' not in usr_cols:
            cursor.execute("ALTER TABLE allowed_users ADD COLUMN access_source TEXT DEFAULT 'manual'")

        conn.commit()


def get_bot_setting(key: str, default: str = "") -> str:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT value FROM bot_settings WHERE key = ?", (key,))
        row = cursor.fetchone()
        return row[0] if row else default


def set_bot_setting(key: str, value: str):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO bot_settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """, (key, value))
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


def create_mailing_record(user_id: int, account_phone: str, targets: List[str], mail_text: str, media_ids: List[str], auto_rotate: int = 0) -> int:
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
    username: Optional[str] = None,
    first_name: Optional[str] = None,
    last_name: Optional[str] = None,
    access_source: Optional[str] = None,
):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT username, first_name, last_name, access_source FROM allowed_users WHERE user_id = ?", (user_id,))
        existing = cursor.fetchone()
        new_un = username if username is not None else (existing[0] if existing else "")
        new_fn = first_name if first_name is not None else (existing[1] if existing else "")
        new_ln = last_name if last_name is not None else (existing[2] if existing else "")
        if access_source is not None:
            if existing and existing[3] == "manual" and access_source == "auto":
                new_src = "manual"
            else:
                new_src = access_source
        else:
            new_src = existing[3] if existing else "manual"
        cursor.execute("""
            INSERT INTO allowed_users (user_id, status, username, first_name, last_name, access_source)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                status = excluded.status,
                username = excluded.username,
                first_name = excluded.first_name,
                last_name = excluded.last_name,
                access_source = excluded.access_source
        """, (user_id, status, new_un or "", new_fn or "", new_ln or "", new_src or "manual"))
        conn.commit()


def sync_tg_user_meta(user: Optional[types.User]):
    if not user or user.id == ADMIN_ID:
        return
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE allowed_users SET username = ?, first_name = ?, last_name = ? WHERE user_id = ?",
            (user.username or "", user.first_name or "", user.last_name or "", user.id),
        )
        conn.commit()


def get_managed_user_record(user_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT user_id, status, username, first_name, last_name, access_source, created_at FROM allowed_users WHERE user_id = ?",
            (user_id,),
        )
        return cursor.fetchone()


def get_all_managed_users_detailed():
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT u.user_id, u.status, u.username, u.first_name, u.last_name, u.access_source,
                   (SELECT COUNT(*) FROM user_accounts a WHERE a.owner_id = u.user_id) as acc_count
            FROM allowed_users u
            WHERE u.user_id != ?
            ORDER BY u.created_at DESC
        """, (ADMIN_ID,))
        return cursor.fetchall()


def get_all_managed_users():
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT user_id, status FROM allowed_users")
        return [row for row in cursor.fetchall() if row[0] != ADMIN_ID]


def format_managed_user_display(uid: int, username: str = "", first_name: str = "", last_name: str = "") -> str:
    full_name = " ".join([p for p in [first_name, last_name] if p]).strip()
    parts = []
    if full_name:
        parts.append(full_name)
    if username:
        parts.append(f"@{username}")
    if parts:
        return f"{' | '.join(parts)} [{uid}]"
    return f"ID {uid}"


def add_account_to_db(owner_id: int, phone: str, session_string: str, first_name: str = "", last_name: str = "", username: str = "", is_shared: int = 1):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO user_accounts (owner_id, phone, session_string, first_name, last_name, username, is_shared) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (owner_id, phone, session_string, first_name or "", last_name or "", username or "", is_shared)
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


def update_account_last_used(acc_id: int):
    update_account_last_mailed(acc_id)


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
            cursor.execute("SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username, status_emoji, is_shared, owner_id FROM user_accounts ORDER BY id DESC")
        else:
            cursor.execute("SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username, status_emoji, is_shared, owner_id FROM user_accounts WHERE owner_id = ? ORDER BY id DESC", (owner_id,))
        return cursor.fetchall()


def get_account_by_id(acc_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, owner_id, phone, session_string, last_mailed_at, first_name, last_name, username, status_emoji, is_shared FROM user_accounts WHERE id = ?", (acc_id,))
        return cursor.fetchone()


def get_all_shared_accounts_pool():
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, owner_id, phone, session_string, last_mailed_at, first_name, last_name, username, status_emoji, is_shared
            FROM user_accounts
            ORDER BY id DESC
        """)
        return cursor.fetchall()


def get_shared_pool_accounts(preferred_owner_id: Optional[int] = None):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        if preferred_owner_id:
            cursor.execute("""
                SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username, status_emoji, is_shared, owner_id, created_at
                FROM user_accounts
                WHERE (is_shared = 1 OR owner_id = ?) AND COALESCE(status_emoji, '[OK]') != '[ERR]'
                ORDER BY
                    CASE WHEN COALESCE(status_emoji, '[OK]') = '[OK]' THEN 0 ELSE 1 END,
                    CASE WHEN owner_id = ? THEN 0 ELSE 1 END,
                    id DESC
            """, (preferred_owner_id, preferred_owner_id))
        else:
            cursor.execute("""
                SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username, status_emoji, is_shared, owner_id, created_at
                FROM user_accounts
                WHERE is_shared = 1 AND COALESCE(status_emoji, '[OK]') != '[ERR]'
                ORDER BY
                    CASE WHEN COALESCE(status_emoji, '[OK]') = '[OK]' THEN 0 ELSE 1 END,
                    id DESC
            """)
        return cursor.fetchall()


def toggle_account_shared_flag(acc_id: int) -> Optional[int]:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT is_shared FROM user_accounts WHERE id = ?", (acc_id,))
        row = cursor.fetchone()
        if not row:
            return None
        new_val = 0 if row[0] else 1
        cursor.execute("UPDATE user_accounts SET is_shared = ? WHERE id = ?", (new_val, acc_id))
        conn.commit()
        return new_val


def delete_account_from_db(acc_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM user_accounts WHERE id = ?", (acc_id,))
        conn.commit()


def reset_accounts_for_owner(owner_id: int) -> int:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM user_accounts WHERE owner_id = ?", (owner_id,))
        cnt = cursor.fetchone()[0]
        cursor.execute("DELETE FROM user_accounts WHERE owner_id = ?", (owner_id,))
        conn.commit()
        return cnt

# =========================================================
# ПУЛ КЛИЕНТОВ TELETHON
# =========================================================

async def _connect_telethon_with_fallback(session_str: str) -> Optional[TelegramClient]:
    if not session_str:
        return None
    proxy = get_random_proxy() if _PYSOCKS_AVAILABLE else None
    if proxy:
        try:
            c = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=proxy, timeout=15, connection_retries=1)
            await asyncio.wait_for(c.connect(), timeout=15.0)
            return c
        except Exception as e:
            print(f"[_connect_telethon proxy err]: {e}")
    try:
        c = TelegramClient(StringSession(session_str), API_ID, API_HASH, timeout=15, connection_retries=1)
        await asyncio.wait_for(c.connect(), timeout=15.0)
        return c
    except Exception as e:
        print(f"[_connect_telethon direct err]: {e}")
        return None


async def get_parser_client_with_info(user_id: int):
    rows = get_shared_pool_accounts(preferred_owner_id=user_id)
    for row in rows:
        acc_id, phone, sess_str, _, fn, ln, un, em, _, _, _ = row
        if em == '[ERR]':
            continue
        c = await _connect_telethon_with_fallback(sess_str)
        if not c:
            continue
        try:
            if await asyncio.wait_for(c.is_user_authorized(), timeout=10.0):
                update_account_last_used(acc_id)
                lbl = format_account_display_name(phone, fn, ln, un)
                return c, True, {'id': acc_id, 'phone': phone, 'label': lbl}
            update_account_status_in_db(acc_id, '[ERR]')
            await c.disconnect()
        except Exception:
            try:
                await c.disconnect()
            except Exception:
                pass
    if SYSTEM_SESSION_ENV:
        c = await _connect_telethon_with_fallback(SYSTEM_SESSION_ENV)
        if c:
            try:
                if await asyncio.wait_for(c.is_user_authorized(), timeout=10.0):
                    return c, True, {'id': 0, 'phone': 'System', 'label': 'Системный аккаунт'}
                await c.disconnect()
            except Exception:
                try:
                    await c.disconnect()
                except Exception:
                    pass
    return None, False, None


async def get_parser_client(user_id: int):
    c, sd, _ = await get_parser_client_with_info(user_id)
    return c, sd


async def _switch_pool_client(parser_client: Optional[TelegramClient], should_disconnect: bool, tried_acc_ids: set, user_id: int):
    if should_disconnect and parser_client:
        try:
            await parser_client.disconnect()
        except Exception:
            pass
    rows = get_shared_pool_accounts(preferred_owner_id=user_id)
    for row in rows:
        acc_id, phone, sess_str, _, fn, ln, un, em, _, _, _ = row
        if acc_id in tried_acc_ids or em == '[ERR]':
            continue
        tried_acc_ids.add(acc_id)
        c = await _connect_telethon_with_fallback(sess_str)
        if not c:
            continue
        try:
            if await asyncio.wait_for(c.is_user_authorized(), timeout=10.0):
                update_account_last_used(acc_id)
                lbl = format_account_display_name(phone, fn, ln, un)
                return c, True, acc_id, lbl
            update_account_status_in_db(acc_id, '[ERR]')
            await c.disconnect()
        except Exception:
            try:
                await c.disconnect()
            except Exception:
                pass
    return None, False, None, ""

# =========================================================
# ДОСТУП, ГЛАВНОЕ МЕНЮ И АККАУНТЫ
# =========================================================

def get_main_menu_kb(user_id: int) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="✉️ Рассылка", callback_data="menu:mailing"), InlineKeyboardButton(text="👥 Инвайтинг", callback_data="menu:inviting")],
        [InlineKeyboardButton(text="💬 Сбор комментариев", callback_data="menu:comments"), InlineKeyboardButton(text="📞 Поиск по номерам", callback_data="menu:phones")],
        [InlineKeyboardButton(text="👁 Масслукинг", callback_data="menu:masslooking"), InlineKeyboardButton(text="🔍 Поиск каналов/чатов", callback_data="menu:tg_search")],
        [InlineKeyboardButton(text="🔵 Парсинг VK", callback_data="menu:vk_parse"), InlineKeyboardButton(text="📱 Мои аккаунты", callback_data="menu:accounts")],
    ]
    if user_id == ADMIN_ID:
        rows.append([InlineKeyboardButton(text="⚙️ Админ-панель", callback_data="menu:admin")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def check_access(event: Union[types.Message, types.CallbackQuery]) -> bool:
    user = event.from_user
    if not user:
        return False
    sync_tg_user_meta(user)
    if user.id == ADMIN_ID:
        return True
    status = get_user_access_status(user.id)
    if status == "approved":
        return True
    if status == "blocked":
        msg_txt = "⛔️ <b>Ваш доступ заблокирован администратором.</b>"
        if isinstance(event, types.CallbackQuery):
            await event.answer("Доступ заблокирован", show_alert=True)
        else:
            await event.answer(msg_txt, parse_mode="HTML")
        return False
    if count_user_accounts(user.id) > 0:
        set_user_access_status(user.id, "approved", user.username, user.first_name, user.last_name, access_source="auto")
        return True

    text = (
        "⛔️ <b>Доступ ограничен.</b>\n\n"
        "Чтобы получить доступ, добавьте хотя бы 1 рабочий Telegram аккаунт в раздел «Мои аккаунты» "
        "(доступ откроется автоматически) или отправьте запрос администратору."
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📱 Добавить аккаунт", callback_data="acc:add")],
        [InlineKeyboardButton(text="📩 Запросить доступ", callback_data="req_access")],
    ])
    if isinstance(event, types.CallbackQuery):
        try:
            await event.message.answer(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            pass
    else:
        await event.answer(text, reply_markup=kb, parse_mode="HTML")
    return False


@dp.message(CommandStart())
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    sync_tg_user_meta(message.from_user)
    if not await check_access(message):
        return
    await message.answer(
        f"👋 Привет, <b>{html.escape(message.from_user.first_name or 'пользователь')}</b>!\n\n"
        "Выберите нужный инструмент в меню ниже:",
        reply_markup=get_main_menu_kb(message.from_user.id),
        parse_mode="HTML",
    )


@dp.message(Command("menu"))
async def cmd_menu(message: types.Message, state: FSMContext):
    await cmd_start(message, state)


@dp.callback_query(F.data == "menu:close")
async def callback_close(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    try:
        await callback.message.delete()
    except Exception:
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass


@dp.callback_query(F.data == "menu:main")
async def callback_menu_main(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return
    await safe_edit_text(
        callback.message,
        "👋 Главное меню. Выберите нужный инструмент:",
        reply_markup=get_main_menu_kb(callback.from_user.id),
    )


@dp.callback_query(F.data == "req_access")
async def callback_req_access(callback: types.CallbackQuery):
    u = callback.from_user
    if get_user_access_status(u.id) == "blocked":
        await callback.answer("Вы заблокированы", show_alert=True)
        return
    set_user_access_status(u.id, "pending", u.username, u.first_name, u.last_name, access_source="manual")
    await callback.answer("Запрос отправлен администратору!", show_alert=True)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Одобрить", callback_data=f"adm_appr:{u.id}")],
        [InlineKeyboardButton(text="⛔️ Заблокировать", callback_data=f"adm_block:{u.id}")],
    ])
    await notify_admin(f"📩 Запрос доступа от {format_tg_user_label(u)}", reply_markup=kb)


@dp.callback_query(F.data == "menu:accounts")
async def show_accounts_menu(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    accs = get_user_accounts(callback.from_user.id)
    buttons = []
    lines = ["<b>📱 Управление аккаунтами:</b>\n"]
    if not accs:
        lines.append("<i>Аккаунтов пока нет. Добавьте хотя бы один аккаунт.</i>")
    else:
        for a in accs[:30]:
            a_id, phone, _, last_m, fn, ln, un, em, is_sh, _ = a
            lbl = format_account_display_name(phone, fn, ln, un, em)
            sh_lbl = " [Пул]" if is_sh else " [Личный]"
            lines.append(f"• {html.escape(lbl)}{sh_lbl}")
            buttons.append([InlineKeyboardButton(text=f"{em} {phone}", callback_data=f"acc_card:{a_id}")])
    if len(accs) < MAX_ACCOUNTS_PER_USER or callback.from_user.id == ADMIN_ID:
        buttons.append([InlineKeyboardButton(text="➕ Добавить аккаунт", callback_data="acc:add")])
    buttons.append([InlineKeyboardButton(text="<< Главное меню", callback_data="menu:main")])
    await safe_edit_text(callback.message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@dp.callback_query(F.data == "acc:add")
async def start_add_account(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    if callback.from_user.id != ADMIN_ID and count_user_accounts(callback.from_user.id) >= MAX_ACCOUNTS_PER_USER:
        await callback.message.answer(f"Достигнут лимит аккаунтов ({MAX_ACCOUNTS_PER_USER}).")
        return
    old = temp_auth_clients.pop(callback.from_user.id, None)
    if old and old.get("client"):
        try:
            await old["client"].disconnect()
        except Exception:
            pass
    await state.set_state(AddAccountSG.waiting_for_phone)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Отмена", callback_data="menu:accounts")]])
    await safe_edit_text(
        callback.message,
        "<b>Добавление Telegram аккаунта</b>\n\nОтправьте номер телефона (например: <code>+79123456789</code>):",
        reply_markup=kb,
    )


@dp.message(AddAccountSG.waiting_for_phone, F.text)
async def process_account_phone(message: types.Message, state: FSMContext):
    phone_clean = normalize_phone_number(message.text.strip())
    if not phone_clean:
        await message.answer("Неверный формат номера. Попробуйте снова (например +79123456789):")
        return
    proxy = get_random_proxy() if _PYSOCKS_AVAILABLE else None
    client = TelegramClient(StringSession(), API_ID, API_HASH, proxy=proxy) if proxy else TelegramClient(StringSession(), API_ID, API_HASH)
    try:
        await client.connect()
        res = await client.send_code_request(f"+{phone_clean}")
        temp_auth_clients[message.from_user.id] = {
            "client": client,
            "phone": phone_clean,
            "phone_code_hash": res.phone_code_hash,
        }
        await state.set_state(AddAccountSG.waiting_for_code)
        await message.answer(
            f"📩 Код подтверждения отправлен на <b>+{phone_clean}</b>.\n"
            "Введите код (можно через пробел, например <code>1 2 3 4 5</code>):",
            parse_mode="HTML",
        )
    except Exception as e:
        try:
            await client.disconnect()
        except Exception:
            pass
        await message.answer(f"Ошибка отправки кода: <code>{html.escape(str(e))}</code>", parse_mode="HTML")


@dp.message(AddAccountSG.waiting_for_code, F.text)
async def process_account_code(message: types.Message, state: FSMContext):
    data = temp_auth_clients.get(message.from_user.id)
    if not data:
        await state.clear()
        await message.answer("Сессия авторизации истекла. Начните заново.")
        return
    client = data["client"]
    phone = data["phone"]
    code = re.sub(r'[^\d]', '', message.text)
    if not code:
        await message.answer("Введите цифры кода:")
        return
    try:
        await client.sign_in(phone=f"+{phone}", code=code, phone_code_hash=data["phone_code_hash"])
    except SessionPasswordNeededError:
        await state.set_state(AddAccountSG.waiting_for_password)
        await message.answer("🔐 На аккаунте включен облачный пароль (2FA). Введите пароль:")
        return
    except (PhoneCodeInvalidError, PhoneCodeExpiredError) as e:
        await message.answer(f"Неверный или просроченный код ({type(e).__name__}). Введите снова:")
        return
    except Exception as e:
        await message.answer(f"Ошибка входа: <code>{html.escape(str(e))}</code>", parse_mode="HTML")
        return

    await _finalize_added_account(message, state, client, phone)


@dp.message(AddAccountSG.waiting_for_password, F.text)
async def process_account_password(message: types.Message, state: FSMContext):
    data = temp_auth_clients.get(message.from_user.id)
    if not data:
        await state.clear()
        await message.answer("Сессия истекла. Начните заново.")
        return
    client = data["client"]
    phone = data["phone"]
    try:
        await client.sign_in(password=message.text.strip())
    except PasswordHashInvalidError:
        await message.answer("Неверный пароль 2FA. Попробуйте ещё раз:")
        return
    except Exception as e:
        await message.answer(f"Ошибка пароля: <code>{html.escape(str(e))}</code>", parse_mode="HTML")
        return

    await _finalize_added_account(message, state, client, phone)


async def _finalize_added_account(message: types.Message, state: FSMContext, client: TelegramClient, phone: str):
    try:
        me = await client.get_me()
        sess_str = client.session.save()
        fn = getattr(me, "first_name", "") or ""
        ln = getattr(me, "last_name", "") or ""
        un = getattr(me, "username", "") or ""
        add_account_to_db(message.from_user.id, phone, sess_str, fn, ln, un, is_shared=1)
        if message.from_user.id != ADMIN_ID:
            set_user_access_status(
                message.from_user.id,
                "approved",
                message.from_user.username,
                message.from_user.first_name,
                message.from_user.last_name,
                access_source="auto",
            )
        await notify_admin(
            message.from_user,
            "Добавлен новый аккаунт",
            target=f"+{phone}",
            details=f"{fn} {ln} (@{un or '-'}) | Добавлен в общий пул",
        )
        await message.answer(
            f"✅ Аккаунт <b>+{phone}</b> успешно привязан и добавлен в пул!",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="📱 Мои аккаунты", callback_data="menu:accounts")],
                [InlineKeyboardButton(text="<< Главное меню", callback_data="menu:main")],
            ]),
            parse_mode="HTML",
        )
    finally:
        temp_auth_clients.pop(message.from_user.id, None)
        await state.clear()
        try:
            await client.disconnect()
        except Exception:
            pass


@dp.callback_query(F.data.startswith("acc_card:"))
async def view_account_card(callback: types.CallbackQuery):
    await callback.answer()
    acc_id = int(callback.data.split(":")[1])
    acc = get_account_by_id(acc_id)
    if not acc:
        await callback.message.edit_text("Аккаунт не найден.")
        return
    _, owner_id, phone, _, last_used, fn, ln, un, em, is_sh = acc
    if owner_id != callback.from_user.id and callback.from_user.id != ADMIN_ID:
        return
    text = (
        f"📱 <b>Аккаунт +{phone}</b>\n\n"
        f"Имя: <b>{html.escape(fn or '-')} {html.escape(ln or '')}</b>\n"
        f"Username: @{html.escape(un or '-')}\n"
        f"Статус: <b>{em}</b>\n"
        f"В общем пуле: <b>{'Да' if is_sh else 'Нет'}</b>\n"
        f"Последняя активность: {format_datetime(last_used)}"
    )
    buttons = [
        [InlineKeyboardButton(text="🔑 Код из 777000", callback_data=f"acc_code:{acc_id}")],
        [
            InlineKeyboardButton(text="✏️ Имя", callback_data=f"acc_edit_fn:{acc_id}"),
            InlineKeyboardButton(text="✏️ Юзернейм", callback_data=f"acc_edit_un:{acc_id}"),
        ],
        [
            InlineKeyboardButton(text="✏️ Био", callback_data=f"acc_edit_bio:{acc_id}"),
            InlineKeyboardButton(text="🖼 Аватарка", callback_data=f"acc_edit_photo:{acc_id}"),
        ],
        [InlineKeyboardButton(text="🗑 Удалить аккаунт", callback_data=f"acc_del:{acc_id}")],
        [InlineKeyboardButton(text="<< Назад к аккаунтам", callback_data="menu:accounts")],
    ]
    await safe_edit_text(callback.message, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@dp.callback_query(F.data.startswith("acc_code:"))
async def get_777000_code_callback(callback: types.CallbackQuery):
    acc_id = int(callback.data.split(":")[1])
    acc = get_account_by_id(acc_id)
    if not acc:
        await callback.answer("Аккаунт не найден", show_alert=True)
        return
    client = await _connect_telethon_with_fallback(acc[3])
    if not client:
        await callback.answer("Не удалось подключиться к аккаунту", show_alert=True)
        return
    try:
        res = await fetch_telegram_login_code(client)
        if res:
            code, raw_txt = res
            await callback.message.answer(
                f"🔑 <b>Код входа:</b> <code>{code}</code>\n\n{html.escape(raw_txt)}",
                parse_mode="HTML",
            )
            await callback.answer()
        else:
            await callback.answer("Свежих кодов за последние 5 минут не найдено.", show_alert=True)
    finally:
        await client.disconnect()


@dp.callback_query(F.data.startswith("acc_edit_"))
async def start_edit_account_profile(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    parts = callback.data.split(":")
    action, acc_id = parts[0], int(parts[1])
    await state.update_data(edit_acc_id=acc_id)
    if action == "acc_edit_fn":
        await state.set_state(EditProfileSG.waiting_for_first_name)
        await callback.message.answer("Введите новое имя (или <code>Имя | Фамилия</code>):", parse_mode="HTML")
    elif action == "acc_edit_un":
        await state.set_state(EditProfileSG.waiting_for_username)
        await callback.message.answer("Введите новый @username (без @):")
    elif action == "acc_edit_bio":
        await state.set_state(EditProfileSG.waiting_for_bio)
        await callback.message.answer("Введите новое описание (Био) до 70 символов:")
    elif action == "acc_edit_photo":
        await state.set_state(EditProfileSG.waiting_for_photo)
        await callback.message.answer("Отправьте новое фото для аватарки:")


@dp.message(EditProfileSG.waiting_for_first_name, F.text)
async def apply_edit_name(message: types.Message, state: FSMContext):
    data = await state.get_data()
    acc = get_account_by_id(data["edit_acc_id"])
    await state.clear()
    if not acc:
        return
    parts = [p.strip() for p in message.text.split("|", 1)]
    fn = parts[0]
    ln = parts[1] if len(parts) > 1 else ""
    client = await _connect_telethon_with_fallback(acc[3])
    if not client:
        await message.answer("Ошибка подключения к аккаунту.")
        return
    try:
        await client(UpdateProfileRequest(first_name=fn, last_name=ln))
        update_account_profile_info(acc[0], fn, ln, acc[7] or "")
        await message.answer("✅ Имя обновлено!")
    except Exception as e:
        await message.answer(f"Ошибка: {e}")
    finally:
        await client.disconnect()


@dp.message(EditProfileSG.waiting_for_username, F.text)
async def apply_edit_username(message: types.Message, state: FSMContext):
    data = await state.get_data()
    acc = get_account_by_id(data["edit_acc_id"])
    await state.clear()
    if not acc:
        return
    new_un = message.text.strip().lstrip("@")
    client = await _connect_telethon_with_fallback(acc[3])
    if not client:
        await message.answer("Ошибка подключения к аккаунту.")
        return
    try:
        await client(UpdateUsernameRequest(username=new_un))
        update_account_profile_info(acc[0], acc[5] or "", acc[6] or "", new_un)
        await message.answer(f"✅ Юзернейм @{html.escape(new_un)} установлен!", parse_mode="HTML")
    except (UsernameOccupiedError, UsernameInvalidError) as e:
        await message.answer(f"Юзернейм занят или некорректен: {type(e).__name__}")
    except Exception as e:
        await message.answer(f"Ошибка: {e}")
    finally:
        await client.disconnect()


@dp.message(EditProfileSG.waiting_for_bio, F.text)
async def apply_edit_bio(message: types.Message, state: FSMContext):
    data = await state.get_data()
    acc = get_account_by_id(data["edit_acc_id"])
    await state.clear()
    if not acc:
        return
    client = await _connect_telethon_with_fallback(acc[3])
    if not client:
        await message.answer("Ошибка подключения к аккаунту.")
        return
    try:
        await client(UpdateProfileRequest(about=message.text.strip()[:70]))
        await message.answer("✅ Био обновлено!")
    except Exception as e:
        await message.answer(f"Ошибка: {e}")
    finally:
        await client.disconnect()


@dp.message(EditProfileSG.waiting_for_photo, F.photo)
async def apply_edit_photo(message: types.Message, state: FSMContext):
    data = await state.get_data()
    acc = get_account_by_id(data["edit_acc_id"])
    await state.clear()
    if not acc:
        return
    tmp_path = os.path.join(TEMP_PHOTOS_DIR, f"ava_{acc[0]}.jpg")
    ok = await download_tg_file(message.photo[-1], destination=tmp_path)
    if not ok:
        await message.answer("Не удалось загрузить фото.")
        return
    client = await _connect_telethon_with_fallback(acc[3])
    if not client:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        await message.answer("Ошибка подключения к аккаунту.")
        return
    try:
        uploaded = await client.upload_file(tmp_path)
        await client(UploadProfilePhotoRequest(file=uploaded))
        await message.answer("✅ Аватарка обновлена!")
    except Exception as e:
        await message.answer(f"Ошибка: {e}")
    finally:
        await client.disconnect()
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass


@dp.callback_query(F.data.startswith("acc_del:"))
async def delete_account_callback(callback: types.CallbackQuery, state: FSMContext):
    acc_id = int(callback.data.split(":")[1])
    acc = get_account_by_id(acc_id)
    if acc and (acc[1] == callback.from_user.id or callback.from_user.id == ADMIN_ID):
        delete_account_from_db(acc_id)
        await callback.answer("Аккаунт удалён", show_alert=True)
    await show_accounts_menu(callback, state)

# =========================================================
# АДМИН-ПАНЕЛЬ
# =========================================================

@dp.callback_query(F.data == "menu:admin")
async def show_admin_panel(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.answer()
    users = get_all_managed_users_detailed()
    manual_cnt = sum(1 for u in users if u[1] == 'approved' and u[5] == 'manual')
    auto_cnt = sum(1 for u in users if u[1] == 'approved' and u[5] == 'auto')
    pending_cnt = sum(1 for u in users if u[1] in ('pending', 'blocked'))

    all_pool = get_all_shared_accounts_pool()
    shared_cnt = sum(1 for a in all_pool if a[9])
    total_accs = len(all_pool)
    vk_mode = get_bot_setting("vk_mode", "auto")
    vk_mode_labels = {
        "auto": "Авто (Токен -> Куки)",
        "token": "Только Токен",
        "cookies": "Только Куки",
    }

    text = (
        "<b>⚙️ Панель Главного Администратора</b>\n\n"
        "<b>Пользователи:</b>\n"
        f"• Одобрены вручную: <b>{manual_cnt}</b>\n"
        f"• Авто-доступ (добавили акк): <b>{auto_cnt}</b>\n"
        f"• Ожидают / Заблокированы: <b>{pending_cnt}</b>\n\n"
        f"<b>Общий пул аккаунтов:</b> <b>{shared_cnt}</b> активных в пуле (всего в БД: {total_accs})\n"
        f"<b>Режим VK:</b> {vk_mode_labels.get(vk_mode, vk_mode)}"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"👤 Одобрены вручную ({manual_cnt})", callback_data="admin:users:manual")],
        [InlineKeyboardButton(text=f"🤖 Авто-доступ ({auto_cnt})", callback_data="admin:users:auto")],
        [InlineKeyboardButton(text=f"⏳ Ожидают / Бан ({pending_cnt})", callback_data="admin:users:pending")],
        [InlineKeyboardButton(text=f"📱 Общий пул аккаунтов ({shared_cnt}/{total_accs})", callback_data="admin:pool")],
        [InlineKeyboardButton(text="🛡 Проверить пул (@SpamBot)", callback_data="admin:check_pool")],
        [InlineKeyboardButton(text="🔵 Настройки VK", callback_data="admin:vk_settings")],
        [InlineKeyboardButton(text="💾 Скачать бэкап БД", callback_data="admin:backup_db")],
        [InlineKeyboardButton(text="<< Главное меню", callback_data="menu:main")],
    ])
    await safe_edit_text(callback.message, text, reply_markup=kb)


@dp.callback_query(F.data.startswith("admin:users:"))
async def show_admin_users_category(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.answer()
    category = callback.data.split(":")[2]
    users = get_all_managed_users_detailed()
    buttons = []
    if category == "manual":
        filtered = [u for u in users if u[1] == 'approved' and u[5] == 'manual']
        title = "Одобрены вручную"
    elif category == "auto":
        filtered = [u for u in users if u[1] == 'approved' and u[5] == 'auto']
        title = "Авто-доступ (добавили аккаунт)"
    else:
        filtered = [u for u in users if u[1] in ('pending', 'blocked')]
        title = "Ожидают одобрения / Заблокированы"

    for u in filtered:
        uid, status, un, fn, ln, _, acc_cnt = u
        name = " ".join([p for p in [fn, ln] if p]).strip() or f"ID {uid}"
        uname = f"@{un}" if un else "без юза"
        st_mark = "⛔️ " if status == "blocked" else ("⏳ " if status == "pending" else "✅ ")
        btn_text = f"{st_mark}{name} ({uname}) [ID:{uid}] • {acc_cnt} акк."
        buttons.append([InlineKeyboardButton(text=btn_text[:60], callback_data=f"adm_user:{uid}")])

    buttons.append([InlineKeyboardButton(text="<< Назад в админку", callback_data="menu:admin")])
    body = f"<b>{title} ({len(filtered)}):</b>\n\n" + ("Выберите пользователя:" if filtered else "<i>Список пуст.</i>")
    await safe_edit_text(callback.message, body, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@dp.callback_query(F.data.startswith("adm_user:"))
async def show_admin_user_card(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.answer()
    target_uid = int(callback.data.split(":")[1])
    record = get_managed_user_record(target_uid)
    if not record:
        await safe_edit_text(callback.message, "Пользователь не найден.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="<< Назад", callback_data="menu:admin")]]))
        return

    uid, status, un, fn, ln, src, created = record
    accs = get_user_accounts(target_uid)
    acc_lines = "\n".join([f"• +{html.escape(a[1])} ({a[7]}) {'[Пул]' if a[8] else '[Личный]'}" for a in accs]) if accs else "<i>Нет добавленных аккаунтов</i>"
    full_name = " ".join([p for p in [fn, ln] if p]).strip() or "Без имени"
    uname_disp = f"@{html.escape(un)}" if un else "нет"

    text = (
        f"👤 <b>Карточка пользователя</b>\n\n"
        f"ID: <code>{uid}</code>\n"
        f"Имя: <b>{html.escape(full_name)}</b>\n"
        f"Username: {uname_disp}\n"
        f"Статус: <b>{status.upper()}</b>\n"
        f"Источник доступа: <b>{'Авто (по аккаунту)' if src == 'auto' else 'Вручную'}</b>\n"
        f"Добавлен: {format_datetime(created)}\n\n"
        f"<b>Аккаунты пользователя ({len(accs)}):</b>\n{acc_lines}"
    )
    buttons = []
    if accs:
        buttons.append([InlineKeyboardButton(text="🗑 Сбросить аккаунты пользователя", callback_data=f"adm_reset_accs:{uid}")])
    if status == "approved":
        buttons.append([InlineKeyboardButton(text="⛔️ Заблокировать доступ", callback_data=f"adm_block:{uid}")])
    else:
        buttons.append([InlineKeyboardButton(text="✅ Одобрить доступ", callback_data=f"adm_appr:{uid}")])
    buttons.append([InlineKeyboardButton(text="<< Назад в админку", callback_data="menu:admin")])
    await safe_edit_text(callback.message, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@dp.callback_query(F.data.startswith("adm_reset_accs:"))
async def process_admin_reset_accs(callback: types.CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        return
    target_uid = int(callback.data.split(":")[1])
    cnt = reset_accounts_for_owner(target_uid)
    await callback.answer(f"Удалено аккаунтов: {cnt}", show_alert=True)
    await show_admin_user_card(callback)


@dp.callback_query(F.data.startswith("adm_appr:"))
async def process_admin_approve(callback: types.CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        return
    target_uid = int(callback.data.split(":")[1])
    set_user_access_status(target_uid, "approved", access_source="manual")
    await callback.answer("Доступ одобрен!", show_alert=True)
    try:
        await bot.send_message(target_uid, "✅ Администратор одобрил вам доступ! Нажмите /start")
    except Exception:
        pass
    if get_managed_user_record(target_uid):
        await show_admin_user_card(callback)
    else:
        await show_admin_panel(callback, state)


@dp.callback_query(F.data.startswith("adm_block:"))
async def process_admin_block(callback: types.CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        return
    target_uid = int(callback.data.split(":")[1])
    set_user_access_status(target_uid, "blocked")
    await callback.answer("Пользователь заблокирован", show_alert=True)
    if get_managed_user_record(target_uid):
        await show_admin_user_card(callback)
    else:
        await show_admin_panel(callback, state)


@dp.callback_query(F.data == "admin:pool")
async def show_admin_pool(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.answer()
    rows = get_all_shared_accounts_pool()
    buttons = []
    lines = [f"<b>📱 Общий пул аккаунтов ({len(rows)} шт.):</b>\n"]
    for r in rows[:35]:
        acc_id, owner_id, phone, _, _, fn, ln, un, em, is_sh = r
        owner_rec = get_managed_user_record(owner_id)
        if owner_id == ADMIN_ID:
            owner_lbl = "Админ"
        elif owner_rec:
            owner_lbl = f"@{owner_rec[2]}" if owner_rec[2] else f"ID:{owner_id}"
        else:
            owner_lbl = f"ID:{owner_id}"
        sh_mark = "🟢 Пул" if is_sh else "🔒 Скрыт"
        acc_disp = format_account_display_name(phone, fn, ln, un, em)
        lines.append(f"• {html.escape(acc_disp)} | Влад: {html.escape(owner_lbl)} | {sh_mark}")
        buttons.append([InlineKeyboardButton(text=f"{sh_mark}: +{phone} ({em})", callback_data=f"adm_tgl_sh:{acc_id}")])

    buttons.append([InlineKeyboardButton(text="<< Назад в админку", callback_data="menu:admin")])
    await safe_edit_text(callback.message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@dp.callback_query(F.data.startswith("adm_tgl_sh:"))
async def toggle_shared_account(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    acc_id = int(callback.data.split(":")[1])
    new_v = toggle_account_shared_flag(acc_id)
    await callback.answer(f"В общем пуле: {'Да' if new_v else 'Нет'}", show_alert=True)
    await show_admin_pool(callback)


@dp.callback_query(F.data == "admin:check_pool")
async def admin_check_pool_health(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.answer("Запускаю проверку всех аккаунтов...", show_alert=True)
    status_msg = await callback.message.answer("⏳ <b>Проверка валидности пула аккаунтов...</b>", parse_mode="HTML")
    rows = get_all_shared_accounts_pool()
    ok_cnt = spam_cnt = err_cnt = 0
    report = []
    for r in rows:
        acc_id, _, phone, sess, _, fn, ln, un, _, _ = r
        c = await _connect_telethon_with_fallback(sess)
        if not c:
            update_account_status_in_db(acc_id, "[ERR]")
            err_cnt += 1
            report.append(f"❌ +{phone} — ошибка коннекта")
            continue
        try:
            if not await asyncio.wait_for(c.is_user_authorized(), timeout=10.0):
                update_account_status_in_db(acc_id, "[ERR]")
                err_cnt += 1
                report.append(f"❌ +{phone} — сессия слетела")
                continue
            status_tag = "[OK]"
            spam_info = "чист"
            try:
                await c.send_message("SpamBot", "/start")
                await asyncio.sleep(1.5)
                msgs = await c.get_messages("SpamBot", limit=1)
                if msgs and msgs[0].text:
                    low_txt = msgs[0].text.lower()
                    if "no limits" in low_txt or "свободен от каких-либо ограничений" in low_txt:
                        status_tag = "[OK]"
                        spam_info = "чист"
                    else:
                        status_tag = "[WARN]"
                        spam_info = "ограничения / спамблок"
            except Exception:
                pass
            update_account_status_in_db(acc_id, status_tag)
            if status_tag == "[OK]":
                ok_cnt += 1
                report.append(f"✅ +{phone} — {spam_info}")
            else:
                spam_cnt += 1
                report.append(f"⚠️ +{phone} — {spam_info}")
        except Exception as e:
            update_account_status_in_db(acc_id, "[ERR]")
            err_cnt += 1
            report.append(f"❌ +{phone} — {type(e).__name__}")
        finally:
            try:
                await c.disconnect()
            except Exception:
                pass

    text = (
        f"<b>🛡 Проверка пула завершена:</b>\n"
        f"✅ Живые: <b>{ok_cnt}</b> | ⚠️ Спамблок: <b>{spam_cnt}</b> | ❌ Мёртвые: <b>{err_cnt}</b>\n\n"
        + "\n".join(report[:40])
    )
    await safe_edit_text(status_msg, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]))


@dp.callback_query(F.data == "admin:vk_settings")
async def show_admin_vk_settings(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.answer()
    mode = get_bot_setting("vk_mode", "auto")
    has_token = "Да" if VK_TOKEN else "Нет"
    has_cookies = "Да" if get_vk_cookies_raw() else "Нет"
    text = (
        "<b>🔵 Настройки парсинга VK</b>\n\n"
        f"VK_TOKEN в переменных: <b>{has_token}</b>\n"
        f"VK_COOKIES / vk_cookies.txt: <b>{has_cookies}</b>\n"
        f"Текущий режим: <b>{mode.upper()}</b>\n\n"
        "Выберите приоритет работы:"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{'✅ ' if mode == 'auto' else ''}Авто (Токен -> Куки)", callback_data="admin:set_vk:auto")],
        [InlineKeyboardButton(text=f"{'✅ ' if mode == 'token' else ''}Только Токен", callback_data="admin:set_vk:token")],
        [InlineKeyboardButton(text=f"{'✅ ' if mode == 'cookies' else ''}Только Куки", callback_data="admin:set_vk:cookies")],
        [InlineKeyboardButton(text="<< Назад в админку", callback_data="menu:admin")],
    ])
    await safe_edit_text(callback.message, text, reply_markup=kb)


@dp.callback_query(F.data.startswith("admin:set_vk:"))
async def set_admin_vk_mode(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    new_mode = callback.data.split(":")[2]
    set_bot_setting("vk_mode", new_mode)
    await show_admin_vk_settings(callback)


@dp.callback_query(F.data == "admin:backup_db")
async def admin_backup_db_callback(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    if os.path.exists(DB_PATH):
        await callback.answer("Отправляю бэкап...")
        await callback.message.answer_document(
            types.FSInputFile(DB_PATH, filename=f"backup_{datetime.now().strftime('%Y%m%d_%H%M')}.db"),
            caption="💾 Резервная копия базы данных (сессии и пользователи).",
        )
    else:
        await callback.answer("Файл базы данных не найден", show_alert=True)

# =========================================================
# РАССЫЛКА (SPINTAX, МЕДИА, ИСТОРИЯ, РОТАЦИЯ)
# =========================================================

@dp.callback_query(F.data == "menu:mailing")
async def start_mailing_menu(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return
    accs = get_shared_pool_accounts(preferred_owner_id=callback.from_user.id)
    buttons = []
    if accs or SYSTEM_SESSION_ENV:
        buttons.append([InlineKeyboardButton(text="🔄 Авто-ротация по всем аккаунтам", callback_data="mail_acc:auto")])
        for r in accs[:15]:
            acc_id, phone, _, _, fn, ln, un, em, _, _, _ = r
            lbl = format_account_display_name(phone, fn, ln, un, em)
            buttons.append([InlineKeyboardButton(text=lbl[:55], callback_data=f"mail_acc:{acc_id}")])
    buttons.append([InlineKeyboardButton(text="📜 История рассылок", callback_data="mail:history")])
    buttons.append([InlineKeyboardButton(text="<< Главное меню", callback_data="menu:main")])

    text = "<b>✉️ Модуль рассылки в ЛС</b>\n\nВыберите аккаунт для запуска или посмотрите историю:"
    if not accs and not SYSTEM_SESSION_ENV:
        text = "<b>✉️ Модуль рассылки</b>\n\n<i>Нет доступных аккаунтов. Сначала добавьте аккаунт.</i>"
    await safe_edit_text(callback.message, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@dp.callback_query(F.data == "mail:history")
async def show_mailing_history(callback: types.CallbackQuery):
    await callback.answer()
    rows = get_user_mailings(callback.from_user.id, limit=15)
    buttons = []
    lines = ["<b>📜 История ваших рассылок:</b>\n"]
    if not rows:
        lines.append("<i>Рассылок ещё не было.</i>")
    else:
        for r in rows:
            m_id, phone, st, total, succ, fail, prev, started, _ = r
            lines.append(f"• #{m_id} [{st}] {succ}/{total} (ош: {fail}) — {html.escape(prev or '')[:30]}")
            buttons.append([InlineKeyboardButton(text=f"#{m_id} ({succ}/{total}) • {st}", callback_data=f"mail_item:{m_id}")])
        buttons.append([InlineKeyboardButton(text="🗑 Очистить историю", callback_data="mail:clear_hist")])
    buttons.append([InlineKeyboardButton(text="<< Назад", callback_data="menu:mailing")])
    await safe_edit_text(callback.message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@dp.callback_query(F.data == "mail:clear_hist")
async def clear_mailing_hist_cb(callback: types.CallbackQuery):
    clear_user_mailings(callback.from_user.id)
    await callback.answer("История очищена", show_alert=True)
    await show_mailing_history(callback)


@dp.callback_query(F.data.startswith("mail_item:"))
async def show_mailing_item(callback: types.CallbackQuery):
    await callback.answer()
    m_id = int(callback.data.split(":")[1])
    row = get_mailing_by_id(m_id, callback.from_user.id)
    if not row:
        await callback.message.edit_text("Запись не найдена.")
        return
    _, phone, st, total, succ, fail, _, started, ended, _, cur_idx, _, mail_text, _ = row
    text = (
        f"<b>Рассылка #{m_id}</b>\n\n"
        f"Аккаунт: <b>{html.escape(phone)}</b>\n"
        f"Статус: <b>{st}</b>\n"
        f"Прогресс: <b>{cur_idx}/{total}</b> (успешно: {succ}, ошибок: {fail})\n"
        f"Старт: {format_datetime(started)}\n"
        f"Конец: {format_datetime(ended)}\n\n"
        f"<b>Текст:</b>\n<code>{html.escape((mail_text or '')[:300])}</code>"
    )
    buttons = []
    if st in ("stopped", "paused", "error") and cur_idx < total:
        buttons.append([InlineKeyboardButton(text="▶️ Продолжить рассылку", callback_data=f"mail_resume:{m_id}")])
    buttons.append([InlineKeyboardButton(text="🗑 Удалить запись", callback_data=f"mail_del:{m_id}")])
    buttons.append([InlineKeyboardButton(text="<< Назад", callback_data="mail:history")])
    await safe_edit_text(callback.message, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@dp.callback_query(F.data.startswith("mail_del:"))
async def del_mailing_item_cb(callback: types.CallbackQuery):
    m_id = int(callback.data.split(":")[1])
    delete_mailing_record(m_id, callback.from_user.id)
    await callback.answer("Удалено")
    await show_mailing_history(callback)


@dp.callback_query(F.data.startswith("mail_resume:"))
async def resume_mailing_cb(callback: types.CallbackQuery):
    m_id = int(callback.data.split(":")[1])
    row = get_mailing_by_id(m_id, callback.from_user.id)
    if not row:
        await callback.answer("Не найдено", show_alert=True)
        return
    await callback.answer("Возобновляю рассылку...")
    _, _, _, _, succ, fail, _, _, _, targets_json, cur_idx, media_json, mail_text, auto_rot = row
    targets = json.loads(targets_json or "[]")
    media_files = json.loads(media_json or "[]")
    asyncio.create_task(
        run_background_mailing(
            callback.from_user,
            mailing_id=m_id,
            targets=targets,
            mail_text=mail_text or "",
            media_files=media_files,
            selected_acc_id="auto" if auto_rot else None,
            start_index=cur_idx,
            init_success=succ,
            init_failed=fail,
        )
    )
    await callback.message.edit_text(f"▶️ Рассылка #{m_id} возобновлена с позиции {cur_idx}!")


@dp.callback_query(F.data.startswith("mail_acc:"))
async def select_mailing_account(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    acc_choice = callback.data.split(":", 1)[1]
    await state.update_data(mail_acc_choice=acc_choice)
    await state.set_state(MailingSG.waiting_for_targets)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Отмена", callback_data="menu:mailing")]])
    await safe_edit_text(
        callback.message,
        "<b>Шаг 1/3: База получателей</b>\n\nОтправьте список <code>@username</code> столбиком или <code>.txt</code> файл:",
        reply_markup=kb,
    )


@dp.message(MailingSG.waiting_for_targets, F.text | F.document)
async def process_mailing_targets(message: types.Message, state: FSMContext):
    raw_lines = []
    if message.document:
        if not (message.document.file_name and message.document.file_name.lower().endswith(('.txt', '.csv'))):
            await message.answer("Отправьте .txt файл")
            return
        fp = os.path.join(TEMP_PHOTOS_DIR, f"mail_targets_{message.from_user.id}.txt")
        if not await download_tg_file(message.document, destination=fp):
            await message.answer("Не удалось скачать файл.")
            return
        try:
            with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                raw_lines = f.readlines()
        finally:
            if os.path.exists(fp):
                os.remove(fp)
    elif message.text:
        raw_lines = message.text.splitlines()

    targets = []
    for ln in raw_lines:
        u = ln.strip().replace("https://t.me/", "").replace("http://t.me/", "").replace("t.me/", "").split("/")[0].split("?")[0].lstrip("@")
        if u and not u.lower().endswith("bot"):
            targets.append(f"@{u}")
    targets = list(dict.fromkeys(targets))
    if not targets:
        await message.answer("Список получателей пуст. Отправьте юзернеймы снова:")
        return

    await state.update_data(mail_targets=targets)
    await state.set_state(MailingSG.waiting_for_text)
    await message.answer(
        f"✅ Загружено получателей: <b>{len(targets)}</b>\n\n"
        "<b>Шаг 2/3:</b> Отправьте текст рассылки (поддерживается спинтакс <code>{Привет|Здравствуйте}</code>):",
        parse_mode="HTML",
    )


@dp.message(MailingSG.waiting_for_text, F.text)
async def process_mailing_text(message: types.Message, state: FSMContext):
    await state.update_data(mail_text=message.text)
    await state.set_state(MailingSG.waiting_for_media)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➡️ Без медиа (только текст)", callback_data="mail_skip_media")],
        [InlineKeyboardButton(text="Отмена", callback_data="menu:mailing")],
    ])
    await message.answer(
        "<b>Шаг 3/3:</b> Отправьте фото/видео/документ для прикрепления к рассылке или нажмите «Без медиа»:",
        reply_markup=kb,
        parse_mode="HTML",
    )


@dp.callback_query(MailingSG.waiting_for_media, F.data == "mail_skip_media")
async def skip_mailing_media(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.update_data(mail_media=[])
    await _show_mailing_confirm(callback.message, state)


@dp.message(MailingSG.waiting_for_media, F.photo | F.video | F.document)
async def process_mailing_media(message: types.Message, state: FSMContext):
    ts = int(datetime.now().timestamp())
    if message.photo:
        dest = os.path.join(TEMP_PHOTOS_DIR, f"mail_media_{message.from_user.id}_{ts}.jpg")
        ok = await download_tg_file(message.photo[-1], destination=dest)
    elif message.video:
        dest = os.path.join(TEMP_PHOTOS_DIR, f"mail_media_{message.from_user.id}_{ts}.mp4")
        ok = await download_tg_file(message.video, destination=dest)
    else:
        ext = os.path.splitext(message.document.file_name or "file.bin")[1]
        dest = os.path.join(TEMP_PHOTOS_DIR, f"mail_media_{message.from_user.id}_{ts}{ext}")
        ok = await download_tg_file(message.document, destination=dest)

    if not ok:
        await message.answer("Не удалось загрузить медиа из Telegram.")
        return
    await state.update_data(mail_media=[dest])
    await _show_mailing_confirm(message, state)


async def _show_mailing_confirm(target_msg: types.Message, state: FSMContext):
    data = await state.get_data()
    targets = data.get("mail_targets", [])
    mail_text = data.get("mail_text", "")
    media = data.get("mail_media", [])
    acc_choice = data.get("mail_acc_choice", "auto")
    await state.set_state(MailingSG.confirm)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚀 Запустить рассылку", callback_data="mail_launch_now")],
        [InlineKeyboardButton(text="Отмена", callback_data="menu:mailing")],
    ])
    await target_msg.answer(
        f"<b>Подтверждение рассылки:</b>\n\n"
        f"Аккаунт: <b>{'Авто-ротация' if acc_choice == 'auto' else f'ID {acc_choice}'}</b>\n"
        f"Получателей: <b>{len(targets)}</b>\n"
        f"Медиа: <b>{'Да' if media else 'Нет'}</b>\n\n"
        f"<b>Превью текста:</b>\n<code>{html.escape(mail_text[:250])}</code>",
        reply_markup=kb,
        parse_mode="HTML",
    )


@dp.callback_query(MailingSG.confirm, F.data == "mail_launch_now")
async def launch_mailing_now(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    await state.clear()
    targets = data.get("mail_targets", [])
    mail_text = data.get("mail_text", "")
    media = data.get("mail_media", [])
    acc_choice = data.get("mail_acc_choice", "auto")
    auto_rot = 1 if acc_choice == "auto" else 0
    m_id = create_mailing_record(
        callback.from_user.id,
        "Авто-ротация" if auto_rot else f"Acc#{acc_choice}",
        targets,
        mail_text,
        media,
        auto_rotate=auto_rot,
    )
    asyncio.create_task(
        run_background_mailing(
            callback.from_user,
            mailing_id=m_id,
            targets=targets,
            mail_text=mail_text,
            media_files=media,
            selected_acc_id=acc_choice,
        )
    )
    await callback.message.edit_text(f"🚀 <b>Рассылка #{m_id} запущена в фоне!</b>", parse_mode="HTML")


@dp.callback_query(F.data.startswith("stop_mail:"))
async def stop_mailing_cb(callback: types.CallbackQuery):
    m_id = int(callback.data.split(":")[1])
    active_mailing_tasks[m_id] = False
    await callback.answer("Останавливаю рассылку...", show_alert=True)


async def run_background_mailing(
    actor: types.User,
    mailing_id: int,
    targets: List[str],
    mail_text: str,
    media_files: List[str],
    selected_acc_id: Optional[str] = "auto",
    start_index: int = 0,
    init_success: int = 0,
    init_failed: int = 0,
):
    user_id = actor.id
    active_mailing_tasks[mailing_id] = True
    stop_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⏹ Остановить рассылку", callback_data=f"stop_mail:{mailing_id}")]])
    status_msg = await bot.send_message(user_id, f"<b>Рассылка #{mailing_id}: подготовка...</b>", reply_markup=stop_kb, parse_mode="HTML")

    pool_rows = get_shared_pool_accounts(preferred_owner_id=user_id)
    if selected_acc_id and selected_acc_id != "auto":
        acc_row = get_account_by_id(int(selected_acc_id))
        accounts = [(acc_row[0], acc_row[2], acc_row[3], acc_row[5], acc_row[6], acc_row[7])] if acc_row else []
    else:
        accounts = [(r[0], r[1], r[2], r[4], r[5], r[6]) for r in pool_rows]
        if not accounts and SYSTEM_SESSION_ENV:
            accounts = [(0, "Системный", SYSTEM_SESSION_ENV, "System", "", "")]

    if not accounts:
        finish_mailing_record(mailing_id, init_success, init_failed, "error")
        await status_msg.edit_text("<b>Ошибка: нет доступных аккаунтов для рассылки.</b>", parse_mode="HTML")
        return

    acc_idx = 0
    client = None
    cur_acc_id = 0
    cur_phone = ""

    async def _connect_idx(idx_val: int):
        a_id, ph, sess, _, _, _ = accounts[idx_val]
        c = await _connect_telethon_with_fallback(sess)
        if c:
            try:
                if await c.is_user_authorized():
                    update_account_last_mailed(a_id)
                    return c, a_id, ph
                update_account_status_in_db(a_id, "[ERR]")
                await c.disconnect()
            except Exception:
                try:
                    await c.disconnect()
                except Exception:
                    pass
        return None, a_id, ph

    for try_i in range(len(accounts)):
        client, cur_acc_id, cur_phone = await _connect_idx(try_i)
        if client:
            acc_idx = try_i
            break

    if not client:
        finish_mailing_record(mailing_id, init_success, init_failed, "error")
        await status_msg.edit_text("<b>Ошибка подключения к аккаунтам.</b>", parse_mode="HTML")
        return

    await notify_admin(actor, f"Запуск рассылки #{mailing_id}", target=f"База: {len(targets)} чел.", account_label=cur_phone, acc_id=cur_acc_id)

    success = init_success
    failed = init_failed
    sent_on_acc = 0
    MAX_PER_ACC = 15

    try:
        for i in range(start_index, len(targets)):
            if not active_mailing_tasks.get(mailing_id, False):
                finish_mailing_record(mailing_id, success, failed, "stopped")
                await status_msg.edit_text(f"⏹ <b>Рассылка #{mailing_id} остановлена.</b>\nОтправлено: {success} | Ошибок: {failed}", parse_mode="HTML")
                return

            if sent_on_acc >= MAX_PER_ACC and len(accounts) > 1:
                try:
                    await client.disconnect()
                except Exception:
                    pass
                acc_idx = (acc_idx + 1) % len(accounts)
                client, cur_acc_id, cur_phone = await _connect_idx(acc_idx)
                sent_on_acc = 0
                if not client:
                    break

            target = targets[i].lstrip("@")
            msg_to_send = apply_spintax(mail_text)
            valid_media = [m for m in media_files if m and os.path.exists(m)]
            try:
                ent = await client.get_entity(target)
                if valid_media:
                    await client.send_file(ent, valid_media[0], caption=msg_to_send)
                else:
                    await client.send_message(ent, msg_to_send)
                success += 1
                sent_on_acc += 1
            except (PeerFloodError, FloodWaitError) as fw:
                update_account_status_in_db(cur_acc_id, "[WARN]")
                failed += 1
                if len(accounts) > 1:
                    sent_on_acc = MAX_PER_ACC
                else:
                    wait_s = getattr(fw, "seconds", 30)
                    if wait_s <= 40:
                        await asyncio.sleep(wait_s + 2)
                    else:
                        break
            except Exception:
                failed += 1

            update_mailing_progress(mailing_id, success, failed, i + 1, "running", cur_phone)
            if (i + 1) % 3 == 0 or i == len(targets) - 1:
                try:
                    await status_msg.edit_text(
                        f"<b>✉️ Рассылка #{mailing_id} ({i + 1}/{len(targets)})...</b>\n\n"
                        f"Аккаунт: <code>{html.escape(cur_phone)}</code>\n"
                        f"✅ Успешно: <b>{success}</b>\n"
                        f"❌ Ошибок: <b>{failed}</b>",
                        reply_markup=stop_kb,
                        parse_mode="HTML",
                    )
                except Exception:
                    pass
            await asyncio.sleep(random.uniform(15.0, 30.0))

        finish_mailing_record(mailing_id, success, failed, "finished")
        await status_msg.edit_text(
            f"✅ <b>Рассылка #{mailing_id} завершена!</b>\n\n"
            f"Успешно: <b>{success}</b>\nОшибок: <b>{failed}</b>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
            parse_mode="HTML",
        )
    finally:
        active_mailing_tasks.pop(mailing_id, None)
        if client:
            try:
                await client.disconnect()
            except Exception:
                pass

# =========================================================
# ПАРСИНГ VK (TOKEN + NETSCAPE COOKIES + АВТОПЕРЕКЛЮЧЕНИЕ)
# =========================================================

def parse_netscape_cookies(raw_text: str) -> dict:
    cookies = {}
    for line in raw_text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) >= 7:
            cookies[parts[5]] = parts[6]
        elif len(parts) >= 2 and "=" not in parts[0]:
            cookies[parts[-2]] = parts[-1]
    return cookies


async def _get_vk_web_token_from_cookies(session: aiohttp.ClientSession) -> Optional[str]:
    try:
        async with session.get(
            "https://login.vk.com/?act=web_token&app_id=6287487",
            headers={"Origin": "https://vk.com", "Referer": "https://vk.com/"},
            timeout=15,
        ) as resp:
            if resp.status == 200:
                txt = await resp.text()
                try:
                    js = json.loads(txt)
                    tok = (js.get("data") or {}).get("access_token")
                    if tok:
                        return tok
                except Exception:
                    m = re.search(r'"access_token"\s*:\s*"([^"]+)"', txt)
                    if m:
                        return m.group(1)
    except Exception as e:
        print(f"[VK cookie token] {e}")
    return None


async def _vk_api_request(session: aiohttp.ClientSession, method: str, params: dict, token: str) -> dict:
    p = {**params, "access_token": token, "v": "5.199"}
    async with session.get(f"https://api.vk.com/method/{method}", params=p, timeout=20) as resp:
        return await resp.json()


async def _vk_scrape_friends_html(session: aiohttp.ClientSession, target_id: str) -> List[dict]:
    users = []
    try:
        url = f"https://vk.com/friends?id={target_id}" if target_id.isdigit() else f"https://vk.com/{target_id}"
        async with session.get(url, timeout=20) as resp:
            html_txt = await resp.text()
            for m in re.finditer(r'href="/(id\d+|[a-zA-Z0-9_.]+)"[^>]*>([^<]{2,60})</a>', html_txt):
                slug, name = m.group(1), m.group(2).strip()
                if slug not in ("friends", "groups", "feed", "im", "al_profile.php") and not slug.startswith("wall"):
                    users.append({"id": slug, "name": name})
    except Exception as e:
        print(f"[VK HTML scrape] {e}")
    return users


@dp.callback_query(F.data == "menu:vk_parse")
async def start_vk_parse_menu(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return
    await state.set_state(VKParseSG.waiting_for_target)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Отмена", callback_data="menu:main")]])
    await safe_edit_text(
        callback.message,
        "<b>🔵 Парсинг пользователей VK</b>\n\n"
        "Отправьте ссылку на профиль или группу VK (например: <code>https://vk.com/durov</code> или <code>https://vk.com/club1</code>):",
        reply_markup=kb,
    )


@dp.message(VKParseSG.waiting_for_target, F.text)
async def process_vk_parse_target(message: types.Message, state: FSMContext):
    if not await check_access(message):
        await state.clear()
        return
    raw_url = message.text.strip()
    slug = raw_url.replace("https://vk.com/", "").replace("http://vk.com/", "").replace("vk.com/", "").replace("vk.ru/", "").split("?")[0].strip("/")
    await state.clear()
    status_msg = await message.answer(f"⏳ Подключение к VK и анализ <code>{html.escape(slug)}</code>...", parse_mode="HTML")

    mode = get_bot_setting("vk_mode", "auto")
    proxy_url = get_vk_proxy_url()
    connector = ProxyConnector.from_url(proxy_url) if proxy_url else aiohttp.TCPConnector(ssl=False)

    raw_cookies = get_vk_cookies_raw()
    cookies_dict = parse_netscape_cookies(raw_cookies) if raw_cookies else {}
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept-Language": "ru-RU,ru;q=0.9",
    }

    users_out = []
    source_used = ""
    try:
        async with aiohttp.ClientSession(connector=connector, headers=headers, cookies=cookies_dict) as session:
            active_token = None
            if mode in ("auto", "token") and VK_TOKEN:
                test_res = await _vk_api_request(session, "utils.resolveScreenName", {"screen_name": slug}, VK_TOKEN)
                err = test_res.get("error")
                if err and err.get("error_code") in VK_TOKEN_DEAD_CODES:
                    print(f"[VK] VK_TOKEN dead ({err.get('error_code')}), fallback to cookies...")
                elif "response" in test_res:
                    active_token = VK_TOKEN
                    source_used = "VK_TOKEN"

            if not active_token and mode in ("auto", "cookies") and cookies_dict:
                web_tok = await _get_vk_web_token_from_cookies(session)
                if web_tok:
                    active_token = web_tok
                    source_used = "VK_COOKIES (Web Token)"

            if active_token:
                res_obj = await _vk_api_request(session, "utils.resolveScreenName", {"screen_name": slug}, active_token)
                obj = res_obj.get("response") or {}
                obj_type = obj.get("type")
                obj_id = obj.get("object_id")
                if not obj_id and slug.startswith("id") and slug[2:].isdigit():
                    obj_type, obj_id = "user", int(slug[2:])
                elif not obj_id and slug.startswith(("club", "public")) and re.sub(r'\D', '', slug):
                    obj_type, obj_id = "group", int(re.sub(r'\D', '', slug))

                if obj_type == "user" and obj_id:
                    fr_res = await _vk_api_request(session, "friends.get", {"user_id": obj_id, "fields": "domain,city,contacts", "count": 5000}, active_token)
                    items = (fr_res.get("response") or {}).get("items", [])
                    for it in items:
                        uid = it.get("id")
                        name = f"{it.get('first_name', '')} {it.get('last_name', '')}".strip()
                        dom = it.get("domain") or f"id{uid}"
                        phone = it.get("mobile_phone") or it.get("home_phone") or ""
                        users_out.append(f"https://vk.com/{dom} | {name}" + (f" | {phone}" if phone else ""))
                elif obj_type in ("group", "page") and obj_id:
                    for off in range(0, 5000, 1000):
                        mem_res = await _vk_api_request(session, "groups.getMembers", {"group_id": obj_id, "fields": "domain,city,contacts", "count": 1000, "offset": off}, active_token)
                        items = (mem_res.get("response") or {}).get("items", [])
                        if not items:
                            break
                        for it in items:
                            uid = it.get("id")
                            name = f"{it.get('first_name', '')} {it.get('last_name', '')}".strip()
                            dom = it.get("domain") or f"id{uid}"
                            users_out.append(f"https://vk.com/{dom} | {name}")
                        await asyncio.sleep(0.35)
            elif cookies_dict and mode in ("auto", "cookies"):
                source_used = "VK_COOKIES (HTML)"
                scraped = await _vk_scrape_friends_html(session, slug)
                for it in scraped:
                    users_out.append(f"https://vk.com/{it['id']} | {it['name']}")

        if not users_out:
            await status_msg.edit_text(
                f"Не удалось получить пользователей VK по <code>{html.escape(slug)}</code>.\n"
                "Проверьте <code>VK_TOKEN</code> / <code>VK_COOKIES</code> и приватность страницы.",
                parse_mode="HTML",
            )
            return

        users_out = list(dict.fromkeys(users_out))
        await notify_admin(message.from_user, "Парсинг VK", target=slug, details=f"Режим: {source_used} | Собрано: {len(users_out)}")
        doc = BufferedInputFile("\n".join(users_out).encode("utf-8"), filename=f"vk_{slug}.txt")
        await message.answer_document(doc, caption=f"✅ <b>VK парсинг ({source_used}):</b> собрано <b>{len(users_out)}</b> чел.", parse_mode="HTML")
        try:
            await status_msg.delete()
        except Exception:
            pass
    except Exception as e:
        await status_msg.edit_text(f"Ошибка VK парсинга: <code>{html.escape(str(e))}</code>", parse_mode="HTML")

# =========================================================
# ИНВАЙТИНГ
# =========================================================

@dp.callback_query(F.data == "menu:inviting")
async def start_inviting_flow(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return
    pool_accounts = get_shared_pool_accounts(preferred_owner_id=callback.from_user.id)
    has_system_acc = bool(SYSTEM_SESSION_ENV)
    if not pool_accounts and not has_system_acc:
        await callback.message.answer(
            "<b>Для инвайтинга нужен хотя бы 1 аккаунт в пуле.</b>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
            parse_mode="HTML",
        )
        return
    await state.set_state(InvitingSG.waiting_for_target_chat)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>Модуль Инвайтинга в Канал/Группу</b>\n\n"
        "Отправьте ссылку или юзернейм целевой группы/Канала:",
        reply_markup=kb,
        parse_mode="HTML",
    )


@dp.message(InvitingSG.waiting_for_target_chat, F.text)
async def process_inviting_target_chat(message: types.Message, state: FSMContext):
    target_chat = message.text.strip()
    await state.update_data(target_chat=target_chat)
    await state.set_state(InvitingSG.waiting_for_users_list)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await message.answer(
        "<b>Отправьте список юзеров для инвайтинга:</b>\n\nЮзернеймы столбиком или .txt файл.",
        reply_markup=kb,
        parse_mode="HTML",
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
                try:
                    os.remove(file_path)
                except Exception:
                    pass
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
        [InlineKeyboardButton(text="Отмена", callback_data="menu:close")],
    ])
    await message.answer(
        f"<b>Подтверждение:</b>\n\nЦелевой чат: <code>{html.escape(target_chat)}</code>\nУчастников: <b>{len(cleaned_users)}</b>",
        reply_markup=kb,
        parse_mode="HTML",
    )


@dp.callback_query(InvitingSG.confirm, F.data == "start_inviting_now")
async def process_start_inviting(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    target_chat = data.get("target_chat")
    cleaned_users = data.get("cleaned_users", [])
    asyncio.create_task(run_background_inviting(callback.from_user, target_chat, cleaned_users))
    await state.clear()
    await callback.message.edit_text(
        "<b>Инвайтинг запущен в фоновом режиме!</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        parse_mode="HTML",
    )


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
                try:
                    await c.disconnect()
                except Exception:
                    pass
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
        acc_id=acc_id,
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
            except Exception:
                pass
            if not target_entity:
                target_entity = await client.get_entity(clean_target)
            try:
                await client(JoinChannelRequest(channel=target_entity))
            except Exception:
                pass
    except Exception as e:
        await status_msg.edit_text(f"<b>Ошибка:</b>\n<code>{html.escape(str(e))}</code>", parse_mode="HTML")
        if client:
            await client.disconnect()
        return

    invites_per_account = 0
    MAX_INVITES_PER_ACC = 8
    for u_idx, raw_user_str in enumerate(users_list):
        if invites_per_account >= MAX_INVITES_PER_ACC:
            try:
                await client.disconnect()
            except Exception:
                pass
            account_idx = (account_idx + 1) % len(accounts)
            current_acc = accounts[account_idx]
            client, phone, acc_id = await get_working_client(current_acc)
            invites_per_account = 0
            if not client:
                break
            try:
                await client(JoinChannelRequest(channel=target_entity))
            except Exception:
                pass
        clean_user = raw_user_str.strip().replace("https://t.me/", "").replace("http://t.me/", "").replace("t.me/", "").lstrip("@").split("/")[0].split("?")[0]
        if not clean_user:
            continue
        u_entity = None
        try:
            res_u = await client(ResolveUsernameRequest(clean_user))
            if getattr(res_u, 'users', None) and len(res_u.users) > 0:
                u_entity = res_u.users[0]
        except Exception:
            pass
        if not u_entity:
            try:
                u_entity = await client.get_entity(clean_user)
            except Exception:
                pass
        if not u_entity and len(accounts) > 1:
            for alt_acc in accounts:
                if alt_acc[0] == acc_id:
                    continue
                alt_client, _, _ = await get_working_client(alt_acc)
                if alt_client:
                    try:
                        res_alt = await alt_client(ResolveUsernameRequest(clean_user))
                        if getattr(res_alt, 'users', None) and len(res_alt.users) > 0:
                            u_entity = res_alt.users[0]
                    except Exception:
                        pass
                    finally:
                        try:
                            await alt_client.disconnect()
                        except Exception:
                            pass
                if u_entity:
                    break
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
                    parse_mode="HTML",
                )
            except Exception:
                pass
        await asyncio.sleep(random.uniform(12.0, 22.0))
    if client:
        try:
            await client.disconnect()
        except Exception:
            pass
    await status_msg.edit_text(
        f"<b>Инвайтинг завершен!</b>\n\n"
        f"Успешно: <b>{success_count}</b>\n"
        f"Скрыты/Не найдены: <b>{not_found_count}</b>\n"
        f"Privacy: <b>{privacy_restricted_count}</b>\n"
        f"Уже в чате: <b>{already_participant_count}</b>\n"
        f"Ошибки: <b>{failed_count}</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        parse_mode="HTML",
    )


# =========================================================
# ПОИСК ПО НОМЕРАМ
# =========================================================

@dp.callback_query(F.data == "menu:phones")
async def phone_search_cmd(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return
    await state.set_state(PhoneSearchSG.waiting_for_phones)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer("Отправьте номера телефонов в столбик или .txt файл.", reply_markup=kb, parse_mode="HTML")


async def execute_phone_search_process(actor: Union[types.User, int], raw_content: str, status_msg: types.Message):
    user_id = actor if isinstance(actor, int) else actor.id
    lines = raw_content.splitlines()
    unique_clean_phones = []
    for line in lines:
        line_clean = line.strip()
        if not line_clean:
            continue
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
        await status_msg.edit_text(
            "<b>Нет доступных аккаунтов.</b>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
            parse_mode="HTML",
        )
        return

    found_usernames = {}
    used_accounts_labels = []
    last_acc_id = None
    unresolved_phones = unique_clean_phones.copy()
    for acc_id, acc_label, session_str in pool_entries:
        if not unresolved_phones:
            break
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
        try:
            await client(ResetSavedRequest())
        except Exception:
            pass
        try:
            saved = await client(GetContactsRequest(hash=0))
            if hasattr(saved, 'users') and saved.users:
                await client(DeleteContactsRequest(id=[u.id for u in saved.users]))
        except Exception:
            pass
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
                    if not u:
                        continue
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
                    except Exception:
                        pass
                if users_list:
                    try:
                        await client(DeleteContactsRequest(id=[u.id for u in users_list]))
                    except Exception:
                        pass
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
        try:
            await client.disconnect()
        except Exception:
            pass

    await notify_admin(
        actor,
        "Поиск по номерам",
        target=f"Номеров: {len(unique_clean_phones)}",
        account_label=", ".join(used_accounts_labels[:3]) if used_accounts_labels else "Нет",
        details=f"Найдено профилей: {len(found_usernames)} из {len(unique_clean_phones)}",
        acc_id=last_acc_id,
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
    try:
        await status_msg.delete()
    except Exception:
        pass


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
            if os.path.exists(file_path):
                os.remove(file_path)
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
    if not await check_access(callback):
        return
    await state.set_state(CommentsCollectSG.waiting_for_link)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>Сбор комментаторов / каналов и подарков:</b>\n\n"
        "Отправьте ссылку на канал, чат, конкретный пост (<code>t.me/канал/123</code>) или профиль (<code>@username</code>):",
        reply_markup=kb,
        parse_mode="HTML",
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
            parse_mode="HTML",
        )
        return

    await state.clear()
    req_key = f"cm_{message.from_user.id}_{int(datetime.now().timestamp())}"
    comments_pending_requests[req_key] = parsed
    range_mode = "post" if parsed["post_id"] else "all"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Быстрый сбор (только юзеры)", callback_data=f"comments_mode:{req_key}:fast:{range_mode}")],
        [InlineKeyboardButton(text="Сбор + каналы, Био и Живые", callback_data=f"comments_mode:{req_key}:channels:{range_mode}")],
        [InlineKeyboardButton(text="Отмена", callback_data="menu:close")],
    ])
    await message.answer(
        f"<b>Цель:</b> <code>{html.escape(text)}</code>\n\n"
        "Выберите режим сбора:\n"
        "• <b>Быстрый сбор</b> — только юзеры (живые и неактивные, без ботов и удалённых).\n"
        "• <b>Сбор + каналы, Био и Живые</b> — проверяет живых на канал в профиле, ссылки в Био и открытость комментариев.",
        reply_markup=kb,
        parse_mode="HTML",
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
    ch_cache: Dict[str, dict],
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
    task_key: str,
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
            parse_mode="HTML",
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
                    parse_mode="HTML",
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
    mode: str = "fast",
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
    range_mode: str = "all",
):
    text = parsed["raw"]
    clean_username = parsed["username"]
    post_id = parsed.get("post_id")

    parser_client, should_disconnect, acc_info = await get_parser_client_with_info(actor.id)
    if not parser_client:
        await status_msg.edit_text(
            "<b>Ошибка подключения: нет доступных аккаунтов в общем пуле.</b>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
            parse_mode="HTML",
        )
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
                            try:
                                await parser_client.disconnect()
                            except Exception:
                                pass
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
                parse_mode="HTML",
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
                        if not gifts:
                            break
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
                        if not offset:
                            break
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
                acc_id=acc_id,
            )
            content = _format_comments_report(
                f"Подарки профиля: {text}", alive_users, inactive_users,
                open_rows=open_rows, closed_rows=closed_rows, bio_contacts=bio_contacts,
                checked_count=checked_cnt, mode=mode,
            )
            doc = BufferedInputFile(content.encode("utf-8"), filename=f"gifts_{channel.id}.txt")
            caption = f"<b>Дарители подарков ({total_all} | живых: {len(alive_users)}):</b>"
            if mode == "channels":
                caption += f"\nКомменты открыты: <b>{len(open_rows)}</b> | закрыты: <b>{len(closed_rows)}</b>"
            await message_target.answer_document(doc, caption=caption, parse_mode="HTML")
            try:
                await status_msg.delete()
            except Exception:
                pass
            return

        await status_msg.edit_text("Вступаю и собираю аудиторию...")
        try:
            await parser_client(JoinChannelRequest(channel=channel))
        except Exception:
            pass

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
                        try:
                            discussion_chat = await parser_client.get_entity(linked_chat_id)
                        except Exception:
                            pass
                if discussion_chat:
                    try:
                        await parser_client(JoinChannelRequest(channel=discussion_chat))
                    except Exception:
                        pass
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
            acc_id=acc_id,
        )

        content = _format_comments_report(
            f"Источник: {target_desc} | Режим: {range_label}",
            alive_users, inactive_users,
            open_rows=open_rows, closed_rows=closed_rows, bio_contacts=bio_contacts,
            checked_count=checked_cnt, mode=mode,
        )
        doc = BufferedInputFile(content.encode("utf-8"), filename=f"comments_{actor.id}.txt")
        caption = f"<b>Готово ({range_label})!</b>\nВсего: <b>{total_all}</b> | Живых: <b>{len(alive_users)}</b> | Неактивных: <b>{len(inactive_users)}</b>"
        if mode == "channels":
            caption += f"\nКаналы (комменты открыты): <b>{len(open_rows)}</b>\nКаналы (комменты закрыты): <b>{len(closed_rows)}</b>"
        await message_target.answer_document(doc, caption=caption, parse_mode="HTML")
        try:
            await status_msg.delete()
        except Exception:
            pass
    except Exception as e:
        await notify_admin(
            actor,
            "Ошибка сбора комментариев",
            target=text,
            account_label=acc_label,
            details=str(e),
            acc_id=acc_id,
        )
        try:
            await status_msg.edit_text(f"Ошибка: <code>{html.escape(str(e))}</code>", parse_mode="HTML")
        except Exception:
            pass
    finally:
        active_comments_tasks.pop(task_key, None)
        if should_disconnect and parser_client:
            try:
                await parser_client.disconnect()
            except Exception:
                pass

# =========================================================
# МАССЛУКИНГ СТОРИС
# =========================================================

@dp.callback_query(F.data == "menu:masslooking")
async def start_masslooking_flow(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return
    pool_accounts = get_shared_pool_accounts(preferred_owner_id=callback.from_user.id)
    if not pool_accounts and not SYSTEM_SESSION_ENV:
        await callback.message.answer(
            "Нет доступных аккаунтов в пуле.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        )
        return
    await state.set_state(MasslookingSG.waiting_for_targets)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>Масслукинг историй</b>\n\nОтправьте список @username или ссылок столбиком:",
        reply_markup=kb,
        parse_mode="HTML",
    )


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
            except Exception:
                pass
            if (idx + 1) % 5 == 0 or idx == len(targets) - 1:
                try:
                    await status_msg.edit_text(
                        f"<b>Масслукинг ({idx + 1}/{len(targets)})...</b>\n\n"
                        f"С историями: <b>{users_with_stories}</b>\n"
                        f"Просмотрено: <b>{viewed_count}</b>",
                        parse_mode="HTML",
                    )
                except Exception:
                    pass
        await notify_admin(
            message.from_user,
            "Масслукинг сторис",
            target=f"Юзеров: {len(targets)}",
            account_label=acc_label,
            details=f"С историями: {users_with_stories}, просмотрено: {viewed_count}",
            acc_id=acc_id,
        )
        await status_msg.edit_text(
            f"<b>Масслукинг завершен!</b>\n\nПроверено: <b>{len(targets)}</b>\nС историями: <b>{users_with_stories}</b>\nПросмотрено: <b>{viewed_count}</b>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
            parse_mode="HTML",
        )
    finally:
        if should_disconnect:
            await client.disconnect()


# =========================================================
# ПОИСК КАНАЛОВ И ЧАТОВ ПО ГОРОДУ / БАЗЕ КЛЮЧЕЙ + ПАРСИНГ ССЫЛОК
# =========================================================

from telethon.tl.functions.contacts import SearchRequest as TgContactsSearchRequest

tg_search_pending_inputs: Dict[str, str] = {}
tg_search_sessions: Dict[str, dict] = {}
active_tg_search_tasks: Dict[str, bool] = {}

_RAW_CITY_KEYWORDS = """
новости, новости дня, главные новости, свежие новости, плохие новости, хорошие новости, срочные новости,
реальные новости, честные новости, утренние новости, вечерние новости, ночные новости, мировые новости,
местные новости, городские новости, районные новости, областные новости, региональные новости, горячие новости,
важные новости, быстрые новости, первые новости, актуальные новости, экстренные новости, тайные новости,
скрытые новости, новости онлайн, новости 24, новости сегодня, новости сейчас, вестник, вести, вести дня,
голос, голос города, голос народа, эхо, эхо дня, пульс, пульс города, хроника, хроники, инфо, информ, информер,
инфоповод, инфолента, лента, лента новостей, дайджест, обзор, обзоры, сводка, сводки, сводка дня, факты, факт,
правда, голая правда, чистая правда, трибуна, курьер, газета, телеграф, маяк, рупор, зеркало, ракурс, фокус,
призма, панорама, горизонт, ориентир, вектор, курс, акцент, приоритет, формат, масштаб, эпицентр, молния,
сигнал, сирена, тревога, набат, звонок, эсэмэс, телеграмма, почта, весточка, live, news, media, info, today,
online, 24/7, пресса, медиа, репортер,
чп, чп и дтп, дтп, дтп и чп, происшествия, чрезвычайное происшествие, жесть, жесть дня, полная жесть,
реальная жесть, треш, трэш, треш дня, дичь, дичь дня, шок, шок контент, скандал, скандалы, интриги, криминал,
криминальная хроника, без цензуры, 18+, строго 18+, жестокость, беспредел, бардак, хаос, катастрофа, авария,
аварии, пожар, пожары, тревожный, экстренный, оперативный, оперативка, опер, оперсводка, дежурный, дежурка,
ночной дозор, дозор, патруль, перехват, задержание, розыск, полиция, мчс, 112, 102, 103, 911, сос, sos,
внимание, опасность, угроза, алярм, ужас, кошмар, мясо, кровища, труба, капец, пипец, пиздец, армагеддон,
апокалипсис, вскрытие, расследование, досье, дело, следствие, приговор, суд, зона, тюрьма, криминалист,
разборки, драки, потасовка, стрельба, взрыв, пожарный, скорая, реанимация, морг, криминалка, чернуха,
мрачняк, темная сторона, тень, изнанка, дно, днище, зашквар, провал, беда,
аноним, анонимка, анонимно, анонимус, анонимный, анонимный чат, анонимные истории, анонимные признания,
анонимные сливы, анонимный бот, подслушано, подслушано в городе, подслушано тут, подслушано онлайн,
подсмотрено, подглядываем, подгляделки, подслушка, прослушка, жучок, сплетни, сплетник, сплетница, слухи,
слухи города, домыслы, пересуды, болтовня, треп, базар, секреты, секрет, секретно, тайна, тайны,
тайны города, тайная комната, тайный клуб, конфиденциально, инкогнито, слив, сливы, слито, сливаем,
компромат, разоблачение, правда о людях, все о всех, без масок, срыв масок, признания, признание,
признавашки, исповедь, откровенно, откровения, по секрету, между нами, шепот, шепчет, инсайд, инсайдер,
инсайды, закулисье, кулуары, кухня, внутрянка, изнутри, скрытая камера, папарацци, бинокль, глазок,
замочная скважина, уши, длинный язык, сорока, сарафанное радио, агент, шпион, сталкер, фейк, нефейк,
вброс, пруфы, пруф, доки, факты о людях, о тебе, про тебя, о нас, грязное белье, скелеты в шкафу,
ночные тайны, дневник, личный дневник, крик души, накипело, выговориться, душа нараспашку, тет-а-тет,
ищу тебя, ищу тебя сегодня, найдись, потеряшка, потерялись, встретились взглядом, случайная встреча,
мимолетная встреча, незнакомец, незнакомка, знакомства, знакомство, быстрые знакомства, знакомства 18+,
знакомства рядом, знакомства по городу, серьезные знакомства, чат знакомств, сайт знакомств, клуб знакомств,
свидания, свидание, встречи, встреча, погуляем, пошли гулять, кто гулять, ищу компанию, компания, тусовка,
любовь, симпатия, симпатии, взаимно, понравился, понравилась, краш, мой краш, признание в любви, валентинка,
дайвинчик, леонардо дайвинчик, анкеты, анкета, ищу пару, пара, ищу парня, ищу девушку, ищу друга,
ищу подругу, попутчики, попутчик, ищу соседа, подселение, соседи, друзья, дружба, общение, болталка,
флудилка, чат, чат города, ночной чат, дневной чат, общий чат, закрытый чат, приватный чат,
анонимный собеседник, диалог, беседа, флирт, пикап, романтика, сердце, половинка, вторая половинка,
холостяк, холостяки, свободные, одинокие, тиндер, баду, мамба, лав, love, dating, meet, match, свиданка,
рандеву, посиделки, вечерний чат, кофе вместе, кино вместе, не один, вдвоем, вместе, рядом, по пути, отзовись,
типичный, типичная, типичное, нетипичный, наш, мой, родной, любимый, лучший, главный, реальный, настоящий,
открытый, живой, свободный, новый, старый, добрый, злой, город, городок, столица, мегаполис, центр,
окраина, район, микрорайон, квартал, двор, улица, проспект, площадь, набережная, вокзал, спальник, парк,
мост, станция, метро, земляки, жители, горожане, местные, свои, наши люди, соседи по району, комьюнити,
сообщество, клуб, область, край, регион, губерния, округ, уезд, слобода, посад, хутор, село, деревня,
поселок, пгт, снт, жк, дом, подъезд, этаж, чатик дома, актив, гид, путеводитель, афиша, куда пойти,
места, локации, карта, навигатор, маршрут, обзор мест, жизнь, жизнь города, будни, выходные, атмосфера,
вайб, ритм, дыхание, сердце города, душа города, сити, лайф, таун, урбан, стрит, локал, хаб, спот, поинт,
черный список, чс, чс города, белый список, доска позора, позор, стыд, срам, жалоба, жалобы, книга жалоб,
жалобная книга, отзывы, честные отзывы, отзовик, рейтинг, антирейтинг, оценка, ревизор, проверка, мошенники,
кидалы, развод, лохотрон, обман, аферисты, скам, скамеры, фрод, недобросовестные, стопхам, автохам, хамло,
быдло, неадекваты, неадекват, нарушители, злодеи, вредители, бракоделы, черный работодатель,
кидалово на работе, не платят, плохие работодатели, черные риелторы, черные перекупы, просрочка,
фальсификат, отрава, халтура, контроль, народный контроль, общественный контроль, рейд, инспекция,
надзор, прокурор, активист, бдительность, бдительный, правдоруб, справедливость, защита прав, потребитель,
роспотреб, жкх, проблемы жкх, дыры на дорогах, ямы, мусор, свалка, вонь, грязь, бардак в городе,
беззаконие, произвол, коррупция, взятки, откат, беспредельщики, бан, стоп, блок, фильтр, осторожно,
берегись, будь осторожен, предупреждение, не верь, ложь, претензия, разбор полетов, камень в огород,
пинок, кнут, антигерой, крысы, воры, карманники, хулиганы,
барахолка, барахолка города, доска объявлений, объявления, частные объявления, купи продай, купля продажа,
продам, куплю, обмен, отдам даром, даром, халява, бесплатно, скидки, акции, распродажа, уценка, сток,
секонд, рынок, ярмарка, торг, аукцион, комиссионка, ломбард, скупка, перепродажа, товар, работа, вакансии,
подработка, шабашка, фриланс, удаленка, работа на дому, ищу работу, резюме, калым, кадровик, биржа труда,
найм, сотрудники, требуются, зарплата, смена, вахта, стажировка, карьера, недвижимость, аренда,
сдам квартиру, сниму квартиру, жилье, квартиры, дома, участки, коммерция, без посредников, риелтор,
посуточно, комнаты, койко место, общага, ипотека, новостройки, вторичка, ремонт, стройка, услуги,
мастера, мастер на час, сантехник, электрик, клининг, уборка, грузчики, переезд, доставка, красота,
бьюти, маникюр, ресницы, стрижка, модель, ищу модель, портфолио, реклама, пиар, маркет, шоп, стор,
прайс, каталог, витрина, лавка, магазин, заказ, предзаказ,
авто, авторынок, автобазар, автоподбор, перекуп, тачки, гараж, сто, автосервис, шиномонтаж, запчасти,
разборка, автозвук, тюнинг, дрифт, гонки, стритрейсинг, мото, байкеры, вело, пробки, заторы, дороги,
ситуация на дорогах, трасса, жд переезд, мост открыт, перекрытие, объезд, навигация, дпс, гаи, посты,
патрули, камеры, радары, засада, тренога, эвакуатор, парковка, штраф, штрафы, лишение, пдд, права,
автошкола, инструктор, такси, таксист, бомбила, блаблакар, попутка, трансфер, автобусы, маршрутки,
расписание, электрички, поезда, аэропорт, граница, очередь на границе, кпп, таможня, бензин, азс,
топливо, автогаз, электрокар, зарядки, масло, погода, прогноз погоды, метео, шторм, ураган, ливень,
снег, гололед, мороз, жара, потоп, наводнение, отключение света, нет воды, нет отопления, график отключений,
свет, вода, газ, авария жкх, оповещение, тревоги, укрытие, карта тревог, обстановка, обстановка сейчас,
где едут, куда летят, монитор, мониторинг,
мемы, мемчики, мемасы, приколы, юмор, сарказм, ирония, смех, ржака, угар, кринж, кринжатина, жиза,
баян, рофл, пранк, прикол дня, гифки, тикток, рилс, душнила, зануда, токсик, нормис, скуф, альтушка,
тюбик, масик, чечик, краш-тест, паблик, щитпост, тред, треды, твиттер, реплаи, комменты, комментарии,
срач, холивар, школа, школота, подслушано в школе, шкила, уроки, егэ, огэ, универ, студенты, кампус,
подслушано в универе, сессия, препод, декан, армия, военкомат, дембель, завод, работяги, офис,
офисный планктон, айти, программисты, фрилансеры, мамочки, декрет, яжемать, отцы, папы, пенсионеры,
котики, собачки, зверушки, приют, потерянные животные, пропала собака, пропал кот, рыбалка, охота,
грибы, дача, огород, рецепты, кулинария, жратва, шаурма, кофе, пиво, бар, ночная жизнь, туса, движ,
отрыв, кач, чилл, кайф, релакс, флекс, хайп, тренд
"""

CITY_SEARCH_KEYWORDS: List[str] = list(dict.fromkeys(
    k.strip() for k in _RAW_CITY_KEYWORDS.replace("\n", " ").split(",") if k.strip()
))


def _translit_ru_to_lat(text: str) -> str:
    table = {
        'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'e',
        'ж': 'zh', 'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm',
        'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u',
        'ф': 'f', 'х': 'h', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'sch',
        'ъ': '', 'ы': 'y', 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya',
    }
    return "".join(table.get(ch, ch) for ch in text.lower())


def _get_entity_username(ent) -> str:
    un = getattr(ent, "username", None)
    if un:
        return un.strip().lstrip("@")
    uns = getattr(ent, "usernames", None) or []
    for u_obj in uns:
        if getattr(u_obj, "active", True) and getattr(u_obj, "username", None):
            return u_obj.username.strip().lstrip("@")
    return ""


def _build_search_queries(raw_input: str, mode: str = "fast") -> List[str]:
    cities = [c.strip() for c in re.split(r'[,\n;]+', raw_input) if c.strip()]
    if not cities:
        cities = [raw_input.strip()]

    queries: List[str] = []
    fast_suffixes = [
        "", "новости", "чп", "подслушано", "ищу тебя", "барахолка",
        "чат", "афиша", "авто", "дпс", "объявления", "работа",
        "недвижимость", "знакомства", "отзывы", "черный список", "погода",
        "live", "news", "типичный", "сегодня", "24",
    ]
    top_reverse = [
        "новости", "подслушано", "чп", "ищу тебя", "типичный",
        "барахолка", "работа", "авто", "знакомства", "чат",
    ]

    for city in cities:
        q_low = city.lower()
        lat = _translit_ru_to_lat(q_low)
        for s in fast_suffixes:
            queries.append(city if not s else f"{city} {s}")
        for rev in top_reverse:
            queries.append(f"{rev} {city}")
        if lat and lat != q_low:
            queries.extend([lat, f"{lat} news", f"{lat} chat", f"podslyshano {lat}"])
        if mode == "deep":
            for kw in CITY_SEARCH_KEYWORDS:
                queries.append(f"{city} {kw}")

    return list(dict.fromkeys(queries))


def _extract_links_from_text_blob(text: str, own_username: str = "") -> tuple[List[str], List[str], List[str]]:
    if not text:
        return [], [], []
    own_low = own_username.strip().lstrip("@").lower()
    pub_links, invite_links, mentions = [], [], []
    seen_pub, seen_inv, seen_men = set(), set(), set()

    for m in re.finditer(r'(?:https?://)?(?:t\.me|telegram\.me|telegram\.dog)/(\+[a-zA-Z0-9_-]+|joinchat/[a-zA-Z0-9_-]+)', text, re.IGNORECASE):
        inv = f"https://t.me/{m.group(1)}"
        if inv not in seen_inv:
            seen_inv.add(inv)
            invite_links.append(inv)

    for m in re.finditer(r'(?:https?://)?(?:t\.me|telegram\.me|telegram\.dog)/([a-zA-Z0-9_]{4,32})(?:/\d+)?', text, re.IGNORECASE):
        slug = m.group(1)
        s_low = slug.lower()
        if s_low in ("joinchat", "s", "c", "share", "addstickers", "proxy", "iv", "setlanguage", "login", "addtheme"):
            continue
        if s_low != own_low and s_low not in seen_pub:
            seen_pub.add(s_low)
            pub_links.append(f"https://t.me/{slug}")

    for m in re.finditer(r'(?<![a-zA-Z0-9._%+-])@([a-zA-Z][a-zA-Z0-9_]{3,31})', text):
        slug = m.group(1)
        s_low = slug.lower()
        if s_low != own_low and s_low not in seen_men:
            seen_men.add(s_low)
            mentions.append(f"@{slug}")

    return pub_links, invite_links, mentions


def _extract_links_from_tg_message(msg, own_username: str = "") -> tuple[List[str], List[str], List[str]]:
    chunks = []
    txt = getattr(msg, "raw_text", None) or getattr(msg, "message", None) or ""
    if txt:
        chunks.append(txt)

    entities = getattr(msg, "entities", None) or []
    for ent in entities:
        if MessageEntityTextUrl and isinstance(ent, MessageEntityTextUrl):
            u = getattr(ent, "url", None)
            if u:
                chunks.append(u)
        elif hasattr(ent, "url") and getattr(ent, "url", None):
            chunks.append(ent.url)

    rm = getattr(msg, "reply_markup", None)
    if rm and getattr(rm, "rows", None):
        for row in rm.rows:
            for btn in getattr(row, "buttons", None) or []:
                u = getattr(btn, "url", None)
                if u:
                    chunks.append(u)

    return _extract_links_from_text_blob("\n".join(chunks), own_username=own_username)


def _load_all_search_pool_entries(preferred_owner_id: int) -> List[tuple]:
    entries = []
    seen_sessions = set()
    try:
        with sqlite3.connect(DB_PATH) as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT id, phone, session_string, first_name, last_name, username, status_emoji, owner_id
                FROM user_accounts
                WHERE COALESCE(status_emoji, '[OK]') != '[ERR]'
                ORDER BY
                    CASE WHEN COALESCE(status_emoji, '[OK]') = '[OK]' THEN 0 ELSE 1 END,
                    CASE WHEN owner_id = ? THEN 0 ELSE 1 END,
                    id DESC
            """, (preferred_owner_id,))
            rows = cursor.fetchall()
            for r in rows:
                acc_id, phone, sess, fn, ln, un, em, _ = r
                if sess and sess not in seen_sessions:
                    seen_sessions.add(sess)
                    lbl = format_account_display_name(phone, fn, ln, un, em)
                    entries.append((acc_id, lbl, sess))
    except Exception as e:
        print(f"[search_pool] DB read error: {e}")

    if SYSTEM_SESSION_ENV and SYSTEM_SESSION_ENV not in seen_sessions:
        entries.append((0, "Системный аккаунт", SYSTEM_SESSION_ENV))
    return entries


class _SearchPoolRotator:
    def __init__(self, entries: List[tuple]):
        self.entries = entries
        self.idx = -1
        self.client: Optional[TelegramClient] = None
        self.acc_id: Optional[int] = None
        self.acc_label: str = ""
        self.queries_on_current = 0
        self.cooldown_until: Dict[int, float] = {}
        self.dead_ids = set()

    async def _connect_entry(self, entry: tuple) -> Optional[TelegramClient]:
        acc_id, _, sess = entry
        try:
            client = await asyncio.wait_for(_connect_telethon_with_fallback(sess), timeout=18.0)
        except Exception:
            client = None
        if not client:
            return None
        try:
            authorized = await asyncio.wait_for(client.is_user_authorized(), timeout=10.0)
            if not authorized:
                if acc_id > 0:
                    update_account_status_in_db(acc_id, "[ERR]")
                self.dead_ids.add(acc_id)
                await client.disconnect()
                return None
            if acc_id > 0:
                update_account_last_used(acc_id)
            return client
        except Exception:
            try:
                await client.disconnect()
            except Exception:
                pass
            return None

    async def close_current(self):
        if self.client:
            try:
                await self.client.disconnect()
            except Exception:
                pass
            self.client = None

    def mark_current_cooldown(self, seconds: int):
        if self.acc_id is not None:
            now = asyncio.get_event_loop().time()
            self.cooldown_until[self.acc_id] = now + max(5, seconds)

    def mark_current_dead(self):
        if self.acc_id is not None:
            self.dead_ids.add(self.acc_id)
            if self.acc_id > 0:
                update_account_status_in_db(self.acc_id, "[ERR]")

    def active_pool_stats(self) -> tuple[int, int]:
        now = asyncio.get_event_loop().time()
        alive = [e for e in self.entries if e[0] not in self.dead_ids]
        ready = [e for e in alive if self.cooldown_until.get(e[0], 0.0) <= now]
        return len(ready), len(alive)

    async def ensure_client(self, force_rotate: bool = False, max_wait_sec: float = 45.0) -> tuple[Optional[TelegramClient], float]:
        now = asyncio.get_event_loop().time()
        if not force_rotate and self.client is not None:
            if self.acc_id not in self.dead_ids and self.cooldown_until.get(self.acc_id, 0.0) <= now:
                return self.client, 0.0

        await self.close_current()
        if not self.entries:
            return None, -1.0

        n = len(self.entries)
        for attempt_round in range(2):
            now = asyncio.get_event_loop().time()
            min_wait = None
            for step in range(1, n + 1):
                cand_idx = (self.idx + step) % n
                entry = self.entries[cand_idx]
                acc_id, label, _ = entry
                if acc_id in self.dead_ids:
                    continue
                cd = self.cooldown_until.get(acc_id, 0.0)
                if cd > now:
                    rem = cd - now
                    if min_wait is None or rem < min_wait:
                        min_wait = rem
                    continue

                c = await self._connect_entry(entry)
                if c:
                    self.idx = cand_idx
                    self.client = c
                    self.acc_id = acc_id
                    self.acc_label = label
                    self.queries_on_current = 0
                    return c, 0.0
                else:
                    self.cooldown_until[acc_id] = now + 30.0

            if min_wait is not None and min_wait <= max_wait_sec and attempt_round == 0:
                return None, min_wait
            break

        return None, -1.0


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
        return (
            "Результаты поиска устарели. Выполните поиск заново.",
            InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        )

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
    parsed_links_cnt = len(sess.get("all_parsed_pub_links", [])) + len(sess.get("all_parsed_invites", []))

    flt_titles = {
        "all": "Все",
        "channels": "Только каналы",
        "chats": "Только чаты",
        "open_comments": "С открытыми комментариями",
    }

    lines = [
        f"<b>Поиск:</b> <code>{html.escape(sess['query'])}</code>",
        f"Фильтр: <b>{flt_titles.get(flt, 'Все')}</b> | Найдено: <b>{total}</b> | Стр. <b>{page + 1}/{total_pages}</b>",
        f"Спарсено доп. ссылок из постов/био: <b>{parsed_links_cnt}</b>\n",
    ]

    if not slice_items:
        lines.append("<i>По этому фильтру ничего не найдено.</i>")
    else:
        for idx, item in enumerate(slice_items, start=page * per_page + 1):
            kind = "Чат" if item["is_chat"] else "Канал"
            subs_s = f"{item['subs']:,}".replace(",", " ") if item["subs"] else "0"
            comm_s = "Чат" if item["is_chat"] else ("Комм: Откр." if item["comments_open"] else "Комм: Закр.")
            title_esc = html.escape((item["title"] or item["username"])[:60])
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
        InlineKeyboardButton(text=f"{'[✓] ' if flt == 'channels' else ''}Каналы ({cnt_ch})", callback_data=f"tg_s_filt:{search_key}:channels"),
    ])
    kb_rows.append([
        InlineKeyboardButton(text=f"{'[✓] ' if flt == 'chats' else ''}Чаты ({cnt_chat})", callback_data=f"tg_s_filt:{search_key}:chats"),
        InlineKeyboardButton(text=f"{'[✓] ' if flt == 'open_comments' else ''}Откр. комм ({cnt_open})", callback_data=f"tg_s_filt:{search_key}:open_comments"),
    ])
    kb_rows.append([
        InlineKeyboardButton(text="📥 Скачать .txt (всё)", callback_data=f"tg_s_txt:{search_key}"),
        InlineKeyboardButton(text="Новый поиск", callback_data="menu:tg_search"),
    ])
    kb_rows.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])

    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=kb_rows)


def _build_tg_search_txt(sess: dict, flt: str = "all") -> str:
    filtered = _filter_tg_search_items(sess["items"], flt)
    pub_links = sess.get("all_parsed_pub_links", [])
    inv_links = sess.get("all_parsed_invites", [])
    mentions = sess.get("all_parsed_mentions", [])
    source_pairs = sess.get("source_link_pairs", [])

    out_lines = [
        f"Поиск по запросу: {sess['query']} | Фильтр: {flt} | Найдено каналов/чатов: {len(filtered)}",
        f"Доп. ссылок из постов и описаний: публичных={len(pub_links)}, инвайтов={len(inv_links)}, контактов={len(mentions)}",
        "",
    ]

    if filtered:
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

        out_lines.append(f"Найденные каналы и чаты ({len(filtered)}):")
        for l, k, s, c, ct, t in str_rows:
            out_lines.append(f"{l:<{max_l}} | {k:<{max_k}} | {s:<{max_s}} | {c:<{max_c}} | {ct:<{max_ct}} | {t}")

        out_lines.append("")
        out_lines.append(f"Только ссылки на найденные каналы/чаты ({len(filtered)}):")
        for x in filtered:
            out_lines.append(x["link"])

    if pub_links:
        out_lines.append("")
        out_lines.append(f"Все ссылки t.me/..., спарсенные из постов и био каналов ({len(pub_links)}):")
        out_lines.extend(pub_links)

    if inv_links:
        out_lines.append("")
        out_lines.append(f"Приватные инвайт-ссылки из постов и био ({len(inv_links)}):")
        out_lines.extend(inv_links)

    if mentions:
        out_lines.append("")
        out_lines.append(f"Упоминания и контакты @username из постов и био ({len(mentions)}):")
        out_lines.extend(mentions)

    if source_pairs:
        out_lines.append("")
        out_lines.append(f"Привязка (откуда спарсена ссылка) ({len(source_pairs)}):")
        max_src = max(len(p[0]) for p in source_pairs)
        for src_link, found_ref in source_pairs:
            out_lines.append(f"{src_link:<{max_src}} -> {found_ref}")

    return "\n".join(out_lines)


@dp.callback_query(F.data == "menu:tg_search")
async def start_tg_channel_search(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return
    await state.set_state(ChannelSearchSG.waiting_for_keyword)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>🔍 Поиск каналов и чатов Telegram</b>\n\n"
        "Введите <b>город</b> (или несколько через запятую, например: <code>Брянск</code> или <code>Брянск, Курск</code>) "
        "либо любое ключевое слово:",
        reply_markup=kb,
        parse_mode="HTML",
    )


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

    req_key = f"sp_{message.from_user.id}_{int(datetime.now().timestamp())}"
    tg_search_pending_inputs[req_key] = keyword
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⚡ Быстрый поиск (~30 ключей)", callback_data=f"tg_s_start:{req_key}:fast")],
        [InlineKeyboardButton(text=f"🔥 Глубокий поиск ({len(CITY_SEARCH_KEYWORDS)} ключей)", callback_data=f"tg_s_start:{req_key}:deep")],
        [InlineKeyboardButton(text="Отмена", callback_data="menu:close")],
    ])
    await message.answer(
        f"<b>Запрос:</b> <code>{html.escape(keyword)}</code>\n\n"
        "Выберите режим поиска:\n"
        "• <b>Быстрый</b> — основные городские форматы + рекомендации + парсинг ссылок из постов.\n"
        f"• <b>Глубокий</b> — прогон по всей базе ({len(CITY_SEARCH_KEYWORDS)} ключей: новости, чп, подслушано, ищу тебя, чс, барахолка, авто, мемы и т.д.) с автоматической ротацией всех аккаунтов из базы + парсингом всех ссылок из постов и био.",
        reply_markup=kb,
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("tg_s_start:"))
async def start_tg_search_mode_callback(callback: types.CallbackQuery):
    if not await check_access(callback):
        return
    await callback.answer()
    parts = callback.data.split(":")
    if len(parts) != 3:
        return
    _, req_key, mode = parts
    keyword = tg_search_pending_inputs.pop(req_key, None)
    if not keyword:
        await callback.message.edit_text("Запрос устарел. Нажмите «Поиск каналов/чатов» заново.")
        return
    status_msg = await callback.message.edit_text(
        f"Подготовка пула аккаунтов и запуск поиска ({'глубокий' if mode == 'deep' else 'быстрый'}) по запросу <code>{html.escape(keyword)}</code>...",
        parse_mode="HTML",
    )
    asyncio.create_task(run_tg_keyword_search(callback.message, callback.from_user, keyword, status_msg, mode=mode))


@dp.callback_query(F.data.startswith("stop_tg_search:"))
async def stop_tg_channel_search_callback(callback: types.CallbackQuery):
    task_key = callback.data.split(":", 1)[1]
    if task_key in active_tg_search_tasks:
        active_tg_search_tasks[task_key] = False
        await callback.answer("Останавливаю и выгружаю всё найденное...", show_alert=True)
    else:
        await callback.answer("Поиск уже завершён")


@dp.callback_query(F.data == "tg_s_noop")
async def tg_search_noop_callback(callback: types.CallbackQuery):
    await callback.answer()


@dp.callback_query(F.data.startswith("tg_s_page:"))
async def tg_search_page_callback(callback: types.CallbackQuery):
    if not await check_access(callback):
        return
    await callback.answer()
    _, search_key, page_s = callback.data.split(":")
    text, kb = _render_tg_search_page(search_key, int(page_s))
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
    except TelegramBadRequest:
        pass


@dp.callback_query(F.data.startswith("tg_s_filt:"))
async def tg_search_filter_callback(callback: types.CallbackQuery):
    if not await check_access(callback):
        return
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
    if not await check_access(callback):
        return
    await callback.answer()
    search_key = callback.data.split(":", 1)[1]
    sess = tg_search_sessions.get(search_key)
    if not sess or (not sess["items"] and not sess.get("all_parsed_pub_links")):
        await callback.answer("Нет данных для выгрузки", show_alert=True)
        return

    flt = sess.get("filter", "all")
    txt_data = _build_tg_search_txt(sess, flt=flt)
    doc = BufferedInputFile(txt_data.encode("utf-8"), filename=f"search_{search_key}.txt")
    await callback.message.answer_document(
        doc,
        caption=f"Выгрузка по запросу <b>{html.escape(sess['query'])}</b>",
        parse_mode="HTML",
    )


async def run_tg_keyword_search(
    message_target: types.Message,
    actor: types.User,
    keyword: str,
    status_msg: types.Message,
    mode: str = "fast",
):
    entries = _load_all_search_pool_entries(actor.id)
    if not entries:
        await status_msg.edit_text("<b>Ошибка: нет ни одного аккаунта в базе.</b>", parse_mode="HTML")
        return

    rotator = _SearchPoolRotator(entries)
    search_key = f"s_{actor.id}_{int(datetime.now().timestamp())}"
    active_tg_search_tasks[search_key] = True
    stop_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⏹ Стоп и выгрузить найденное", callback_data=f"stop_tg_search:{search_key}")]
    ])

    queries = _build_search_queries(keyword, mode=mode)
    found_chats: Dict[int, Channel] = {}
    used_acc_labels: List[str] = []
    last_acc_id: Optional[int] = None
    last_acc_label: str = "Нет"

    ROTATE_EVERY_QUERIES = 12
    EMPTY_STREAK_ROTATE = 10

    try:
        empty_streak = 0
        q_idx = 0
        last_ui_ts = asyncio.get_event_loop().time()

        while q_idx < len(queries):
            if not active_tg_search_tasks.get(search_key, False):
                break

            force_rot = (rotator.queries_on_current >= ROTATE_EVERY_QUERIES and len(entries) > 1)
            client, wait_sec = await rotator.ensure_client(force_rotate=force_rot, max_wait_sec=45.0)
            if not client:
                if wait_sec > 0:
                    try:
                        await status_msg.edit_text(
                            f"<b>Этап 1/3: Ожидание отката лимитов Telegram ({int(wait_sec)} сек)...</b>\n"
                            f"Найдено каналов/чатов: <b>{len(found_chats)}</b>",
                            reply_markup=stop_kb,
                            parse_mode="HTML",
                        )
                    except Exception:
                        pass
                    await asyncio.sleep(min(wait_sec + 1.0, 46.0))
                    continue
                else:
                    break

            if rotator.acc_label and rotator.acc_label not in used_acc_labels:
                used_acc_labels.append(rotator.acc_label)
            last_acc_id = rotator.acc_id
            last_acc_label = rotator.acc_label

            sub_q = queries[q_idx]
            try:
                res = await asyncio.wait_for(client(TgContactsSearchRequest(q=sub_q, limit=100)), timeout=15.0)
                rotator.queries_on_current += 1
                added_here = 0
                for ch in (getattr(res, "chats", None) or []):
                    if isinstance(ch, (Channel, Chat)):
                        un = _get_entity_username(ch)
                        if un and ch.id not in found_chats:
                            found_chats[ch.id] = ch
                            added_here += 1

                if added_here == 0 and not (getattr(res, "chats", None) or []):
                    empty_streak += 1
                else:
                    empty_streak = 0

                if empty_streak >= EMPTY_STREAK_ROTATE and len(entries) > 1:
                    ready_cnt, _ = rotator.active_pool_stats()
                    if ready_cnt > 1:
                        empty_streak = 0
                        rotator.mark_current_cooldown(15)
                        rotator.queries_on_current = ROTATE_EVERY_QUERIES

                q_idx += 1

            except FloodWaitError as fw:
                print(f"[Search FloodWait] {rotator.acc_label}: {fw.seconds}s on '{sub_q}'")
                rotator.mark_current_cooldown(fw.seconds)
                if len(entries) == 1 and fw.seconds <= 30:
                    await asyncio.sleep(fw.seconds + 1)
                continue
            except (AuthKeyUnregisteredError, UserDeactivatedError, UserDeactivatedBanError) as auth_err:
                print(f"[Search DeadAcc] {rotator.acc_label}: {auth_err}")
                rotator.mark_current_dead()
                continue
            except Exception as e:
                print(f"[SearchRequest '{sub_q}' on {rotator.acc_label}] {type(e).__name__}: {e}")
                rotator.mark_current_cooldown(10)
                q_idx += 1

            now_ts = asyncio.get_event_loop().time()
            if now_ts - last_ui_ts >= 3.0 or q_idx == len(queries):
                last_ui_ts = now_ts
                ready_cnt, alive_cnt = rotator.active_pool_stats()
                try:
                    await status_msg.edit_text(
                        f"<b>Этап 1/3: Глобальный поиск «{html.escape(keyword)}»</b>\n\n"
                        f"Запросов: <b>{q_idx} / {len(queries)}</b>\n"
                        f"Найдено каналов/чатов: <b>{len(found_chats)}</b>\n"
                        f"Аккаунт: <code>{html.escape(rotator.acc_label)}</code>\n"
                        f"Свободно акков: <b>{ready_cnt}/{alive_cnt}</b>",
                        reply_markup=stop_kb,
                        parse_mode="HTML",
                    )
                except Exception:
                    pass

            await asyncio.sleep(random.uniform(0.65, 1.15) if len(entries) > 1 else random.uniform(1.1, 1.6))

        if GetChannelRecommendationsRequest and active_tg_search_tasks.get(search_key, False) and found_chats:
            city_tokens = [c.strip().lower() for c in re.split(r'[,\n;]+', keyword) if c.strip()]
            seed_channels = [
                ch for ch in found_chats.values()
                if isinstance(ch, Channel) and getattr(ch, "broadcast", False)
            ]
            seed_channels.sort(key=lambda c: getattr(c, "participants_count", 0) or 0, reverse=True)
            for seed_ch in seed_channels[:25]:
                if not active_tg_search_tasks.get(search_key, False):
                    break
                client, _ = await rotator.ensure_client(force_rotate=False, max_wait_sec=15.0)
                if not client:
                    break
                try:
                    rec_res = await asyncio.wait_for(client(GetChannelRecommendationsRequest(channel=seed_ch)), timeout=12.0)
                    for r_ch in getattr(rec_res, "chats", []) or []:
                        if isinstance(r_ch, (Channel, Chat)):
                            r_un = _get_entity_username(r_ch)
                            if not r_un:
                                continue
                            t_low = (getattr(r_ch, "title", "") or "").lower()
                            u_low = r_un.lower()
                            matches_city = any(
                                (ct[:4] in t_low or _translit_ru_to_lat(ct)[:4] in u_low or _translit_ru_to_lat(ct)[:4] in t_low)
                                for ct in city_tokens if len(ct) >= 3
                            )
                            if matches_city or len(city_tokens) == 0:
                                found_chats.setdefault(r_ch.id, r_ch)
                    await asyncio.sleep(0.45)
                except FloodWaitError as fw:
                    rotator.mark_current_cooldown(fw.seconds)
                except Exception:
                    pass

        if not found_chats:
            await notify_admin(
                actor,
                "Поиск каналов/чатов",
                target=keyword,
                account_label=", ".join(used_acc_labels[:3]) or last_acc_label,
                details="Ничего не найдено (0)",
                acc_id=last_acc_id,
            )
            await status_msg.edit_text(
                f"По запросу <b>{html.escape(keyword)}</b> публичных каналов/чатов не найдено.\n"
                "<i>Проверьте, что в базе есть живые аккаунты и рабочие прокси.</i>",
                parse_mode="HTML",
            )
            return

        candidates_sorted = sorted(
            found_chats.values(),
            key=lambda c: getattr(c, "participants_count", 0) or 0,
            reverse=True,
        )
        MAX_INSPECT = 150
        to_inspect = candidates_sorted[:MAX_INSPECT]
        rest_channels = candidates_sorted[MAX_INSPECT:]

        items: List[dict] = []
        all_pub_links: List[str] = []
        all_invites: List[str] = []
        all_mentions: List[str] = []
        seen_pub_set, seen_inv_set, seen_men_set = set(), set(), set()
        source_link_pairs: List[tuple] = []
        seen_pairs = set()

        def _collect_links(src_channel_link: str, pub_l: List[str], inv_l: List[str], men_l: List[str]):
            for u in pub_l:
                u_low = u.lower()
                if u_low not in seen_pub_set:
                    seen_pub_set.add(u_low)
                    all_pub_links.append(u)
                if (src_channel_link, u) not in seen_pairs:
                    seen_pairs.add((src_channel_link, u))
                    source_link_pairs.append((src_channel_link, u))
            for inv in inv_l:
                if inv not in seen_inv_set:
                    seen_inv_set.add(inv)
                    all_invites.append(inv)
                if (src_channel_link, inv) not in seen_pairs:
                    seen_pairs.add((src_channel_link, inv))
                    source_link_pairs.append((src_channel_link, inv))
            for mn in men_l:
                mn_low = mn.lower()
                if mn_low not in seen_men_set:
                    seen_men_set.add(mn_low)
                    all_mentions.append(mn)
                if (src_channel_link, mn) not in seen_pairs:
                    seen_pairs.add((src_channel_link, mn))
                    source_link_pairs.append((src_channel_link, mn))

        last_ui_ts = asyncio.get_event_loop().time()
        for c_idx, ch in enumerate(to_inspect):
            un = _get_entity_username(ch)
            ch_link = f"https://t.me/{un}"
            is_chat = not bool(getattr(ch, "broadcast", False))
            subs = int(getattr(ch, "participants_count", 0) or 0)
            comments_open = False
            contacts_str = ""
            title = re.sub(r'\s+', ' ', getattr(ch, "title", "") or un).strip()

            if not active_tg_search_tasks.get(search_key, False):
                for rem_ch in candidates_sorted[c_idx:]:
                    rem_un = _get_entity_username(rem_ch)
                    if not rem_un:
                        continue
                    items.append({
                        "id": rem_ch.id,
                        "title": re.sub(r'\s+', ' ', getattr(rem_ch, "title", "") or rem_un).strip(),
                        "username": rem_un,
                        "link": f"https://t.me/{rem_un}",
                        "subs": int(getattr(rem_ch, "participants_count", 0) or 0),
                        "is_chat": not bool(getattr(rem_ch, "broadcast", False)),
                        "comments_open": False,
                        "contacts": "",
                    })
                break

            client, _ = await rotator.ensure_client(force_rotate=(c_idx > 0 and c_idx % 20 == 0 and len(entries) > 1), max_wait_sec=20.0)
            if client:
                try:
                    if isinstance(ch, Channel):
                        full_res = await asyncio.wait_for(client(GetFullChannelRequest(ch)), timeout=10.0)
                        full_chat = full_res.full_chat
                        subs = int(getattr(full_chat, "participants_count", 0) or subs)
                        comments_open = bool(getattr(full_chat, "linked_chat_id", None))
                        about = getattr(full_chat, "about", "") or ""
                        if about:
                            p_l, i_l, m_l = _extract_links_from_text_blob(about, own_username=un)
                            _collect_links(ch_link, p_l, i_l, m_l)
                            c_list = m_l[:2] + p_l[:2] + i_l[:1]
                            contacts_str = ", ".join(c_list[:3])

                    try:
                        async for msg_item in client.iter_messages(ch, limit=20):
                            if not active_tg_search_tasks.get(search_key, False):
                                break
                            p_l, i_l, m_l = _extract_links_from_tg_message(msg_item, own_username=un)
                            _collect_links(ch_link, p_l, i_l, m_l)
                    except FloodWaitError as fw_m:
                        rotator.mark_current_cooldown(fw_m.seconds)
                    except Exception:
                        pass

                except FloodWaitError as fw:
                    rotator.mark_current_cooldown(fw.seconds)
                except Exception:
                    pass

            items.append({
                "id": ch.id,
                "title": title,
                "username": un,
                "link": ch_link,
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
                        f"<b>Этап 3/3: Парсинг подписчиков и всех ссылок из постов...</b>\n\n"
                        f"Обработано каналов: <b>{c_idx + 1} / {len(to_inspect)}</b> (всего найдено: {len(candidates_sorted)})\n"
                        f"Спарсено ссылок (t.me / инвайты): <b>{len(all_pub_links) + len(all_invites)}</b>",
                        reply_markup=stop_kb,
                        parse_mode="HTML",
                    )
                except Exception:
                    pass
            await asyncio.sleep(0.25)

        if active_tg_search_tasks.get(search_key, False):
            for rem_ch in rest_channels:
                rem_un = _get_entity_username(rem_ch)
                if not rem_un:
                    continue
                items.append({
                    "id": rem_ch.id,
                    "title": re.sub(r'\s+', ' ', getattr(rem_ch, "title", "") or rem_un).strip(),
                    "username": rem_un,
                    "link": f"https://t.me/{rem_un}",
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
            "all_parsed_pub_links": all_pub_links,
            "all_parsed_invites": all_invites,
            "all_parsed_mentions": all_mentions,
            "source_link_pairs": source_link_pairs,
            "filter": "all",
            "page": 0,
        }

        await notify_admin(
            actor,
            "Поиск каналов/чатов",
            target=f"{keyword} ({mode})",
            account_label=", ".join(used_acc_labels[:3]) if used_acc_labels else last_acc_label,
            details=f"Каналов/чатов: {len(items)} | Ссылок из постов/био: {len(all_pub_links) + len(all_invites)}",
            acc_id=last_acc_id,
        )

        text, kb = _render_tg_search_page(search_key, 0)
        await status_msg.edit_text(text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)

        txt_data = _build_tg_search_txt(tg_search_sessions[search_key], flt="all")
        doc = BufferedInputFile(txt_data.encode("utf-8"), filename=f"channels_links_{search_key}.txt")
        await message_target.answer_document(
            doc,
            caption=(
                f"<b>Полная выгрузка по запросу «{html.escape(keyword)}»</b>\n"
                f"Каналов/чатов: <b>{len(items)}</b>\n"
                f"Ссылок из постов/био: <b>{len(all_pub_links)}</b> | Инвайтов: <b>{len(all_invites)}</b> | Контактов: <b>{len(all_mentions)}</b>"
            ),
            parse_mode="HTML",
        )

    except Exception as e:
        await notify_admin(actor, "Ошибка поиска каналов/чатов", target=keyword, account_label=last_acc_label, details=str(e), acc_id=last_acc_id)
        try:
            await status_msg.edit_text(f"Ошибка поиска: <code>{html.escape(str(e))}</code>", parse_mode="HTML")
        except Exception:
            pass
    finally:
        active_tg_search_tasks.pop(search_key, None)
        await rotator.close_current()

# =========================================================
# УНИВЕРСАЛЬНЫЙ ЗАГРУЗЧИК ВИДЕО
# =========================================================

SUPPORTED_VIDEO_DOMAINS = [
    "tiktok.com", "douyin.com", "reddit.com", "redd.it",
    "bilibili.com", "b23.tv", "youtube.com", "youtu.be",
    "instagram.com", "instagr.am", "pin.it", "pinterest.com",
    "x.com", "twitter.com", "facebook.com", "fb.watch",
    "threads.net", "kuaishou.com", "vimeo.com",
    "vk.com", "vk.ru", "vk.me", "vkvideo.ru", "t.me",
]

yt_pending_requests: Dict[str, str] = {}
vk_pending_requests: Dict[str, dict] = {}


def extract_supported_video_url(text: str) -> Optional[str]:
    if not text:
        return None
    url_match = re.search(r'https?://[^\s<>"]+', text)
    if not url_match:
        return None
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
        "-of", "json", file_path,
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
                try:
                    rotation = int(tags['rotate'])
                except Exception:
                    pass
            side_data = s.get('side_data_list', []) or []
            for sd in side_data:
                if 'rotation' in sd:
                    try:
                        rotation = int(sd['rotation'])
                    except Exception:
                        pass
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
        compressed_path,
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
        },
    }
    if os.path.exists("vk_cookies.txt"):
        ydl_opts['cookiefile'] = "vk_cookies.txt"
    elif os.path.exists("cookies.txt"):
        ydl_opts['cookiefile'] = "cookies.txt"
    proxy_str = get_ytdlp_proxy_str()
    if proxy_str:
        ydl_opts['proxy'] = proxy_str

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(clean_url, download=False)
            if not info:
                return None
            formats = info.get('formats', [])
            available_qualities = {}
            for f in formats:
                h = f.get('height')
                if h and h in [1080, 720, 480, 360, 240]:
                    size = f.get('filesize') or f.get('filesize_approx') or 0
                    size_mb = round(size / (1024 * 1024), 1) if size else 0
                    direct_url = f.get('url')
                    protocol = f.get('protocol', '') or ''
                    if not direct_url:
                        continue
                    if h not in available_qualities or (size_mb > 0 and available_qualities[h].get('size_mb', 0) == 0):
                        available_qualities[h] = {
                            'format_id': f.get('format_id'),
                            'size_mb': size_mb,
                            'url': direct_url,
                            'protocol': protocol,
                            'http_headers': f.get('http_headers') or {},
                        }
            return {
                'title': info.get('title', 'VK Video'),
                'duration': info.get('duration', 0),
                'qualities': available_qualities,
                'clean_url': clean_url,
            }
    except Exception as e:
        print(f"[get_vk_video_info Error]: {type(e).__name__}: {e}")
        return None


async def download_vk_parallel(
    url: str,
    output_path: str,
    size_mb: float,
    extra_headers: Optional[dict] = None,
    progress_dict: Optional[dict] = None,
    num_connections: int = 16,
) -> bool:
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
                            raise Exception("short read")
                        with open(output_path, 'r+b') as f:
                            f.seek(start)
                            f.write(data)
                        async with lock:
                            downloaded_total += len(data)
                            if total_size > 0:
                                progress_dict['percent'] = (downloaded_total / total_size) * 100
                except Exception:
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
    if not video_url:
        return
    url_lower = video_url.lower()
    is_video = bool(re.search(r'(video|clip)-?\d+_\d+', url_lower)) or 'vkvideo.ru/video' in url_lower
    if not is_video:
        await message.answer(
            "Это ссылка на профиль, а не на видео.\n\n"
            "Чтобы скачать видео — отправь ссылку вида:\n"
            "<code>https://vk.com/video-123_456</code>",
            parse_mode="HTML",
        )
        return
    try:
        if not await check_access(message):
            return
    except Exception:
        pass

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
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("vk_dl:"))
async def process_vk_quality_download(callback: types.CallbackQuery):
    await callback.answer()
    parts = callback.data.split(":")
    if len(parts) != 3:
        return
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
            except Exception:
                pass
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
                try:
                    os.remove(p)
                except Exception:
                    pass
        if os.path.exists(output_path):
            try:
                os.remove(output_path)
            except Exception:
                pass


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
    proxy_str = get_ytdlp_proxy_str()
    if proxy_str:
        ydl_opts['proxy'] = proxy_str

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        try:
            info = ydl.extract_info(url, download=True)
            if not info:
                return None, ""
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
        except Exception:
            return short_url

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
                                        with open(temp_v, "wb") as f:
                                            f.write(await vr.read())
                                    if ar.status == 200:
                                        with open(temp_a, "wb") as f:
                                            f.write(await ar.read())
                                if os.path.exists(temp_v) and os.path.exists(temp_a):
                                    proc = await asyncio.create_subprocess_exec(
                                        _FFMPEG_BIN, "-y", "-i", temp_v, "-i", temp_a, "-c", "copy", output_path,
                                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                                    )
                                    await proc.communicate()
                                    for p in [temp_v, temp_a]:
                                        if os.path.exists(p):
                                            os.remove(p)
                                    if os.path.exists(output_path):
                                        return output_path, "video"
            except Exception:
                continue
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
                                    with open(target_file, "wb") as f:
                                        f.write(await v_resp.read())
                                    if os.path.exists(target_file):
                                        return target_file, "photo" if target_file.endswith(".jpg") else "video"
            except Exception:
                pass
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
                                    with open(target_file, "wb") as f:
                                        f.write(await v_resp.read())
                                    if os.path.exists(target_file):
                                        return target_file, "photo" if target_file.endswith(".jpg") else "video"
            except Exception:
                continue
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
                                with open(output_path, "wb") as f:
                                    f.write(await vid_resp.read())
                                return True
        except Exception:
            pass
    return False


async def download_telegram_story(user_id: int, url: str, output_path: str) -> tuple[Optional[str], str]:
    match = re.search(r't\.me/([a-zA-Z0-9_]+)/s/(\d+)', url) or re.search(r't\.me/c/(\d+)/s/(\d+)', url)
    if not match:
        return None, ""
    client, should_disconnect = await get_parser_client(user_id)
    if not client:
        return None, ""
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
    except Exception:
        pass
    finally:
        if should_disconnect:
            try:
                await client.disconnect()
            except Exception:
                pass
    return None, ""


@dp.callback_query(F.data.startswith("yt_dl:"))
async def process_youtube_download_choice(callback: types.CallbackQuery):
    await callback.answer()
    parts = callback.data.split(":")
    if len(parts) != 3:
        return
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
            await status_msg.edit_text("Не удалось скачать видео с YouTube. Проверьте cookies.txt / прокси.", parse_mode="HTML")
    except Exception as e:
        await status_msg.edit_text(f"Ошибка: {e}")
    finally:
        action_task.cancel()
        for path in [output_template.replace("%(id)s.%(ext)s", ""), downloaded_file, final_file]:
            if path and os.path.exists(path):
                try:
                    os.remove(path)
                except Exception:
                    pass


@dp.message(StateFilter(None), F.text)
async def handle_video_download_links(message: types.Message):
    video_url = extract_supported_video_url(message.text)
    if not video_url:
        return
    try:
        if not await check_access(message):
            return
    except Exception:
        pass
    url_lower = video_url.lower()
    is_youtube = any(x in url_lower for x in ["youtube.com", "youtu.be"])
    if is_youtube:
        req_key = f"yt_{message.from_user.id}_{int(datetime.now().timestamp())}"
        yt_pending_requests[req_key] = video_url
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="1080p", callback_data=f"yt_dl:{req_key}:1080"), InlineKeyboardButton(text="720p", callback_data=f"yt_dl:{req_key}:720")],
            [InlineKeyboardButton(text="480p", callback_data=f"yt_dl:{req_key}:480"), InlineKeyboardButton(text="360p", callback_data=f"yt_dl:{req_key}:360")],
            [InlineKeyboardButton(text="MP3 (Аудио)", callback_data=f"yt_dl:{req_key}:audio")],
            [InlineKeyboardButton(text="Отмена", callback_data="menu:close")],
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
                try:
                    os.remove(path)
                except Exception:
                    pass


# =========================================================
# ЗАПУСК
# =========================================================

async def main():
    vk_cookies_env = os.getenv("VK_COOKIES", "")
    if vk_cookies_env and not os.path.exists("vk_cookies.txt"):
        try:
            with open("vk_cookies.txt", "w", encoding="utf-8") as f:
                f.write(vk_cookies_env)
        except Exception:
            pass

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
