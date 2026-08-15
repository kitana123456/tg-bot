import asyncio
import html
import os
import re
import random
import sqlite3
import shutil
import zipfile
import math
import aiohttp
from datetime import datetime
from typing import List, Optional, Dict, Union
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import CommandStart, Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BufferedInputFile, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup,
    ReplyKeyboardMarkup, KeyboardButton
)

from telethon import TelegramClient
from telethon.tl.functions.channels import JoinChannelRequest, GetFullChannelRequest
from telethon.tl.functions.messages import ImportChatInviteRequest, CheckChatInviteRequest, SearchGlobalRequest
from telethon.tl.functions.contacts import ImportContactsRequest, DeleteContactsRequest, GetContactsRequest, AddContactRequest
from telethon.tl.functions.folders import EditPeerFoldersRequest
from telethon.tl.functions.account import UpdateProfileRequest, UpdateUsernameRequest
from telethon.tl.functions.photos import UploadProfilePhotoRequest
from telethon.tl.functions.users import GetUsersRequest
from telethon.tl.types import InputPhoneContact, InputFolderPeer, User, InputPeerEmpty, InputMessagesFilterEmpty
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
)
from telethon.sessions import StringSession

# =========================================================
# ИНИЦИАЛИЗАЦИЯ И НАСТРОЙКИ
# =========================================================

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
API_ID = int(os.getenv("API_ID", 0))
API_HASH = os.getenv("API_HASH")

# Главный ID администратора
ADMIN_ID = 8216723594

# Контроль доступа: False = доступ открыт всегда
ENABLE_ACCESS_CONTROL = False

SYSTEM_SESSION_ENV = os.getenv("SYSTEM_SESSION", "")
DEFAULT_PROXY_ENV = os.getenv("DEFAULT_PROXY", "")
PROXIES_RAW_ENV = os.getenv("PROXIES_RAW", "")

MAX_ACCOUNTS_PER_USER = 50

if not BOT_TOKEN or not API_ID or not API_HASH:
    raise ValueError("Проверьте BOT_TOKEN, API_ID, API_HASH в .env!")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

DB_PATH = os.getenv("DB_PATH", "accounts.db")
TEMP_PHOTOS_DIR = os.getenv("TEMP_PHOTOS_DIR", "temp_photos")
BOT_USERNAME = ""

if os.path.dirname(DB_PATH):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
os.makedirs(TEMP_PHOTOS_DIR, exist_ok=True)

active_mailing_tasks: Dict[int, bool] = {}
media_lock = asyncio.Lock()


# =========================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ ПРОКСИ И ТЕКСТА
# =========================================================

def apply_spintax(text: str) -> str:
    """Преобразует конструкции {вариант1|вариант2} в случайный текст."""
    pattern = r'\{([^{}]+)\}'
    while re.search(pattern, text):
        text = re.sub(pattern, lambda m: random.choice(m.group(1).split('|')), text)
    return text


def get_bot_handle() -> str:
    """Возвращает юзернейм бота с собачкой @."""
    if not BOT_USERNAME:
        return ""
    return f"@{BOT_USERNAME.lstrip('@')}"


def parse_proxy(proxy_str: Optional[str]) -> Optional[tuple]:
    """Преобразует строку прокси в формат для Telethon."""
    if not proxy_str or not proxy_str.strip():
        return None

    proxy_str = proxy_str.strip()
    pattern = r'^(socks5|socks4|http)://(?:([^:@]+):([^:@]+)@)?([^:@]+):(\d+)$'
    match = re.match(pattern, proxy_str, re.IGNORECASE)

    if not match:
        return None

    proto, user, password, ip, port = match.groups()
    return (
        proto.lower(),
        ip,
        int(port),
        True,
        user or None,
        password or None
    )


def get_random_proxy() -> Optional[tuple]:
    """Автоматически находит и выбирает случайный прокси."""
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


async def fetch_telegram_login_code(client) -> Optional[tuple[str, str]]:
    """Ищет свежий код входа от официального сервиса Telegram (777000)."""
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


async def resolve_telethon_user(client, query: str):
    """Надежно находит юзера в Telethon по @username или цифровому ID."""
    if query.startswith("@"):
        return await client.get_entity(query)
    elif query.isdigit():
        uid = int(query)
        try:
            return await client.get_entity(uid)
        except Exception:
            try:
                res = await client(GetUsersRequest(id=[uid]))
                if res and res[0] and not isinstance(res[0], types.InputUserEmpty):
                    return res[0]
            except Exception:
                pass
            dialogs = await client.get_dialogs(limit=100)
            for d in dialogs:
                if getattr(d, 'is_group', False) or getattr(d, 'is_channel', False):
                    try:
                        return await client.get_entity(uid)
                    except Exception:
                        pass
    else:
        return await client.get_entity(query)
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
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS allowed_users (
                user_id INTEGER PRIMARY KEY,
                status TEXT DEFAULT 'approved',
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
                ended_at TIMESTAMP
            )
        """)
        cursor.execute("UPDATE allowed_users SET status = 'approved'")
        conn.commit()


def format_datetime(dt_str: Optional[str]) -> str:
    if not dt_str:
        return "Никогда"
    try:
        dt = datetime.strptime(dt_str, "%Y-%m-%d %H:%M:%S")
        return dt.strftime("%d.%m.%Y %H:%M")
    except Exception:
        return dt_str


def format_account_display_name(
        phone: str,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None,
        username: Optional[str] = None,
        emoji: Optional[str] = None
) -> str:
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


# --- РАБОТА С БД ---

def create_mailing_record(user_id: int, account_phone: str, total_targets: int, text_preview: str) -> int:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO mailings (user_id, account_phone, status, total_targets, text_preview)
            VALUES (?, ?, 'running', ?, ?)
        """, (user_id, account_phone, total_targets, text_preview[:100]))
        conn.commit()
        return cursor.lastrowid


def update_mailing_progress(mailing_id: int, success: int, failed: int, status: str = 'running'):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE mailings
            SET success_count = ?, failed_count = ?, status = ?
            WHERE id = ?
        """, (success, failed, status, mailing_id))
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
            SELECT id, account_phone, status, total_targets, success_count, failed_count, text_preview, started_at, ended_at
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
    if not ENABLE_ACCESS_CONTROL or user_id == ADMIN_ID:
        return "approved"
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT status FROM allowed_users WHERE user_id = ?", (user_id,))
        row = cursor.fetchone()
        return row[0] if row else "approved"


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


def add_account_to_db(owner_id: int, phone: str, session_string: str, first_name: str = "", last_name: str = "",
                      username: str = ""):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO user_accounts (owner_id, phone, session_string, first_name, last_name, username) VALUES (?, ?, ?, ?, ?, ?)",
            (owner_id, phone, session_string, first_name or "", last_name or "", username or "")
        )
        conn.commit()


def update_account_profile_info(acc_id: int, first_name: str, last_name: str, username: str):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE user_accounts
            SET first_name = ?, last_name = ?, username = ?
            WHERE id = ?
        """, (first_name or "", last_name or "", username or "", acc_id))
        conn.commit()


def update_account_last_mailed(acc_id: int):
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
        cursor.execute("SELECT COUNT(*) FROM user_accounts WHERE owner_id = ?", (owner_id,))
        return cursor.fetchone()[0]


def get_user_accounts(owner_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username FROM user_accounts WHERE owner_id = ?",
            (owner_id,)
        )
        return cursor.fetchall()


def get_account_by_id(acc_id: int, owner_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username FROM user_accounts WHERE id = ? AND owner_id = ?",
            (acc_id, owner_id)
        )
        return cursor.fetchone()


def delete_account_from_db(acc_id: int, owner_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "DELETE FROM user_accounts WHERE id = ? AND owner_id = ?",
            (acc_id, owner_id)
        )
        conn.commit()


# =========================================================
# МТПРОТО КЛИЕНТ С НАДЕЖНЫМ ПРОКСИ-ФОЛБЭКОМ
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

    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT session_string FROM user_accounts ORDER BY id DESC")
        rows = cursor.fetchall()

    for row in rows:
        session_str = row[0]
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
# FSM
# =========================================================

class AddAccountSG(StatesGroup):
    waiting_for_phone = State()
    waiting_for_code = State()
    waiting_for_2fa = State()


class MailingSG(StatesGroup):
    selecting_account = State()
    waiting_for_media = State()
    waiting_for_text = State()
    waiting_for_targets = State()
    confirm = State()


class PhoneSearchSG(StatesGroup):
    waiting_for_phones = State()


class UnpackSG(StatesGroup):
    waiting_for_archive = State()


class MassEditSG(StatesGroup):
    selecting_scope = State()
    choosing_action = State()
    waiting_for_names_bio = State()
    waiting_for_photos = State()
    waiting_for_usernames = State()
    waiting_for_2fa = State()


class UserSearchSG(StatesGroup):
    waiting_for_user_id = State()
    browsing_results = State()


class DirectChatSG(StatesGroup):
    waiting_for_target_id = State()
    waiting_for_direct_msg = State()


# =========================================================
# УМНЫЙ ИИ-АВТОПИЛОТ ДЛЯ SPAMBOT
# =========================================================

def extract_urls_from_telethon_msg(resp) -> list[str]:
    urls = []
    if not resp:
        return urls

    if hasattr(resp, 'text') and resp.text:
        found_urls = re.findall(r'https?://[^\s<>"]+', resp.text)
        urls.extend(found_urls)

    if hasattr(resp, 'buttons') and resp.buttons:
        for row in resp.buttons:
            for button in row:
                if hasattr(button, 'url') and button.url:
                    urls.append(button.url)
                elif hasattr(button, 'button') and getattr(button.button, 'url', None):
                    urls.append(button.button.url)

    filtered_urls = []
    for u in set(urls):
        u_lower = u.lower()
        if any(ignore in u_lower for ignore in ["t.me/spambot", "telegram.org/spambot", "t.me/share"]):
            continue
        filtered_urls.append(u)

    return filtered_urls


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
        "Приветствую поддержку Telegram!",
        "Hello Telegram Support team!"
    ]
    statements = [
        "Мой аккаунт был ограничен по ошибке.",
        "Похоже, ограничения были наложены ошибочно.",
        "Произошла ошибка при автоматической блокировке аккаунта.",
        "Мой профиль попал под спам-блок случайно.",
        "My account was limited by mistake."
    ]
    explanations = [
        "Я использую Telegram только для личного общения и работы. Никакого спама или массовых рассылок не совершалось.",
        "Я никому не рассылал нежелательные сообщения и не нарушал правил платформы, переписывался только по делу.",
        "Никаких массовых сообщений или рекламы с этого аккаунта не отправлялось, система ошиблась.",
        "Я общался исключительно с друзьями и клиентами по делу, никакого спама незнакомцам не писал.",
        "I have not sent any spam or unwanted messages to users. I use Telegram for personal chats only."
    ]
    requests = [
        "Пожалуйста, проверьте мой аккаунт и снимите ограничения. Заранее спасибо!",
        "Прошу пересмотреть решение и разблокировать отправку сообщений. Спасибо за помощь!",
        "Проверьте, пожалуйста, информацию и помогите восстановить полный доступ.",
        "Надеюсь на вашу помощь в снятии спам-блока. Заранее благодарю!",
        "Please review my account and release restrictions. Thank you!"
    ]
    return f"{random.choice(greetings)} {random.choice(statements)} {random.choice(explanations)} {random.choice(requests)}"


