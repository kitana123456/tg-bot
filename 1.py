import asyncio
import html
import json
import os
import re
import random
import sqlite3
import aiohttp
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

from telethon import TelegramClient
from telethon.tl.functions.channels import JoinChannelRequest, GetFullChannelRequest, InviteToChannelRequest
from telethon.tl.functions.messages import (
    ImportChatInviteRequest, CheckChatInviteRequest, AddChatUserRequest,
    GetCommonChatsRequest, SearchGlobalRequest
)
from telethon.tl.functions.contacts import (
    ImportContactsRequest, DeleteContactsRequest, GetContactsRequest, 
    AddContactRequest, ResolveUsernameRequest, ResetSavedRequest,
    SearchRequest as SearchContactsRequest
)
from telethon.tl.functions.users import GetUsersRequest
from telethon.tl.functions.folders import EditPeerFoldersRequest
from telethon.tl.functions.account import UpdateProfileRequest, UpdateUsernameRequest
from telethon.tl.functions.photos import UploadProfilePhotoRequest
from telethon.tl.types import InputPhoneContact, InputFolderPeer, User, PeerUser, InputUser, Channel, InputPeerEmpty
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

MAX_ACCOUNTS_PER_USER = 50

if not BOT_TOKEN or not API_ID or not API_HASH or not ADMIN_ID:
    raise ValueError("Проверьте BOT_TOKEN, API_ID, API_HASH и ADMIN_ID в Variables!")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

DB_PATH = os.getenv("DB_PATH", "accounts.db")
TEMP_PHOTOS_DIR = os.getenv("TEMP_PHOTOS_DIR", "temp_photos")
BOT_USERNAME = ""

if os.path.dirname(DB_PATH):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
os.makedirs(TEMP_PHOTOS_DIR, exist_ok=True)

active_mailing_tasks: Dict[int, bool] = {}
active_inviting_tasks: Dict[int, bool] = {}
media_lock = asyncio.Lock()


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


def parse_proxy(proxy_str: Optional[str]) -> Optional[tuple]:
    if not proxy_str or not proxy_str.strip():
        return None

    proxy_str = proxy_str.strip()
    pattern = r'^(socks5|socks4|http)://(?:([^:@]+):([^:@]+)@)?([^:@]+):(\d+)$'
    match = re.match(pattern, proxy_str, re.IGNORECASE)

    if not match:
        return None

    proto, user, password, ip, port = match.groups()
    return (proto.lower(), ip, int(port), True, user or None, password or None)


def get_random_proxy() -> Optional[tuple]:
    if PROXIES_RAW_ENV:
        lines = [line.strip() for line in PROXIES_RAW_ENV.splitlines() if line.strip() and not line.startswith("#")]
        if lines:
            return parse_proxy(random.choice(lines))

    proxy_file = "proxies.txt"
    if os.path.exists(proxy_file):
        try:
            with open(proxy_file, "r", encoding="utf-8") as f:
                lines = [line.strip() for line in f if line.strip() and not line.startswith("#")]
            if lines:
                return parse_proxy(random.choice(lines))
        except Exception:
            pass

    if DEFAULT_PROXY_ENV:
        return parse_proxy(DEFAULT_PROXY_ENV)

    return None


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
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS indexed_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT,
                chat_title TEXT,
                msg_link TEXT NOT NULL,
                msg_text TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        cursor.execute("PRAGMA table_info(user_accounts)")
        acc_cols = [c[1] for c in cursor.fetchall()]
        if 'status_emoji' not in acc_cols:
            cursor.execute("ALTER TABLE user_accounts ADD COLUMN status_emoji TEXT DEFAULT '[OK]'")

        conn.commit()


