import asyncio
import io
import os
import sqlite3
import shutil
from datetime import datetime
from typing import List, Optional, Dict
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup

from telethon import TelegramClient, functions
from telethon.tl.functions.channels import JoinChannelRequest, GetFullChannelRequest
from telethon.tl.functions.messages import ImportChatInviteRequest, CheckChatInviteRequest
from telethon.errors import (
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    PhoneNumberBannedError,
    SessionPasswordNeededError,
    PeerFloodError,
    UserPrivacyRestrictedError,
    UserAlreadyParticipantError,
    InviteHashInvalidError,
    InviteHashExpiredError,
)
from telethon.sessions import StringSession
from telethon.tl.types import User

# =========================================================
# ИНИЦИАЛИЗАЦИЯ И НАСТРОЙКИ
# =========================================================

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
API_ID = int(os.getenv("API_ID", 0))
API_HASH = os.getenv("API_HASH")
ADMIN_ID = int(os.getenv("ADMIN_ID", 0))
TG_SESSION = os.getenv("TG_SESSION", "").strip()

MAX_ACCOUNTS_PER_USER = 50

if not BOT_TOKEN or not API_ID or not API_HASH or not ADMIN_ID:
    raise ValueError("Проверьте BOT_TOKEN, API_ID, API_HASH и ADMIN_ID в .env файле!")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

DB_PATH = "accounts.db"
TEMP_PHOTOS_DIR = "temp_photos"
BOT_USERNAME = ""

os.makedirs(TEMP_PHOTOS_DIR, exist_ok=True)

active_mailing_tasks: Dict[int, bool] = {}

system_tg: Optional[TelegramClient] = None
if TG_SESSION:
    system_tg = TelegramClient(
        StringSession(TG_SESSION), API_ID, API_HASH,
        connection_retries=3, retry_delay=2
    )


# =========================================================
# БАЗА ДАННЫХ
# =========================================================

def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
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


# --- ИСТОРИЯ РАССЫЛОК ---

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


# --- АВТО-ОЧИСТКА ВРЕМЕННЫХ ФАЙЛОВ ---

async def auto_clean_temp_files():
    while True:
        try:
            await asyncio.sleep(600)
            now = datetime.now().timestamp()
            if os.path.exists(TEMP_PHOTOS_DIR):
                for filename in os.listdir(TEMP_PHOTOS_DIR):
                    filepath = os.path.join(TEMP_PHOTOS_DIR, filename)
                    if os.path.isfile(filepath) and (now - os.path.getmtime(filepath)) > 1800:
                        try:
                            os.remove(filepath)
                        except Exception:
                            pass
        except Exception:
            pass


# --- АВТОРИЗАЦИЯ И ДОСТУП ---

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


# --- УПРАВЛЕНИЕ АККАУНТАМИ ---

def add_account_to_db(owner_id: int, phone: str, session_string: str, first_name: str = "", last_name: str = "", username: str = ""):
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
        cursor.execute("UPDATE user_accounts SET last_mailed_at = CURRENT_TIMESTAMP WHERE id = ?", (acc_id,))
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


def get_all_accounts():
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT id, phone, session_string FROM user_accounts")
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
        cursor.execute("DELETE FROM user_accounts WHERE id = ? AND owner_id = ?", (acc_id, owner_id))
        conn.commit()


# =========================================================
# ГЛОБАЛЬНЫЙ КЛИЕНТ ДЛЯ ПАРСИНГА БЕЗ АВТОРИЗАЦИИ ПОЛЬЗОВАТЕЛЯ
# =========================================================

async def get_global_parsing_client() -> Optional[TelegramClient]:
    """
    Возвращает системный клиент или ЛЮБОЙ доступный рабочий аккаунт из базы.
    Пользователю больше НЕ НУЖНО добавлять свой аккаунт для парсинга!
    """
    global system_tg

    # 1. Проверяем главный системный клиент из TG_SESSION
    if system_tg:
        try:
            if not system_tg.is_connected():
                await system_tg.connect()
            if await system_tg.is_user_authorized():
                return system_tg
        except Exception:
            pass

    # 2. Если системного клиента нет, берем ЛЮБОЙ подключенный аккаунт из базы бота
    all_accs = get_all_accounts()
    for acc in all_accs:
        session_str = acc[2]
        client = TelegramClient(StringSession(session_str), API_ID, API_HASH)
        try:
            await client.connect()
            if await client.is_user_authorized():
                return client
            await client.disconnect()
        except Exception:
            pass

    return None


# =========================================================
# FSM СОСТОЯНИЯ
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


# =========================================================
# ПРОВЕРКА СТАТУСА И SPAMBOT
# =========================================================

