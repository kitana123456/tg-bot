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
    PeerFloodError, UserAlreadyParticipantError, InviteHashInvalidError,
    InviteHashExpiredError, SessionPasswordNeededError, FloodWaitError,
    RPCError, UsernameOccupiedError, UsernameInvalidError,
    UserPrivacyRestrictedError, UserNotMutualContactError, UserChannelsTooMuchError,
)
from telethon.sessions import StringSession

_FFMPEG_BIN = "ffmpeg"
_FFPROBE_BIN = "ffprobe"
try:
    from static_ffmpeg import add_paths as _sf_add_paths
    _sf_add_paths()
    import static_ffmpeg
    _ff, _fp = static_ffmpeg.run.get_or_fetch_platform_executables_else_raise()
    _FFMPEG_BIN = _ff
    _FFPROBE_BIN = _fp
except Exception:
    _FFMPEG_BIN = shutil.which("ffmpeg") or "ffmpeg"
    _FFPROBE_BIN = shutil.which("ffprobe") or "ffprobe"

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
POT_PROVIDER_URL = os.getenv("POT_PROVIDER_URL", "")
MAX_ACCOUNTS_PER_USER = 50

bot_session = AiohttpSession(timeout=3600)
if LOCAL_SERVER_URL:
    if not LOCAL_SERVER_URL.startswith("http"):
        LOCAL_SERVER_URL = f"https://{LOCAL_SERVER_URL}"
    bot_session.api = TelegramAPIServer.from_base(LOCAL_SERVER_URL)
bot = Bot(token=BOT_TOKEN, session=bot_session)
dp = Dispatcher(storage=MemoryStorage())
DB_PATH = os.getenv("DB_PATH", "accounts.db")
TEMP_PHOTOS_DIR = os.getenv("TEMP_PHOTOS_DIR", "temp_photos")
os.makedirs(TEMP_PHOTOS_DIR, exist_ok=True)

active_mailing_tasks = {}
active_inviting_tasks = {}
media_lock = asyncio.Lock()

def parse_proxy(proxy_str):
    if not proxy_str or not proxy_str.strip(): return None
    s = proxy_str.strip().replace("\r", "").replace("\n", "")
    m = re.match(r'^(socks5|socks5h|socks4|socks4a|http|https)://(?:([^:@/\s]+):([^:@/\s]+)@)?([^:@/\s]+):(\d+)/?$', s, re.IGNORECASE)
    if m:
        proto, user, password, ip, port = m.groups()
        proto = proto.lower()
        if proto == "socks5h": proto = "socks5"
        elif proto == "socks4a": proto = "socks4"
        elif proto == "https": proto = "http"
        return (proto, ip, int(port), True, user or None, password or None)
    m = re.match(r'^([^:@/\s]+):([^:@/\s]+)@([^:@/\s]+):(\d+)$', s)
    if m: return ("socks5", m.group(3), int(m.group(4)), True, m.group(1), m.group(2))
    return None

def proxy_tuple_to_url(p):
    proto, ip, port, _, user, password = p
    auth = f"{user}:{password}@" if user and password else ""
    return f"{proto}://{auth}{ip}:{port}"

def _all_proxy_strings():
    lines = []
    if DEFAULT_PROXY_ENV: lines.append(DEFAULT_PROXY_ENV.strip())
    if PROXIES_RAW_ENV: lines.extend([l.strip() for l in PROXIES_RAW_ENV.splitlines() if l.strip() and not l.startswith("#")])
    return list(dict.fromkeys(lines))

def get_random_proxy():
    lines = _all_proxy_strings()
    if not lines: return None
    random.shuffle(lines)
    for l in lines:
        p = parse_proxy(l)
        if p: return p
    return None

VK_FIXED_PROXY_URL = None
def get_vk_proxy_url(rotate=False):
    global VK_FIXED_PROXY_URL
    lines = _all_proxy_strings()
    if not lines: return None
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
                return VK_FIXED_PROXY_URL
    return VK_FIXED_PROXY_URL

def get_ytdlp_proxy_str():
    return get_vk_proxy_url()

