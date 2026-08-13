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
from aiogram.exceptions import TelegramBadRequest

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
ADMIN_ID = int(os.getenv("ADMIN_ID", 0))  # ID Главного админа
TG_SESSION = os.getenv("TG_SESSION", "").strip()  # StringSession для системного клиента

MAX_ACCOUNTS_PER_USER = 50  # Лимит на 50 аккаунтов

if not BOT_TOKEN or not API_ID or not API_HASH or not ADMIN_ID:
    raise ValueError("Проверьте наличие BOT_TOKEN, API_ID, API_HASH и ADMIN_ID в .env файле!")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

DB_PATH = "accounts.db"
TEMP_PHOTOS_DIR = "temp_photos"
BOT_USERNAME = ""  # Заполняется автоматически при старте

os.makedirs(TEMP_PHOTOS_DIR, exist_ok=True)

# Реестр активных фоновых рассылок (mailing_id -> is_running)
active_mailing_tasks: Dict[int, bool] = {}

# Глобальный системный клиент для сбора комментариев
if TG_SESSION:
    system_tg = TelegramClient(
        StringSession(TG_SESSION), API_ID, API_HASH,
        connection_retries=5, retry_delay=2
    )
else:
    system_tg = TelegramClient(
        "system_global_session", API_ID, API_HASH,
        connection_retries=5, retry_delay=2
    )