async def check_account_full_status(session_str: str, acc_id: Optional[int] = None) -> tuple[str, str]:
    client = TelegramClient(StringSession(session_str), API_ID, API_HASH, connection_retries=2, retry_delay=1)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            return "🔴", "Сессия слетела"

        me = await client.get_me()
        if not me or getattr(me, 'restricted', False):
            return "🔴", "Заблокирован"

        if acc_id and me:
            update_account_profile_info(acc_id, me.first_name, me.last_name, me.username)

        try:
            async with client.conversation('@SpamBot', timeout=4) as conv:
                await conv.send_message('/start')
                resp = await conv.get_response()
                text = resp.text.lower()

                if any(phrase in text for phrase in ["свободен", "good news", "никаких ограничений", "no limits"]):
                    return "🟢", "Активен"
                else:
                    return "🟡", "Спам-блок"
        except Exception:
            return "🟢", "Активен"

    except Exception:
        return "🔴", "Невалид"
    finally:
        await client.disconnect()


async def smart_click_or_send_step(conv, prev_resp, keywords: list, default_text: str):
    if not prev_resp:
        return None

    if prev_resp.buttons:
        target_row, target_col = None, None
        for r_idx, row in enumerate(prev_resp.buttons):
            for c_idx, button in enumerate(row):
                btn_txt = button.text.lower()
                if any(kw.lower() in btn_txt for kw in keywords):
                    target_row, target_col = r_idx, c_idx
                    break
            if target_row is not None:
                break

        if target_row is None and len(prev_resp.buttons) > 0 and len(prev_resp.buttons[0]) > 0:
            target_row, target_col = 0, 0

        if target_row is not None:
            try:
                await prev_resp.click(target_row, target_col)
                return await conv.get_response()
            except Exception:
                pass

    await conv.send_message(default_text)
    return await conv.get_response()


async def submit_spambot_appeal(session_str: str) -> tuple[bool, str]:
    appeal_text = "Здравствуйте! Мой аккаунт ограничен по ошибке. Я не рассылал спам. Проверьте, пожалуйста."
    client = TelegramClient(StringSession(session_str), API_ID, API_HASH, connection_retries=2, retry_delay=1)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            return False, "❌ Сессия недействительна."

        async with client.conversation('@SpamBot', timeout=10) as conv:
            await conv.send_message('/start')
            resp1 = await conv.get_response()
            text1 = resp1.text.lower() if resp1 and resp1.text else ""

            if any(phrase in text1 for phrase in ["свободен", "good news", "никаких ограничений", "no limits"]):
                return True, "🟢 Нет спамблока."

            resp2 = await smart_click_or_send_step(conv, resp1, ["mistake", "ошибка"], "This is a mistake")
            resp3 = await smart_click_or_send_step(conv, resp2, ["yes", "да"], "Yes")
            resp4 = await smart_click_or_send_step(conv, resp3, ["confirm", "подтвержд", "yes", "да"], "Yes")

            await conv.send_message(appeal_text)
            resp_final = await conv.get_response()

            final_text = resp_final.text[:200] if resp_final and resp_final.text else "Заявка принята."
            return True, f"✅ **Заявка отправлена!**\n\nОтвет бота: {final_text}"

    except Exception as e:
        return False, f"❌ Ошибка: {e}"
    finally:
        await client.disconnect()


# =========================================================
# КЛАВИАТУРЫ И АВТОРИЗАЦИЯ
# =========================================================

def main_keyboard(user_id: int = 0):
    kb = [
        [types.KeyboardButton(text="🔎 Поиск по ссылке / комментариям")],
        [
            types.KeyboardButton(text="➕ Добавить аккаунт"),
            types.KeyboardButton(text="📱 Мои аккаунты")
        ],
        [
            types.KeyboardButton(text="🔍 Чекер аккаунтов"),
            types.KeyboardButton(text="📢 Рассылка")
        ],
        [types.KeyboardButton(text="📋 Список рассылок")]
    ]
    if user_id == ADMIN_ID:
        kb.append([types.KeyboardButton(text="👑 Админ-панель")])
    return types.ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True)


async def check_access(message: types.Message) -> bool:
    user_id = message.from_user.id
    status = get_user_access_status(user_id)
    if status == "approved":
        return True
    if status == "denied":
        await message.answer("❌ Доступ запрещен.")
        return False
    await message.answer("⏳ Доступ ожидает подтверждения администратором.")
    return False


# =========================================================
# START И АДМИН-ОДОБРЕНИЕ
# =========================================================

@dp.message(CommandStart())
async def start_cmd(message: types.Message, state: FSMContext):
    await state.clear()
    user_id = message.from_user.id
    status = get_user_access_status(user_id)

    if status == "approved":
        await message.answer(
            "👋 **Панель управления активирована.**\nИспользуйте меню ниже:",
            reply_markup=main_keyboard(user_id),
            parse_mode="Markdown"
        )
        return

    if status == "denied":
        await message.answer("❌ Доступ запрещен.")
        return

    set_user_access_status(user_id, "pending")
    user_info = f"👤 Пользователь: {message.from_user.full_name}\n" \
                f"🏷 Username: @{message.from_user.username or 'нет'}\n" \
                f"🆔 ID: `{user_id}`"

    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Разрешить", callback_data=f"adm_app:{user_id}"),
        InlineKeyboardButton(text="❌ Запретить", callback_data=f"adm_den:{user_id}")
    ]])

    await bot.send_message(ADMIN_ID, f"🔔 **Заявка на доступ:**\n\n{user_info}", reply_markup=kb, parse_mode="Markdown")
    await message.answer("⏳ Заявка отправлена админу. Ожидайте решения.")