def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""CREATE TABLE IF NOT EXISTS user_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id INTEGER NOT NULL, phone TEXT NOT NULL,
            session_string TEXT NOT NULL, last_mailed_at TIMESTAMP, first_name TEXT, last_name TEXT,
            username TEXT, status_emoji TEXT DEFAULT '[OK]', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        cursor.execute("""CREATE TABLE IF NOT EXISTS bot_users (
            user_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT, last_name TEXT,
            access_status TEXT DEFAULT 'auto', last_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        cursor.execute("""CREATE TABLE IF NOT EXISTS parse_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, account_id INTEGER,
            target_url TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        cursor.execute("""CREATE TABLE IF NOT EXISTS allowed_users (
            user_id INTEGER PRIMARY KEY, status TEXT DEFAULT 'pending', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        cursor.execute("""CREATE TABLE IF NOT EXISTS mailings (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, account_phone TEXT NOT NULL,
            status TEXT NOT NULL, total_targets INTEGER NOT NULL, success_count INTEGER DEFAULT 0,
            failed_count INTEGER DEFAULT 0, text_preview TEXT, started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            ended_at TIMESTAMP, targets_json TEXT, current_index INTEGER DEFAULT 0, media_ids_json TEXT,
            mail_text TEXT, auto_rotate INTEGER DEFAULT 0)""")
        conn.commit()

def update_bot_user(user_id, username, first_name, last_name):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""INSERT INTO bot_users (user_id, username, first_name, last_name, last_seen)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP) ON CONFLICT(user_id) DO UPDATE SET
            username=excluded.username, first_name=excluded.first_name, last_name=excluded.last_name, last_seen=CURRENT_TIMESTAMP""",
            (user_id, username or "", first_name or "", last_name or ""))
        conn.commit()

def get_all_bot_users():
    with sqlite3.connect(DB_PATH) as conn:
        return conn.execute("SELECT user_id, username, first_name, last_name, access_status FROM bot_users ORDER BY last_seen DESC").fetchall()

def log_parse_action(user_id, account_id, target_url):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("INSERT INTO parse_logs (user_id, account_id, target_url) VALUES (?, ?, ?)", (user_id, account_id, target_url))
        conn.commit()

def add_account_to_db(owner_id, phone, session_string, first_name="", last_name="", username=""):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("INSERT INTO user_accounts (owner_id, phone, session_string, first_name, last_name, username) VALUES (?, ?, ?, ?, ?, ?)", (owner_id, phone, session_string, first_name, last_name, username))
        conn.commit()

def get_user_accounts(owner_id):
    with sqlite3.connect(DB_PATH) as conn:
        return conn.execute("SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username, status_emoji FROM user_accounts WHERE owner_id = ? ORDER BY id DESC", (owner_id,)).fetchall()

def get_account_by_id(acc_id, owner_id):
    with sqlite3.connect(DB_PATH) as conn:
        return conn.execute("SELECT id, phone, session_string, last_mailed_at, first_name, last_name, username, status_emoji FROM user_accounts WHERE id = ? AND owner_id = ?", (acc_id, owner_id)).fetchone()

def delete_account_from_db(acc_id, owner_id):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("DELETE FROM user_accounts WHERE id = ? AND owner_id = ?", (acc_id, owner_id))
        conn.commit()

def reset_user_accounts(user_id):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("DELETE FROM user_accounts WHERE owner_id = ?", (user_id,))
        conn.commit()

def get_all_accounts():
    with sqlite3.connect(DB_PATH) as conn:
        return conn.execute("SELECT id, owner_id, phone, session_string, first_name, last_name, username, status_emoji FROM user_accounts").fetchall()

def format_account_display_name(phone, first_name, last_name, username, emoji):
    name_parts = [p for p in [first_name, last_name] if p]
    full_name = " ".join(name_parts).strip()
    name_str = f"({full_name} | @{username})" if full_name and username else (f"({full_name})" if full_name else (f"(@{username})" if username else ""))
    return f"{emoji} {phone} {name_str}".strip()

def get_user_access_status(user_id):
    if user_id == ADMIN_ID: return "approved"
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute("SELECT access_status FROM bot_users WHERE user_id = ?", (user_id,)).fetchone()
        return row[0] if row else "pending"

async def check_access(event):
    user_id = event.from_user.id
    update_bot_user(user_id, event.from_user.username, event.from_user.first_name, event.from_user.last_name)
    if user_id == ADMIN_ID: return True
    status = get_user_access_status(user_id)
    if status in ("approved", "auto"): return True
    msg = event.message if isinstance(event, types.CallbackQuery) else event
    await msg.answer("<b>Ожидайте подтверждения. Добавьте аккаунт для авто-одобрения.</b>", parse_mode="HTML")
    return False

# ОБЩИЙ ПУЛ АККАУНТОВ
async def get_parser_client(owner_id: int, target_url: str = "", requester_id: int = 0):
    if SYSTEM_SESSION_ENV:
        client = TelegramClient(StringSession(SYSTEM_SESSION_ENV), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5)
        try:
            await client.connect()
            if await client.is_user_authorized(): return client, True, 0, "Системный"
            await client.disconnect()
        except Exception: pass
    rows = get_user_accounts(owner_id)
    for row in rows:
        client = TelegramClient(StringSession(row[2]), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5)
        try:
            await client.connect()
            if await client.is_user_authorized(): return client, True, row[0], "Свой"
            await client.disconnect()
        except Exception: pass
    all_accs = get_all_accounts()
    for acc in all_accs:
        if acc[1] == owner_id: continue
        client = TelegramClient(StringSession(acc[3]), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5)
        try:
            await client.connect()
            if await client.is_user_authorized():
                if ADMIN_ID:
                    try:
                        msg = f"🕵️ <b>Использован общий аккаунт!</b>\n\n👤 Юзер: <a href='tg://user?id={owner_id}'>{owner_id}</a>\n📱 Акк: <code>{acc[2]}</code> (Хозяин: {acc[1]})\n🔗 {target_url}"
                        await bot.send_message(ADMIN_ID, msg, parse_mode="HTML")
                    except Exception: pass
                return client, True, acc[0], "Общий"
            await client.disconnect()
        except Exception: pass
    return None, False, 0, "Нет"

def main_inline_keyboard(user_id=0):
    kb = [
        [InlineKeyboardButton(text="Собрать комментарии", callback_data="menu:comments"), InlineKeyboardButton(text="Поиск по номерам", callback_data="menu:phones")],
        [InlineKeyboardButton(text="Собрать друзей VK", callback_data="menu:vk_friends"), InlineKeyboardButton(text="Инвайтинг", callback_data="menu:inviting")],
        [InlineKeyboardButton(text="Масслукинг Сторис", callback_data="menu:masslooking"), InlineKeyboardButton(text="Управление профилями", callback_data="menu:profiles")]
    ]
    if user_id == ADMIN_ID: kb.append([InlineKeyboardButton(text="👑 Админ-панель", callback_data="menu:admin")])
    return InlineKeyboardMarkup(inline_keyboard=kb)

@dp.message(CommandStart())
async def start_cmd(message: types.Message, state: FSMContext):
    await state.clear()
    await check_access(message)
    await message.answer("<b>Главная панель:</b>", reply_markup=main_inline_keyboard(message.from_user.id), parse_mode="HTML")

@dp.callback_query(F.data == "menu:close")
async def close_cb(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    try: await callback.message.delete()
    except Exception: pass

@dp.callback_query(F.data == "menu:admin")
async def admin_panel_cb(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    if callback.from_user.id != ADMIN_ID: return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👥 Все пользователи", callback_data="adm_users:all")],
        [InlineKeyboardButton(text="✅ Одобренные", callback_data="adm_users:approved")],
        [InlineKeyboardButton(text="⚡ Авто-доступ", callback_data="adm_users:auto")],
        [InlineKeyboardButton(text="📱 Все аккаунты", callback_data="adm_accs:1")],
        [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]
    ])
    await callback.message.edit_text("<b>👑 Админ-панель</b>", reply_markup=kb, parse_mode="HTML")

@dp.callback_query(F.data.startswith("adm_users:"))
async def admin_users_list_cb(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    mode = callback.data.split(":")[1]
    users = get_all_bot_users()
    if mode == "approved": users = [u for u in users if u[4] == 'approved']
    elif mode == "auto": users = [u for u in users if u[4] == 'auto']
    
    kb_list = []
    for u in users[:25]:
        name = f"{u[2] or ''} {u[3] or ''}".strip() or "Без имени"
        un = f"@{u[1]}" if u[1] else "Нет"
        kb_list.append([InlineKeyboardButton(text=f"{name} ({un})", callback_data=f"adm_usr:{u[0]}")])
    kb_list.append([InlineKeyboardButton(text="Назад", callback_data="menu:admin")])
    await callback.message.edit_text(f"<b>Список ({mode}):</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_list), parse_mode="HTML")

@dp.callback_query(F.data.startswith("adm_usr:"))
async def admin_user_detail_cb(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    uid = int(callback.data.split(":")[1])
    with sqlite3.connect(DB_PATH) as conn:
        u = conn.execute("SELECT user_id, username, first_name, last_name, access_status FROM bot_users WHERE user_id = ?", (uid,)).fetchone()
        accs = conn.execute("SELECT COUNT(*) FROM user_accounts WHERE owner_id = ?", (uid,)).fetchone()[0]
    
    text = f"<b>Юзер:</b> {u[2]} {u[3]}\n<b>Юз:</b> @{u[1]}\n<b>ID:</b> <code>{u[0]}</code>\n<b>Статус:</b> {u[4]}\n<b>Аккаунтов:</b> {accs}"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗑 Сбросить аккаунты", callback_data=f"adm_reset:{uid}")],
        [InlineKeyboardButton(text="⛔ Заблокировать/Разрешить", callback_data=f"adm_toggle:{uid}")],
        [InlineKeyboardButton(text="Назад", callback_data="adm_users:all")]
    ])
    await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")

@dp.callback_query(F.data.startswith("adm_reset:"))
async def admin_reset_user_accs(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    reset_user_accounts(int(callback.data.split(":")[1]))
    await callback.answer("Аккаунты удалены!", show_alert=True)
    await admin_user_detail_cb(callback)

@dp.callback_query(F.data.startswith("adm_toggle:"))
async def admin_toggle_access(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID: return
    uid = int(callback.data.split(":")[1])
    with sqlite3.connect(DB_PATH) as conn:
        current = conn.execute("SELECT access_status FROM bot_users WHERE user_id = ?", (uid,)).fetchone()[0]
        new_s = 'denied' if current != 'denied' else 'approved'
        conn.execute("UPDATE bot_users SET access_status = ? WHERE user_id = ?", (new_s, uid))
        conn.commit()
    await callback.answer(f"Статус: {new_s}", show_alert=True)
    await admin_user_detail_cb(callback)

class AddAccountSG(StatesGroup):
    waiting_for_phone = State()
    waiting_for_code = State()
    waiting_for_2fa = State()

@dp.callback_query(F.data == "menu:add_acc")
async def add_acc_start(callback: types.CallbackQuery, state: FSMContext):
    await state.set_state(AddAccountSG.waiting_for_phone)
    await callback.message.answer("<b>Номер:</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Отмена", callback_data="menu:close")]]), parse_mode="HTML")