async def check_account_full_status(session_str: str, acc_id: Optional[int] = None) -> tuple[str, str]:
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
        except Exception:
            return "[Ошибка]", "Ошибка подключения"

    try:
        if not await client.is_user_authorized():
            return "[Неактивен]", "Недействительна"

        me = await client.get_me()
        if not me or getattr(me, 'restricted', False):
            return "[Заблокирован]", "Заблокирован"

        if acc_id and me:
            update_account_profile_info(acc_id, me.first_name, me.last_name, me.username)

        try:
            async with client.conversation('@SpamBot', timeout=5) as conv:
                await conv.send_message('/start')
                resp = await conv.get_response()
                raw_text = resp.text if resp and resp.text else ""
                text = raw_text.lower()

                clean_phrases = [
                    "свободен", "good news", "никаких ограничений", "no limits",
                    "free as a bird", "ограничений нет", "не ограничен", "абсолютно свободен"
                ]
                block_phrases = [
                    "ограничен", "limited", "жалоб", "наложены ограничения",
                    "пока не можете", "к сожалению", "dura lex"
                ]

                if any(phrase in text for phrase in clean_phrases):
                    return "[Активен]", "Активен"
                elif any(phrase in text for phrase in block_phrases):
                    desc = parse_spambot_expiration(raw_text)
                    return "[Спам-блок]", desc
                else:
                    await conv.send_message('/start')
                    resp2 = await conv.get_response()
                    raw_text2 = resp2.text if resp2 and resp2.text else ""
                    text2 = raw_text2.lower()
                    if any(phrase in text2 for phrase in clean_phrases):
                        return "[Активен]", "Активен"
                    elif any(phrase in text2 for phrase in block_phrases):
                        desc = parse_spambot_expiration(raw_text2)
                        return "[Спам-блок]", desc
                    else:
                        return "[Активен]", "Активен"
        except Exception:
            return "[Активен]", "Активен"

    except Exception:
        return "[Ошибка]", "Ошибка / Удален"
    finally:
        await client.disconnect()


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

    sent_appeal_text = False

    await conv.send_message('/start')
    resp = await conv.get_response()

    for _ in range(8):
        if not resp or not resp.text:
            break

        text_lower = resp.text.lower()

        if any(p in text_lower for p in clean_phrases):
            return 'clean', "Ограничений нет! Аккаунт полностью свободен.", None

        if any(p in text_lower for p in completion_phrases):
            final_text = resp.text[:350] if resp.text else "Заявка передана поддержке."
            return 'completed', f"Заявка принята и находится на рассмотрении!\n\nОтвет SpamBot:\n<i>{html.escape(final_text)}</i>", None

        if not is_phase2:
            urls = extract_urls_from_telethon_msg(resp)
            if urls:
                return 'needs_verification', resp.text, urls[0]

        if resp.buttons:
            clicked = False
            for r_idx, row in enumerate(resp.buttons):
                for c_idx, button in enumerate(row):
                    btn_txt = button.text.lower()

                    if is_phase2 and any(kw in btn_txt for kw in ["done", "готово", "прошел", "подтвердил", "далее", "completed"]):
                        try:
                            await resp.click(r_idx, c_idx)
                            resp = await conv.get_response()
                            clicked = True
                            break
                        except Exception:
                            pass
                    elif any(kw in btn_txt for kw in ["ошибка", "mistake", "жалоба", "appeal", "это ошибка", "this is a mistake"]):
                        try:
                            await resp.click(r_idx, c_idx)
                            resp = await conv.get_response()
                            clicked = True
                            break
                        except Exception:
                            pass
                    elif any(kw in btn_txt for kw in ["да", "yes", "уверен", "confirm"]):
                        try:
                            await resp.click(r_idx, c_idx)
                            resp = await conv.get_response()
                            clicked = True
                            break
                        except Exception:
                            pass
                    elif any(kw in btn_txt for kw in ["нет", "no", "не делал", "never"]):
                        try:
                            await resp.click(r_idx, c_idx)
                            resp = await conv.get_response()
                            clicked = True
                            break
                        except Exception:
                            pass

                if clicked:
                    break

            if clicked:
                await asyncio.sleep(1)
                continue

        if not sent_appeal_text:
            appeal_msg = generate_human_appeal_text()
            await conv.send_message(appeal_msg)
            sent_appeal_text = True
            resp = await conv.get_response()
            await asyncio.sleep(1)
            continue
        else:
            break

    final_resp_text = resp.text[:350] if (resp and resp.text) else "Заявка отправлена."
    return 'completed', f"Апелляция успешно подана и находится на рассмотрении!\n\nОтвет SpamBot:\n<i>{html.escape(final_resp_text)}</i>", None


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
# КЛАВИАТУРЫ И АВТОРИЗАЦИЯ
# =========================================================

def main_keyboard(user_id: int = 0):
    kb = [
        [
            KeyboardButton(text="Управление аккаунтами"),
            KeyboardButton(text="Рассылка и задачи")
        ],
        [
            KeyboardButton(text="Парсинг и поиск"),
            KeyboardButton(text="Инструменты")
        ]
    ]
    if user_id == ADMIN_ID:
        kb.append([KeyboardButton(text="Админ-панель")])

    return ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True)


async def check_access(event: Union[types.Message, types.CallbackQuery]) -> bool:
    user_id = event.from_user.id
    set_user_access_status(user_id, "approved")
    return True


# =========================================================
# ПОДМЕНЮ ГЛАВНОГО МЕНЮ
# =========================================================

@dp.message(F.text == "Управление аккаунтами")
async def menu_accounts(message: types.Message):
    if not await check_access(message):
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Мои аккаунты", callback_data="sub_my_accounts")],
        [InlineKeyboardButton(text="Добавить аккаунт", callback_data="sub_add_account")],
        [InlineKeyboardButton(text="Управление профилями", callback_data="sub_mass_edit")],
        [InlineKeyboardButton(text="Чекер аккаунтов", callback_data="sub_check_accounts")]
    ])
    await message.answer("Раздел: Управление аккаунтами", reply_markup=kb)


@dp.message(F.text == "Рассылка и задачи")
async def menu_mailings(message: types.Message):
    if not await check_access(message):
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Новая рассылка", callback_data="sub_start_mailing")],
        [InlineKeyboardButton(text="Список рассылок", callback_data="sub_list_mailings")]
    ])
    await message.answer("Раздел: Рассылка и задачи", reply_markup=kb)


@dp.message(F.text == "Парсинг и поиск")
async def menu_parsing(message: types.Message):
    if not await check_access(message):
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Поиск сообщений юзера", callback_data="sub_user_search")],
        [InlineKeyboardButton(text="Открыть диалог по ID", callback_data="sub_direct_chat")],
        [InlineKeyboardButton(text="Поиск по номерам", callback_data="sub_phone_search")],
        [InlineKeyboardButton(text="Сбор комментариев", callback_data="sub_comments_parser")]
    ])
    await message.answer("Раздел: Парсинг и поиск", reply_markup=kb)


@dp.message(F.text == "Инструменты")
async def menu_tools(message: types.Message):
    if not await check_access(message):
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Распаковать архив", callback_data="sub_unpack_archive")]
    ])
    if message.from_user.id == ADMIN_ID:
        kb.inline_keyboard.append([InlineKeyboardButton(text="Админ-панель", callback_data="sub_admin_panel")])
    await message.answer("Раздел: Инструменты", reply_markup=kb)


# --- СВЯЗУЮЩИЕ КОЛЛБЭКИ ПОДМЕНЮ ---

@dp.callback_query(F.data == "sub_my_accounts")
async def sub_my_accs_cb(cb: types.CallbackQuery):
    await show_my_accounts(cb)

@dp.callback_query(F.data == "sub_add_account")
async def sub_add_acc_cb(cb: types.CallbackQuery, state: FSMContext):
    await add_account_start(cb.message, state)

@dp.callback_query(F.data == "sub_mass_edit")
async def sub_mass_edit_cb(cb: types.CallbackQuery, state: FSMContext):
    await mass_edit_start(cb.message, state)

@dp.callback_query(F.data == "sub_check_accounts")
async def sub_check_accs_cb(cb: types.CallbackQuery):
    await run_account_checker(cb.message)

@dp.callback_query(F.data == "sub_start_mailing")
async def sub_start_mail_cb(cb: types.CallbackQuery, state: FSMContext):
    await start_mailing_flow(cb.message, state)

@dp.callback_query(F.data == "sub_list_mailings")
async def sub_list_mail_cb(cb: types.CallbackQuery):
    await show_mailings_list_cmd(cb.message)

@dp.callback_query(F.data == "sub_user_search")
async def sub_user_search_cb(cb: types.CallbackQuery, state: FSMContext):
    await start_user_msg_search(cb.message, state)

@dp.callback_query(F.data == "sub_direct_chat")
async def sub_direct_chat_cb(cb: types.CallbackQuery, state: FSMContext):
    await start_direct_chat_flow(cb.message, state)

@dp.callback_query(F.data == "sub_phone_search")
async def sub_phone_search_cb(cb: types.CallbackQuery, state: FSMContext):
    await phone_search_cmd(cb.message, state)

@dp.callback_query(F.data == "sub_comments_parser")
async def sub_comments_cb(cb: types.CallbackQuery):
    await ask_channel(cb.message)

@dp.callback_query(F.data == "sub_unpack_archive")
async def sub_unpack_cb(cb: types.CallbackQuery, state: FSMContext):
    await unpack_archive_start(cb.message, state)

@dp.callback_query(F.data == "sub_admin_panel")
async def sub_admin_cb(cb: types.CallbackQuery):
    await admin_panel_cmd(cb.message)


# =========================================================
# START И АДМИН-ПАНЕЛЬ
# =========================================================

@dp.message(CommandStart())
@dp.message(Command("menu"))
@dp.message(Command("grant"))
async def start_cmd(message: types.Message, state: FSMContext):
    await state.clear()
    user_id = message.from_user.id
    set_user_access_status(user_id, "approved")

    await message.answer(
        "Панель управления открыта.\nВыберите нужный раздел в меню ниже:",
        reply_markup=main_keyboard(user_id),
        parse_mode="HTML"
    )


@dp.callback_query(F.data.startswith("adm_app:"))
async def approve_user_callback(callback: types.CallbackQuery):
    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "approved")
    await callback.message.edit_text(f"Доступ разрешен пользователю <code>{target_user_id}</code>.", parse_mode="HTML")
    try:
        await bot.send_message(target_user_id, "Вам разрешен доступ к боту! Все функции теперь доступны.", reply_markup=main_keyboard(target_user_id), parse_mode="HTML")
    except Exception:
        pass


@dp.callback_query(F.data.startswith("adm_den:"))
async def deny_user_callback(callback: types.CallbackQuery):
    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "denied")
    await callback.message.edit_text(f"Доступ запрещен пользователю <code>{target_user_id}</code>.", parse_mode="HTML")


@dp.message(F.text == "Админ-панель")
async def admin_panel_cmd(message: types.Message):
    users = get_all_managed_users()
    if not users:
        await message.answer("Список пользователей пуст.", reply_markup=main_keyboard(ADMIN_ID))
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for uid, status in users:
        label = f"[{status.upper()}] Пользователь {uid}"
        kb.inline_keyboard.append([InlineKeyboardButton(text=label, callback_data=f"adm_user:{uid}")])

    await message.answer("Панель Администратора:", reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("adm_user:"))