@dp.callback_query(F.data.startswith("adm_app:"))
async def approve_user_callback(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "approved")
    await callback.message.edit_text(f"✅ Доступ разрешен для `{target_user_id}`", parse_mode="Markdown")
    try:
        await bot.send_message(target_user_id, "🎉 **Доступ одобрен!**", reply_markup=main_keyboard(target_user_id), parse_mode="Markdown")
    except Exception:
        pass


@dp.callback_query(F.data.startswith("adm_den:"))
async def deny_user_callback(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "denied")
    await callback.message.edit_text(f"❌ Доступ отклонен для `{target_user_id}`", parse_mode="Markdown")


@dp.message(F.text == "👑 Админ-панель")
async def admin_panel_cmd(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        return
    users = get_all_managed_users()
    if not users:
        await message.answer("Список пользователей пуст.")
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for uid, status in users:
        emoji = "✅" if status == "approved" else "❌"
        kb.inline_keyboard.append([InlineKeyboardButton(text=f"{emoji} Пользователь {uid}", callback_data=f"adm_user:{uid}")])
    await message.answer("👑 **Панель Главного Администратора**", reply_markup=kb, parse_mode="Markdown")


@dp.callback_query(F.data.startswith("adm_user:"))
async def process_adm_user_manage(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    target_user_id = int(callback.data.split(":")[1])
    status = get_user_access_status(target_user_id)
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    if status == "approved":
        kb.inline_keyboard.append([InlineKeyboardButton(text="❌ Отозвать доступ", callback_data=f"adm_revoke:{target_user_id}")])
    else:
        kb.inline_keyboard.append([InlineKeyboardButton(text="✅ Выдать доступ", callback_data=f"adm_grant:{target_user_id}")])
    await callback.message.edit_text(f"👤 Пользователь `{target_user_id}`\nСтатус: `{status}`", reply_markup=kb, parse_mode="Markdown")


@dp.callback_query(F.data.startswith("adm_revoke:"))
async def process_adm_revoke(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "denied")
    await callback.answer("Заблокирован")
    await process_adm_user_manage(callback)


@dp.callback_query(F.data.startswith("adm_grant:"))
async def process_adm_grant(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "approved")
    await callback.answer("Одобрен")
    await process_adm_user_manage(callback)


# =========================================================
# СПИСОК РАССЫЛОК
# =========================================================

@dp.message(F.text == "📋 Список рассылок")
async def show_mailings_list_cmd(message: types.Message):
    if not await check_access(message):
        return
    mailings = get_user_mailings(message.from_user.id)
    if not mailings:
        await message.answer("📋 У вас пока нет созданных рассылок.")
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for m_id, phone, status, total, success, failed, text_prev, start_time, _ in mailings:
        st_icon = "🔄" if status == 'running' else ("✅" if status == 'completed' else "🛑")
        kb.inline_keyboard.append([InlineKeyboardButton(text=f"{st_icon} #{m_id} | {phone} | {success}/{total}", callback_data=f"mail_info:{m_id}")])
    await message.answer("📋 **Ваши рассылки:**", reply_markup=kb, parse_mode="Markdown")


@dp.callback_query(F.data.startswith("mail_info:"))
async def show_mailing_detail_callback(callback: types.CallbackQuery):
    m_id = int(callback.data.split(":")[1])
    m_data = get_mailing_by_id(m_id, callback.from_user.id)
    if not m_data:
        await callback.answer("Рассылка не найдена!")
        return
    m_id, phone, status, total, success, failed, text_prev, start_time, ended_time = m_data
    info_text = (
        f"📋 **Детали рассылки #{m_id}**\n\n"
        f"📱 Аккаунт: `{phone}`\n"
        f"📊 Статус: `{status}`\n"
        f"👥 Прогресс: **{success + failed} / {total}**\n"
        f"✅ Успешно: **{success}** | ❌ Ошибок: **{failed}**\n"
        f"🕒 Запущена: `{format_datetime(start_time)}`"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    if status == 'running':
        kb.inline_keyboard.append([InlineKeyboardButton(text="🛑 Остановить", callback_data=f"stop_mail:{m_id}")])
    await callback.message.edit_text(info_text, reply_markup=kb, parse_mode="Markdown")


@dp.callback_query(F.data.startswith("stop_mail:"))
async def stop_specific_mailing_callback(callback: types.CallbackQuery):
    m_id = int(callback.data.split(":")[1])
    active_mailing_tasks[m_id] = False
    await callback.answer("Запрос на остановку отправлен!")
    await show_mailing_detail_callback(callback)


# =========================================================
# ЧЕКЕР АККАУНТОВ
# =========================================================

@dp.message(F.text == "🔍 Чекер аккаунтов")
async def run_account_checker(message: types.Message):
    if not await check_access(message):
        return
    accounts = get_user_accounts(message.from_user.id)
    if not accounts:
        await message.answer("❌ У вас нет привязанных аккаунтов.")
        return

    status_msg = await message.answer(f"⏳ Проверка {len(accounts)} аккаунтов...")
    semaphore = asyncio.Semaphore(5)

    async def check_task(acc):
        acc_id, phone, session_str, last_mailed, first_name, last_name, username = acc
        async with semaphore:
            emoji, desc = await check_account_full_status(session_str, acc_id=acc_id)
            return acc_id, phone, emoji, desc, last_mailed, first_name, last_name, username

    results = await asyncio.gather(*[check_task(acc) for acc in accounts])
    report_lines = []
    has_red, has_yellow = False, False

    for acc_id, phone, emoji, desc, last_mailed, first_name, last_name, username in results:
        disp_name = format_account_display_name(phone, first_name, last_name, username, emoji=emoji)
        report_lines.append(f"`{disp_name}` — {desc}")
        if emoji == "🟡":
            has_yellow = True
        elif emoji == "🔴":
            has_red = True

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    if has_yellow:
        kb.inline_keyboard.append([InlineKeyboardButton(text="📩 Подать апелляции 🟡", callback_data="appeal_all_yellow")])
    if has_red:
        kb.inline_keyboard.append([InlineKeyboardButton(text="🗑 Удалить невалид 🔴", callback_data="clean_dead_accs")])

    await status_msg.edit_text("📊 **Результаты проверки:**\n\n" + "\n".join(report_lines), reply_markup=kb if (has_red or has_yellow) else None, parse_mode="Markdown")


@dp.callback_query(F.data == "appeal_all_yellow")
async def appeal_all_yellow_callback(callback: types.CallbackQuery):
    accounts = get_user_accounts(callback.from_user.id)
    await callback.message.edit_text("⏳ Подача апелляций в @SpamBot...")
    semaphore = asyncio.Semaphore(3)

    async def appeal_task(acc):
        acc_id, phone, session_str, _, first_name, last_name, username = acc
        async with semaphore:
            emoji, _ = await check_account_full_status(session_str, acc_id=acc_id)
            if emoji == "🟡":
                ok, text = await submit_spambot_appeal(session_str)
                disp_name = format_account_display_name(phone, first_name, last_name, username)
                return disp_name, ok
            return phone, None

    results = await asyncio.gather(*[appeal_task(acc) for acc in accounts])
    lines = [f"`{name}`: {'✅' if ok else '❌'}" for name, ok in results if ok is not None]
    await callback.message.edit_text("📩 **Результаты апелляций:**\n\n" + ("\n".join(lines) if lines else "Нет аккаунтов со спамблоком."), parse_mode="Markdown")


@dp.callback_query(F.data == "clean_dead_accs")
async def clean_dead_accounts_callback(callback: types.CallbackQuery):
    accounts = get_user_accounts(callback.from_user.id)
    semaphore = asyncio.Semaphore(5)

    async def check_and_delete(acc):
        acc_id, phone, session_str, _, _, _, _ = acc
        async with semaphore:
            emoji, _ = await check_account_full_status(session_str, acc_id=acc_id)
            if emoji == "🔴":
                delete_account_from_db(acc_id, callback.from_user.id)
                return True
            return False

    results = await asyncio.gather(*[check_and_delete(acc) for acc in accounts])
    deleted = sum(1 for r in results if r)
    await callback.message.edit_text(f"🗑 Удалено невалидных аккаунтов: **{deleted}**", parse_mode="Markdown")


# =========================================================
# ДОБАВЛЕНИЕ АККАУНТА
# =========================================================

@dp.message(F.text == "➕ Добавить аккаунт")
async def add_account_start(message: types.Message, state: FSMContext):
    if not await check_access(message):
        return
    count = count_user_accounts(message.from_user.id)
    if count >= MAX_ACCOUNTS_PER_USER:
        await message.answer(f"❌ Достигнут лимит в {MAX_ACCOUNTS_PER_USER} аккаунтов.")
        return

    await state.clear()
    await state.set_state(AddAccountSG.waiting_for_phone)
    await message.answer(f"📱 Введите номер телефона (`+380...` или `+7...`):", parse_mode="Markdown")


@dp.message(AddAccountSG.waiting_for_phone, F.text)
async def process_phone(message: types.Message, state: FSMContext):
    phone = message.text.strip().replace(" ", "")
    status_msg = await message.answer("⏳ Запрос кода...")

    client = TelegramClient(StringSession(), API_ID, API_HASH)
    await client.connect()
    try:
        res = await client.send_code_request(phone)
        await state.update_data(phone=phone, phone_code_hash=res.phone_code_hash, temp_session=client.session.save())
        await state.set_state(AddAccountSG.waiting_for_code)
        await status_msg.edit_text(f"📩 Введите код из Telegram для `{phone}`:", parse_mode="Markdown")
    except Exception as e:
        await status_msg.edit_text(f"❌ Ошибка: {e}")
        await state.clear()
    finally:
        await client.disconnect()


@dp.message(AddAccountSG.waiting_for_code, F.text)
async def process_code(message: types.Message, state: FSMContext):
    code = message.text.strip()
    data = await state.get_data()
    phone, phone_code_hash, temp_session = data["phone"], data["phone_code_hash"], data["temp_session"]
    status_msg = await message.answer("⏳ Авторизация...")

    client = TelegramClient(StringSession(temp_session), API_ID, API_HASH)
    await client.connect()
    try:
        await client.sign_in(phone=phone, code=code, phone_code_hash=phone_code_hash)
        me = await client.get_me()
        if BOT_USERNAME:
            try:
                await client.send_message(await client.get_entity(BOT_USERNAME), "/start")
            except Exception:
                pass

        add_account_to_db(message.from_user.id, phone, client.session.save(), me.first_name, me.last_name, me.username)
        await state.clear()
        await status_msg.edit_text(f"🎉 Аккаунт `{phone}` успешно добавлен!", parse_mode="Markdown")
    except SessionPasswordNeededError:
        await state.set_state(AddAccountSG.waiting_for_2fa)
        await status_msg.edit_text("🔐 Введите пароль 2FA:")
    except Exception as e:
        await status_msg.edit_text(f"❌ Ошибка: {e}")
        await state.clear()
    finally:
        await client.disconnect()


@dp.message(AddAccountSG.waiting_for_2fa, F.text)
async def process_2fa(message: types.Message, state: FSMContext):
    password = message.text.strip()
    data = await state.get_data()
    phone, temp_session = data["phone"], data["temp_session"]
    status_msg = await message.answer("⏳ Проверка 2FA...")

    client = TelegramClient(StringSession(temp_session), API_ID, API_HASH)
    await client.connect()
    try:
        await client.sign_in(password=password)
        me = await client.get_me()
        if BOT_USERNAME:
            try:
                await client.send_message(await client.get_entity(BOT_USERNAME), "/start")
            except Exception:
                pass

        add_account_to_db(message.from_user.id, phone, client.session.save(), me.first_name, me.last_name, me.username)
        await state.clear()
        await status_msg.edit_text(f"🎉 Аккаунт `{phone}` добавлен!", parse_mode="Markdown")
    except Exception as e:
        await status_msg.edit_text(f"❌ Ошибка: {e}")
        await state.clear()
    finally:
        await client.disconnect()


# =========================================================
# ПРОСМОТР И УПРАВЛЕНИЕ АККАУНТАМИ
# =========================================================

@dp.message(F.text == "📱 Мои аккаунты")
async def show_my_accounts(message: types.Message):
    if not await check_access(message):
        return
    accounts = get_user_accounts(message.from_user.id)
    if not accounts:
        await message.answer("❌ Нет привязанных аккаунтов.")
        return

    status_msg = await message.answer("⏳ Быстрая проверка статусов аккаунтов...")
    semaphore = asyncio.Semaphore(5)

    async def get_acc_btn_info(acc):
        acc_id, phone, session_str, last_mailed, first_name, last_name, username = acc
        async with semaphore:
            emoji, _ = await check_account_full_status(session_str, acc_id=acc_id)
            disp_name = format_account_display_name(phone, first_name, last_name, username, emoji=emoji)
            return acc_id, disp_name

    results = await asyncio.gather(*[get_acc_btn_info(acc) for acc in accounts])
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for acc_id, disp_name in results:
        kb.inline_keyboard.append([InlineKeyboardButton(text=disp_name, callback_data=f"acc_info:{acc_id}")])

    await status_msg.edit_text(f"📱 **Ваши аккаунты ({len(accounts)}/{MAX_ACCOUNTS_PER_USER}):**", reply_markup=kb, parse_mode="Markdown")


@dp.callback_query(F.data.startswith("acc_info:"))
async def process_account_info(callback: types.CallbackQuery):
    acc_id = int(callback.data.split(":")[1])
    acc_data = get_account_by_id(acc_id, callback.from_user.id)
    if not acc_data:
        await callback.answer("Аккаунт не найден!")
        return

    _, phone, session_str, last_mailed, _, _, _ = acc_data
    client = TelegramClient(StringSession(session_str), API_ID, API_HASH)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            await callback.message.edit_text(f"❌ Сессия `{phone}` слетела.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="🗑 Удалить", callback_data=f"acc_del:{acc_id}")
            ]]), parse_mode="Markdown")
            return

        me = await client.get_me()
        update_account_profile_info(acc_id, me.first_name, me.last_name, me.username)

        info_text = (
            f"📱 **Аккаунт:** `{phone}`\n"
            f"👤 **Имя:** {me.first_name or ''} {me.last_name or ''}\n"
            f"🏷 **Username:** @{me.username or 'нет'}\n"
            f"🆔 **ID:** `{me.id}`\n"
            f"📅 **Рассылал:** `{format_datetime(last_mailed)}`"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📩 Подать апелляцию", callback_data=f"acc_appeal:{acc_id}")],
            [InlineKeyboardButton(text="🗑 Удалить аккаунт", callback_data=f"acc_del:{acc_id}")]
        ])
        await callback.message.edit_text(info_text, reply_markup=kb, parse_mode="Markdown")
    except Exception as e:
        await callback.message.edit_text(f"Ошибка: {e}")
    finally:
        await client.disconnect()