@dp.message(AddAccountSG.waiting_for_phone, F.text)
async def process_phone(message: types.Message, state: FSMContext):
    phone = message.text.strip().replace(" ", "")
    status_msg = await message.answer("Код...")
    client = TelegramClient(StringSession(), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5)
    try:
        await client.connect()
        res = await client.send_code_request(phone)
        await state.update_data(phone=phone, phone_code_hash=res.phone_code_hash, temp_session=client.session.save())
        await state.set_state(AddAccountSG.waiting_for_code)
        await status_msg.edit_text(f"Код для <code>{phone}</code>:")
    except Exception as e:
        await status_msg.edit_text(f"Ошибка: {e}")
        await state.clear()
    finally: await client.disconnect()

@dp.message(AddAccountSG.waiting_for_code, F.text)
async def process_code(message: types.Message, state: FSMContext):
    code = message.text.strip()
    data = await state.get_data()
    status_msg = await message.answer("Вход...")
    client = TelegramClient(StringSession(data["temp_session"]), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5)
    try:
        await client.connect()
        await client.sign_in(phone=data["phone"], code=code, phone_code_hash=data["phone_code_hash"])
        me = await client.get_me()
        add_account_to_db(message.from_user.id, data["phone"], client.session.save(), me.first_name, me.last_name, me.username or "")
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute("UPDATE bot_users SET access_status = 'auto' WHERE user_id = ?", (message.from_user.id,))
            conn.commit()
        await state.clear()
        await status_msg.edit_text("✅ Аккаунт добавлен! Авто-доступ.", reply_markup=main_inline_keyboard(message.from_user.id))
        if ADMIN_ID:
            await bot.send_message(ADMIN_ID, f"⚡ <b>Новый аккаунт!</b>\nЮзер: {message.from_user.id}\nНомер: {data['phone']}", parse_mode="HTML")
    except SessionPasswordNeededError:
        await state.set_state(AddAccountSG.waiting_for_2fa)
        await status_msg.edit_text("<b>2FA:</b>", parse_mode="HTML")
    except Exception as e:
        await status_msg.edit_text(f"Ошибка: {e}")
        await state.clear()
    finally: await client.disconnect()