# =========================================================
# БАЗА ДАННЫХ И МИГРАЦИИ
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
                status TEXT NOT NULL, -- 'running', 'completed', 'stopped', 'error'
                total_targets INTEGER NOT NULL,
                success_count INTEGER DEFAULT 0,
                failed_count INTEGER DEFAULT 0,
                text_preview TEXT,
                started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                ended_at TIMESTAMP
            )
        """)

        cursor.execute("PRAGMA table_info(user_accounts)")
        columns = [col[1] for col in cursor.fetchall()]
        if "last_mailed_at" not in columns:
            cursor.execute("ALTER TABLE user_accounts ADD COLUMN last_mailed_at TIMESTAMP")
        if "first_name" not in columns:
            cursor.execute("ALTER TABLE user_accounts ADD COLUMN first_name TEXT")
        if "last_name" not in columns:
            cursor.execute("ALTER TABLE user_accounts ADD COLUMN last_name TEXT")
        if "username" not in columns:
            cursor.execute("ALTER TABLE user_accounts ADD COLUMN username TEXT")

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
    if name_str:
        return f"{prefix}{phone} {name_str}"
    else:
        return f"{prefix}{phone}"


# --- РАБОТА С ИСТОРИЕЙ РАССЫЛОК В БД ---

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


# --- ФОНОВАЯ ОЧИСТКА ВРЕМЕННЫХ ФАЙЛОВ СТАРШЕ 1 ЧАСА ---

async def auto_clean_temp_files():
    while True:
        try:
            await asyncio.sleep(600)  # Проверка каждые 10 минут
            now = datetime.now().timestamp()
            if os.path.exists(TEMP_PHOTOS_DIR):
                for filename in os.listdir(TEMP_PHOTOS_DIR):
                    filepath = os.path.join(TEMP_PHOTOS_DIR, filename)
                    if os.path.isfile(filepath):
                        file_age = now - os.path.getmtime(filepath)
                        if file_age > 3600:
                            try:
                                os.remove(filepath)
                                print(f"🧹 Авто-очистка: удален старый файл {filename}")
                            except Exception as e:
                                print(f"Ошибка автоочистки файла {filename}: {e}")
        except Exception as e:
            print(f"Ошибка работы модуля автоочистки: {e}")


async def compress_video_if_needed(input_path: str) -> str:
    if not shutil.which("ffmpeg"):
        return input_path

    output_path = input_path.replace(".mp4", "_compressed.mp4")
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-i", input_path,
            "-vcodec", "libx264", "-crf", "32", "-preset", "ultrafast",
            output_path, "-y",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL
        )
        await proc.wait()

        if os.path.exists(output_path) and os.path.getsize(output_path) > 0:
            try:
                os.remove(input_path)
            except Exception:
                pass
            return output_path
    except Exception as e:
        print(f"Ошибка сжатия видео: {e}")

    return input_path


# --- Авторизация пользователей ---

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


# --- Аккаунты ---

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
# ПРОВЕРКА СТАТУСА И ПОШАГОВАЯ АПЕЛЛЯЦИЯ В SPAMBOT
# =========================================================

async def check_account_full_status(session_str: str, acc_id: Optional[int] = None) -> tuple[str, str]:
    client = TelegramClient(
        StringSession(session_str), API_ID, API_HASH,
        connection_retries=2, retry_delay=1
    )
    try:
        await client.connect()
        if not await client.is_user_authorized():
            return "🔴", "Сессия недействительна / Завершена"

        me = await client.get_me()
        if not me or getattr(me, 'restricted', False):
            return "🔴", "Аккаунт заблокирован или удален"

        if acc_id and me:
            update_account_profile_info(acc_id, me.first_name, me.last_name, me.username)

        try:
            async with client.conversation('@SpamBot', timeout=4) as conv:
                await conv.send_message('/start')
                resp = await conv.get_response()
                text = resp.text.lower()

                if any(phrase in text for phrase in ["свободен", "good news", "никаких ограничений", "no limits"]):
                    return "🟢", "Активен (нет спамблока)"
                else:
                    return "🟡", "Есть спам-блок (ограничения)"
        except Exception:
            return "🟢", "Активен (SpamBot недоступен)"

    except Exception:
        return "🔴", "Ошибка подключения / Аккаунт удален"
    finally:
        await client.disconnect()


async def get_account_status_emoji(session_str: str, acc_id: Optional[int] = None) -> str:
    emoji, _ = await check_account_full_status(session_str, acc_id=acc_id)
    return emoji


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


async def submit_spambot_appeal(session_str: str, custom_text: Optional[str] = None) -> tuple[bool, str]:
    default_appeal = (
        custom_text or
        "Здравствуйте! Мой аккаунт был ограничен по ошибке. "
        "Я не рассылал спам и не нарушал правил Telegram. "
        "Пожалуйста, проверьте и снимите ограничения. Спасибо!"
    )

    client = TelegramClient(
        StringSession(session_str), API_ID, API_HASH,
        connection_retries=2, retry_delay=1
    )
    try:
        await client.connect()
        if not await client.is_user_authorized():
            return False, "❌ Сессия недействительна или аккаунт удален."

        async with client.conversation('@SpamBot', timeout=10) as conv:
            await conv.send_message('/start')
            resp1 = await conv.get_response()
            text1 = resp1.text.lower() if resp1 and resp1.text else ""

            if any(phrase in text1 for phrase in ["свободен", "good news", "никаких ограничений", "no limits"]):
                return True, "🟢 На аккаунте нет спамблока!"

            resp2 = await smart_click_or_send_step(
                conv, resp1,
                keywords=["mistake", "ошибка", "wrong"],
                default_text="This is a mistake"
            )

            resp3 = await smart_click_or_send_step(
                conv, resp2,
                keywords=["yes", "да", "нет", "no", "never"],
                default_text="Yes"
            )

            resp4 = await smart_click_or_send_step(
                conv, resp3,
                keywords=["confirm", "подтвержд", "yes", "да", "продолжить"],
                default_text="Yes"
            )

            if resp4 and resp4.buttons:
                resp5 = await smart_click_or_send_step(
                    conv, resp4,
                    keywords=["confirm", "yes", "да", "продолжить"],
                    default_text="Yes"
                )
                last_resp = resp5
            else:
                last_resp = resp4

            await conv.send_message(default_appeal)
            resp_final = await conv.get_response()

            final_text = resp_final.text[:250] if resp_final and resp_final.text else "Заявка принята."
            return True, f"✅ **Заявка успешно отправлена!**\n\n_Ответ бота:_\n{final_text}"

    except Exception as e:
        return False, f"❌ Ошибка отправки заявки: {e}"
    finally:
        await client.disconnect()


# =========================================================
# КЛАВИАТУРЫ И БАРЬЕР ДОСТУПА
# =========================================================

def main_keyboard(user_id: int = 0):
    kb = [
        [types.KeyboardButton(text="🔎 Собрать комментарии")],
        [
            types.KeyboardButton(text="➕ Добавить аккаунт"),
            types.KeyboardButton(text="📱 Мои аккаунты")
        ],
        [
            types.KeyboardButton(text="🔍 Чекер аккаунтов"),
            types.KeyboardButton(text="📢 Рассылка")
        ],
        [
            types.KeyboardButton(text="📋 Список рассылок")
        ]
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
        await message.answer("❌ **Вам отказано в доступе к использованию бота.**", parse_mode="Markdown")
        return False

    if status in ("pending", "not_requested"):
        await message.answer(
            "⏳ **Ваш доступ находится на подтверждении администратора.**\n"
            "Пожалуйста, ожидайте решения.",
            parse_mode="Markdown"
        )
        return False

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
            "👋 **Добро пожаловать в панель управления!**\n\n"
            "• **🔎 Собрать комментарии** — сбор пользователей из публичных/приватных каналов.\n"
            "• **➕ Добавить аккаунт** — добавление (до 50 аккаунтов).\n"
            "• **📱 Мои аккаунты** — информация, ФИО и статус.\n"
            "• **🔍 Чекер аккаунтов** — проверка валида и авто-снятие спамблока.\n"
            "• **📢 Рассылка** — асинхронная облачная рассылка (фото/видео).\n"
            "• **📋 Список рассылок** — мониторинг всех текущих и прошлых рассылок.",
            reply_markup=main_keyboard(user_id),
            parse_mode="Markdown"
        )
        return

    if status == "denied":
        await message.answer("❌ **Вам отказано в доступе к боту.**")
        return

    set_user_access_status(user_id, "pending")

    user_info = f"👤 Пользователь: {message.from_user.full_name}\n" \
                f"🏷 Username: @{message.from_user.username or 'нет'}\n" \
                f"🆔 ID: `{user_id}`"

    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Разрешить", callback_data=f"adm_app:{user_id}"),
        InlineKeyboardButton(text="❌ Запретить", callback_data=f"adm_den:{user_id}")
    ]])

    await bot.send_message(
        ADMIN_ID,
        f"🔔 **Новая заявка на доступ к боту!**\n\n{user_info}",
        reply_markup=kb,
        parse_mode="Markdown"
    )

    await message.answer(
        "⏳ **Ваша заявка отправлена администратору!**\n"
        "Ожидайте подтверждения доступа...",
        parse_mode="Markdown"
    )


@dp.callback_query(F.data.startswith("adm_app:"))
async def approve_user_callback(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return

    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "approved")

    await callback.message.edit_text(
        f"✅ Доступ разрешен для пользователя `{target_user_id}`",
        parse_mode="Markdown"
    )

    try:
        await bot.send_message(
            target_user_id,
            "🎉 **Администратор одобрил ваш доступ!**\n"
            "Нажмите /start или воспользуйтесь меню ниже:",
            reply_markup=main_keyboard(target_user_id),
            parse_mode="Markdown"
        )
    except Exception:
        pass


@dp.callback_query(F.data.startswith("adm_den:"))
async def deny_user_callback(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return

    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "denied")

    await callback.message.edit_text(
        f"❌ Доступ запрещен для пользователя `{target_user_id}`",
        parse_mode="Markdown"
    )

    try:
        await bot.send_message(
            target_user_id,
            "❌ **К сожалению, администратор отклонил вашу заявку на доступ.**",
            parse_mode="Markdown"
        )
    except Exception:
        pass


# =========================================================
# УПРАВЛЕНИЕ ПОЛЬЗОВАТЕЛЯМИ ДЛЯ ГЛАВНОГО АДМИНА
# =========================================================

@dp.message(F.text == "👑 Админ-панель")
async def admin_panel_cmd(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        return

    users = get_all_managed_users()
    if not users:
        await message.answer("👥 Список пользователей пуст.", reply_markup=main_keyboard(ADMIN_ID))
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for uid, status in users:
        emoji = "✅" if status == "approved" else ("❌" if status == "denied" else "⏳")
        kb.inline_keyboard.append([
            InlineKeyboardButton(text=f"{emoji} Пользователь {uid}", callback_data=f"adm_user:{uid}")
        ])

    approved_count = sum(1 for _, st in users if st == "approved")

    await message.answer(
        f"👑 **Панель Главного Администратора**\n\n"
        f"📊 **Пользователей с доступом:** {approved_count}/{len(users)}\n\n"
        "Выберите пользователя для управления доступом:",
        reply_markup=kb,
        parse_mode="Markdown"
    )


@dp.callback_query(F.data.startswith("adm_user:"))
async def process_adm_user_manage(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return

    target_user_id = int(callback.data.split(":")[1])
    status = get_user_access_status(target_user_id)

    status_text = "✅ **Разрешен**" if status == "approved" else ("❌ **Запрещен**" if status == "denied" else "⏳ **На рассмотрении**")

    kb = InlineKeyboardMarkup(inline_keyboard=[])

    if status == "approved":
        kb.inline_keyboard.append([
            InlineKeyboardButton(text="❌ Забрать доступ (Заблокировать)", callback_data=f"adm_revoke:{target_user_id}")
        ])
    else:
        kb.inline_keyboard.append([
            InlineKeyboardButton(text="✅ Выдать доступ обратно", callback_data=f"adm_grant:{target_user_id}")
        ])

    kb.inline_keyboard.append([
        InlineKeyboardButton(text="🔙 Назад к списку", callback_data="adm_back_list")
    ])

    await callback.message.edit_text(
        f"👤 **Управление доступом пользователя**\n\n"
        f"🆔 ID: `{target_user_id}`\n"
        f"📊 Текущий статус доступа: {status_text}",
        reply_markup=kb,
        parse_mode="Markdown"
    )


@dp.callback_query(F.data.startswith("adm_revoke:"))
async def process_adm_revoke(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return

    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "denied")

    await callback.answer("❌ Доступ забран!", show_alert=True)

    try:
        await bot.send_message(
            target_user_id,
            "❌ **Администратор отозвал ваш доступ к использованию бота.**",
            parse_mode="Markdown"
        )
    except Exception:
        pass

    await process_adm_user_manage(callback)


@dp.callback_query(F.data.startswith("adm_grant:"))
async def process_adm_grant(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return

    target_user_id = int(callback.data.split(":")[1])
    set_user_access_status(target_user_id, "approved")

    await callback.answer("✅ Доступ выдан!", show_alert=True)

    try:
        await bot.send_message(
            target_user_id,
            "🎉 **Администратор восстановил ваш доступ к боту!**",
            reply_markup=main_keyboard(target_user_id),
            parse_mode="Markdown"
        )
    except Exception:
        pass

    await process_adm_user_manage(callback)


@dp.callback_query(F.data == "adm_back_list")
async def process_adm_back_list(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return

    users = get_all_managed_users()
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for uid, status in users:
        emoji = "✅" if status == "approved" else ("❌" if status == "denied" else "⏳")
        kb.inline_keyboard.append([
            InlineKeyboardButton(text=f"{emoji} Пользователь {uid}", callback_data=f"adm_user:{uid}")
        ])

    approved_count = sum(1 for _, st in users if st == "approved")

    await callback.message.edit_text(
        f"👑 **Панель Главного Администратора**\n\n"
        f"📊 **Пользователей с доступом:** {approved_count}/{len(users)}\n\n"
        "Выберите пользователя для управления доступом:",
        reply_markup=kb,
        parse_mode="Markdown"
    )


# =========================================================
# ИСТОРИЯ И МОНИТОРИНГ РАССЫЛОК
# =========================================================

@dp.message(F.text == "📋 Список рассылок")
async def show_mailings_list_cmd(message: types.Message):
    if not await check_access(message):
        return

    mailings = get_user_mailings(message.from_user.id)
    if not mailings:
        await message.answer("📋 У вас пока нет созданных рассылок.", reply_markup=main_keyboard(message.from_user.id))
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    running_cnt = 0

    for m_id, phone, status, total, success, failed, text_prev, start_time, _ in mailings:
        if status == 'running':
            st_icon = "🔄"
            running_cnt += 1
        elif status == 'completed':
            st_icon = "✅"
        elif status == 'stopped':
            st_icon = "🛑"
        else:
            st_icon = "❌"

        btn_text = f"{st_icon} #{m_id} | {phone} | {success}/{total}"
        kb.inline_keyboard.append([
            InlineKeyboardButton(text=btn_text, callback_data=f"mail_info:{m_id}")
        ])

    await message.answer(
        f"📋 **Ваши рассылки (Всего: {len(mailings)}):**\n"
        f"🔄 В процессе: **{running_cnt}**\n\n"
        "Нажмите на рассылку для подробностей или остановки:",
        reply_markup=kb,
        parse_mode="Markdown"
    )


@dp.callback_query(F.data.startswith("mail_info:"))
async def show_mailing_detail_callback(callback: types.CallbackQuery):
    m_id = int(callback.data.split(":")[1])
    m_data = get_mailing_by_id(m_id, callback.from_user.id)

    if not m_data:
        await callback.answer("❌ Рассылка не найдена!", show_alert=True)
        return

    m_id, phone, status, total, success, failed, text_prev, start_time, ended_time = m_data

    if status == 'running':
        st_text = "🔄 **Выполняется в фоновом режиме**"
    elif status == 'completed':
        st_text = "✅ **Завершена**"
    elif status == 'stopped':
        st_text = "🛑 **Остановлена пользователем**"
    else:
        st_text = "❌ **Завершилась с ошибкой**"

    st_time_fmt = format_datetime(start_time)
    end_time_fmt = format_datetime(ended_time) if ended_time else "В процессе..."

    info_text = (
        f"📋 **Детали рассылки #{m_id}**\n\n"
        f"📱 Аккаунт: `{phone}`\n"
        f"📊 Статус: {st_text}\n"
        f"👥 Прогресс: **{success + failed} / {total}**\n"
        f"✅ Успешно: **{success}**\n"
        f"❌ Ошибки: **{failed}**\n"
        f"🕒 Запущена: `{st_time_fmt}`\n"
        f"🏁 Завершена: `{end_time_fmt}`\n\n"
        f"✍️ Текст: _{text_prev[:80]}..._"
    )

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    if status == 'running':
        kb.inline_keyboard.append([
            InlineKeyboardButton(text="🛑 Остановить эту рассылку", callback_data=f"stop_mail:{m_id}")
        ])
        kb.inline_keyboard.append([
            InlineKeyboardButton(text="🔄 Обновить прогресс", callback_data=f"mail_info:{m_id}")
        ])

    kb.inline_keyboard.append([
        InlineKeyboardButton(text="🔙 К списку рассылок", callback_data="mail_list_back")
    ])

    await callback.message.edit_text(info_text, reply_markup=kb, parse_mode="Markdown")


@dp.callback_query(F.data.startswith("stop_mail:"))
async def stop_specific_mailing_callback(callback: types.CallbackQuery):
    m_id = int(callback.data.split(":")[1])
    if m_id in active_mailing_tasks:
        active_mailing_tasks[m_id] = False
        await callback.answer("🛑 Запрос на остановку рассылки отправлен!", show_alert=True)
    else:
        await callback.answer("Рассылка уже не выполняется.", show_alert=True)

    await show_mailing_detail_callback(callback)


@dp.callback_query(F.data == "mail_list_back")
async def mail_list_back_callback(callback: types.CallbackQuery):
    mailings = get_user_mailings(callback.from_user.id)
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    running_cnt = 0

    for m_id, phone, status, total, success, failed, text_prev, start_time, _ in mailings:
        if status == 'running':
            st_icon = "🔄"
            running_cnt += 1
        elif status == 'completed':
            st_icon = "✅"
        elif status == 'stopped':
            st_icon = "🛑"
        else:
            st_icon = "❌"

        btn_text = f"{st_icon} #{m_id} | {phone} | {success}/{total}"
        kb.inline_keyboard.append([
            InlineKeyboardButton(text=btn_text, callback_data=f"mail_info:{m_id}")
        ])

    await callback.message.edit_text(
        f"📋 **Ваши рассылки (Всего: {len(mailings)}):**\n"
        f"🔄 В процессе: **{running_cnt}**\n\n"
        "Нажмите на рассылку для подробностей или остановки:",
        reply_markup=kb,
        parse_mode="Markdown"
    )


# =========================================================
# ЧЕКЕР ВАЛИДНОСТИ И АПЕЛЛЯЦИЯ В SPAMBOT
# =========================================================

@dp.message(F.text == "🔍 Чекер аккаунтов")
async def run_account_checker(message: types.Message):
    if not await check_access(message):
        return

    accounts = get_user_accounts(message.from_user.id)
    if not accounts:
        await message.answer("❌ У вас нет привязанных аккаунтов для проверки.", reply_markup=main_keyboard(message.from_user.id))
        return

    status_msg = await message.answer(f"⏳ Выполняется массовая проверка {len(accounts)} аккаунтов...")

    semaphore = asyncio.Semaphore(5)

    async def check_task(acc):
        acc_id, phone, session_str, last_mailed, first_name, last_name, username = acc
        async with semaphore:
            emoji, desc = await check_account_full_status(session_str, acc_id=acc_id)
            return acc_id, phone, emoji, desc, last_mailed, first_name, last_name, username

    results = await asyncio.gather(*[check_task(acc) for acc in accounts])

    report_lines = []
    cnt_green, cnt_yellow, cnt_red = 0, 0, 0
    has_red = False
    has_yellow = False

    for acc_id, phone, emoji, desc, last_mailed, first_name, last_name, username in results:
        f_date = format_datetime(last_mailed)
        disp_name = format_account_display_name(phone, first_name, last_name, username, emoji=emoji)
        report_lines.append(f"`{disp_name}` — {desc} | 📅 `{f_date}`")
        if emoji == "🟢":
            cnt_green += 1
        elif emoji == "🟡":
            cnt_yellow += 1
            has_yellow = True
        elif emoji == "🔴":
            cnt_red += 1
            has_red = True

    report_text = (
        f"📊 **Результаты проверки аккаунтов:**\n\n"
        + "\n".join(report_lines) + "\n\n"
        f"📈 **Итоговая статистика:**\n"
        f"🟢 Нет спамблока: **{cnt_green}**\n"
        f"🟡 Есть спам-блок: **{cnt_yellow}**\n"
        f"🔴 Невалидные/Удалены: **{cnt_red}**"
    )

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    if has_yellow:
        kb.inline_keyboard.append([
            InlineKeyboardButton(text="📩 Подать апелляции для всех 🟡 аккаунтов", callback_data="appeal_all_yellow")
        ])
    if has_red:
        kb.inline_keyboard.append([
            InlineKeyboardButton(text="🗑 Удалить все 🔴 невалидные аккаунты", callback_data="clean_dead_accs")
        ])

    await status_msg.edit_text(
        report_text,
        reply_markup=kb if (has_red or has_yellow) else None,
        parse_mode="Markdown"
    )


@dp.callback_query(F.data == "appeal_all_yellow")
async def appeal_all_yellow_callback(callback: types.CallbackQuery):
    accounts = get_user_accounts(callback.from_user.id)
    if not accounts:
        await callback.answer("Аккаунты не найдены.", show_alert=True)
        return

    await callback.message.edit_text("⏳ Подача апелляций в @SpamBot для аккаунтов со спамблоком...")

    semaphore = asyncio.Semaphore(3)

    async def appeal_task(acc):
        acc_id, phone, session_str, _, first_name, last_name, username = acc
        async with semaphore:
            emoji, _ = await check_account_full_status(session_str, acc_id=acc_id)
            if emoji == "🟡":
                ok, text = await submit_spambot_appeal(session_str)
                disp_name = format_account_display_name(phone, first_name, last_name, username, emoji=emoji)
                return disp_name, ok, text
            return phone, None, None

    results = await asyncio.gather(*[appeal_task(acc) for acc in accounts])

    report_lines = []
    processed_count = 0

    for disp_name, ok, text in results:
        if ok is not None:
            processed_count += 1
            res_emoji = "✅" if ok else "❌"
            report_lines.append(f"`{disp_name}`: {res_emoji}")

    if processed_count == 0:
        await callback.message.edit_text("ℹ️ Аккаунты со спамблоком 🟡 не найдены.")
        return

    await callback.message.edit_text(
        f"📩 **Результаты отправки апелляций в SpamBot:**\n\n"
        + "\n".join(report_lines) + "\n\n"
        "ℹ️ _Заявки успешно переданы модераторам Telegram. Рассмотрение занимает от нескольких минут до 24 часов._",
        parse_mode="Markdown"
    )


@dp.callback_query(F.data == "clean_dead_accs")
async def clean_dead_accounts_callback(callback: types.CallbackQuery):
    accounts = get_user_accounts(callback.from_user.id)
    if not accounts:
        await callback.answer("У вас нет аккаунтов.", show_alert=True)
        return

    await callback.message.edit_text("⏳ Повторная проверка и очистка невалидных аккаунтов...")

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
    deleted_count = sum(1 for r in results if r)

    await callback.message.edit_text(
        f"🗑 **Очистка завершена!**\nАвтоматически удалено невалидных аккаунтов: **{deleted_count}**",
        parse_mode="Markdown"
    )


# =========================================================
# ДОБАВЛЕНИЕ АККАУНТА С АВТО-СТАРТОМ БОТА
# =========================================================

@dp.message(F.text == "➕ Добавить аккаунт")
async def add_account_start(message: types.Message, state: FSMContext):
    if not await check_access(message):
        return

    count = count_user_accounts(message.from_user.id)
    if count >= MAX_ACCOUNTS_PER_USER:
        await message.answer(
            f"❌ **Вы достигли лимита в {MAX_ACCOUNTS_PER_USER} аккаунтов!**\n"
            "Удалите неиспользуемые аккаунты во вкладке «📱 Мои аккаунты», чтобы добавить новые.",
            parse_mode="Markdown"
        )
        return

    await state.clear()
    await state.set_state(AddAccountSG.waiting_for_phone)
    await message.answer(
        f"📱 **Введите номер телефона** (Аккаунтов: {count}/{MAX_ACCOUNTS_PER_USER}):\n"
        "Пример: `+380991234567` или `+79991234567`",
        parse_mode="Markdown"
    )


@dp.message(AddAccountSG.waiting_for_phone, F.text)
async def process_phone(message: types.Message, state: FSMContext):
    phone = message.text.strip().replace(" ", "")
    status_msg = await message.answer("⏳ Отправка запроса в Telegram...")

    client = TelegramClient(StringSession(), API_ID, API_HASH)
    await client.connect()

    try:
        res = await client.send_code_request(phone)
        session_str = client.session.save()

        await state.update_data(
            phone=phone,
            phone_code_hash=res.phone_code_hash,
            temp_session=session_str
        )

        await state.set_state(AddAccountSG.waiting_for_code)
        await status_msg.edit_text(
            f"📩 Код подтверждения отправлен на номер `{phone}`!\n\n"
            "**Введите полученный код из Telegram:**",
            parse_mode="Markdown"
        )
    except PhoneNumberBannedError:
        await status_msg.edit_text("❌ Этот номер телефона заблокирован в Telegram!")
        await state.clear()
    except Exception as e:
        await status_msg.edit_text(f"❌ Ошибка отправки кода:\n`{e}`", parse_mode="Markdown")
        await state.clear()
    finally:
        await client.disconnect()


@dp.message(AddAccountSG.waiting_for_code, F.text)
async def process_code(message: types.Message, state: FSMContext):
    code = message.text.strip()
    data = await state.get_data()

    phone, phone_code_hash, temp_session = data["phone"], data["phone_code_hash"], data["temp_session"]
    status_msg = await message.answer("⏳ Проверка кода...")

    client = TelegramClient(StringSession(temp_session), API_ID, API_HASH)
    await client.connect()

    try:
        await client.sign_in(phone=phone, code=code, phone_code_hash=phone_code_hash)
        final_session = client.session.save()

        me = await client.get_me()

        if BOT_USERNAME:
            try:
                bot_entity = await client.get_entity(BOT_USERNAME)
                await client.send_message(bot_entity, "/start")
            except Exception as e:
                print(f"Ошибка автоподписки аккаунта на бота: {e}")

        add_account_to_db(
            message.from_user.id, phone, final_session,
            first_name=getattr(me, 'first_name', '') or "",
            last_name=getattr(me, 'last_name', '') or "",
            username=getattr(me, 'username', '') or ""
        )
        await state.clear()

        await status_msg.edit_text(f"🎉 **Аккаунт {phone} успешно добавлен!**", parse_mode="Markdown")

    except SessionPasswordNeededError:
        await state.set_state(AddAccountSG.waiting_for_2fa)
        await status_msg.edit_text("🔐 **Введите пароль 2FA (двухфакторная аутентификация):**", parse_mode="Markdown")
    except PhoneCodeInvalidError:
        await status_msg.edit_text("❌ Неверный код! Попробуйте еще раз:")
    except Exception as e:
        await status_msg.edit_text(f"❌ Ошибка входа:\n`{e}`", parse_mode="Markdown")
        await state.clear()
    finally:
        await client.disconnect()


@dp.message(AddAccountSG.waiting_for_2fa, F.text)
async def process_2fa(message: types.Message, state: FSMContext):
    password = message.text.strip()
    data = await state.get_data()

    phone, temp_session = data["phone"], data["temp_session"]
    status_msg = await message.answer("⏳ Проверка пароля 2FA...")

    client = TelegramClient(StringSession(temp_session), API_ID, API_HASH)
    await client.connect()

    try:
        await client.sign_in(password=password)
        final_session = client.session.save()

        me = await client.get_me()

        if BOT_USERNAME:
            try:
                bot_entity = await client.get_entity(BOT_USERNAME)
                await client.send_message(bot_entity, "/start")
            except Exception as e:
                print(f"Ошибка автоподписки аккаунта на бота: {e}")

        add_account_to_db(
            message.from_user.id, phone, final_session,
            first_name=getattr(me, 'first_name', '') or "",
            last_name=getattr(me, 'last_name', '') or "",
            username=getattr(me, 'username', '') or ""
        )
        await state.clear()

        await status_msg.edit_text(f"🎉 **Аккаунт {phone} успешно добавлен!**", parse_mode="Markdown")
    except PasswordHashInvalidError:
        await status_msg.edit_text("❌ Неверный пароль 2FA! Попробуйте еще раз:")
    except Exception as e:
        await status_msg.edit_text(f"❌ Ошибка:\n`{e}`", parse_mode="Markdown")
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
        await message.answer("❌ У вас нет привязанных аккаунтов.", reply_markup=main_keyboard(message.from_user.id))
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for acc_id, phone, _, _, first_name, last_name, username in accounts:
        disp_name = format_account_display_name(phone, first_name, last_name, username)
        kb.inline_keyboard.append([
            InlineKeyboardButton(text=f"{disp_name}", callback_data=f"acc_info:{acc_id}")
        ])

    await message.answer(
        f"📱 **Ваши аккаунты ({len(accounts)}/{MAX_ACCOUNTS_PER_USER}):**\n"
        "Выберите аккаунт для подробностей:",
        reply_markup=kb,
        parse_mode="Markdown"
    )


@dp.callback_query(F.data.startswith("acc_info:"))
async def process_account_info(callback: types.CallbackQuery):
    acc_id = int(callback.data.split(":")[1])
    acc_data = get_account_by_id(acc_id, callback.from_user.id)

    if not acc_data:
        await callback.answer("❌ Аккаунт не найден!", show_alert=True)
        return

    _, phone, session_str, last_mailed, _, _, _ = acc_data
    await callback.message.edit_text("⏳ Получение информации...")

    client = TelegramClient(StringSession(session_str), API_ID, API_HASH)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            await callback.message.edit_text(
                f"❌ Сессия `{phone}` неактивна (Удален или слетел).",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    InlineKeyboardButton(text="🗑 Удалить", callback_data=f"acc_del:{acc_id}")
                ]]),
                parse_mode="Markdown"
            )
            return

        me = await client.get_me()
        if me:
            update_account_profile_info(acc_id, me.first_name, me.last_name, me.username)

        spam_status = "Не найден"
        try:
            async with client.conversation('@SpamBot', timeout=5) as conv:
                await conv.send_message('/start')
                resp = await conv.get_response()
                spam_status = resp.text
        except Exception:
            spam_status = "Не удалось проверить SpamBot"

        formatted_mailed = format_datetime(last_mailed)

        info_text = (
            f"📱 **Аккаунт:** `{phone}`\n\n"
            f"👤 **Имя:** {me.first_name or 'Отсутствует'}\n"
            f"👥 **Фамилия:** {me.last_name or 'Отсутствует'}\n"
            f"🏷 **Username:** @{me.username if me.username else 'Нет'}\n"
            f"🆔 **ID:** `{me.id}`\n"
            f"📅 **Последняя рассылка:** `{formatted_mailed}`\n\n"
            f"🛡 **Спам-бокс статус:**\n_{spam_status[:250]}_"
        )

        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📩 Снять спамблок (Подать апелляцию)", callback_data=f"acc_appeal:{acc_id}")],
            [InlineKeyboardButton(text="🗑 Удалить аккаунт", callback_data=f"acc_del:{acc_id}")],
            [InlineKeyboardButton(text="🔙 К списку аккаунтов", callback_data="acc_list")]
        ])
        await callback.message.edit_text(info_text, reply_markup=kb, parse_mode="Markdown")

    except Exception as e:
        await callback.message.edit_text(f"❌ Ошибка подключения: {e}")
    finally:
        await client.disconnect()


@dp.callback_query(F.data.startswith("acc_appeal:"))
async def process_account_appeal(callback: types.CallbackQuery):
    acc_id = int(callback.data.split(":")[1])
    acc_data = get_account_by_id(acc_id, callback.from_user.id)

    if not acc_data:
        await callback.answer("❌ Аккаунт не найден!", show_alert=True)
        return

    _, phone, session_str, _, first_name, last_name, username = acc_data
    disp_name = format_account_display_name(phone, first_name, last_name, username)

    await callback.message.edit_text(f"⏳ Отправка апелляции в @SpamBot для `{disp_name}`...")

    ok, result_text = await submit_spambot_appeal(session_str)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Назад к аккаунту", callback_data=f"acc_info:{acc_id}")]
    ])

    await callback.message.edit_text(
        f"📱 **Аккаунт:** `{disp_name}`\n\n{result_text}",
        reply_markup=kb,
        parse_mode="Markdown"
    )


@dp.callback_query(F.data == "acc_list")
async def back_to_account_list(callback: types.CallbackQuery):
    accounts = get_user_accounts(callback.from_user.id)
    kb = InlineKeyboardMarkup(inline_keyboard=[])
    for acc_id, phone, _, _, first_name, last_name, username in accounts:
        disp_name = format_account_display_name(phone, first_name, last_name, username)
        kb.inline_keyboard.append([
            InlineKeyboardButton(text=f"{disp_name}", callback_data=f"acc_info:{acc_id}")
        ])
    await callback.message.edit_text("📱 **Ваши подключенные аккаунты:**", reply_markup=kb, parse_mode="Markdown")


@dp.callback_query(F.data.startswith("acc_del:"))
async def process_account_delete(callback: types.CallbackQuery):
    acc_id = int(callback.data.split(":")[1])
    delete_account_from_db(acc_id, callback.from_user.id)
    await callback.answer("🗑 Аккаунт удален!", show_alert=True)
    await back_to_account_list(callback)


# =========================================================
# РАССЫЛКА (АСИНХРОННАЯ ФОНОВАЯ ОБЛАЧНАЯ ОТПРАВКА)
# =========================================================

@dp.message(F.text == "📢 Рассылка")
async def start_mailing_flow(message: types.Message, state: FSMContext):
    if not await check_access(message):
        return

    await state.clear()
    accounts = get_user_accounts(message.from_user.id)

    if not accounts:
        await message.answer("❌ У вас нет подключенных аккаунтов для рассылки!")
        return

    status_msg = await message.answer(f"⏳ Сканирование {len(accounts)} аккаунтов...")

    semaphore = asyncio.Semaphore(5)

    async def check_account_status_task(acc):
        acc_id, phone, session_str, last_mailed, first_name, last_name, username = acc
        async with semaphore:
            emoji, _ = await check_account_full_status(session_str, acc_id=acc_id)
            return acc_id, phone, emoji, last_mailed, first_name, last_name, username

    tasks = [check_account_status_task(acc) for acc in accounts]
    results = await asyncio.gather(*tasks)

    kb = InlineKeyboardMarkup(inline_keyboard=[])

    for acc_id, phone, emoji, last_mailed, first_name, last_name, username in results:
        f_date = format_datetime(last_mailed)
        disp_name = format_account_display_name(phone, first_name, last_name, username, emoji=emoji)
        btn_text = f"{disp_name} (📅 {f_date})"
        kb.inline_keyboard.append([
            InlineKeyboardButton(text=btn_text, callback_data=f"mail_acc:{acc_id}:{emoji}")
        ])

    await state.set_state(MailingSG.selecting_account)
    await status_msg.edit_text(
        "📢 **Выберите аккаунт для рассылки:**\n\n"
        "🟢 — Активен, спам-блока нет\n"
        "🟡 — Есть спам-блок (ограничения)\n"
        "🔴 — Заблокирован/Удален",
        reply_markup=kb,
        parse_mode="Markdown"
    )


@dp.callback_query(MailingSG.selecting_account, F.data.startswith("mail_acc:"))
async def select_account_for_mail(callback: types.CallbackQuery, state: FSMContext):
    parts = callback.data.split(":")
    acc_id = int(parts[1])

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Перейти к тексту", callback_data="mail_media_done")],
        [InlineKeyboardButton(text="⏭ Без медиа (Только текст)", callback_data="mail_media_skip")]
    ])

    prompt_msg = await callback.message.edit_text(
        "🖼🎥 **Загрузка медиафайлов (фото или видео) для рассылки (До 20 шт):**\n\n"
        "📁 Загружено: **0/20** файлов\n\n"
        "Отправляйте фото или видео по одному или альбомом.\n"
        "Затем нажмите **«✅ Перейти к тексту»**.",
        reply_markup=kb,
        parse_mode="Markdown"
    )

    await state.update_data(acc_id=acc_id, media_msg_ids=[], prompt_msg_id=prompt_msg.message_id)
    await state.set_state(MailingSG.waiting_for_media)


@dp.message(MailingSG.waiting_for_media, F.photo | F.video)
async def process_mailing_media(message: types.Message, state: FSMContext):
    data = await state.get_data()
    media_msg_ids: List[int] = data.get("media_msg_ids", [])
    prompt_msg_id: Optional[int] = data.get("prompt_msg_id")

    if len(media_msg_ids) >= 20:
        return

    if message.message_id not in media_msg_ids:
        media_msg_ids.append(message.message_id)
        await state.update_data(media_msg_ids=media_msg_ids)

    if prompt_msg_id:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Перейти к тексту", callback_data="mail_media_done")]
        ])
        text = (
            f"🖼🎥 **Загрузка медиафайлов (фото или видео) для рассылки (До 20 шт):**\n\n"
            f"📁 Загружено: **{len(media_msg_ids)}/20** файлов в облако Telegram\n\n"
            "Отправляйте ещё или нажмите **«✅ Перейти к тексту»**."
        )
        try:
            await bot.edit_message_text(
                text,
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
        await state.update_data(media_msg_ids=[])

    await state.set_state(MailingSG.waiting_for_text)
    await callback.message.edit_text("✍️ **Введите текст сообщения для рассылки:**", parse_mode="Markdown")


@dp.message(MailingSG.waiting_for_text, F.text)
async def process_mailing_text(message: types.Message, state: FSMContext):
    text = message.text.strip()
    await state.update_data(mail_text=text)
    await state.set_state(MailingSG.waiting_for_targets)

    example_targets = (
        "`@htrd88`\n"
        "`@Alisa90_Kitty`\n"
        "`@AnnaQZX`\n"
        "`@Chris_Gorski`\n"
        "`@Darrrriiiaaa`\n"
        "`@Elliza_17m`"
    )

    await message.answer(
        "👥 **Отправьте список юзеров для рассылки столбиком (каждый с новой строки):**\n\n"
        "Пример формата:\n"
        f"{example_targets}\n"
        "...\n\n"
        "ℹ️ _Бот автоматически подсчитает количество получателей и исключит дубликаты._",
        parse_mode="Markdown"
    )


@dp.message(MailingSG.waiting_for_targets, F.text)
async def process_mailing_targets(message: types.Message, state: FSMContext):
    raw_lines = message.text.strip().split("\n")
    targets = []

    for line in raw_lines:
        u = line.strip()
        if not u:
            continue
        if u.startswith("@"):
            targets.append(u)
        else:
            targets.append(f"@{u}")

    targets = list(dict.fromkeys(targets))

    if not targets:
        await message.answer("❌ Список получателей пуст или не содержит юзернеймов. Введите снова:")
        return

    data = await state.get_data()
    media_msg_ids = data.get("media_msg_ids", [])
    mail_text = data.get("mail_text", "")

    await state.update_data(targets=targets)
    await state.set_state(MailingSG.confirm)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚀 Начать рассылку", callback_data="start_mailing_now")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_mailing")]
    ])

    preview_count = 15
    preview_list = "\n".join(targets[:preview_count])
    if len(targets) > preview_count:
        preview_list += f"\n... и ещё {len(targets) - preview_count} чел."

    await message.answer(
        "📋 **Подтверждение рассылки:**\n\n"
        f"👥 **Получатели ({len(targets)} чел.):**\n"
        f"```\n{preview_list}\n```\n"
        f"🖼🎥 Медиафайлов: **{len(media_msg_ids)}** шт.\n"
        f"✍️ Символов в тексте: **{len(mail_text)}**\n\n"
        "Нажмите кнопку для запуска:",
        reply_markup=kb,
        parse_mode="Markdown"
    )


# --- ФОНОВЫЙ ЗАПУСК РАССЫЛКИ (ПОЛНОСТЬЮ АСИНХРОННЫЙ) ---

async def run_background_mailing(mailing_id: int, user_id: int, acc_id: int, raw_media_msg_ids: List[int], mail_text: str, targets: List[str]):
    media_msg_ids = list(dict.fromkeys(raw_media_msg_ids))
    acc_data = get_account_by_id(acc_id, user_id)

    if not acc_data:
        finish_mailing_record(mailing_id, 0, len(targets), 'error')
        return

    _, phone, session_str, _, first_name, last_name, username = acc_data
    disp_name = format_account_display_name(phone, first_name, last_name, username)

    active_mailing_tasks[mailing_id] = True

    client = TelegramClient(StringSession(session_str), API_ID, API_HASH)
    try:
        await client.connect()
    except Exception as e:
        finish_mailing_record(mailing_id, 0, len(targets), 'error')
        active_mailing_tasks.pop(mailing_id, None)
        return

    media_objects = []

    if media_msg_ids and BOT_USERNAME:
        try:
            me = await client.get_me()
            acc_telegram_id = me.id

            bot_entity = await client.get_entity(BOT_USERNAME)
            await client.send_message(bot_entity, f"⏳ Подготовка фоновой рассылки #{mailing_id}...")

            copied_ids = []
            for msg_id in media_msg_ids:
                try:
                    c_msg = await bot.copy_message(
                        chat_id=acc_telegram_id,
                        from_chat_id=user_id,
                        message_id=msg_id
                    )
                    copied_ids.append(c_msg.message_id)
                except Exception as e:
                    print(f"Ошибка копирования файла: {e}")

            await asyncio.sleep(1)

            if copied_ids:
                fetched_msgs = await client.get_messages(bot_entity, ids=copied_ids)
                if isinstance(fetched_msgs, list):
                    media_objects = [m.media for m in fetched_msgs if m and m.media]
                elif fetched_msgs and fetched_msgs.media:
                    media_objects = [fetched_msgs.media]

        except Exception as e:
            print(f"Ошибка при облачной передаче медиа: {e}")

    success, failed, flood_errors = 0, 0, 0
    was_cancelled = False

    try:
        for idx, target in enumerate(targets, 1):
            if not active_mailing_tasks.get(mailing_id, True):
                was_cancelled = True
                break

            try:
                if media_objects:
                    await client.send_file(target, file=media_objects, caption=mail_text)
                else:
                    await client.send_message(target, mail_text)

                success += 1

            except PeerFloodError:
                flood_errors += 1
                break
            except UserPrivacyRestrictedError:
                failed += 1
            except Exception:
                failed += 1

            update_mailing_progress(mailing_id, success, failed, 'running')
            await asyncio.sleep(4)
    finally:
        await client.disconnect()
        active_mailing_tasks.pop(mailing_id, None)

    final_status = 'stopped' if was_cancelled else ('error' if flood_errors > 0 and success == 0 else 'completed')
    finish_mailing_record(mailing_id, success, failed, final_status)

    if success > 0:
        update_account_last_mailed(acc_id)

    status_msg = "🛑 **Рассылка была остановлена пользователем!**" if was_cancelled else "🏁 **Рассылка завершена!**"
    report = (
        f"{status_msg}\n\n"
        f"🆔 Рассылка №`{mailing_id}`\n"
        f"📱 Аккаунт: `{disp_name}`\n"
        f"✅ Успешно отправлено: **{success} / {len(targets)}**\n"
        f"❌ Ошибки / Закрытые лички: **{failed}**\n"
    )
    if flood_errors > 0:
        report += "\n⚠️ Остановлено из-за лимитов Telegram (FloodWait)!"

    try:
        await bot.send_message(user_id, report, parse_mode="Markdown")
    except Exception:
        pass


@dp.callback_query(MailingSG.confirm, F.data == "start_mailing_now")
async def run_mailing(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    acc_id = data["acc_id"]
    media_msg_ids = data.get("media_msg_ids", [])
    mail_text = data["mail_text"]
    targets = data["targets"]
    user_id = callback.from_user.id

    acc_data = get_account_by_id(acc_id, user_id)
    if not acc_data:
        await callback.message.edit_text("❌ Аккаунт не найден!")
        await state.clear()
        return

    _, phone, _, _, first_name, last_name, username = acc_data
    disp_name = format_account_display_name(phone, first_name, last_name, username)

    # Создаем запись рассылки в БД
    mailing_id = create_mailing_record(user_id, phone, len(targets), mail_text)

    # Запускаем рассылку в независимой фоновой задаче
    asyncio.create_task(
        run_background_mailing(
            mailing_id=mailing_id,
            user_id=user_id,
            acc_id=acc_id,
            raw_media_msg_ids=media_msg_ids,
            mail_text=mail_text,
            targets=targets
        )
    )

    # Очищаем FSM-состояние пользователя, чтобы он мог использовать любые функции бота
    await state.clear()

    await callback.message.edit_text(
        f"🚀 **Рассылка #{mailing_id} успешно запущена в фоновом режиме!**\n\n"
        f"📱 Аккаунт: `{disp_name}`\n"
        f"👥 Получателей: **{len(targets)}**\n\n"
        "Вы можете свободно продолжать работу с ботом.\n"
        "Для просмотра прогресса и истории перейдите в **«📋 Список рассылок»**.",
        reply_markup=main_keyboard(user_id),
        parse_mode="Markdown"
    )


@dp.callback_query(F.data == "cancel_mailing")
async def cancel_mailing(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text("❌ Рассылка отменена.")


# =========================================================
# СБОР КОММЕНТАРИЕВ
# =========================================================

@dp.message(F.text == "🔎 Собрать комментарии")
async def ask_channel(message: types.Message):
    if not await check_access(message):
        return

    await message.answer(
        "Отправьте ссылку на Telegram-канал или чат:\n"
        "• Публичные: `@channel` или `https://t.me/channel`\n"
        "• Приватные: `https://t.me/+NT6TbZmoQeI4YmMy`",
        parse_mode="Markdown"
    )


@dp.message(StateFilter(None), F.text)
async def process_channel(message: types.Message):
    text = message.text.strip()
    if not (text.startswith("https://t.me/") or text.startswith("http://t.me/") or text.startswith("@") or text.startswith("+")):
        return

    if not await check_access(message):
        return

    status_msg = await message.answer("⏳ Подключение к каналу/чату...")

    try:
        channel = None

        if "+" in text or "joinchat/" in text:
            if "+" in text:
                invite_hash = text.split("+")[-1].split("?")[0].split("/")[0].strip()
            else:
                invite_hash = text.split("joinchat/")[-1].split("?")[0].split("/")[0].strip()

            try:
                res = await system_tg(ImportChatInviteRequest(invite_hash))

                if hasattr(res, 'chats') and res.chats:
                    channel = res.chats[0]
                elif hasattr(res, 'updates') and hasattr(res.updates, 'chats') and res.updates.chats:
                    channel = res.updates.chats[0]

            except UserAlreadyParticipantError:
                pass
            except (InviteHashInvalidError, InviteHashExpiredError):
                await status_msg.edit_text("❌ Ссылка-приглашение недействительна или её срок истёк.")
                return

            if not channel:
                check = await system_tg(CheckChatInviteRequest(invite_hash))
                channel = getattr(check, 'chat', None)

        if not channel:
            channel = await system_tg.get_entity(text)

        full = await system_tg(GetFullChannelRequest(channel=channel))
        linked_chat_id = getattr(full.full_chat, 'linked_chat_id', None)

        discussion_chat = None
        if linked_chat_id:
            discussion_chat = next((c for c in full.chats if c.id == linked_chat_id), None)

        if not discussion_chat:
            if getattr(channel, 'megagroup', False) or getattr(channel, 'gigagroup', False):
                discussion_chat = channel
            else:
                await status_msg.edit_text("❌ У этого канала нет подключённых комментариев.")
                return

        try:
            await system_tg(JoinChannelRequest(channel=discussion_chat))
        except Exception:
            pass

        await status_msg.edit_text("⏳ Читаю комментарии (последние 3000 сообщений)...")

        usernames, user_ids = set(), set()

        async for comment in system_tg.iter_messages(discussion_chat, limit=3000):
            if not comment:
                continue

            if linked_chat_id and not comment.reply_to:
                continue

            sender = comment.sender
            if not isinstance(sender, User) or sender.bot:
                continue

            if sender.username:
                usernames.add("@" + sender.username)
            else:
                user_ids.add(str(sender.id))

        if not usernames and not user_ids:
            await status_msg.edit_text("❌ Комментаторы не найдены.")
            return

        content = "\n".join(sorted(usernames))
        if usernames and user_ids:
            content += "\n\n"
        content += "\n".join(sorted(user_ids))

        document = BufferedInputFile(content.encode("utf-8"), filename=f"comments_{message.from_user.id}.txt")
        total = len(usernames) + len(user_ids)

        await message.answer_document(
            document,
            caption=f"✅ **Готово!**\nУникальных пользователей: **{total}**",
            parse_mode="Markdown"
        )
        await status_msg.delete()

    except Exception as e:
        await status_msg.edit_text(f"❌ Ошибка при сборе:\n`{e}`", parse_mode="Markdown")


# =========================================================
# ЗАПУСК БОТА
# =========================================================

async def main():
    init_db()

    # 1. Сбрасываем старые вебхуки и зависшие обновления (защита от TelegramConflictError)
    await bot.delete_webhook(drop_pending_updates=True)

    bot_info = await bot.get_me()
    global BOT_USERNAME
    BOT_USERNAME = bot_info.username

    print("🔄 Запуск системного модуля сбора...")
    
    # 2. Безопасное подключение системного Telethon-клиента (без вызова input() в консоль)
    await system_tg.connect()
    if not await system_tg.is_user_authorized():
        if TG_SESSION:
            await system_tg.disconnect()
            raise RuntimeError(
                "❌ Переменная TG_SESSION недействительна или сессия завершена! "
                "Получите новую StringSession и обновите её в .env / Railway Variables."
            )
        else:
            print("⚠️ Локальный запуск без TG_SESSION: требуется авторизация...")
            await system_tg.start()

    print("✅ Системный модуль сбора активен.")

    asyncio.create_task(auto_clean_temp_files())
    print("🧹 Фоновая авто-очистка файлов (1 час) запущена.")

    print(f"✅ Бот @{BOT_USERNAME} запущен (Aiogram 3).")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