async def process_adm_user_manage(callback: types.CallbackQuery):
    target_user_id = int(callback.data.split(":")[1])
    status = get_user_access_status(target_user_id)

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    if status == "approved":
        kb.inline_keyboard.append([InlineKeyboardButton(text="Заблокировать", callback_data=f"adm_revoke:{target_user_id}")])
    else:
        kb.inline_keyboard.append([InlineKeyboardButton(text="Выдать доступ", callback_data=f"adm_grant:{target_user_id}")])

    kb.inline_keyboard.append([InlineKeyboardButton(text="Назад", callback_data="adm_back_list")])
    await callback.message.edit_text(f"Пользователь: <code>{target_user_id}</code>\nСтатус: <b>{status}</b>",
                                     reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("adm_revoke:"))
async def process_adm_revoke(callback: types.CallbackQuery):
    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "denied")
    await callback.answer("Заблокирован", show_alert=True)
    await process_adm_user_manage(callback)


@dp.callback_query(F.data.startswith("adm_grant:"))
async def process_adm_grant(callback: types.CallbackQuery):
    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "approved")
    await callback.answer("Разрешен", show_alert=True)
    await process_adm_user_manage(callback)


@dp.callback_query(F.data == "adm_back_list")
async def process_adm_back_list(callback: types.CallbackQuery):
    users = get_all_managed_users()
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for uid, status in users:
        label = f"[{status.upper()}] Пользователь {uid}"
        kb.inline_keyboard.append([InlineKeyboardButton(text=label, callback_data=f"adm_user:{uid}")])
    await callback.message.edit_text("Панель Администратора:", reply_markup=kb, parse_mode="HTML")


# =========================================================
# СУПЕР-СКРИПТ: ОТКРЫТИЕ ДИАЛОГА И ОТПРАВКА СООБЩЕНИЯ ПО ID
# =========================================================

async def start_direct_chat_flow(message: types.Message, state: FSMContext):
    await state.clear()
    await state.set_state(DirectChatSG.waiting_for_target_id)
    await message.answer(
        "Открыть диалог или написать пользователю по ID:\n\n"
        "Отправьте чистый цифровой <b>Telegram ID</b> пользователя.\n\n"
        "<i>Пример: <code>123456789</code></i>",
        parse_mode="HTML"
    )


@dp.message(DirectChatSG.waiting_for_target_id, F.text)
async def process_direct_chat_id_input(message: types.Message, state: FSMContext):
    target_text = message.text.strip()
    if not target_text.isdigit():
        await message.answer("Введите чистый цифровой ID (только цифры):")
        return

    target_id = int(target_text)
    await state.update_data(target_id=target_id)
    await state.set_state(DirectChatSG.waiting_for_direct_msg)

    # Веб-ссылка t.me/user?id=... официально поддерживается в Inline-кнопках
    profile_url = f"https://t.me/user?id={target_id}"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Открыть профиль пользователя", url=profile_url)],
        [InlineKeyboardButton(text="Отмена", callback_data="cancel_direct_msg")]
    ])

    await message.answer(
        f"Пользователь ID: <code>{target_id}</code>\n\n"
        f"1. Нажмите на кнопку выше, чтобы открыть его профиль в Telegram.\n\n"
        f"2. Либо отправьте сообщение текстом ниже — бот попытается передать его пользователю <code>{target_id}</code> с вашего аккаунта.",
        reply_markup=kb,
        parse_mode="HTML"
    )


@dp.message(DirectChatSG.waiting_for_direct_msg, F.text)
async def process_send_direct_msg(message: types.Message, state: FSMContext):
    data = await state.get_data()
    target_id = data.get("target_id")
    text_to_send = message.text.strip()

    status_msg = await message.answer(f"Подключение аккаунта и отправка сообщения пользователю <code>{target_id}</code>...", parse_mode="HTML")

    parser_client, should_disconnect = await get_parser_client(message.from_user.id)

    if not parser_client:
        await status_msg.edit_text("Нет доступных аккаунтов для отправки. Добавьте аккаунт.")
        await state.clear()
        return

    try:
        sent = False
        target_entity = await resolve_telethon_user(parser_client, str(target_id))
        
        if target_entity:
            await parser_client.send_message(target_entity, text_to_send)
            sent = True
        else:
            try:
                await parser_client.send_message(target_id, text_to_send)
                sent = True
            except Exception:
                pass

        if sent:
            await status_msg.edit_text(
                f"Сообщение успешно отправлено пользователю <code>{target_id}</code> с вашего аккаунта!\n\n"
                f"Текст:\n<i>{html.escape(text_to_send)}</i>",
                parse_mode="HTML"
            )
        else:
            profile_url = f"https://t.me/user?id={target_id}"
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Открыть профиль", url=profile_url)]])
            await status_msg.edit_text(
                f"Не удалось отправить сообщение с аккаунта (Telegram требует, чтобы аккаунт ранее встречал этот ID или юзер закрыл ЛС).\n\n"
                f"Вы можете открыть чат с ним вручную по кнопке ниже:",
                reply_markup=kb,
                parse_mode="HTML"
            )
    except Exception as e:
        profile_url = f"https://t.me/user?id={target_id}"
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Открыть профиль", url=profile_url)]])
        await status_msg.edit_text(
            f"Ошибка отправки: <code>{html.escape(str(e))}</code>\n\n"
            f"Вы можете написать ему напрямую в Telegram по кнопке ниже:",
            reply_markup=kb,
            parse_mode="HTML"
        )
    finally:
        if should_disconnect and parser_client:
            await parser_client.disconnect()
        await state.clear()


@dp.callback_query(F.data == "cancel_direct_msg")
async def cancel_direct_msg_cb(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text("Операция отменена.")


# =========================================================
# РАСПАКОВКА АРХИВОВ (ZIP И RAR ДО 2 ГБ ЧЕРЕЗ MTPROTO)
# =========================================================

@dp.message(F.text == "Распаковать архив")
async def unpack_archive_start(message: types.Message, state: FSMContext):
    if not await check_access(message):
        return
    await state.set_state(UnpackSG.waiting_for_archive)
    await message.answer(
        "Отправьте ZIP или RAR архив с файлами (до 2 ГБ):\n"
        "Бот извлечет все файлы (до 200 шт) и пришлет их вам обратно.",
        parse_mode="HTML"
    )


@dp.message(UnpackSG.waiting_for_archive, F.document)
async def process_unpack_archive(message: types.Message, state: FSMContext):
    doc = message.document
    filename_lower = doc.file_name.lower() if doc.file_name else ""

    is_zip = filename_lower.endswith('.zip') or doc.mime_type in ['application/zip', 'application/x-zip-compressed']
    is_rar = filename_lower.endswith('.rar') or doc.mime_type in ['application/x-rar', 'application/x-rar-compressed', 'application/vnd.rar']

    if not (is_zip or is_rar):
        await message.answer("Пожалуйста, отправьте файл формата .zip или .rar", parse_mode="HTML")
        return

    status_msg = await message.answer("Подключение аккаунта для загрузки...")

    ext = ".rar" if is_rar else ".zip"
    archive_path = os.path.join(TEMP_PHOTOS_DIR, f"unpack_{message.from_user.id}_{message.message_id}{ext}")
    extract_dir = os.path.join(TEMP_PHOTOS_DIR, f"ext_{message.from_user.id}_{message.message_id}")

    parser_client, should_disconnect = await get_parser_client(message.from_user.id)

    downloaded = False
    mtproto_error = None

    try:
        if parser_client:
            try:
                me = await parser_client.get_me()
                bot_handle = get_bot_handle()
                
                bot_peer = None
                if bot_handle:
                    try:
                        bot_peer = await parser_client.get_entity(bot_handle)
                        await parser_client.send_message(bot_peer, '/start')
                        await asyncio.sleep(1.0)
                    except Exception as e:
                        print(f"Ошибка /start боту: {e}")

                fw = await bot.copy_message(
                    chat_id=me.id,
                    from_chat_id=message.chat.id,
                    message_id=message.message_id
                )
                await asyncio.sleep(1.5)

                t_msg = None
                if bot_peer:
                    recent_msgs = await parser_client.get_messages(bot_peer, limit=1)
                    if recent_msgs:
                        t_msg = recent_msgs[0]

                if t_msg and t_msg.media:
                    await status_msg.edit_text("Скачивание крупного архива (до 2 ГБ) через MTProto...")
                    await parser_client.download_media(t_msg, file=archive_path)
                    downloaded = True
                else:
                    mtproto_error = "Не удалось получить файл из пересланного сообщения"
            except Exception as e:
                mtproto_error = str(e)
                print(f"Ошибка скачивания через MTProto: {e}")

        if not downloaded:
            if doc.file_size and doc.file_size <= 20 * 1024 * 1024:
                try:
                    await status_msg.edit_text("Скачивание архива через Bot API...")
                    await bot.download(doc, destination=archive_path)
                    downloaded = True
                except Exception as e:
                    mtproto_error = str(e)

        if not downloaded:
            if parser_client:
                await status_msg.edit_text(
                    f"Не удалось скачать архив через аккаунт.\n"
                    f"Ошибка: <code>{html.escape(mtproto_error or 'Таймаут подключения')}</code>",
                    parse_mode="HTML"
                )
            else:
                await status_msg.edit_text(
                    "Файл слишком большой (>20 МБ).\n"
                    "Не удалось подключить аккаунт. Проверьте статусы аккаунтов в разделе Чекер.",
                    parse_mode="HTML"
                )
            return

        if not os.path.exists(archive_path):
            await status_msg.edit_text("Не удалось скачать архив.")
            return

        await status_msg.edit_text("Распаковка файлов из архива...")
        os.makedirs(extract_dir, exist_ok=True)

        if is_rar:
            try:
                import rarfile
                if shutil.which("unar"):
                    rarfile.UNRAR_TOOL = "unar"
                elif shutil.which("bsdtar"):
                    rarfile.UNRAR_TOOL = "bsdtar"
            except ImportError:
                await status_msg.edit_text("На сервере не установлен модуль `rarfile`. Добавьте `rarfile` в requirements.txt.")
                return

            try:
                with rarfile.RarFile(archive_path, 'r') as rar_ref:
                    file_list = [f for f in rar_ref.namelist() if not f.endswith('/') and '__MACOSX' not in f]
                    if len(file_list) > 200:
                        await status_msg.edit_text("В архиве слишком много файлов (максимум 200 за раз).")
                        return
                    rar_ref.extractall(extract_dir)
            except Exception as e:
                await status_msg.edit_text(
                    f"Ошибка чтения .rar архива:\n<code>{html.escape(str(e))}</code>\n\n"
                    f"Если видна утилита: добавьте переменную NIXPACKS_APT_PKGS со значением unar",
                    parse_mode="HTML"
                )
                return
        else:
            with zipfile.ZipFile(archive_path, 'r') as zip_ref:
                file_list = [f for f in zip_ref.namelist() if not f.endswith('/') and '__MACOSX' not in f]
                
                if len(file_list) > 200:
                    await status_msg.edit_text("В архиве слишком много файлов (максимум 200 за раз).")
                    return
                
                zip_ref.extractall(extract_dir)

        extracted_files = []
        for root, _, files in os.walk(extract_dir):
            if '__MACOSX' in root:
                continue
            for file in files:
                if not file.startswith('.'):
                    extracted_files.append(os.path.join(root, file))

        if not extracted_files:
            await status_msg.edit_text("В архиве не найдено подходящих файлов.")
            return

        await status_msg.edit_text(f"Распаковано <b>{len(extracted_files)}</b> файлов. Отправка в чат...", parse_mode="HTML")

        for file_path in extracted_files:
            file_name = os.path.basename(file_path)
            file_size = os.path.getsize(file_path)

            if file_size > 2 * 1024 * 1024 * 1024:
                await message.answer(f"Файл <code>{html.escape(file_name)}</code> превышает 2 ГБ.", parse_mode="HTML")
                continue

            if file_size > 50 * 1024 * 1024 and parser_client:
                try:
                    await parser_client.send_file(message.chat.id, file=file_path, caption=file_name)
                except Exception as e:
                    await message.answer(f"Ошибка отправки файла {file_name}: {e}")
            else:
                try:
                    inp_file = FSInputFile(file_path, filename=file_name)
                    await message.answer_document(inp_file)
                except Exception:
                    if parser_client:
                        await parser_client.send_file(message.chat.id, file=file_path, caption=file_name)

            await asyncio.sleep(0.4)

        await status_msg.delete()

    except Exception as e:
        await status_msg.edit_text(f"Ошибка при распаковке архива:\n<code>{html.escape(str(e))}</code>", parse_mode="HTML")
    finally:
        if parser_client and should_disconnect:
            try: await parser_client.disconnect()
            except Exception: pass
        if os.path.exists(archive_path):
            try: os.remove(archive_path)
            except Exception: pass
        if os.path.exists(extract_dir):
            try: shutil.rmtree(extract_dir)
            except Exception: pass
        await state.clear()


# =========================================================
# СПИСОК И УДАЛЕНИЕ РАССЫЛОК
# =========================================================

@dp.message(F.text == "Список рассылок")
async def show_mailings_list_cmd(message: types.Message):
    if not await check_access(message):
        return
    mailings = get_user_mailings(message.from_user.id)
    if not mailings:
        await message.answer("Рассылок пока нет.", reply_markup=main_keyboard(message.from_user.id))
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for m_id, phone, status, total, success, failed, text_prev, _, _ in mailings:
        st_icon = "[В РАБОТЕ]" if status == 'running' else (
            "[ЗАВЕРШЕНО]" if status == 'completed' else ("[ОСТАНОВЛЕНО]" if status == 'stopped' else "[ОШИБКА]"))
        kb.inline_keyboard.append([
            InlineKeyboardButton(text=f"{st_icon} #{m_id} | {phone} | {success}/{total}",
                                 callback_data=f"mail_info:{m_id}")
        ])

    kb.inline_keyboard.append([InlineKeyboardButton(text="Очистить историю", callback_data="clear_all_mailings")])

    await message.answer("Ваши рассылки:", reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("mail_info:"))
async def show_mailing_detail_callback(callback: types.CallbackQuery):
    m_id = int(callback.data.split(":")[1])
    m_data = get_mailing_by_id(m_id, callback.from_user.id)
    if not m_data:
        await callback.answer("Рассылка не найдена", show_alert=True)
        return

    m_id, phone, status, total, success, failed, text_prev, start_time, ended_time = m_data
    info_text = (
        f"Рассылка #{m_id}\n"
        f"Аккаунт: <code>{html.escape(phone)}</code>\n"
        f"Статус: <b>{status}</b>\n"
        f"Успешно: <b>{success}</b> | Ошибки: <b>{failed}</b> из <b>{total}</b>\n"
        f"Текст: <i>{html.escape(text_prev[:60])}...</i>"
    )

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    if status == 'running':
        kb.inline_keyboard.append([InlineKeyboardButton(text="Остановить", callback_data=f"stop_mail:{m_id}")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Удалить рассылку", callback_data=f"del_mail:{m_id}")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Назад", callback_data="mail_list_back")])
    await callback.message.edit_text(info_text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("del_mail:"))