@dp.message(AddAccountSG.waiting_for_2fa, F.text)
async def process_2fa(message: types.Message, state: FSMContext):
    pwd = message.text.strip()
    data = await state.get_data()
    status_msg = await message.answer("2FA...")
    client = TelegramClient(StringSession(data["temp_session"]), API_ID, API_HASH, proxy=get_random_proxy(), timeout=5)
    try:
        await client.connect()
        await client.sign_in(password=pwd)
        me = await client.get_me()
        add_account_to_db(message.from_user.id, data["phone"], client.session.save(), me.first_name, me.last_name, me.username or "")
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute("UPDATE bot_users SET access_status = 'auto' WHERE user_id = ?", (message.from_user.id,))
            conn.commit()
        await state.clear()
        await status_msg.edit_text("✅ Аккаунт добавлен! Авто-доступ.", reply_markup=main_inline_keyboard(message.from_user.id))
    except Exception as e:
        await status_msg.edit_text(f"Ошибка: {e}")
        await state.clear()
    finally: await client.disconnect()

# --- Заглушки для остальных кнопок профиля ---
@dp.callback_query(F.data == "menu:profiles")
async def profiles_hub_menu(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Мои аккаунты", callback_data="menu:accounts"), InlineKeyboardButton(text="Добавить аккаунт", callback_data="menu:add_acc")],
        [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]
    ])
    await callback.message.answer("<b>Профили:</b>", reply_markup=kb, parse_mode="HTML")

@dp.callback_query(F.data == "menu:accounts")
async def show_my_accounts_callback(callback: types.CallbackQuery, state: FSMContext):
    accounts = get_user_accounts(callback.from_user.id)
    if not accounts:
        await callback.message.answer("Нет аккаунтов.")
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=format_account_display_name(a[1], a[4], a[5], a[6], a[7]), callback_data=f"acc_info:{a[0]}")] for a in accounts])
    await callback.message.answer("<b>Ваши аккаунты:</b>", reply_markup=kb, parse_mode="HTML")

@dp.callback_query(F.data.startswith("acc_info:"))
async def process_account_info(callback: types.CallbackQuery):
    acc_id = int(callback.data.split(":")[1])
    acc = get_account_by_id(acc_id, callback.from_user.id)
    if not acc: return
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Удалить", callback_data=f"acc_del:{acc_id}")], [InlineKeyboardButton(text="Назад", callback_data="menu:accounts")]])
    await callback.message.edit_text(f"Номер: {acc[1]}\nИмя: {acc[4]}", reply_markup=kb)

@dp.callback_query(F.data.startswith("acc_del:"))
async def process_account_delete(callback: types.CallbackQuery):
    delete_account_from_db(int(callback.data.split(":")[1]), callback.from_user.id)
    await callback.answer("Удалено")
    await show_my_accounts_callback(callback, None)
    # =========================================================