@dp.callback_query(F.data.startswith("acc_appeal:"))
async def process_account_appeal(callback: types.CallbackQuery):
    acc_id = int(callback.data.split(":")[1])
    acc_data = get_account_by_id(acc_id, callback.from_user.id)
    if not acc_data:
        return
    _, phone, session_str, _, _, _, _ = acc_data
    await callback.message.edit_text("⏳ Отправка апелляции...")
    ok, text = await submit_spambot_appeal(session_str)
    await callback.message.edit_text(f"📱 `{phone}`\n\n{text}", parse_mode="Markdown")


@dp.callback_query(F.data.startswith("acc_del:"))
async def process_account_delete(callback: types.CallbackQuery):
    acc_id = int(callback.data.split(":")[1])
    delete_account_from_db(acc_id, callback.from_user.id)
    await callback.answer("Удалено!")
    await show_my_accounts(callback.message)


# =========================================================
# РАССЫЛКА МЕДИА + ТЕКСТ (С ПОДДЕРЖКОЙ ФОТО И ВИДЕО)
# =========================================================

@dp.message(F.text == "📢 Рассылка")
async def start_mailing_flow(message: types.Message, state: FSMContext):
    if not await check_access(message):
        return
    await state.clear()
    accounts = get_user_accounts(message.from_user.id)
    if not accounts:
        await message.answer("❌ У вас нет привязанных аккаунтов для рассылки! Сначала добавьте аккаунт через кнопку «➕ Добавить аккаунт».")
        return

    status_msg = await message.answer(f"⏳ Сканирование {len(accounts)} аккаунтов...")
    semaphore = asyncio.Semaphore(5)

    async def check_acc_task(acc):
        acc_id, phone, session_str, last_mailed, first_name, last_name, username = acc
        async with semaphore:
            emoji, _ = await check_account_full_status(session_str, acc_id=acc_id)
            return acc_id, phone, emoji, last_mailed, first_name, last_name, username

    results = await asyncio.gather(*[check_acc_task(acc) for acc in accounts])
    kb = InlineKeyboardMarkup(inline_keyboard=[])

    for acc_id, phone, emoji, last_mailed, first_name, last_name, username in results:
        disp_name = format_account_display_name(phone, first_name, last_name, username, emoji=emoji)
        kb.inline_keyboard.append([InlineKeyboardButton(text=disp_name, callback_data=f"mail_acc:{acc_id}")])

    await state.set_state(MailingSG.selecting_account)
    await status_msg.edit_text("📢 **Выберите аккаунт для рассылки:**", reply_markup=kb, parse_mode="Markdown")