async def delete_single_mailing_callback(callback: types.CallbackQuery):
    m_id = int(callback.data.split(":")[1])
    delete_mailing_record(m_id, callback.from_user.id)
    await callback.answer("Рассылка удалена", show_alert=True)
    await mail_list_back_callback(callback)


@dp.callback_query(F.data == "clear_all_mailings")
async def clear_all_mailings_callback(callback: types.CallbackQuery):
    clear_user_mailings(callback.from_user.id)
    await callback.answer("Вся история рассылок очищена", show_alert=True)
    await callback.message.edit_text("История рассылок очищена.", reply_markup=None)


@dp.callback_query(F.data.startswith("stop_mail:"))
async def stop_specific_mailing_callback(callback: types.CallbackQuery):
    m_id = int(callback.data.split(":")[1])
    if m_id in active_mailing_tasks:
        active_mailing_tasks[m_id] = False
        await callback.answer("Запрос на остановку отправлен", show_alert=True)
    await show_mailing_detail_callback(callback)


@dp.callback_query(F.data == "mail_list_back")
async def mail_list_back_callback(callback: types.CallbackQuery):
    mailings = get_user_mailings(callback.from_user.id)
    if not mailings:
        await callback.message.edit_text("Рассылок пока нет.")
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for m_id, phone, status, total, success, failed, text_prev, _, _ in mailings:
        st_icon = "[В РАБОТЕ]" if status == 'running' else (
            "[ЗАВЕРШЕНО]" if status == 'completed' else ("[ОСТАНОВЛЕНО]" if status == 'stopped' else "[ОШИБКА]"))
        kb.inline_keyboard.append([
            InlineKeyboardButton(text=f"{st_icon} #{m_id} | {phone} | {success}/{total}",
                                 callback_data=f"mail_info:{m_id}")
        ])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Очистить историю", callback_data="clear_all_mailings")])
    await callback.message.edit_text("Ваши рассылки:", reply_markup=kb, parse_mode="HTML")


# =========================================================
# ЧЕКЕР АККАУНТОВ
# =========================================================

@dp.message(F.text == "Чекер аккаунтов")
async def run_account_checker(message: types.Message):
    if not await check_access(message):
        return

    accounts = get_user_accounts(message.from_user.id)
    if not accounts:
        await message.answer("Нет аккаунтов для проверки.")
        return

    status_msg = await message.answer(f"Проверка {len(accounts)} аккаунтов...")
    semaphore = asyncio.Semaphore(5)

    async def check_task(acc):
        acc_id, phone, session_str, last_mailed, first_name, last_name, username = acc
        async with semaphore:
            emoji, desc = await check_account_full_status(session_str, acc_id=acc_id)
            return acc_id, phone, emoji, desc, first_name, last_name, username

    results = await asyncio.gather(*[check_task(acc) for acc in accounts])

    report_lines = []
    has_yellow, has_red = False, False
    for acc_id, phone, emoji, desc, first_name, last_name, username in results:
        disp_name = format_account_display_name(phone, first_name, last_name, username, emoji=emoji)
        report_lines.append(f"<code>{html.escape(disp_name)}</code> — {desc}")
        if emoji == "[Спам-блок]":
            has_yellow = True
        elif emoji in ["[Заблокирован]", "[Неактивен]", "[Ошибка]"]:
            has_red = True

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    if has_yellow:
        kb.inline_keyboard.append(
            [InlineKeyboardButton(text="Апелляция для спам-блоков", callback_data="appeal_all_yellow")])
    if has_red:
        kb.inline_keyboard.append([InlineKeyboardButton(text="Удалить невалидные", callback_data="clean_dead_accs")])

    await status_msg.edit_text(
        "Результаты проверки:\n\n" + "\n".join(report_lines),
        reply_markup=kb if (has_red or has_yellow) else None,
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
        acc_id, phone, session_str, _, first_name, last_name, username = acc
        async with semaphore:
            emoji, _ = await check_account_full_status(session_str, acc_id=acc_id)
            if emoji == "[Спам-блок]":
                status, text, verification_url = await run_spambot_dialog_phase1(session_str)
                disp = format_account_display_name(phone, first_name, last_name, username, emoji=emoji)
                return acc_id, disp, status, text, verification_url
            return acc_id, phone, 'skip', None, None

    results = await asyncio.gather(*[appeal_task(acc) for acc in accounts])
    
    report_lines = []
    kb = InlineKeyboardMarkup(inline_keyboard=[])

    for acc_id, disp, status, text, url in results:
        if status == 'needs_verification' and url:
            report_lines.append(f"<code>{html.escape(disp)}</code>:\nКапча: {url}")
            kb.inline_keyboard.append([
                InlineKeyboardButton(text=f"Я прошёл капчу ({disp})", callback_data=f"finish_appeal:{acc_id}")
            ])
        elif status == 'completed':
            report_lines.append(f"<code>{html.escape(disp)}</code>: {text}")
        elif status in ['clean', 'pending']:
            report_lines.append(f"<code>{html.escape(disp)}</code>: {text}")

    if not report_lines:
        await callback.message.edit_text("Аккаунты со спам-блоком не найдены.")
        return

    kb.inline_keyboard.append([InlineKeyboardButton(text="К аккаунтам", callback_data="acc_list")])

    await callback.message.edit_text(
        "Результаты запуска ИИ-апелляций:\n\n" + "\n\n".join(report_lines),
        reply_markup=kb,
        parse_mode="HTML"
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
        if emoji in ["[Заблокирован]", "[Неактивен]", "[Ошибка]"]:
            delete_account_from_db(acc[0], callback.from_user.id)
            deleted += 1

    await callback.message.edit_text(f"Удалено невалидных аккаунтов: <b>{deleted}</b>", parse_mode="HTML")


# =========================================================
# ДОБАВЛЕНИЕ АККАУНТА С АВТОМАТИЧЕСКИМ /START
# =========================================================

@dp.message(F.text == "Добавить аккаунт")
async def add_account_start(message: types.Message, state: FSMContext):
    if not await check_access(message):
        return

    count = count_user_accounts(message.from_user.id)
    if count >= MAX_ACCOUNTS_PER_USER:
        await message.answer(f"Лимит в {MAX_ACCOUNTS_PER_USER} аккаунтов достигнут.")
        return

    await state.clear()
    await state.set_state(AddAccountSG.waiting_for_phone)
    await message.answer("Введите номер телефона:\nПример: <code>+380991234567</code>", parse_mode="HTML")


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
        await status_msg.edit_text(f"Введите код из Telegram для <code>{html.escape(phone)}</code>:",
                                   parse_mode="HTML")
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
            f"Аккаунт {html.escape(phone)} успешно добавлен!\n"
            f"Автоматический диалог с ботом инициализирован.",
            reply_markup=main_keyboard(message.from_user.id),
            parse_mode="HTML"
        )
    except SessionPasswordNeededError:
        await state.set_state(AddAccountSG.waiting_for_2fa)
        await status_msg.edit_text("Введите пароль 2FA:", parse_mode="HTML")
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
            f"Аккаунт {html.escape(phone)} успешно добавлен!\n"
            f"Автоматический диалог с ботом инициализирован.",
            reply_markup=main_keyboard(message.from_user.id),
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

@dp.message(F.text == "Мои аккаунты")
async def show_my_accounts_cmd(message: types.Message):
    if not await check_access(message):
        return
    await show_my_accounts(message)


async def show_my_accounts(event: Union[types.Message, types.CallbackQuery]):
    if not await check_access(event):
        return

    user_id = event.from_user.id
    accounts = get_user_accounts(user_id)

    target_msg = event.message if isinstance(event, types.CallbackQuery) else None

    if not accounts:
        text = "У вас нет привязанных аккаунтов."
        if target_msg:
            await target_msg.edit_text(text)
        else:
            await event.answer(text, reply_markup=main_keyboard(user_id))
        return

    if target_msg:
        await target_msg.edit_text("Загрузка аккаунтов...")
    else:
        target_msg = await event.answer("Загрузка аккаунтов...")

    async def get_acc_btn(acc):
        acc_id, phone, session_str, _, first_name, last_name, username = acc
        emoji = await get_account_status_emoji(session_str, acc_id=acc_id)
        disp_name = format_account_display_name(phone, first_name, last_name, username, emoji=emoji)
        return [InlineKeyboardButton(text=disp_name, callback_data=f"acc_info:{acc_id}")]

    buttons = await asyncio.gather(*[get_acc_btn(acc) for acc in accounts])
    kb = InlineKeyboardMarkup(inline_keyboard=list(buttons))

    await target_msg.edit_text(f"Мои аккаунты ({len(accounts)}/{MAX_ACCOUNTS_PER_USER}):", reply_markup=kb,
                               parse_mode="HTML")


@dp.callback_query(F.data.startswith("acc_info:"))
async def process_account_info(callback: types.CallbackQuery):
    if not await check_access(callback):
        return
    acc_id = int(callback.data.split(":")[1])
    acc_data = get_account_by_id(acc_id, callback.from_user.id)

    if not acc_data:
        await callback.answer("Аккаунт не найден", show_alert=True)
        return

    _, phone, session_str, last_mailed, _, _, _ = acc_data
    await callback.message.edit_text("Получение данных...")

    client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
    try:
        await client.connect()
    except Exception:
        client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=None, timeout=10, connection_retries=2)
        await client.connect()

    try:
        if not await client.is_user_authorized():
            await callback.message.edit_text(f"Неактивен <code>{html.escape(phone)}</code>",
                                             reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                                                 InlineKeyboardButton(text="Удалить",
                                                                      callback_data=f"acc_del:{acc_id}")
                                             ]]), parse_mode="HTML")
            return

        me = await client.get_me()
        if me:
            update_account_profile_info(acc_id, me.first_name, me.last_name, me.username)

        info_text = (
            f"Телефон: <code>{html.escape(phone)}</code>\n"
            f"Имя: {html.escape(me.first_name or '')} {html.escape(me.last_name or '')}\n"
            f"Юзернейм: @{me.username if me.username else 'Нет'}\n"
            f"ID: <code>{me.id}</code>\n"
            f"Последняя рассылка: <code>{format_datetime(last_mailed)}</code>"
        )

        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Получить код входа", callback_data=f"get_code:{acc_id}")],
            [InlineKeyboardButton(text="Снять спамблок", callback_data=f"acc_appeal:{acc_id}")],
            [InlineKeyboardButton(text="Удалить", callback_data=f"acc_del:{acc_id}")],
            [InlineKeyboardButton(text="К списку", callback_data="acc_list")]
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

    _, phone, session_str, _, _, _, _ = acc_data
    await callback.message.edit_text(
        f"Подключение к <code>{html.escape(phone)}</code> и проверка сообщений от Telegram...",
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
            await callback.message.edit_text("Сессия аккаунта недействительна.", parse_mode="HTML")
            return

        res = await fetch_telegram_login_code(client)
        if res:
            code, full_text = res
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="К аккаунту", callback_data=f"acc_info:{acc_id}")]])
            await callback.message.edit_text(
                f"Код входа Telegram для {html.escape(phone)}:\n\n"
                f"<code>{code}</code>\n\n"
                f"Текст сообщения от Telegram:\n<i>{html.escape(full_text)}</i>",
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
                    f"Ожидание кода входа для {html.escape(phone)} ({remaining} сек)...\n\n"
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
                            f"КОД ПОЛУЧЕН!\n\n"
                            f"Код входа для <code>{html.escape(phone)}</code>:\n"
                            f"<code>{code}</code>\n\n"
                            f"Сообщение от Telegram:\n<i>{html.escape(latest_m.text)}</i>",
                            reply_markup=kb_done,
                            parse_mode="HTML"
                        )
                        return

        kb_timeout = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Попробовать снова", callback_data=f"get_code:{acc_id}")],
            [InlineKeyboardButton(text="К аккаунту", callback_data=f"acc_info:{acc_id}")]
        ])
        await callback.message.edit_text(
            f"Время ожидания истекло (120 сек).\nКод от Telegram не поступал. Попробуйте запросить код заново.",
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
            [InlineKeyboardButton(text="Я прошёл капчу", callback_data=f"finish_appeal:{acc_id}")],
            [InlineKeyboardButton(text="К аккаунту", callback_data=f"acc_info:{acc_id}")]
        ])
        await callback.message.edit_text(verification_url, reply_markup=kb, disable_web_page_preview=False)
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

    await callback.message.edit_text("ИИ завершает диалог с @SpamBot до подтверждения...")
    ok, text = await run_spambot_dialog_phase2(acc_data[2])

    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="К аккаунту", callback_data=f"acc_info:{acc_id}")]])
    await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data == "acc_list")