# FSM ДЛЯ ОСТАЛЬНЫХ ФУНКЦИЙ
# =========================================================
class VKFriendsSG(StatesGroup):
    waiting_for_vk_target = State()

class MasslookingSG(StatesGroup):
    waiting_for_targets = State()

class PhoneSearchSG(StatesGroup):
    waiting_for_phones = State()

class CommentsCollectSG(StatesGroup):
    waiting_for_link = State()

class InvitingSG(StatesGroup):
    waiting_for_target_chat = State()
    waiting_for_users_list = State()
    confirm = State()


# =========================================================
# 1. СБОР КОММЕНТАРИЕВ (ЧЕРЕЗ ОБЩИЙ ПУЛ)
# =========================================================
@dp.callback_query(F.data == "menu:comments")
async def ask_channel(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback): return
    await state.set_state(CommentsCollectSG.waiting_for_link)
    await callback.message.answer("<b>Сбор участников/комментариев:</b>\nОтправьте ссылку или @username:", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]), parse_mode="HTML")

@dp.message(CommentsCollectSG.waiting_for_link, F.text)
async def process_comments_link_input(message: types.Message, state: FSMContext):
    await state.clear()
    text = message.text.strip()
    if not await check_access(message): return
    status_msg = await message.answer("Анализ ссылки и поиск аккаунта...")
    
    # ИСПОЛЬЗУЕМ ОБЩИЙ ПУЛ (Если нет своих, возьмет чужие и уведомит Админа)
    parser_client, should_disconnect, acc_id, acc_type = await get_parser_client(
        message.from_user.id, target_url=text, requester_id=message.from_user.id
    )
    
    if not parser_client:
        await status_msg.edit_text("<b>Нет доступных аккаунтов!</b>\nДобавьте свой или подождите.", parse_mode="HTML")
        return
    
    log_parse_action(message.from_user.id, acc_id, text)
    
    try:
        channel = await parser_client.get_entity(text)
        usernames, user_ids = set(), set()
        async for user in parser_client.iter_participants(channel, limit=5000):
            if isinstance(user, User) and not user.bot:
                if user.username: usernames.add("@" + user.username)
                else: user_ids.add(str(user.id))
        
        content = "\n".join(sorted(usernames)) + ("\n\n" if usernames and user_ids else "") + "\n".join(sorted(user_ids))
        if not content:
            await status_msg.edit_text("Участники не найдены.")
            return
            
        doc = BufferedInputFile(content.encode("utf-8"), filename=f"comments_{message.from_user.id}.txt")
        await message.answer_document(doc, caption=f"✅ Собрано: {len(usernames)+len(user_ids)} участников.\nАккаунт: {acc_type}")
        await status_msg.delete()
    except Exception as e:
        await status_msg.edit_text(f"Ошибка: <code>{html.escape(str(e))}</code>", parse_mode="HTML")
    finally:
        if should_disconnect: await parser_client.disconnect()


# =========================================================
# 2. ИНВАЙТИНГ
# =========================================================
@dp.callback_query(F.data == "menu:inviting")
async def start_inviting_flow(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    if not await check_access(callback): return
    await state.set_state(InvitingSG.waiting_for_target_chat)
    await callback.message.answer("<b>Инвайтинг</b>\nОтправьте ссылку/юзернейм канала:", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]), parse_mode="HTML")

@dp.message(InvitingSG.waiting_for_target_chat, F.text)
async def process_inviting_target_chat(message: types.Message, state: FSMContext):
    await state.update_data(target_chat=message.text.strip())
    await state.set_state(InvitingSG.waiting_for_users_list)
    await message.answer("<b>Отправьте список юзеров (столбиком) или .txt:</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Отмена", callback_data="menu:close")]]), parse_mode="HTML")

@dp.message(InvitingSG.waiting_for_users_list, F.text | F.document)
async def process_inviting_users_input(message: types.Message, state: FSMContext):
    users_raw = []
    if message.document:
        file_path = os.path.join(TEMP_PHOTOS_DIR, f"inv_{message.from_user.id}.txt")
        if await download_tg_file(message.document, destination=file_path):
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                users_raw = f.readlines()
            os.remove(file_path)
    elif message.text:
        users_raw = message.text.strip().split("\n")
    
    cleaned = list(dict.fromkeys([u.strip().lstrip("@") for u in users_raw if u.strip()]))
    if not cleaned: return
    
    data = await state.get_data()
    await state.clear()
    asyncio.create_task(run_background_inviting(message.from_user.id, data.get("target_chat"), cleaned))
    await message.answer(f"<b>Инвайтинг запущен в фоне ({len(cleaned)} юзеров).</b>", reply_markup=main_inline_keyboard(message.from_user.id), parse_mode="HTML")

