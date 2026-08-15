import asyncio
import html
import os
import re
import random
import sqlite3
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
from aiogram.types import BufferedInputFile, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup

from telethon import TelegramClient
from telethon.tl.functions.channels import JoinChannelRequest, GetFullChannelRequest
from telethon.tl.functions.messages import ImportChatInviteRequest, CheckChatInviteRequest, SearchGlobalRequest
from telethon.tl.functions.contacts import ImportContactsRequest, DeleteContactsRequest, GetContactsRequest, AddContactRequest
from telethon.tl.functions.folders import EditPeerFoldersRequest
from telethon.tl.functions.account import UpdateProfileRequest, UpdateUsernameRequest
from telethon.tl.functions.photos import UploadProfilePhotoRequest
from telethon.tl.types import InputPhoneContact, InputFolderPeer, User, InputMessagesFilterEmpty, InputPeerEmpty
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
ADMIN_ID = int(os.getenv("ADMIN_ID", 0))
SYSTEM_SESSION_ENV = os.getenv("SYSTEM_SESSION", "")
DEFAULT_PROXY_ENV = os.getenv("DEFAULT_PROXY", "")
PROXIES_RAW_ENV = os.getenv("PROXIES_RAW", "")

MAX_ACCOUNTS_PER_USER = 50