def save_indexed_message(user_id: int, username: str, chat_title: str, msg_link: str, msg_text: str):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO indexed_messages (user_id, username, chat_title, msg_link, msg_text)
            VALUES (?, ?, ?, ?, ?)
        """, (user_id, username.lower() if username else "", chat_title, msg_link, msg_text))
        conn.commit()


def search_user_messages_in_db(target_user_id: int, target_username: str) -> list:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        clean_un = target_username.lstrip("@").lower() if target_username else ""
        cursor.execute("""
            SELECT chat_title, msg_link, created_at, msg_text
            FROM indexed_messages
            WHERE user_id = ? OR (username = ? AND username != '')
            ORDER BY id DESC
            LIMIT 300
        """, (target_user_id, clean_un))
        rows = cursor.fetchall()
        
        results = []
        for row in rows:
            results.append({
                'chat_title': row[0],
                'msg_link': row[1],
                'date': row[2],
                'text': row[3]
            })
        return results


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
        cursor.execute(
            "UPDATE user_accounts SET last_mailed_at = CURRENT_TIMESTAMP WHERE id = ?",
            (acc_id,)
        )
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
            cursor.execute(
                "SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username, status_emoji FROM user_accounts ORDER BY id DESC"
            )
        else:
            cursor.execute(
                "SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username, status_emoji FROM user_accounts WHERE owner_id = ? ORDER BY id DESC",
                (owner_id,)
            )
        return cursor.fetchall()


def get_account_by_id(acc_id: int, owner_id: int):
    if acc_id == 0 and SYSTEM_SESSION_ENV:
        return (0, "Системный аккаунт", SYSTEM_SESSION_ENV, None, "System", "Account", "", "[OK]")

    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        if owner_id == ADMIN_ID:
            cursor.execute(
                "SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username, status_emoji FROM user_accounts WHERE id = ?",
                (acc_id,)
            )
        else:
            cursor.execute(
                "SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username, status_emoji FROM user_accounts WHERE id = ? AND owner_id = ?",
                (acc_id, owner_id)
            )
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


# =========================================================
# МТПРОТО КЛИЕНТ
# =========================================================

async def get_parser_client(owner_id: int):
    if SYSTEM_SESSION_ENV:
        client = TelegramClient(StringSession(SYSTEM_SESSION_ENV), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
        try:
            await client.connect()
        except Exception:
            client = TelegramClient(StringSession(SYSTEM_SESSION_ENV), API_ID, API_HASH, proxy=None, timeout=10, connection_retries=2)
            try:
                await client.connect()
            except Exception:
                client = None

        if client:
            try:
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
        except Exception:
            client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=None, timeout=10, connection_retries=2)
            try:
                await client.connect()
            except Exception:
                continue

        try:
            if await client.is_user_authorized():
                me = await client.get_me()
                if me and not getattr(me, 'bot', False):
                    return client, True
            await client.disconnect()
        except Exception:
            pass

    return None, False


# =========================================================
# ВКОНТАКТЕ ПАРСЕР
# =========================================================

def extract_vk_candidates(target_raw: str) -> List[str]:
    s = target_raw.strip()

    q_match = re.search(r'[?&](?:id|uid|sel|peer|gid)=([0-9]+)', s, re.IGNORECASE)
    if q_match:
        uid = q_match.group(1)
        return [uid, f"id{uid}"]

    m_match = re.search(r'(?:wall|photo|video|audio|album|story|clip|club|public|event)(-?[0-9]+)', s, re.IGNORECASE)
    if m_match:
        obj_id = m_match.group(1)
        if obj_id.startswith('-'):
            gid = obj_id.lstrip('-')
            return [f"club{gid}", f"public{gid}", gid]
        return [obj_id, f"id{obj_id}"]

    s = re.sub(r'^(?:[a-zA-Z0-9]+://)?(?:[a-zA-Z0-9-]+\.)*(?:vk\.com|vk\.ru|vk\.me|vkontakte\.ru)/', '', s, flags=re.IGNORECASE)
    s = s.lstrip('@').strip('/')
    s = s.split('?')[0].split('#')[0].strip()

    p_match = re.match(r'^(?:id|write|sel|fan|gifts|friends|wall|audios|videos|albums|tag|app|user)([0-9]+)$', s, re.IGNORECASE)
    if p_match:
        uid = p_match.group(1)
        return [uid, f"id{uid}"]

    g_match = re.match(r'^(?:club|public|group|event)([0-9]+)$', s, re.IGNORECASE)
    if g_match:
        gid = g_match.group(1)
        return [f"club{gid}", gid]

    if s.isdigit():
        return [s, f"id{s}"]

    if s:
        return [s]

    return []


async def fetch_vk_user_details_via_execute(session, token: str, user_ids_chunk: List[int]) -> List[dict]:
    code = f"""
    var ids = {json.dumps(user_ids_chunk)};
    var i = 0;
    var res = [];
    while (i < ids.length) {{
        var u = API.users.get({{"user_id": ids[i], "fields": "counters,can_write_private_message,last_seen,first_name,last_name,is_closed,can_access_closed"}});
        if (u.length > 0) {{
            res.push(u[0]);
        }}
        i = i + 1;
    }}
    return res;
    """
    params = {
        'code': code,
        'access_token': token,
        'v': '5.131'
    }
    try:
        async with session.post('https://api.vk.com/method/execute', data=params) as resp:
            data = await resp.json()
            return data.get('response', []) or []
    except Exception as e:
        print(f"Ошибка выполнения execute VK: {e}")
        return []


async def fetch_vk_friends(vk_token: str, target_raw: str) -> tuple[bool, str, Optional[dict]]:
    token = vk_token.strip().strip('"').strip("'") if vk_token else ""

    if not token:
        return False, "Не указан VK_TOKEN в настройках Variables на Railway.", None

    candidates = extract_vk_candidates(target_raw)
    if not candidates or not candidates[0]:
        return False, "Введен пустой запрос VK.", None

    async with aiohttp.ClientSession() as session:
        target_obj = None
        target_type = None
        last_api_error = None
        api_debug_logs = []

        for cand in candidates:
            params_u = {
                'user_ids': cand,
                'fields': 'last_name,first_name,deactivated,is_closed,can_access_closed',
                'access_token': token,
                'v': '5.131'
            }
            try:
                async with session.get('https://api.vk.com/method/users.get', params=params_u) as resp:
                    data = await resp.json()
                    api_debug_logs.append(f"users.get({cand}): {json.dumps(data, ensure_ascii=False)}")
                    if 'response' in data and isinstance(data['response'], list) and len(data['response']) > 0:
                        target_obj = data['response'][0]
                        target_type = 'user'
                        break
            except Exception as e:
                last_api_error = f"Ошибка сети: {e}"

            params_g = {
                'group_id': cand.replace('club', '').replace('public', '').replace('event', ''),
                'access_token': token,
                'v': '5.131'
            }
            try:
                async with session.get('https://api.vk.com/method/groups.getById', params=params_g) as resp:
                    data = await resp.json()
                    api_debug_logs.append(f"groups.getById({cand}): {json.dumps(data, ensure_ascii=False)}")
                    if 'response' in data and isinstance(data['response'], list) and len(data['response']) > 0:
                        target_obj = data['response'][0]
                        target_type = 'group'
                        break
            except Exception:
                pass

        if not target_obj:
            for cand in candidates:
                params_res = {'screen_name': cand, 'access_token': token, 'v': '5.131'}
                try:
                    async with session.get('https://api.vk.com/method/utils.resolveScreenName', params=params_res) as resp:
                        data = await resp.json()
                        api_debug_logs.append(f"resolveScreenName({cand}): {json.dumps(data, ensure_ascii=False)}")

                        if 'response' in data and isinstance(data['response'], dict):
                            obj = data['response']
                            obj_type = obj.get('type')
                            obj_id = str(obj.get('object_id'))

                            if obj_type == 'user':
                                params_u = {'user_ids': obj_id, 'fields': 'last_name,first_name,deactivated,is_closed,can_access_closed', 'access_token': token, 'v': '5.131'}
                                async with session.get('https://api.vk.com/method/users.get', params=params_u) as resp_u:
                                    data_u = await resp_u.json()
                                    res_list = data_u.get('response', [])
                                    if res_list:
                                        target_obj = res_list[0]
                                        target_type = 'user'
                                        break
                            elif obj_type in ['group', 'page', 'event']:
                                params_g = {'group_id': obj_id, 'access_token': token, 'v': '5.131'}
                                async with session.get('https://api.vk.com/method/groups.getById', params=params_g) as resp_g:
                                    data_g = await resp_g.json()
                                    res_list = data_g.get('response', [])
                                    if res_list:
                                        target_obj = res_list[0]
                                        target_type = 'group'
                                        break
                except Exception as e:
                    last_api_error = f"Ошибка сети: {e}"

        if not target_obj:
            debug_str = "\n".join(api_debug_logs[:3])
            if last_api_error:
                return False, f"Ошибка от VK API: {last_api_error}.\n\n<b>Лог ответов VK:</b>\n<code>{html.escape(debug_str)}</code>", None
            return False, f"Объект VK по запросу '{target_raw}' не найден.\n\n<b>Ответ от VK API:</b>\n<code>{html.escape(debug_str)}</code>", None

        friend_ids = []
        target_name = ""
        target_id = target_obj.get('id')
        target_last_name_lower = ""

        if target_type == 'user':
            if 'deactivated' in target_obj:
                return False, f"Пользователь VK (ID {target_id}) заблокирован или удален.", None

            target_first_name = target_obj.get('first_name', '')
            target_last_name = target_obj.get('last_name', '')
            target_name = f"{target_first_name} {target_last_name}".strip()
            target_last_name_lower = target_last_name.strip().lower()

            params_friends = {'user_id': target_id, 'access_token': token, 'v': '5.131'}
            async with session.get('https://api.vk.com/method/friends.get', params=params_friends) as resp:
                data = await resp.json()
                
                if 'error' in data:
                    err = data['error']
                    code = err.get('error_code')
                    msg = err.get('error_msg')

                    if code in [15, 30]:
                        params_mutual = {'target_uid': target_id, 'access_token': token, 'v': '5.131'}
                        async with session.get('https://api.vk.com/method/friends.getMutual', params=params_mutual) as resp_m:
                            data_m = await resp_m.json()
                            if 'response' in data_m and isinstance(data_m['response'], list) and len(data_m['response']) > 0:
                                friend_ids = data_m['response']
                            else:
                                return False, (
                                    f"Профиль пользователя {target_name} (ID {target_id}) закрыт настройками приватности VK.\n\n"
                                    f"Чтобы спарсить друзей закрытого профиля, используемый VK_TOKEN должен принадлежать аккаунту, который находится в друзьях у этого пользователя."
                                ), None
                    elif code in [5, 28]:
                        return False, "Ошибка авторизации VK_TOKEN. Нужен Пользовательский токен (User Access Token) VK с правами 'friends'.", None
                    else:
                        return False, f"Ошибка VK API ({code}): {msg}", None
                else:
                    friends_response = data.get('response', {})
                    friend_ids = friends_response.get('items', []) if isinstance(friends_response, dict) else []

        elif target_type == 'group':
            target_name = target_obj.get('name', f"Группа {target_id}")
            offset = 0
            count = 1000
            while len(friend_ids) < 10000:
                params_members = {
                    'group_id': target_id,
                    'offset': offset,
                    'count': count,
                    'access_token': token,
                    'v': '5.131'
                }
                async with session.get('https://api.vk.com/method/groups.getMembers', params=params_members) as resp:
                    data = await resp.json()
                    if 'error' in data:
                        err = data['error']
                        code = err.get('error_code')
                        if code in [15, 30]:
                            return False, f"Сообщество VK (ID {target_id}) является закрытым. Ваш токен не имеет доступа к просмотру участников.", None
                        break
                    
                    items = data.get('response', {}).get('items', [])
                    if not items:
                        break
                    friend_ids.extend(items)
                    offset += count
                    if len(items) < count:
                        break

        if not friend_ids:
            return False, f"У объекта '{target_name}' (ID {target_id}) нет участников/друзей или список скрыт.", None

        friends_data = []
        chunk_size = 25
        
        for i in range(0, min(len(friend_ids), 5000), chunk_size * 3):
            sub_chunks = [friend_ids[j:j + chunk_size] for j in range(i, min(i + chunk_size * 3, len(friend_ids)), chunk_size)]
            tasks = [fetch_vk_user_details_via_execute(session, token, sub_c) for sub_c in sub_chunks]
            
            results = await asyncio.gather(*tasks)
            for res_item in results:
                if isinstance(res_item, list):
                    friends_data.extend(res_item)
            
            await asyncio.sleep(0.2)

    now_ts = datetime.now().timestamp()

    all_items = []
    for f in friends_data:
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

        all_items.append({
            'id': f_id,
            'url': url,
            'name': full_name,
            'friends_cnt': friends_cnt,
            'pms_open': pms_open,
            'is_recent_online': is_recent_online,
            'last_name': last_name
        })

    max_url_len = max([len(x['url']) for x in all_items], default=25)
    max_name_len = max([len(x['name']) for x in all_items], default=20)

    recent_online = []
    open_pms = []
    closed_pms = []
    same_surname = []

    seen_ids = set()

    for x in all_items:
        if x['is_recent_online']:
            recent_online.append(x)
            seen_ids.add(x['id'])

    for x in all_items:
        if x['id'] not in seen_ids:
            if x['pms_open']:
                open_pms.append(x)
            else:
                closed_pms.append(x)

        if target_last_name_lower and x['last_name'].lower() == target_last_name_lower:
            same_surname.append(x)

    recent_online.sort(key=lambda x: x['friends_cnt'])
    open_pms.sort(key=lambda x: x['friends_cnt'])
    closed_pms.sort(key=lambda x: x['friends_cnt'])
    same_surname.sort(key=lambda x: x['friends_cnt'])

    header_link = f"https://vk.com/id{target_id}" if target_type == 'user' else f"https://vk.com/club{target_id}"
    lines = [f"{target_name} {header_link}\n"]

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

    if same_surname:
        lines.append("\nОднофамильцы:")
        for x in same_surname:
            lines.append(f"{x['url']:<{max_url_len}} | {x['name']:<{max_name_len}} | {x['friends_cnt']} |")

    stats = {
        'target_name': target_name,
        'target_id': target_id,
        'target_type': target_type,
        'total': len(friends_data),
        'recent_open': len(recent_online),
        'open_pms': len(open_pms),
        'closed_pms': len(closed_pms),
        'same_surname': len(same_surname)
    }

    return True, "\n".join(lines), stats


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


class FunStatSearchSG(StatesGroup):
    waiting_for_target_user = State()


# =========================================================
# ИИ-АВТОПИЛОТ ДЛЯ SPAMBOT И КАПЧИ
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

    perm_keywords = [
        "dura lex", "не будут сняты", "permanent", "навсегда", 
        "cannot be removed", "не подлежит разблокировке", "dura lex, sed lex"
    ]
    if any(kw in text_lower for kw in perm_keywords):
        return "Спам-блок (Навсегда)"

    ru_match = re.search(r'до\s+([0-9]{1,2}\s+[а-яА-Яa-zA-Z]+(?:\s+[0-9]{4})?(?:[^\.\n,\n]*?)(?:utc|г\.?|года)?)', text, re.IGNORECASE)
    if ru_match:
        date_str = ru_match.group(1).strip()
        return f"Спам-блок (до {date_str})"

    en_match = re.search(r'until\s+([0-9]{1,2}\s+[a-zA-A]+(?:\s+[0-9]{4})?(?:[^\.\n,\n]*?)(?:utc)?)', text, re.IGNORECASE)
    if en_match:
        date_str = en_match.group(1).strip()
        return f"Спам-блок (до {date_str})"

    return "Спам-блок"


def generate_human_appeal_text() -> str:
    greetings = [
        "Здравствуйте, служба поддержки Telegram!",
        "Добрый день!",
        "Здравствуйте!",
        "Приветствую поддержку Telegram!"
    ]
    statements = [
        "Мой аккаунт был ограничен по ошибке.",
        "Похоже, ограничения были наложены ошибочно.",
        "Произошла ошибка при автоматической блокировке аккаунта.",
        "Мой профиль попал под спам-блок случайно."
    ]
    explanations = [
        "Я использую Telegram только для личного общения и работы. Никакого спама или массовых рассылок не совершалось.",
        "Я никому не рассылал нежелательные сообщения и не нарушал правил платформы, переписывался только по делу.",
        "Никаких массовых сообщений или рекламы с этого аккаунта не отправлялось, система ошиблась.",
        "Я общался исключительно с друзьями и клиентами по делу, никакого спама незнакомцам не писал."
    ]
    requests = [
        "Пожалуйста, проверьте мой аккаунт и снимите ограничения. Заранее спасибо!",
        "Прошу пересмотреть решение и разблокировать отправку сообщений. Спасибо за помощь!",
        "Проверьте, пожалуйста, информацию и помогите восстановить полный доступ.",
        "Надеюсь на вашу помощь в снятии спам-блока. Заранее благодарю!"
    ]
    return f"{random.choice(greetings)} {random.choice(statements)} {random.choice(explanations)} {random.choice(requests)}"


async def check_account_full_status(session_str: str, acc_id: Optional[int] = None) -> tuple[str, str]:
    client = TelegramClient(
        StringSession(session_str), API_ID, API_HASH,
        proxy=get_random_proxy(),
        timeout=5, connection_retries=1
    )
    res_emoji, res_desc = "[ERR]", "Ошибка подключения"

    try:
        await client.connect()
    except Exception:
        client = TelegramClient(
            StringSession(session_str), API_ID, API_HASH,
            proxy=None,
            timeout=10, connection_retries=2
        )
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

                clean_phrases = ["свободен", "good news", "никаких ограничений", "no limits", "free as a bird", "ограничений нет", "не ограничен"]
                block_phrases = ["ограничен", "limited", "жалоб", "наложены ограничения", "пока не можете", "к сожалению", "dura lex"]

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
    clean_phrases = ["свободен", "good news", "никаких ограничений", "no limits", "ограничений нет", "не ограничен"]
    completion_phrases = [
        "заявка уже", "на рассмотрении", "уже отправлена", "reviewing", "pending", 
        "передана", "проверят", "спасибо", "принято", "наши сотрудники", "thank you",
        "будет рассмотрена", "рассмотрение"
    ]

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

                    if is_phase2 and any(kw in btn_txt for kw in ["done", "готово", "прошел", "подтвердил", "далее", "completed"]):
                        await resp.click(r_idx, c_idx)
                        resp = await conv.get_response()
                        clicked = True
                        break

                    elif any(kw in btn_txt for kw in ["ошибка", "mistake", "жалоба", "appeal", "это ошибка", "this is a mistake"]):
                        await resp.click(r_idx, c_idx)
                        resp = await conv.get_response()
                        clicked = True
                        break

                    elif any(kw in btn_txt for kw in ["нет", "no", "не делал", "never", "не писал"]):
                        await resp.click(r_idx, c_idx)
                        resp = await conv.get_response()
                        clicked = True
                        break

                    elif any(kw in btn_txt for kw in ["да", "yes", "уверен", "confirm", "согласен", "подтверждаю"]):
                        await resp.click(r_idx, c_idx)
                        resp = await conv.get_response()
                        clicked = True
                        break

                if clicked:
                    break

            if clicked:
                await asyncio.sleep(1.2)
                continue

        text_request_kw = ["напишите", "опишите", "почему", "reason", "details", "explain", "расскажите", "сообщение"]
        if any(kw in text_lower for kw in text_request_kw) or "ошибк" in text_lower or "проблем" in text_lower:
            appeal_msg = generate_human_appeal_text()
            await conv.send_message(appeal_msg)
            resp = await conv.get_response()
            await asyncio.sleep(1.2)
            continue
        else:
            appeal_msg = generate_human_appeal_text()
            await conv.send_message(appeal_msg)
            resp = await conv.get_response()
            await asyncio.sleep(1.2)
            break

    final_resp_text = resp.text[:350] if (resp and resp.text) else "Заявка отправлена."
    return 'completed', f"<b>Апелляция успешно подана и находится на рассмотрении!</b>\n\nОтвет SpamBot:\n<i>{html.escape(final_resp_text)}</i>", None


async def run_spambot_dialog_phase1(session_str: str) -> tuple[str, str, Optional[str]]:
    client = TelegramClient(
        StringSession(session_str), API_ID, API_HASH,
        proxy=get_random_proxy(),
        timeout=5, connection_retries=1
    )
    try:
        await client.connect()
    except Exception:
        client = TelegramClient(
            StringSession(session_str), API_ID, API_HASH,
            proxy=None,
            timeout=10, connection_retries=2
        )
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
    client = TelegramClient(
        StringSession(session_str), API_ID, API_HASH,
        proxy=get_random_proxy(),
        timeout=5, connection_retries=1
    )
    try:
        await client.connect()
    except Exception:
        client = TelegramClient(
            StringSession(session_str), API_ID, API_HASH,
            proxy=None,
            timeout=10, connection_retries=2
        )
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
        return False, f"Ошибка при продолжении диалога: {html.escape(str(e))}"
    finally:
        await client.disconnect()


# =========================================================
# ГЛАВНАЯ ИНЛАЙН-ПАНЕЛЬ
# =========================================================

def main_inline_keyboard(user_id: int = 0) -> InlineKeyboardMarkup:
    kb = [
        [
            InlineKeyboardButton(text="Собрать комментарии", callback_data="menu:comments"),
            InlineKeyboardButton(text="Поиск по номерам", callback_data="menu:phones")
        ],
        [
            InlineKeyboardButton(text="Собрать друзей/подписчиков VK", callback_data="menu:vk_friends"),
            InlineKeyboardButton(text="Инвайтинг в Канал/Группу", callback_data="menu:inviting")
        ],
        [
            InlineKeyboardButton(text="Найти сообщения юзера (FunStat)", callback_data="menu:search_user_history"),
            InlineKeyboardButton(text="Рассылка", callback_data="menu:mailing")
        ],
        [
            InlineKeyboardButton(text="Управление профилями", callback_data="menu:profiles"),
            InlineKeyboardButton(text="Мои аккаунты", callback_data="menu:accounts")
        ],
        [
            InlineKeyboardButton(text="Добавить аккаунт", callback_data="menu:add_acc"),
            InlineKeyboardButton(text="Чекер аккаунтов", callback_data="menu:checker")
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


# =========================================================
# START И ОБРАБОТКА МЕНЮ
# =========================================================

@dp.message(CommandStart())
@dp.message(Command("menu"))
async def start_cmd(message: types.Message, state: FSMContext):
    await state.clear()
    user_id = message.from_user.id
    status = get_user_access_status(user_id)

    rm_msg = await message.answer("...", reply_markup=types.ReplyKeyboardRemove())
    await rm_msg.delete()

    if status == "approved":
        await message.answer(
            "<b>Главная панель управления:</b>\n\n"
            "<i>Вы можете закрепить это сообщение в чате. При кликах на функции будут создаваться новые сообщения снизу.</i>",
            reply_markup=main_inline_keyboard(user_id),
            parse_mode="HTML"
        )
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
    if callback.from_user.id != ADMIN_ID:
        return
    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "approved")
    await callback.message.edit_text(f"Доступ разрешен <code>{target_user_id}</code>", parse_mode="HTML")
    try:
        await bot.send_message(target_user_id, "<b>Доступ разрешен!</b>", reply_markup=main_inline_keyboard(target_user_id), parse_mode="HTML")
    except Exception:
        pass


@dp.callback_query(F.data.startswith("adm_den:"))
async def deny_user_callback(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "denied")
    await callback.message.edit_text(f"Доступ запрещен <code>{target_user_id}</code>", parse_mode="HTML")


@dp.callback_query(F.data == "menu:admin")
async def admin_panel_callback(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if callback.from_user.id != ADMIN_ID:
        return
    users = get_all_managed_users()
    if not users:
        await callback.message.answer(
            "Список пользователей пуст.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
        )
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for uid, status in users:
        label = "Разрешен" if status == "approved" else ("Заблокирован" if status == "denied" else "Ожидает")
        kb.inline_keyboard.append([InlineKeyboardButton(text=f"ID {uid} ({label})", callback_data=f"adm_user:{uid}")])

    kb.inline_keyboard.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])
    await callback.message.answer("<b>Панель Администратора:</b>", reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("adm_user:"))
async def process_adm_user_manage(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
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
    if callback.from_user.id != ADMIN_ID:
        return
    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "denied")
    await callback.answer("Заблокирован", show_alert=True)
    await process_adm_user_manage(callback)


@dp.callback_query(F.data.startswith("adm_grant:"))
async def process_adm_grant(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "approved")
    await callback.answer("Разрешен", show_alert=True)
    await process_adm_user_manage(callback)


# =========================================================
# ВКОНТАКТЕ ХЕНДЛЕРЫ
# =========================================================

@dp.callback_query(F.data == "menu:vk_friends")
async def ask_vk_target(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return

    if not VK_TOKEN:
        await callback.message.answer(
            "Не указан VK_TOKEN.\nУкажите `VK_TOKEN` в настройках Variables на Railway.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
            parse_mode="Markdown"
        )
        return

    await state.set_state(VKFriendsSG.waiting_for_vk_target)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>Собрать друзей / подписчиков ВКонтакте:</b>\n\n"
        "Отправьте ссылку на профиль, группу/паблик VK, запись или ID:\n"
        "• <i>Пользователь:</i> <code>https://vk.com/id123456</code> или <code>pavel.durov</code>\n"
        "• <i>Группа/Паблик:</i> <code>https://vk.com/club123456</code> или <code>vk.com/public123</code>",
        reply_markup=kb,
        parse_mode="HTML"
    )


@dp.message(VKFriendsSG.waiting_for_vk_target, F.text)
async def process_vk_target(message: types.Message, state: FSMContext):
    target = message.text.strip()
    status_msg = await message.answer("Запрос данных из ВКонтакте...")
    await state.clear()

    ok, result, stats = await fetch_vk_friends(VK_TOKEN, target)
    if not ok:
        await status_msg.edit_text(f"{result}", parse_mode="HTML")
        return

    obj_type_str = "Профиль" if stats['target_type'] == 'user' else "Сообщество"
    link_prefix = "id" if stats['target_type'] == 'user' else "club"

    doc = BufferedInputFile(result.encode("utf-8"), filename=f"vk_parsed_{stats['target_id']}.txt")
    caption_text = (
        f"<b>Результаты парсинга VK:</b>\n\n"
        f"Тип: <b>{obj_type_str}</b>\n"
        f"Цель: <b>{html.escape(stats['target_name'])}</b> (https://vk.com/{link_prefix}{stats['target_id']})\n"
        f"- Всего собрано: <b>{stats['total']}</b>\n"
        f"- Онлайн (15 мин): <b>{stats['recent_open']}</b>\n"
        f"- С открытым ЛС: <b>{stats['open_pms']}</b>\n"
        f"- С закрытым ЛС: <b>{stats['closed_pms']}</b>"
    )

    if stats['same_surname'] > 0:
        caption_text += f"\n- Однофамильцы: <b>{stats['same_surname']}</b>"

    await message.answer_document(doc, caption=caption_text, parse_mode="HTML")
    try:
        await status_msg.delete()
    except Exception:
        pass


# =========================================================
# FUNSTAT МОДУЛЬ ПОИСКА И ДОСЬЕ (БЕЗ TXT И БЕЗ ЭМОДЗИ)
# =========================================================

def estimate_account_creation_date(user_id: int) -> str:
    if user_id < 100000000:
        return "2013 - 2015 г."
    elif user_id < 300000000:
        return "2015 - 2016 г."
    elif user_id < 600000000:
        return "2017 - 2018 г."
    elif user_id < 1000000000:
        return "2019 - 2020 г."
    elif user_id < 1500000000:
        return "2020 - 2021 г."
    elif user_id < 2000000000:
        return "2021 - 2022 г."
    elif user_id < 5000000000:
        return "2022 - 2024 г."
    else:
        return "2024 - 2026 г."


def render_funstat_profile_card(data: dict) -> tuple[str, InlineKeyboardMarkup]:
    target_name = data.get('target_name', 'Неизвестно')
    target_id = data.get('target_id', 0)
    target_username = data.get('target_username', 'Нет')
    results = data.get('search_results', [])
    chats_stats = data.get('chats_stats', {})
    reg_date = estimate_account_creation_date(target_id) if target_id > 0 else "Неизвестно"

    text_lines = [
        "<b>Досье пользователя (FunStat):</b>\n",
        f"Имя: <b>{html.escape(target_name)}</b>",
        f"ID: <code>{target_id}</code>",
        f"Юзернейм: {target_username}",
        f"Регистрация аккаунта: <b>{reg_date}</b>\n",
        "----------------------------------------",
        "<b>Статистика активности:</b>",
        f"Найдено сообщений: <b>{len(results)}</b>",
        f"Чатов с активностью: <b>{len(chats_stats)}</b>",
        "----------------------------------------",
        "Выберите действие в меню ниже:"
    ]

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Сообщения", callback_data="fs_view_msgs:0")],
        [InlineKeyboardButton(text="Список чатов", callback_data="fs_view_chats")],
        [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]
    ])

    return "\n".join(text_lines), kb


PAGE_SIZE = 3

def render_funstat_messages_page(data: dict, page: int) -> tuple[str, InlineKeyboardMarkup]:
    results = data.get('search_results', [])
    total_items = len(results)
    total_pages = (total_items + PAGE_SIZE - 1) // PAGE_SIZE
    if total_pages == 0:
        total_pages = 1

    start_idx = page * PAGE_SIZE
    end_idx = start_idx + PAGE_SIZE
    page_items = results[start_idx:end_idx]

    text_lines = [
        f"<b>Сообщения пользователя {html.escape(data.get('target_name', ''))}:</b>",
        f"Всего найдено: <b>{total_items}</b> | Страница: <b>{page + 1} из {total_pages}</b>\n",
        "----------------------------------------"
    ]

    for idx, item in enumerate(page_items, start=start_idx + 1):
        text_lines.append(f"<b>[{idx}] Чат: {html.escape(item['chat_title'])}</b>")
        text_lines.append(f"Дата: {item['date']}")
        text_lines.append(f"Текст: {html.escape(item['text'][:150])}")
        text_lines.append(f"Ссылка: <a href='{item['msg_link']}'>Перейти к сообщению</a>")
        text_lines.append("----------------------------------------")

    prev_page = page - 1 if page > 0 else total_pages - 1
    next_page = page + 1 if page < total_pages - 1 else 0

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="< Назад", callback_data=f"fs_view_msgs:{prev_page}"),
            InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="usr_nop"),
            InlineKeyboardButton(text="Вперед >", callback_data=f"fs_view_msgs:{next_page}")
        ],
        [InlineKeyboardButton(text="К досье", callback_data="fs_view_profile")],
        [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]
    ])

    return "\n".join(text_lines), kb


def render_funstat_chats_summary(data: dict) -> tuple[str, InlineKeyboardMarkup]:
    chats_stats = data.get('chats_stats', {})
    target_name = data.get('target_name', '')

    text_lines = [
        f"<b>Активность по чатам пользователя {html.escape(target_name)}:</b>\n",
        "----------------------------------------"
    ]

    top_chats = sorted(chats_stats.items(), key=lambda x: x[1], reverse=True)
    for chat_name, count in top_chats:
        text_lines.append(f"• {html.escape(chat_name)}: <b>{count}</b> сообщ.")

    text_lines.append("----------------------------------------")

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="К сообщениям", callback_data="fs_view_msgs:0")],
        [InlineKeyboardButton(text="К досье", callback_data="fs_view_profile")],
        [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]
    ])

    return "\n".join(text_lines), kb


@dp.callback_query(F.data == "menu:search_user_history")
async def ask_target_user_for_funstat(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return

    await state.set_state(FunStatSearchSG.waiting_for_target_user)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>Поиск пользователя (FunStat):</b>\n\n"
        "Введите @username или ID пользователя:\n"
        "Пример: <code>@durov</code> или <code>4783543</code>",
        reply_markup=kb,
        parse_mode="HTML"
    )


@dp.message(FunStatSearchSG.waiting_for_target_user, F.text)
async def process_funstat_search(message: types.Message, state: FSMContext):
    target_raw = message.text.strip()
    status_msg = await message.answer("Выполняется глобальный поиск по Telegram...")

    client, should_disconnect = await get_parser_client(message.from_user.id)
    if not client:
        await status_msg.edit_text("Ошибка: Нет подключенных аккаунтов. Добавьте аккаунт через главное меню.")
        await state.clear()
        return

    try:
        clean_target = target_raw.lstrip("@").strip()
        target_user = None

        try:
            if clean_target.isdigit():
                target_user = await client.get_entity(PeerUser(int(clean_target)))
            else:
                target_user = await client.get_entity(clean_target)
        except Exception:
            pass

        target_id = target_user.id if target_user else (int(clean_target) if clean_target.isdigit() else 0)
        target_name = f"{getattr(target_user, 'first_name', '') or ''} {getattr(target_user, 'last_name', '') or ''}".strip() if target_user else target_raw
        if not target_name:
            target_name = target_raw
        target_username = f"@{target_user.username}" if (target_user and getattr(target_user, 'username', None)) else f"@{clean_target}"

        found_messages = []
        chats_stats = {}
        seen_msg_keys = set()

        def add_found_message(chat_title, msg_link, dt_str, text_val):
            key = f"{msg_link}"
            if key not in seen_msg_keys:
                seen_msg_keys.add(key)
                item = {
                    'chat_title': chat_title,
                    'msg_link': msg_link,
                    'date': dt_str,
                    'text': text_val.replace("\n", " ")
                }
                found_messages.append(item)
                chats_stats[chat_title] = chats_stats.get(chat_title, 0) + 1
                if target_id > 0:
                    save_indexed_message(target_id, target_username, chat_title, msg_link, text_val)

        # 1. Поиск по сохраненной локальной базе SQLite
        db_msgs = search_user_messages_in_db(target_id, target_username)
        for m in db_msgs:
            add_found_message(m['chat_title'], m['msg_link'], m['date'], m['text'])

        # 2. ГЛОБАЛЬНЫЙ ПОИСК ПО ВСЕМУ TELEGRAM (iter_messages с entity=None)
        search_queries = [f"@{clean_target}", clean_target]
        if target_user and getattr(target_user, 'first_name', None):
            search_queries.append(target_user.first_name)

        for sq in search_queries:
            if not sq or len(sq) < 2:
                continue

            try:
                # entity=None задействует глобальный серверный поиск Telegram
                async for msg in client.iter_messages(None, search=sq, limit=100):
                    if not msg or not msg.text:
                        continue

                    chat_obj = msg.chat
                    if not chat_obj:
                        continue

                    chat_title = getattr(chat_obj, 'title', 'Публичный чат')
                    chat_un = getattr(chat_obj, 'username', None)

                    if chat_un:
                        msg_link = f"https://t.me/{chat_un}/{msg.id}"
                    else:
                        clean_cid = str(chat_obj.id).replace("-100", "")
                        msg_link = f"https://t.me/c/{clean_cid}/{msg.id}"

                    dt_str = msg.date.strftime("%d.%m.%Y %H:%M") if msg.date else "Неизвестно"
                    add_found_message(chat_title, msg_link, dt_str, msg.text)

            except Exception as e:
                print(f"Ошибка глобального поиска {sq}: {e}")

        # 3. Поиск по текущим диалогам аккаунта
        try:
            dialogs = await client.get_dialogs(limit=50)
            for d in dialogs:
                if d.is_group or d.is_channel:
                    try:
                        c_title = getattr(d.entity, 'title', 'Чат')
                        c_un = getattr(d.entity, 'username', None)

                        if target_user:
                            async for msg in client.iter_messages(d.entity, from_user=target_user, limit=30):
                                if not msg or not msg.text:
                                    continue

                                if c_un:
                                    msg_link = f"https://t.me/{c_un}/{msg.id}"
                                else:
                                    clean_cid = str(d.entity.id).replace("-100", "")
                                    msg_link = f"https://t.me/c/{clean_cid}/{msg.id}"

                                dt_str = msg.date.strftime("%d.%m.%Y %H:%M") if msg.date else "Неизвестно"
                                add_found_message(c_title, msg_link, dt_str, msg.text)
                    except Exception:
                        continue
        except Exception:
            pass

        if not found_messages:
            await status_msg.edit_text(
                f"Сообщений пользователя {html.escape(target_name)} ({target_username}) не найдено в глобальном поиске Telegram."
            )
            await state.clear()
            return

        session_data = {
            'search_results': found_messages,
            'chats_stats': chats_stats,
            'target_name': target_name,
            'target_id': target_id,
            'target_username': target_username,
            'current_page': 0
        }

        await state.update_data(**session_data)

        body_text, kb = render_funstat_profile_card(session_data)
        await status_msg.edit_text(body_text, reply_markup=kb, parse_mode="HTML")

    except Exception as e:
        await status_msg.edit_text(f"Ошибка поиска: {html.escape(str(e))}")
        await state.clear()
    finally:
        if should_disconnect and client:
            await client.disconnect()


@dp.callback_query(F.data == "fs_view_profile")
async def process_funstat_profile_view(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    data = await state.get_data()
    if not data.get('target_name'):
        await callback.message.edit_text("Сессия истекла. Запустите поиск снова.")
        return

    body_text, kb = render_funstat_profile_card(data)
    await callback.message.edit_text(body_text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("fs_view_msgs:"))
async def process_funstat_msgs_view(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    page = int(callback.data.split(":")[1])
    data = await state.get_data()

    if not data.get('search_results'):
        await callback.message.edit_text("Сообщения не найдены или сессия истекла.")
        return

    await state.update_data(current_page=page)
    body_text, kb = render_funstat_messages_page(data, page)
    await callback.message.edit_text(body_text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)


@dp.callback_query(F.data == "fs_view_chats")
async def process_funstat_chats_view(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    data = await state.get_data()

    if not data.get('chats_stats'):
        await callback.message.edit_text("Список чатов пуст или сессия истекла.")
        return

    body_text, kb = render_funstat_chats_summary(data)
    await callback.message.edit_text(body_text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data == "usr_nop")
async def process_usr_nop(callback: types.CallbackQuery):
    await callback.answer()


# =========================================================
# СПИСОК И УДАЛЕНИЕ РАССЫЛОК
# =========================================================

@dp.callback_query(F.data == "menu:mailings_list")
async def show_mailings_list_cmd(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return
    mailings = get_user_mailings(callback.from_user.id)
    if not mailings:
        await callback.message.answer(
            "Рассылок пока нет.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="Назад в Рассылки", callback_data="menu:mailing")],
                [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]
            ])
        )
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
        f"Текущий аккаунт: <code>{html.escape(phone)}</code>\n"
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
    await callback.message.edit_text(
        "История рассылок очищена.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    )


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
    if not await check_access(callback):
        return

    accounts = get_user_accounts(callback.from_user.id)
    if not accounts:
        await callback.message.answer(
            "Нет аккаунтов для проверки.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
        )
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
        if emoji == "[WARN]":
            has_yellow = True
        elif emoji == "[ERR]":
            has_red = True

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    if has_yellow:
        kb.inline_keyboard.append([InlineKeyboardButton(text="Апелляция для всех [WARN]", callback_data="appeal_all_yellow")])
    if has_red:
        kb.inline_keyboard.append([InlineKeyboardButton(text="Удалить невалид [ERR]", callback_data="clean_dead_accs")])

    kb.inline_keyboard.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])

    await status_msg.edit_text(
        "<b>Результаты проверки:</b>\n\n" + "\n".join(report_lines),
        reply_markup=kb,
        parse_mode="HTML"
    )


@dp.callback_query(F.data == "appeal_all_yellow")
async def appeal_all_yellow_callback(callback: types.CallbackQuery):
    if not await check_access(callback):
        return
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
        elif status == 'completed':
            report_lines.append(f"<code>{html.escape(disp)}</code>: {text}")
        elif status in ['clean', 'pending']:
            report_lines.append(f"<code>{html.escape(disp)}</code>: {text}")

    if not report_lines:
        await callback.message.edit_text(
            "Аккаунты со спам-блоком не найдены.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
        )
        return

    kb.inline_keyboard.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])

    await callback.message.edit_text(
        "<b>Результаты запуска ИИ-апелляций:</b>\n\n" + "\n\n".join(report_lines),
        reply_markup=kb,
        parse_mode="HTML",
        disable_web_page_preview=True
    )


@dp.callback_query(F.data == "clean_dead_accs")
async def clean_dead_accounts_callback(callback: types.CallbackQuery):
    if not await check_access(callback):
        return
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
    if not await check_access(callback):
        return

    count = count_user_accounts(callback.from_user.id)
    if count >= MAX_ACCOUNTS_PER_USER:
        await callback.message.answer(
            f"Лимит в {MAX_ACCOUNTS_PER_USER} аккаунтов достигнут.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
        )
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

        add_account_to_db(
            message.from_user.id, phone, final_session,
            first_name=getattr(me, 'first_name', '') or "",
            last_name=getattr(me, 'last_name', '') or "",
            username=getattr(me, 'username', '') or ""
        )

        set_user_access_status(message.from_user.id, "approved")
        if me and getattr(me, 'id', None):
            set_user_access_status(me.id, "approved")

        await state.clear()

        try:
            await status_msg.delete()
        except Exception:
            pass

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

        add_account_to_db(
            message.from_user.id, phone, final_session,
            first_name=getattr(me, 'first_name', '') or "",
            last_name=getattr(me, 'last_name', '') or "",
            username=getattr(me, 'username', '') or ""
        )

        set_user_access_status(message.from_user.id, "approved")
        if me and getattr(me, 'id', None):
            set_user_access_status(me.id, "approved")

        await state.clear()

        try:
            await status_msg.delete()
        except Exception:
            pass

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
# ПРОСМОТР И УПРАВЛЕНИЕ АККАУНТАМИ
# =========================================================

@dp.callback_query(F.data == "menu:accounts")
async def show_my_accounts_callback(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return
    await show_my_accounts(callback)


async def show_my_accounts(event: Union[types.Message, types.CallbackQuery]):
    if not await check_access(event):
        return

    user_id = event.from_user.id
    accounts = get_user_accounts(user_id)

    if isinstance(event, types.CallbackQuery):
        msg_func = event.message.answer
    else:
        msg_func = event.answer

    if not accounts:
        kb_empty = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
        await msg_func("У вас нет привязанных аккаунтов.", reply_markup=kb_empty)
        return

    target_msg = await msg_func("Загрузка аккаунтов...")

    async def get_acc_btn(acc):
        acc_id, phone, session_str, _, first_name, last_name, username, status_emoji = acc
        emoji = await get_account_status_emoji(session_str, acc_id=acc_id)
        refreshed = get_account_by_id(acc_id, user_id) or acc
        disp_name = format_account_display_name(phone, refreshed[4], refreshed[5], refreshed[6], emoji=emoji)
        return [InlineKeyboardButton(text=disp_name, callback_data=f"acc_info:{acc_id}")]

    buttons = await asyncio.gather(*[get_acc_btn(acc) for acc in accounts])
    buttons.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])
    kb = InlineKeyboardMarkup(inline_keyboard=list(buttons))

    await target_msg.edit_text(f"<b>Мои аккаунты ({len(accounts)}/{MAX_ACCOUNTS_PER_USER}):</b>", reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("acc_info:"))
async def process_account_info(callback: types.CallbackQuery):
    if not await check_access(callback):
        return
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
    if not await check_access(callback):
        return

    acc_id = int(callback.data.split(":")[1])
    acc_data = get_account_by_id(acc_id, callback.from_user.id)
    if not acc_data:
        await callback.answer("Аккаунт не найден", show_alert=True)
        return

    _, phone, session_str, _, _, _, _, _ = acc_data
    await callback.message.edit_text(
        f"Подключение к <code>{html.escape(phone)}</code> и проверка сообщений...",
        parse_mode="HTML"
    )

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
            await callback.message.edit_text("Сессия аккаунта недействительна.", parse_mode="HTML")
            return

        res = await fetch_telegram_login_code(client)
        if res:
            code, full_text = res
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="К аккаунту", callback_data=f"acc_info:{acc_id}")]])
            await callback.message.edit_text(
                f"<b>Код входа Telegram для {html.escape(phone)}:</b>\n\n"
                f"<code>{code}</code>\n\n"
                f"<b>Текст сообщения от Telegram:</b>\n<i>{html.escape(full_text)}</i>",
                reply_markup=kb,
                parse_mode="HTML"
            )
            return

        last_msg_id = None
        msgs = await client.get_messages(777000, limit=1)
        if msgs and msgs[0]:
            last_msg_id = msgs[0].id

        start_time = asyncio.get_event_loop().time()
        timeout = 120
        kb_cancel = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Отмена ожидания", callback_data=f"acc_info:{acc_id}")]])

        while (asyncio.get_event_loop().time() - start_time) < timeout:
            remaining = int(timeout - (asyncio.get_event_loop().time() - start_time))
            try:
                await callback.message.edit_text(
                    f"<b>Ожидание кода входа для {html.escape(phone)} ({remaining} сек)...</b>\n\n"
                    f"Запросите код входа на другом устройстве прямо сейчас.\n"
                    f"Как только Telegram пришлёт код, бот сразу выведет его сюда.",
                    reply_markup=kb_cancel,
                    parse_mode="HTML"
                )
            except Exception:
                pass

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
                            f"<b>КОД ПОЛУЧЕН</b>\n\n"
                            f"Код входа для <code>{html.escape(phone)}</code>:\n"
                            f"<code>{code}</code>\n\n"
                            f"<b>Сообщение от Telegram:</b>\n<i>{html.escape(latest_m.text)}</i>",
                            reply_markup=kb_done,
                            parse_mode="HTML"
                        )
                        return

        kb_timeout = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Попробовать снова", callback_data=f"get_code:{acc_id}")],
            [InlineKeyboardButton(text="К аккаунту", callback_data=f"acc_info:{acc_id}")]
        ])
        await callback.message.edit_text(
            f"<b>Время ожидания истекло (120 сек).</b>\nКод от Telegram не поступал. Попробуйте запросить код заново.",
            reply_markup=kb_timeout,
            parse_mode="HTML"
        )

    except Exception as e:
        await callback.message.edit_text(f"Ошибка: <code>{html.escape(str(e))}</code>", parse_mode="HTML")
    finally:
        await client.disconnect()


@dp.callback_query(F.data.startswith("acc_appeal:"))
async def process_account_appeal(callback: types.CallbackQuery):
    if not await check_access(callback):
        return
    acc_id = int(callback.data.split(":")[1])
    acc_data = get_account_by_id(acc_id, callback.from_user.id)
    if not acc_data:
        return

    await callback.message.edit_text("ИИ ведение диалога с @SpamBot...")
    status, text, verification_url = await run_spambot_dialog_phase1(acc_data[2])

    if status == 'needs_verification' and verification_url:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Пройти капчу в браузере", url=verification_url)],
            [InlineKeyboardButton(text="Я прошёл капчу", callback_data=f"finish_appeal:{acc_id}")],
            [InlineKeyboardButton(text="К аккаунту", callback_data=f"acc_info:{acc_id}")]
        ])
        await callback.message.edit_text(
            f"<b>Требуется прохождение веб-капчи:</b>\n\n"
            f" <a href=\"{verification_url}\"><b>[ ССЫЛКА НА ПРОХОЖДЕНИЕ КАПЧИ ]</b></a>\n\n"
            f"<i>Пройдите капчу по кнопке ниже и нажмите «Я прошёл капчу».</i>",
            reply_markup=kb,
            parse_mode="HTML",
            disable_web_page_preview=True
        )
    else:
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Назад", callback_data=f"acc_info:{acc_id}")]])
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("finish_appeal:"))
async def process_finish_appeal(callback: types.CallbackQuery):
    if not await check_access(callback):
        return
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
    if not await check_access(callback):
        return
    acc_id = int(callback.data.split(":")[1])
    delete_account_from_db(acc_id, callback.from_user.id)
    await callback.answer("Удалено", show_alert=True)
    try:
        await callback.message.delete()
    except Exception:
        pass


# =========================================================
# МАССОВОЕ УПРАВЛЕНИЕ ПРОФИЛЯМИ (MASS PROFILE EDIT)
# =========================================================

@dp.callback_query(F.data == "menu:profiles")
async def mass_edit_start(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return

    accounts = get_user_accounts(callback.from_user.id)
    if not accounts:
        await callback.message.answer(
            "У вас нет привязанных аккаунтов.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
        )
        return

    await state.set_state(MassEditSG.selecting_scope)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"Для ВСЕХ аккаунтов ({len(accounts)} шт)", callback_data="mass_scope:all")]
    ])

    for acc in accounts:
        acc_id, phone, _, _, first_name, last_name, username, status_emoji = acc
        disp_name = format_account_display_name(phone, first_name, last_name, username, emoji=status_emoji)
        kb.inline_keyboard.append([InlineKeyboardButton(text=disp_name, callback_data=f"mass_scope:{acc_id}")])

    kb.inline_keyboard.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])

    await callback.message.answer(
        "<b>Управление профилями:</b>\n\n"
        "Выберите, к каким аккаунтам вы хотите применить изменения:",
        reply_markup=kb,
        parse_mode="HTML"
    )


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
    await callback.message.edit_text(
        f"<b>Цель: {scope_text}</b>\n\n"
        "Выберите действие:",
        reply_markup=kb,
        parse_mode="HTML"
    )


@dp.callback_query(MassEditSG.choosing_action, F.data.startswith("mass_action:"))
async def process_mass_action_choice(callback: types.CallbackQuery, state: FSMContext):
    action = callback.data.split(":")[1]

    if action == "names_bio":
        await state.set_state(MassEditSG.waiting_for_names_bio)
        await callback.message.edit_text(
            "<b>Введите Имя, Фамилию и Bio через разделитель | </b>\n\n"
            "<i>Поддерживается рандомизация Spintax `{...}`:</i>\n\n"
            "<b>Формат:</b>\n"
            "<code>Имя | Фамилия | Описание профиля (Bio)</code>\n\n"
            "<b>Пример ввода:</b>\n"
            "<code>{Алексей|Дмитрий|Максим} | {Иванов|Петров|Смирнов} | {Менеджер|Специалист} по связи: @my_channel</code>\n\n"
            "<i>(Если фамилию или bio менять не нужно, оставьте место пустым, например: <code>{Иван|Сергей} || </code>)</i>",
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
        await callback.message.edit_text(
            "<b>Отправьте фото для аватарок (от 1 до 20 шт):</b>\n"
            "Бот распределит фото между выбранными аккаунтами.\n\n"
            "Загружено: <b>0</b> шт.\n\n"
            "После отправки нажмите кнопку <b>«Запустить смену аватарок»</b>.",
            reply_markup=kb,
            parse_mode="HTML"
        )

    elif action == "usernames":
        await state.set_state(MassEditSG.waiting_for_usernames)
        await callback.message.edit_text(
            "<b>Задание юзернеймов:</b>\n\n"
            "<b>Вариант 1 (Список):</b> Введите список @usernames столбиком.\n"
            "<b>Вариант 2 (Генерация):</b> Введите префикс с ключевым словом <code>{rand}</code>, например:\n"
            "<code>crypto_lead_{rand}</code> — создаст юзернейм вида <code>crypto_lead_x8f9a2</code>\n\n"
            "Введите данные:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
            parse_mode="HTML"
        )

    elif action == "2fa":
        await state.set_state(MassEditSG.waiting_for_2fa)
        await callback.message.edit_text(
            "<b>Установка 2FA Пароля:</b>\n\n"
            "Введите новый пароль (и через знак <code>|</code> подсказку, если нужно):\n"
            "Пример: <code>MySecurePassword123! | Мой пароль</code>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
            parse_mode="HTML"
        )


@dp.message(MassEditSG.waiting_for_names_bio, F.text)
async def process_names_bio_input(message: types.Message, state: FSMContext):
    data = await state.get_data()
    scope = data.get("target_scope", "all")

    parts = [p.strip() for p in message.text.split("|")]
    fn_template = parts[0] if len(parts) > 0 else ""
    ln_template = parts[1] if len(parts) > 1 else ""
    bio_template = parts[2] if len(parts) > 2 else ""

    accounts = get_user_accounts(message.from_user.id) if scope == "all" else [get_account_by_id(int(scope), message.from_user.id)]
    accounts = [a for a in accounts if a]

    status_msg = await message.answer(f"Обновление профилей для <b>{len(accounts)}</b> аккаунтов...", parse_mode="HTML")
    success, failed = 0, 0

    for acc in accounts:
        acc_id, phone, session_str, _, _, _, _, _ = acc
        
        first_name = apply_spintax(fn_template) if fn_template else ""
        last_name = apply_spintax(ln_template) if ln_template else ""
        bio = apply_spintax(bio_template) if bio_template else ""

        client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
        try:
            await client.connect()
            if await client.is_user_authorized():
                await client(UpdateProfileRequest(
                    first_name=first_name or None,
                    last_name=last_name or None,
                    about=bio or None
                ))
                me = await client.get_me()
                update_account_profile_info(acc_id, me.first_name, me.last_name, me.username)
                success += 1
            else:
                update_account_status_in_db(acc_id, "[ERR]")
                failed += 1
        except Exception as e:
            print(f"Ошибка при обновлении профиля {phone}: {e}")
            failed += 1
        finally:
            await client.disconnect()

        await asyncio.sleep(1.5)

    await status_msg.edit_text(
        f"<b>Обновление профилей завершено!</b>\n\n"
        f"Успешно: <b>{success}</b>\n"
        f"Ошибки: <b>{failed}</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        parse_mode="HTML"
    )
    await state.clear()


@dp.message(MassEditSG.waiting_for_photos, F.photo)
async def collect_mass_avatars(message: types.Message, state: FSMContext):
    data = await state.get_data()
    photo_paths: List[str] = data.get("photo_paths", [])

    if len(photo_paths) >= 20:
        await message.answer("Достигнут лимит в 20 фотографий.")
        return

    photo = message.photo[-1]
    file_path = os.path.join(TEMP_PHOTOS_DIR, f"avatar_{message.from_user.id}_{len(photo_paths) + 1}.jpg")
    await bot.download(photo, destination=file_path)

    photo_paths.append(file_path)
    await state.update_data(photo_paths=photo_paths)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Запустить смену аватарок", callback_data="start_mass_avatars")],
        [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]
    ])

    await message.answer(f"Загружено аватарок: <b>{len(photo_paths)}</b> шт.", reply_markup=kb, parse_mode="HTML")


@dp.callback_query(MassEditSG.waiting_for_photos, F.data == "start_mass_avatars")
async def run_mass_avatars_upload(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    photo_paths: List[str] = data.get("photo_paths", [])
    scope = data.get("target_scope", "all")

    if not photo_paths:
        await callback.answer("Загрузите хотя бы 1 фото!", show_alert=True)
        return

    accounts = get_user_accounts(callback.from_user.id) if scope == "all" else [get_account_by_id(int(scope), callback.from_user.id)]
    accounts = [a for a in accounts if a]

    await callback.message.edit_text(f"Загрузка аватарок на <b>{len(accounts)}</b> аккаунтов...", parse_mode="HTML")
    success, failed = 0, 0

    for acc in accounts:
        acc_id, phone, session_str, _, _, _, _, _ = acc
        chosen_photo = random.choice(photo_paths)

        client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
        try:
            await client.connect()
            if await client.is_user_authorized():
                file = await client.upload_file(chosen_photo)
                await client(UploadProfilePhotoRequest(file=file))
                success += 1
            else:
                update_account_status_in_db(acc_id, "[ERR]")
                failed += 1
        except Exception as e:
            print(f"Ошибка при загрузке аватарки {phone}: {e}")
            failed += 1
        finally:
            await client.disconnect()

        await asyncio.sleep(2.0)

    for p in photo_paths:
        if os.path.exists(p):
            try: os.remove(p)
            except Exception: pass

    await callback.message.edit_text(
        f"<b>Смена аватарок завершена!</b>\n\n"
        f"Успешно: <b>{success}</b>\n"
        f"Ошибки: <b>{failed}</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        parse_mode="HTML"
    )
    await state.clear()


@dp.message(MassEditSG.waiting_for_usernames, F.text)
async def process_usernames_input(message: types.Message, state: FSMContext):
    data = await state.get_data()
    scope = data.get("target_scope", "all")
    text = message.text.strip()

    accounts = get_user_accounts(message.from_user.id) if scope == "all" else [get_account_by_id(int(scope), message.from_user.id)]
    accounts = [a for a in accounts if a]

    status_msg = await message.answer(f"Установка юзернеймов для <b>{len(accounts)}</b> аккаунтов...", parse_mode="HTML")
    success, failed = 0, 0

    is_pattern = "{rand}" in text
    usernames_list = [u.strip().lstrip("@") for u in text.split("\n") if u.strip()]

    for idx, acc in enumerate(accounts):
        acc_id, phone, session_str, _, _, _, _, _ = acc

        if is_pattern:
            rand_suffix = "".join(random.choices("abcdefghijklmnopqrstuvwxyz0123456789", k=6))
            target_username = text.replace("{rand}", rand_suffix).strip().lstrip("@")
        elif idx < len(usernames_list):
            target_username = usernames_list[idx]
        else:
            failed += 1
            continue

        client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
        try:
            await client.connect()
            if await client.is_user_authorized():
                await client(UpdateUsernameRequest(username=target_username))
                me = await client.get_me()
                update_account_profile_info(acc_id, me.first_name, me.last_name, me.username)
                success += 1
            else:
                update_account_status_in_db(acc_id, "[ERR]")
                failed += 1
        except (UsernameOccupiedError, UsernameInvalidError):
            print(f"Юзернейм @{target_username} занят или некорректен.")
            failed += 1
        except Exception as e:
            print(f"Ошибка смены юзернейма {phone}: {e}")
            failed += 1
        finally:
            await client.disconnect()

        await asyncio.sleep(2.0)

    await status_msg.edit_text(
        f"<b>Установка юзернеймов завершена!</b>\n\n"
        f"Успешно: <b>{success}</b>\n"
        f"Ошибки / Занято: <b>{failed}</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        parse_mode="HTML"
    )
    await state.clear()


@dp.message(MassEditSG.waiting_for_2fa, F.text)
async def process_2fa_input(message: types.Message, state: FSMContext):
    data = await state.get_data()
    scope = data.get("target_scope", "all")

    parts = [p.strip() for p in message.text.split("|")]
    new_password = parts[0]
    hint = parts[1] if len(parts) > 1 else ""

    accounts = get_user_accounts(message.from_user.id) if scope == "all" else [get_account_by_id(int(scope), message.from_user.id)]
    accounts = [a for a in accounts if a]

    status_msg = await message.answer(f"Установка 2FA пароля для <b>{len(accounts)}</b> аккаунтов...", parse_mode="HTML")
    success, failed = 0, 0

    for acc in accounts:
        acc_id, phone, session_str, _, _, _, _, _ = acc

        client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
        try:
            await client.connect()
            if await client.is_user_authorized():
                await client.edit_2fa_password(new_password=new_password, hint=hint)
                success += 1
            else:
                update_account_status_in_db(acc_id, "[ERR]")
                failed += 1
        except Exception as e:
            print(f"Ошибка смены 2FA для {phone}: {e}")
            failed += 1
        finally:
            await client.disconnect()

        await asyncio.sleep(1.5)

    await status_msg.edit_text(
        f"<b>Настройка 2FA завершена!</b>\n\n"
        f"Пароль: <code>{html.escape(new_password)}</code>\n"
        f"Успешно: <b>{success}</b>\n"
        f"Ошибки: <b>{failed}</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        parse_mode="HTML"
    )
    await state.clear()


# =========================================================
# РАССЫЛКА
# =========================================================

@dp.callback_query(F.data == "menu:mailing")
async def start_mailing_flow(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Запустить рассылку", callback_data="mail_sub:new")],
        [InlineKeyboardButton(text="Список рассылок", callback_data="menu:mailings_list")],
        [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]
    ])
    await callback.message.answer(
        "<b>Раздел Рассылки:</b>\n\nВыберите нужное действие:",
        reply_markup=kb,
        parse_mode="HTML"
    )


@dp.callback_query(F.data == "mail_sub:new")
async def select_account_for_new_mail(callback: types.CallbackQuery, state: FSMContext):
    if not await check_access(callback):
        return

    accounts = get_user_accounts(callback.from_user.id)
    if not accounts:
        await callback.message.answer(
            "В системе нет доступных аккаунтов для рассылки.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="Назад в Рассылки", callback_data="menu:mailing")],
                [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]
            ])
        )
        return

    status_msg = await callback.message.answer("Загрузка аккаунтов...")

    async def get_btn(acc):
        acc_id, phone, session_str, last_mailed, first_name, last_name, username, status_emoji = acc
        emoji = await get_account_status_emoji(session_str, acc_id=acc_id)
        refreshed = get_account_by_id(acc_id, callback.from_user.id) or acc
        disp_name = format_account_display_name(phone, refreshed[4], refreshed[5], refreshed[6], emoji=emoji)
        return [InlineKeyboardButton(text=disp_name, callback_data=f"mail_acc:{acc_id}")]

    buttons = await asyncio.gather(*[get_btn(acc) for acc in accounts])
    buttons.append([InlineKeyboardButton(text="Назад в Рассылки", callback_data="menu:mailing")])
    buttons.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])
    kb = InlineKeyboardMarkup(inline_keyboard=list(buttons))

    await state.set_state(MailingSG.selecting_account)
    await status_msg.edit_text("<b>Выберите аккаунт для рассылки:</b>", reply_markup=kb, parse_mode="HTML")


@dp.callback_query(MailingSG.selecting_account, F.data.startswith("mail_acc:"))
async def select_account_for_mail(callback: types.CallbackQuery, state: FSMContext):
    acc_id = int(callback.data.split(":")[1])
    acc_data = get_account_by_id(acc_id, callback.from_user.id)

    if acc_data:
        emoji, desc = await check_account_full_status(acc_data[2], acc_id=acc_id)
        if emoji != "[OK]":
            await callback.answer(f"Внимание: Аккаунт имеет статус {desc}!", show_alert=True)

    await state.update_data(acc_id=acc_id)
    await state.set_state(MailingSG.selecting_mode)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Один аккаунт (Пауза при блоке)", callback_data="mail_mode:single")],
        [InlineKeyboardButton(text="Авто-Смена аккаунта при блоке", callback_data="mail_mode:rotate")]
    ])
    await callback.message.edit_text(
        "<b>Выберите режим рассылки:</b>\n\n"
        "• <b>Один аккаунт:</b> При получении спам-блока рассылка ставится на паузу, запускается ИИ-апелляция в SpamBot, и бот запрашивает дальнейшее действие.\n"
        "• <b>Авто-Смена:</b> При блоке аккаунт отправляется на снятие спам-блока, а рассылка автоматически продолжается с другого свободного аккаунта!",
        reply_markup=kb, parse_mode="HTML"
    )


@dp.callback_query(MailingSG.selecting_mode, F.data.startswith("mail_mode:"))
async def select_mailing_mode(callback: types.CallbackQuery, state: FSMContext):
    mode = callback.data.split(":")[1]
    auto_rotate = 1 if mode == "rotate" else 0
    await state.update_data(auto_rotate=auto_rotate)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Перейти к тексту", callback_data="mail_media_done")],
        [InlineKeyboardButton(text="Без медиа", callback_data="mail_media_skip")]
    ])

    prompt_msg = await callback.message.edit_text(
        "<b>Загрузка фото/видео (До 20 шт):</b>\nДобавлено: <b>0</b>\n\nОтправляйте медиафайлы или нажмите <b>«Перейти к тексту»</b>.",
        reply_markup=kb,
        parse_mode="HTML"
    )

    await state.update_data(media_msg_ids=[], prompt_msg_id=prompt_msg.message_id)
    await state.set_state(MailingSG.waiting_for_media)


@dp.message(MailingSG.waiting_for_media, F.photo | F.video | F.document | F.animation)
async def process_mailing_media(message: types.Message, state: FSMContext):
    async with media_lock:
        data = await state.get_data()
        media_msg_ids: List[int] = data.get("media_msg_ids", [])
        prompt_msg_id: Optional[int] = data.get("prompt_msg_id")

        if len(media_msg_ids) >= 20:
            return

        if message.message_id not in media_msg_ids:
            media_msg_ids.append(message.message_id)
            await state.update_data(media_msg_ids=media_msg_ids)

    await asyncio.sleep(0.6)

    data = await state.get_data()
    current_ids = data.get("media_msg_ids", [])
    count = len(current_ids)

    if prompt_msg_id:
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Перейти к тексту", callback_data="mail_media_done")]])
        try:
            await bot.edit_message_text(
                f"<b>Загрузка материалов:</b>\nДобавлено: <b>{count}</b> файлов\n\nОтправляйте ещё или нажмите кнопку.",
                chat_id=message.chat.id,
                message_id=prompt_msg_id,
                reply_markup=kb,
                parse_mode="HTML"
            )
        except Exception:
            pass


@dp.callback_query(MailingSG.waiting_for_media, F.data.in_({"mail_media_done", "mail_media_skip"}))
async def media_done_callback(callback: types.CallbackQuery, state: FSMContext):
    if callback.data == "mail_media_skip":
        await state.update_data(media_msg_ids=[])

    await state.set_state(MailingSG.waiting_for_text)
    await callback.message.edit_text(
        "<b>Введите текст сообщения:</b>\n\n"
        "<i>Поддерживается рандомизация (Spintax):</i>\n"
        "<code>{Привет|Здравствуйте|Добрый день}</code>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        parse_mode="HTML"
    )


@dp.message(MailingSG.waiting_for_text, F.text)
async def process_mailing_text(message: types.Message, state: FSMContext):
    await state.update_data(mail_text=message.text.strip())
    await state.set_state(MailingSG.waiting_for_targets)
    await message.answer(
        "<b>Отправьте список получателей столбиком (@username):</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        parse_mode="HTML"
    )


@dp.message(MailingSG.waiting_for_targets, F.text)
async def process_mailing_targets(message: types.Message, state: FSMContext):
    targets = [line.strip() if line.strip().startswith("@") else f"@{line.strip()}" for line in
               message.text.strip().split("\n") if line.strip()]
    targets = list(dict.fromkeys(targets))

    if not targets:
        await message.answer("Список пуст. Введите снова:")
        return

    data = await state.get_data()
    media_msg_ids = data.get("media_msg_ids", [])
    mail_text = data.get("mail_text", "")
    auto_rotate = data.get("auto_rotate", 0)

    await state.update_data(targets=targets)
    await state.set_state(MailingSG.confirm)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Начать рассылку", callback_data="start_mailing_now")],
        [InlineKeyboardButton(text="Отмена", callback_data="menu:close")]
    ])

    mode_str = "Авто-Смена аккаунта" if auto_rotate else "Один аккаунт"
    await message.answer(
        f"<b>Подтверждение рассылки:</b>\n"
        f"Режим: <b>{mode_str}</b>\n"
        f"Получателей: <b>{len(targets)}</b>\n"
        f"Медиафайлов: <b>{len(media_msg_ids)}</b>\n"
        f"Длина текста: <b>{len(mail_text)}</b> символов\n"
        f"<i>Авто-ротация стран/прокси: Каждые 5 сообщений!</i>",
        reply_markup=kb,
        parse_mode="HTML"
    )


async def run_background_mailing(mailing_id: int, user_id: int, acc_id: int):
    m_data = get_mailing_by_id(mailing_id, user_id)
    if not m_data:
        return

    _, _, status, total, success, failed, _, _, _, targets_json, current_index, media_ids_json, mail_text, auto_rotate = m_data
    targets = json.loads(targets_json) if targets_json else []
    media_msg_ids = json.loads(media_ids_json) if media_ids_json else []

    acc_data = get_account_by_id(acc_id, user_id)
    if not acc_data:
        finish_mailing_record(mailing_id, success, failed, 'error')
        return

    _, phone, session_str, _, first_name, last_name, username, _ = acc_data
    disp_name = format_account_display_name(phone, first_name, last_name, username)

    active_mailing_tasks[mailing_id] = True
    update_mailing_progress(mailing_id, success, failed, current_index, 'running', account_phone=phone)

    current_proxy = get_random_proxy()
    client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=current_proxy, timeout=10, connection_retries=2)

    try:
        await client.connect()
    except Exception:
        client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=None, timeout=10, connection_retries=2)
        try:
            await client.connect()
        except Exception:
            update_account_status_in_db(acc_id, "[ERR]")
            finish_mailing_record(mailing_id, success, failed, 'error')
            active_mailing_tasks.pop(mailing_id, None)
            return

    hit_spamblock = False
    was_cancelled = False
    sent_in_current_proxy_session = 0

    try:
        saved_media_file = None
        if media_msg_ids:
            me = await client.get_me()
            bot_handle = get_bot_handle()
            bot_peer = None
            if bot_handle:
                try:
                    bot_peer = await client.get_entity(bot_handle)
                    await client.send_message(bot_peer, '/start')
                    await asyncio.sleep(1.0)
                except Exception:
                    pass

            for msg_id in media_msg_ids:
                try:
                    await bot.copy_message(chat_id=me.id, from_chat_id=user_id, message_id=msg_id)
                    await asyncio.sleep(0.3)
                except Exception:
                    pass

            await asyncio.sleep(1.0)

            forwarded_telethon_msgs = []
            if bot_peer:
                try:
                    recent_msgs = await client.get_messages(bot_peer, limit=len(media_msg_ids))
                    for m in reversed(recent_msgs):
                        if m and m.media:
                            forwarded_telethon_msgs.append(m)
                except Exception:
                    pass

            if forwarded_telethon_msgs:
                try:
                    if len(forwarded_telethon_msgs) == 1:
                        saved_media_file = await client.send_file('me', file=forwarded_telethon_msgs[0])
                    else:
                        saved_media_file = await client.send_file('me', file=forwarded_telethon_msgs)
                except Exception:
                    pass

        while current_index < len(targets):
            if not active_mailing_tasks.get(mailing_id, True):
                was_cancelled = True
                break

            if sent_in_current_proxy_session >= 5:
                print(f"Выполнена ротация страны/прокси для {phone} (5 сообщений отправлено).")
                try:
                    await client.disconnect()
                except Exception:
                    pass
                
                new_proxy = get_random_proxy()
                client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=new_proxy, timeout=10, connection_retries=2)
                await client.connect()
                sent_in_current_proxy_session = 0

            target = targets[current_index]
            personalized_text = apply_spintax(mail_text)
            target_entity = None
            contact_added = False

            try:
                target_entity = await client.get_entity(target)

                try:
                    await client(AddContactRequest(
                        id=target_entity,
                        first_name="Contact",
                        last_name="",
                        phone=getattr(target_entity, 'phone', '') or '',
                        add_phone_privacy_exception=False
                    ))
                    contact_added = True
                except Exception:
                    pass

                if saved_media_file:
                    await client.send_file(target_entity, file=saved_media_file, caption=personalized_text)
                else:
                    await client.send_message(target_entity, personalized_text)

                try:
                    await client(EditPeerFoldersRequest(
                        folder_peers=[InputFolderPeer(peer=target_entity, folder_id=1)]
                    ))
                except Exception:
                    pass

                if contact_added:
                    try:
                        await client(DeleteContactsRequest(id=[target_entity.id]))
                    except Exception:
                        pass

                success += 1
                current_index += 1
                sent_in_current_proxy_session += 1
                update_mailing_progress(mailing_id, success, failed, current_index, 'running')

            except FloodWaitError as e:
                wait_time = e.seconds + 5
                print(f"FloodWait на {wait_time} сек. Ожидание...")
                await asyncio.sleep(wait_time)
                continue

            except (PeerFloodError, RPCError) as e:
                err_msg = str(e).upper()
                if isinstance(e, PeerFloodError) or "PEER_FLOOD" in err_msg or "USER_BANNED_IN_CHANNEL" in err_msg:
                    print(f"Срабатывание СПАМ-БЛОКА на аккаунте {phone}!")
                    hit_spamblock = True
                    update_account_status_in_db(acc_id, "[WARN]")
                    failed += 1
                    break
                else:
                    failed += 1
                    current_index += 1

            except Exception as e:
                print(f"Ошибка отправки пользователю {target}: {e}")
                failed += 1
                current_index += 1
                if contact_added and target_entity:
                    try:
                        await client(DeleteContactsRequest(id=[target_entity.id]))
                    except Exception:
                        pass

            update_mailing_progress(mailing_id, success, failed, current_index, 'running')
            await asyncio.sleep(random.uniform(18.0, 35.0))

    finally:
        await client.disconnect()
        active_mailing_tasks.pop(mailing_id, None)

    if hit_spamblock:
        update_mailing_progress(mailing_id, success, failed, current_index, 'paused_block')
        update_account_status_in_db(acc_id, "[WARN]")

        spambot_status, spambot_text, captcha_url = await run_spambot_dialog_phase1(session_str)

        if auto_rotate:
            all_user_accs = get_user_accounts(user_id)
            next_acc = None
            for candidate in all_user_accs:
                if candidate[0] != acc_id:
                    cand_emoji, _ = await check_account_full_status(candidate[2], acc_id=candidate[0])
                    if cand_emoji == "[OK]":
                        next_acc = candidate
                        break

            if next_acc:
                try:
                    await bot.send_message(
                        user_id,
                        f"<b>Аккаунт {html.escape(disp_name)} получил спам-блок!</b> (Статус в БД обновлен [WARN])\n"
                        f"SpamBot запущена ИИ-апелляция.\n"
                        f"<b>Режим Авто-Смены:</b> Переключаемся на {html.escape(next_acc[1])} и продолжаем рассылку!",
                        parse_mode="HTML"
                    )
                except Exception:
                    pass

                asyncio.create_task(run_background_mailing(mailing_id, user_id, next_acc[0]))
                return

        kb = InlineKeyboardMarkup(inline_keyboard=[])
        if spambot_status == 'needs_verification' and captcha_url:
            kb.inline_keyboard.append([InlineKeyboardButton(text="Пройти капчу в браузере", url=captcha_url)])
            kb.inline_keyboard.append([InlineKeyboardButton(text="Капча пройдена (Возобновить)", callback_data=f"finish_appeal:{acc_id}")])

        kb.inline_keyboard.append([InlineKeyboardButton(text="Продолжить ЭТИМ ЖЕ аккаунтом", callback_data=f"resume_mail:same:{mailing_id}")])
        kb.inline_keyboard.append([InlineKeyboardButton(text="Продолжить ДРУГИМ аккаунтом", callback_data=f"resume_mail:pick:{mailing_id}")])
        kb.inline_keyboard.append([InlineKeyboardButton(text="Остановить рассылку", callback_data=f"stop_mail:{mailing_id}")])

        captcha_info = ""
        if captcha_url:
            captcha_info = f"\n\n <a href=\"{captcha_url}\"><b>[ НАЖМИТЕ СЮДА ДЛЯ ПРОХОЖДЕНИЯ ВЕБ-КАПЧИ ]</b></a>"

        try:
            await bot.send_message(
                user_id,
                f"<b>РАССЫЛКА #{mailing_id} ОСТАНОВЛЕНА ИЗ-ЗА СПАМ-БЛОКА!</b>\n\n"
                f"Аккаунт: <code>{html.escape(disp_name)}</code> (Статус в БД: [WARN])\n"
                f"Осталось адресатов: <b>{len(targets) - current_index}</b> из <b>{len(targets)}</b>\n\n"
                f"<b>Ответ ИИ SpamBot:</b>\n<i>{spambot_text}</i>{captcha_info}\n\n"
                f"Выберите действие:",
                reply_markup=kb,
                parse_mode="HTML",
                disable_web_page_preview=True
            )
        except Exception:
            pass
        return

    if was_cancelled:
        finish_mailing_record(mailing_id, success, failed, 'stopped')
        return

    finish_mailing_record(mailing_id, success, failed, 'completed')
    if success > 0:
        update_account_last_mailed(acc_id)

    try:
        await bot.send_message(
            user_id,
            f"<b>Рассылка #{mailing_id} полностью завершена!</b>\n"
            f"Успешно отправлено: <b>{success}</b>\n"
            f"Ошибки: <b>{failed}</b>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
            parse_mode="HTML"
        )
    except Exception:
        pass


@dp.callback_query(MailingSG.confirm, F.data == "start_mailing_now")
async def run_mailing(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    user_id = callback.from_user.id
    acc_id = data["acc_id"]
    acc_data = get_account_by_id(acc_id, user_id)

    mailing_id = create_mailing_record(
        user_id=user_id,
        account_phone=acc_data[1] if acc_data else str(acc_id),
        targets=data["targets"],
        mail_text=data["mail_text"],
        media_ids=data.get("media_msg_ids", []),
        auto_rotate=data.get("auto_rotate", 0)
    )

    asyncio.create_task(run_background_mailing(mailing_id, user_id, acc_id))

    await state.clear()
    await callback.message.edit_text(
        f"<b>Рассылка #{mailing_id} запущена!</b>\nПроцесс выполняется в фоновом режиме.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        parse_mode="HTML"
    )


@dp.callback_query(F.data.startswith("resume_mail:"))
async def process_resume_mailing(callback: types.CallbackQuery):
    parts = callback.data.split(":")
    action = parts[1]
    m_id = int(parts[2])
    user_id = callback.from_user.id

    m_data = get_mailing_by_id(m_id, user_id)
    if not m_data:
        await callback.answer("Рассылка не найдена.", show_alert=True)
        return

    if action == "same":
        acc_phone = m_data[1]
        accounts = get_user_accounts(user_id)
        target_acc = next((a for a in accounts if a[1] == acc_phone), None)

        if not target_acc:
            await callback.answer("Аккаунт не найден в базе.", show_alert=True)
            return

        emoji, desc = await check_account_full_status(target_acc[2], acc_id=target_acc[0])
        if emoji != "[OK]":
            await callback.answer(f"Аккаунт всё ещё ограничен ({desc})!", show_alert=True)
            return

        asyncio.create_task(run_background_mailing(m_id, user_id, target_acc[0]))
        await callback.message.edit_text(f"<b>Рассылка #{m_id} продолжена аккаунтом {acc_phone}!</b>", parse_mode="HTML")

    elif action == "pick":
        accounts = get_user_accounts(user_id)
        kb = InlineKeyboardMarkup(inline_keyboard=[])

        for acc in accounts:
            acc_id, phone, session_str, _, first_name, last_name, username, status_emoji = acc
            emoji = await get_account_status_emoji(session_str, acc_id=acc_id)
            disp_name = format_account_display_name(phone, first_name, last_name, username, emoji=emoji)
            kb.inline_keyboard.append([InlineKeyboardButton(text=disp_name, callback_data=f"resume_mail:switch:{m_id}:{acc_id}")])

        kb.inline_keyboard.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])
        await callback.message.edit_text("<b>Выберите новый аккаунт для продолжения рассылки:</b>", reply_markup=kb, parse_mode="HTML")

    elif action == "switch":
        new_acc_id = int(parts[3])
        asyncio.create_task(run_background_mailing(m_id, user_id, new_acc_id))
        await callback.message.edit_text(f"<b>Рассылка #{m_id} продолжена с нового аккаунта!</b>", parse_mode="HTML")


# =========================================================
# ИНВАЙТИНГ УЧАСТНИКОВ В ГРУППУ / КАНАЛ
# =========================================================

@dp.callback_query(F.data == "menu:inviting")
async def start_inviting_flow(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return

    accounts = get_user_accounts(callback.from_user.id)
    has_system_acc = bool(SYSTEM_SESSION_ENV)

    if not accounts and not has_system_acc:
        await callback.message.answer(
            "<b>Для инвайтинга нужен хотя бы 1 аккаунт.</b>\n\n"
            "• Вы можете добавить свой аккаунт через «Добавить аккаунт»\n"
            "• Или администратор бота может указать <code>SYSTEM_SESSION</code> в файле <code>.env</code>, чтобы инвайтинг работал для всех пользователей без привязки личных аккаунтов!",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
            parse_mode="HTML"
        )
        return

    await state.set_state(InvitingSG.waiting_for_target_chat)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>Модуль Инвайтинга в Канал/Группу</b>\n\n"
        "Отправьте ссылку или юзернейм целевой группы или Канала:\n"
        "Пример: <code>@my_channel</code> или <code>https://t.me/joinchat/...</code>\n\n"
        "<i>Важно: Для добавления подписчиков в Канал аккаунт инвайтера должен иметь права Администратора с правом «Добавление участников»!</i>",
        reply_markup=kb,
        parse_mode="HTML"
    )


@dp.message(InvitingSG.waiting_for_target_chat, F.text)
async def process_inviting_target_chat(message: types.Message, state: FSMContext):
    target_chat = message.text.strip()
    await state.update_data(target_chat=target_chat)
    await state.set_state(InvitingSG.waiting_for_users_list)

    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await message.answer(
        "<b>Отправьте список юзеров для инвайтинга:</b>\n\n"
        "Вы можете отправить юзернеймы столбиком (<code>@username</code>) "
        "или загрузить <b>.txt файл</b> со списком.",
        reply_markup=kb,
        parse_mode="HTML"
    )


@dp.message(InvitingSG.waiting_for_users_list, F.text | F.document)
async def process_inviting_users_input(message: types.Message, state: FSMContext):
    users_raw = []

    if message.document:
        if not message.document.file_name.endswith(('.txt', '.csv')):
            await message.answer("Пожалуйста, отправьте файл в формате .txt")
            return

        file_path = os.path.join(TEMP_PHOTOS_DIR, f"invite_users_{message.from_user.id}.txt")
        await bot.download(message.document, destination=file_path)

        try:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                users_raw = f.readlines()
        except Exception as e:
            await message.answer(f"Ошибка чтения файла: {html.escape(str(e))}")
            await state.clear()
            return
        finally:
            if os.path.exists(file_path):
                os.remove(file_path)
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
        await message.answer("Юзернеймы не найдены. Попробуйте снова:")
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
        f"<b>Подтверждение Инвайтинга:</b>\n\n"
        f"Целевой чат/канал: <code>{html.escape(target_chat)}</code>\n"
        f"Участников для инвайта: <b>{len(cleaned_users)}</b>\n"
        f"Использовать аккаунтов: <b>Все доступные валидные</b>",
        reply_markup=kb,
        parse_mode="HTML"
    )


@dp.callback_query(InvitingSG.confirm, F.data == "start_inviting_now")
async def process_start_inviting(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    target_chat = data.get("target_chat")
    cleaned_users = data.get("cleaned_users", [])

    asyncio.create_task(run_background_inviting(callback.from_user.id, target_chat, cleaned_users))

    await state.clear()
    await callback.message.edit_text(
        "<b>Инвайтинг запущен в фоновом режиме!</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        parse_mode="HTML"
    )


async def run_background_inviting(user_id: int, target_chat_raw: str, users_list: List[str]):
    accounts = get_user_accounts(user_id)
    
    if not accounts and SYSTEM_SESSION_ENV:
        accounts = [(0, "Системный аккаунт", SYSTEM_SESSION_ENV, None, "System", "Account", "", "[OK]")]

    if not accounts:
        return

    status_msg = await bot.send_message(user_id, "<b>Подготовка и вступление аккаунтов в группу/канал...</b>", parse_mode="HTML")

    success_count = 0
    not_found_count = 0
    privacy_restricted_count = 0
    already_participant_count = 0
    failed_count = 0

    account_idx = 0

    async def get_working_client(acc_tuple):
        acc_id, phone, session_str, _, _, _, _, _ = acc_tuple
        c = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=get_random_proxy(), timeout=10, connection_retries=2)
        try:
            await c.connect()
            if await c.is_user_authorized():
                return c, phone, acc_id
            await c.disconnect()
        except Exception:
            pass
        return None, phone, acc_id

    current_acc = accounts[account_idx]
    client, phone, acc_id = await get_working_client(current_acc)

    if not client:
        await status_msg.edit_text("<b>Ошибка: Не удалось подключить выбранные аккаунты.</b>", parse_mode="HTML")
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
            except Exception:
                pass

            if not target_entity:
                target_entity = await client.get_entity(clean_target)

            try:
                await client(JoinChannelRequest(channel=target_entity))
            except Exception:
                pass
    except Exception as e:
        await status_msg.edit_text(
            f"<b>Ошибка получения целевой группы/канала:</b>\n<code>{html.escape(str(e))}</code>\n\n"
            f"<i>Убедитесь, что ссылка верная, и аккаунт добавлен в Канал администратором (для каналов).</i>",
            parse_mode="HTML"
        )
        if client: await client.disconnect()
        return

    invites_per_account = 0
    MAX_INVITES_PER_ACC = 8

    for u_idx, raw_user_str in enumerate(users_list):
        if invites_per_account >= MAX_INVITES_PER_ACC:
            try: await client.disconnect()
            except Exception: pass

            account_idx += 1
            if account_idx >= len(accounts):
                account_idx = 0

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
                        try: await alt_client.disconnect()
                        except Exception: pass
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
                    f"<b>Инвайтинг в процессе ({u_idx + 1}/{len(users_list)})...</b>\n\n"
                    f"Успешно инвайтнуто: <b>{success_count}</b>\n"
                    f"Скрыты/Не найдены: <b>{not_found_count}</b>\n"
                    f"Закрытый профиль (Privacy): <b>{privacy_restricted_count}</b>\n"
                    f"Уже в группе/канале: <b>{already_participant_count}</b>\n"
                    f"Ошибки / Скип: <b>{failed_count}</b>",
                    parse_mode="HTML"
                )
            except Exception:
                pass

        await asyncio.sleep(random.uniform(12.0, 22.0))

    if client:
        try: await client.disconnect()
        except Exception: pass

    await status_msg.edit_text(
        f"<b>Инвайтинг полностью завершен!</b>\n\n"
        f"Успешно добавлено: <b>{success_count}</b>\n"
        f"Скрыты/Не найдены: <b>{not_found_count}</b>\n"
        f"Запрещены инвайты настройками: <b>{privacy_restricted_count}</b>\n"
        f"Уже состоят в чате: <b>{already_participant_count}</b>\n"
        f"Не удалось добавить: <b>{failed_count}</b>",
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
    if not await check_access(callback):
        return

    await state.set_state(PhoneSearchSG.waiting_for_phones)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>Поиск аккаунтов по номерам телефонов (РФ, СНГ, Весь Мир):</b>\n\n"
        "Отправьте номера телефонов <b>в столбик</b> "
        "или загрузите <b>.txt файл</b> со списком номеров.\n\n"
        "Поддерживаются любые форматы:\n"
        "<code>+79205171330</code>\n"
        "<code>89507794767</code>\n"
        "<code>+380991234567</code>\n"
        "<code>+375291234567</code>",
        reply_markup=kb,
        parse_mode="HTML"
    )


async def execute_phone_search_process(user_id: int, raw_content: str, status_msg: types.Message):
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
        await status_msg.edit_text("<b>Номера телефонов не обнаружены в отправленных данных.</b>", parse_mode="HTML")
        return

    await status_msg.edit_text(f"Начинаем поиск для <b>{len(unique_clean_phones)}</b> номеров...", parse_mode="HTML")

    sessions_to_use = []
    if SYSTEM_SESSION_ENV:
        sessions_to_use.append(SYSTEM_SESSION_ENV)

    user_accs = get_user_accounts(user_id)
    for acc in user_accs:
        sessions_to_use.append(acc[2])

    sessions_to_use = list(dict.fromkeys(sessions_to_use))

    if not sessions_to_use:
        await status_msg.edit_text(
            "<b>Нет доступных аккаунтов. Добавьте хотя бы 1 аккаунт через «Добавить аккаунт».</b>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
            parse_mode="HTML"
        )
        return

    found_usernames = {}
    unresolved_phones = unique_clean_phones.copy()

    for s_idx, session_str in enumerate(sessions_to_use):
        if not unresolved_phones:
            break

        await status_msg.edit_text(
            f"<b>Проход аккаунта {s_idx + 1} из {len(sessions_to_use)}...</b>\n"
            f"Осталось проверить номеров: <b>{len(unresolved_phones)}</b>\n"
            f"Уже найдено юзернеймов: <b>{len(found_usernames)}</b>",
            parse_mode="HTML"
        )

        client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=get_random_proxy(), timeout=10, connection_retries=1)
        try:
            await client.connect()
            if not await client.is_user_authorized():
                await client.disconnect()
                continue
        except Exception:
            continue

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
                contacts_to_import.append(
                    InputPhoneContact(
                        client_id=cid,
                        phone=f"+{ph}",
                        first_name=f"C_{cid}",
                        last_name=""
                    )
                )

            try:
                res = await client(ImportContactsRequest(contacts=contacts_to_import))
                users_list = getattr(res, 'users', [])
                imported_list = getattr(res, 'imported', [])

                imported_user_ids = {imp.client_id: imp.user_id for imp in imported_list}
                imported_users_map = {u.id: u for u in users_list if u}

                chunk_found = set()
                found_user_objects = []

                for cid, uid in imported_user_ids.items():
                    if cid in client_id_to_phone:
                        ph = client_id_to_phone[cid]
                        chunk_found.add(ph)

                        u_obj = imported_users_map.get(uid)
                        if u_obj:
                            found_user_objects.append((ph, u_obj))

                for u in users_list:
                    if not u:
                        continue
                    u_phone = getattr(u, 'phone', '') or ''
                    u_phone_clean = normalize_phone_number(u_phone)

                    if u_phone_clean and u_phone_clean in chunk:
                        chunk_found.add(u_phone_clean)
                        found_user_objects.append((u_phone_clean, u))

                user_inputs = []
                for ph, u_obj in found_user_objects:
                    username = getattr(u_obj, 'username', None)
                    if username:
                        found_usernames[ph] = f"@{username.lstrip('@')}"
                    elif getattr(u_obj, 'access_hash', None):
                        user_inputs.append((ph, InputUser(user_id=u_obj.id, access_hash=u_obj.access_hash)))

                if user_inputs:
                    try:
                        full_users = await client(GetUsersRequest(id=[inp[1] for inp in user_inputs]))
                        for idx_inp, full_u in enumerate(full_users):
                            ph = user_inputs[idx_inp][0]
                            if getattr(full_u, 'username', None):
                                found_usernames[ph] = f"@{full_u.username.lstrip('@')}"
                    except Exception:
                        pass

                try:
                    contacts_res = await client(GetContactsRequest(hash=0))
                    if hasattr(contacts_res, 'users') and contacts_res.users:
                        for c_user in contacts_res.users:
                            c_phone = getattr(c_user, 'phone', '') or ''
                            c_phone_clean = normalize_phone_number(c_phone)

                            if c_phone_clean and c_phone_clean in chunk and c_phone_clean not in found_usernames:
                                if getattr(c_user, 'username', None):
                                    found_usernames[c_phone_clean] = f"@{c_user.username.lstrip('@')}"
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

    result_lines = []
    for line in lines:
        line_str = line.rstrip()
        line_clean = line_str.strip()

        if not line_clean:
            result_lines.append("")
            continue

        digits = normalize_phone_number(line_clean)
        if digits and digits in found_usernames:
            username = found_usernames[digits]
            result_lines.append(f"{line_str} {username}")
        else:
            result_lines.append(line_str)

    output_text = "\n".join(result_lines)
    doc = BufferedInputFile(
        output_text.encode("utf-8"),
        filename=f"phone_results_{user_id}.txt"
    )

    await status_msg.answer_document(doc, caption="Готово")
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
        if not message.document.file_name.endswith(('.txt', '.csv')):
            await message.answer("Отправьте файл формата .txt")
            return
        file_path = os.path.join(TEMP_PHOTOS_DIR, f"phones_in_{message.from_user.id}.txt")
        await bot.download(message.document, destination=file_path)
        try:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                raw_text = f.read()
        finally:
            if os.path.exists(file_path): os.remove(file_path)
    elif message.text:
        raw_text = message.text

    status_msg = await message.answer("Анализ данных...")
    await state.clear()
    await execute_phone_search_process(message.from_user.id, raw_text, status_msg)


# =========================================================
# СБОР КОММЕНТАРИЕВ И ПОДАРКОВ ПРОФИЛЯ
# =========================================================

@dp.callback_query(F.data == "menu:comments")
async def ask_channel(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return

    await state.set_state(CommentsCollectSG.waiting_for_link)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>Сбор комментаторов / подарков профиля:</b>\n\n"
        "Отправьте ссылку или юзернейм:\n"
        "• <b>Канал / Чат</b>: соберёт комментаторов и участников\n"
        "• <b>Профиль пользователя</b>: соберёт подаривших подарки\n\n"
        "Примеры: <code>@username</code> или <code>https://t.me/...</code>",
        reply_markup=kb,
        parse_mode="HTML"
    )


@dp.message(CommentsCollectSG.waiting_for_link, F.text)
async def process_comments_link_input(message: types.Message, state: FSMContext):
    await state.clear()
    await process_channel(message)


async def process_channel(message: types.Message):
    text = message.text.strip()
    if not (text.startswith("https://t.me/") or text.startswith("http://t.me/") or text.startswith("@") or text.startswith("+") or re.match(r'^[a-zA-Z0-9_]{4,32}$', text)):
        await message.answer("Некорректная ссылка или юзернейм. Попробуйте снова.")
        return

    if not await check_access(message):
        return

    status_msg = await message.answer("Анализ ссылки и подключение аккаунта...")

    parser_client, should_disconnect = await get_parser_client(message.from_user.id)

    if not parser_client:
        await status_msg.edit_text(
            "<b>Для сбора комментаторов добавьте 1 аккаунт через «Добавить аккаунт» (или укажите SYSTEM_SESSION в .env).</b>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
            parse_mode="HTML"
        )
        return

    try:
        channel = None

        if "+" in text or "joinchat/" in text:
            invite_hash = text.split("+")[-1].split("?")[0].split("/")[0].strip() if "+" in text else \
            text.split("joinchat/")[-1].split("?")[0].split("/")[0].strip()
            try:
                res = await parser_client(ImportChatInviteRequest(invite_hash))
                if hasattr(res, 'chats') and res.chats:
                    channel = res.chats[0]
                elif hasattr(res, 'updates') and hasattr(res.updates, 'chats') and res.updates.chats:
                    channel = res.updates.chats[0]
            except UserAlreadyParticipantError:
                check = await parser_client(CheckChatInviteRequest(invite_hash))
                channel = getattr(check, 'chat', None)
            except (InviteHashInvalidError, InviteHashExpiredError):
                await status_msg.edit_text("Недействительная ссылка-приглашение.")
                return

        if not channel:
            clean_username = text.split("t.me/")[-1].lstrip("@").split("/")[0].split("?")[0].strip()

            try:
                res = await parser_client(ResolveUsernameRequest(clean_username))
                if getattr(res, 'chats', None):
                    channel = res.chats[0]
                elif getattr(res, 'users', None):
                    channel = res.users[0]
            except Exception:
                pass

            if not channel:
                try:
                    channel = await parser_client.get_entity(clean_username)
                except Exception:
                    try:
                        channel = await parser_client.get_entity(f"@{clean_username}")
                    except Exception:
                        channel = await parser_client.get_entity(text)

        if not channel:
            await status_msg.edit_text("Не удалось найти канал/чат по этой ссылке.")
            return

        if isinstance(channel, User):
            await status_msg.edit_text("Сканирование подарков пользователя...")
            usernames, user_ids = set(), set()

            try:
                from telethon.tl.functions.payments import GetSavedStarGiftsRequest
                
                input_peer = await parser_client.get_input_entity(channel)
                res = await parser_client(GetSavedStarGiftsRequest(peer=input_peer, offset='', limit=100))
                gifts = getattr(res, 'gifts', [])

                for gift in gifts:
                    from_id = getattr(gift, 'from_id', None)
                    if from_id:
                        target_uid = getattr(from_id, 'user_id', None) or (from_id if isinstance(from_id, int) else None)
                        if target_uid:
                            try:
                                sender_ent = await parser_client.get_entity(target_uid)
                                if isinstance(sender_ent, User) and not getattr(sender_ent, 'bot', False):
                                    if sender_ent.username:
                                        usernames.add("@" + sender_ent.username)
                                    else:
                                        user_ids.add(str(sender_ent.id))
                            except Exception:
                                user_ids.add(str(target_uid))
            except Exception as e:
                print(f"Ошибка получения подарков: {e}")

            if not usernames and not user_ids:
                await status_msg.edit_text("У этого профиля нет открытых подарков или дарителей.")
                return

            content = "\n".join(sorted(usernames))
            if usernames and user_ids:
                content += "\n\n"
            content += "\n".join(sorted(user_ids))

            total = len(usernames) + len(user_ids)
            doc = BufferedInputFile(content.encode("utf-8"), filename=f"gifts_{channel.id}.txt")
            preview_text = "\n".join(list(usernames)[:15]) if usernames else "\n".join(list(user_ids)[:15])

            await message.answer_document(
                doc,
                caption=f"<b>Дарители подарков ({total}):</b>\n\n<pre>{html.escape(preview_text)}</pre>",
                parse_mode="HTML"
            )
            await status_msg.delete()
            return

        await status_msg.edit_text("Вступаю в канал/чат...")
        try:
            await parser_client(JoinChannelRequest(channel=channel))
        except Exception:
            pass

        usernames, user_ids = set(), set()

        try:
            async for user in parser_client.iter_participants(channel, limit=5000):
                if isinstance(user, User) and not user.bot:
                    if user.username:
                        usernames.add("@" + user.username)
                    else:
                        user_ids.add(str(user.id))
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
                        if not comment:
                            continue

                        sender = comment.sender
                        if isinstance(sender, User) and not getattr(sender, 'bot', False):
                            if sender.username:
                                usernames.add("@" + sender.username)
                            else:
                                user_ids.add(str(sender.id))
                except Exception:
                    pass
        except Exception:
            pass

        if not usernames and not user_ids:
            await status_msg.edit_text("Участники или комментаторы не найдены.")
            return

        content = "\n".join(sorted(usernames))
        if usernames and user_ids:
            content += "\n\n"
        content += "\n".join(sorted(user_ids))

        doc = BufferedInputFile(content.encode("utf-8"), filename=f"comments_{message.from_user.id}.txt")
        total = len(usernames) + len(user_ids)

        await message.answer_document(doc, caption=f"<b>Готово! Собрано уникальных участников: {total}</b>", parse_mode="HTML")
        await status_msg.delete()

    except Exception as e:
        await status_msg.edit_text(f"Ошибка при сборе:\n<code>{html.escape(str(e))}</code>", parse_mode="HTML")
    finally:
        if should_disconnect and parser_client:
            await parser_client.disconnect()


# =========================================================
# ЗАПУСК
# =========================================================

async def main():
    init_db()

    bot_info = await bot.get_me()
    global BOT_USERNAME
    BOT_USERNAME = bot_info.username

    asyncio.create_task(auto_clean_temp_files())

    print(f"Бот @{BOT_USERNAME} успешно запущен.")

    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