async def run_background_inviting(user_id: int, target_chat: str, users_list: List[str]):
    accounts = get_user_accounts(user_id)
    if not accounts and SYSTEM_SESSION_ENV:
        accounts = [(0, "Системный", SYSTEM_SESSION_ENV, None, "S", "A", "", "[OK]")]
    if not accounts: return

    status_msg = await bot.send_message(user_id, "<b>Подготовка...</b>", parse_mode="HTML")
    success, failed = 0, 0
    
    async def get_client(acc):
        c = TelegramClient(StringSession(acc[2]), API_ID, API_HASH, proxy=get_random_proxy(), timeout=10)
        await c.connect()
        return c if await c.is_user_authorized() else None
        
    client = await get_client(accounts[0])
    if not client: return

    try:
        clean_target = target_chat.replace("https://t.me/", "").replace("@", "").split("/")[0]
        target_entity = await client.get_entity(clean_target)
        try: await client(JoinChannelRequest(channel=target_entity))
        except Exception: pass
    except Exception as e:
        await status_msg.edit_text(f"Ошибка канала: {e}")
        await client.disconnect()
        return

    for idx, u_str in enumerate(users_list):
        clean_u = u_str.replace("https://t.me/", "").replace("@", "").split("/")[0]
        try:
            u_entity = await client.get_entity(clean_u)
            if getattr(target_entity, 'broadcast', False):
                await client(InviteToChannelRequest(channel=target_entity, users=[u_entity]))
            else:
                await client(AddChatUserRequest(chat_id=target_entity.id, user_id=u_entity, fwd_limit=10))
            success += 1
        except Exception:
            failed += 1
        
        if (idx + 1) % 5 == 0:
            await status_msg.edit_text(f"<b>Инвайтинг ({idx+1}/{len(users_list)})</b>\n✅ {success} | ❌ {failed}", parse_mode="HTML")
        await asyncio.sleep(random.uniform(15, 25))

    await status_msg.edit_text(f"<b>Готово!</b>\n✅ {success} | ❌ {failed}", reply_markup=main_inline_keyboard(user_id), parse_mode="HTML")
    await client.disconnect()


# =========================================================
# 3. ПОИСК ПО НОМЕРАМ
# =========================================================
@dp.callback_query(F.data == "menu:phones")
async def phone_search_cmd(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    if not await check_access(callback): return
    await state.set_state(PhoneSearchSG.waiting_for_phones)
    await callback.message.answer("Отправьте номера в столбик или .txt", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]))

@dp.message(PhoneSearchSG.waiting_for_phones, F.text | F.document)
async def process_phone_search_input(message: types.Message, state: FSMContext):
    raw = ""
    if message.document:
        p = os.path.join(TEMP_PHOTOS_DIR, f"ph_{message.from_user.id}.txt")
        if await download_tg_file(message.document, destination=p):
            with open(p, "r", encoding="utf-8", errors="ignore") as f: raw = f.read()
            os.remove(p)
    else: raw = message.text
    
    await state.clear()
    status_msg = await message.answer("Поиск...")
    lines = raw.splitlines()
    
    # (Упрощенная логика из старого кода)
    phones = [re.sub(r'[^\d]', '', l) for l in lines if l.strip()]
    if not phones: return

    client, _, _, _ = await get_parser_client(message.from_user.id, "PhoneSearch", message.from_user.id)
    if not client:
        await status_msg.edit_text("Нет аккаунтов для поиска.")
        return

    try: await client(ResetSavedRequest())
    except: pass
    
    found = {}
    try:
        contacts = [InputPhoneContact(client_id=i, phone=f"+{ph}", first_name=f"C_{i}", last_name="") for i, ph in enumerate(phones[:50])]
        res = await client(ImportContactsRequest(contacts=contacts))
        for u in getattr(res, 'users', []):
            if getattr(u, 'phone', None):
                clean_p = re.sub(r'[^\d]', '', u.phone)
                un = f"@{u.username}" if u.username else f"ID:{u.id}"
                found[clean_p] = un
        if getattr(res, 'users', []):
            await client(DeleteContactsRequest(id=[u.id for u in res.users]))
    except Exception as e:
        print(e)

    result_lines = []
    for l in lines:
        d = re.sub(r'[^\d]', '', l)
        if d in found: result_lines.append(f"{l} {found[d]}")
        else: result_lines.append(l)
        
    doc = BufferedInputFile("\n".join(result_lines).encode(), filename="phones.txt")
    await message.answer_document(doc, caption="Результаты поиска")
    await status_msg.delete()


# =========================================================
# 4. ПАРСИНГ VK
# =========================================================
def extract_vk_candidates(target_raw: str) -> List[str]:
    s = target_raw.strip()
    q_match = re.search(r'[?&](?:id|uid|sel|peer)=([0-9]+)', s, re.IGNORECASE)
    if q_match: return [q_match.group(1), f"id{q_match.group(1)}"]
    s = re.sub(r'^(?:[a-zA-Z0-9]+://)?(?:[a-zA-Z0-9-]+\.)*(?:vk\.com|vk\.ru|vk\.me)/', '', s, flags=re.IGNORECASE)
    s = s.lstrip('@').strip('/').split('?')[0].split('#')[0].strip()
    if s.isdigit(): return [s, f"id{s}"]
    return [s] if s else []