async def back_to_account_list(callback: types.CallbackQuery):
    await show_my_accounts(callback)


@dp.callback_query(F.data.startswith("acc_del:"))
async def process_account_delete(callback: types.CallbackQuery):
    if not await check_access(callback):
        return
    acc_id = int(callback.data.split(":")[1])
    delete_account_from_db(acc_id, callback.from_user.id)
    await callback.answer("Удалено", show_alert=True)
    await back_to_account_list(callback)


# =========================================================
# МАССОВОЕ УПРАВЛЕНИЕ ПРОФИЛЯМИ (MASS PROFILE EDIT)
# =========================================================

@dp.message(F.text.in_({"Управление профилями", "Управление аккаунтами"}))
async def mass_edit_start(message: types.Message, state: FSMContext):
    if not await check_access(message):
        return

    accounts = get_user_accounts(message.from_user.id)
    if not accounts:
        await message.answer("У вас нет привязанных аккаунтов.", reply_markup=main_keyboard(message.from_user.id))
        return

    await state.clear()
    await state.set_state(MassEditSG.selecting_scope)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"Для ВСЕХ аккаунтов ({len(accounts)} шт)", callback_data="mass_scope:all")]
    ])

    for acc in accounts:
        acc_id, phone, _, _, first_name, last_name, username = acc
        disp_name = format_account_display_name(phone, first_name, last_name, username)
        kb.inline_keyboard.append([InlineKeyboardButton(text=f"Аккаунт: {disp_name}", callback_data=f"mass_scope:{acc_id}")])

    kb.inline_keyboard.append([InlineKeyboardButton(text="Отмена", callback_data="mass_action:cancel")])

    await message.answer(
        "Управление профилями:\n\n"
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
        [InlineKeyboardButton(text="Отмена", callback_data="mass_action:cancel")]
    ])

    scope_text = "Все аккаунты" if scope == "all" else "Выбранный аккаунт"
    await callback.message.edit_text(
        f"Цель: {scope_text}\n\n"
        "Выберите действие:",
        reply_markup=kb,
        parse_mode="HTML"
    )


@dp.callback_query(MassEditSG.choosing_action, F.data.startswith("mass_action:"))
async def process_mass_action_choice(callback: types.CallbackQuery, state: FSMContext):
    action = callback.data.split(":")[1]

    if action == "cancel":
        await state.clear()
        await callback.message.edit_text("Операция отменена.")
        return

    if action == "names_bio":
        await state.set_state(MassEditSG.waiting_for_names_bio)
        await callback.message.edit_text(
            "Введите Имя, Фамилию и Bio через разделитель |\n\n"
            "Поддерживается рандомизация Spintax `{...}`:\n\n"
            "Формат:\n"
            "<code>Имя | Фамилия | Описание профиля (Bio)</code>\n\n"
            "Пример ввода:\n"
            "<code>{Алексей|Дмитрий|Максим} | {Иванов|Петров|Смирнов} | {Менеджер|Специалист} по связи: @my_channel</code>\n\n"
            "<i>(Если фамилию или bio менять не нужно, оставьте место пустым, например: <code>{Иван|Сергей} || </code>)</i>",
            parse_mode="HTML"
        )

    elif action == "avatars":
        await state.update_data(photo_paths=[])
        await state.set_state(MassEditSG.waiting_for_photos)
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Запустить смену аватарок", callback_data="start_mass_avatars")],
            [InlineKeyboardButton(text="Отмена", callback_data="mass_action:cancel")]
        ])
        await callback.message.edit_text(
            "Отправьте фото для аватарок (от 1 до 20 шт):\n"
            "Бот распределит фото между выбранными аккаунтами.\n\n"
            "Загружено: <b>0</b> шт.\n\n"
            "После отправки нажмите кнопку «Запустить смену аватарок».",
            reply_markup=kb,
            parse_mode="HTML"
        )

    elif action == "usernames":
        await state.set_state(MassEditSG.waiting_for_usernames)
        await callback.message.edit_text(
            "Задание юзернеймов:\n\n"
            "Вариант 1 (Список): Введите список @usernames столбиком.\n"
            "Вариант 2 (Генерация): Введите префикс с ключевым словом <code>{rand}</code>, например:\n"
            "<code>crypto_lead_{rand}</code> — создаст юзернейм вида <code>crypto_lead_x8f9a2</code>\n\n"
            "Введите данные:",
            parse_mode="HTML"
        )

    elif action == "2fa":
        await state.set_state(MassEditSG.waiting_for_2fa)
        await callback.message.edit_text(
            "Установка 2FA Пароля:\n\n"
            "Введите новый пароль (и через знак <code>|</code> подсказку, если нужно):\n"
            "Пример: <code>MySecurePassword123! | Мой пароль</code>",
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

    if scope == "all":
        accounts = get_user_accounts(message.from_user.id)
    else:
        acc = get_account_by_id(int(scope), message.from_user.id)
        accounts = [acc] if acc else []

    status_msg = await message.answer(f"Обновление профилей для <b>{len(accounts)}</b> аккаунтов...", parse_mode="HTML")
    success, failed = 0, 0

    for acc in accounts:
        acc_id, phone, session_str, _, _, _, _ = acc
        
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
                failed += 1
        except Exception as e:
            print(f"Ошибка при обновлении профиля {phone}: {e}")
            failed += 1
        finally:
            await client.disconnect()

        await asyncio.sleep(1.5)

    await status_msg.edit_text(
        f"Обновление профилей завершено!\n\n"
        f"Успешно: <b>{success}</b>\n"
        f"Ошибки: <b>{failed}</b>",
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
        [InlineKeyboardButton(text="Отмена", callback_data="mass_action:cancel")]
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

    if scope == "all":
        accounts = get_user_accounts(callback.from_user.id)
    else:
        acc = get_account_by_id(int(scope), callback.from_user.id)
        accounts = [acc] if acc else []

    await callback.message.edit_text(f"Загрузка аватарок на <b>{len(accounts)}</b> аккаунтов...", parse_mode="HTML")
    success, failed = 0, 0

    for acc in accounts:
        acc_id, phone, session_str, _, _, _, _ = acc
        chosen_photo = random.choice(photo_paths)

        client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
        try:
            await client.connect()
            if await client.is_user_authorized():
                file = await client.upload_file(chosen_photo)
                await client(UploadProfilePhotoRequest(file=file))
                success += 1
            else:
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
        f"Смена аватарок завершена!\n\n"
        f"Успешно: <b>{success}</b>\n"
        f"Ошибки: <b>{failed}</b>",
        parse_mode="HTML"
    )
    await state.clear()


@dp.message(MassEditSG.waiting_for_usernames, F.text)
async def process_usernames_input(message: types.Message, state: FSMContext):
    data = await state.get_data()
    scope = data.get("target_scope", "all")
    text = message.text.strip()

    if scope == "all":
        accounts = get_user_accounts(message.from_user.id)
    else:
        acc = get_account_by_id(int(scope), message.from_user.id)
        accounts = [acc] if acc else []

    status_msg = await message.answer(f"Установка юзернеймов для <b>{len(accounts)}</b> аккаунтов...", parse_mode="HTML")
    success, failed = 0, 0

    is_pattern = "{rand}" in text
    usernames_list = [u.strip().lstrip("@") for u in text.split("\n") if u.strip()]

    for idx, acc in enumerate(accounts):
        acc_id, phone, session_str, _, _, _, _ = acc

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
        f"Установка юзернеймов завершена!\n\n"
        f"Успешно: <b>{success}</b>\n"
        f"Ошибки / Занято: <b>{failed}</b>",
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

    if scope == "all":
        accounts = get_user_accounts(message.from_user.id)
    else:
        acc = get_account_by_id(int(scope), message.from_user.id)
        accounts = [acc] if acc else []

    status_msg = await message.answer(f"Установка 2FA пароля для <b>{len(accounts)}</b> аккаунтов...", parse_mode="HTML")
    success, failed = 0, 0

    for acc in accounts:
        acc_id, phone, session_str, _, _, _, _ = acc

        client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
        try:
            await client.connect()
            if await client.is_user_authorized():
                await client.edit_2fa_password(new_password=new_password, hint=hint)
                success += 1
            else:
                failed += 1
        except Exception as e:
            print(f"Ошибка смены 2FA для {phone}: {e}")
            failed += 1
        finally:
            await client.disconnect()

        await asyncio.sleep(1.5)

    await status_msg.edit_text(
        f"Настройка 2FA завершена!\n\n"
        f"Пароль: <code>{html.escape(new_password)}</code>\n"
        f"Успешно: <b>{success}</b>\n"
        f"Ошибки: <b>{failed}</b>",
        parse_mode="HTML"
    )
    await state.clear()


# =========================================================
# РАССЫЛКА
# =========================================================

@dp.message(F.text == "Новая рассылка")
async def start_mailing_flow(message: types.Message, state: FSMContext):
    if not await check_access(message):
        return

    await state.clear()
    
    accounts = get_user_accounts(message.from_user.id)
    if not accounts and ADMIN_ID and message.from_user.id != ADMIN_ID:
        accounts = get_user_accounts(ADMIN_ID)

    if not accounts:
        await message.answer("В системе нет доступных аккаунтов для рассылки.")
        return

    status_msg = await message.answer("Сканирование аккаунтов...")

    async def get_btn(acc):
        acc_id, phone, session_str, last_mailed, first_name, last_name, username = acc
        emoji = await get_account_status_emoji(session_str, acc_id=acc_id)
        disp_name = format_account_display_name(phone, first_name, last_name, username, emoji=emoji)
        return [InlineKeyboardButton(text=disp_name, callback_data=f"mail_acc:{acc_id}")]

    buttons = await asyncio.gather(*[get_btn(acc) for acc in accounts])
    kb = InlineKeyboardMarkup(inline_keyboard=list(buttons))

    await state.set_state(MailingSG.selecting_account)
    await status_msg.edit_text("Выберите аккаунт для рассылки:", reply_markup=kb, parse_mode="HTML")


@dp.callback_query(MailingSG.selecting_account, F.data.startswith("mail_acc:"))
async def select_account_for_mail(callback: types.CallbackQuery, state: FSMContext):
    acc_id = int(callback.data.split(":")[1])

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Перейти к тексту", callback_data="mail_media_done")],
        [InlineKeyboardButton(text="Без медиа", callback_data="mail_media_skip")]
    ])

    prompt_msg = await callback.message.edit_text(
        "Загрузка фото/видео (До 20 шт):\nДобавлено: <b>0</b>\n\nОтправляйте медиа любого размера или нажмите «Перейти к тексту».",
        reply_markup=kb,
        parse_mode="HTML"
    )

    await state.update_data(acc_id=acc_id, media_msg_ids=[], prompt_msg_id=prompt_msg.message_id)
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
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="Перейти к тексту", callback_data="mail_media_done")]])
        try:
            await bot.edit_message_text(
                f"Загрузка материалов:\nДобавлено: <b>{count}</b> файлов (объединятся в 1 альбом)\n\nОтправляйте ещё или нажмите кнопку.",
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
        "Введите текст сообщения:\n\n"
        "Поддерживается рандомизация (Spintax):\n"
        "<code>{Привет|Здравствуйте|Добрый день}</code>",
        parse_mode="HTML"
    )