@dp.callback_query(MailingSG.selecting_account, F.data.startswith("mail_acc:"))
async def select_account_for_mail(callback: types.CallbackQuery, state: FSMContext):
    acc_id = int(callback.data.split(":")[1])
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Перейти к тексту", callback_data="mail_media_done")],
        [InlineKeyboardButton(text="⏭ Без медиа", callback_data="mail_media_skip")]
    ])
    prompt_msg = await callback.message.edit_text(
        "🖼🎥 **Загрузка медиафайлов (фото/видео):**\n"
        "Отправляйте фото или видео по одному или альбомом.\n"
        "Затем нажмите **«✅ Перейти к тексту»**.",
        reply_markup=kb,
        parse_mode="Markdown"
    )
    await state.update_data(acc_id=acc_id, media_files=[], prompt_msg_id=prompt_msg.message_id)
    await state.set_state(MailingSG.waiting_for_media)


@dp.message(MailingSG.waiting_for_media, F.photo | F.video)
async def process_mailing_media(message: types.Message, state: FSMContext):
    data = await state.get_data()
    media_files: List[str] = data.get("media_files", [])
    prompt_msg_id: Optional[int] = data.get("prompt_msg_id")

    file_id = message.photo[-1].file_id if message.photo else message.video.file_id
    ext = ".jpg" if message.photo else ".mp4"
    local_path = os.path.join(TEMP_PHOTOS_DIR, f"mail_{message.message_id}_{len(media_files)}{ext}")

    tg_file = await bot.get_file(file_id)
    await bot.download_file(tg_file.file_path, destination=local_path)

    media_files.append(local_path)
    await state.update_data(media_files=media_files)

    if prompt_msg_id:
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Перейти к тексту", callback_data="mail_media_done")]])
        try:
            await bot.edit_message_text(
                f"📁 Загружено медиафайлов: **{len(media_files)}** шт.\nОтправляйте ещё или нажмите кнопку ниже:",
                chat_id=message.chat.id,
                message_id=prompt_msg_id,
                reply_markup=kb,
                parse_mode="Markdown"
            )
        except Exception:
            pass