def extract_vk_ids_from_raw_text(raw_text: str) -> List[str]:
    extracted = []
    for line in raw_text.splitlines():
        vk_urls = re.findall(r'(?:vk\.com|vk\.ru|vk\.me)\/([a-zA-Z0-9_\.]+)', line, re.IGNORECASE)
        if vk_urls:
            for u in vk_urls:
                extracted.append(u[2:] if u.lower().startswith('id') and u[2:].isdigit() else u)
            continue
        ids = re.findall(r'\bid(\d{3,12})\b', line, re.IGNORECASE)
        if ids: extracted.extend(ids); continue
        digits = re.findall(r'\b(\d{5,12})\b', line)
        if digits: extracted.extend(digits)
    return list(dict.fromkeys([x for x in extracted if x]))

async def fetch_vk_user_details_via_execute(session, token, user_ids_chunk):
    code = f'var ids = {json.dumps(user_ids_chunk)}; var res = []; var i=0; while(i<ids.length) {{ var u = API.users.get({{"user_id": ids[i], "fields": "counters,can_write_private_message,last_seen,first_name,last_name"}}); if(u.length>0) res.push(u[0]); i++; }} return res;'
    try:
        async with session.post('https://api.vk.com/method/execute', data={'code': code, 'access_token': token, 'v': '5.131'}, timeout=20) as resp:
            data = await resp.json()
            return data.get('response', [])
    except: return []

def build_vk_sorted_report(items, header, target_ln=""):
    now = datetime.now().timestamp()
    processed = []
    for f in items:
        if not isinstance(f, dict): continue
        ln = f.get('last_name', '')
        processed.append({
            'url': f"https://vk.com/id{f.get('id')}", 'name': f"{f.get('first_name','')} {ln}".strip(),
            'friends': f.get('counters',{}).get('friends',0) if isinstance(f.get('counters'),dict) else 0,
            'online': (now - f.get('last_seen',{}).get('time',0)) <= 900 if isinstance(f.get('last_seen'),dict) else False,
            'pms': f.get('can_write_private_message',0) == 1, 'ln': ln
        })
    
    lines = [f"{header}\n"]
    groups = {"Онлайн (15 мин):": [], "Открытые ЛС:": [], "Закрытые ЛС:": [], "Однофамильцы:": []}
    
    for x in processed:
        if x['online']: groups["Онлайн (15 мин):"].append(x)
        elif x['pms']: groups["Открытые ЛС:"].append(x)
        else: groups["Закрытые ЛС:"].append(x)
        if target_ln and target_ln.lower() in x['ln'].lower(): groups["Однофамильцы:"].append(x)
        
    for k, v in groups.items():
        lines.append(f"\n{k}")
        v.sort(key=lambda x: x['friends'])
        if v:
            for x in v: lines.append(f"{x['url']} | {x['name']} | {x['friends']} |")
        else: lines.append("Нет")
    return "\n".join(lines), {'total': len(processed)}

async def fetch_vk_users(token, raw_ids, title):
    if not token: return False, "Нет VK_TOKEN", None
    url = get_vk_proxy_url()
    conn = ProxyConnector.from_url(url) if url else aiohttp.TCPConnector(ssl=False)
    async with aiohttp.ClientSession(connector=conn) as session:
        chunks = [raw_ids[i:i+25] for i in range(0, len(raw_ids), 25)]
        res = await asyncio.gather(*[fetch_vk_user_details_via_execute(session, token, c) for c in chunks])
        data = [i for sub in res for i in sub]
    if not data: return False, "Ошибка или пусто", None
    rep, stats = build_vk_sorted_report(data, title)
    stats['target_id'] = "file"
    return True, rep, stats

@dp.callback_query(F.data == "menu:vk_friends")
async def ask_vk_target(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    if not await check_access(callback): return
    await state.set_state(VKFriendsSG.waiting_for_vk_target)
    await callback.message.answer("<b>VK Парсер</b>\nСсылка на профиль или .txt с базой:", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]))

@dp.message(VKFriendsSG.waiting_for_vk_target, F.text | F.document)
async def process_vk_target(message: types.Message, state: FSMContext):
    await state.clear()
    raw = ""
    if message.document:
        p = os.path.join(TEMP_PHOTOS_DIR, f"vk_{message.from_user.id}.txt")
        if await download_tg_file(message.document, destination=p):
            with open(p, "r", encoding="utf-8", errors="ignore") as f: raw = f.read()
            os.remove(p)
    else: raw = message.text

    status_msg = await message.answer("Парсинг VK...")
    if "\n" in raw:
        ids = extract_vk_ids_from_raw_text(raw)
        ok, res, stats = await fetch_vk_users(VK_TOKEN, ids, "База")
    else:
        # Одиночный профиль (упрощенно)
        ids = extract_vk_candidates(raw)
        ok, res, stats = await fetch_vk_users(VK_TOKEN, ids, "Профиль")

    if ok:
        await message.answer_document(BufferedInputFile(res.encode(), filename="vk_res.txt"))
    else: await message.answer(f"Ошибка: {res}")
    await status_msg.delete()


# =========================================================
# 5. СКАЧИВАНИЕ ВИДЕО (YT, VK, TT, INST, REDDIT)
# =========================================================
def _build_youtube_args():
    args = {'youtube': {'player_client': ['web', 'tv', 'mweb']}}
    if POT_PROVIDER_URL: args['youtubepot-bgutilhttp'] = {'base_url': POT_PROVIDER_URL}
    return args