@dp.message(MailingSG.waiting_for_text, F.text)
async def process_mailing_text(message: types.Message, state: FSMContext):
    await state.update_data(mail_text=message.text.strip())
    await state.set_state(MailingSG.waiting_for_targets)
    await message.answer("Отправьте список получателей столбиком (@username):", parse_mode="HTML")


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

    await state.update_data(targets=targets)
    await state.set_state(MailingSG.confirm)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Начать рассылку", callback_data="start_mailing_now")],
        [InlineKeyboardButton(text="Отмена", callback_data="cancel_mailing")]
    ])

    await message.answer(
        f"Подтверждение рассылки:\n"
        f"Получателей: <b>{len(targets)}</b>\n"
        f"Медиафайлов: <b>{len(media_msg_ids)}</b> (в 1 альбоме)\n"
        f"Длина текста: <b>{len(mail_text)}</b> символов\n"
        f"Режим: <b>Контакты + Авто-Архивирование чата</b>",
        reply_markup=kb,
        parse_mode="HTML"
    )


async def run_background_mailing(mailing_id: int, user_id: int, acc_id: int, media_msg_ids: List[int], mail_text: str,
                                 targets: List[str]):
    acc_data = get_account_by_id(acc_id, user_id)
    if not acc_data and ADMIN_ID:
        acc_data = get_account_by_id(acc_id, ADMIN_ID)
        
    if not acc_data:
        finish_mailing_record(mailing_id, 0, len(targets), 'error')
        return

    _, phone, session_str, _, first_name, last_name, username = acc_data
    disp_name = format_account_display_name(phone, first_name, last_name, username)

    active_mailing_tasks[mailing_id] = True
    
    current_proxy = get_random_proxy()
    client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=current_proxy, timeout=10, connection_retries=2)

    try:
        await client.connect()
    except Exception:
        client = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=None, timeout=10, connection_retries=2)
        try:
            await client.connect()
        except Exception:
            finish_mailing_record(mailing_id, 0, len(targets), 'error')
            active_mailing_tasks.pop(mailing_id, None)
            return

    success, failed = 0, 0
    was_cancelled = False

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
                    await asyncio.sleep(1.5)
                except Exception as e:
                    print(f"Ошибка обращения к боту: {e}")

            for msg_id in media_msg_ids:
                try:
                    await bot.copy_message(
                        chat_id=me.id,
                        from_chat_id=user_id,
                        message_id=msg_id
                    )
                    await asyncio.sleep(0.4)
                except Exception as e:
                    print(f"Ошибка копирования сообщения {msg_id}: {e}")

            await asyncio.sleep(1.5)

            forwarded_telethon_msgs = []
            if bot_peer:
                try:
                    recent_msgs = await client.get_messages(bot_peer, limit=len(media_msg_ids))
                    for m in reversed(recent_msgs):
                        if m and m.media:
                            forwarded_telethon_msgs.append(m)
                except Exception as e:
                    print(f"Ошибка получения сообщений в Telethon: {e}")

            if forwarded_telethon_msgs:
                try:
                    if len(forwarded_telethon_msgs) == 1:
                        uploaded = await client.send_file('me', file=forwarded_telethon_msgs[0])
                        saved_media_file = uploaded
                    else:
                        uploaded_album = await client.send_file('me', file=forwarded_telethon_msgs)
                        saved_media_file = uploaded_album
                except Exception as e:
                    print(f"Ошибка компоновки альбома: {e}")

        for target in targets:
            if not active_mailing_tasks.get(mailing_id, True):
                was_cancelled = True
                break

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
                except Exception as e:
                    print(f"Добавление в контакты {target}: {e}")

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

            except FloodWaitError as e:
                wait_time = e.seconds + 5
                print(f"FloodWait на {wait_time} сек. Аккаунт сохранен, ожидаем...")
                await asyncio.sleep(wait_time)
                continue

            except PeerFloodError:
                print(f"На аккаунте {phone} сработал спамблок. Остановка.")
                failed += 1
                break

            except RPCError as e:
                print(f"Ошибка Telethon RPC при отправке {target}: {e}")
                failed += 1

            except Exception as e:
                print(f"Ошибка отправки пользователю {target}: {e}")
                failed += 1
                if contact_added and target_entity:
                    try:
                        await client(DeleteContactsRequest(id=[target_entity.id]))
                    except Exception:
                        pass

            update_mailing_progress(mailing_id, success, failed, 'running')
            await asyncio.sleep(random.uniform(15.0, 30.0))

    finally:
        await client.disconnect()
        active_mailing_tasks.pop(mailing_id, None)

    final_status = 'stopped' if was_cancelled else 'completed'
    finish_mailing_record(mailing_id, success, failed, final_status)
    if success > 0:
        update_account_last_mailed(acc_id)

    try:
        await bot.send_message(
            user_id,
            f"Рассылка #{mailing_id} завершена!\nАккаунт: <code>{html.escape(disp_name)}</code>\nУспешно: <b>{success}</b> | Ошибки: <b>{failed}</b>",
            parse_mode="HTML"
        )
    except Exception:
        pass