@dp.callback_query(MailingSG.waiting_for_media, F.data.in_({"mail_media_done", "mail_media_skip"}))
async def media_done_callback(callback: types.CallbackQuery, state: FSMContext):
    if callback.data == "mail_media_skip":
        await state.update_data(media_files=[])
    await state.set_state(MailingSG.waiting_for_text)
    await callback.message.edit_text("✍️ **Введите текст сообщения:**", parse_mode="Markdown")


@dp.message(MailingSG.waiting_for_text, F.text)
async def process_mailing_text(message: types.Message, state: FSMContext):
    await state.update_data(mail_text=message.text.strip())
    await state.set_state(MailingSG.waiting_for_targets)
    await message.answer("👥 **Отправьте список юзеров столбиком:**\n\n`@user1`\n`@user2`", parse_mode="Markdown")


@dp.message(MailingSG.waiting_for_targets, F.text)
async def process_mailing_targets(message: types.Message, state: FSMContext):
    targets = [line.strip() if line.strip().startswith("@") else f"@{line.strip()}" for line in message.text.strip().split("\n") if line.strip()]
    targets = list(dict.fromkeys(targets))

    if not targets:
        await message.answer("❌ Список юзеров пуст. Введите снова:")
        return

    data = await state.get_data()
    await state.update_data(targets=targets)
    await state.set_state(MailingSG.confirm)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚀 Начать рассылку", callback_data="start_mailing_now")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_mailing")]
    ])

    await message.answer(
        f"📋 **Подтверждение:**\n"
        f"👥 Получателей: **{len(targets)}**\n"
        f"🖼🎥 Медиа: **{len(data.get('media_files', []))}** шт.\n"
        f"✍️ Текст: {data.get('mail_text', '')[:100]}...",
        reply_markup=kb,
        parse_mode="Markdown"
    )