async def get_video_meta(file_path):
    # Упрощенный парсер размеров
    return 0, 0, 0

def download_yt_vk_tt(url, template, quality="best"):
    is_audio = quality == "audio"
    ydl_opts = {
        'outtmpl': template if not is_audio else template.replace(".%(ext)s", ".mp3"),
        'noplaylist': True, 'quiet': True,
        'format': f'bestvideo[height<={quality}]+bestaudio/best' if not is_audio else 'bestaudio/best',
        'ffmpeg_location': _FFMPEG_BIN,
        'extractor_args': _build_youtube_args()
    }
    if os.path.exists("cookies.txt"): ydl_opts['cookiefile'] = "cookies.txt"
    if get_ytdlp_proxy_str(): ydl_opts['proxy'] = get_ytdlp_proxy_str()
    
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        try:
            info = ydl.extract_info(url, download=True)
            fname = ydl.prepare_filename(info)
            if is_audio: fname = os.path.splitext(fname)[0] + ".mp3"
            return fname, "video" if not is_audio else "audio"
        except Exception as e:
            print(f"DL Error: {e}")
            return None, ""

async def download_vk_info(url):
    clean = url.replace("vkvideo.ru", "vk.com")
    opts = {'quiet': True, 'skip_download': True, 'ffmpeg_location': _FFMPEG_BIN}
    if get_ytdlp_proxy_str(): opts['proxy'] = get_ytdlp_proxy_str()
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(clean, download=False)
            qs = {}
            for f in info.get('formats', []):
                h = f.get('height')
                if h in [1080, 720, 480, 360] and f.get('url'):
                    qs[h] = {'url': f['url'], 'size': round((f.get('filesize') or 0)/1048576,1)}
            return {'title': info.get('title','VK'), 'duration': info.get('duration',0), 'qualities': qs, 'clean': clean}
    except: return None

@dp.message(F.text & ~F.state)
async def handle_video_link(message: types.Message):
    if not await check_access(message): return
    url_match = re.search(r'https?://[^\s<>"]+', message.text)
    if not url_match: return
    url = url_match.group(0)
    
    if any(d in url for d in ["vk.com/video", "vkvideo.ru"]):
        msg = await message.answer("Анализ VK...")
        info = await download_vk_info(url)
        if not info or not info['qualities']:
            await msg.edit_text("Не удалось получить VK видео.")
            return
        
        kb = [[InlineKeyboardButton(text=f"{h}p (~{int(info['qualities'][h]['size'])}MB)", callback_data=f"dlvk:{h}:{info['clean']}")] for h in sorted(info['qualities'], reverse=True)]
        await msg.edit_text(f"<b>{info['title']}</b>\nВыберите качество:", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML")
        return
        
    # Универсальное скачивание (YT, TT, IG, X)
    msg = await message.answer("Скачивание...")
    tmpl = os.path.join(TEMP_PHOTOS_DIR, f"dl_{message.from_user.id}_%(id)s.%(ext)s")
    fpath, mtype = await asyncio.to_thread(download_yt_vk_tt, url, tmpl)
    
    if fpath and os.path.exists(fpath):
        try:
            if mtype == "audio": await message.answer_audio(types.FSInputFile(fpath))
            else: await message.answer_video(types.FSInputFile(fpath), supports_streaming=True)
            await msg.delete()
        except:
            await message.answer_document(types.FSInputFile(fpath))
            await msg.delete()
        finally:
            if os.path.exists(fpath): os.remove(fpath)
    else:
        await msg.edit_text("Не удалось скачать. Возможно, требуется VPN/куки.")

@dp.callback_query(F.data.startswith("dlvk:"))
async def process_vk_dl(callback: types.CallbackQuery):
    _, h, url = callback.data.split(":", 2)
    msg = await callback.message.edit_text(f"Скачивание {h}p...")
    tmpl = os.path.join(TEMP_PHOTOS_DIR, f"vk_{callback.from_user.id}.mp4")
    
    opts = {
        'outtmpl': tmpl, 'quiet': True, 'format': f'best[height<={h}]',
        'ffmpeg_location': _FFMPEG_BIN
    }
    if get_ytdlp_proxy_str(): opts['proxy'] = get_ytdlp_proxy_str()
    try:
        with yt_dlp.YoutubeDL(opts) as ydl: ydl.download([url])
        await callback.message.answer_video(types.FSInputFile(tmpl), supports_streaming=True)
        await msg.delete()
    except Exception as e:
        await msg.edit_text(f"Ошибка: {e}")
    finally:
        if os.path.exists(tmpl): os.remove(tmpl)

@dp.callback_query(F.data == "menu:masslooking")
async def masslook_stub(callback: types.CallbackQuery):
    await callback.answer("Функция в разработке", show_alert=True)

# =========================================================
# ЗАПУСК
# =========================================================
async def main():
    init_db()
    bot_info = await bot.get_me()
    global BOT_USERNAME
    BOT_USERNAME = bot_info.username
    print(f"Бот @{BOT_USERNAME} запущен. Админ: {ADMIN_ID}")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