@dp.callback_query(MailingSG.confirm, F.data == "start_mailing_now")
async def run_mailing(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    user_id = callback.from_user.id
    mailing_id = create_mailing_record(user_id, str(data["acc_id"]), len(data["targets"]), data["mail_text"])

    asyncio.create_task(
        run_background_mailing(
            mailing_id=mailing_id,
            user_id=user_id,
            acc_id=data["acc_id"],
            media_msg_ids=data.get("media_msg_ids", []),
            mail_text=data["mail_text"],
            targets=data["targets"]
        )
    )

    await state.clear()
    await callback.message.edit_text(
        f"Рассылка #{mailing_id} запущена!\nВсе медиа скомпонованы в 1 альбом.",
        parse_mode="HTML"
    )


@dp.callback_query(F.data == "cancel_mailing")
async def cancel_mailing(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text("Рассылка отменена.")


# =========================================================
# ПОИСК ПО НОМЕРАМ ТЕЛЕФОНОВ
# =========================================================

@dp.message(F.text == "Поиск по номерам")
async def phone_search_cmd(message: types.Message, state: FSMContext):
    if not await check_access(message):
        return

    await state.set_state(PhoneSearchSG.waiting_for_phones)
    await message.answer(
        "Поиск аккаунтов по номерам телефонов:\n\n"
        "Отправьте номера телефонов в столбик "
        "или загрузите .txt файл со списком номеров.\n\n"
        "Пример:\n"
        "<code>380991234567</code>\n"
        "<code>+79991234567</code>",
        parse_mode="HTML"
    )


@dp.message(PhoneSearchSG.waiting_for_phones, F.text | F.document)
async def process_phone_search_input(message: types.Message, state: FSMContext):
    if not await check_access(message):
        await state.clear()
        return

    phones_raw = []

    if message.document:
        if not message.document.file_name.endswith(('.txt', '.csv')):
            await message.answer("Пожалуйста, отправьте файл в формате .txt")
            return

        file_path = os.path.join(TEMP_PHOTOS_DIR, f"phones_{message.from_user.id}_{message.document.file_name}")
        await bot.download(message.document, destination=file_path)

        try:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                phones_raw = f.readlines()
        except Exception as e:
            await message.answer(f"Ошибка чтения файла: {html.escape(str(e))}")
            await state.clear()
            return
        finally:
            if os.path.exists(file_path):
                os.remove(file_path)
    elif message.text:
        phones_raw = message.text.strip().split("\n")

    cleaned_phones = []
    for line in phones_raw:
        line_clean = line.strip()
        if not line_clean:
            continue
        digits = re.sub(r'[^\d]', '', line_clean)
        if len(digits) >= 8:
            cleaned_phones.append(digits)

    cleaned_phones = list(dict.fromkeys(cleaned_phones))

    if not cleaned_phones:
        await message.answer("Номера телефонов не найдены. Попробуйте снова:")
        return

    status_msg = await message.answer(f"Начинаем обработку <b>{len(cleaned_phones)}</b> номеров...", parse_mode="HTML")

    sessions_to_use = []
    if SYSTEM_SESSION_ENV:
        sessions_to_use.append(SYSTEM_SESSION_ENV)

    user_accs = get_user_accounts(message.from_user.id)
    for acc in user_accs:
        sessions_to_use.append(acc[2])

    sessions_to_use = list(dict.fromkeys(sessions_to_use))

    if not sessions_to_use:
        await status_msg.edit_text(
            "Нет доступных аккаунтов. Добавьте хотя бы 1 аккаунт.",
            parse_mode="HTML"
        )
        await state.clear()
        return

    results = []
    found_with_username = 0
    found_without_username = 0

    session_idx = 0
    current_account_import_count = 0
    MAX_PER_ACCOUNT = 15

    async def get_next_working_client(start_idx):
        nonlocal session_idx
        for idx in range(start_idx, len(sessions_to_use)):
            sess = sessions_to_use[idx]
            c = TelegramClient(StringSession(sess), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5, connection_retries=1)
            try:
                await c.connect()
                if await c.is_user_authorized():
                    session_idx = idx
                    try:
                        saved_contacts = await c(GetContactsRequest(hash=0))
                        if hasattr(saved_contacts, 'users') and saved_contacts.users:
                            await c(DeleteContactsRequest(id=[u.id for u in saved_contacts.users]))
                    except Exception:
                        pass
                    return c
                await c.disconnect()
            except Exception:
                pass
        return None

    current_client = await get_next_working_client(0)

    if not current_client:
        await status_msg.edit_text("Ошибка: все привязанные аккаунты недействительны.")
        await state.clear()
        return

    try:
        chunk_size = 10
        consecutive_zero_results = 0

        for i in range(0, len(cleaned_phones), chunk_size):
            chunk = cleaned_phones[i:i + chunk_size]

            if current_account_import_count >= MAX_PER_ACCOUNT or consecutive_zero_results >= 2:
                try:
                    await current_client.disconnect()
                except Exception:
                    pass
                current_client = await get_next_working_client(session_idx + 1)
                current_account_import_count = 0
                consecutive_zero_results = 0

                if not current_client:
                    for r_ph in cleaned_phones[i:]:
                        results.append(r_ph)
                        found_without_username += 1
                    break

            contacts_to_import = [
                InputPhoneContact(
                    client_id=idx,
                    phone=f"+{ph}",
                    first_name=f"C_{idx}",
                    last_name=""
                )
                for idx, ph in enumerate(chunk)
            ]

            imported_chunk = False
            attempts = 0

            while not imported_chunk and attempts < len(sessions_to_use):
                attempts += 1
                try:
                    res = await current_client(ImportContactsRequest(contacts=contacts_to_import))
                    current_account_import_count += len(chunk)

                    users_map = {u.id: u for u in getattr(res, 'users', [])}
                    imported_map = {imp.client_id: imp.user_id for imp in getattr(res, 'imported', [])}

                    chunk_found_any = False

                    for idx, ph in enumerate(chunk):
                        if idx in imported_map:
                            chunk_found_any = True
                            uid = imported_map[idx]
                            u_obj = users_map.get(uid)
                            
                            username = getattr(u_obj, 'username', None) if u_obj else None

                            if u_obj and not username:
                                try:
                                    full_ent = await current_client.get_entity(u_obj.id)
                                    username = getattr(full_ent, 'username', None)
                                except Exception:
                                    pass

                            if username:
                                results.append(f"{ph} @{username}")
                                found_with_username += 1
                            else:
                                results.append(f"{ph}")
                                found_without_username += 1
                        else:
                            results.append(f"{ph}")
                            found_without_username += 1

                    if not chunk_found_any:
                        consecutive_zero_results += 1
                    else:
                        consecutive_zero_results = 0

                    if res.users:
                        try:
                            await current_client(DeleteContactsRequest(id=[u.id for u in res.users]))
                        except Exception:
                            pass

                    imported_chunk = True

                except FloodWaitError:
                    try:
                        await current_client.disconnect()
                    except Exception:
                        pass
                    current_client = await get_next_working_client(session_idx + 1)
                    current_account_import_count = 0
                    consecutive_zero_results = 0
                    if not current_client:
                        break

                except Exception:
                    try:
                        await current_client.disconnect()
                    except Exception:
                        pass
                    current_client = await get_next_working_client(session_idx + 1)
                    current_account_import_count = 0
                    consecutive_zero_results = 0
                    if not current_client:
                        break

            if not imported_chunk:
                for ph in chunk:
                    results.append(f"{ph}")
                    found_without_username += 1

            await asyncio.sleep(2.0)

        file_content = "\n".join(results)
        doc = BufferedInputFile(
            file_content.encode("utf-8"),
            filename=f"phone_search_{message.from_user.id}.txt"
        )

        caption = (
            f"Поиск по номерам завершен!\n\n"
            f"Всего номеров: <b>{len(cleaned_phones)}</b>\n"
            f"Найдено с юзернеймом: <b>{found_with_username}</b>\n"
            f"Без юзернейма / скрыты: <b>{found_without_username}</b>\n"
            f"Использовано аккаунтов: <b>{session_idx + 1} из {len(sessions_to_use)}</b>\n\n"
            f"Готовый чистый результат отправлен в файле ниже."
        )

        await message.answer_document(doc, caption=caption, parse_mode="HTML")
        await status_msg.delete()

    except Exception as e:
        await status_msg.edit_text(f"Произошла ошибка во время поиска:\n<code>{html.escape(str(e))}</code>", parse_mode="HTML")
    finally:
        if current_client:
            try:
                await current_client.disconnect()
            except Exception:
                pass
        await state.clear()


# =========================================================
# СБОР КОММЕНТАРИЕВ И ПОДАРКОВ ПРОФИЛЯ
# =========================================================

@dp.message(F.text == "Сбор комментариев")
async def ask_channel(message: types.Message):
    if not await check_access(message):
        return

    await message.answer(
        "Отправьте ссылку на канал/чат или конкретный пост:\n"
        "• Канал / Чат: соберёт всех комментаторов\n"
        "• Ссылка на пост (t.me/channel/123): соберёт комментаторов этого поста\n"
        "• Профиль пользователя: соберёт подаривших подарки\n\n"
        "Примеры:\n<code>@username</code> или <code>https://t.me/channel/100</code>",
        parse_mode="HTML"
    )


@dp.message(StateFilter(None), F.text)
async def process_channel(message: types.Message):
    text = message.text.strip()
    if not (text.startswith("https://t.me/") or text.startswith("http://t.me/") or text.startswith(
            "@") or text.startswith("+")):
        return

    if not await check_access(message):
        return

    status_msg = await message.answer("Анализ ссылки и подключение аккаунта...")

    parser_client, should_disconnect = await get_parser_client(message.from_user.id)

    if not parser_client:
        await status_msg.edit_text(
            "Для сбора комментаторов добавьте 1 аккаунт через раздел Управление аккаунтами.",
            parse_mode="HTML"
        )
        return

    try:
        # Проверка на ссылку конкретного поста (например t.me/channel/123)
        post_match = re.search(r't\.me/([^/]+)/(\d+)', text)
        if post_match:
            channel_part = post_match.group(1)
            post_id = int(post_match.group(2))

            await status_msg.edit_text(f"Сбор комментариев к посту #{post_id}...")
            channel_ent = await parser_client.get_entity(channel_part)

            usernames, user_ids = set(), set()
            async for comment in parser_client.iter_messages(channel_ent, reply_to=post_id, limit=5000):
                if comment and comment.sender and isinstance(comment.sender, User) and not comment.sender.bot:
                    if comment.sender.username:
                        usernames.add("@" + comment.sender.username)
                    else:
                        user_ids.add(str(comment.sender.id))

            if not usernames and not user_ids:
                await status_msg.edit_text("К этому посту нет комментариев.")
                return

            content = "\n".join(sorted(usernames))
            if usernames and user_ids:
                content += "\n\n"
            content += "\n".join(sorted(user_ids))

            total = len(usernames) + len(user_ids)
            doc = BufferedInputFile(content.encode("utf-8"), filename=f"post_comments_{post_id}.txt")
            await message.answer_document(doc, caption=f"Готово! Собрано комментаторов поста: {total}", parse_mode="HTML")
            await status_msg.delete()
            return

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
            channel = await parser_client.get_entity(text)

        if isinstance(channel, User):
            await status_msg.edit_text("Сканирование подарков пользователя...")
            usernames, user_ids = set(), set()

            try:
                from telethon.tl.functions.payments import GetSavedStarGiftsRequest
                res = await parser_client(GetSavedStarGiftsRequest(peer=channel, offset='', limit=100))
                gifts = getattr(res, 'gifts', [])

                for gift in gifts:
                    from_id = getattr(gift, 'from_id', None)
                    if from_id:
                        try:
                            sender_ent = await parser_client.get_entity(from_id)
                            if isinstance(sender_ent, User):
                                if sender_ent.username:
                                    usernames.add("@" + sender_ent.username)
                                else:
                                    user_ids.add(str(sender_ent.id))
                        except Exception:
                            user_ids.add(str(from_id))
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
                caption=f"Дарители подарков ({total}):\n\n<pre>{html.escape(preview_text)}</pre>",
                parse_mode="HTML"
            )
            await status_msg.delete()
            return

        await status_msg.edit_text("Вступаю в канал/чат...")
        try:
            await parser_client(JoinChannelRequest(channel=channel))
        except Exception:
            pass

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

        if not discussion_chat:
            if getattr(channel, 'megagroup', False) or getattr(channel, 'gigagroup', False):
                discussion_chat = channel
            else:
                await status_msg.edit_text("У этого канала нет подключенной группы комментариев.")
                return

        try:
            await parser_client(JoinChannelRequest(channel=discussion_chat))
        except Exception:
            pass

        await status_msg.edit_text("Идет сбор комментаторов (до 5000 сообщений)...")
        usernames, user_ids = set(), set()

        async for comment in parser_client.iter_messages(discussion_chat, limit=5000):
            if not comment:
                continue

            sender = comment.sender
            if isinstance(sender, User) and not sender.bot:
                if sender.username:
                    usernames.add("@" + sender.username)
                else:
                    user_ids.add(str(sender.id))

        if not usernames and not user_ids:
            await status_msg.edit_text("Комментаторы не найдены.")
            return

        content = "\n".join(sorted(usernames))
        if usernames and user_ids:
            content += "\n\n"
        content += "\n".join(sorted(user_ids))

        doc = BufferedInputFile(content.encode("utf-8"), filename=f"comments_{message.from_user.id}.txt")
        total = len(usernames) + len(user_ids)

        await message.answer_document(doc, caption=f"Готово! Собрано уникальных участника(ов): {total}",
                                      parse_mode="HTML")
        await status_msg.delete()

    except Exception as e:
        await status_msg.edit_text(f"Ошибка при сборе:\n<code>{html.escape(str(e))}</code>", parse_mode="HTML")
    finally:
        if should_disconnect and parser_client:
            await parser_client.disconnect()


# =========================================================
# ПОИСК СООБЩЕНИЙ ЮЗЕРА С ПАГИНАЦИЕЙ (100000% ГЛОБАЛЬНЫЙ ПОИСК)
# =========================================================

def get_media_type_label(msg) -> str:
    """Определяет тип медиафайла в сообщении без смайликов."""
    if msg.photo:
        return "Фотография"
    elif msg.video:
        return "Видеозапись"
    elif getattr(msg, 'animation', None) or getattr(msg, 'gif', None):
        return "GIF / Анимация"
    elif msg.voice:
        return "Голосовое сообщение"
    elif msg.audio:
        return "Аудиозапись"
    elif msg.sticker:
        return "Стикер"
    elif msg.document:
        return "Документ / Файл"
    elif msg.contact:
        return "Контакт"
    elif msg.location or msg.geo:
        return "Геолокация"
    elif msg.poll:
        return "Опрос"
    return "Текстовое сообщение"


def build_msg_pagination_keyboard(current_page: int, total_pages: int) -> InlineKeyboardMarkup:
    """Создает клавиатуру переключения страниц сообщений без смайликов."""
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    nav_row = []

    if current_page > 1:
        nav_row.append(InlineKeyboardButton(text="Назад", callback_data=f"user_page:{current_page - 1}"))

    nav_row.append(InlineKeyboardButton(text=f"Стр. {current_page} / {total_pages}", callback_data="ignore_click"))

    if current_page < total_pages:
        nav_row.append(InlineKeyboardButton(text="Вперед", callback_data=f"user_page:{current_page + 1}"))

    kb.inline_keyboard.append(nav_row)
    kb.inline_keyboard.append([InlineKeyboardButton(text="Досье профиля", callback_data="user_profile_info")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Закрыть", callback_data="close_user_search")])

    return kb


@dp.message(F.text == "Поиск сообщений юзера")
async def start_user_msg_search(message: types.Message, state: FSMContext):
    if not await check_access(message):
        return

    await state.clear()
    await state.set_state(UserSearchSG.waiting_for_user_id)
    await message.answer(
        "Интерактивный поиск сообщений пользователя:\n\n"
        "Отправьте @username или ID пользователя, чтобы собрать историю его сообщений по всем открытым чатам.\n\n"
        "Пример: <code>@durov</code> или <code>123456789</code>",
        parse_mode="HTML"
    )


@dp.message(UserSearchSG.waiting_for_user_id, F.text)
async def process_user_msg_search(message: types.Message, state: FSMContext):
    target_query = message.text.strip()
    status_msg = await message.answer(f"Поиск пользователя <code>{html.escape(target_query)}</code>...", parse_mode="HTML")

    parser_client, should_disconnect = await get_parser_client(message.from_user.id)

    if not parser_client:
        await status_msg.edit_text("Нет доступных аккаунтов для сканирования. Добавьте аккаунт.")
        await state.clear()
        return

    try:
        target_user = await resolve_telethon_user(parser_client, target_query)

        if not target_user:
            await status_msg.edit_text(f"Не удалось найти пользователя <code>{html.escape(target_query)}</code>.", parse_mode="HTML")
            await state.clear()
            return

        target_id = target_user.id
        first_name = getattr(target_user, 'first_name', '') or ''
        last_name = getattr(target_user, 'last_name', '') or ''
        username = getattr(target_user, 'username', '') or ''
        is_premium = getattr(target_user, 'premium', False)
        is_bot = getattr(target_user, 'bot', False)

        target_disp = format_account_display_name("", first_name, last_name, username)

        await status_msg.edit_text(f"Глобальное сканирование чатов и сбор сообщений для <b>{html.escape(target_disp)}</b>...", parse_mode="HTML")

        collected_messages = []
        seen_msg_ids = set()

        # 1. Поиск по всем вступившим чатам аккаунта
        dialogs = await parser_client.get_dialogs(limit=200)
        target_chats = [d.entity for d in dialogs if getattr(d, 'is_group', False) or getattr(d, 'is_channel', False)]

        semaphore = asyncio.Semaphore(10)

        async def scan_chat_messages(chat):
            async with semaphore:
                try:
                    async for msg in parser_client.iter_messages(chat, from_user=target_id, limit=50):
                        if msg and msg.date:
                            uid_key = f"{chat.id}_{msg.id}"
                            if uid_key in seen_msg_ids:
                                continue
                            seen_msg_ids.add(uid_key)

                            chat_title = getattr(chat, 'title', 'Открытый чат')
                            chat_username = getattr(chat, 'username', None)
                            
                            if chat_username:
                                msg_link = f"https://t.me/{chat_username}/{msg.id}"
                            else:
                                clean_id = str(chat.id).replace("-100", "")
                                msg_link = f"https://t.me/c/{clean_id}/{msg.id}"

                            media_label = get_media_type_label(msg)
                            msg_text = msg.text[:200] if msg.text else "[Нет текстового описания]"

                            collected_messages.append({
                                "chat_title": chat_title,
                                "msg_link": msg_link,
                                "media_label": media_label,
                                "text": msg_text,
                                "date": msg.date.strftime("%d.%m.%Y %H:%M"),
                                "timestamp": msg.date.timestamp()
                            })
                except Exception:
                    pass

        if target_chats:
            await asyncio.gather(*[scan_chat_messages(c) for c in target_chats])

        # 2. Глобальный поиск по всей базе Telegram (SearchGlobalRequest)
        search_terms = []
        if username:
            search_terms.append(f"@{username}")
            search_terms.append(username)
        if first_name:
            search_terms.append(first_name)

        for q_term in search_terms[:2]:
            try:
                res = await parser_client(SearchGlobalRequest(
                    q=q_term,
                    filter=InputMessagesFilterEmpty(),
                    min_date=None,
                    max_date=None,
                    offset_rate=0,
                    offset_peer=InputPeerEmpty(),
                    offset_id=0,
                    limit=50
                ))
                if res and hasattr(res, 'messages'):
                    for msg in res.messages:
                        if not msg or not getattr(msg, 'from_id', None):
                            continue
                        
                        m_from_id = getattr(msg.from_id, 'user_id', None) or getattr(msg, 'from_id', None)
                        if m_from_id == target_id:
                            chat_entity = None
                            if hasattr(res, 'chats'):
                                chat_entity = next((c for c in res.chats if c.id == msg.peer_id.channel_id or c.id == getattr(msg.peer_id, 'chat_id', None)), None)

                            chat_title = getattr(chat_entity, 'title', 'Публичный чат') if chat_entity else 'Публичный чат'
                            chat_username = getattr(chat_entity, 'username', None) if chat_entity else None

                            if chat_username:
                                msg_link = f"https://t.me/{chat_username}/{msg.id}"
                            else:
                                continue

                            uid_key = f"{getattr(chat_entity, 'id', 0)}_{msg.id}"
                            if uid_key in seen_msg_ids:
                                continue
                            seen_msg_ids.add(uid_key)

                            media_label = get_media_type_label(msg)
                            msg_text = msg.text[:200] if msg.text else "[Нет текстового описания]"

                            collected_messages.append({
                                "chat_title": chat_title,
                                "msg_link": msg_link,
                                "media_label": media_label,
                                "text": msg_text,
                                "date": msg.date.strftime("%d.%m.%Y %H:%M") if msg.date else "Неизвестно",
                                "timestamp": msg.date.timestamp() if msg.date else 0
                            })
            except Exception:
                pass

        if not collected_messages:
            await status_msg.edit_text(
                f"Сообщений не найдено.\n\n"
                f"Пользователь <b>{html.escape(target_disp)}</b> не имеет доступных публичных сообщений.",
                parse_mode="HTML"
            )
            await state.clear()
            return

        collected_messages.sort(key=lambda x: x["timestamp"], reverse=True)

        user_info_data = {
            "id": target_id,
            "first_name": first_name,
            "last_name": last_name,
            "username": username,
            "is_premium": "Да" if is_premium else "Нет",
            "is_bot": "Да" if is_bot else "Нет"
        }

        await state.update_data(
            collected_messages=collected_messages,
            user_info=user_info_data,
            target_disp=target_disp
        )

        await render_message_page(status_msg, state, page=1)

    except Exception as e:
        await status_msg.edit_text(f"Ошибка при поиске:\n<code>{html.escape(str(e))}</code>", parse_mode="HTML")
    finally:
        if should_disconnect and parser_client:
            await parser_client.disconnect()


async def render_message_page(message_or_callback, state: FSMContext, page: int):
    """Отрисовывает конкретную страницу найденных сообщений без смайликов."""
    data = await state.get_data()
    messages = data.get("collected_messages", [])
    target_disp = data.get("target_disp", "Пользователь")

    ITEMS_PER_PAGE = 4
    total_pages = math.ceil(len(messages) / ITEMS_PER_PAGE)
    page = max(1, min(page, total_pages))

    start_idx = (page - 1) * ITEMS_PER_PAGE
    end_idx = start_idx + ITEMS_PER_PAGE
    page_items = messages[start_idx:end_idx]

    text_lines = [
        f"История сообщений: {html.escape(target_disp)}",
        f"Всего найдено: <b>{len(messages)}</b> сообщений в открытых чатах\n"
    ]

    for idx, item in enumerate(page_items, start=start_idx + 1):
        chat_hyperlink = f'<a href="{item["msg_link"]}">{html.escape(item["chat_title"])}</a>'
        text_lines.append(
            f"<b>{idx}. Чат:</b> {chat_hyperlink}\n"
            f"Дата: <code>{item['date']}</code> | Тип: {item['media_label']}\n"
            f"Текст: <i>{html.escape(item['text'])}</i>\n"
            f"───────────────"
        )

    kb = build_msg_pagination_keyboard(page, total_pages)
    final_text = "\n".join(text_lines)

    if isinstance(message_or_callback, types.CallbackQuery):
        await message_or_callback.message.edit_text(final_text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
    else:
        await message_or_callback.edit_text(final_text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)


@dp.callback_query(F.data.startswith("user_page:"))
async def process_user_page_click(callback: types.CallbackQuery, state: FSMContext):
    page = int(callback.data.split(":")[1])
    await render_message_page(callback, state, page=page)
    await callback.answer()


@dp.callback_query(F.data == "user_profile_info")
async def show_user_profile_details(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    u = data.get("user_info", {})
    target_disp = data.get("target_disp", "Пользователь")

    profile_text = (
        f"Досье профиля: {html.escape(target_disp)}\n\n"
        f"Telegram ID: <code>{u.get('id')}</code>\n"
        f"Имя: {html.escape(u.get('first_name', 'Не указано'))}\n"
        f"Фамилия: {html.escape(u.get('last_name', 'Не указано'))}\n"
        f"Username: @{u.get('username') if u.get('username') else 'Отсутствует'}\n"
        f"Telegram Premium: {u.get('is_premium')}\n"
        f"Бот: {u.get('is_bot')}\n"
    )

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="К списку сообщений", callback_data="user_page:1")],
        [InlineKeyboardButton(text="Закрыть", callback_data="close_user_search")]
    ])

    await callback.message.edit_text(profile_text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data == "close_user_search")
async def close_user_search_callback(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text("Поиск закрыт.")


@dp.callback_query(F.data == "ignore_click")
async def ignore_click_callback(callback: types.CallbackQuery):
    await callback.answer()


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