if not BOT_TOKEN or not API_ID or not API_HASH or not ADMIN_ID:
    raise ValueError("Проверьте BOT_TOKEN, API_ID, API_HASH и ADMIN_ID в .env!")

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
                ended_at TIMESTAMP
            )
        """)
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
                "SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username FROM user_accounts ORDER BY id DESC"
            )
        else:
            cursor.execute(
                "SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username FROM user_accounts WHERE owner_id = ? ORDER BY id DESC",
                (owner_id,)
            )
        return cursor.fetchall()


def get_account_by_id(acc_id: int, owner_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        if owner_id == ADMIN_ID:
            cursor.execute(
                "SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username FROM user_accounts WHERE id = ?",
                (acc_id,)
            )
        else:
            cursor.execute(
                "SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username FROM user_accounts WHERE id = ? AND owner_id = ?",
                (acc_id, owner_id)
            )
        return cursor.fetchone()


def delete_account_from_db(acc_id: int, owner_id: int):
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


class MassEditSG(StatesGroup):
    selecting_scope = State()
    choosing_action = State()
    waiting_for_names_bio = State()
    waiting_for_photos = State()
    waiting_for_usernames = State()
    waiting_for_2fa = State()


class DirectDialogueSG(StatesGroup):
    waiting_for_target = State()


class TelelogSG(StatesGroup):
    waiting_for_target = State()


# =========================================================
# ИИ-АВТОПИЛОТ ДЛЯ SPAMBOT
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
            return "🔴", "Ошибка подключения"

    try:
        if not await client.is_user_authorized():
            return "🔴", "Недействительна"

        me = await client.get_me()
        if not me or getattr(me, 'restricted', False):
            return "🔴", "Заблокирован"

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
                    return "🟢", "Активен"
                elif any(phrase in text for phrase in block_phrases):
                    desc = parse_spambot_expiration(raw_text)
                    return "🟡", desc
                else:
                    await conv.send_message('/start')
                    resp2 = await conv.get_response()
                    raw_text2 = resp2.text if resp2 and resp2.text else ""
                    text2 = raw_text2.lower()
                    if any(phrase in text2 for phrase in clean_phrases):
                        return "🟢", "Активен"
                    elif any(phrase in text2 for phrase in block_phrases):
                        desc = parse_spambot_expiration(raw_text2)
                        return "🟡", desc
                    else:
                        return "🟢", "Активен"
        except Exception:
            return "🟢", "Активен"

    except Exception:
        return "🔴", "Ошибка / Удален"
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
            return 'clean', "🟢 <b>Ограничений нет! Аккаунт полностью свободен.</b>", None

        if any(p in text_lower for p in completion_phrases):
            final_text = resp.text[:350] if resp.text else "Заявка передана поддержке."
            return 'completed', f"<b>Заявка принята и находится на рассмотрении!</b>\n\nОтвет SpamBot:\n<i>{html.escape(final_text)}</i>", None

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
            InlineKeyboardButton(text="Рассылка", callback_data="menu:mailing"),
            InlineKeyboardButton(text="Список рассылок", callback_data="menu:mailings_list")
        ],
        [
            InlineKeyboardButton(text="Мои аккаунты", callback_data="menu:accounts"),
            InlineKeyboardButton(text="Управление профилями", callback_data="menu:profiles")
        ],
        [
            InlineKeyboardButton(text="Чекер аккаунтов", callback_data="menu:checker"),
            InlineKeyboardButton(text="Добавить аккаунт", callback_data="menu:add_acc")
        ],
        [
            InlineKeyboardButton(text="Диалог по ID", callback_data="menu:dialogue_by_id"),
            InlineKeyboardButton(text="Telelog", callback_data="menu:telelog")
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

    # Очищаем старую нижнюю клавиатуру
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
        await bot.send_message(target_user_id, "<b>Доступ разрешен!</b>", reply_markup=main_inline_keyboard(target_user_id),
                               parse_mode="HTML")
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
        kb.inline_keyboard.append(
            [InlineKeyboardButton(text=f"ID {uid} ({label})", callback_data=f"adm_user:{uid}")])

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
        kb.inline_keyboard.append(
            [InlineKeyboardButton(text="Заблокировать", callback_data=f"adm_revoke:{target_user_id}")])
    else:
        kb.inline_keyboard.append(
            [InlineKeyboardButton(text="Выдать доступ", callback_data=f"adm_grant:{target_user_id}")])

    kb.inline_keyboard.append([InlineKeyboardButton(text="Назад", callback_data="menu:admin")])
    await callback.message.edit_text(f"Пользователь: <code>{target_user_id}</code>\nСтатус: <b>{status}</b>",
                                     reply_markup=kb, parse_mode="HTML")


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
# ДИАЛОГ ПО ID
# =========================================================

@dp.callback_query(F.data == "menu:dialogue_by_id")
async def start_dialogue_by_id_callback(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return

    await state.set_state(DirectDialogueSG.waiting_for_target)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть режим", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>Диалог по ID</b>\n\nОтправьте ID или @username (любые короткие или длинные ID):",
        reply_markup=kb,
        parse_mode="HTML"
    )


@dp.message(DirectDialogueSG.waiting_for_target, F.text)
async def process_dialogue_target_input(message: types.Message, state: FSMContext):
    lines = [line.strip() for line in message.text.strip().split("\n") if line.strip()]
    if not lines:
        return

    parser_client, should_disconnect = await get_parser_client(message.from_user.id)

    for target_raw in lines[:10]:
        clean_target = target_raw.strip().replace(" ", "")
        
        target_id = None
        username = None
        phone = None

        if clean_target.startswith("@"):
            username = clean_target.lstrip("@")
        elif clean_target.startswith("https://t.me/") or clean_target.startswith("t.me/"):
            username = clean_target.split("t.me/")[-1].lstrip("@").split("/")[0].split("?")[0]
        elif clean_target.startswith("+"):
            phone = re.sub(r'[^\d]', '', clean_target)
        elif clean_target.isdigit():
            if len(clean_target) >= 11 and clean_target.startswith(("7", "3", "1", "8", "380", "375")):
                phone = clean_target
            else:
                target_id = clean_target
        else:
            if re.match(r'^[a-zA-Z0-9_]{4,32}$', clean_target):
                username = clean_target
            elif re.match(r'^\d+$', clean_target):
                target_id = clean_target

        if parser_client and (target_id or username or phone):
            try:
                entity_arg = int(target_id) if target_id else (username or f"+{phone}")
                ent = await parser_client.get_entity(entity_arg)
                if ent:
                    if getattr(ent, 'id', None):
                        target_id = str(ent.id)
                    if getattr(ent, 'username', None) and not username:
                        username = ent.username
            except Exception:
                pass

        kb_rows = []

        if username:
            link = f"https://t.me/{username}"
            text_content = f"Чат для @{username}:\n👉 <a href=\"{link}\"><b>[ НАЖМИТЕ ДЛЯ ОТКРЫТИЯ ЧАТА ]</b></a>"
            kb_rows.append([InlineKeyboardButton(text=f"💬 Написать @{username}", url=link)])
        elif target_id:
            link = f"tg://user?id={target_id}"
            text_content = f"Чат для ID <code>{target_id}</code>:\n👉 <a href=\"{link}\"><b>[ НАЖМИТЕ ДЛЯ ОТКРЫТИЯ ЧАТА ]</b></a>"
            kb_rows.append([InlineKeyboardButton(text=f"💬 Написать (ID: {target_id})", url=link)])
        elif phone:
            link = f"https://t.me/+{phone}"
            text_content = f"Чат для +{phone}:\n👉 <a href=\"{link}\"><b>[ НАЖМИТЕ ДЛЯ ОТКРЫТИЯ ЧАТА ]</b></a>"
            kb_rows.append([InlineKeyboardButton(text=f"💬 Написать +{phone}", url=link)])
        else:
            continue

        kb_rows.append([InlineKeyboardButton(text="Закрыть режим", callback_data="menu:close")])
        kb = InlineKeyboardMarkup(inline_keyboard=kb_rows)

        await message.answer(text_content, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)

    if should_disconnect and parser_client:
        try:
            await parser_client.disconnect()
        except Exception:
            pass


# =========================================================
# ТЕЛЕЛОГ (TELELOG) — МНОГОУРОВНЕВЫЙ ГЛУБОКИЙ СКАНИРОВАНИЕ
# =========================================================

def get_message_link(chat, msg_id: int) -> str:
    username = getattr(chat, 'username', None)
    if username:
        return f"https://t.me/{username}/{msg_id}"
    
    chat_id = getattr(chat, 'id', None)
    if chat_id:
        str_id = str(chat_id)
        if str_id.startswith("-100"):
            real_id = str_id[4:]
        elif str_id.startswith("-"):
            real_id = str_id[1:]
        else:
            real_id = str_id
        return f"https://t.me/c/{real_id}/{msg_id}"
    
    return "#"


def get_msg_preview(msg, max_len: int = 30) -> str:
    parts = []
    if getattr(msg, 'photo', None):
        parts.append("[Фото]")
    elif getattr(msg, 'video', None):
        parts.append("[Видео]")
    elif getattr(msg, 'voice', None):
        parts.append("[Голосовое]")
    elif getattr(msg, 'audio', None):
        parts.append("[Аудио]")
    elif getattr(msg, 'document', None):
        parts.append("[Файл]")
    elif getattr(msg, 'sticker', None):
        parts.append("[Стикер]")

    raw_text = msg.text or msg.caption or ""
    if raw_text:
        clean_t = raw_text.replace("\n", " ").strip()
        parts.append(clean_t)

    full = " ".join(parts).strip() or "[Сообщение]"
    if len(full) > max_len:
        return full[:max_len] + "..."
    return full


def render_telelog_page(results: list, page: int, target_disp: str) -> tuple[str, InlineKeyboardMarkup]:
    PER_PAGE = 10
    total_items = len(results)
    total_pages = max(1, math.ceil(total_items / PER_PAGE))
    page = max(0, min(page, total_pages - 1))

    start_idx = page * PER_PAGE
    end_idx = start_idx + PER_PAGE
    page_items = results[start_idx:end_idx]

    lines = [f"<b>Telelog — История сообщений ({html.escape(target_disp)}):</b>"]
    lines.append(f"Найдено сообщений: <b>{total_items}</b>\n")

    for item in page_items:
        title_esc = html.escape(item['title'])
        text_esc = html.escape(item['text'])
        date_esc = html.escape(item['date'])
        url = item['url']

        if url and url != "#":
            link_part = f'<a href="{url}"><b>{title_esc}</b></a>'
        else:
            link_part = f'<b>{title_esc}</b>'

        lines.append(f"{link_part} | {text_esc} | {date_esc}")

    text_out = "\n".join(lines)

    btn_row = []
    if page > 0:
        btn_row.append(InlineKeyboardButton(text="◀️ Назад", callback_data=f"tlog_p:{page-1}"))
    
    btn_row.append(InlineKeyboardButton(text=f"Стр {page+1}/{total_pages}", callback_data="tlog_noop"))

    if page < total_pages - 1:
        btn_row.append(InlineKeyboardButton(text="Вперед ▶️", callback_data=f"tlog_p:{page+1}"))

    kb = InlineKeyboardMarkup(inline_keyboard=[
        btn_row,
        [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]
    ])

    return text_out, kb


@dp.callback_query(F.data == "menu:telelog")
async def start_telelog_callback(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return

    await state.set_state(TelelogSG.waiting_for_target)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>Telelog — Глобальный пробив активности:</b>\n\n"
        "Отправьте @username или ID пользователя для глубокого сканирования всех чатов:",
        reply_markup=kb,
        parse_mode="HTML"
    )


@dp.message(TelelogSG.waiting_for_target, F.text)
async def process_telelog_input(message: types.Message, state: FSMContext):
    target_raw = message.text.strip().replace(" ", "")
    status_msg = await message.answer(f"Запуск глубокого поиска...")

    parser_client, should_disconnect = await get_parser_client(message.from_user.id)

    if not parser_client:
        await status_msg.edit_text(
            "Для работы функции Telelog добавьте хотя бы 1 аккаунт через «Добавить аккаунт».",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
        )
        return

    try:
        # 1. Попытка полной идентификации пользователя
        target_entity = None
        target_id = None
        target_username = None
        clean_input = target_raw.lstrip("@")

        try:
            if clean_input.isdigit():
                target_entity = await parser_client.get_entity(int(clean_input))
            else:
                target_entity = await parser_client.get_entity(clean_input)
        except Exception:
            pass

        if target_entity:
            target_id = getattr(target_entity, 'id', None)
            target_username = getattr(target_entity, 'username', None)
            fn = getattr(target_entity, 'first_name', '') or ''
            ln = getattr(target_entity, 'last_name', '') or ''
            full_n = f"{fn} {ln}".strip()
            target_disp = full_n or (f"@{target_username}" if target_username else str(target_id))
        else:
            if clean_input.isdigit():
                target_id = int(clean_input)
                target_disp = f"ID {target_id}"
            else:
                target_username = clean_input
                target_disp = f"@{target_username}"

        # 2. Извлечение ВСЕХ доступных аккаунту чатов и групп (без ограничения в 100!)
        try:
            dialogs = await parser_client.get_dialogs(limit=None)
        except Exception:
            dialogs = await parser_client.get_dialogs(limit=300)

        chats_to_scan = [d for d in dialogs if getattr(d, 'is_group', False) or getattr(d, 'is_channel', False)]

        if not chats_to_scan:
            await status_msg.edit_text(
                "Подключённый аккаунт не состоит ни в одной группе или супергруппе.",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
                parse_mode="HTML"
            )
            return

        found_messages = []
        seen_keys = set()
        total_chats = len(chats_to_scan)
        scanned_count = 0
        semaphore = asyncio.Semaphore(5)

        async def scan_single_chat(dialogue):
            nonlocal scanned_count
            chat_results = []
            chat = dialogue.entity
            chat_id = getattr(chat, 'id', 0)
            chat_title = getattr(dialogue, 'name', '') or getattr(chat, 'title', '') or 'Чат'

            async with semaphore:
                # Уровень 1: Поиск по известному Entity
                if target_entity:
                    try:
                        async for msg in parser_client.iter_messages(chat, from_user=target_entity, limit=100):
                            if not msg:
                                continue
                            key = (chat_id, msg.id)
                            if key in seen_keys:
                                continue
                            seen_keys.add(key)

                            msg_url = get_message_link(chat, msg.id)
                            preview = get_msg_preview(msg)
                            date_str = msg.date.strftime("%d.%m.%Y %H:%M") if msg.date else ""

                            chat_results.append({
                                "title": chat_title,
                                "url": msg_url,
                                "text": preview,
                                "date": date_str,
                                "ts": msg.date.timestamp() if msg.date else 0
                            })
                    except Exception:
                        pass

                # Уровень 2: Ручная сверка sender_id
                if not chat_results and target_id:
                    try:
                        async for msg in parser_client.iter_messages(chat, limit=120):
                            if not msg:
                                continue
                            s_id = getattr(msg, 'sender_id', None) or (msg.from_id.user_id if hasattr(msg, 'from_id') and hasattr(msg.from_id, 'user_id') else None)
                            if s_id and s_id == target_id:
                                key = (chat_id, msg.id)
                                if key in seen_keys:
                                    continue
                                seen_keys.add(key)

                                msg_url = get_message_link(chat, msg.id)
                                preview = get_msg_preview(msg)
                                date_str = msg.date.strftime("%d.%m.%Y %H:%M") if msg.date else ""

                                chat_results.append({
                                    "title": chat_title,
                                    "url": msg_url,
                                    "text": preview,
                                    "date": date_str,
                                    "ts": msg.date.timestamp() if msg.date else 0
                                })
                    except Exception:
                        pass

            scanned_count += 1
            if scanned_count % 5 == 0 or scanned_count == total_chats:
                try:
                    await status_msg.edit_text(
                        f"🔍 Идет глубокое сканирование всех чатов аккаунта...\n"
                        f"Пользователь: <b>{html.escape(target_disp)}</b>\n"
                        f"Проверено чатов: <b>{scanned_count}/{total_chats}</b> | Найдено сообщений: <b>{len(found_messages) + len(chat_results)}</b>",
                        parse_mode="HTML"
                    )
                except Exception:
                    pass

            return chat_results

        tasks = [scan_single_chat(d) for d in chats_to_scan]
        results_nested = await asyncio.gather(*tasks)

        for res_list in results_nested:
            found_messages.extend(res_list)

        # Уровень 3: Глобальный поиск по всей сети Telegram
        if not found_messages and target_username:
            try:
                res = await parser_client(SearchGlobalRequest(
                    q=target_username,
                    filter=InputMessagesFilterEmpty(),
                    min_date=0,
                    max_date=0,
                    offset_rate=0,
                    offset_peer=InputPeerEmpty(),
                    offset_id=0,
                    limit=50
                ))
                if hasattr(res, 'messages'):
                    for msg in res.messages:
                        if not msg or not getattr(msg, 'id', None):
                            continue
                        chat_ent = None
                        try:
                            chat_ent = await parser_client.get_entity(msg.peer_id)
                        except Exception:
                            pass

                        chat_title = getattr(chat_ent, 'title', 'Чат') if chat_ent else 'Чат'
                        msg_url = get_message_link(chat_ent, msg.id) if chat_ent else '#'
                        preview = get_msg_preview(msg)
                        date_str = msg.date.strftime("%d.%m.%Y %H:%M") if msg.date else ""

                        found_messages.append({
                            "title": chat_title,
                            "url": msg_url,
                            "text": preview,
                            "date": date_str,
                            "ts": msg.date.timestamp() if msg.date else 0
                        })
            except Exception as e:
                print(f"Ошибка глобального поиска: {e}")

        found_messages.sort(key=lambda x: x['ts'], reverse=True)

        if not found_messages:
            await status_msg.edit_text(
                f"Сообщений пользователя <b>{html.escape(target_disp)}</b> в доступных чатах не найдено.",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
                parse_mode="HTML"
            )
            return

        await state.update_data(telelog_results=found_messages, telelog_target_disp=target_disp, telelog_page=0)

        text_out, kb = render_telelog_page(found_messages, 0, target_disp)
        await status_msg.edit_text(text_out, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)

    except Exception as e:
        await status_msg.edit_text(
            f"Произошла ошибка во время сканирования:\n<code>{html.escape(str(e))}</code>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
            parse_mode="HTML"
        )
    finally:
        if should_disconnect and parser_client:
            try:
                await parser_client.disconnect()
            except Exception:
                pass


@dp.callback_query(F.data.startswith("tlog_p:"))
async def telelog_pagination_callback(callback: types.CallbackQuery, state: FSMContext):
    page = int(callback.data.split(":")[1])
    data = await state.get_data()
    results = data.get("telelog_results", [])
    target_disp = data.get("telelog_target_disp", "Пользователь")

    if not results:
        await callback.answer("Данные не найдены. Выполните поиск заново.", show_alert=True)
        return

    await state.update_data(telelog_page=page)
    text_out, kb = render_telelog_page(results, page, target_disp)

    try:
        await callback.message.edit_text(text_out, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
    except Exception:
        pass
    await callback.answer()


@dp.callback_query(F.data == "tlog_noop")
async def telelog_noop_callback(callback: types.CallbackQuery):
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
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
        )
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for m_id, phone, status, total, success, failed, text_prev, _, _ in mailings:
        st_icon = "Работает" if status == 'running' else (
            "Завершено" if status == 'completed' else ("Остановлено" if status == 'stopped' else "Ошибка"))
        kb.inline_keyboard.append([
            InlineKeyboardButton(text=f"#{m_id} | {phone} | {success}/{total} [{st_icon}]",
                                 callback_data=f"mail_info:{m_id}")
        ])

    kb.inline_keyboard.append([InlineKeyboardButton(text="Очистить историю", callback_data="clear_all_mailings")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])

    await callback.message.answer("<b>Ваши рассылки:</b>", reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("mail_info:"))
async def show_mailing_detail_callback(callback: types.CallbackQuery):
    m_id = int(callback.data.split(":")[1])
    m_data = get_mailing_by_id(m_id, callback.from_user.id)
    if not m_data:
        await callback.answer("Рассылка не найдена", show_alert=True)
        return

    m_id, phone, status, total, success, failed, text_prev, start_time, ended_time = m_data
    info_text = (
        f"<b>Рассылка #{m_id}</b>\n"
        f"Аккаунт: <code>{html.escape(phone)}</code>\n"
        f"Статус: <b>{status}</b>\n"
        f"Успешно: <b>{success}</b> | Ошибки: <b>{failed}</b> из <b>{total}</b>\n"
        f"Текст: <i>{html.escape(text_prev[:60])}...</i>"
    )

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    if status == 'running':
        kb.inline_keyboard.append([InlineKeyboardButton(text="Остановить", callback_data=f"stop_mail:{m_id}")])
    kb.inline_keyboard.append([InlineKeyboardButton(text="Удалить эту рассылку", callback_data=f"del_mail:{m_id}")])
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
        acc_id, phone, session_str, last_mailed, first_name, last_name, username = acc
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
        if emoji == "🟡":
            has_yellow = True
        elif emoji == "🔴":
            has_red = True

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    if has_yellow:
        kb.inline_keyboard.append(
            [InlineKeyboardButton(text="Апелляция для всех 🟡", callback_data="appeal_all_yellow")])
    if has_red:
        kb.inline_keyboard.append([InlineKeyboardButton(text="Удалить невалид 🔴", callback_data="clean_dead_accs")])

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
        acc_id, phone, session_str, _, first_name, last_name, username = acc
        async with semaphore:
            emoji, _ = await check_account_full_status(session_str, acc_id=acc_id)
            if emoji == "🟡":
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
        await callback.message.edit_text(
            "Аккаунты со спам-блоком не найдены.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
        )
        return

    kb.inline_keyboard.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])

    await callback.message.edit_text(
        "<b>Результаты запуска ИИ-апелляций:</b>\n\n" + "\n\n".join(report_lines),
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
        if emoji == "🔴":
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
    await callback.message.answer("<b>Введите номер телефона:</b>\nПример: <code>+380991234567</code>", reply_markup=kb, parse_mode="HTML")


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
        acc_id, phone, session_str, _, first_name, last_name, username = acc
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
                                             reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                                                 [InlineKeyboardButton(text="Удалить", callback_data=f"acc_del:{acc_id}")],
                                                 [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]
                                             ]), parse_mode="HTML")
            return

        me = await client.get_me()
        if me:
            update_account_profile_info(acc_id, me.first_name, me.last_name, me.username)

        info_text = (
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

    _, phone, session_str, _, _, _, _ = acc_data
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
        acc_id, phone, _, _, first_name, last_name, username = acc
        disp_name = format_account_display_name(phone, first_name, last_name, username)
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

    accounts = get_user_accounts(callback.from_user.id)
    if not accounts:
        await callback.message.answer(
            "В системе нет доступных аккаунтов для рассылки.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
        )
        return

    status_msg = await callback.message.answer("Загрузка аккаунтов...")

    async def get_btn(acc):
        acc_id, phone, session_str, last_mailed, first_name, last_name, username = acc
        emoji = await get_account_status_emoji(session_str, acc_id=acc_id)
        refreshed = get_account_by_id(acc_id, callback.from_user.id) or acc
        disp_name = format_account_display_name(phone, refreshed[4], refreshed[5], refreshed[6], emoji=emoji)
        return [InlineKeyboardButton(text=disp_name, callback_data=f"mail_acc:{acc_id}")]

    buttons = await asyncio.gather(*[get_btn(acc) for acc in accounts])
    buttons.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])
    kb = InlineKeyboardMarkup(inline_keyboard=list(buttons))

    await state.set_state(MailingSG.selecting_account)
    await status_msg.edit_text("<b>Выберите аккаунт для рассылки:</b>", reply_markup=kb, parse_mode="HTML")


@dp.callback_query(MailingSG.selecting_account, F.data.startswith("mail_acc:"))
async def select_account_for_mail(callback: types.CallbackQuery, state: FSMContext):
    acc_id = int(callback.data.split(":")[1])

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Перейти к тексту", callback_data="mail_media_done")],
        [InlineKeyboardButton(text="Без медиа", callback_data="mail_media_skip")]
    ])

    prompt_msg = await callback.message.edit_text(
        "<b>Загрузка фото/видео (До 20 шт):</b>\nДобавлено: <b>0</b>\n\nОтправляйте медиафайлы или нажмите <b>«Перейти к тексту»</b>.",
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

    await state.update_data(targets=targets)
    await state.set_state(MailingSG.confirm)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Начать рассылку", callback_data="start_mailing_now")],
        [InlineKeyboardButton(text="Отмена", callback_data="menu:close")]
    ])

    await message.answer(
        f"<b>Подтверждение рассылки:</b>\n"
        f"Получателей: <b>{len(targets)}</b>\n"
        f"Медиафайлов: <b>{len(media_msg_ids)}</b>\n"
        f"Длина текста: <b>{len(mail_text)}</b> символов",
        reply_markup=kb,
        parse_mode="HTML"
    )


async def run_background_mailing(mailing_id: int, user_id: int, acc_id: int, media_msg_ids: List[int], mail_text: str,
                                 targets: List[str]):
    acc_data = get_account_by_id(acc_id, user_id)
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
            f"<b>Рассылка #{mailing_id} завершена!</b>\nАккаунт: <code>{html.escape(disp_name)}</code>\nУспешно: <b>{success}</b> | Ошибки: <b>{failed}</b>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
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
        f"<b>Рассылка #{mailing_id} запущена!</b>\nПроцесс выполняется в фоновом режиме.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        parse_mode="HTML"
    )


# =========================================================
# ПОИСК ПО НОМЕРАМ ТЕЛЕФОНОВ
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
        "<b>Поиск аккаунтов по номерам телефонов:</b>\n\n"
        "Отправьте номера телефонов <b>в столбик</b> "
        "или загрузите <b>.txt файл</b> со списком номеров.\n\n"
        "Пример:\n"
        "<code>380991234567</code>\n"
        "<code>+79991234567</code>",
        reply_markup=kb,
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
            "<b>Нет доступных аккаунтов. Добавьте хотя бы 1 аккаунт через «Добавить аккаунт».</b>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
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
        await status_msg.edit_text(
            "Ошибка: все привязанные аккаунты недействительны.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
        )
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
            f"<b>Поиск по номерам завершен!</b>\n\n"
            f"Всего номеров: <b>{len(cleaned_phones)}</b>\n"
            f"Найдено с юзернеймом: <b>{found_with_username}</b>\n"
            f"Без юзернейма / скрыты: <b>{found_without_username}</b>\n"
            f"Использовано аккаунтов: <b>{session_idx + 1} из {len(sessions_to_use)}</b>\n\n"
            f"<i>Результат сохранен в файле ниже.</i>"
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

@dp.callback_query(F.data == "menu:comments")
async def ask_channel(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>Отправьте ссылку или юзернейм:</b>\n"
        "• <b>Канал / Чат</b>: соберёт комментаторов (авто-вступление в группы)\n"
        "• <b>Профиль пользователя</b>: соберёт подаривших подарки\n\n"
        "Примеры: <code>@username</code> или <code>https://t.me/...</code>",
        reply_markup=kb,
        parse_mode="HTML"
    )


@dp.message(StateFilter(None), F.text)
async def process_channel(message: types.Message):
    text = message.text.strip()
    if not (text.startswith("https://t.me/") or text.startswith("http://t.me/") or text.startswith("@") or text.startswith("+")):
        return

    if not await check_access(message):
        return

    status_msg = await message.answer("Анализ ссылки и подключение аккаунта...")

    parser_client, should_disconnect = await get_parser_client(message.from_user.id)

    if not parser_client:
        await status_msg.edit_text(
            "<b>Для сбора комментаторов добавьте 1 аккаунт через «Добавить аккаунт».</b>\n\n"
            "После добавления аккаунт будет автоматически вступать в каналы/группы и собирать комментаторов.",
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

        await message.answer_document(doc, caption=f"<b>Готово! Собрано уникальных участников: {total}</b>",
                                      parse_mode="HTML")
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