async def run_background_mailing(mailing_id: int, user_id: int, acc_id: int, media_files: List[str], mail_text: str, targets: List[str]):
    acc_data = get_account_by_id(acc_id, user_id)
    if not acc_data:
        finish_mailing_record(mailing_id, 0, len(targets), 'error')
        return

    _, phone, session_str, _, _, _, _ = acc_data
    active_mailing_tasks[mailing_id] = True
    client = TelegramClient(StringSession(session_str), API_ID, API_HASH)

    try:
        await client.connect()
        success, failed = 0, 0
        was_cancelled = False

        for target in targets:
            if not active_mailing_tasks.get(mailing_id, True):
                was_cancelled = True
                break
            try:
                if media_files:
                    await client.send_file(target, file=media_files, caption=mail_text)
                else:
                    await client.send_message(target, mail_text)
                success += 1
            except PeerFloodError:
                failed += 1
                break
            except Exception:
                failed += 1

            update_mailing_progress(mailing_id, success, failed, 'running')
            await asyncio.sleep(4)

        finish_mailing_record(mailing_id, success, failed, 'stopped' if was_cancelled else 'completed')
        if success > 0:
            update_account_last_mailed(acc_id)

        report = f"🏁 **Рассылка #{mailing_id} завершена!**\n✅ Успешно: **{success}** | ❌ Ошибок: **{failed}**"
        await bot.send_message(user_id, report, parse_mode="Markdown")

    except Exception:
        finish_mailing_record(mailing_id, 0, len(targets), 'error')
    finally:
        await client.disconnect()
        active_mailing_tasks.pop(mailing_id, None)
        for path in media_files:
            if os.path.exists(path):
                try:
                    os.remove(path)
                except Exception:
                    pass


@dp.callback_query(MailingSG.confirm, F.data == "start_mailing_now")
async def run_mailing(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    mailing_id = create_mailing_record(callback.from_user.id, "Account", len(data["targets"]), data["mail_text"])
    
    asyncio.create_task(run_background_mailing(
        mailing_id, callback.from_user.id, data["acc_id"], data.get("media_files", []), data["mail_text"], data["targets"]
    ))

    await state.clear()
    await callback.message.edit_text(f"🚀 **Рассылка #{mailing_id} запущена в фоновом режиме!**", reply_markup=main_keyboard(callback.from_user.id), parse_mode="Markdown")


@dp.callback_query(F.data == "cancel_mailing")
async def cancel_mailing(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text("❌ Отменено.")


# =========================================================
# УНИВЕРСАЛЬНЫЙ ПОИСК БЕЗ ВХОДА В АККАУНТ ДЛЯ ПОЛЬЗОВАТЕЛЕЙ
# =========================================================

@dp.message(F.text == "🔎 Поиск по ссылке / комментариям")
async def ask_target(message: types.Message):
    if not await check_access(message):
        return
    await message.answer(
        "Отправьте ссылку на Канал, Чат или Пользователя:\n\n"
        "• **Канал / Чат:** `@channel` или `https://t.me/joinchat/...` (Сбор комментаторов)\n"
        "• **Пользователь:** `@username` или `https://t.me/username` (Анализ профиля и Подарков)\n\n"
        "ℹ️ _Авторизация не требуется — сбор выполняется через сервера бота._",
        parse_mode="Markdown"
    )


@dp.message(StateFilter(None), F.text)
async def process_target_link(message: types.Message):
    text = message.text.strip()
    if not (text.startswith("https://t.me/") or text.startswith("http://t.me/") or text.startswith("@") or text.startswith("+")):
        return
    if not await check_access(message):
        return

    tg_client = await get_global_parsing_client()
    if not tg_client:
        await message.answer(
            "⏳ **Сервис парсинга временно недоступен.**\n"
            "Администратор еще не загрузил рабочие аккаунты для общего сбора.",
            parse_mode="Markdown"
        )
        return

    status_msg = await message.answer("⏳ Анализ ссылки...")

    try:
        entity = None
        if "+" in text or "joinchat/" in text:
            hash_str = text.split("+")[-1].split("?")[0] if "+" in text else text.split("joinchat/")[-1].split("?")[0]
            try:
                res = await tg_client(ImportChatInviteRequest(hash_str))
                entity = res.chats[0] if hasattr(res, 'chats') and res.chats else None
            except UserAlreadyParticipantError:
                pass
            except Exception:
                pass

        if not entity:
            entity = await tg_client.get_entity(text)

        # 1. ОБРАБОТКА ЛИЧНОГО АККАУНТА (ПОЛЬЗОВАТЕЛЯ)
        if isinstance(entity, User):
            user_info_text = (
                f"👤 **Информация о пользователе:**\n\n"
                f"🆔 ID: `{entity.id}`\n"
                f"👤 Имя: **{entity.first_name or ''} {entity.last_name or ''}**\n"
                f"🏷 Username: @{entity.username or 'нет'}\n"
            )

            gifts_summary = []
            try:
                res = await tg_client(functions.payments.GetSavedStarGiftsRequest(
                    peer=entity, offset="", limit=100
                ))
                gifts = getattr(res, 'gifts', [])
                if gifts:
                    for g in gifts:
                        from_id = getattr(g, 'from_id', None)
                        sender_str = f"ID: {from_id.user_id}" if hasattr(from_id, 'user_id') else "Аноним"
                        date_str = datetime.fromtimestamp(g.date).strftime("%d.%m.%Y") if hasattr(g, 'date') else ""
                        gifts_summary.append(f"🎁 Подарок от `{sender_str}` ({date_str})")
            except Exception:
                pass

            if gifts_summary:
                user_info_text += f"\n🎁 **Найденные подарки ({len(gifts_summary)}):**\n" + "\n".join(gifts_summary[:30])
            else:
                user_info_text += "\n🎁 **Публичных подарков не найдено.**"

            await status_msg.edit_text(user_info_text, parse_mode="Markdown")
            return

        # 2. ОБРАБОТКА КАНАЛА ИЛИ ЧАТА (СБОР КОММЕНТАРИЕВ)
        full = await tg_client(GetFullChannelRequest(channel=entity))
        linked_chat_id = getattr(full.full_chat, 'linked_chat_id', None)

        discussion_chat = None
        if linked_chat_id:
            discussion_chat = next((c for c in full.chats if c.id == linked_chat_id), None)
        elif getattr(entity, 'megagroup', False) or getattr(entity, 'gigagroup', False):
            discussion_chat = entity

        if not discussion_chat:
            await status_msg.edit_text("❌ У этого канала нет привязанных комментариев.")
            return

        try:
            await tg_client(JoinChannelRequest(channel=discussion_chat))
        except Exception:
            pass

        await status_msg.edit_text("⏳ Сбор комментаторов (последние 2000 сообщений)...")
        usernames, user_ids = set(), set()

        async for comment in tg_client.iter_messages(discussion_chat, limit=2000):
            if not comment or (linked_chat_id and not comment.reply_to):
                continue
            sender = comment.sender
            if isinstance(sender, User) and not sender.bot:
                if sender.username:
                    usernames.add("@" + sender.username)
                else:
                    user_ids.add(str(sender.id))

        if not usernames and not user_ids:
            await status_msg.edit_text("❌ Комментаторы не найдены.")
            return

        content = "\n".join(sorted(usernames)) + ("\n\n" if usernames and user_ids else "") + "\n".join(sorted(user_ids))
        document = BufferedInputFile(content.encode("utf-8"), filename=f"comments_{message.from_user.id}.txt")

        await message.answer_document(
            document,
            caption=f"✅ **Готово!**\nСобрано уникальных пользователей: **{len(usernames) + len(user_ids)}**",
            parse_mode="Markdown"
        )
        await status_msg.delete()

    except Exception as e:
        await status_msg.edit_text(f"❌ Ошибка при обработке:\n`{e}`", parse_mode="Markdown")


# =========================================================
# ЗАПУСК
# =========================================================

async def main():
    init_db()
    await bot.delete_webhook(drop_pending_updates=True)

    bot_info = await bot.get_me()
    global BOT_USERNAME
    BOT_USERNAME = bot_info.username

    if system_tg:
        try:
            await system_tg.connect()
            if not await system_tg.is_user_authorized():
                print("⚠️ TG_SESSION в .env не авторизована! Поиск будет автоматически использовать добавленные аккаунты из базы.")
            else:
                print("✅ Системный клиент TG_SESSION успешно подключен.")
        except Exception as e:
            print(f"⚠️ Ошибка подключения TG_SESSION: {e}")

    asyncio.create_task(auto_clean_temp_files())
    print(f"✅ Бот @{BOT_USERNAME} запущен.")

    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
