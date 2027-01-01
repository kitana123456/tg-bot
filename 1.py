# === ЧАСТЬ 1/4 ===
import asyncio
import html
import json
import os
import re
import random
import shutil
import sqlite3
import time
import urllib.parse
import urllib.request
import aiohttp
import yt_dlp
from aiohttp_socks import ProxyConnector
from datetime import datetime, timedelta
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
    SearchRequest as TgContactsSearchRequest,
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
        ChatAdminRequiredError,
        ChatWriteForbiddenError,
        ChannelPrivateError,
        UserBannedInChannelError,
        MsgIdInvalidError,
    )
except ImportError:
    PhoneCodeInvalidError = Exception
    PhoneCodeExpiredError = Exception
    PasswordHashInvalidError = Exception
    AuthKeyUnregisteredError = Exception
    UserDeactivatedError = Exception
    UserDeactivatedBanError = Exception
    ChatAdminRequiredError = Exception
    ChatWriteForbiddenError = Exception
    ChannelPrivateError = Exception
    UserBannedInChannelError = Exception
    MsgIdInvalidError = Exception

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
    print("[startup] PySocks НЕ УСТАНОВЛЕН")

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

if not BOT_TOKEN or not API_ID or not API_HASH or not ADMIN_ID:
    raise ValueError("Проверьте BOT_TOKEN, API_ID, API_HASH и ADMIN_ID в переменных окружения")

MAX_ACCOUNTS_PER_USER = 50
VK_TOKEN_DEAD_CODES = {4, 5, 10, 15, 17, 18, 27, 28, 29, 1114, 1116, 1117, 3610}

bot_session = AiohttpSession(timeout=3600)

if LOCAL_SERVER_URL:
    if not LOCAL_SERVER_URL.startswith("http"):
        LOCAL_SERVER_URL = f"https://{LOCAL_SERVER_URL}"
    bot_session.api = TelegramAPIServer.from_base(LOCAL_SERVER_URL)

bot = Bot(token=BOT_TOKEN, session=bot_session)
dp = Dispatcher(storage=MemoryStorage())

DB_PATH = os.getenv("DB_PATH", "accounts.db")
TEMP_PHOTOS_DIR = os.getenv("TEMP_PHOTOS_DIR", "temp_photos")
MAILING_MEDIA_DIR = os.getenv("MAILING_MEDIA_DIR", "mailing_media")
BUSINESS_TEMP_DIR = os.getenv("BUSINESS_TEMP_DIR", "business_tmp")

BOT_USERNAME = ""
CAN_CONNECT_TO_BUSINESS: Optional[bool] = None
VK_FIXED_PROXY_URL = None
DEAD_PROXIES_SET = set()
LAST_TG_DL_ERR = ""

if os.path.dirname(DB_PATH):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
os.makedirs(TEMP_PHOTOS_DIR, exist_ok=True)
os.makedirs(MAILING_MEDIA_DIR, exist_ok=True)
os.makedirs(BUSINESS_TEMP_DIR, exist_ok=True)

_youtube_cookies_env = os.getenv("YOUTUBE_COOKIES", "")
if _youtube_cookies_env and not os.path.exists("cookies.txt"):
    try:
        with open("cookies.txt", "w", encoding="utf-8") as f:
            f.write(_youtube_cookies_env)
    except Exception:
        pass

active_mailing_tasks: Dict[int, bool] = {}
paused_mailing_states: Dict[int, dict] = {}
active_inviting_tasks: Dict[str, bool] = {}
paused_inviting_states: Dict[str, dict] = {}
active_comments_tasks: Dict[str, bool] = {}
active_tg_search_tasks: Dict[str, bool] = {}
active_tasks_meta: Dict[str, dict] = {}
temp_auth_clients: Dict[int, dict] = {}
auto_pending_actions: Dict[str, dict] = {}
biz_autoreply_cooldowns: Dict[tuple, float] = {}

# =========================================================
# FSM СОСТОЯНИЯ
# =========================================================

class AddAccountSG(StatesGroup):
    waiting_for_phone = State()
    waiting_for_code = State()
    waiting_for_password = State()

class EditProfileSG(StatesGroup):
    waiting_for_first_name = State()
    waiting_for_username = State()
    waiting_for_bio = State()
    waiting_for_photo = State()

class MailingSG(StatesGroup):
    waiting_for_targets = State()
    waiting_for_text = State()
    waiting_for_media = State()
    waiting_for_schedule = State()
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

class CleanBaseSG(StatesGroup):
    waiting_for_input = State()

class BusinessSettingsSG(StatesGroup):
    waiting_for_autoreply_text = State()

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
    lines = [l for l in _all_proxy_strings() if l not in DEAD_PROXIES_SET]
    if not lines:
        lines = _all_proxy_strings()
    if not lines:
        return None
    random.shuffle(lines)
    for l in lines:
        p = parse_proxy(l)
        if p and proxy_tuple_to_url(p) not in DEAD_PROXIES_SET:
            return p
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
    live_lines = [l for l in lines if l not in DEAD_PROXIES_SET] or lines
    if rotate or VK_FIXED_PROXY_URL is None or VK_FIXED_PROXY_URL in DEAD_PROXIES_SET:
        start_idx = 0
        if VK_FIXED_PROXY_URL:
            for idx, l in enumerate(live_lines):
                p = parse_proxy(l)
                if p and proxy_tuple_to_url(p) == VK_FIXED_PROXY_URL:
                    start_idx = (idx + 1) % len(live_lines)
                    break
        for off in range(len(live_lines)):
            idx = (start_idx + off) % len(live_lines)
            p = parse_proxy(live_lines[idx])
            if p:
                url_p = proxy_tuple_to_url(p)
                if url_p not in DEAD_PROXIES_SET or len(DEAD_PROXIES_SET) >= len(lines):
                    VK_FIXED_PROXY_URL = url_p
                    return VK_FIXED_PROXY_URL
        return None
    return VK_FIXED_PROXY_URL


def get_ytdlp_proxy_str() -> Optional[str]:
    return get_vk_proxy_url()

# =========================================================
# ЗАГРУЗЧИК ФАЙЛОВ TELEGRAM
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
    return "/".join(parts[-2:]) if len(parts) >= 2 else (parts[-1] if parts else "")


async def download_tg_file(
    file_obj: Union[types.Document, types.PhotoSize, types.Video, types.Voice, types.Audio, types.VideoNote, types.Animation, types.Sticker, str],
    destination: str,
) -> bool:
    global LAST_TG_DL_ERR
    LAST_TG_DL_ERR = ""
    errors = []
    file_id = file_obj.file_id if hasattr(file_obj, 'file_id') else str(file_obj)
    is_photo = isinstance(file_obj, types.PhotoSize)
    is_video = isinstance(file_obj, types.Video)
    is_voice = isinstance(file_obj, types.Voice)
    is_audio = isinstance(file_obj, types.Audio)
    is_video_note = isinstance(file_obj, types.VideoNote)
    is_animation = isinstance(file_obj, types.Animation)
    is_sticker = isinstance(file_obj, types.Sticker)

    if not LOCAL_SERVER_URL:
        try:
            await bot.download(file_obj, destination=destination)
            if os.path.exists(destination) and os.path.getsize(destination) > 0:
                return True
        except Exception as e:
            errors.append(f"bot.download: {type(e).__name__}: {e}")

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
                except Exception as e:
                    errors.append(f"copy: {e}")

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
            elif raw_path.lstrip("/"):
                urls_to_try.append(f"{base_url}/file/bot{BOT_TOKEN}/{raw_path.lstrip('/')}")

            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=90)) as sess:
                for u in list(dict.fromkeys(urls_to_try)):
                    try:
                        async with sess.get(u) as resp:
                            if resp.status == 200:
                                data = await resp.read()
                                if data:
                                    with open(destination, "wb") as f:
                                        f.write(data)
                                    return True
                            else:
                                errors.append(f"local HTTP {resp.status}")
                    except Exception as e:
                        errors.append(f"local: {type(e).__name__}: {e}")

        if remote_path and not LOCAL_SERVER_URL:
            official_url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{remote_path}"
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=90)) as sess:
                try:
                    async with sess.get(official_url) as resp:
                        if resp.status == 200:
                            data = await resp.read()
                            if data:
                                with open(destination, "wb") as f:
                                    f.write(data)
                                return True
                        else:
                            errors.append(f"api HTTP {resp.status}")
                except Exception as e:
                    errors.append(f"api: {type(e).__name__}: {e}")
    except Exception as e:
        errors.append(f"get_file: {type(e).__name__}: {e}")

    # Фоллбек через MTProto (для локального Bot API в режиме --local)
    client = None
    should_disconnect = False
    try:
        client, should_disconnect = await get_parser_client(ADMIN_ID)
        if client:
            me = await client.get_me()
            bot_un = BOT_USERNAME or (await bot.get_me()).username
            if me and bot_un:
                target_uid = me.id
                nonce = f"dl_{int(datetime.now().timestamp())}_{random.randint(1000, 9999)}"
                has_caption = not (is_video_note or is_sticker)

                async def _send_to_acc():
                    if is_photo:
                        return await bot.send_photo(target_uid, photo=file_id, caption=nonce, disable_notification=True)
                    if is_video:
                        return await bot.send_video(target_uid, video=file_id, caption=nonce, disable_notification=True)
                    if is_voice:
                        return await bot.send_voice(target_uid, voice=file_id, caption=nonce, disable_notification=True)
                    if is_audio:
                        return await bot.send_audio(target_uid, audio=file_id, caption=nonce, disable_notification=True)
                    if is_animation:
                        return await bot.send_animation(target_uid, animation=file_id, caption=nonce, disable_notification=True)
                    if is_video_note:
                        return await bot.send_video_note(target_uid, video_note=file_id, disable_notification=True)
                    if is_sticker:
                        return await bot.send_sticker(target_uid, sticker=file_id, disable_notification=True)
                    try:
                        return await bot.send_document(target_uid, document=file_id, caption=nonce, disable_notification=True)
                    except TelegramBadRequest:
                        return await bot.send_photo(target_uid, photo=file_id, caption=nonce, disable_notification=True)

                sent_msg = None
                try:
                    sent_msg = await _send_to_acc()
                except Exception:
                    await client.send_message(bot_un, "/start")
                    await asyncio.sleep(0.8)
                    sent_msg = await _send_to_acc()

                if sent_msg:
                    for _ in range(3):
                        await asyncio.sleep(0.7)
                        msgs = await client.get_messages(bot_un, limit=6)
                        for m in msgs:
                            m_txt = (getattr(m, "raw_text", None) or getattr(m, "message", None) or "")
                            matched = (nonce in m_txt) if has_caption else (getattr(m, "media", None) is not None and m.id == sent_msg.message_id)
                            if not matched and not has_caption and getattr(m, "media", None):
                                matched = True
                            if matched and getattr(m, "media", None):
                                dl_path = await client.download_media(m, file=destination)
                                if dl_path and os.path.exists(dl_path) and dl_path != destination:
                                    shutil.move(dl_path, destination)
                                try:
                                    await bot.delete_message(target_uid, sent_msg.message_id)
                                except Exception:
                                    pass
                                if os.path.exists(destination) and os.path.getsize(destination) > 0:
                                    return True
                    try:
                        await bot.delete_message(target_uid, sent_msg.message_id)
                    except Exception:
                        pass
        else:
            errors.append("mtproto_dl: нет рабочего аккаунта в пуле")
    except Exception as e:
        errors.append(f"mtproto_dl: {type(e).__name__}: {e}")
    finally:
        if should_disconnect and client:
            try:
                await client.disconnect()
            except Exception:
                pass

    ok = os.path.exists(destination) and os.path.getsize(destination) > 0
    if not ok:
        LAST_TG_DL_ERR = " | ".join(errors[-3:]) if errors else "файл пуст (0 байт)"
        print(f"[download_tg_file] FAIL: {LAST_TG_DL_ERR}")
    return ok

# =========================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ И РЕЕСТР АКТИВНЫХ ЗАДАЧ
# =========================================================

def register_active_task(task_uid: str, kind: str, owner_id: int, title: str, stop_cb_data: str):
    active_tasks_meta[task_uid] = {
        "uid": task_uid,
        "kind": kind,
        "owner_id": owner_id,
        "title": title,
        "stop_cb": stop_cb_data,
        "started_at": datetime.now().strftime("%H:%M:%S"),
    }


def unregister_active_task(task_uid: str):
    active_tasks_meta.pop(task_uid, None)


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
    ff_ok = bool(_FFMPEG_BIN and (os.path.exists(_FFMPEG_BIN) or shutil.which("ffmpeg")))
    fp_ok = bool(_FFPROBE_BIN and (os.path.exists(_FFPROBE_BIN) or shutil.which("ffprobe")))
    biz_status = "ВКЛ" if CAN_CONNECT_TO_BUSINESS else ("ВЫКЛ" if CAN_CONNECT_TO_BUSINESS is False else "неизвестно")
    lines = [
        "<b>Старт бота</b>",
        f"Бот: @{html.escape(BOT_USERNAME or '-')}",
        f"Бизнес-режим (Business Mode): <b>{biz_status}</b>",
        f"Прокси: <code>{html.escape(proxy_url or 'нет')}</code>",
        f"ffmpeg/ffprobe: {'OK' if ff_ok else 'НЕТ'} / {'OK' if fp_ok else 'НЕТ'}",
        f"cookies.txt: {'OK' if os.path.exists('cookies.txt') else 'НЕТ'} | POT: {'OK' if POT_PROVIDER_URL else 'НЕТ'}",
        f"VK_TOKEN: {'OK' if bool(VK_TOKEN) else 'НЕТ'} | VK_COOKIES: {'OK' if bool(get_vk_cookies_raw()) else 'НЕТ'}",
    ]
    try:
        await bot.send_message(ADMIN_ID, "\n".join(lines), parse_mode="HTML")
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
                f"<b>{html.escape(action or 'Событие')}</b>",
                f"Кто: {actor_lbl}",
            ]
            if target:
                lines.append(f"Цель: <code>{html.escape(str(target))}</code>")
            if account_label:
                acc_str = html.escape(str(account_label))
                if acc_id is not None:
                    acc_str += f" (ID:{acc_id})"
                lines.append(f"Аккаунт: {acc_str}")
            if details:
                lines.append(f"Детали: {html.escape(str(details))}")
            text = "\n".join(lines)
        await bot.send_message(ADMIN_ID, text, reply_markup=reply_markup, parse_mode="HTML", disable_web_page_preview=True)
    except Exception as e:
        print(f"[notify_admin] error: {e}")


def apply_spintax(text: str) -> str:
    pattern = r'\{([^{}]+)\}'
    while re.search(pattern, text):
        text = re.sub(pattern, lambda m: random.choice(m.group(1).split('|')), text)
    return text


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


def _clean_tg_target_line(raw_line: str) -> str:
    s = (raw_line or "").strip()
    if not s:
        return ""
    s = s.split("|")[0].strip()
    s = re.sub(r'\s+\[PRO\]\s*$', '', s, flags=re.IGNORECASE).strip()
    if not s:
        return ""
    if s.lower().startswith("id:"):
        m_id = re.match(r'^(id:\d+)', s, re.IGNORECASE)
        return f"ID:{m_id.group(1)[3:]}" if m_id else s.split()[0]
    return s.split()[0]


def _format_tg_err_reason(e: Exception) -> str:
    msg = str(e) or type(e).__name__
    low = msg.lower()
    if isinstance(e, (InviteHashInvalidError, InviteHashExpiredError)):
        return "недействительная или истекшая инвайт-ссылка"
    if isinstance(e, PeerFloodError) or "peerflood" in low:
        return "спамблок на аккаунте (PeerFlood)"
    if isinstance(e, FloodWaitError) or "flood" in low:
        sec = getattr(e, "seconds", None)
        return f"FloodWait {sec} сек" if sec else "ограничение флуда Telegram"
    if isinstance(e, ChatAdminRequiredError) or "chat_admin_required" in low:
        return "нет прав администратора в чате/канале"
    if isinstance(e, ChatWriteForbiddenError) or "chat_write_forbidden" in low:
        return "запрещено писать/добавлять без вступления"
    if isinstance(e, ChannelPrivateError) or "channel is private" in low:
        return "приватный канал или аккаунт заблокирован в нём"
    if isinstance(e, UserBannedInChannelError):
        return "аккаунт заблокирован в этом чате"
    if isinstance(e, MsgIdInvalidError) or "cannot comment" in low or "msg_id_invalid" in low:
        return "комментарии к посту отключены"
    if "no user has" in low or "username not occupied" in low or "cannot find any entity" in low:
        return "канал/пользователь с таким юзернеймом не найден"
    if "nobody" in low or "privacy" in low:
        return "ограничено настройками приватности"
    return f"{type(e).__name__}: {msg[:120]}"


async def fetch_telegram_login_code(client: TelegramClient) -> Optional[tuple[str, str]]:
    try:
        msgs = await client.get_messages(777000, limit=3)
        for m in msgs:
            if not m or not m.text:
                continue
            match = re.search(r'\b(\d{5,6})\b', m.text)
            if match:
                msg_time = m.date.timestamp() if m.date else 0
                if (datetime.now().timestamp() - msg_time) < 300:
                    return match.group(1), m.text
        return None
    except Exception:
        return None

# =========================================================
# БАЗА ДАННЫХ (ОСНОВНАЯ + БИЗНЕС-АУДИТ)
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
                auto_rotate INTEGER DEFAULT 0,
                mail_mode TEXT DEFAULT 'dm'
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS mailing_sent_log (
                mode TEXT NOT NULL,
                target_key TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (mode, target_key)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS invited_history (
                chat_key TEXT NOT NULL,
                user_key TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (chat_key, user_key)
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

        cursor.execute("PRAGMA table_info(mailings)")
        mail_cols = [c[1] for c in cursor.fetchall()]
        if 'mail_mode' not in mail_cols:
            cursor.execute("ALTER TABLE mailings ADD COLUMN mail_mode TEXT DEFAULT 'dm'")

        conn.commit()


def init_business_db():
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS business_connections (
                conn_id TEXT PRIMARY KEY,
                owner_id INTEGER NOT NULL,
                user_chat_id INTEGER,
                is_enabled INTEGER DEFAULT 1,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS business_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conn_id TEXT,
                chat_id INTEGER,
                message_id INTEGER,
                sender_id INTEGER,
                sender_name TEXT,
                sender_username TEXT,
                chat_title TEXT,
                text TEXT,
                media_type TEXT,
                media_file_id TEXT,
                media_path TEXT,
                date INTEGER,
                edit_date INTEGER,
                deleted INTEGER DEFAULT 0,
                UNIQUE(conn_id, chat_id, message_id)
            )
        """)
        cursor.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='business_messages'")
        row = cursor.fetchone()
        if row and row[0] and "UNIQUE(chat_id, message_id)" in row[0].replace(" ", "").replace("UNIQUE(chat_id,message_id)", "UNIQUE(chat_id, message_id)"):
            try:
                cursor.execute("ALTER TABLE business_messages RENAME TO business_messages_old")
                cursor.execute("""
                    CREATE TABLE business_messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        conn_id TEXT,
                        chat_id INTEGER,
                        message_id INTEGER,
                        sender_id INTEGER,
                        sender_name TEXT,
                        sender_username TEXT,
                        chat_title TEXT,
                        text TEXT,
                        media_type TEXT,
                        media_file_id TEXT,
                        media_path TEXT,
                        date INTEGER,
                        edit_date INTEGER,
                        deleted INTEGER DEFAULT 0,
                        UNIQUE(conn_id, chat_id, message_id)
                    )
                """)
                cursor.execute("""
                    INSERT OR IGNORE INTO business_messages
                    (id, conn_id, chat_id, message_id, sender_id, sender_name, sender_username,
                     chat_title, text, media_type, media_file_id, media_path, date, edit_date, deleted)
                    SELECT id, COALESCE(conn_id, ''), chat_id, message_id, sender_id, sender_name, sender_username,
                           chat_title, text, media_type, media_file_id, media_path, date, edit_date, deleted
                    FROM business_messages_old
                """)
                cursor.execute("DROP TABLE business_messages_old")
            except Exception as mig_err:
                print(f"[init_business_db] migration warning: {mig_err}")
        conn.commit()


def save_business_connection(conn_id: str, owner_id: int, user_chat_id: Optional[int], is_enabled: bool):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO business_connections (conn_id, owner_id, user_chat_id, is_enabled)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(conn_id) DO UPDATE SET
                owner_id = excluded.owner_id,
                user_chat_id = excluded.user_chat_id,
                is_enabled = excluded.is_enabled,
                updated_at = CURRENT_TIMESTAMP
        """, (conn_id, owner_id, user_chat_id, 1 if is_enabled else 0))
        conn.commit()


def get_owner_by_connection(conn_id: str) -> Optional[int]:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT owner_id FROM business_connections WHERE conn_id = ?", (conn_id,))
        row = cursor.fetchone()
        return row[0] if row else None


def save_business_message(conn_id, chat_id, message_id, sender_id, sender_name, sender_username,
                          chat_title, text, media_type, media_file_id, media_path, date):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO business_messages
                (conn_id, chat_id, message_id, sender_id, sender_name, sender_username,
                 chat_title, text, media_type, media_file_id, media_path, date)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(conn_id, chat_id, message_id) DO UPDATE SET
                text = excluded.text,
                media_type = excluded.media_type,
                media_file_id = excluded.media_file_id,
                media_path = COALESCE(excluded.media_path, business_messages.media_path)
        """, (conn_id or "", chat_id, message_id, sender_id, sender_name, sender_username,
              chat_title, text, media_type, media_file_id, media_path, date))
        conn.commit()


def get_business_message(conn_id: str, chat_id: int, message_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, conn_id, chat_id, message_id, sender_id, sender_name, sender_username,
                   chat_title, text, media_type, media_file_id, media_path
            FROM business_messages
            WHERE conn_id = ? AND chat_id = ? AND message_id = ?
        """, (conn_id or "", chat_id, message_id))
        row = cursor.fetchone()
        if row:
            return row
        cursor.execute("""
            SELECT id, conn_id, chat_id, message_id, sender_id, sender_name, sender_username,
                   chat_title, text, media_type, media_file_id, media_path
            FROM business_messages
            WHERE chat_id = ? AND message_id = ?
            ORDER BY id DESC LIMIT 1
        """, (chat_id, message_id))
        return cursor.fetchone()


def update_business_message_edit(conn_id: str, chat_id: int, message_id: int, new_text: str, edit_date: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            UPDATE business_messages SET text = ?, edit_date = ?
            WHERE conn_id = ? AND chat_id = ? AND message_id = ?
        """, (new_text, edit_date, conn_id or "", chat_id, message_id))
        conn.commit()


def update_business_message_media_path(conn_id: str, chat_id: int, message_id: int, media_path: str):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE business_messages SET media_path = ? WHERE conn_id = ? AND chat_id = ? AND message_id = ?",
            (media_path, conn_id or "", chat_id, message_id),
        )
        conn.commit()


def mark_business_message_deleted(conn_id: str, chat_id: int, message_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE business_messages SET deleted = 1 WHERE conn_id = ? AND chat_id = ? AND message_id = ?",
            (conn_id or "", chat_id, message_id),
        )
        conn.commit()


def get_business_chats_summary(limit: int = 25):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT chat_id, MAX(chat_title) as title, COUNT(*) as msg_cnt,
                   SUM(CASE WHEN deleted = 1 THEN 1 ELSE 0 END) as del_cnt,
                   MAX(date) as last_dt
            FROM business_messages
            GROUP BY chat_id
            ORDER BY last_dt DESC
            LIMIT ?
        """, (limit,))
        return cursor.fetchall()


def get_business_chat_history(chat_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT date, sender_name, sender_username, text, media_type, edit_date, deleted, chat_title
            FROM business_messages
            WHERE chat_id = ?
            ORDER BY date ASC, id ASC
        """, (chat_id,))
        return cursor.fetchall()


async def resolve_owner_id(conn_id: str) -> Optional[int]:
    owner_id = get_owner_by_connection(conn_id)
    if owner_id:
        return owner_id
    try:
        con = await bot.get_business_connection(conn_id)
        save_business_connection(con.id, con.user.id, con.user_chat_id, con.is_enabled)
        return con.user.id
    except Exception as e:
        print(f"[business] conn lookup failed: {type(e).__name__}: {e}")
    return ADMIN_ID or None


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


def is_target_already_sent(mode: str, target_key: str) -> bool:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT 1 FROM mailing_sent_log WHERE mode = ? AND target_key = ?", (mode, target_key.lower()))
        return cursor.fetchone() is not None


def mark_target_sent(mode: str, target_key: str):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("INSERT OR IGNORE INTO mailing_sent_log (mode, target_key) VALUES (?, ?)", (mode, target_key.lower()))
        conn.commit()


def get_invited_users_for_chat(chat_key: str) -> set:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT user_key FROM invited_history WHERE chat_key = ?", (chat_key.lower(),))
        return {r[0] for r in cursor.fetchall()}


def mark_invited_user(chat_key: str, user_key: str):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("INSERT OR IGNORE INTO invited_history (chat_key, user_key) VALUES (?, ?)", (chat_key.lower(), user_key.lower()))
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
    name_str = f"({full_name} | @{username})" if full_name and username else (f"({full_name})" if full_name else (f"(@{username})" if username else ""))
    prefix = f"{emoji} " if emoji else ""
    return f"{prefix}{phone} {name_str}".strip()


def update_account_status_in_db(acc_id: int, emoji: str):
    if acc_id == 0:
        return
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("UPDATE user_accounts SET status_emoji = ? WHERE id = ?", (emoji, acc_id))
        conn.commit()


def create_mailing_record(user_id: int, account_phone: str, targets: List[str], mail_text: str, media_ids: List[str], auto_rotate: int = 0, mail_mode: str = "dm") -> int:
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO mailings (
                user_id, account_phone, status, total_targets, text_preview,
                targets_json, media_ids_json, mail_text, auto_rotate, mail_mode
            ) VALUES (?, ?, 'running', ?, ?, ?, ?, ?, ?, ?)
        """, (
            user_id, account_phone, len(targets), mail_text[:100],
            json.dumps(targets), json.dumps(media_ids), mail_text, auto_rotate, mail_mode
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
            SELECT id, account_phone, status, total_targets, success_count, failed_count, text_preview, started_at, ended_at, mail_mode
            FROM mailings WHERE user_id = ?
            ORDER BY id DESC LIMIT ?
        """, (user_id, limit))
        return cursor.fetchall()


def get_mailing_by_id(mailing_id: int, user_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, account_phone, status, total_targets, success_count, failed_count, text_preview, started_at, ended_at, targets_json, current_index, media_ids_json, mail_text, auto_rotate, mail_mode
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
                        max_age = 86400 if filename.startswith("mm_") else 3600
                        if now - os.path.getmtime(filepath) > max_age:
                            try:
                                os.remove(filepath)
                            except Exception:
                                pass
            if os.path.exists(MAILING_MEDIA_DIR):
                for filename in os.listdir(MAILING_MEDIA_DIR):
                    filepath = os.path.join(MAILING_MEDIA_DIR, filename)
                    if os.path.isfile(filepath) and now - os.path.getmtime(filepath) > 7 * 86400:
                        try:
                            os.remove(filepath)
                        except Exception:
                            pass
            if os.path.exists(BUSINESS_TEMP_DIR):
                for filename in os.listdir(BUSINESS_TEMP_DIR):
                    filepath = os.path.join(BUSINESS_TEMP_DIR, filename)
                    if os.path.isfile(filepath) and now - os.path.getmtime(filepath) > 14 * 86400:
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
            new_src = "manual" if (existing and existing[3] == "manual" and access_source == "auto") else access_source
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


def add_account_to_db(owner_id: int, phone: str, session_string: str, first_name: str = "", last_name: str = "", username: str = "", is_shared: int = 1):
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO user_accounts (owner_id, phone, session_string, first_name, last_name, username, is_shared) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (owner_id, phone, session_string, first_name or "", last_name or "", username or "", is_shared),
        )
        conn.commit()


def update_account_profile_info(acc_id: int, first_name: str, last_name: str, username: str):
    if acc_id == 0:
        return
    with sqlite3.connect(DB_PATH) as conn:
        cursor = conn.cursor()
        cursor.execute("UPDATE user_accounts SET first_name = ?, last_name = ?, username = ? WHERE id = ?", (first_name or "", last_name or "", username or "", acc_id))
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
        cursor.execute("SELECT id, owner_id, phone, session_string, last_mailed_at, first_name, last_name, username, status_emoji, is_shared FROM user_accounts ORDER BY id DESC")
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
            c = TelegramClient(StringSession(session_str), API_ID, API_HASH, proxy=proxy, timeout=12, connection_retries=1)
            await asyncio.wait_for(c.connect(), timeout=12.0)
            return c
        except Exception:
            pass
    try:
        c = TelegramClient(StringSession(session_str), API_ID, API_HASH, timeout=12, connection_retries=1)
        await asyncio.wait_for(c.connect(), timeout=12.0)
        return c
    except Exception:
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
            if await asyncio.wait_for(c.is_user_authorized(), timeout=8.0):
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
                if await asyncio.wait_for(c.is_user_authorized(), timeout=8.0):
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
            if await asyncio.wait_for(c.is_user_authorized(), timeout=8.0):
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
# === КОНЕЦ ЧАСТИ 1/4 ===
# === ЧАСТЬ 2/4 ===
# =========================================================
# ДОСТУП, ГЛАВНОЕ МЕНЮ, ЗАДАЧИ, ОЧИСТКА БАЗЫ И АККАУНТЫ
# =========================================================

def get_main_menu_kb(user_id: int) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="Собрать комментарии", callback_data="menu:comments")],
        [InlineKeyboardButton(text="Парсинг VK", callback_data="menu:vk_parse"), InlineKeyboardButton(text="Поиск каналов и чатов", callback_data="menu:tg_search")],
        [InlineKeyboardButton(text="Поиск по номерам", callback_data="menu:phones"), InlineKeyboardButton(text="Инвайтинг", callback_data="menu:inviting")],
        [InlineKeyboardButton(text="Масслукинг", callback_data="menu:masslooking"), InlineKeyboardButton(text="Мои аккаунты", callback_data="menu:accounts")],
        [InlineKeyboardButton(text="Рассылка", callback_data="menu:mailing"), InlineKeyboardButton(text="Очистка базы (.txt)", callback_data="menu:clean_base")],
        [InlineKeyboardButton(text="Активные задачи", callback_data="menu:tasks")],
    ]
    if user_id == ADMIN_ID:
        rows.append([InlineKeyboardButton(text="Админ-панель", callback_data="menu:admin")])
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
        if isinstance(event, types.CallbackQuery):
            await event.answer("Доступ заблокирован", show_alert=True)
        else:
            await event.answer("Доступ заблокирован администратором.")
        return False
    if count_user_accounts(user.id) > 0:
        set_user_access_status(user.id, "approved", user.username, user.first_name, user.last_name, access_source="auto")
        return True

    text = "Нет доступа. Добавьте аккаунт или запросите доступ."
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Добавить аккаунт", callback_data="acc:add")],
        [InlineKeyboardButton(text="Запросить доступ", callback_data="req_access")],
    ])
    if isinstance(event, types.CallbackQuery):
        await event.message.answer(text, reply_markup=kb)
    else:
        await event.answer(text, reply_markup=kb)
    return False


@dp.message(CommandStart())
async def cmd_start(message: types.Message, state: FSMContext):
    await state.clear()
    sync_tg_user_meta(message.from_user)
    if not await check_access(message):
        return
    await message.answer("<b>Меню</b>", reply_markup=get_main_menu_kb(message.from_user.id), parse_mode="HTML")


@dp.message(Command("menu"))
async def cmd_menu(message: types.Message, state: FSMContext):
    await cmd_start(message, state)


@dp.callback_query(F.data == "menu:close")
async def callback_close(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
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
    await callback.message.answer("<b>Меню</b>", reply_markup=get_main_menu_kb(callback.from_user.id), parse_mode="HTML")


@dp.callback_query(F.data == "req_access")
async def callback_req_access(callback: types.CallbackQuery):
    u = callback.from_user
    if get_user_access_status(u.id) == "blocked":
        await callback.answer("Заблокирован", show_alert=True)
        return
    set_user_access_status(u.id, "pending", u.username, u.first_name, u.last_name, access_source="manual")
    await callback.answer("Запрос отправлен", show_alert=True)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Одобрить", callback_data=f"adm_appr:{u.id}")],
        [InlineKeyboardButton(text="Заблокировать", callback_data=f"adm_block:{u.id}")],
    ])
    await notify_admin(f"Запрос доступа: {format_tg_user_label(u)}", reply_markup=kb)

# =========================================================
# МЕНЕДЖЕР АКТИВНЫХ ЗАДАЧ
# =========================================================

def _render_active_tasks_view(viewer_id: int) -> tuple[str, InlineKeyboardMarkup]:
    items = []
    for uid, meta in list(active_tasks_meta.items()):
        if viewer_id == ADMIN_ID or meta.get("owner_id") == viewer_id:
            items.append((uid, meta))

    lines = [f"<b>Активные задачи ({len(items)})</b>\n"]
    buttons = []
    if not items:
        lines.append("Сейчас нет выполняющихся фоновых задач.")
    else:
        for uid, meta in items[:20]:
            st_mark = " [стоп...]" if meta.get("cancelled") else ""
            lines.append(f"• [{meta['started_at']}] <b>{html.escape(meta['kind'])}</b>: {html.escape(meta['title'][:45])}{st_mark}")
            buttons.append([InlineKeyboardButton(text=f"Стоп: {meta['kind']} ({meta['started_at']})", callback_data=f"task_stop:{uid}")])

    buttons.append([InlineKeyboardButton(text="Обновить", callback_data="menu:tasks_refresh")])
    buttons.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


@dp.callback_query(F.data.in_({"menu:tasks", "menu:tasks_refresh"}))
async def show_active_tasks_menu(callback: types.CallbackQuery):
    if not await check_access(callback):
        return
    await callback.answer()
    text, kb = _render_active_tasks_view(callback.from_user.id)
    if callback.data == "menu:tasks_refresh":
        await safe_edit_text(callback.message, text, reply_markup=kb)
    else:
        await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("task_stop:"))
async def stop_task_from_manager(callback: types.CallbackQuery):
    if not await check_access(callback):
        return
    task_uid = callback.data.split(":", 1)[1]
    meta = active_tasks_meta.get(task_uid)
    if not meta:
        await callback.answer("Задача уже завершена", show_alert=True)
    elif callback.from_user.id != ADMIN_ID and meta.get("owner_id") != callback.from_user.id:
        await callback.answer("Нет доступа", show_alert=True)
        return
    else:
        meta["cancelled"] = True
        if task_uid.startswith("mail:"):
            try:
                active_mailing_tasks[int(task_uid.split(":", 1)[1])] = False
            except Exception:
                pass
        elif task_uid.startswith("inv:"):
            active_inviting_tasks[task_uid.split(":", 1)[1]] = False
        elif task_uid.startswith("cm:"):
            active_comments_tasks[task_uid.split(":", 1)[1]] = False
        elif task_uid.startswith("tgs:"):
            active_tg_search_tasks[task_uid.split(":", 1)[1]] = False
        await callback.answer("Сигнал остановки отправлен")
    text, kb = _render_active_tasks_view(callback.from_user.id)
    await safe_edit_text(callback.message, text, reply_markup=kb)

# =========================================================
# ОЧИСТКА И КОНВЕРТАЦИЯ .TXT-БАЗ
# =========================================================

def _clean_tg_base_content(raw_text: str) -> tuple[List[str], dict]:
    cleaned: List[str] = []
    seen = set()
    total_lines = 0
    bots_skipped = 0
    dups_skipped = 0
    invalid_skipped = 0

    for line in (raw_text or "").splitlines():
        s_orig = line.strip()
        if not s_orig:
            continue
        total_lines += 1
        token = _clean_tg_target_line(s_orig)
        if not token:
            invalid_skipped += 1
            continue
        if token.lower().startswith("id:"):
            key = token.lower()
            if key in seen:
                dups_skipped += 1
                continue
            seen.add(key)
            cleaned.append(token)
            continue

        if "t.me/+" in token.lower() or "joinchat/" in token.lower():
            invalid_skipped += 1
            continue

        slug = re.sub(r'^https?://(www\.)?(t\.me|telegram\.me|telegram\.dog)/', '', token, flags=re.IGNORECASE)
        slug = re.sub(r'^(t\.me|telegram\.me|telegram\.dog)/', '', slug, flags=re.IGNORECASE)
        slug = slug.split("/")[0].split("?")[0].lstrip("@").strip()
        if not slug or not re.match(r'^[a-zA-Z0-9_]{4,32}$', slug):
            invalid_skipped += 1
            continue
        if slug.lower().endswith("bot"):
            bots_skipped += 1
            continue
        out_val = f"@{slug}"
        key = out_val.lower()
        if key in seen:
            dups_skipped += 1
            continue
        seen.add(key)
        cleaned.append(out_val)

    stats = {
        "total": total_lines,
        "clean": len(cleaned),
        "bots": bots_skipped,
        "dups": dups_skipped,
        "invalid": invalid_skipped,
    }
    return cleaned, stats


@dp.callback_query(F.data == "menu:clean_base")
async def start_clean_base_menu(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return
    await state.set_state(CleanBaseSG.waiting_for_input)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>Очистка базы (.txt)</b>\n\n"
        "Отправьте список или .txt файл (уберу дубли, ботов, пометки [PRO] и лишние столбцы):",
        reply_markup=kb,
        parse_mode="HTML",
    )


@dp.message(CleanBaseSG.waiting_for_input, F.text | F.document)
async def process_clean_base_input(message: types.Message, state: FSMContext):
    if not await check_access(message):
        await state.clear()
        return
    raw_text = ""
    if message.document:
        if not (message.document.file_name and message.document.file_name.lower().endswith((".txt", ".csv"))):
            await message.answer("Отправьте .txt файл.")
            return
        fp = os.path.join(TEMP_PHOTOS_DIR, f"clean_in_{message.from_user.id}.txt")
        if not await download_tg_file(message.document, destination=fp):
            await message.answer(f"Причина: {html.escape(LAST_TG_DL_ERR or 'не удалось загрузить файл из Telegram')}", parse_mode="HTML")
            return
        try:
            with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                raw_text = f.read()
        finally:
            if os.path.exists(fp):
                os.remove(fp)
    elif message.text:
        raw_text = message.text

    await state.clear()
    cleaned, st = _clean_tg_base_content(raw_text)
    if not cleaned:
        await message.answer("Причина: валидных @username или ID не найдено.")
        return

    doc = BufferedInputFile("\n".join(cleaned).encode("utf-8"), filename=f"clean_base_{message.from_user.id}.txt")
    await message.answer_document(
        doc,
        caption=(
            f"Готово: <b>{st['clean']}</b> чистых строк\n"
            f"Было: {st['total']} | Дублей: {st['dups']} | Ботов: {st['bots']} | Прочего: {st['invalid']}"
        ),
        parse_mode="HTML",
    )

# =========================================================
# МОИ АККАУНТЫ
# =========================================================

def _render_accounts_menu(user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    accs = get_user_accounts(user_id)
    buttons = []
    lines = ["<b>Мои аккаунты</b>\n"]
    if not accs:
        lines.append("Нет добавленных аккаунтов.")
    else:
        for a in accs[:30]:
            a_id, phone, _, _, fn, ln, un, em, is_sh, _ = a
            lbl = format_account_display_name(phone, fn, ln, un, em)
            lines.append(f"• {html.escape(lbl)} [{'Пул' if is_sh else 'Личный'}]")
            buttons.append([InlineKeyboardButton(text=f"{em} {phone}", callback_data=f"acc_card:{a_id}")])
    if len(accs) < MAX_ACCOUNTS_PER_USER or user_id == ADMIN_ID:
        buttons.append([InlineKeyboardButton(text="Добавить аккаунт", callback_data="acc:add")])
    buttons.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


@dp.callback_query(F.data == "menu:accounts")
async def show_accounts_menu(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    text, kb = _render_accounts_menu(callback.from_user.id)
    await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data == "acc:list_refresh")
async def refresh_accounts_menu(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    text, kb = _render_accounts_menu(callback.from_user.id)
    await safe_edit_text(callback.message, text, reply_markup=kb)


@dp.callback_query(F.data == "acc:add")
async def start_add_account(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    if callback.from_user.id != ADMIN_ID and count_user_accounts(callback.from_user.id) >= MAX_ACCOUNTS_PER_USER:
        await callback.message.answer(f"Лимит аккаунтов: {MAX_ACCOUNTS_PER_USER}.")
        return
    old = temp_auth_clients.pop(callback.from_user.id, None)
    if old and old.get("client"):
        try:
            await old["client"].disconnect()
        except Exception:
            pass
    await state.set_state(AddAccountSG.waiting_for_phone)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer("Номер телефона (например +79123456789):", reply_markup=kb)


@dp.message(AddAccountSG.waiting_for_phone, F.text)
async def process_account_phone(message: types.Message, state: FSMContext):
    phone_clean = normalize_phone_number(message.text.strip())
    if not phone_clean:
        await message.answer("Неверный номер. Введите снова:")
        return
    proxy = get_random_proxy() if _PYSOCKS_AVAILABLE else None
    client = TelegramClient(StringSession(), API_ID, API_HASH, proxy=proxy) if proxy else TelegramClient(StringSession(), API_ID, API_HASH)
    try:
        await client.connect()
        res = await client.send_code_request(f"+{phone_clean}")
        temp_auth_clients[message.from_user.id] = {"client": client, "phone": phone_clean, "phone_code_hash": res.phone_code_hash}
        await state.set_state(AddAccountSG.waiting_for_code)
        await message.answer(f"Код отправлен на +{phone_clean}. Введите код:")
    except Exception as e:
        try:
            await client.disconnect()
        except Exception:
            pass
        await message.answer(f"Причина: {html.escape(str(e))}", parse_mode="HTML")


@dp.message(AddAccountSG.waiting_for_code, F.text)
async def process_account_code(message: types.Message, state: FSMContext):
    data = temp_auth_clients.get(message.from_user.id)
    if not data:
        await state.clear()
        await message.answer("Сессия истекла.")
        return
    client, phone = data["client"], data["phone"]
    code = re.sub(r'[^\d]', '', message.text)
    if not code:
        await message.answer("Введите цифры кода:")
        return
    try:
        await client.sign_in(phone=f"+{phone}", code=code, phone_code_hash=data["phone_code_hash"])
    except SessionPasswordNeededError:
        await state.set_state(AddAccountSG.waiting_for_password)
        await message.answer("Введите пароль 2FA:")
        return
    except (PhoneCodeInvalidError, PhoneCodeExpiredError) as e:
        await message.answer(f"Причина: {type(e).__name__}. Введите код заново:")
        return
    except Exception as e:
        await message.answer(f"Причина: {html.escape(str(e))}", parse_mode="HTML")
        return
    await _finalize_added_account(message, state, client, phone)


@dp.message(AddAccountSG.waiting_for_password, F.text)
async def process_account_password(message: types.Message, state: FSMContext):
    data = temp_auth_clients.get(message.from_user.id)
    if not data:
        await state.clear()
        await message.answer("Сессия истекла.")
        return
    client, phone = data["client"], data["phone"]
    try:
        await client.sign_in(password=message.text.strip())
    except PasswordHashInvalidError:
        await message.answer("Неверный пароль 2FA. Введите снова:")
        return
    except Exception as e:
        await message.answer(f"Причина: {html.escape(str(e))}", parse_mode="HTML")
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
                message.from_user.id, "approved",
                message.from_user.username, message.from_user.first_name, message.from_user.last_name,
                access_source="auto",
            )
        await notify_admin(message.from_user, "Добавлен аккаунт", target=f"+{phone}", details=f"{fn} {ln} (@{un or '-'})")
        await message.answer(
            f"Аккаунт <b>+{phone}</b> добавлен.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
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
        await safe_edit_text(callback.message, "Аккаунт не найден.")
        return
    _, owner_id, phone, _, last_used, fn, ln, un, em, is_sh = acc
    if owner_id != callback.from_user.id and callback.from_user.id != ADMIN_ID:
        return
    text = (
        f"<b>Аккаунт +{phone}</b>\n\n"
        f"Имя: {html.escape(fn or '-')} {html.escape(ln or '')}\n"
        f"Username: @{html.escape(un or '-')}\n"
        f"Статус: {em} | Пул: {'Да' if is_sh else 'Нет'}\n"
        f"Использован: {format_datetime(last_used)}"
    )
    buttons = [
        [InlineKeyboardButton(text="Код из 777000", callback_data=f"acc_code:{acc_id}")],
        [
            InlineKeyboardButton(text="Имя", callback_data=f"acc_edit_fn:{acc_id}"),
            InlineKeyboardButton(text="Юзернейм", callback_data=f"acc_edit_un:{acc_id}"),
        ],
        [
            InlineKeyboardButton(text="Био", callback_data=f"acc_edit_bio:{acc_id}"),
            InlineKeyboardButton(text="Аватарка", callback_data=f"acc_edit_photo:{acc_id}"),
        ],
        [InlineKeyboardButton(text="Удалить", callback_data=f"acc_del:{acc_id}")],
        [InlineKeyboardButton(text="Назад", callback_data="acc:list_refresh")],
    ]
    await safe_edit_text(callback.message, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@dp.callback_query(F.data.startswith("acc_code:"))
async def get_777000_code_callback(callback: types.CallbackQuery):
    acc_id = int(callback.data.split(":")[1])
    acc = get_account_by_id(acc_id)
    if not acc:
        await callback.answer("Не найден", show_alert=True)
        return
    client = await _connect_telethon_with_fallback(acc[3])
    if not client:
        await callback.answer("Ошибка подключения", show_alert=True)
        return
    try:
        res = await fetch_telegram_login_code(client)
        if res:
            code, raw_txt = res
            await callback.message.answer(f"Код: <code>{code}</code>\n\n{html.escape(raw_txt)}", parse_mode="HTML")
            await callback.answer()
        else:
            await callback.answer("Кодов за последние 5 мин нет", show_alert=True)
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
        await callback.message.answer("Введите имя (или Имя | Фамилия):")
    elif action == "acc_edit_un":
        await state.set_state(EditProfileSG.waiting_for_username)
        await callback.message.answer("Введите username (без @):")
    elif action == "acc_edit_bio":
        await state.set_state(EditProfileSG.waiting_for_bio)
        await callback.message.answer("Введите Био (до 70 символов):")
    elif action == "acc_edit_photo":
        await state.set_state(EditProfileSG.waiting_for_photo)
        await callback.message.answer("Отправьте фото:")


@dp.message(EditProfileSG.waiting_for_first_name, F.text)
async def apply_edit_name(message: types.Message, state: FSMContext):
    data = await state.get_data()
    acc = get_account_by_id(data["edit_acc_id"])
    await state.clear()
    if not acc:
        return
    parts = [p.strip() for p in message.text.split("|", 1)]
    fn, ln = parts[0], (parts[1] if len(parts) > 1 else "")
    client = await _connect_telethon_with_fallback(acc[3])
    if not client:
        await message.answer("Причина: ошибка подключения к аккаунту.")
        return
    try:
        await client(UpdateProfileRequest(first_name=fn, last_name=ln))
        update_account_profile_info(acc[0], fn, ln, acc[7] or "")
        await message.answer("Имя обновлено.")
    except Exception as e:
        await message.answer(f"Причина: {e}")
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
        await message.answer("Причина: ошибка подключения к аккаунту.")
        return
    try:
        await client(UpdateUsernameRequest(username=new_un))
        update_account_profile_info(acc[0], acc[5] or "", acc[6] or "", new_un)
        await message.answer(f"Юзернейм @{html.escape(new_un)} установлен.", parse_mode="HTML")
    except Exception as e:
        await message.answer(f"Причина: {type(e).__name__}")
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
        await message.answer("Причина: ошибка подключения к аккаунту.")
        return
    try:
        await client(UpdateProfileRequest(about=message.text.strip()[:70]))
        await message.answer("Био обновлено.")
    except Exception as e:
        await message.answer(f"Причина: {e}")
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
    if not await download_tg_file(message.photo[-1], destination=tmp_path):
        await message.answer(f"Причина: {html.escape(LAST_TG_DL_ERR or 'не удалось загрузить фото')}")
        return
    client = await _connect_telethon_with_fallback(acc[3])
    if not client:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        await message.answer("Причина: ошибка подключения к аккаунту.")
        return
    try:
        uploaded = await client.upload_file(tmp_path)
        await client(UploadProfilePhotoRequest(file=uploaded))
        await message.answer("Аватарка обновлена.")
    except Exception as e:
        await message.answer(f"Причина: {e}")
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
        await callback.answer("Удалён", show_alert=True)
    await refresh_accounts_menu(callback, state)

# =========================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ КУКОВ VK
# =========================================================

def parse_vk_cookies_any(raw_text: str) -> dict:
    if not raw_text or not raw_text.strip():
        return {}
    s = raw_text.strip()
    if s.startswith("[") or s.startswith("{"):
        try:
            data = json.loads(s)
            if isinstance(data, list):
                out = {}
                for item in data:
                    if isinstance(item, dict) and item.get("name") and "value" in item:
                        out[str(item["name"])] = str(item["value"])
                if out:
                    return out
            elif isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items()}
        except Exception:
            pass
    cookies = {}
    for line in s.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) >= 7:
            cookies[parts[5].strip()] = parts[6].strip()
        elif "=" in line and "\t" not in line:
            for pair in line.split(";"):
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    if k.strip():
                        cookies[k.strip()] = v.strip()
    return cookies


async def _get_vk_web_token_from_cookies(session: aiohttp.ClientSession) -> tuple[Optional[str], str]:
    endpoints = [
        ("POST", "https://login.vk.com/?act=web_token", {"version": "1", "app_id": "6287487"}, "https://vk.com"),
        ("GET", "https://login.vk.com/?act=web_token&app_id=6287487", None, "https://vk.com"),
        ("POST", "https://login.vk.ru/?act=web_token", {"version": "1", "app_id": "6287487"}, "https://vk.ru"),
    ]
    last_err = "не удалось получить web-токен из кук"
    t_out = aiohttp.ClientTimeout(total=15)
    for method, url, data, origin in endpoints:
        try:
            hdrs = {"Origin": origin, "Referer": f"{origin}/"}
            req_cm = session.post(url, data=data, headers=hdrs, timeout=t_out) if method == "POST" else session.get(url, headers=hdrs, timeout=t_out)
            async with req_cm as resp:
                txt = await resp.text()
                if resp.status == 200:
                    try:
                        js = json.loads(txt)
                        tok = (js.get("data") or {}).get("access_token")
                        if tok:
                            return tok, ""
                        err_info = js.get("error_info") or js.get("error_msg") or (js.get("data") or {}).get("error_info")
                        last_err = f"куки не авторизованы ({err_info})" if err_info else f"ответ VK без токена ({js.get('type', 'unknown')})"
                    except Exception:
                        m = re.search(r'"access_token"\s*:\s*"([^"]+)"', txt)
                        if m:
                            return m.group(1), ""
                        last_err = "невалидный ответ при получении токена из кук"
                else:
                    last_err = f"HTTP {resp.status} при проверке кук"
        except Exception as e:
            last_err = f"сеть/прокси ({type(e).__name__}: {e})"
    return None, last_err

# =========================================================
# АДМИН-ПАНЕЛЬ И УПРАВЛЕНИЕ БИЗНЕС-АУДИТОМ
# =========================================================

def _build_admin_main() -> tuple[str, InlineKeyboardMarkup]:
    users = get_all_managed_users_detailed()
    manual_cnt = sum(1 for u in users if u[1] == 'approved' and u[5] == 'manual')
    auto_cnt = sum(1 for u in users if u[1] == 'approved' and u[5] == 'auto')
    pending_cnt = sum(1 for u in users if u[1] in ('pending', 'blocked'))

    all_pool = get_all_shared_accounts_pool()
    shared_cnt = sum(1 for a in all_pool if a[9])
    total_accs = len(all_pool)
    vk_mode = get_bot_setting("vk_mode", "auto")
    biz_mode_str = "ВКЛ" if CAN_CONNECT_TO_BUSINESS else ("ВЫКЛ" if CAN_CONNECT_TO_BUSINESS is False else "-")

    text = (
        "<b>Админ-панель</b>\n\n"
        f"Одобрены вручную: <b>{manual_cnt}</b>\n"
        f"Авто-доступ: <b>{auto_cnt}</b>\n"
        f"Ожидают / Бан: <b>{pending_cnt}</b>\n"
        f"Пул аккаунтов: <b>{shared_cnt}/{total_accs}</b>\n"
        f"Бизнес-режим: <b>{biz_mode_str}</b> | Режим VK: <b>{vk_mode}</b>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"Одобрены вручную ({manual_cnt})", callback_data="admin:users:manual")],
        [InlineKeyboardButton(text=f"Авто-доступ ({auto_cnt})", callback_data="admin:users:auto")],
        [InlineKeyboardButton(text=f"Ожидают / Бан ({pending_cnt})", callback_data="admin:users:pending")],
        [InlineKeyboardButton(text=f"Общий пул ({shared_cnt}/{total_accs})", callback_data="admin:pool")],
        [InlineKeyboardButton(text="Бизнес-аудит и экспорт", callback_data="admin:business")],
        [InlineKeyboardButton(text="Диагностика (Чекеры)", callback_data="admin:diagnostics")],
        [InlineKeyboardButton(text="Настройки VK", callback_data="admin:vk_settings")],
        [InlineKeyboardButton(text="Бэкап БД", callback_data="admin:backup_db")],
        [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")],
    ])
    return text, kb


@dp.callback_query(F.data == "menu:admin")
async def show_admin_panel(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.answer()
    text, kb = _build_admin_main()
    await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data == "admin:back")
async def admin_back_callback(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.answer()
    text, kb = _build_admin_main()
    await safe_edit_text(callback.message, text, reply_markup=kb)


def _render_admin_business_menu() -> tuple[str, InlineKeyboardMarkup]:
    instant = get_bot_setting("biz_instant_media", "1") == "1"
    ar_on = get_bot_setting("biz_autoreply_enabled", "0") == "1"
    ar_txt = get_bot_setting("biz_autoreply_text", "")
    chats = get_business_chats_summary(limit=50)
    biz_status = "ВКЛ" if CAN_CONNECT_TO_BUSINESS else ("ВЫКЛ" if CAN_CONNECT_TO_BUSINESS is False else "неизвестно")

    text = (
        "<b>Бизнес-аудит (Telegram Business)</b>\n\n"
        f"Business Mode бота: <b>{biz_status}</b>\n"
        f"Мгновенная пересылка медиа: <b>{'ВКЛ' if instant else 'ВЫКЛ (тихий режим)'}</b>\n"
        f"Автоответчик: <b>{'ВКЛ' if ar_on else 'ВЫКЛ'}</b>\n"
        f"Текст автоответа: <code>{html.escape(ar_txt[:150]) if ar_txt else 'не задан'}</code>\n"
        f"Чатов в архиве: <b>{len(chats)}</b>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"Мгновенные медиа: {'ВКЛ' if instant else 'ВЫКЛ'}", callback_data="admin:biz_toggle_media")],
        [InlineKeyboardButton(text=f"Автоответчик: {'ВКЛ' if ar_on else 'ВЫКЛ'}", callback_data="admin:biz_toggle_ar")],
        [InlineKeyboardButton(text="Изменить текст автоответа", callback_data="admin:biz_edit_ar")],
        [InlineKeyboardButton(text=f"Экспорт переписок ({len(chats)})", callback_data="admin:biz_chats")],
        [InlineKeyboardButton(text="Назад", callback_data="admin:back")],
    ])
    return text, kb


@dp.callback_query(F.data == "admin:business")
async def show_admin_business_menu(callback: types.CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        return
    await state.clear()
    await callback.answer()
    text, kb = _render_admin_business_menu()
    await safe_edit_text(callback.message, text, reply_markup=kb)


@dp.callback_query(F.data == "admin:biz_toggle_media")
async def toggle_biz_instant_media(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    cur = get_bot_setting("biz_instant_media", "1")
    new_v = "0" if cur == "1" else "1"
    set_bot_setting("biz_instant_media", new_v)
    await callback.answer(f"Мгновенные медиа: {'ВКЛ' if new_v == '1' else 'ВЫКЛ'}")
    text, kb = _render_admin_business_menu()
    await safe_edit_text(callback.message, text, reply_markup=kb)


@dp.callback_query(F.data == "admin:biz_toggle_ar")
async def toggle_biz_autoreply(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    cur = get_bot_setting("biz_autoreply_enabled", "0")
    new_v = "0" if cur == "1" else "1"
    set_bot_setting("biz_autoreply_enabled", new_v)
    await callback.answer(f"Автоответчик: {'ВКЛ' if new_v == '1' else 'ВЫКЛ'}")
    text, kb = _render_admin_business_menu()
    await safe_edit_text(callback.message, text, reply_markup=kb)


@dp.callback_query(F.data == "admin:biz_edit_ar")
async def ask_biz_autoreply_text(callback: types.CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.answer()
    await state.set_state(BusinessSettingsSG.waiting_for_autoreply_text)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Отмена", callback_data="admin:business")]])
    await callback.message.answer("Введите новый текст автоответчика для бизнес-чатов (поддерживается {спинтакс}):", reply_markup=kb)


@dp.message(BusinessSettingsSG.waiting_for_autoreply_text, F.text)
async def save_biz_autoreply_text(message: types.Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        await state.clear()
        return
    set_bot_setting("biz_autoreply_text", message.text.strip())
    await state.clear()
    text, kb = _render_admin_business_menu()
    await message.answer("Текст автоответчика сохранён.\n\n" + text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data == "admin:biz_chats")
async def list_biz_chats_for_export(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.answer()
    chats = get_business_chats_summary(limit=25)
    buttons = []
    if not chats:
        body = "<b>Архив бизнес-переписок</b>\n\nПока нет сохранённых сообщений."
    else:
        body = "<b>Архив бизнес-переписок</b>\nВыберите чат для выгрузки в .txt:"
        for chat_id, title, msg_cnt, del_cnt, _ in chats:
            btn_lbl = f"{(title or str(chat_id))[:32]} ({msg_cnt} | уд:{del_cnt or 0})"
            buttons.append([InlineKeyboardButton(text=btn_lbl, callback_data=f"admin:biz_export:{chat_id}")])
    buttons.append([InlineKeyboardButton(text="Назад", callback_data="admin:business")])
    await safe_edit_text(callback.message, body, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@dp.callback_query(F.data.startswith("admin:biz_export:"))
async def export_biz_chat_txt(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    chat_id = int(callback.data.split(":", 2)[2])
    rows = get_business_chat_history(chat_id)
    if not rows:
        await callback.answer("Сообщений нет", show_alert=True)
        return
    await callback.answer()
    chat_title = rows[-1][7] or str(chat_id)
    lines = [f"Экспорт бизнес-переписки: {chat_title} (chat_id={chat_id})", f"Всего сообщений: {len(rows)}", ""]
    for dt_ts, s_name, s_un, txt, m_type, ed_ts, deleted, _ in rows:
        dt_str = datetime.fromtimestamp(dt_ts).strftime("%d.%m.%Y %H:%M:%S") if dt_ts else "-"
        un_str = f" (@{s_un})" if s_un else ""
        flags = []
        if m_type:
            flags.append(f"медиа:{m_type}")
        if ed_ts:
            flags.append("изменено")
        if deleted:
            flags.append("УДАЛЕНО")
        flag_s = f" [{', '.join(flags)}]" if flags else ""
        lines.append(f"[{dt_str}] {s_name}{un_str}{flag_s}: {txt or '(без текста)'}")

    doc = BufferedInputFile("\n".join(lines).encode("utf-8"), filename=f"biz_chat_{chat_id}.txt")
    await callback.message.answer_document(doc, caption=f"Переписка: {chat_title} ({len(rows)} сообщ.)")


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
        title = "Авто-доступ"
    else:
        filtered = [u for u in users if u[1] in ('pending', 'blocked')]
        title = "Ожидают / Заблокированы"

    for u in filtered:
        uid, status, un, fn, ln, _, acc_cnt = u
        name = " ".join([p for p in [fn, ln] if p]).strip() or f"ID {uid}"
        uname = f"@{un}" if un else "без юза"
        st_mark = "[BAN]" if status == "blocked" else ("[WAIT]" if status == "pending" else "[OK]")
        btn_text = f"{st_mark} {name} ({uname}) | {acc_cnt} акк."
        buttons.append([InlineKeyboardButton(text=btn_text[:60], callback_data=f"adm_user:{uid}")])

    buttons.append([InlineKeyboardButton(text="Назад", callback_data="admin:back")])
    body = f"<b>{title} ({len(filtered)})</b>" if filtered else f"<b>{title}</b>\n\nСписок пуст."
    await safe_edit_text(callback.message, body, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@dp.callback_query(F.data.startswith("adm_user:"))
async def show_admin_user_card(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.answer()
    target_uid = int(callback.data.split(":")[1])
    record = get_managed_user_record(target_uid)
    if not record:
        await safe_edit_text(callback.message, "Пользователь не найден.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Назад", callback_data="admin:back")]]))
        return

    uid, status, un, fn, ln, src, created = record
    accs = get_user_accounts(target_uid)
    acc_lines = "\n".join([f"• +{html.escape(a[1])} ({a[7]}) {'[Пул]' if a[8] else '[Личный]'}" for a in accs]) if accs else "Нет аккаунтов"
    full_name = " ".join([p for p in [fn, ln] if p]).strip() or "Без имени"
    uname_disp = f"@{html.escape(un)}" if un else "нет"

    text = (
        f"<b>Пользователь {uid}</b>\n\n"
        f"Имя: {html.escape(full_name)}\n"
        f"Username: {uname_disp}\n"
        f"Статус: {status.upper()} ({src})\n"
        f"Дата: {format_datetime(created)}\n\n"
        f"<b>Аккаунты ({len(accs)}):</b>\n{acc_lines}"
    )
    buttons = []
    if accs:
        buttons.append([InlineKeyboardButton(text="Сбросить аккаунты", callback_data=f"adm_reset_accs:{uid}")])
    if status == "approved":
        buttons.append([InlineKeyboardButton(text="Заблокировать", callback_data=f"adm_block:{uid}")])
    else:
        buttons.append([InlineKeyboardButton(text="Одобрить", callback_data=f"adm_appr:{uid}")])
    buttons.append([InlineKeyboardButton(text="Назад", callback_data="admin:back")])
    await safe_edit_text(callback.message, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@dp.callback_query(F.data.startswith("adm_reset_accs:"))
async def process_admin_reset_accs(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    target_uid = int(callback.data.split(":")[1])
    cnt = reset_accounts_for_owner(target_uid)
    await callback.answer(f"Удалено: {cnt}", show_alert=True)
    await show_admin_user_card(callback)


@dp.callback_query(F.data.startswith("adm_appr:"))
async def process_admin_approve(callback: types.CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        return
    target_uid = int(callback.data.split(":")[1])
    set_user_access_status(target_uid, "approved", access_source="manual")
    await callback.answer("Одобрен", show_alert=True)
    try:
        await bot.send_message(target_uid, "Доступ одобрен. Нажмите /start")
    except Exception:
        pass
    if get_managed_user_record(target_uid):
        await show_admin_user_card(callback)
    else:
        await admin_back_callback(callback, state)


@dp.callback_query(F.data.startswith("adm_block:"))
async def process_admin_block(callback: types.CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        return
    target_uid = int(callback.data.split(":")[1])
    set_user_access_status(target_uid, "blocked")
    await callback.answer("Заблокирован", show_alert=True)
    if get_managed_user_record(target_uid):
        await show_admin_user_card(callback)
    else:
        await admin_back_callback(callback, state)


@dp.callback_query(F.data == "admin:pool")
async def show_admin_pool(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.answer()
    rows = get_all_shared_accounts_pool()
    buttons = []
    lines = [f"<b>Общий пул ({len(rows)})</b>\n"]
    for r in rows[:35]:
        acc_id, owner_id, phone, _, _, fn, ln, un, em, is_sh = r
        owner_rec = get_managed_user_record(owner_id)
        if owner_id == ADMIN_ID:
            owner_lbl = "Админ"
        elif owner_rec:
            owner_lbl = f"@{owner_rec[2]}" if owner_rec[2] else f"ID:{owner_id}"
        else:
            owner_lbl = f"ID:{owner_id}"
        sh_mark = "[Пул]" if is_sh else "[Скрыт]"
        acc_disp = format_account_display_name(phone, fn, ln, un, em)
        lines.append(f"• {html.escape(acc_disp)} | {html.escape(owner_lbl)} | {sh_mark}")
        buttons.append([InlineKeyboardButton(text=f"{sh_mark} +{phone} ({em})", callback_data=f"adm_tgl_sh:{acc_id}")])

    buttons.append([InlineKeyboardButton(text="Назад", callback_data="admin:back")])
    await safe_edit_text(callback.message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@dp.callback_query(F.data.startswith("adm_tgl_sh:"))
async def toggle_shared_account(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    acc_id = int(callback.data.split(":")[1])
    new_v = toggle_account_shared_flag(acc_id)
    await callback.answer(f"Пул: {'Да' if new_v else 'Нет'}", show_alert=True)
    await show_admin_pool(callback)


@dp.callback_query(F.data == "admin:vk_settings")
async def show_admin_vk_settings(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.answer()
    mode = get_bot_setting("vk_mode", "auto")
    text = (
        "<b>Настройки VK</b>\n\n"
        f"VK_TOKEN: {'OK' if VK_TOKEN else 'НЕТ'}\n"
        f"VK_COOKIES: {'OK' if get_vk_cookies_raw() else 'НЕТ'}\n"
        f"Режим: <b>{mode}</b>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{'[x] ' if mode == 'auto' else ''}Авто (Токен -> Куки)", callback_data="admin:set_vk:auto")],
        [InlineKeyboardButton(text=f"{'[x] ' if mode == 'token' else ''}Только Токен", callback_data="admin:set_vk:token")],
        [InlineKeyboardButton(text=f"{'[x] ' if mode == 'cookies' else ''}Только Куки", callback_data="admin:set_vk:cookies")],
        [InlineKeyboardButton(text="Назад", callback_data="admin:back")],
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
        await callback.answer()
        await callback.message.answer_document(
            types.FSInputFile(DB_PATH, filename=f"backup_{datetime.now().strftime('%Y%m%d_%H%M')}.db"),
        )
    else:
        await callback.answer("БД не найдена", show_alert=True)

# =========================================================
# ДИАГНОСТИКА И ЧЕКЕРЫ (ПРОКСИ, VK ТОКЕН/КУКИ, YOUTUBE, SPAMBOT)
# =========================================================

@dp.callback_query(F.data == "admin:diagnostics")
async def show_admin_diagnostics(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.answer()
    proxies_cnt = len(_all_proxy_strings())
    dead_cnt = len(DEAD_PROXIES_SET)
    biz_status = "ВКЛ" if CAN_CONNECT_TO_BUSINESS else ("ВЫКЛ" if CAN_CONNECT_TO_BUSINESS is False else "-")
    text = (
        "<b>Диагностика и чекеры</b>\n\n"
        f"Бизнес-режим (Business Mode): <b>{biz_status}</b>\n"
        f"Прокси всего: {proxies_cnt} (отсеяно мёртвых: {dead_cnt})"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Проверить прокси", callback_data="admin:check_proxies")],
        [InlineKeyboardButton(text="Проверить VK (Токен и Куки)", callback_data="admin:check_vk")],
        [InlineKeyboardButton(text="Проверить YouTube и сервисы", callback_data="admin:check_yt")],
        [InlineKeyboardButton(text="Проверить пул (@SpamBot)", callback_data="admin:check_pool")],
        [InlineKeyboardButton(text="Сбросить список мёртвых прокси", callback_data="admin:reset_dead_proxies")],
        [InlineKeyboardButton(text="Назад", callback_data="admin:back")],
    ])
    await safe_edit_text(callback.message, text, reply_markup=kb)


@dp.callback_query(F.data == "admin:reset_dead_proxies")
async def admin_reset_dead_proxies(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    DEAD_PROXIES_SET.clear()
    await callback.answer("Список мёртвых прокси очищен", show_alert=True)
    await show_admin_diagnostics(callback)


@dp.callback_query(F.data == "admin:check_proxies")
async def admin_check_proxies(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.answer()
    raw_list = _all_proxy_strings()
    if not raw_list:
        await callback.message.answer("Прокси не заданы.")
        return

    status_msg = await callback.message.answer(f"Проверка прокси (0/{len(raw_list)})...")
    lines = []
    ok_cnt = 0
    err_cnt = 0
    t_out = aiohttp.ClientTimeout(total=8)

    for idx, raw_p in enumerate(raw_list, start=1):
        parsed = parse_proxy(raw_p)
        if not parsed:
            DEAD_PROXIES_SET.add(raw_p)
            err_cnt += 1
            lines.append(f"[ERR] {raw_p[:40]} — неверный формат")
            continue
        p_url = proxy_tuple_to_url(parsed)
        masked = f"{parsed[0]}://{parsed[1]}:{parsed[2]}"
        t0 = time.monotonic()
        try:
            conn = ProxyConnector.from_url(p_url)
            async with aiohttp.ClientSession(connector=conn, timeout=t_out) as sess:
                async with sess.get("https://api.telegram.org") as resp:
                    ms = int((time.monotonic() - t0) * 1000)
                    if resp.status < 500:
                        DEAD_PROXIES_SET.discard(raw_p)
                        DEAD_PROXIES_SET.discard(p_url)
                        ok_cnt += 1
                        lines.append(f"[OK] {masked} — {ms} ms")
                    else:
                        DEAD_PROXIES_SET.add(raw_p)
                        DEAD_PROXIES_SET.add(p_url)
                        err_cnt += 1
                        lines.append(f"[ERR] {masked} — HTTP {resp.status}")
        except Exception as e:
            DEAD_PROXIES_SET.add(raw_p)
            DEAD_PROXIES_SET.add(p_url)
            err_cnt += 1
            lines.append(f"[ERR] {masked} — {type(e).__name__}: {str(e)[:60]}")

        if idx % 5 == 0 or idx == len(raw_list):
            try:
                await safe_edit_text(status_msg, f"Проверка прокси ({idx}/{len(raw_list)})...")
            except Exception:
                pass

    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    header = f"<b>Проверка прокси завершена</b>\nЖивые: <b>{ok_cnt}</b> | Мёртвые: <b>{err_cnt}</b>\n\n"
    esc_lines = [html.escape(l) for l in lines]
    report = header + "\n".join(esc_lines[:40])
    if len(report) > 3800 or len(lines) > 40:
        doc = BufferedInputFile("\n".join(lines).encode("utf-8"), filename="proxies_check.txt")
        await callback.message.answer_document(doc, caption=f"Живые: {ok_cnt} | Мёртвые: {err_cnt}")
        try:
            await status_msg.delete()
        except Exception:
            pass
    else:
        await safe_edit_text(status_msg, report, reply_markup=kb)


@dp.callback_query(F.data == "admin:check_vk")
async def admin_check_vk(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.answer()
    status_msg = await callback.message.answer("Проверка VK_TOKEN и VK_COOKIES...")
    proxy_url = get_vk_proxy_url()
    connector = ProxyConnector.from_url(proxy_url) if proxy_url else aiohttp.TCPConnector(ssl=False)
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"}
    t_out = aiohttp.ClientTimeout(total=12)

    report = ["<b>Проверка VK</b>", f"Прокси: <code>{html.escape(proxy_url or 'нет')}</code>\n"]
    try:
        async with aiohttp.ClientSession(connector=connector, headers=headers, timeout=t_out) as sess:
            if not VK_TOKEN:
                report.append("VK_TOKEN: не задан")
            else:
                try:
                    async with sess.get("https://api.vk.com/method/users.get", params={"user_ids": "1", "access_token": VK_TOKEN, "v": "5.199"}) as resp:
                        js = await resp.json()
                        if "response" in js and js["response"]:
                            report.append("VK_TOKEN: [OK] рабочий")
                        elif "error" in js:
                            err = js["error"]
                            report.append(f"VK_TOKEN: [ERR] код {err.get('error_code')} — {html.escape(str(err.get('error_msg')))}")
                        else:
                            report.append("VK_TOKEN: [ERR] пустой ответ API")
                except Exception as e:
                    report.append(f"VK_TOKEN: [ERR] {type(e).__name__}: {html.escape(str(e)[:80])}")

        raw_cookies = get_vk_cookies_raw()
        if not raw_cookies:
            report.append("VK_COOKIES: не заданы")
        else:
            parsed_c = parse_vk_cookies_any(raw_cookies)
            if not parsed_c:
                report.append("VK_COOKIES: [ERR] не удалось распарсить куки")
            else:
                has_sid = any(k in parsed_c for k in ("remixsid", "remixnsid", "remixstoken"))
                connector2 = ProxyConnector.from_url(proxy_url) if proxy_url else aiohttp.TCPConnector(ssl=False)
                async with aiohttp.ClientSession(connector=connector2, headers=headers, cookies=parsed_c, timeout=t_out) as sess2:
                    tok, err_c = await _get_vk_web_token_from_cookies(sess2)
                    if tok:
                        try:
                            async with sess2.get("https://api.vk.com/method/users.get", params={"user_ids": "1", "access_token": tok, "v": "5.199"}) as r2:
                                js2 = await r2.json()
                                if "response" in js2:
                                    report.append(f"VK_COOKIES: [OK] авторизованы (кук: {len(parsed_c)})")
                                else:
                                    err2 = js2.get("error", {})
                                    report.append(f"VK_COOKIES: [ERR] код {err2.get('error_code')}: {html.escape(str(err2.get('error_msg')))}")
                        except Exception as e:
                            report.append(f"VK_COOKIES: [ERR] {type(e).__name__}")
                    else:
                        sid_note = "" if has_sid else " (нет remixsid/remixnsid)"
                        report.append(f"VK_COOKIES: [ERR] {html.escape(err_c)}{sid_note}")
    except Exception as e:
        report.append(f"Ошибка соединения: {type(e).__name__}: {html.escape(str(e)[:80])}")

    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await safe_edit_text(status_msg, "\n".join(report), reply_markup=kb)


@dp.callback_query(F.data == "admin:check_yt")
async def admin_check_yt_services(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.answer()
    status_msg = await callback.message.answer("Проверка YouTube и сервисов...")
    lines = ["<b>Проверка сервисов</b>\n"]

    if not os.path.exists("cookies.txt"):
        lines.append("YouTube cookies.txt: [ERR] отсутствует")
    else:
        sz = os.path.getsize("cookies.txt")
        try:
            with open("cookies.txt", "r", encoding="utf-8", errors="ignore") as f:
                c_txt = f.read()
            has_auth = any(k in c_txt for k in ("SAPISID", "SID", "LOGIN_INFO", "__Secure-3PAPISID"))
            lines.append(f"YouTube cookies.txt: {'[OK]' if has_auth else '[WARN]'} ({sz} байт)")
        except Exception as e:
            lines.append(f"YouTube cookies.txt: [ERR] {e}")

    if not POT_PROVIDER_URL:
        lines.append("POT_PROVIDER_URL: не задан")
    else:
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=6)) as s:
                async with s.get(POT_PROVIDER_URL) as r:
                    lines.append(f"POT_PROVIDER_URL: [OK] HTTP {r.status}")
        except Exception as e:
            lines.append(f"POT_PROVIDER_URL: [ERR] {type(e).__name__}")

    ff_ok = bool(_FFMPEG_BIN and (os.path.exists(_FFMPEG_BIN) or shutil.which("ffmpeg")))
    fp_ok = bool(_FFPROBE_BIN and (os.path.exists(_FFPROBE_BIN) or shutil.which("ffprobe")))
    lines.append(f"ffmpeg / ffprobe: {'OK' if ff_ok else 'НЕТ'} / {'OK' if fp_ok else 'НЕТ'}")

    if not SYSTEM_SESSION_ENV:
        lines.append("SYSTEM_SESSION: не задан")
    else:
        c = await _connect_telethon_with_fallback(SYSTEM_SESSION_ENV)
        if not c:
            lines.append("SYSTEM_SESSION: [ERR] нет подключения")
        else:
            try:
                auth = await asyncio.wait_for(c.is_user_authorized(), timeout=8.0)
                lines.append(f"SYSTEM_SESSION: {'[OK]' if auth else '[ERR] не авторизован'}")
            except Exception as e:
                lines.append(f"SYSTEM_SESSION: [ERR] {type(e).__name__}")
            finally:
                try:
                    await c.disconnect()
                except Exception:
                    pass

    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await safe_edit_text(status_msg, "\n".join(lines), reply_markup=kb)


@dp.callback_query(F.data == "admin:check_pool")
async def admin_check_pool_health(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    await callback.answer()
    rows = get_all_shared_accounts_pool()
    if not rows:
        await callback.message.answer("В пуле нет аккаунтов.")
        return

    status_msg = await callback.message.answer(f"Проверка аккаунтов пула (0/{len(rows)})...")
    ok_cnt = spam_cnt = err_cnt = 0
    report = []
    for idx, r in enumerate(rows, start=1):
        acc_id, _, phone, sess, _, _, _, _, _, _ = r
        c = await _connect_telethon_with_fallback(sess)
        if not c:
            update_account_status_in_db(acc_id, "[ERR]")
            err_cnt += 1
            report.append(f"[ERR] +{phone} — не удалось подключиться")
            continue
        try:
            if not await asyncio.wait_for(c.is_user_authorized(), timeout=10.0):
                update_account_status_in_db(acc_id, "[ERR]")
                err_cnt += 1
                report.append(f"[ERR] +{phone} — сессия не авторизована")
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
                        spam_info = "ограничения"
            except Exception:
                pass
            update_account_status_in_db(acc_id, status_tag)
            if status_tag == "[OK]":
                ok_cnt += 1
                report.append(f"[OK] +{phone} — {spam_info}")
            else:
                spam_cnt += 1
                report.append(f"[WARN] +{phone} — {spam_info}")
        except Exception as e:
            update_account_status_in_db(acc_id, "[ERR]")
            err_cnt += 1
            report.append(f"[ERR] +{phone} — {type(e).__name__}")
        finally:
            try:
                await c.disconnect()
            except Exception:
                pass
        if idx % 3 == 0 or idx == len(rows):
            try:
                await safe_edit_text(status_msg, f"Проверка аккаунтов пула ({idx}/{len(rows)})...")
            except Exception:
                pass

    text = (
        f"<b>Проверка пула завершена</b>\n"
        f"OK: {ok_cnt} | Спамблок: {spam_cnt} | Ошибка: {err_cnt}\n\n"
        + "\n".join(report[:45])
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await safe_edit_text(status_msg, text, reply_markup=kb)

# =========================================================
# БИЗНЕС-АУДИТ ПЕРЕПИСОК И АВТООТВЕТЧИК (TELEGRAM BUSINESS API)
# =========================================================

@dp.business_connection()
async def on_business_connection(con: types.BusinessConnection):
    save_business_connection(con.id, con.user.id, con.user_chat_id, con.is_enabled)
    print(f"[business] connection: owner={con.user.id}, conn={con.id}, enabled={con.is_enabled}")


@dp.business_message()
async def on_business_message(message: types.Message):
    conn_id = message.business_connection_id
    if not conn_id:
        return
    owner_id = await resolve_owner_id(conn_id)
    if not owner_id:
        return

    chat_id = message.chat.id
    chat_title = message.chat.title or message.chat.first_name or str(chat_id)
    sender = message.from_user
    sender_id = sender.id if sender else 0
    sender_name = sender.full_name if sender else "Неизвестный"
    sender_username = (sender.username or "") if sender else ""

    text = message.text or message.caption or ""
    media_type = None
    media_file_id = None
    file_obj_for_dl = None

    if message.photo:
        media_type = "photo"
        file_obj_for_dl = message.photo[-1]
        media_file_id = file_obj_for_dl.file_id
    elif message.video:
        media_type = "video"
        file_obj_for_dl = message.video
        media_file_id = file_obj_for_dl.file_id
    elif message.document:
        media_type = "document"
        file_obj_for_dl = message.document
        media_file_id = file_obj_for_dl.file_id
    elif message.voice:
        media_type = "voice"
        file_obj_for_dl = message.voice
        media_file_id = file_obj_for_dl.file_id
    elif message.video_note:
        media_type = "video_note"
        file_obj_for_dl = message.video_note
        media_file_id = file_obj_for_dl.file_id
    elif message.animation:
        media_type = "animation"
        file_obj_for_dl = message.animation
        media_file_id = file_obj_for_dl.file_id
    elif message.audio:
        media_type = "audio"
        file_obj_for_dl = message.audio
        media_file_id = file_obj_for_dl.file_id
    elif message.sticker:
        media_type = "sticker"
        file_obj_for_dl = message.sticker
        media_file_id = file_obj_for_dl.file_id
        if not text and getattr(message.sticker, "emoji", None):
            text = f"Стикер {message.sticker.emoji}"

    is_own = bool(sender_id and sender_id == owner_id)

    save_business_message(
        conn_id, chat_id, message.message_id, sender_id, sender_name, sender_username,
        chat_title, text, media_type, media_file_id, None,
        int(message.date.timestamp()) if message.date else 0
    )

    if is_own:
        return

    # Автоответчик в бизнес-чате (с кулдауном 12 часов на чат)
    if get_bot_setting("biz_autoreply_enabled", "0") == "1":
        ar_raw = get_bot_setting("biz_autoreply_text", "").strip()
        if ar_raw:
            now_ts = time.time()
            cd_key = (conn_id, chat_id)
            if now_ts - biz_autoreply_cooldowns.get(cd_key, 0.0) >= 43200.0:
                biz_autoreply_cooldowns[cd_key] = now_ts
                try:
                    await bot.send_message(
                        chat_id=chat_id,
                        text=apply_spintax(ar_raw),
                        business_connection_id=conn_id,
                    )
                except Exception as e:
                    print(f"[business] autoreply failed: {type(e).__name__}: {e}")

    if not file_obj_for_dl:
        return

    ext = {
        "photo": ".jpg", "video": ".mp4", "document": "",
        "voice": ".ogg", "video_note": ".mp4", "animation": ".mp4",
        "audio": ".mp3", "sticker": ".webp",
    }.get(media_type, "")
    if media_type == "document" and getattr(message.document, "file_name", None):
        ext = os.path.splitext(message.document.file_name)[1]
    elif media_type == "audio" and getattr(message.audio, "file_name", None):
        ext = os.path.splitext(message.audio.file_name)[1] or ".mp3"
    elif media_type == "sticker":
        if getattr(message.sticker, "is_video", False):
            ext = ".webm"
        elif getattr(message.sticker, "is_animated", False):
            ext = ".tgs"

    temp_path = os.path.join(BUSINESS_TEMP_DIR, f"{chat_id}_{message.message_id}{ext}")
    try:
        ok = await download_tg_file(file_obj_for_dl, destination=temp_path)
        if not ok:
            return
        update_business_message_media_path(conn_id, chat_id, message.message_id, temp_path)

        if get_bot_setting("biz_instant_media", "1") != "1":
            return

        caption = f"Аудит ({media_type})\nЧат: {chat_title}\nОт: {sender_name}"[:1000]
        f_inp = types.FSInputFile(temp_path)
        if media_type == "photo":
            await bot.send_photo(owner_id, f_inp, caption=caption)
        elif media_type == "video":
            await bot.send_video(owner_id, f_inp, caption=caption)
        elif media_type == "voice":
            await bot.send_voice(owner_id, f_inp, caption=caption)
        elif media_type == "video_note":
            await bot.send_video_note(owner_id, f_inp)
        elif media_type == "animation":
            await bot.send_animation(owner_id, f_inp, caption=caption)
        elif media_type == "audio":
            await bot.send_audio(owner_id, f_inp, caption=caption)
        elif media_type == "sticker":
            await bot.send_message(owner_id, caption)
            await bot.send_sticker(owner_id, f_inp)
        else:
            await bot.send_document(owner_id, f_inp, caption=caption)
    except Exception as e:
        print(f"[business] media save failed: {type(e).__name__}: {e}")


@dp.edited_business_message()
async def on_edited_business_message(message: types.Message):
    conn_id = message.business_connection_id
    if not conn_id:
        return
    owner_id = await resolve_owner_id(conn_id)
    if not owner_id:
        return

    chat_id = message.chat.id
    chat_title = message.chat.title or message.chat.first_name or str(chat_id)
    sender = message.from_user
    sender_name = sender.full_name if sender else "Неизвестный"
    sender_id = sender.id if sender else 0

    old_row = get_business_message(conn_id, chat_id, message.message_id)
    old_text = old_row[8] if old_row else "(не найдено в базе)"
    new_text = message.text or message.caption or "(без текста)"

    update_business_message_edit(
        conn_id, chat_id, message.message_id, new_text,
        int(message.edit_date.timestamp()) if message.edit_date else 0
    )

    if sender_id and sender_id == owner_id:
        return

    if message.photo and old_row:
        temp_path = os.path.join(BUSINESS_TEMP_DIR, f"edit_{chat_id}_{message.message_id}.jpg")
        try:
            if await download_tg_file(message.photo[-1], destination=temp_path):
                await bot.send_photo(
                    owner_id, types.FSInputFile(temp_path),
                    caption=f"Фото изменено\nЧат: {chat_title}\nОт: {sender_name}"[:1000],
                )
        except Exception as e:
            print(f"[business] edit media failed: {e}")
        finally:
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except Exception:
                    pass

    old_disp = (old_text or "(пусто)")[:1500]
    new_disp = (new_text or "(пусто)")[:1500]
    text = (
        f"<b>Сообщение изменено</b>\n\n"
        f"Чат: {html.escape(chat_title)}\n"
        f"От: {html.escape(sender_name)}\n"
        f"ID: <code>{message.message_id}</code>\n\n"
        f"<b>Было:</b>\n<blockquote>{html.escape(old_disp)}</blockquote>\n\n"
        f"<b>Стало:</b>\n<blockquote>{html.escape(new_disp)}</blockquote>"
    )
    try:
        await bot.send_message(owner_id, text, parse_mode="HTML")
    except Exception as e:
        print(f"[business] edit notify failed: {e}")


@dp.deleted_business_messages()
async def on_deleted_business_messages(event: types.BusinessMessagesDeleted):
    conn_id = event.business_connection_id
    if not conn_id:
        return
    owner_id = await resolve_owner_id(conn_id)
    if not owner_id:
        return

    for msg_id in event.message_ids:
        row = get_business_message(conn_id, event.chat.id, msg_id)
        if not row:
            continue
        mark_business_message_deleted(conn_id, event.chat.id, msg_id)
        chat_title = row[7] or str(event.chat.id)
        sender_name = row[5] or "Неизвестный"
        sender_id = row[4] or 0
        text = row[8] or "(без текста)"
        media_type = row[9] or "нет"
        media_path = row[11]

        if sender_id and sender_id == owner_id:
            continue

        notify = (
            f"<b>Сообщение удалено</b>\n\n"
            f"Чат: {html.escape(chat_title)}\n"
            f"От: {html.escape(sender_name)}\n"
            f"ID: <code>{msg_id}</code>\n"
            f"Медиа: {media_type}\n\n"
            f"<b>Содержимое:</b>\n<blockquote>{html.escape(text[:3500])}</blockquote>"
        )
        try:
            await bot.send_message(owner_id, notify, parse_mode="HTML")
            if media_path and os.path.exists(media_path) and os.path.getsize(media_path) > 0:
                f = types.FSInputFile(media_path)
                if media_type == "photo":
                    await bot.send_photo(owner_id, f, caption=f"Удалённое фото\nЧат: {chat_title}"[:1000])
                elif media_type == "video":
                    await bot.send_video(owner_id, f, caption=f"Удалённое видео\nЧат: {chat_title}"[:1000])
                elif media_type == "voice":
                    await bot.send_voice(owner_id, f, caption=f"Удалённое голосовое\nЧат: {chat_title}"[:1000])
                elif media_type == "video_note":
                    await bot.send_video_note(owner_id, f)
                elif media_type == "animation":
                    await bot.send_animation(owner_id, f, caption=f"Удалённый GIF\nЧат: {chat_title}"[:1000])
                elif media_type == "audio":
                    await bot.send_audio(owner_id, f, caption=f"Удалённое аудио\nЧат: {chat_title}"[:1000])
                elif media_type == "sticker":
                    await bot.send_sticker(owner_id, f)
                else:
                    await bot.send_document(owner_id, f, caption=f"Удалённый файл\nЧат: {chat_title}"[:1000])
        except Exception as e:
            print(f"[business] delete notify failed: {type(e).__name__}: {e}")
        await asyncio.sleep(0.1)
# === КОНЕЦ ЧАСТИ 2/4 ===
# === ЧАСТЬ 3/4 ===
# =========================================================
# ПАРСИНГ VK (ВЫКАЧКА ДРУЗЕЙ И ЧЕК ФАЙЛА СПИСКА ПО ОНЛАЙНУ/ЛС)
# =========================================================

_VK_SYSTEM_SLUGS = {
    "friends", "groups", "feed", "im", "music", "audios", "video", "videos",
    "clips", "wall", "photo", "photos", "settings", "apps", "docs", "market",
    "search", "login", "restore", "support", "dev", "about", "terms", "privacy",
    "al_profile.php", "away.php", "share.php", "join", "bookmarks", "notifications",
}


def _vk_surname_stem(surname: str) -> str:
    s = (surname or "").strip().lower()
    suffixes = ['ова', 'ева', 'ина', 'ына', 'ская', 'цкая', 'ая', 'яя', 'ов', 'ев', 'ин', 'ын', 'ский', 'цкий', 'ий', 'ый']
    for suffix in suffixes:
        if s.endswith(suffix) and len(s) > len(suffix) + 2:
            return s[:-len(suffix)]
    return s


def _format_vk_api_error(err: dict) -> str:
    if not isinstance(err, dict):
        return str(err)
    code = err.get("error_code")
    msg = (err.get("error_msg") or "").strip()
    mapping = {
        4: "Неверный формат запроса к VK (код 4)",
        5: "Токен или куки VK невалидны / истекли (код 5)",
        6: "Слишком много запросов в секунду (код 6)",
        9: "Флуд-контроль VK (код 9)",
        10: "Внутренняя ошибка сервера VK (код 10)",
        14: "Требуется капча VK (код 14)",
        15: f"Доступ запрещён ({msg or 'код 15'})",
        17: "Требуется подтверждение аккаунта VK (код 17)",
        18: "Страница удалена или заблокирована (код 18)",
        27: "Авторизация метода недействительна (код 27)",
        28: "Ключ приложения недействителен (код 28)",
        29: "Достигнут дневной лимит запросов метода (код 29)",
        30: "Профиль закрыт настройками приватности (код 30)",
        100: "Объект не найден или неверный ID (код 100)",
        113: "Неверный идентификатор пользователя (код 113)",
        203: "Доступ к сообществу запрещён (код 203)",
        212: "Нет доступа к комментариям/стене (код 212)",
        260: "Доступ к списку участников группы скрыт (код 260)",
    }
    if code in mapping:
        return mapping[code]
    return f"Ошибка VK (код {code}): {msg}" if code is not None else (msg or "Неизвестная ошибка VK")


def _extract_vk_slugs_from_text(raw_text: str) -> List[str]:
    if not raw_text:
        return []
    slugs: List[str] = []
    seen = set()

    def _add(val: str):
        v = val.strip().strip("/").split("?")[0].split("#")[0]
        if not v:
            return
        v_low = v.lower()
        if v_low in _VK_SYSTEM_SLUGS:
            return
        if re.match(r'^(video|clip|wall|photo|album|topic)-?\d+_\d+$', v_low):
            return
        if v_low not in seen:
            seen.add(v_low)
            slugs.append(v)

    for m in re.finditer(r'(?:https?://)?(?:m\.)?(?:vk\.com|vk\.ru)/([a-zA-Z0-9_.]+)', raw_text, re.IGNORECASE):
        _add(m.group(1))

    for line in raw_text.splitlines():
        s = line.strip()
        if not s:
            continue
        if "vk.com/" in s.lower() or "vk.ru/" in s.lower():
            continue
        if re.match(r'^(id|club|public)\d+$', s, re.IGNORECASE):
            _add(s)
        elif re.match(r'^\d{4,13}$', s):
            _add(f"id{s}")
        elif re.match(r'^[a-zA-Z0-9_.]{3,40}$', s) and "." not in s[-4:]:
            _add(s)
        else:
            for m_id in re.findall(r'\b(id\d{4,13})\b', s, re.IGNORECASE):
                _add(m_id)

    return slugs


async def _vk_api_request(session: aiohttp.ClientSession, method: str, params: dict, token: str) -> dict:
    p = {**params, "access_token": token, "v": "5.199", "lang": "ru"}
    t_out = aiohttp.ClientTimeout(total=20)
    if method == "execute" or len(str(params)) > 1000:
        async with session.post(f"https://api.vk.com/method/{method}", data=p, timeout=t_out) as resp:
            return await resp.json()
    async with session.get(f"https://api.vk.com/method/{method}", params=p, timeout=t_out) as resp:
        return await resp.json()


async def _obtain_active_vk_token(session_no_cookies: aiohttp.ClientSession, session_with_cookies: aiohttp.ClientSession, cookies_dict: dict) -> tuple[Optional[str], str, str]:
    mode = get_bot_setting("vk_mode", "auto")
    token_err = ""
    cookie_err = ""

    if mode in ("auto", "token"):
        if not VK_TOKEN:
            token_err = "VK_TOKEN не задан"
        else:
            try:
                test_res = await _vk_api_request(session_no_cookies, "users.get", {"user_ids": "1"}, VK_TOKEN)
                if "response" in test_res:
                    return VK_TOKEN, "VK_TOKEN", ""
                err = test_res.get("error") or {}
                token_err = _format_vk_api_error(err)
                if mode == "token":
                    return None, "", token_err
            except Exception as e:
                token_err = f"ошибка сети при проверке VK_TOKEN ({type(e).__name__})"
                if mode == "token":
                    return None, "", token_err

    if mode in ("auto", "cookies"):
        if not cookies_dict:
            cookie_err = "VK_COOKIES не заданы или не распознаны"
        else:
            web_tok, c_err = await _get_vk_web_token_from_cookies(session_with_cookies)
            if web_tok:
                return web_tok, "VK_COOKIES", ""
            cookie_err = c_err

    reasons = [r for r in (token_err, cookie_err) if r]
    return None, "", "; ".join(reasons) if reasons else "нет рабочего доступа к VK API"


async def _vk_fetch_users_details(session: aiohttp.ClientSession, user_ids: List[Union[int, str]], token: str) -> tuple[List[dict], Optional[str]]:
    fields = "online,last_seen,can_write_private_message,is_closed,deactivated"
    all_users: List[dict] = []
    last_err: Optional[str] = None
    chunk_size = 500
    for i in range(0, len(user_ids), chunk_size):
        chunk = user_ids[i:i + chunk_size]
        ids_str = ",".join(str(x) for x in chunk)
        try:
            res = await _vk_api_request(session, "users.get", {"user_ids": ids_str, "fields": fields}, token)
            if "error" in res:
                last_err = _format_vk_api_error(res["error"])
                break
            items = res.get("response") or []
            if isinstance(items, list):
                all_users.extend(items)
        except Exception as e:
            last_err = f"сеть/прокси ({type(e).__name__}: {e})"
            break
        if i + chunk_size < len(user_ids):
            await asyncio.sleep(0.35)
    return all_users, last_err


async def _vk_fetch_friends_counts(
    session: aiohttp.ClientSession,
    uids: List[int],
    token: str,
    status_msg: Optional[types.Message] = None,
) -> Dict[int, Optional[int]]:
    counts: Dict[int, Optional[int]] = {}
    if not uids:
        return counts
    execute_supported = True
    total = len(uids)
    sem = asyncio.Semaphore(3)
    lock = asyncio.Lock()
    done_cnt = [0]
    batches = [uids[i:i + 25] for i in range(0, total, 25)]

    async def _run_batch(batch: List[int]):
        nonlocal execute_supported
        if not execute_supported:
            return
        ids_js = json.dumps(batch)
        code = (
            f"var ids={ids_js};var i=0;var out=[];"
            "while(i<ids.length){"
            "var r=API.users.get({\"user_ids\":ids[i],\"fields\":\"counters\"});"
            "if(r&&r.length>0){out.push(r[0]);}"
            "i=i+1;}return out;"
        )
        async with sem:
            if not execute_supported:
                return
            for attempt in range(3):
                try:
                    res = await _vk_api_request(session, "execute", {"code": code}, token)
                    if "error" in res:
                        err_code = (res["error"] or {}).get("error_code")
                        if err_code == 6:
                            await asyncio.sleep(0.5 * (attempt + 1))
                            continue
                        if err_code in (3, 5, 12, 13, 15, 28, 29):
                            execute_supported = False
                            return
                        break
                    elif isinstance(res.get("response"), list):
                        async with lock:
                            for item in res["response"]:
                                if isinstance(item, dict) and "id" in item:
                                    c = item.get("counters") or {}
                                    counts[int(item["id"])] = c.get("friends")
                    break
                except Exception:
                    if attempt == 2:
                        execute_supported = False
                        return
                    await asyncio.sleep(0.3)
            await asyncio.sleep(0.35)
        async with lock:
            done_cnt[0] += len(batch)
            if status_msg and (done_cnt[0] % 150 == 0 or done_cnt[0] >= total):
                try:
                    await safe_edit_text(status_msg, f"Подсчёт друзей: {min(done_cnt[0], total)}/{total}...")
                except Exception:
                    pass

    await asyncio.gather(*[_run_batch(b) for b in batches])

    if not execute_supported:
        rem_uids = [uid for uid in uids[:300] if uid not in counts]

        async def _run_single(uid: int):
            async with sem:
                for _ in range(2):
                    try:
                        res = await _vk_api_request(session, "users.get", {"user_ids": str(uid), "fields": "counters"}, token)
                        if "error" in res and (res["error"] or {}).get("error_code") == 6:
                            await asyncio.sleep(0.45)
                            continue
                        items = res.get("response") or []
                        if items and isinstance(items, list):
                            c = items[0].get("counters") or {}
                            async with lock:
                                counts[int(uid)] = c.get("friends")
                        break
                    except Exception:
                        break
                await asyncio.sleep(0.34)

        await asyncio.gather(*[_run_single(u) for u in rem_uids])

    return counts


def _is_vk_online_15m(u: dict, now_ts: float) -> bool:
    if u.get("deactivated"):
        return False
    if bool(u.get("online")):
        return True
    last_seen_ts = (u.get("last_seen") or {}).get("time")
    if last_seen_ts and (now_ts - float(last_seen_ts)) <= 900.0:
        return True
    return False


def _build_vk_report(
    users_dicts: List[dict],
    friends_counts: Dict[int, Optional[int]],
    errors: List[str],
    target_header: str = "",
    target_last_name: str = "",
) -> tuple[str, dict]:
    now_ts = time.time()
    target_stem = _vk_surname_stem(target_last_name) if target_last_name else ""

    online_rows = []
    open_dm_rows = []
    closed_dm_rows = []
    surname_rows = []

    for u in users_dicts:
        uid = u.get("id")
        if not uid or u.get("deactivated"):
            continue
        fn = (u.get("first_name") or "").strip()
        ln = (u.get("last_name") or "").strip()
        name = re.sub(r'\s+', ' ', f"{fn} {ln}".strip()) or f"id{uid}"
        cnt = friends_counts.get(int(uid))
        if cnt is None and isinstance(u.get("counters"), dict):
            cnt = u["counters"].get("friends")

        row_tuple = (int(uid), name, cnt)

        if target_stem and len(target_stem) >= 2 and _vk_surname_stem(ln) == target_stem:
            surname_rows.append(row_tuple)

        if _is_vk_online_15m(u, now_ts):
            online_rows.append(row_tuple)
        elif u.get("can_write_private_message") == 1:
            open_dm_rows.append(row_tuple)
        else:
            closed_dm_rows.append(row_tuple)

    all_rows = online_rows + open_dm_rows + closed_dm_rows + surname_rows
    if all_rows:
        max_l = max(len(f"https://vk.com/id{r[0]}") for r in all_rows)
        max_n = max(len(r[1]) for r in all_rows)
    else:
        max_l = 27
        max_n = 15

    def _fmt_sec(rows: List[tuple]) -> List[str]:
        if not rows:
            return ["Нет"]
        sorted_r = sorted(rows, key=lambda r: (0 if r[2] is not None else 1, r[2] if r[2] is not None else 0))
        out = []
        for uid, name, cnt in sorted_r:
            link = f"https://vk.com/id{uid}"
            cnt_s = str(cnt) if cnt is not None else "-"
            out.append(f"{link:<{max_l}} | {name:<{max_n}} | {cnt_s} |")
        return out

    lines = []
    if target_header:
        lines.append(target_header)
        lines.append("")

    lines.append("Пользователи онлайн в течение последних 15 минут:")
    lines.extend(_fmt_sec(online_rows))

    lines.append("")
    lines.append("Пользователи с открытым ЛС:")
    lines.extend(_fmt_sec(open_dm_rows))

    lines.append("")
    lines.append("Пользователи с закрытым ЛС:")
    lines.extend(_fmt_sec(closed_dm_rows))

    if target_stem:
        lines.append("")
        lines.append("Однофамильцы:")
        lines.extend(_fmt_sec(surname_rows))

    if errors:
        lines.append("")
        lines.append(f"Ошибки ({len(errors)}):")
        lines.extend(errors[:100])

    stats = {
        "total": len(online_rows) + len(open_dm_rows) + len(closed_dm_rows),
        "online": len(online_rows),
        "open_dm": len(open_dm_rows),
        "closed_dm": len(closed_dm_rows),
        "surname": len(surname_rows),
    }
    return "\n".join(lines), stats


async def execute_vk_action(
    actor: types.User,
    message_target: types.Message,
    slugs: List[str],
    action_mode: str,
    status_msg: types.Message,
):
    if not slugs:
        await safe_edit_text(status_msg, "Причина: не найдено ни одной ссылки или ID VK.")
        return

    task_uid = f"vk:{actor.id}_{int(time.time()) % 100000}"
    register_active_task(task_uid, "Парсинг VK", actor.id, f"{slugs[0]} ({len(slugs)})", f"task_stop:{task_uid}")

    try:
        proxy_url = get_vk_proxy_url()
        raw_cookies = get_vk_cookies_raw()
        cookies_dict = parse_vk_cookies_any(raw_cookies) if raw_cookies else {}
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
            "Accept-Language": "ru-RU,ru;q=0.9",
        }

        conn_a = ProxyConnector.from_url(proxy_url) if proxy_url else aiohttp.TCPConnector(ssl=False)
        conn_b = ProxyConnector.from_url(proxy_url) if proxy_url else aiohttp.TCPConnector(ssl=False)

        async with aiohttp.ClientSession(connector=conn_a, headers=headers) as sess_no_c, \
                   aiohttp.ClientSession(connector=conn_b, headers=headers, cookies=cookies_dict) as sess_c:

            active_token, source_used, auth_err = await _obtain_active_vk_token(sess_no_c, sess_c, cookies_dict)
            if not active_token:
                await safe_edit_text(status_msg, f"Причина: {html.escape(auth_err)}")
                return

            api_sess = sess_c if source_used == "VK_COOKIES" else sess_no_c
            collected_ids: List[Union[int, str]] = []
            seen_ids = set()
            errors: List[str] = []
            main_obj_id = None
            target_header = ""
            target_last_name = ""

            if action_mode == "check":
                await safe_edit_text(status_msg, f"Проверка VK ({len(slugs)})...")
                clean_inputs = []
                for sl in slugs:
                    if sl.lower().startswith("id") and sl[2:].isdigit():
                        clean_inputs.append(int(sl[2:]))
                    else:
                        clean_inputs.append(sl)
                users_dicts, fetch_err = await _vk_fetch_users_details(api_sess, clean_inputs, active_token)
                if fetch_err and not users_dicts:
                    await safe_edit_text(status_msg, f"Причина: {html.escape(fetch_err)}")
                    return
                if not users_dicts:
                    await safe_edit_text(status_msg, "Причина: указанные профили VK не найдены.")
                    return

                now_ts = time.time()
                online_uids = [int(u["id"]) for u in users_dicts if u.get("id") and _is_vk_online_15m(u, now_ts)]
                other_uids = [int(u["id"]) for u in users_dicts if u.get("id") and not u.get("deactivated") and not _is_vk_online_15m(u, now_ts)]
                target_for_cnt = (online_uids + other_uids)[:1500]
                f_counts = await _vk_fetch_friends_counts(api_sess, target_for_cnt, active_token, status_msg=status_msg)

                report_txt, stats = _build_vk_report(users_dicts, f_counts, errors)
                await notify_admin(actor, "Проверка VK", target=f"Профилей: {len(slugs)}", details=f"{source_used} | Онлайн 15м: {stats['online']}")
                doc = BufferedInputFile(report_txt.encode("utf-8"), filename=f"vk_check_{actor.id}.txt")
                await message_target.answer_document(doc, caption=f"Онлайн 15м: {stats['online']} | Откр. ЛС: {stats['open_dm']} | Закр. ЛС: {stats['closed_dm']}")
                try:
                    await status_msg.delete()
                except Exception:
                    pass
                return

            for s_idx, slug in enumerate(slugs[:30], start=1):
                if active_tasks_meta.get(task_uid, {}).get("cancelled"):
                    break
                if len(slugs) > 1:
                    try:
                        await safe_edit_text(status_msg, f"Парсинг VK ({s_idx}/{min(len(slugs), 30)})...")
                    except Exception:
                        pass

                obj_type = None
                obj_id = None
                if slug.lower().startswith("id") and slug[2:].isdigit():
                    obj_type, obj_id = "user", int(slug[2:])
                elif slug.lower().startswith(("club", "public")) and re.sub(r'\D', '', slug):
                    obj_type, obj_id = "group", int(re.sub(r'\D', '', slug))
                else:
                    res_obj = await _vk_api_request(api_sess, "utils.resolveScreenName", {"screen_name": slug}, active_token)
                    if "error" in res_obj:
                        errors.append(f"{slug}: {_format_vk_api_error(res_obj['error'])}")
                        continue
                    obj = res_obj.get("response") or {}
                    if isinstance(obj, dict) and obj.get("object_id"):
                        obj_type = obj.get("type")
                        obj_id = obj.get("object_id")
                    else:
                        errors.append(f"{slug}: страница не найдена")
                        continue

                if main_obj_id is None and obj_id:
                    main_obj_id = obj_id

                if obj_type == "user" and obj_id:
                    if len(slugs) == 1 and not target_header:
                        u_target_res, _ = await _vk_fetch_users_details(api_sess, [obj_id], active_token)
                        if u_target_res:
                            tu = u_target_res[0]
                            tfn = (tu.get("first_name") or "").strip()
                            tln = (tu.get("last_name") or "").strip()
                            target_last_name = tln
                            target_header = f"{tfn} {tln}".strip() + f" https://vk.com/id{obj_id}"

                    fr_res = await _vk_api_request(api_sess, "friends.get", {"user_id": obj_id, "count": 5000}, active_token)
                    if "error" in fr_res:
                        errors.append(f"{slug}: {_format_vk_api_error(fr_res['error'])}")
                        continue
                    items = (fr_res.get("response") or {}).get("items", [])
                    if not items:
                        u_check, _ = await _vk_fetch_users_details(api_sess, [obj_id], active_token)
                        if u_check:
                            u0 = u_check[0]
                            if u0.get("deactivated"):
                                errors.append(f"{slug}: страница удалена или забанена ({u0.get('deactivated')})")
                            elif u0.get("is_closed"):
                                errors.append(f"{slug}: профиль закрыт настройками приватности")
                            else:
                                errors.append(f"{slug}: список друзей пуст (0 друзей) или скрыт")
                        else:
                            errors.append(f"{slug}: список друзей пуст или скрыт")
                        continue
                    for uid in items:
                        if uid not in seen_ids:
                            seen_ids.add(uid)
                            collected_ids.append(uid)

                elif obj_type in ("group", "page") and obj_id:
                    got_any = False
                    for off in range(0, 5000, 1000):
                        if active_tasks_meta.get(task_uid, {}).get("cancelled"):
                            break
                        mem_res = await _vk_api_request(api_sess, "groups.getMembers", {"group_id": obj_id, "count": 1000, "offset": off}, active_token)
                        if "error" in mem_res:
                            errors.append(f"{slug}: {_format_vk_api_error(mem_res['error'])}")
                            break
                        items = (mem_res.get("response") or {}).get("items", [])
                        if not items:
                            if not got_any:
                                errors.append(f"{slug}: в сообществе 0 доступных участников")
                            break
                        got_any = True
                        for uid in items:
                            if uid not in seen_ids:
                                seen_ids.add(uid)
                                collected_ids.append(uid)
                        await asyncio.sleep(0.35)
                else:
                    errors.append(f"{slug}: неподдерживаемый тип объекта ({obj_type})")

                await asyncio.sleep(0.35)

            if not collected_ids:
                exact_reason = errors[0] if len(errors) == 1 else ("\n".join(errors[:10]) if errors else "пользователи не найдены")
                await safe_edit_text(status_msg, f"Причина:\n<code>{html.escape(exact_reason)}</code>")
                return

            try:
                await safe_edit_text(status_msg, f"Собрано {len(collected_ids)} ID. Проверка онлайна, ЛС и друзей...")
            except Exception:
                pass

            users_dicts, fetch_err = await _vk_fetch_users_details(api_sess, collected_ids, active_token)
            if fetch_err and not users_dicts:
                await safe_edit_text(status_msg, f"Причина: {html.escape(fetch_err)}")
                return

            now_ts = time.time()
            online_uids = [int(u["id"]) for u in users_dicts if u.get("id") and _is_vk_online_15m(u, now_ts)]
            other_uids = [int(u["id"]) for u in users_dicts if u.get("id") and not u.get("deactivated") and not _is_vk_online_15m(u, now_ts)]
            target_for_cnt = (online_uids + other_uids)[:1500]
            f_counts = await _vk_fetch_friends_counts(api_sess, target_for_cnt, active_token, status_msg=status_msg)

            target_label = slugs[0] if len(slugs) == 1 else f"{len(slugs)} целей"
            report_txt, stats = _build_vk_report(
                users_dicts, f_counts, errors,
                target_header=target_header, target_last_name=target_last_name,
            )
            await notify_admin(actor, "Парсинг VK", target=target_label, details=f"{source_used} | Онлайн 15м: {stats['online']}")

            fname = f"vkfriends_{main_obj_id or actor.id}.txt" if len(slugs) == 1 else f"vkfriends_batch_{actor.id}.txt"
            doc = BufferedInputFile(report_txt.encode("utf-8"), filename=fname)
            await message_target.answer_document(doc, caption=f"Онлайн 15м: {stats['online']} | Откр. ЛС: {stats['open_dm']} | Закр. ЛС: {stats['closed_dm']}")
            try:
                await status_msg.delete()
            except Exception:
                pass

    except Exception as e:
        await safe_edit_text(status_msg, f"Причина: {type(e).__name__}: {html.escape(str(e))}")
    finally:
        unregister_active_task(task_uid)


@dp.callback_query(F.data.in_({"menu:vk_parse", "menu:vk", "vk_parse"}))
async def start_vk_parse_menu(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return
    await state.set_state(VKParseSG.waiting_for_target)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>Парсинг VK</b>\n\nОтправьте ссылку на профиль/группу или .txt файл со списком друзей:",
        reply_markup=kb,
        parse_mode="HTML",
    )


@dp.message(VKParseSG.waiting_for_target, F.text | F.document)
async def process_vk_parse_input(message: types.Message, state: FSMContext):
    if not await check_access(message):
        await state.clear()
        return
    raw_text = ""
    is_file = bool(message.document)
    if message.document:
        if not (message.document.file_name and message.document.file_name.lower().endswith(('.txt', '.csv'))):
            await message.answer("Отправьте .txt файл.")
            return
        fp = os.path.join(TEMP_PHOTOS_DIR, f"vk_in_{message.from_user.id}.txt")
        if not await download_tg_file(message.document, destination=fp):
            await message.answer(f"Причина: {html.escape(LAST_TG_DL_ERR or 'не удалось загрузить файл из Telegram')}", parse_mode="HTML")
            return
        try:
            with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                raw_text = f.read()
        finally:
            if os.path.exists(fp):
                os.remove(fp)
    elif message.text:
        raw_text = message.text

    slugs = _extract_vk_slugs_from_text(raw_text)
    if not slugs:
        await message.answer("Ссылки или ID VK не найдены. Попробуйте снова:")
        return

    await state.clear()
    action_mode = "check" if (is_file or len(slugs) > 1) else "friends"
    status_msg = await message.answer("Запуск...")
    asyncio.create_task(execute_vk_action(message.from_user, message, slugs, action_mode, status_msg))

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
    await callback.message.answer("<b>Поиск по номерам</b>\n\nОтправьте номера столбиком или .txt файл:", reply_markup=kb, parse_mode="HTML")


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
        await status_msg.edit_text("Причина: номера телефонов не обнаружены.")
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
            "Причина: нет доступных аккаунтов в пуле.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        )
        return

    task_uid = f"ph:{user_id}_{int(time.time()) % 100000}"
    register_active_task(task_uid, "Поиск номеров", user_id, f"Номеров: {len(unique_clean_phones)}", f"task_stop:{task_uid}")

    found_usernames = {}
    used_accounts_labels = []
    last_acc_id = None
    unresolved_phones = unique_clean_phones.copy()
    try:
        for acc_id, acc_label, session_str in pool_entries:
            if not unresolved_phones or active_tasks_meta.get(task_uid, {}).get("cancelled"):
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
                if active_tasks_meta.get(task_uid, {}).get("cancelled"):
                    still_unresolved.extend(unresolved_phones[i:])
                    break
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
                        u_phone_clean = normalize_phone_number(getattr(u, 'phone', '') or '')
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
                except Exception:
                    still_unresolved.extend(chunk)
                await asyncio.sleep(random.uniform(1.2, 2.0))
            unresolved_phones = still_unresolved
            try:
                await client.disconnect()
            except Exception:
                pass
    finally:
        unregister_active_task(task_uid)

    await notify_admin(
        actor,
        "Поиск по номерам",
        target=f"Номеров: {len(unique_clean_phones)}",
        account_label=", ".join(used_accounts_labels[:3]) if used_accounts_labels else "Нет",
        details=f"Найдено: {len(found_usernames)} из {len(unique_clean_phones)}",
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
    await status_msg.answer_document(doc, caption=f"Найдено: {len(found_usernames)}/{len(unique_clean_phones)}")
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
            await message.answer("Отправьте .txt файл.")
            return
        file_path = os.path.join(TEMP_PHOTOS_DIR, f"phones_in_{message.from_user.id}.txt")
        if not await download_tg_file(message.document, destination=file_path):
            await message.answer(f"Причина: {html.escape(LAST_TG_DL_ERR or 'не удалось загрузить файл из Telegram')}", parse_mode="HTML")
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
            "Причина: нет доступных аккаунтов в пуле.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        )
        return
    await state.set_state(MasslookingSG.waiting_for_targets)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer("<b>Масслукинг</b>\n\nОтправьте список @username или ссылок столбиком:", reply_markup=kb, parse_mode="HTML")


async def run_masslooking_process(actor: types.User, message_target: types.Message, targets: List[str], status_msg: types.Message):
    client, should_disconnect, acc_info = await get_parser_client_with_info(actor.id)
    if not client:
        await status_msg.edit_text("Причина: нет рабочего аккаунта в пуле.")
        return
    acc_label = acc_info.get('label', 'Неизвестный аккаунт') if acc_info else 'Неизвестный аккаунт'
    acc_id = acc_info.get('id') if acc_info else None
    task_uid = f"ml:{actor.id}_{int(time.time()) % 100000}"
    register_active_task(task_uid, "Масслукинг", actor.id, f"Целей: {len(targets)}", f"task_stop:{task_uid}")

    viewed_count = 0
    users_with_stories = 0
    checked_total = 0
    try:
        for idx, username in enumerate(targets):
            if active_tasks_meta.get(task_uid, {}).get("cancelled"):
                break
            checked_total += 1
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
                    await safe_edit_text(
                        status_msg,
                        f"<b>Масслукинг ({idx + 1}/{len(targets)})</b>\n"
                        f"С историями: {users_with_stories} | Просмотрено: {viewed_count}",
                    )
                except Exception:
                    pass
        await notify_admin(
            actor,
            "Масслукинг сторис",
            target=f"Юзеров: {checked_total}/{len(targets)}",
            account_label=acc_label,
            details=f"С историями: {users_with_stories}, просмотрено: {viewed_count}",
            acc_id=acc_id,
        )
        await safe_edit_text(
            status_msg,
            f"<b>Масслукинг завершен</b>\n\nПроверено: {checked_total}/{len(targets)}\nС историями: {users_with_stories}\nПросмотрено: {viewed_count}",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        )
    finally:
        unregister_active_task(task_uid)
        if should_disconnect:
            await client.disconnect()


@dp.message(MasslookingSG.waiting_for_targets, F.text)
async def process_masslooking_targets(message: types.Message, state: FSMContext):
    raw_lines = message.text.strip().split("\n")
    targets = []
    for line in raw_lines:
        t = _clean_tg_target_line(line)
        if not t or t.lower().startswith("id:"):
            continue
        t = t.replace("https://t.me/", "").replace("http://t.me/", "").replace("t.me/", "").split("/")[0].split("?")[0].lstrip("@")
        if t:
            targets.append(t)
    targets = list(dict.fromkeys(targets))
    if not targets:
        await message.answer("Список пуст.")
        return
    await state.clear()
    status_msg = await message.answer(f"Масслукинг: {len(targets)}...")
    asyncio.create_task(run_masslooking_process(message.from_user, message, targets, status_msg))

# =========================================================
# УЛУЧШЕННЫЙ ИНВАЙТИНГ
# =========================================================

inviting_pending_configs: Dict[str, dict] = {}


@dp.callback_query(F.data == "menu:inviting")
async def start_inviting_flow(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return
    pool_accounts = get_shared_pool_accounts(preferred_owner_id=callback.from_user.id)
    if not pool_accounts and not SYSTEM_SESSION_ENV:
        await callback.message.answer(
            "Причина: нет доступных аккаунтов в пуле.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        )
        return
    await state.set_state(InvitingSG.waiting_for_target_chat)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>Инвайтинг</b>\n\nОтправьте ссылку или @username целевой группы/канала:",
        reply_markup=kb,
        parse_mode="HTML",
    )


@dp.message(InvitingSG.waiting_for_target_chat, F.text)
async def process_inviting_target_chat(message: types.Message, state: FSMContext):
    target_chat = message.text.strip()
    data = await state.get_data()
    preloaded_users = data.get("preloaded_users")
    await state.update_data(target_chat=target_chat)
    if preloaded_users:
        await _show_inviting_confirm(message, state, target_chat, preloaded_users)
        return
    await state.set_state(InvitingSG.waiting_for_users_list)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await message.answer("Отправьте список @username столбиком или .txt файл:", reply_markup=kb)


@dp.message(InvitingSG.waiting_for_users_list, F.text | F.document)
async def process_inviting_users_input(message: types.Message, state: FSMContext):
    users_raw = []
    if message.document:
        if not (message.document.file_name and message.document.file_name.lower().endswith(('.txt', '.csv'))):
            await message.answer("Отправьте .txt файл.")
            return
        file_path = os.path.join(TEMP_PHOTOS_DIR, f"invite_users_{message.from_user.id}.txt")
        if not await download_tg_file(message.document, destination=file_path):
            await message.answer(f"Причина: {html.escape(LAST_TG_DL_ERR or 'не удалось загрузить файл из Telegram')}", parse_mode="HTML")
            return
        try:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                users_raw = f.readlines()
        except Exception as e:
            await message.answer(f"Причина: {html.escape(str(e))}")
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
        u = _clean_tg_target_line(line)
        if not u:
            continue
        if u.lower().startswith("id:"):
            cleaned_users.append(u)
            continue
        u_clean = u.replace("https://t.me/", "").replace("http://t.me/", "").replace("t.me/", "").split("/")[0].split("?")[0].lstrip("@")
        if u_clean and not u_clean.lower().endswith("bot"):
            cleaned_users.append(f"@{u_clean}")

    cleaned_users = list(dict.fromkeys(cleaned_users))
    if not cleaned_users:
        await message.answer("Список пуст. Отправьте заново:")
        return

    data = await state.get_data()
    target_chat = data.get("target_chat")
    await _show_inviting_confirm(message, state, target_chat, cleaned_users)


async def _show_inviting_confirm(message: types.Message, state: FSMContext, target_chat: str, cleaned_users: List[str]):
    cfg_key = f"ic_{message.from_user.id}_{int(time.time()) % 1000000}"
    inviting_pending_configs[cfg_key] = {
        "target_chat": target_chat,
        "users_list": cleaned_users,
        "delay": "15-25",
        "acc_limit": 8,
    }
    await state.clear()
    text, kb = _render_inviting_confirm(cfg_key)
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


def _render_inviting_confirm(cfg_key: str) -> tuple[str, InlineKeyboardMarkup]:
    cfg = inviting_pending_configs.get(cfg_key)
    if not cfg:
        return "Запрос устарел.", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    d = cfg["delay"]
    lim = cfg["acc_limit"]
    text = (
        f"<b>Инвайтинг</b>\n\n"
        f"Цель: <code>{html.escape(cfg['target_chat'])}</code>\n"
        f"База: <b>{len(cfg['users_list'])}</b>\n"
        f"Задержка: <b>{d} сек</b> | Лимит на акк: <b>{lim}</b>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=f"{'[x] ' if d == '15-25' else ''}15-25с", callback_data=f"inv_set:{cfg_key}:d:15-25"),
            InlineKeyboardButton(text=f"{'[x] ' if d == '30-60' else ''}30-60с", callback_data=f"inv_set:{cfg_key}:d:30-60"),
            InlineKeyboardButton(text=f"{'[x] ' if d == '60-120' else ''}60-120с", callback_data=f"inv_set:{cfg_key}:d:60-120"),
        ],
        [
            InlineKeyboardButton(text=f"{'[x] ' if lim == 5 else ''}5/акк", callback_data=f"inv_set:{cfg_key}:l:5"),
            InlineKeyboardButton(text=f"{'[x] ' if lim == 8 else ''}8/акк", callback_data=f"inv_set:{cfg_key}:l:8"),
            InlineKeyboardButton(text=f"{'[x] ' if lim == 15 else ''}15/акк", callback_data=f"inv_set:{cfg_key}:l:15"),
        ],
        [InlineKeyboardButton(text="Запустить", callback_data=f"inv_go:{cfg_key}")],
        [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")],
    ])
    return text, kb


@dp.callback_query(F.data.startswith("inv_set:"))
async def inviting_config_set(callback: types.CallbackQuery):
    await callback.answer()
    _, cfg_key, kind, val = callback.data.split(":")
    cfg = inviting_pending_configs.get(cfg_key)
    if not cfg:
        return
    if kind == "d":
        cfg["delay"] = val
    elif kind == "l":
        cfg["acc_limit"] = int(val)
    text, kb = _render_inviting_confirm(cfg_key)
    await safe_edit_text(callback.message, text, reply_markup=kb)


@dp.callback_query(F.data.startswith("inv_go:"))
async def process_start_inviting(callback: types.CallbackQuery):
    await callback.answer()
    cfg_key = callback.data.split(":", 1)[1]
    cfg = inviting_pending_configs.pop(cfg_key, None)
    if not cfg:
        await safe_edit_text(callback.message, "Запрос устарел.")
        return
    d_parts = [int(x) for x in cfg["delay"].split("-")]
    await safe_edit_text(callback.message, "Инвайтинг запущен.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]))
    asyncio.create_task(
        run_background_inviting(
            callback.from_user,
            cfg["target_chat"],
            cfg["users_list"],
            delay_min=float(d_parts[0]),
            delay_max=float(d_parts[1]),
            max_per_acc=cfg["acc_limit"],
        )
    )


@dp.callback_query(F.data.startswith("inv_stop:"))
async def stop_inviting_cb(callback: types.CallbackQuery):
    t_key = callback.data.split(":", 1)[1]
    active_inviting_tasks[t_key] = False
    p_state = paused_inviting_states.pop(t_key, None)
    await callback.answer("Остановлено")
    if p_state:
        await _send_inviting_finish_reports(
            p_state["user_id"],
            p_state["status_msg"],
            p_state["users_list"][p_state["idx"]:],
            p_state["privacy_users"],
            p_state["stats"],
            reason="остановлено",
        )


@dp.callback_query(F.data.startswith("inv_cont:"))
async def continue_inviting_with_acc_cb(callback: types.CallbackQuery):
    await callback.answer()
    parts = callback.data.split(":")
    if len(parts) != 3:
        return
    _, t_key, chosen_acc_id_s = parts
    p_state = paused_inviting_states.pop(t_key, None)
    if not p_state:
        await safe_edit_text(callback.message, "Задача устарела.")
        return
    await safe_edit_text(callback.message, "Продолжаю инвайтинг...")
    asyncio.create_task(
        run_background_inviting(
            callback.from_user,
            p_state["target_chat"],
            p_state["users_list"],
            delay_min=p_state["delay_min"],
            delay_max=p_state["delay_max"],
            max_per_acc=p_state["acc_limit"],
            start_idx=p_state["idx"],
            forced_acc_id=int(chosen_acc_id_s),
            init_stats=p_state["stats"],
            init_privacy=p_state["privacy_users"],
            tried_acc_ids=p_state["tried_acc_ids"],
        )
    )


async def _send_inviting_finish_reports(
    user_id: int,
    status_msg: types.Message,
    remaining_users: List[str],
    privacy_users: List[str],
    stats: dict,
    reason: str = "завершен",
):
    summary = (
        f"<b>Инвайтинг ({reason})</b>\n\n"
        f"Успешно: {stats['success']}\n"
        f"Не найдены: {stats['not_found']}\n"
        f"Privacy: {stats['privacy']}\n"
        f"Уже в чате: {stats['already']}\n"
        f"Ошибки: {stats['failed']}"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    try:
        await safe_edit_text(status_msg, summary, reply_markup=kb)
    except Exception:
        await bot.send_message(user_id, summary, reply_markup=kb, parse_mode="HTML")

    if remaining_users:
        doc_rem = BufferedInputFile("\n".join(remaining_users).encode("utf-8"), filename=f"invite_remaining_{user_id}.txt")
        await bot.send_document(user_id, doc_rem, caption=f"Остаток: {len(remaining_users)}")
    if privacy_users:
        doc_priv = BufferedInputFile("\n".join(privacy_users).encode("utf-8"), filename=f"invite_privacy_{user_id}.txt")
        await bot.send_document(user_id, doc_priv, caption=f"Privacy: {len(privacy_users)}")


async def run_background_inviting(
    actor: Union[types.User, int],
    target_chat_raw: str,
    users_list: List[str],
    delay_min: float = 15.0,
    delay_max: float = 25.0,
    max_per_acc: int = 8,
    start_idx: int = 0,
    forced_acc_id: Optional[int] = None,
    init_stats: Optional[dict] = None,
    init_privacy: Optional[List[str]] = None,
    tried_acc_ids: Optional[set] = None,
):
    user_id = actor if isinstance(actor, int) else actor.id
    t_key = f"{user_id}_{int(time.time()) % 1000000}"
    active_inviting_tasks[t_key] = True
    task_uid = f"inv:{t_key}"
    register_active_task(task_uid, "Инвайтинг", user_id, f"{target_chat_raw[:35]} ({len(users_list)})", f"task_stop:{task_uid}")
    stop_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Остановить", callback_data=f"inv_stop:{t_key}")]])

    client = None
    try:
        pool_rows = get_shared_pool_accounts(preferred_owner_id=user_id)
        accounts = [(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7]) for r in pool_rows]
        if not accounts and SYSTEM_SESSION_ENV:
            accounts = [(0, "Системный аккаунт", SYSTEM_SESSION_ENV, None, "System", "Account", "", "[OK]")]
        if not accounts:
            await bot.send_message(user_id, "Причина: нет доступных аккаунтов в пуле.")
            return

        if forced_acc_id is not None:
            accounts = sorted(accounts, key=lambda a: 0 if a[0] == forced_acc_id else 1)

        tried_ids = set(tried_acc_ids or set())
        stats = dict(init_stats or {"success": 0, "not_found": 0, "privacy": 0, "already": 0, "failed": 0})
        privacy_users = list(init_privacy or [])

        status_msg = await bot.send_message(user_id, "Подготовка инвайтинга...", reply_markup=stop_kb)

        async def get_working_client(acc_tuple):
            a_id, ph, sess, _, _, _, _, _ = acc_tuple
            c = await _connect_telethon_with_fallback(sess)
            if c:
                try:
                    if await asyncio.wait_for(c.is_user_authorized(), timeout=8.0):
                        update_account_last_used(a_id)
                        return c, ph, a_id
                    update_account_status_in_db(a_id, "[ERR]")
                    await c.disconnect()
                except Exception:
                    try:
                        await c.disconnect()
                    except Exception:
                        pass
            return None, ph, a_id

        phone = ""
        acc_id = 0
        account_idx = 0
        for idx_try, acc_try in enumerate(accounts):
            if forced_acc_id is None and acc_try[0] in tried_ids:
                continue
            client, phone, acc_id = await get_working_client(acc_try)
            if client:
                account_idx = idx_try
                break

        if not client:
            await safe_edit_text(status_msg, "Причина: ни один аккаунт пула не подключился.")
            return

        if start_idx == 0:
            await notify_admin(actor, "Запуск инвайтинга", target=target_chat_raw, account_label=phone, details=f"База: {len(users_list)}", acc_id=acc_id)

        target_entity = None
        clean_target = target_chat_raw.strip().replace("https://t.me/", "").replace("http://t.me/", "").replace("t.me/", "").lstrip("@").split("/")[0].split("?")[0]
        try:
            if "+" in target_chat_raw or "joinchat/" in target_chat_raw:
                invite_hash = target_chat_raw.split("+")[-1].split("?")[0].split("/")[0].strip() if "+" in target_chat_raw else target_chat_raw.split("joinchat/")[-1].split("?")[0].split("/")[0].strip()
                try:
                    res = await client(ImportChatInviteRequest(invite_hash))
                    target_entity = res.chats[0] if hasattr(res, 'chats') and res.chats else res.updates.chats[0]
                except UserAlreadyParticipantError:
                    chk = await client(CheckChatInviteRequest(invite_hash))
                    target_entity = getattr(chk, 'chat', None)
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
            await safe_edit_text(status_msg, f"Причина: {_format_tg_err_reason(e)}")
            return

        chat_key = f"id:{getattr(target_entity, 'id', clean_target)}"
        is_broadcast_channel = bool(getattr(target_entity, 'broadcast', False) and not getattr(target_entity, 'megagroup', False))
        existing_participants = set()

        if isinstance(target_entity, Channel):
            try:
                full_ch = await client(GetFullChannelRequest(target_entity))
                subs_cnt = int(getattr(full_ch.full_chat, 'participants_count', 0) or 0)
                if is_broadcast_channel and subs_cnt >= 200:
                    await safe_edit_text(
                        status_msg,
                        f"Причина: в канал с {subs_cnt} подписчиками инвайтинг невозможен (лимит Telegram для каналов — 200 чел.).",
                    )
                    return
            except Exception:
                pass

        if start_idx == 0:
            try:
                async for p in client.iter_participants(target_entity, limit=5000):
                    p_un = getattr(p, 'username', None)
                    if p_un:
                        existing_participants.add(f"@{p_un.lower()}")
                    existing_participants.add(f"id:{p.id}")
            except Exception:
                pass
            history_set = get_invited_users_for_chat(chat_key)
            skip_set = existing_participants | history_set
            if skip_set:
                filtered = []
                for u in users_list:
                    u_low = u.lower()
                    if u_low in skip_set or (u_low.startswith("id:") and u_low in skip_set):
                        stats["already"] += 1
                    else:
                        filtered.append(u)
                users_list = filtered
                if not users_list:
                    await _send_inviting_finish_reports(user_id, status_msg, [], privacy_users, stats, reason="все уже в чате/истории")
                    return

        invites_per_account = 0
        rem_slice: List[str] = []
        finish_reason = "завершен"

        for u_idx in range(start_idx, len(users_list)):
            if not active_inviting_tasks.get(t_key, False):
                await _send_inviting_finish_reports(user_id, status_msg, users_list[u_idx:], privacy_users, stats, reason="остановлено")
                return

            if invites_per_account >= max_per_acc and len(accounts) > 1:
                try:
                    await client.disconnect()
                except Exception:
                    pass
                client = None
                found_next = False
                for step in range(1, len(accounts)):
                    cand_idx = (account_idx + step) % len(accounts)
                    if accounts[cand_idx][0] in tried_ids:
                        continue
                    c_next, ph_next, id_next = await get_working_client(accounts[cand_idx])
                    if c_next:
                        account_idx, client, phone, acc_id = cand_idx, c_next, ph_next, id_next
                        invites_per_account = 0
                        found_next = True
                        try:
                            await client(JoinChannelRequest(channel=target_entity))
                        except Exception:
                            pass
                        break
                if not found_next:
                    rem_slice = users_list[u_idx:]
                    finish_reason = "исчерпан лимит аккаунтов"
                    break

            raw_user_str = users_list[u_idx]
            u_entity = None
            if raw_user_str.lower().startswith("id:") and raw_user_str[3:].isdigit():
                try:
                    u_entity = await client.get_entity(PeerUser(int(raw_user_str[3:])))
                except Exception:
                    pass
            else:
                clean_user = raw_user_str.strip().lstrip("@")
                try:
                    res_u = await client(ResolveUsernameRequest(clean_user))
                    if getattr(res_u, 'users', None):
                        u_entity = res_u.users[0]
                except Exception:
                    pass
                if not u_entity:
                    try:
                        u_entity = await client.get_entity(clean_user)
                    except Exception:
                        pass

            if not u_entity:
                stats["not_found"] += 1
                continue

            try:
                if getattr(target_entity, 'broadcast', False) or getattr(target_entity, 'megagroup', False):
                    await client(InviteToChannelRequest(channel=target_entity, users=[u_entity]))
                else:
                    await client(AddChatUserRequest(chat_id=target_entity.id, user_id=u_entity, fwd_limit=10))
                stats["success"] += 1
                invites_per_account += 1
                mark_invited_user(chat_key, raw_user_str)

            except UserPrivacyRestrictedError:
                stats["privacy"] += 1
                privacy_users.append(raw_user_str)
                mark_invited_user(chat_key, raw_user_str)

            except UserAlreadyParticipantError:
                stats["already"] += 1
                mark_invited_user(chat_key, raw_user_str)

            except (ChatAdminRequiredError, ChatWriteForbiddenError, ChannelPrivateError) as perm_err:
                await _send_inviting_finish_reports(
                    user_id,
                    status_msg,
                    users_list[u_idx:],
                    privacy_users,
                    stats,
                    reason=f"остановлено ({_format_tg_err_reason(perm_err)})",
                )
                return

            except (PeerFloodError, FloodWaitError) as fl_err:
                update_account_status_in_db(acc_id, "[WARN]")
                tried_ids.add(acc_id)
                try:
                    await client.disconnect()
                except Exception:
                    pass
                client = None

                other_accs = [a for a in accounts if a[0] not in tried_ids and a[7] != "[ERR]"]
                paused_inviting_states[t_key] = {
                    "user_id": user_id,
                    "status_msg": status_msg,
                    "target_chat": target_chat_raw,
                    "users_list": users_list,
                    "idx": u_idx,
                    "delay_min": delay_min,
                    "delay_max": delay_max,
                    "acc_limit": max_per_acc,
                    "stats": stats,
                    "privacy_users": privacy_users,
                    "tried_acc_ids": tried_ids,
                }
                btns = []
                for oa in other_accs[:10]:
                    btns.append([InlineKeyboardButton(text=f"Продолжить с +{oa[1]}", callback_data=f"inv_cont:{t_key}:{oa[0]}")])
                btns.append([InlineKeyboardButton(text="Остановить и выгрузить", callback_data=f"inv_stop:{t_key}")])

                pause_txt = (
                    f"<b>Пауза инвайтинга ({u_idx}/{len(users_list)})</b>\n\n"
                    f"Причина: {_format_tg_err_reason(fl_err)} на +{phone}\n"
                    f"Успешно: {stats['success']} | Privacy: {stats['privacy']}\n\n"
                    + ("Выберите аккаунт для продолжения:" if other_accs else "Свободных аккаунтов нет.")
                )
                await safe_edit_text(status_msg, pause_txt, reply_markup=InlineKeyboardMarkup(inline_keyboard=btns))
                return

            except (UserNotMutualContactError, UserChannelsTooMuchError):
                stats["failed"] += 1
            except Exception:
                stats["failed"] += 1

            if (u_idx + 1) % 3 == 0 or u_idx == len(users_list) - 1:
                try:
                    await safe_edit_text(
                        status_msg,
                        f"<b>Инвайтинг ({u_idx + 1}/{len(users_list)})</b>\n"
                        f"Аккаунт: +{phone}\n"
                        f"Успешно: {stats['success']} | Privacy: {stats['privacy']} | Уже: {stats['already']} | Ош: {stats['failed']}",
                        reply_markup=stop_kb,
                    )
                except Exception:
                    pass
            await asyncio.sleep(random.uniform(delay_min, delay_max))

        await _send_inviting_finish_reports(user_id, status_msg, rem_slice, privacy_users, stats, reason=finish_reason)
    finally:
        active_inviting_tasks.pop(t_key, None)
        unregister_active_task(task_uid)
        if client:
            try:
                await client.disconnect()
            except Exception:
                pass

# =========================================================
# СБОР КОММЕНТАРИЕВ (ПОСТЫ/КАНАЛЫ, БИО, ЖИВОСТЬ, ОТКР. КОММЕНТЫ)
# =========================================================

comments_pending_requests: Dict[str, dict] = {}


@dp.callback_query(F.data == "menu:comments")
async def ask_channel(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return
    await state.set_state(CommentsCollectSG.waiting_for_link)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>Сбор комментариев</b>\n\nОтправьте ссылку на канал, чат, пост или @username:",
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


async def show_comments_mode_prompt(message_target: types.Message, actor_id: int, raw_text: str):
    parsed = _parse_tg_link(raw_text)
    clean_username = parsed["username"]
    if not parsed["is_invite"] and clean_username and re.search(r'[а-яА-ЯёЁ]', clean_username):
        await message_target.answer(f"Причина: в юзернейме <code>{html.escape(clean_username)}</code> есть кириллица.", parse_mode="HTML")
        return

    req_key = f"cm_{actor_id}_{int(time.time()) % 1000000}"
    comments_pending_requests[req_key] = parsed
    range_mode = "post" if parsed["post_id"] else "all"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Быстрый сбор (только юзеры)", callback_data=f"comments_mode:{req_key}:fast:{range_mode}")],
        [InlineKeyboardButton(text="Сбор + каналы, Био и Живые", callback_data=f"comments_mode:{req_key}:channels:{range_mode}")],
        [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")],
    ])
    await message_target.answer(
        f"Цель: <code>{html.escape(raw_text)}</code>\nВыберите режим:",
        reply_markup=kb,
        parse_mode="HTML",
    )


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
        await message.answer("Некорректная ссылка. Попробуйте снова:")
        return
    await state.clear()
    await show_comments_mode_prompt(message, message.from_user.id, text)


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
        await safe_edit_text(callback.message, "Запрос устарел.")
        return
    status_msg = await callback.message.edit_text("Запуск сбора...")
    asyncio.create_task(run_comments_collection(callback.message, callback.from_user, parsed, status_msg, mode=mode, range_mode=range_mode))


@dp.callback_query(F.data.startswith("stop_comments:"))
async def stop_comments_collection_callback(callback: types.CallbackQuery):
    task_key = callback.data.split(":", 1)[1]
    if task_key in active_comments_tasks:
        active_comments_tasks[task_key] = False
        await callback.answer("Останавливаю и выгружаю...", show_alert=True)
    else:
        await callback.answer("Уже завершено", show_alert=True)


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
                days_ago = (datetime.now(was_online.tzinfo) - was_online).total_seconds() / 86400.0 if was_online.tzinfo else (datetime.utcnow() - was_online).total_seconds() / 86400.0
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
    slugs, seen_slugs, invites_or_other, seen_other = [], set(), [], set()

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


async def _inspect_channel_cached(client: TelegramClient, ch_target, ch_cache: Dict[str, dict]) -> Optional[dict]:
    cache_key = f"id:{ch_target.id}" if isinstance(ch_target, Channel) else (f"id:{ch_target}" if isinstance(ch_target, int) else f"slug:{str(ch_target).lower()}")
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
        info = {"id": ch_id, "link": ch_link, "title": ch_title, "comments_open": bool(linked_id), "subs": subs}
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
    stop_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Стоп и выгрузить", callback_data=f"stop_comments:{task_key}")]])

    open_rows, closed_rows, bio_contacts = [], [], []
    seen_user_ch_pairs, ch_cache, bio_slug_cache = set(), {}, {}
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
        await safe_edit_text(status_msg, f"Проверка профилей и Био (0/{total_u})...", reply_markup=stop_kb)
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
                ch_info = await _inspect_channel_cached(parser_client, ch_obj or p_ch_id, ch_cache)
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
                                bio_slug_cache[s_low] = ("channel", ch_info) if ch_info else ("contact", f"https://t.me/{slug}")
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
                await safe_edit_text(
                    status_msg,
                    f"<b>Проверка профилей и Био</b>\n\n"
                    f"Проверено: {checked_count}/{total_u} ({pct}%)\n"
                    f"Каналы (откр. комм): {len(open_rows)} | (закр): {len(closed_rows)}\n"
                    f"Из Био: {len(bio_contacts)}",
                    reply_markup=stop_kb,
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
    return [f"{u_disp:<{max_u}} | {ch_link:<{max_l}} | {subs_s:<{max_s}} | {src_tag:<{max_t}} | {title_s}" for u_disp, ch_link, subs_s, src_tag, title_s in str_rows]


def _format_aligned_pair_rows(rows: List[tuple]) -> List[str]:
    if not rows:
        return ["Нет"]
    dedup = list(dict.fromkeys(rows))
    max_u = max(len(r[0]) for r in dedup)
    return [f"{u:<{max_u}} | {v}" for u, v in dedup]


def _format_comments_report(
    alive_users: Dict[int, User],
    inactive_users: Dict[int, User],
    open_rows: Optional[List[tuple]] = None,
    closed_rows: Optional[List[tuple]] = None,
    bio_contacts: Optional[List[tuple]] = None,
    mode: str = "fast",
) -> str:
    alive_un = sorted([_format_user_disp(u) for u in alive_users.values() if getattr(u, 'username', None)])
    alive_ids = sorted([_format_user_disp(u) for u in alive_users.values() if not getattr(u, 'username', None)])
    inact_un = sorted([_format_user_disp(u) for u in inactive_users.values() if getattr(u, 'username', None)])
    inact_ids = sorted([_format_user_disp(u) for u in inactive_users.values() if not getattr(u, 'username', None)])

    lines = []

    if mode == "channels":
        open_rows = open_rows or []
        closed_rows = closed_rows or []
        bio_contacts = bio_contacts or []

        open_links_unique = list(dict.fromkeys([r[1] for r in sorted(open_rows, key=lambda x: x[3], reverse=True)]))
        closed_links_unique = list(dict.fromkeys([r[1] for r in sorted(closed_rows, key=lambda x: x[3], reverse=True)]))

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
    post_id = parsed.get("post_id")

    parser_client, should_disconnect, acc_info = await get_parser_client_with_info(actor.id)
    if not parser_client:
        await safe_edit_text(
            status_msg,
            "Причина: нет доступных аккаунтов в общем пуле.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        )
        return

    acc_label = acc_info.get('label', 'Неизвестный аккаунт') if acc_info else 'Неизвестный аккаунт'
    acc_id = acc_info.get('id') if acc_info else None
    task_key = f"{actor.id}_{int(datetime.now().timestamp())}"
    task_uid = f"cm:{task_key}"
    register_active_task(task_uid, "Сбор комментов", actor.id, text[:40], f"task_stop:{task_uid}")

    try:
        channel = None
        resolve_errors = []
        try:
            channel = await _resolve_entity_on_client(parser_client, parsed)
        except (InviteHashInvalidError, InviteHashExpiredError):
            await safe_edit_text(status_msg, "Причина: недействительная или истекшая ссылка-приглашение.")
            return
        except Exception as e:
            resolve_errors.append(_format_tg_err_reason(e))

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
                    resolve_errors.append(_format_tg_err_reason(e))
                try:
                    await alt_client.disconnect()
                except Exception:
                    pass

        if not channel:
            err_detail = resolve_errors[-1] if resolve_errors else "цель не найдена"
            await notify_admin(actor, "Ошибка сбора комментариев", target=text, account_label=acc_label, details=err_detail, acc_id=acc_id)
            await safe_edit_text(status_msg, f"Причина: {html.escape(err_detail)}")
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
            await safe_edit_text(status_msg, "Сбор дарителей подарков...")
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
                print(f"[StarGifts] {e}")

            total_all = len(alive_users) + len(inactive_users)
            if total_all == 0:
                await notify_admin(actor, "Сбор дарителей подарков", target=text, account_label=acc_label, details="0 подарков", acc_id=acc_id)
                await safe_edit_text(status_msg, "Причина: открытых подарков у профиля нет.")
                return

            open_rows, closed_rows, bio_contacts, checked_cnt = [], [], [], 0
            if mode == "channels" and alive_users:
                open_rows, closed_rows, bio_contacts, checked_cnt, parser_client, should_disconnect, acc_id, acc_label = await _scan_users_and_channels(
                    parser_client, should_disconnect, acc_id, acc_label, actor.id, alive_users, sender_channels, status_msg, task_key
                )

            await notify_admin(actor, "Сбор дарителей подарков", target=text, account_label=acc_label, details=f"Всего: {total_all}", acc_id=acc_id)
            content = _format_comments_report(
                alive_users, inactive_users,
                open_rows=open_rows, closed_rows=closed_rows, bio_contacts=bio_contacts, mode=mode,
            )
            doc = BufferedInputFile(content.encode("utf-8"), filename=f"gifts_{channel.id}.txt")
            caption = f"Готово: {total_all} (живых: {len(alive_users)})"
            if mode == "channels":
                caption += f" | Откр: {len(open_rows)} | Закр: {len(closed_rows)}"
            await message_target.answer_document(doc, caption=caption)
            try:
                await status_msg.delete()
            except Exception:
                pass
            return

        await safe_edit_text(status_msg, "Сбор аудитории...")
        try:
            await parser_client(JoinChannelRequest(channel=channel))
        except Exception:
            pass

        if range_mode == "post" and post_id:
            await safe_edit_text(status_msg, f"Сбор комментариев под постом #{post_id}...")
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
            await notify_admin(actor, "Сбор комментариев", target=target_desc, account_label=acc_label, details="0 участников", acc_id=acc_id)
            await safe_edit_text(status_msg, "Причина: комментарии закрыты или участников не найдено.")
            return

        open_rows, closed_rows, bio_contacts, checked_cnt = [], [], [], 0
        if mode == "channels" and (alive_users or sender_channels):
            open_rows, closed_rows, bio_contacts, checked_cnt, parser_client, should_disconnect, acc_id, acc_label = await _scan_users_and_channels(
                parser_client, should_disconnect, acc_id, acc_label, actor.id, alive_users, sender_channels, status_msg, task_key
            )

        range_label = "пост" if range_mode == "post" else "весь чат"
        await notify_admin(
            actor,
            f"Сбор комментариев ({range_label})",
            target=target_desc,
            account_label=acc_label,
            details=f"Всего: {total_all} (живых: {len(alive_users)})",
            acc_id=acc_id,
        )

        content = _format_comments_report(
            alive_users, inactive_users,
            open_rows=open_rows, closed_rows=closed_rows, bio_contacts=bio_contacts, mode=mode,
        )
        doc = BufferedInputFile(content.encode("utf-8"), filename=f"comments_{actor.id}.txt")
        caption = f"Готово: {total_all} (живых: {len(alive_users)})"
        if mode == "channels":
            caption += f" | Откр: {len(open_rows)} | Закр: {len(closed_rows)}"
        await message_target.answer_document(doc, caption=caption)
        try:
            await status_msg.delete()
        except Exception:
            pass
    except Exception as e:
        reason = _format_tg_err_reason(e)
        await notify_admin(actor, "Ошибка сбора комментариев", target=text, account_label=acc_label, details=reason, acc_id=acc_id)
        try:
            await safe_edit_text(status_msg, f"Причина: {html.escape(reason)}")
        except Exception:
            pass
    finally:
        active_comments_tasks.pop(task_key, None)
        unregister_active_task(task_uid)
        if should_disconnect and parser_client:
            try:
                await parser_client.disconnect()
            except Exception:
                pass
# === КОНЕЦ ЧАСТИ 3/4 ===
# === ЧАСТЬ 4/4 ===
# =========================================================
# ПОИСК КАНАЛОВ И ЧАТОВ ПО ГОРОДУ / БАЗЕ КЛЮЧЕЙ + КЭШ + ПАРСИНГ ССЫЛОК
# =========================================================

tg_search_pending_inputs: Dict[str, str] = {}
tg_search_sessions: Dict[str, dict] = {}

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
отрыв, кач, чилл, кайф, релакс, флекс, хайп, тренд,
жилой комплекс, тсж, осмд, управляющая компания, ук, консьерж, вахтер, старший по дому, правление дома,
совет дома, шлагбаум, паркинг, подземный паркинг, машиноместо, кладовка, колясочная, велосипедная, лифт,
грузовой лифт, домофон, умный дом, видеонаблюдение, охрана дома, кпп жк, пропуск, ключи от квартиры,
приемка квартиры, застройщик, дольщики, обманутые дольщики, корпус, секция, литер, башня,
очередь строительства, сдача дома, ввод в эксплуатацию, котлован, стройплощадка, прораб, отделка,
черновая отделка, чистовая отделка, дизайн интерьера, планировка, перепланировка, балкон, лоджия, терраса,
панорамные окна, счетчики, показания счетчиков, квитанция, платежка, коммуналка, тарифы жкх,
капитальный ремонт, отопительный сезон, котельная, бойлерная, генератор, инвертор, экофлоу,
резервное питание, осмос, фильтр воды, вентиляция, кондиционер, шумные соседи, закон о тишине,
выгул собак, дог френдли, детская площадка, спортплощадка, воркаут зона, озеленение, субботник,
благоустройство, двор без машин, гостевая парковка, чат жильцов, соседи онлайн, барахолка района,
соседи помогают, подслушано в жк, мамочки района, новости жк, объявления жк, инфочат дома, флудилка жк,
таунхаус, коттеджный поселок, дуплекс, пентхаус, студия, апартаменты, урбан квартал, сити парк,
комфорт класс, бизнес класс,
семья, семейный блог, родители, осознанное родительство, беременность, будущие мамы, роды, роддом,
партнерские роды, выписка, новорожденные, груднички, гв, прикорм, педиатрия, развитие детей, логопед,
детский психолог, няня, бебиситтер, детский сад, садик, ясли, частный сад, кружки для детей,
детские секции, детские лагеря, подростки, подготовка к школе, игрушки, коляски, автокресла,
детская одежда, подгузники, детские праздники, аниматоры, аквагрим, кенди бар, шарики, фотозона,
свадьба, невеста, свадебный организатор, декор свадьбы, ведущий, тамада, банкет, юбилей, корпоратив,
ивенты, домашние питомцы, ветеринар, ветклиника, зоомагазин, корма для животных, груминг, стрижка собак,
передержка, зоотакси, выставка собак, в добрые руки, отдам котенка, отдам щенка, потеряшки животные,
кинологи, дрессировка, аквариумистика, террариум, попугаи, грызуны, домоводство, лайфхаки для дома,
расхламление, организация пространства, минимализм, флайледи, пятновыведение, стирка, глажка,
клининг советы, домашняя кухня, выпечка, кондитер, торты на заказ, десерты, пп рецепты, веган,
вегетарианство, сыроедение, без глютена, мангал, шашлыки, гриль, заготовки на зиму, консервация,
сыроварение, самогоноварение, виноделие, чайная церемония, кофейня,
бишкек, bishkek, фрунзе, ош, osh, манас, джалал-абад, жалал-абад, каракол, токмок, узген, озгон,
балыкчы, кара-балта, кара балта, кызыл-кия, кызыл кия, нарын, базар-коргон, талас, кант, таш-кумыр,
майлуу-суу, кадамжай, кара-суу, кара суу, раззаков, исфана, баткен, чолпон-ата, чолпон ата,
кочкор-ата, ноокат, токтогул, кара-куль, айдаркен, каинды, кемин, кок-жангак, орловка, сулюкта,
шопоков, иссык-куль, иссык куль, ысык-көл, чуй, чуйская область, ошская область, баткенская область,
нарынская область, таласская область, джалал-абадская область, иссык-кульская область, сокулук,
беловодское, аламудун, аламидин, лебединовка, аларча, джал, восток-5, тунгуч, кок-жар, арча-бешик,
новопавловка, ак-орго, ак-ордо, аламедин, орто-сай, чапаева, бостери, тамчы, булан-соготту, каджы-сай,
тамга, барскоон, тюп, жети-огуз, джети-огуз, теплоключенка, ат-башы, кочкор, чаек, суусамыр,
арсланбоб, алай, гульча, ноокен, сузак, ала-бука, чаткал, тогуз-торо, аксы, кербен, лейлек,
кызыл-аскер, маевка, пригородное, степное, таш-добо,
казахстан, kazakhstan, астана, astana, нур-султан, алматы, almaty, алмата, шымкент, shymkent, чимкент,
караганда, karaganda, актобе, тараз, павлодар, усть-каменогорск, оскемен, семей, семипалатинск, атырау,
костанай, кызылорда, уральск, орал, петропавловск, актау, темиртау, туркестан, кокшетау, талдыкорган,
экибастуз, рудный, жезказган, жанаозен, балхаш, сатпаев, кентау, каскелен, кунаев, конаев, капчагай,
капшагай, талгар, есик, алатау, жетыген, косшы, байконур, щучинск, бурабай, боровое, степногорск,
риддер, сарань, шахтинск, аксу, арыс, житикара, лисаковск, аркалык, кульсары, бейнеу, хромтау,
кандыагаш, шу, аягоз, алтай, зыряновск, зайсан, шардара, сарыагаш, жетысай, ленгер, жаркент, ушарал,
сарканд, атбасар, макинск, ерейментау, абай, аягуз, шемонаиха, серебрянск, курчатов, аксай,
каркаралинск, аральск, казалинск, байсерке, отеген батыр, узынагаш, каргалы, жангала, махамбет,
индерборский, мерке, кордай, сарыкемер, байзак, акмолинская область, алматинская область, абайская область,
атырауская область, жамбылская область, карагандинская область, костанайская область, кызылординская область,
мангистауская область, павлодарская область, туркестанская область, улытау, жетысу, вко, зко, ско, юко,
медеу, алмалы, бостандык, ауэзовский, наурызбай, турксиб, алатауский, есиль, сарыарка, байконурский,
нура, казыбек би, абайский, левый берег астана, правый берег астана, экспо астана, орбита алматы, тастак,
саяхат, аксай алматы, микрорайоны алматы, михайловка караганда, пришахтинск, майкудук, сортировка караганда,
жилгородок атырау, балыкши, авангард, мкр актау, казгу, кимэп, кбту, ну,
узбекистан, ташкент, tashkent, тошкент, самарканд, samarkand, бухара, bukhara, бухоро, наманган,
андижан, andijan, фергана, fergana, фаргона, нукус, nukus, карши, qarshi, коканд, маргилан, термез,
termiz, джизак, jizzax, навои, navoi, ургенч, urgench, ангрен, чирчик, алмалык, бекабад, шахрисабз,
хива, khiva, гулистан, денау, зарафшан, чуст, асака, кувасай, касан, каттакурган, ургут, гиждуван,
турткуль, беруни, ходжели, янгиюль, газалкент, чарвак, чимган, бельдерсай, паркент, бука, янгиер,
ширин, пахтакор, кибрай, зангиата, келес, мубарек, каган, кунград, муйнак, риштан, кува, ханка,
чиланзар, юнусабад, мирзо улугбек, якасарай, мирабод, шайхантахур, сергели, яшнабад, алмазар, учтепа,
бектемир, янгихаёт, куйлюк, олой, ц1, ц5, ц6, дархан, максима горького, сквер, каракалпакстан,
ташкентская область, самаркандская область, ферганская область, андижанская область,
наманганская область, кашкадарья, сурхандарья, хорезм, сырдарья, москва, московская область, подмосковье, мск, санкт-петербург, питер, спб,
ленинградская область, ленобласть, цфо, сзфо, юфо, скфо, пфо, уфо, сфо, дфо, сибирь, урал, поволжье, дальний восток, северный кавказ, красноярский край,
алтайский край, кубань, дон, черноземье, приморский край, хабаровский край, прикамье, кузбасс, алтай, забайкалье, приморье, камчатка, сахалин, колыма,
чукотка, якутия, бурятия, татарстан, башкортостан, башкирия, чувашия, удмуртия, марий эл, мордовия, коми, карелия, дагестан, чечня, ингушетия, северная осетия,
кабардино-балкария, карачаево-черкесия, адыгея, калмыкия, хакасия, тыва, тува, краснодарский край, ставропольский край, ростовская область, воронежская область,
белгородская область, курская область, брянская область, орловская область, тульская область, калужская область, рязанская область, тверская область, ярославская область,
владимирская область, ивановская область, костромская область, смоленская область, тамбовская область, липецкая область, нижегородская область, самарская область, саратовская область,
волгоградская область, пензенская область, ульяновская область, оренбургская область, кировская область, пермский край, свердловская область, челябинская область, тюменская область,
курганская область, хмао, югра, янао, ямал, новосибирская область, омская область, томская область, иркутская область, подслушано рф, типичная россия, россия 24, вести рф, рбк, риа,
тасс, интерфакс, коммерсант, лента ру, госуслуги, мфц, мои документы, гибдд, гаи россии, мчс россии, мвд рф, ск рф, фсб, фссп, приставы, налоговая рф, сфр, роспотребнадзор, роскомнадзор,
ркн, впн рф, обход блокировок, госдума, минтранс, сбер, сбербанк, т-банк, тинькофф, альфа банк, втб, совкомбанк, карта мир, сбп, юмани, wildberries, вайлдберриз, яндекс маркет, мегамаркет,
сбермаркет, купер, яндекс такси, яндекс еда, деливери, самокат, вкусвилл, пятерочка, магнит, перекресток, красное и белое, кб, бристоль, светофор, чижик, дикси, фикс прайс, лента магазин,
ашан, окей, глобус, авито, циан, домклик, хх ру, hh, работа ру, зарплата ру, дром, авто ру, юла, вконтакте, одноклассники, дзен, рутуб, тамтам, где бензин, где есть бензин,
есть ли бензин, бензин в городе, топливо в наличии, где заправиться, где дизель, где 95, где газ на авто, очереди на азс, талоны на топливо, где свет, когда дадут свет, почему нет света,
где вода, подвоз воды, где набрать воды, где купить генератор, где купить, где найти, где сдать, где поменять, где починить, где сделать, где пройти, где получить, где оформить,
где припарковаться, где эвакуаторы, где гаи, где дпс, где камеры, где посты, где пробки, как проехать, открыта ли дорога, открыт ли мост, как добраться, во сколько, расписание рейсов,
есть ли очередь, какая очередь, сколько стоит, почем, кто знает, кто в курсе, подскажите, вопрос ответ, помощь на дороге, прикурить авто, буксир, вытащить авто, эвакуатор срочно, сел аккумулятор,
пробил колесо, круглосуточно, 24 часа, работает ли, открыто ли, куда сдать, прием макулатуры, прием металлолома, прием стеклотары, сдать пластик, где вкусно, куда сходить, где погулять, где отдохнуть,
где переночевать, где помыть авто, самомойка, шиномонтаж 24, сто круглосуточно, аптека 24, травмпункт, круглосуточный магазин, где поесть ночью, где купить цветы, где шашлык, где раки, где рыба,
грибные места, ягодные места, платная рыбалка, где купаться, чистый пляж, где покататься, прокат, аренда авто, прокат велосипедов, аренда самокатов, каршеринг, где зарядить, пауэрбанк, пункт обогрева,
раздача, гуманитарка сегодня, выдача посылок, работает ли почта, банкоматы с наличными, поиск, поиск людей, поиск пропавших, лиза алерт, поисковый отряд, поиск вещей, бюро находок, стол находок, найден,
найдена, найдено, потерял, потеряла, утерян, утеряны документы, найден паспорт, найдены ключи, найдена карта, пропал человек, пропал без вести, помогите найти, ищу мастера, ищу специалиста, ищу бригаду,
ищу строителей, ищу ремонтника, ищу электрика, ищу сантехника, ищу сварщика, ищу плиточника, ищу отделочника, ищу маляра, ищу грузчиков, ищу газель, ищу курьера, ищу водителя, ищу няню, ищу репетитора,
ищу фотографа, ищу видеографа, ищу тату мастера, ищу парикмахера, ищу визажиста, ищу массажиста, ищу бухгалтера, ищу юриста, ищу адвоката, ищу программиста, ищу дизайнера, ищу таргетолога, ищу сммщика,
ищу монтажника, ищу напарника, ищу партнера, ищу инвестора, ищу поставщика, ищу клиента, ищу заказчика, ищу сожителя, ищу соседку, ищу комнату, ищу однушку, ищу двушку, ищу дом, ищу дачу, ищу гараж, ищу склад,
ищу офис, ищу помещение, ищу паркоместо, ищу работу срочно, ищу подработку на день, нужен совет, нужна помощь, нужна кровь, доноры крови, нужен свидетель, ищу очевидцев, дтп свидетели, видеорегистратор,
записи с камер, ищу запись, ищу очевидца, ищу попутную машину, ищу трансфер, ищу гида, ищу переводчика, ищу тренера, ищу команду, ищу игроков, ищу музыкантов, ищу вокалиста, ищу модель тфп, тфп, tfp,
ищу блогера, бартер, сотрудничество, ищу подрядчика, нужен транспорт, отдам, отдам бесплатно, приму в дар, заберите, за сок, за шоколадку, за вкусняшку, символическая цена, срочная продажа, продам срочно,
торг уместен, без торга, недорого, дешево, почти даром, распродам, ликвидация товара, закрытие магазина, остатки товара, неликвид, брак, уцененный товар, с витрины, после ремонта, на запчасти, под восстановление,
самовывоз, вывоз, утилизация, срочный выкуп, выкуп авто, автовыкуп, битые авто, автохлам, скупка техники, скупка золота, скупка телефонов, скупка ноутбуков, скупка антиквариата, антиквариат, винтажная барахолка,
блошиный рынок, блошка, гаражная распродажа, расхламление шкафа, разбор гардероба, комиссионный, сток центр, дисконт, секонд хенд, мужская барахолка, женская барахолка, детская барахолка, автобарахолка,
мотобарахолка, велобарахолка, технобарахолка, стройбарахолка, мебельная барахолка, книжная барахолка, рыболовная барахолка, охотничья барахолка, военторг, экипировка, тактика, снаряжение, туристическая барахолка,
музыкальная барахолка, фотобарахолка, запчасти бу, шины диски, резина бу, колеса, аккумуляторы, стройматериалы остатки, металлобаза, пиломатериалы, дрова, уголь, пеллеты, сено, зерно, комбикорм, сельхозпродукция,
фермеры, домашние продукты, мясо домашнее, молоко яйца, мед, картошка, овощи фрукты, ягоды, саженцы, кустарники, перегной, чернозем, торф, навоз, стройрынок, хозтовары, грузоперевозки, грузотакси, газель, фура,
манипулятор, трал, кран, спецтехника, экскаватор, погрузчик, самосвал, вывоз мусора, вывоз строймусора, доставка грузов, сборный груз, догруз, обратный груз, попутный груз, логистика, диспетчер, ати, ati, дальнобой,
дальнобойщики, фуры, стоянка фур, весовой контроль, платон, тахограф, пропуск мкад, перевозка животных, перевозка вещей, переезд под ключ, квартирный переезд, офисный переезд, дачный переезд, междугороднее такси,
трансфер в аэропорт, встреча в аэропорту, прокат прицепов, автовоз, пригон авто, авто из европы, авто из сша, авто из кореи, авто из китая, авто из японии, растаможка, утильсбор, эптс, сбктс, техосмотр,
диагностическая карта, осаго, каско, зеленая полоса, автоподборщик, выездная диагностика, эндоскопия двигателя, толщиномер, проверка авто, вин код, автотека, карфакс, мотоэвакуатор, скутеры, питбайки,
квадроциклы, снегоходы, лодки, катера, моторы, прицепы, автозапчасти, авторазбор, контрактные двигатели, акпп, кузовщина, лобовые стекла, тонировка, детейлинг, полировка авто, керамика, шумоизоляция,
автомойка, химчистка салона, автоэлектрик, чип тюнинг, удаление катализатора, гбо, развал схождение, ремонт кпп, ремонт турбин, ремонт рулевых реек, ремонт стартеров, автокондиционеры, прокат авто,
лизинг авто, выкуп под такси, аренда под такси, подработка на день, ежедневная оплата, оплата сразу, выплаты каждый день, шабашки, халтура на час, ночная смена, дневная смена, гибкий график,
свободный график, без опыта, студенты работа, школьники работа, подработка подросткам, грузчик, комплектовщик, упаковщик, стикеровщик, фасовщик, маркировщик, сортировщик, кладовщик, водитель категории b,
водитель категории c, водитель категории e, экспедитор, пеший курьер, велокурьер, автокурьер, сборщик заказов, продавец, кассир, мерчендайзер, промоутер, расклейщик, раздача листовок, тайный покупатель,
администратор, менеджер, оператор колл центра, техподдержка, диспетчер на дому, модератор, копирайтер, рерайтер, набор текста, транскрибация, официант, бармен, повар, сушист, пицмейкер, бариста, пекарь,
посудомойка, горничная, уборщица, дворник, сторож, охранник, контролер, вахтерша, нянечка, сиделка, репетиторство, массовка, съемки в кино, моделинг, хостес, аниматор, тату модель, сварщик вахта, монтажник вахта,
разнорабочий вахта, север вахта, водитель вахта, повар вахта, горничная вахта, работа в охране, работа на складе, работа в магазине, работа в кафе, работа в ресторане, работа в отеле, работа в такси, работа курьером,
работа на пвз, менеджер пвз, оператор пвз, работа с детьми, работа для мам, подработка вечером, подработка в выходные, фриланс заказы, биржа фриланса, ищу специалиста рф, заказы на ремонт, заказы на стройку,
ищу исполнителя, заказы для мастеров, внимание всем, срочное сообщение, экстренное оповещение, воздушная тревога, ракетная опасность, беспилотники, бпла, дроны в небе, работа пво, прилеты, отбой тревоги,
сирены, убежище, бомбоубежище, укрытия карта, пункт временного размещения, пвр, эвакуационный поезд, гуманитарный коридор, комендантский час, блокпост, проверка документов, перекрыта улица, дтп сейчас,
пробка онлайн, гололедица, занос на трассе, туман, штормовое предупреждение, уровень воды, паводок, ледоход, лесной пожар, дым в городе, запах гари, выбросы, экология, радиация, качество воздуха, отключение отопления,
прорыв трубы, нет газа, нет интернета, сбой связи, обрыв проводов, упало дерево, открытый люк, стая собак, агрессивные собаки, бешенство, клещи, карантин, вспышка, мошенничество схема, звонят мошенники,
фальшивые деньги, закладчики, наркотики стоп, потерялся ребенок, внимание розыск, ориентировка, фоторобот, угнали авто, угон, украли велосипед, украли телефон, карманник в автобусе, хулиганы в парке, пожарная часть,
оперативный штаб, сводки с мест, экстренные службы, телефон доверия, горячая вода отключение, плановое отключение, аварийная служба, водоканал авария, теплосети, электросети, обрыв лэп, подтопление, сель, лавина,
землетрясение, толчки, магнитные бури, шквал, град, ливни, заторы на дорогах, гололед на трассе, снежные заносы, чистка дорог, реагенты, ямочный ремонт, сбили человека, наезд на пешехода, горит дом, горит лес,
взрыв газа, кто куда, с кем пойти, ищу компанию на вечер, кто в кино, кто в бар, кто на кофе, кто в зал, напарник в зал, спарринг партнер, поиграть в футбол, поиграть в волейбол, поиграть в баскетбол, настольный теннис где,
бильярд компания, покер клуб, мафия игра, бункер игра, настольные игры вечер, квиз, квизы, мозгобойня, что где когда, быстрые свидания, спиддейтинг, клуб по интересам, книжный клуб, разговорный клуб английский, языковой обмен,
танцы, сальса, бачата, кизомба, хип хоп танцы, студия танцев, вокал студия, хор, джем сейшн, квартирник, опен эйр, рейв, афтепати, вписка, коттедж на сутки, баня на дровах, чан, поход выходного дня, пвд, сплав на байдарках,
сапборды, сапы, каяки, велопробег, ночная покатушка, мотосезон, открытие сезона, закрытие сезона, автоклуб, сходка, автосходка, автопробег, фотопрогулка, скетч встреча, пикник, экоактивисты, раздельный сбор, своп, книгообмен,
буккроссинг, фримаркет, дармарка, гараж сейл, маркет выходного дня, ярмарка мастеров, фестиваль еды, уличная еда, стритфуд, дегустация, винный клуб, чайный клуб, киноклуб, ночной кинопоказ, автокинотеатр, стендап вечер,
открытый микрофон юмор, караоке батл, клуб любителей, фанаты, фан клуб, коллекционеры, нумизматика, филателия, моделизм, лего, страйкбольный клуб, пейнтбол клуб, лазертаг, тир, лучный тир, конный клуб, верховая езда,
что происходит, что случилось, почему так, куда катится, за гранью, на самом деле, без купюр, по факту, по делу, как есть, из первых уст, от очевидцев, с места событий, прямой эфир, онлайн камера, вебкамеры, вебки города,
вид сверху, аэросъемка, новости с колес, утренний дайджест, вечерняя сводка, итоги дня, итоги недели, главное за день, за сутки, пульс района, голос улицы, подслушка района, слито в сеть, утекло в сеть, кадры дня,
видео дня, фото дня, мем дня, цитата дня, тема дня, обсуждение дня, опрос, голосование, петиция, сбор подписей, обращение к властям, горячая линия, приемная, жалоба мэру, ответ администрации, пресс служба, официальный канал,
верифицированный, резервный канал, запасной канал, новый канал, переехали сюда, чат бот, предложка, прислать новость, бот обратной связи, админ, сотрудничество реклама, прайс на рекламу, взаимопиар, вп, меги, сетка каналов,
папка с каналами, каталог каналов, подборка каналов, топ каналов, рейтинг каналов, черный рынок, теневой канал, закрытый доступ, приват, вип канал, закрытка, по заявкам, вход по ссылке, инвайт, без спама, правила чата,
флуд запрещен, барахолка без правил, свободная стена, доска почета, герои города, люди города, лица города, история города, старые фото, ретро фото, архив города, как было раньше, ностальгия, достопримечательности города"""

CITY_SEARCH_KEYWORDS: List[str] = list(dict.fromkeys(
    k.strip() for k in _RAW_CITY_KEYWORDS.replace("\n", " ").split(",") if k.strip()
))


def _ensure_tg_search_cache_table():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tg_search_cache (
                norm_query TEXT PRIMARY KEY,
                query_display TEXT NOT NULL,
                mode TEXT NOT NULL,
                data_json TEXT NOT NULL,
                items_count INTEGER DEFAULT 0,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.commit()


def _normalize_search_cache_key(raw_query: str) -> str:
    return " ".join(raw_query.strip().lower().split())


def _load_tg_search_cache(raw_query: str) -> Optional[dict]:
    norm_q = _normalize_search_cache_key(raw_query)
    if not norm_q:
        return None
    try:
        _ensure_tg_search_cache_table()
        with sqlite3.connect(DB_PATH) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT query_display, mode, data_json, updated_at FROM tg_search_cache WHERE norm_query = ?",
                (norm_q,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            q_disp, mode, data_json, updated_at = row
            payload = json.loads(data_json)
            payload["query"] = q_disp
            payload["mode"] = mode
            payload["updated_at"] = updated_at
            return payload
    except Exception as e:
        print(f"[tg_search_cache load] {e}")
        return None


def _save_tg_search_cache(raw_query: str, mode: str, sess: dict):
    norm_q = _normalize_search_cache_key(raw_query)
    if not norm_q:
        return
    try:
        _ensure_tg_search_cache_table()
        payload = {
            "items": sess.get("items", []),
            "all_parsed_pub_links": sess.get("all_parsed_pub_links", []),
            "all_parsed_invites": sess.get("all_parsed_invites", []),
            "all_parsed_mentions": sess.get("all_parsed_mentions", []),
            "source_link_pairs": sess.get("source_link_pairs", []),
        }
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute("""
                INSERT INTO tg_search_cache (norm_query, query_display, mode, data_json, items_count, updated_at)
                VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(norm_query) DO UPDATE SET
                    query_display = excluded.query_display,
                    mode = excluded.mode,
                    data_json = excluded.data_json,
                    items_count = excluded.items_count,
                    updated_at = CURRENT_TIMESTAMP
            """, (norm_q, raw_query.strip(), mode, json.dumps(payload, ensure_ascii=False), len(payload["items"])))
            conn.commit()
    except Exception as e:
        print(f"[tg_search_cache save] {e}")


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
            client = await asyncio.wait_for(_connect_telethon_with_fallback(sess), timeout=16.0)
        except Exception:
            client = None
        if not client:
            return None
        try:
            authorized = await asyncio.wait_for(client.is_user_authorized(), timeout=8.0)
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
                    self.cooldown_until[acc_id] = now + 20.0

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
    if flt == "closed_comments":
        return [x for x in items if (not x["is_chat"]) and (not x["comments_open"])]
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
    cnt_closed = sum(1 for x in all_items if (not x["is_chat"]) and (not x["comments_open"]))
    parsed_links_cnt = len(sess.get("all_parsed_pub_links", [])) + len(sess.get("all_parsed_invites", []))

    flt_titles = {
        "all": "Все",
        "channels": "Только каналы",
        "chats": "Только чаты",
        "open_comments": "С открытыми комментариями",
        "closed_comments": "С закрытыми комментариями",
    }

    cache_note = ""
    if sess.get("from_cache") and sess.get("updated_at"):
        cache_note = f"\nБаза (обновлено: {format_datetime(sess['updated_at'])})"

    lines = [
        f"<b>Поиск:</b> <code>{html.escape(sess['query'])}</code>{cache_note}",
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
    if page >= 5:
        nav_row.append(InlineKeyboardButton(text="<< -5", callback_data=f"tg_s_page:{search_key}:{page - 5}"))
    elif page > 0:
        nav_row.append(InlineKeyboardButton(text="<< 1", callback_data=f"tg_s_page:{search_key}:0"))
    if page > 0:
        nav_row.append(InlineKeyboardButton(text="Назад", callback_data=f"tg_s_page:{search_key}:{page - 1}"))
    nav_row.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="tg_s_noop"))
    if page < total_pages - 1:
        nav_row.append(InlineKeyboardButton(text="Вперед", callback_data=f"tg_s_page:{search_key}:{page + 1}"))
    if page + 5 < total_pages:
        nav_row.append(InlineKeyboardButton(text="+5 >>", callback_data=f"tg_s_page:{search_key}:{page + 5}"))
    elif page < total_pages - 1:
        nav_row.append(InlineKeyboardButton(text=f"{total_pages} >>", callback_data=f"tg_s_page:{search_key}:{total_pages - 1}"))

    kb_rows = []
    if total > per_page:
        kb_rows.append(nav_row)

    kb_rows.append([
        InlineKeyboardButton(text=f"{'[x] ' if flt == 'all' else ''}Все ({cnt_all})", callback_data=f"tg_s_filt:{search_key}:all"),
        InlineKeyboardButton(text=f"{'[x] ' if flt == 'channels' else ''}Каналы ({cnt_ch})", callback_data=f"tg_s_filt:{search_key}:channels"),
    ])
    kb_rows.append([
        InlineKeyboardButton(text=f"{'[x] ' if flt == 'chats' else ''}Чаты ({cnt_chat})", callback_data=f"tg_s_filt:{search_key}:chats"),
        InlineKeyboardButton(text=f"{'[x] ' if flt == 'open_comments' else ''}Откр. комм ({cnt_open})", callback_data=f"tg_s_filt:{search_key}:open_comments"),
    ])
    kb_rows.append([
        InlineKeyboardButton(text=f"{'[x] ' if flt == 'closed_comments' else ''}Закр. комм ({cnt_closed})", callback_data=f"tg_s_filt:{search_key}:closed_comments"),
    ])
    kb_rows.append([
        InlineKeyboardButton(text="Скачать .txt", callback_data=f"tg_s_txt:{search_key}"),
        InlineKeyboardButton(text="Только ссылки .txt", callback_data=f"tg_s_links:{search_key}"),
    ])
    kb_rows.append([
        InlineKeyboardButton(text="Обновить поиск", callback_data=f"tg_s_refresh:{search_key}"),
        InlineKeyboardButton(text="Новый поиск", callback_data="menu:tg_search"),
    ])
    kb_rows.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])

    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=kb_rows)


def _build_tg_search_txt(sess: dict, flt: str = "all", links_only: bool = False) -> str:
    filtered = _filter_tg_search_items(sess["items"], flt)
    if links_only:
        return "\n".join(x["link"] for x in filtered)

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


def _prompt_tg_search_modes(keyword: str, user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    req_key = f"sp_{user_id}_{int(time.time()) % 1000000}"
    tg_search_pending_inputs[req_key] = keyword
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Быстрый поиск (~30 ключей)", callback_data=f"tg_s_start:{req_key}:fast")],
        [InlineKeyboardButton(text=f"Глубокий поиск ({len(CITY_SEARCH_KEYWORDS)} ключей)", callback_data=f"tg_s_start:{req_key}:deep")],
        [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")],
    ])
    return f"<b>Запрос:</b> <code>{html.escape(keyword)}</code>\n\nВыберите режим поиска:", kb


@dp.callback_query(F.data == "menu:tg_search")
async def start_tg_channel_search(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return
    await state.set_state(ChannelSearchSG.waiting_for_keyword)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    await callback.message.answer(
        "<b>Поиск каналов и чатов</b>\n\nВведите город (или несколько через запятую) либо ключевое слово:",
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

    cached = _load_tg_search_cache(keyword)
    if cached and cached.get("items"):
        search_key = f"s_{message.from_user.id}_{int(time.time()) % 100000}"
        tg_search_sessions[search_key] = {
            "query": cached["query"],
            "owner_id": message.from_user.id,
            "items": cached["items"],
            "all_parsed_pub_links": cached.get("all_parsed_pub_links", []),
            "all_parsed_invites": cached.get("all_parsed_invites", []),
            "all_parsed_mentions": cached.get("all_parsed_mentions", []),
            "source_link_pairs": cached.get("source_link_pairs", []),
            "filter": "all",
            "page": 0,
            "from_cache": True,
            "updated_at": cached.get("updated_at", ""),
        }
        text, kb = _render_tg_search_page(search_key, 0)
        await message.answer(text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
        return

    text, kb = _prompt_tg_search_modes(keyword, message.from_user.id)
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("tg_s_refresh:"))
async def tg_search_refresh_callback(callback: types.CallbackQuery):
    if not await check_access(callback):
        return
    await callback.answer()
    search_key = callback.data.split(":", 1)[1]
    sess = tg_search_sessions.get(search_key)
    if not sess:
        await callback.message.answer("Запрос устарел. Начните новый поиск.")
        return
    text, kb = _prompt_tg_search_modes(sess["query"], callback.from_user.id)
    await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")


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
        await callback.message.edit_text("Запрос устарел.")
        return
    status_msg = await callback.message.edit_text(
        f"Запуск поиска ({'глубокий' if mode == 'deep' else 'быстрый'}) по запросу <code>{html.escape(keyword)}</code>...",
        parse_mode="HTML",
    )
    asyncio.create_task(run_tg_keyword_search(callback.message, callback.from_user, keyword, status_msg, mode=mode))


@dp.callback_query(F.data.startswith("stop_tg_search:"))
async def stop_tg_channel_search_callback(callback: types.CallbackQuery):
    task_key = callback.data.split(":", 1)[1]
    if task_key in active_tg_search_tasks:
        active_tg_search_tasks[task_key] = False
        await callback.answer("Останавливаю и выгружаю...", show_alert=True)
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
    search_key = callback.data.split(":", 1)[1]
    sess = tg_search_sessions.get(search_key)
    if not sess or (not sess["items"] and not sess.get("all_parsed_pub_links")):
        await callback.answer("Нет данных для выгрузки", show_alert=True)
        return
    await callback.answer()

    flt = sess.get("filter", "all")
    txt_data = _build_tg_search_txt(sess, flt=flt, links_only=False)
    doc = BufferedInputFile(txt_data.encode("utf-8"), filename=f"search_{flt}_{search_key}.txt")
    await callback.message.answer_document(
        doc,
        caption=f"Выгрузка по запросу <b>{html.escape(sess['query'])}</b> ({flt})",
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("tg_s_links:"))
async def tg_search_export_links_callback(callback: types.CallbackQuery):
    if not await check_access(callback):
        return
    search_key = callback.data.split(":", 1)[1]
    sess = tg_search_sessions.get(search_key)
    if not sess or not sess["items"]:
        await callback.answer("Нет данных для выгрузки", show_alert=True)
        return

    flt = sess.get("filter", "all")
    txt_data = _build_tg_search_txt(sess, flt=flt, links_only=True)
    if not txt_data.strip():
        await callback.answer("По фильтру пусто", show_alert=True)
        return
    await callback.answer()
    doc = BufferedInputFile(txt_data.encode("utf-8"), filename=f"links_{flt}_{search_key}.txt")
    await callback.message.answer_document(doc, caption=f"Только ссылки ({flt})")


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
    search_key = f"s_{actor.id}_{int(time.time()) % 100000}"
    active_tg_search_tasks[search_key] = True
    task_uid = f"tgs:{search_key}"
    register_active_task(task_uid, "Поиск каналов", actor.id, f"{keyword[:30]} ({mode})", f"task_stop:{task_uid}")
    stop_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Стоп и выгрузить", callback_data=f"stop_tg_search:{search_key}")]
    ])

    queries = _build_search_queries(keyword, mode=mode)
    found_chats: Dict[int, Channel] = {}
    used_acc_labels: List[str] = []
    last_acc_id: Optional[int] = None
    last_acc_label: str = "Нет"

    ROTATE_EVERY_QUERIES = 18
    EMPTY_STREAK_ROTATE = 12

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
                            f"<b>Этап 1/3: Ожидание отката лимитов ({int(wait_sec)} сек)...</b>\n"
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
                res = await asyncio.wait_for(client(TgContactsSearchRequest(q=sub_q, limit=100)), timeout=10.0)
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
                        f"<b>Этап 1/3: Поиск «{html.escape(keyword)}»</b>\n\n"
                        f"Запросов: <b>{q_idx} / {len(queries)}</b>\n"
                        f"Найдено каналов/чатов: <b>{len(found_chats)}</b>\n"
                        f"Аккаунт: <code>{html.escape(rotator.acc_label)}</code>\n"
                        f"Свободно акков: <b>{ready_cnt}/{alive_cnt}</b>",
                        reply_markup=stop_kb,
                        parse_mode="HTML",
                    )
                except Exception:
                    pass

            await asyncio.sleep(random.uniform(0.35, 0.65) if len(entries) > 1 else random.uniform(0.65, 0.95))

        if GetChannelRecommendationsRequest and active_tg_search_tasks.get(search_key, False) and found_chats:
            city_tokens = [c.strip().lower() for c in re.split(r'[,\n;]+', keyword) if c.strip()]
            seed_channels = [
                ch for ch in found_chats.values()
                if isinstance(ch, Channel) and getattr(ch, "broadcast", False)
            ]
            seed_channels.sort(key=lambda c: getattr(c, "participants_count", 0) or 0, reverse=True)
            for seed_ch in seed_channels[:30]:
                if not active_tg_search_tasks.get(search_key, False):
                    break
                client, _ = await rotator.ensure_client(force_rotate=False, max_wait_sec=15.0)
                if not client:
                    break
                try:
                    rec_res = await asyncio.wait_for(client(GetChannelRecommendationsRequest(channel=seed_ch)), timeout=8.0)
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
                    await asyncio.sleep(0.25)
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
                f"По запросу <b>{html.escape(keyword)}</b> публичных каналов/чатов не найдено.",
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

            client, _ = await rotator.ensure_client(force_rotate=(c_idx > 0 and c_idx % 25 == 0 and len(entries) > 1), max_wait_sec=20.0)
            if client:
                try:
                    if isinstance(ch, Channel):
                        full_res = await asyncio.wait_for(client(GetFullChannelRequest(ch)), timeout=8.0)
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
                        async for msg_item in client.iter_messages(ch, limit=10):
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
                        f"<b>Этап 3/3: Парсинг подписчиков и ссылок...</b>\n\n"
                        f"Обработано: <b>{c_idx + 1} / {len(to_inspect)}</b> (всего: {len(candidates_sorted)})\n"
                        f"Спарсено ссылок: <b>{len(all_pub_links) + len(all_invites)}</b>",
                        reply_markup=stop_kb,
                        parse_mode="HTML",
                    )
                except Exception:
                    pass
            await asyncio.sleep(0.08)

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
        sess_obj = {
            "query": keyword,
            "owner_id": actor.id,
            "items": items,
            "all_parsed_pub_links": all_pub_links,
            "all_parsed_invites": all_invites,
            "all_parsed_mentions": all_mentions,
            "source_link_pairs": source_link_pairs,
            "filter": "all",
            "page": 0,
            "from_cache": False,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        tg_search_sessions[search_key] = sess_obj
        _save_tg_search_cache(keyword, mode, sess_obj)

        await notify_admin(
            actor,
            "Поиск каналов/чатов",
            target=f"{keyword} ({mode})",
            account_label=", ".join(used_acc_labels[:3]) if used_acc_labels else last_acc_label,
            details=f"Каналов/чатов: {len(items)} | Ссылок: {len(all_pub_links) + len(all_invites)}",
            acc_id=last_acc_id,
        )

        text, kb = _render_tg_search_page(search_key, 0)
        await status_msg.edit_text(text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)

        txt_data = _build_tg_search_txt(tg_search_sessions[search_key], flt="all")
        doc = BufferedInputFile(txt_data.encode("utf-8"), filename=f"channels_links_{search_key}.txt")
        await message_target.answer_document(
            doc,
            caption=(
                f"<b>Выгрузка «{html.escape(keyword)}»</b>\n"
                f"Каналов/чатов: <b>{len(items)}</b> | Ссылок: <b>{len(all_pub_links)}</b> | Инвайтов: <b>{len(all_invites)}</b>"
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
        unregister_active_task(task_uid)
        await rotator.close_current()

# =========================================================
# РАССЫЛКА (ЛС / КОММЕНТАРИИ КАНАЛОВ + ОТЛОЖЕННЫЙ СТАРТ)
# =========================================================

mailing_pending_configs: Dict[str, dict] = {}


@dp.callback_query(F.data == "menu:mailing")
async def start_mailing_menu(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.answer()
    if not await check_access(callback):
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="В ЛС", callback_data="mail_type:dm")],
        [InlineKeyboardButton(text="В комментарии каналов", callback_data="mail_type:channels")],
        [InlineKeyboardButton(text="История рассылок", callback_data="mail:history")],
        [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")],
    ])
    await callback.message.answer("<b>Рассылка</b>\n\nВыберите режим:", reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("mail_type:"))
async def select_mailing_type(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    m_mode = callback.data.split(":")[1]
    accs = get_shared_pool_accounts(preferred_owner_id=callback.from_user.id)
    if not accs and not SYSTEM_SESSION_ENV:
        await safe_edit_text(callback.message, "Причина: нет доступных аккаунтов в пуле.")
        return
    await state.update_data(mail_mode=m_mode)
    buttons = []
    for r in accs[:20]:
        acc_id, phone, _, _, fn, ln, un, em, _, _, _ = r
        lbl = format_account_display_name(phone, fn, ln, un, em)
        buttons.append([InlineKeyboardButton(text=lbl[:55], callback_data=f"mail_acc:{acc_id}")])
    if SYSTEM_SESSION_ENV:
        buttons.append([InlineKeyboardButton(text="Системный аккаунт", callback_data="mail_acc:0")])
    buttons.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])

    title = "Рассылка в ЛС" if m_mode == "dm" else "Рассылка в комментарии каналов"
    await safe_edit_text(callback.message, f"<b>{title}</b>\n\nВыберите аккаунт для старта:", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@dp.callback_query(F.data.startswith("mail_acc:"))
async def select_mailing_account(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    acc_id = int(callback.data.split(":")[1])
    data = await state.get_data()
    m_mode = data.get("mail_mode", "dm")
    preloaded = data.get("preloaded_targets")
    await state.update_data(mail_acc_id=acc_id)
    if preloaded:
        await state.update_data(mail_targets=preloaded)
        await state.set_state(MailingSG.waiting_for_text)
        await safe_edit_text(callback.message, f"Целей: {len(preloaded)}\n\nОтправьте текст (поддерживается {{спинтакс}}):")
        return
    await state.set_state(MailingSG.waiting_for_targets)
    hint = "список @username или ссылок на ЛС" if m_mode == "dm" else "ссылки на каналы (текстом или .txt файл)"
    await safe_edit_text(callback.message, f"Отправьте {hint}:", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]))


@dp.message(MailingSG.waiting_for_targets, F.text | F.document)
async def process_mailing_targets(message: types.Message, state: FSMContext):
    raw_lines = []
    if message.document:
        if not (message.document.file_name and message.document.file_name.lower().endswith(('.txt', '.csv'))):
            await message.answer("Отправьте .txt файл.")
            return
        fp = os.path.join(TEMP_PHOTOS_DIR, f"mail_t_{message.from_user.id}.txt")
        if not await download_tg_file(message.document, destination=fp):
            await message.answer(f"Причина: {html.escape(LAST_TG_DL_ERR or 'не удалось загрузить файл из Telegram')}", parse_mode="HTML")
            return
        try:
            with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                raw_lines = f.readlines()
        finally:
            if os.path.exists(fp):
                os.remove(fp)
    elif message.text:
        raw_lines = message.text.splitlines()

    data = await state.get_data()
    m_mode = data.get("mail_mode", "dm")
    targets = []
    for ln in raw_lines:
        raw_s = _clean_tg_target_line(ln)
        if not raw_s or raw_s.lower().startswith("id:"):
            continue
        if m_mode == "channels":
            if "+" in raw_s or "joinchat/" in raw_s:
                continue
            slug = re.sub(r'^https?://(www\.)?(t\.me|telegram\.me|telegram\.dog)/', '', raw_s, flags=re.IGNORECASE)
            slug = re.sub(r'^(t\.me|telegram\.me|telegram\.dog)/', '', slug, flags=re.IGNORECASE)
            slug = slug.split("/")[0].split("?")[0].lstrip("@").strip()
            if slug and len(slug) >= 4:
                targets.append(slug)
        else:
            slug = raw_s.replace("https://t.me/", "").replace("http://t.me/", "").replace("t.me/", "").split("/")[0].split("?")[0].lstrip("@")
            if slug and not slug.lower().endswith("bot"):
                targets.append(f"@{slug}")

    targets = list(dict.fromkeys(targets))
    if not targets:
        await message.answer("Список пуст. Отправьте корректные ссылки/@username:")
        return

    await state.update_data(mail_targets=targets)
    await state.set_state(MailingSG.waiting_for_text)
    await message.answer(f"Целей: {len(targets)}\n\nОтправьте текст сообщения (поддерживается {{спинтакс}}):")


@dp.message(MailingSG.waiting_for_text, F.text)
async def process_mailing_text(message: types.Message, state: FSMContext):
    await state.update_data(mail_text=message.text)
    await state.set_state(MailingSG.waiting_for_media)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Без медиа", callback_data="mail_skip_media")],
        [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")],
    ])
    await message.answer("Отправьте медиа (фото/видео/файл) или нажмите «Без медиа»:", reply_markup=kb)


@dp.callback_query(MailingSG.waiting_for_media, F.data == "mail_skip_media")
async def skip_mailing_media(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.update_data(mail_media=[])
    await _show_mailing_confirm(callback.message, callback.from_user.id, state)


@dp.message(MailingSG.waiting_for_media, F.photo | F.video | F.document)
async def process_mailing_media(message: types.Message, state: FSMContext):
    ts = int(time.time())
    if message.photo:
        dest = os.path.join(MAILING_MEDIA_DIR, f"mm_{message.from_user.id}_{ts}.jpg")
        ok = await download_tg_file(message.photo[-1], destination=dest)
    elif message.video:
        dest = os.path.join(MAILING_MEDIA_DIR, f"mm_{message.from_user.id}_{ts}.mp4")
        ok = await download_tg_file(message.video, destination=dest)
    else:
        ext = os.path.splitext(message.document.file_name or "file.bin")[1]
        dest = os.path.join(MAILING_MEDIA_DIR, f"mm_{message.from_user.id}_{ts}{ext}")
        ok = await download_tg_file(message.document, destination=dest)

    if not ok:
        await message.answer(f"Причина: {html.escape(LAST_TG_DL_ERR or 'не удалось загрузить медиа')}", parse_mode="HTML")
        return
    await state.update_data(mail_media=[dest])
    await _show_mailing_confirm(message, message.from_user.id, state)


async def _show_mailing_confirm(target_msg: types.Message, user_id: int, state: FSMContext):
    data = await state.get_data()
    cfg_key = f"mc_{user_id}_{int(time.time()) % 1000000}"
    mailing_pending_configs[cfg_key] = {
        "mode": data.get("mail_mode", "dm"),
        "acc_id": int(data.get("mail_acc_id", 0)),
        "targets": data.get("mail_targets", []),
        "text": data.get("mail_text", ""),
        "media": data.get("mail_media", []),
        "delay": "20-35",
        "skip_dup": True,
        "schedule_sec": 0,
        "schedule_label": "Сейчас",
    }
    await state.clear()
    txt, kb = _render_mailing_confirm(cfg_key)
    await target_msg.answer(txt, reply_markup=kb, parse_mode="HTML")


def _render_mailing_confirm(cfg_key: str) -> tuple[str, InlineKeyboardMarkup]:
    cfg = mailing_pending_configs.get(cfg_key)
    if not cfg:
        return "Запрос устарел.", InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]])
    d = cfg["delay"]
    sd = cfg["skip_dup"]
    sc = cfg.get("schedule_sec", 0)
    sc_lbl = cfg.get("schedule_label", "Сейчас")
    m_lbl = "ЛС" if cfg["mode"] == "dm" else "Комментарии каналов (без вступления)"
    acc_row = get_account_by_id(cfg["acc_id"]) if cfg["acc_id"] > 0 else None
    acc_lbl = f"+{acc_row[2]}" if acc_row else "Системный"

    text = (
        f"<b>Подтверждение рассылки</b>\n\n"
        f"Режим: <b>{m_lbl}</b>\n"
        f"Аккаунт: <b>{acc_lbl}</b>\n"
        f"Целей: <b>{len(cfg['targets'])}</b> | Медиа: {'Да' if cfg['media'] else 'Нет'}\n"
        f"Задержка: <b>{d} сек</b> | Пропуск повторов: <b>{'Да' if sd else 'Нет'}</b>\n"
        f"Запуск: <b>{html.escape(sc_lbl)}</b>\n\n"
        f"<code>{html.escape(cfg['text'][:220])}</code>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=f"{'[x] ' if d == '15-25' else ''}15-25с", callback_data=f"mail_cfg:{cfg_key}:d:15-25"),
            InlineKeyboardButton(text=f"{'[x] ' if d == '20-35' else ''}20-35с", callback_data=f"mail_cfg:{cfg_key}:d:20-35"),
            InlineKeyboardButton(text=f"{'[x] ' if d == '45-80' else ''}45-80с", callback_data=f"mail_cfg:{cfg_key}:d:45-80"),
        ],
        [
            InlineKeyboardButton(text=f"{'[x] ' if sc == 0 else ''}Сейчас", callback_data=f"mail_cfg:{cfg_key}:sc:0"),
            InlineKeyboardButton(text=f"{'[x] ' if sc == 900 else ''}+15м", callback_data=f"mail_cfg:{cfg_key}:sc:900"),
            InlineKeyboardButton(text=f"{'[x] ' if sc == 3600 else ''}+1ч", callback_data=f"mail_cfg:{cfg_key}:sc:3600"),
            InlineKeyboardButton(text="ЧЧ:ММ", callback_data=f"mail_sched_custom:{cfg_key}"),
        ],
        [
            InlineKeyboardButton(text=f"Пропуск повторов: {'Вкл' if sd else 'Выкл'}", callback_data=f"mail_cfg:{cfg_key}:dup:1"),
        ],
        [InlineKeyboardButton(text="Запустить", callback_data=f"mail_go:{cfg_key}")],
        [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")],
    ])
    return text, kb


@dp.callback_query(F.data.startswith("mail_cfg:"))
async def mailing_cfg_toggle(callback: types.CallbackQuery):
    await callback.answer()
    _, cfg_key, kind, val = callback.data.split(":")
    cfg = mailing_pending_configs.get(cfg_key)
    if not cfg:
        return
    if kind == "d":
        cfg["delay"] = val
    elif kind == "dup":
        cfg["skip_dup"] = not cfg["skip_dup"]
    elif kind == "sc":
        sec = int(val)
        cfg["schedule_sec"] = sec
        if sec == 0:
            cfg["schedule_label"] = "Сейчас"
        else:
            start_dt = (datetime.now() + timedelta(seconds=sec)).strftime("%d.%m %H:%M")
            cfg["schedule_label"] = f"через {sec // 60} мин ({start_dt})"
    txt, kb = _render_mailing_confirm(cfg_key)
    await safe_edit_text(callback.message, txt, reply_markup=kb)


@dp.callback_query(F.data.startswith("mail_sched_custom:"))
async def mailing_schedule_custom_prompt(callback: types.CallbackQuery, state: FSMContext):
    await callback.answer()
    cfg_key = callback.data.split(":", 1)[1]
    if cfg_key not in mailing_pending_configs:
        await safe_edit_text(callback.message, "Запрос устарел.")
        return
    await state.update_data(schedule_cfg_key=cfg_key)
    await state.set_state(MailingSG.waiting_for_schedule)
    await callback.message.answer(
        "Укажите время запуска по серверу (текущее время сервера: "
        f"<b>{datetime.now().strftime('%H:%M')}</b>)\n"
        "Формат: <code>18:30</code> или <code>+45м</code> / <code>+2ч</code>:",
        parse_mode="HTML",
    )


def _parse_schedule_input(raw_str: str) -> tuple[Optional[int], str]:
    s = (raw_str or "").strip().lower()
    m_rel = re.match(r'^\+?(\d+)\s*([мmчh])$', s)
    if m_rel:
        val = int(m_rel.group(1))
        unit = m_rel.group(2)
        sec = val * 3600 if unit in ("ч", "h") else val * 60
        if sec <= 0 or sec > 7 * 86400:
            return None, ""
        dt_str = (datetime.now() + timedelta(seconds=sec)).strftime("%d.%m %H:%M")
        return sec, f"через {val}{'ч' if unit in ('ч', 'h') else 'м'} ({dt_str})"

    m_hm = re.match(r'^(\d{1,2})[:.](\d{2})$', s)
    if m_hm:
        hh, mm = int(m_hm.group(1)), int(m_hm.group(2))
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            return None, ""
        now = datetime.now()
        target = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        sec = int((target - now).total_seconds())
        return sec, f"в {target.strftime('%d.%m %H:%M')}"

    return None, ""


@dp.message(MailingSG.waiting_for_schedule, F.text)
async def process_mailing_schedule_input(message: types.Message, state: FSMContext):
    data = await state.get_data()
    cfg_key = data.get("schedule_cfg_key", "")
    cfg = mailing_pending_configs.get(cfg_key)
    if not cfg:
        await state.clear()
        await message.answer("Запрос устарел.")
        return
    sec, lbl = _parse_schedule_input(message.text)
    if sec is None:
        await message.answer("Неверный формат. Введите например <code>18:30</code> или <code>+45м</code>:", parse_mode="HTML")
        return
    cfg["schedule_sec"] = sec
    cfg["schedule_label"] = lbl
    await state.clear()
    txt, kb = _render_mailing_confirm(cfg_key)
    await message.answer(txt, reply_markup=kb, parse_mode="HTML")


@dp.callback_query(F.data.startswith("mail_go:"))
async def mailing_launch_cb(callback: types.CallbackQuery):
    await callback.answer()
    cfg_key = callback.data.split(":", 1)[1]
    cfg = mailing_pending_configs.pop(cfg_key, None)
    if not cfg:
        await safe_edit_text(callback.message, "Запрос устарел.")
        return

    acc_row = get_account_by_id(cfg["acc_id"]) if cfg["acc_id"] > 0 else None
    acc_phone = f"+{acc_row[2]}" if acc_row else "Системный"
    m_id = create_mailing_record(
        callback.from_user.id, acc_phone, cfg["targets"], cfg["text"], cfg["media"],
        auto_rotate=0, mail_mode=cfg["mode"],
    )
    d_parts = [float(x) for x in cfg["delay"].split("-")]
    sched_sec = int(cfg.get("schedule_sec", 0))
    info_txt = f"Рассылка #{m_id} запланирована ({cfg.get('schedule_label', '')})." if sched_sec > 0 else f"Рассылка #{m_id} запущена."
    await safe_edit_text(callback.message, info_txt, reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]))
    asyncio.create_task(
        run_background_mailing(
            callback.from_user,
            mailing_id=m_id,
            targets=cfg["targets"],
            mail_text=cfg["text"],
            media_files=cfg["media"],
            acc_id=cfg["acc_id"],
            mail_mode=cfg["mode"],
            delay_min=d_parts[0],
            delay_max=d_parts[1],
            skip_dup=cfg["skip_dup"],
            start_delay_sec=sched_sec,
        )
    )


@dp.callback_query(F.data == "mail:history")
async def show_mailing_history(callback: types.CallbackQuery):
    await callback.answer()
    rows = get_user_mailings(callback.from_user.id, limit=15)
    buttons = []
    lines = ["<b>История рассылок</b>\n"]
    if not rows:
        lines.append("История пуста.")
    else:
        for r in rows:
            m_id, phone, st, total, succ, fail, prev, started, _, m_mode = r
            m_lbl = "Комменты" if m_mode == "channels" else "ЛС"
            lines.append(f"• #{m_id} [{m_lbl} | {st}] {succ}/{total} (ош: {fail})")
            buttons.append([InlineKeyboardButton(text=f"#{m_id} {m_lbl} ({succ}/{total}) [{st}]", callback_data=f"mail_item:{m_id}")])
        buttons.append([InlineKeyboardButton(text="Очистить историю", callback_data="mail:clear_hist")])
    buttons.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])
    await safe_edit_text(callback.message, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@dp.callback_query(F.data == "mail:clear_hist")
async def clear_mailing_hist_cb(callback: types.CallbackQuery):
    clear_user_mailings(callback.from_user.id)
    await callback.answer("Очищено", show_alert=True)
    await show_mailing_history(callback)


@dp.callback_query(F.data.startswith("mail_item:"))
async def show_mailing_item(callback: types.CallbackQuery):
    await callback.answer()
    m_id = int(callback.data.split(":")[1])
    row = get_mailing_by_id(m_id, callback.from_user.id)
    if not row:
        await safe_edit_text(callback.message, "Не найдено.")
        return
    _, phone, st, total, succ, fail, _, started, ended, _, cur_idx, _, mail_text, _, m_mode = row
    text = (
        f"<b>Рассылка #{m_id}</b>\n\n"
        f"Режим: {'Комментарии' if m_mode == 'channels' else 'ЛС'}\n"
        f"Аккаунт: {html.escape(phone)} | Статус: {st}\n"
        f"Прогресс: {cur_idx}/{total} (успешно: {succ}, ошибок: {fail})\n"
        f"Старт: {format_datetime(started)}\n\n"
        f"<code>{html.escape((mail_text or '')[:250])}</code>"
    )
    buttons = []
    if st in ("stopped", "paused", "error") and cur_idx < total:
        accs = get_shared_pool_accounts(preferred_owner_id=callback.from_user.id)
        for a in accs[:6]:
            buttons.append([InlineKeyboardButton(text=f"Продолжить с +{a[1]}", callback_data=f"mail_cont:{m_id}:{a[0]}")])
    buttons.append([InlineKeyboardButton(text="Удалить", callback_data=f"mail_del:{m_id}")])
    buttons.append([InlineKeyboardButton(text="Назад", callback_data="mail:history")])
    await safe_edit_text(callback.message, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@dp.callback_query(F.data.startswith("mail_del:"))
async def del_mailing_item_cb(callback: types.CallbackQuery):
    m_id = int(callback.data.split(":")[1])
    delete_mailing_record(m_id, callback.from_user.id)
    await callback.answer("Удалено")
    await show_mailing_history(callback)


@dp.callback_query(F.data.startswith("stop_mail:"))
async def stop_mailing_cb(callback: types.CallbackQuery):
    m_id = int(callback.data.split(":")[1])
    active_mailing_tasks[m_id] = False
    await callback.answer("Останавливаю...")


@dp.callback_query(F.data.startswith("mail_stop_fin:"))
async def stop_paused_mailing_cb(callback: types.CallbackQuery):
    m_id = int(callback.data.split(":")[1])
    await callback.answer("Остановлено")
    p_state = paused_mailing_states.pop(m_id, None)
    if p_state:
        finish_mailing_record(m_id, p_state["success"], p_state["failed"], "stopped")
        rem = p_state["targets"][p_state["idx"]:]
        await safe_edit_text(
            callback.message,
            f"<b>Рассылка #{m_id} остановлена</b>\nУспешно: {p_state['success']} | Ошибок: {p_state['failed']} | Остаток: {len(rem)}",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        )
        if rem:
            doc = BufferedInputFile("\n".join(rem).encode("utf-8"), filename=f"mailing_remaining_{m_id}.txt")
            await callback.message.answer_document(doc, caption=f"Неотправленный остаток ({len(rem)})")
    else:
        row = get_mailing_by_id(m_id, callback.from_user.id)
        if row:
            finish_mailing_record(m_id, row[4], row[5], "stopped")
        await safe_edit_text(callback.message, f"Рассылка #{m_id} остановлена.")


@dp.callback_query(F.data.startswith("mail_cont:"))
async def continue_mailing_with_acc_cb(callback: types.CallbackQuery):
    await callback.answer()
    parts = callback.data.split(":")
    if len(parts) != 3:
        return
    _, m_id_s, acc_id_s = parts
    m_id, new_acc_id = int(m_id_s), int(acc_id_s)
    p_state = paused_mailing_states.pop(m_id, None)
    if p_state:
        targets = p_state["targets"]
        mail_text = p_state["mail_text"]
        media_files = p_state["media_files"]
        m_mode = p_state["mail_mode"]
        start_idx = p_state["idx"]
        succ = p_state["success"]
        fail = p_state["failed"]
        d_min = p_state["delay_min"]
        d_max = p_state["delay_max"]
        skip_dup = p_state["skip_dup"]
        tried_ids = p_state["tried_ids"]
    else:
        row = get_mailing_by_id(m_id, callback.from_user.id)
        if not row:
            await safe_edit_text(callback.message, "Рассылка не найдена.")
            return
        _, _, _, _, succ, fail, _, _, _, t_json, start_idx, med_json, mail_text, _, m_mode = row
        targets = json.loads(t_json or "[]")
        media_files = json.loads(med_json or "[]")
        d_min, d_max, skip_dup, tried_ids = 20.0, 35.0, True, set()

    await safe_edit_text(callback.message, f"Продолжаю рассылку #{m_id} с позиции {start_idx}...")
    asyncio.create_task(
        run_background_mailing(
            callback.from_user,
            mailing_id=m_id,
            targets=targets,
            mail_text=mail_text,
            media_files=media_files,
            acc_id=new_acc_id,
            mail_mode=m_mode,
            delay_min=d_min,
            delay_max=d_max,
            skip_dup=skip_dup,
            start_index=start_idx,
            init_success=succ,
            init_failed=fail,
            tried_ids=tried_ids,
        )
    )


async def run_background_mailing(
    actor: types.User,
    mailing_id: int,
    targets: List[str],
    mail_text: str,
    media_files: List[str],
    acc_id: int = 0,
    mail_mode: str = "dm",
    delay_min: float = 20.0,
    delay_max: float = 35.0,
    skip_dup: bool = True,
    start_index: int = 0,
    init_success: int = 0,
    init_failed: int = 0,
    tried_ids: Optional[set] = None,
    start_delay_sec: int = 0,
):
    user_id = actor.id
    active_mailing_tasks[mailing_id] = True
    task_uid = f"mail:{mailing_id}"
    register_active_task(task_uid, f"Рассылка #{mailing_id}", user_id, f"{'Комменты' if mail_mode == 'channels' else 'ЛС'} ({len(targets)})", f"task_stop:{task_uid}")
    tried_acc_ids = set(tried_ids or set())
    stop_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Остановить", callback_data=f"stop_mail:{mailing_id}")]])
    client = None

    try:
        if start_delay_sec > 0:
            update_mailing_progress(mailing_id, init_success, init_failed, start_index, "scheduled")
            target_dt = (datetime.now() + timedelta(seconds=start_delay_sec)).strftime("%d.%m %H:%M")
            status_msg = await bot.send_message(
                user_id,
                f"Рассылка #{mailing_id} отложена.\nСтарт запланирован на <b>{target_dt}</b>.",
                reply_markup=stop_kb,
                parse_mode="HTML",
            )
            rem_wait = start_delay_sec
            while rem_wait > 0:
                if not active_mailing_tasks.get(mailing_id, False):
                    finish_mailing_record(mailing_id, init_success, init_failed, "stopped")
                    await safe_edit_text(status_msg, f"Запланированная рассылка #{mailing_id} отменена.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]))
                    return
                step = min(5, rem_wait)
                await asyncio.sleep(step)
                rem_wait -= step
            await safe_edit_text(status_msg, f"Рассылка #{mailing_id}: подключение...", reply_markup=stop_kb)
        else:
            status_msg = await bot.send_message(user_id, f"Рассылка #{mailing_id}: подключение...", reply_markup=stop_kb)

        sess_str = ""
        acc_phone = "Системный"
        if acc_id == 0:
            sess_str = SYSTEM_SESSION_ENV
        else:
            acc_row = get_account_by_id(acc_id)
            if acc_row:
                acc_phone = f"+{acc_row[2]}"
                sess_str = acc_row[3]

        is_auth = False
        try:
            client = await _connect_telethon_with_fallback(sess_str) if sess_str else None
            if client:
                is_auth = await asyncio.wait_for(client.is_user_authorized(), timeout=10.0)
        except Exception:
            is_auth = False

        if not client or not is_auth:
            if client:
                try:
                    await client.disconnect()
                except Exception:
                    pass
                client = None
            if acc_id > 0:
                update_account_status_in_db(acc_id, "[ERR]")
            finish_mailing_record(mailing_id, init_success, init_failed, "error")
            await safe_edit_text(status_msg, f"Причина: не удалось подключиться к аккаунту {acc_phone}.")
            return

        update_account_last_mailed(acc_id)
        if start_index == 0:
            await notify_admin(
                actor,
                f"Запуск рассылки #{mailing_id} ({'Комменты' if mail_mode == 'channels' else 'ЛС'})",
                target=f"Целей: {len(targets)}",
                account_label=acc_phone,
                acc_id=acc_id,
            )

        success = init_success
        failed = init_failed
        skipped_dup = 0
        errors_log: List[str] = []

        for i in range(start_index, len(targets)):
            if not active_mailing_tasks.get(mailing_id, False):
                finish_mailing_record(mailing_id, success, failed, "stopped")
                rem = targets[i:]
                await safe_edit_text(
                    status_msg,
                    f"<b>Рассылка #{mailing_id} остановлена</b>\nУспешно: {success} | Ошибок: {failed} | Повторы: {skipped_dup}",
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
                )
                if rem:
                    doc = BufferedInputFile("\n".join(rem).encode("utf-8"), filename=f"mailing_remaining_{mailing_id}.txt")
                    await bot.send_document(user_id, doc, caption=f"Остаток ({len(rem)})")
                return

            target = targets[i]
            if skip_dup and is_target_already_sent(mail_mode, target):
                skipped_dup += 1
                update_mailing_progress(mailing_id, success, failed, i + 1, "running", acc_phone)
                continue

            msg_to_send = apply_spintax(mail_text)
            valid_media = [m for m in media_files if m and os.path.exists(m)]

            try:
                if mail_mode == "channels":
                    ch_ent = None
                    try:
                        res_ch = await client(ResolveUsernameRequest(target))
                        if getattr(res_ch, "chats", None):
                            ch_ent = res_ch.chats[0]
                    except Exception:
                        pass
                    if not ch_ent:
                        ch_ent = await client.get_entity(target)

                    last_post = None
                    async for post_m in client.iter_messages(ch_ent, limit=5):
                        if not getattr(post_m, "action", None):
                            last_post = post_m
                            break
                    if not last_post:
                        failed += 1
                        errors_log.append(f"{target}: в канале нет постов")
                        continue

                    replies_obj = getattr(last_post, "replies", None)
                    if not replies_obj or not getattr(replies_obj, "comments", False):
                        failed += 1
                        errors_log.append(f"{target}: комментарии в канале закрыты")
                        continue

                    if valid_media:
                        await client.send_file(ch_ent, valid_media[0], caption=msg_to_send, comment_to=last_post.id)
                    else:
                        await client.send_message(ch_ent, msg_to_send, comment_to=last_post.id)
                else:
                    ent = await client.get_entity(target.lstrip("@"))
                    if valid_media:
                        await client.send_file(ent, valid_media[0], caption=msg_to_send)
                    else:
                        await client.send_message(ent, msg_to_send)

                success += 1
                mark_target_sent(mail_mode, target)

            except (PeerFloodError, FloodWaitError) as fl_err:
                update_account_status_in_db(acc_id, "[WARN]")
                tried_acc_ids.add(acc_id)
                update_mailing_progress(mailing_id, success, failed, i, "paused", acc_phone)

                pool_rows = get_shared_pool_accounts(preferred_owner_id=user_id)
                other_accs = [r for r in pool_rows if r[0] not in tried_acc_ids and r[7] != "[ERR]"]
                paused_mailing_states[mailing_id] = {
                    "targets": targets,
                    "mail_text": mail_text,
                    "media_files": media_files,
                    "mail_mode": mail_mode,
                    "idx": i,
                    "success": success,
                    "failed": failed,
                    "delay_min": delay_min,
                    "delay_max": delay_max,
                    "skip_dup": skip_dup,
                    "tried_ids": tried_acc_ids,
                }
                btns = []
                for oa in other_accs[:10]:
                    btns.append([InlineKeyboardButton(text=f"Продолжить с +{oa[1]}", callback_data=f"mail_cont:{mailing_id}:{oa[0]}")])
                btns.append([InlineKeyboardButton(text="Остановить и выгрузить остаток", callback_data=f"mail_stop_fin:{mailing_id}")])

                reason = _format_tg_err_reason(fl_err)
                await safe_edit_text(
                    status_msg,
                    f"<b>Пауза рассылки #{mailing_id} ({i}/{len(targets)})</b>\n\n"
                    f"Причина: {reason} на {acc_phone}\n"
                    f"Успешно: {success} | Ошибок: {failed}\n\n"
                    + ("Выберите аккаунт для продолжения:" if other_accs else "Свободных аккаунтов нет."),
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=btns),
                )
                return

            except Exception as e:
                failed += 1
                errors_log.append(f"{target}: {_format_tg_err_reason(e)}")

            update_mailing_progress(mailing_id, success, failed, i + 1, "running", acc_phone)
            if (i + 1) % 3 == 0 or i == len(targets) - 1:
                try:
                    await safe_edit_text(
                        status_msg,
                        f"<b>Рассылка #{mailing_id} ({i + 1}/{len(targets)})</b>\n"
                        f"Аккаунт: {acc_phone}\n"
                        f"Успешно: {success} | Ошибок: {failed} | Повторов: {skipped_dup}",
                        reply_markup=stop_kb,
                    )
                except Exception:
                    pass
            await asyncio.sleep(random.uniform(delay_min, delay_max))

        finish_mailing_record(mailing_id, success, failed, "finished")
        await safe_edit_text(
            status_msg,
            f"<b>Рассылка #{mailing_id} завершена</b>\n\n"
            f"Успешно: {success}\nОшибок: {failed}\nПовторы: {skipped_dup}",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]),
        )
        if errors_log:
            doc_err = BufferedInputFile("\n".join(errors_log).encode("utf-8"), filename=f"mailing_errors_{mailing_id}.txt")
            await bot.send_document(user_id, doc_err, caption=f"Причины ошибок ({len(errors_log)})")
    except Exception as e:
        finish_mailing_record(mailing_id, init_success, init_failed, "error")
        try:
            await bot.send_message(user_id, f"Ошибка рассылки #{mailing_id}: {html.escape(str(e))}", parse_mode="HTML")
        except Exception:
            pass
    finally:
        active_mailing_tasks.pop(mailing_id, None)
        unregister_active_task(task_uid)
        if client:
            try:
                await client.disconnect()
            except Exception:
                pass

# =========================================================
# УНИВЕРСАЛЬНЫЙ ЗАГРУЗЧИК ВИДЕО
# =========================================================

SUPPORTED_VIDEO_DOMAINS = [
    "tiktok.com", "douyin.com", "reddit.com", "redd.it",
    "bilibili.com", "b23.tv", "youtube.com", "youtu.be",
    "instagram.com", "instagr.am", "pin.it", "pinterest.com",
    "x.com", "twitter.com", "facebook.com", "fb.watch",
    "threads.net", "kuaishou.com", "vimeo.com",
    "vk.com", "vk.ru", "vk.me", "vkvideo.ru",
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
        p += (8 + 8 + 4 + 4 + 8) if version == 1 else (4 + 4 + 4 + 4 + 4)
        p += 8 + 2 + 2 + 2 + 2 + 36
        if p + 8 > len(data):
            return 0, 0
        w = int.from_bytes(data[p:p+4], "big") >> 16
        h = int.from_bytes(data[p+4:p+8], "big") >> 16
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
        w, h, dur, rotation = 0, 0, 0, 0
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
            for sd in (s.get('side_data_list', []) or []):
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
    except Exception:
        pass
    w, h = await asyncio.to_thread(_parse_mp4_dimensions_sync, file_path)
    return w, h, 0


async def apply_faststart(input_path: str) -> str:
    ffmpeg_ok = bool(_FFMPEG_BIN and (os.path.exists(_FFMPEG_BIN) or shutil.which("ffmpeg")))
    if not ffmpeg_ok:
        return input_path
    base, _ = os.path.splitext(input_path)
    output_path = f"{base}_fast.mp4"
    cmd = [_FFMPEG_BIN, "-y", "-i", input_path, "-c", "copy", "-movflags", "+faststart", output_path]
    try:
        proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        await asyncio.wait_for(proc.communicate(), timeout=60.0)
        if os.path.exists(output_path) and os.path.getsize(output_path) > 1000:
            return output_path
    except Exception:
        pass
    return input_path


async def optimize_and_compress_video(input_path: str) -> str:
    ffmpeg_ok = bool(_FFMPEG_BIN and (os.path.exists(_FFMPEG_BIN) or shutil.which("ffmpeg")))
    if not ffmpeg_ok or os.path.getsize(input_path) > 200 * 1024 * 1024:
        return input_path
    base, _ = os.path.splitext(input_path)
    compressed_path = f"{base}_opt.mp4"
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


def get_vk_video_info(url: str) -> tuple[Optional[dict], str]:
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
                return None, "видео не найдено или недоступно"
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
            if not available_qualities:
                return None, "подходящие видеоформаты не найдены"
            return {
                'title': info.get('title', 'VK Video'),
                'duration': info.get('duration', 0),
                'qualities': available_qualities,
                'clean_url': clean_url,
            }, ""
    except Exception as e:
        return None, str(e)[:150]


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
        except Exception:
            pass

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
    session_kwargs = {'headers': base_headers, 'timeout': timeout, 'connector': connector or aiohttp.TCPConnector(ssl=False)}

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
        except Exception:
            pass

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
            except Exception:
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
        except Exception:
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


def download_vk_video_sync_worker(url: str, output_path: str, quality: str, progress_dict: dict) -> tuple[bool, str]:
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
            return True, ""
        base, _ = os.path.splitext(output_path)
        for ext in ['.mp4', '.mkv', '.webm']:
            if os.path.exists(base + ext):
                if base + ext != output_path:
                    shutil.move(base + ext, output_path)
                return True, ""
        return False, "файл после скачивания не обнаружен"
    except Exception as e:
        return False, str(e)[:150]


async def start_vk_video_download_flow(message: types.Message, video_url: str):
    status_msg = await message.answer("Анализ VK-видео...")
    vk_info, err_reason = await asyncio.to_thread(get_vk_video_info, video_url)
    if not vk_info:
        await safe_edit_text(status_msg, f"Причина: {html.escape(err_reason)}")
        return
    qualities = vk_info['qualities']
    req_key = f"vk_{message.from_user.id}_{int(time.time()) % 1000000}"
    vk_pending_requests[req_key] = vk_info
    buttons = []
    for h in sorted(qualities.keys(), reverse=True):
        size_str = f"~{int(qualities[h]['size_mb'])} МБ" if qualities[h]['size_mb'] > 0 else "HD"
        buttons.append([InlineKeyboardButton(text=f"{h}p ({size_str})", callback_data=f"vk_dl:{req_key}:{h}")])
    buttons.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])
    dur_min = int((vk_info.get('duration') or 0) // 60)
    await safe_edit_text(
        status_msg,
        f"Видео VK: <b>{html.escape(vk_info['title'][:50])}</b>\nДлительность: {dur_min} мин.\nВыберите качество:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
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
        await safe_edit_text(callback.message, "Ссылка устарела.")
        return
    clean_url = req_data['clean_url']
    q_info = req_data.get('qualities', {}).get(quality_int, {})
    direct_url = q_info.get('url')
    size_mb = q_info.get('size_mb', 0)
    protocol = q_info.get('protocol', '') or ''
    extra_headers = q_info.get('http_headers', {})

    status_msg = await callback.message.edit_text("Скачивание: 0.0%")
    output_path = os.path.join(TEMP_PHOTOS_DIR, f"vk_{callback.from_user.id}_{int(time.time())}.mp4")
    progress_dict = {'percent': 0.0}

    async def progress_loop():
        last_val = -1
        while True:
            await asyncio.sleep(1.0)
            val = progress_dict['percent']
            if val > 0 and round(val, 1) != last_val:
                last_val = round(val, 1)
                try:
                    await safe_edit_text(status_msg, f"Скачивание: {val:.1f}%")
                except Exception:
                    pass

    updater = asyncio.create_task(progress_loop())
    final_file = None
    ok = False
    err_reason = "ошибка скачивания"
    try:
        is_hls = 'm3u8' in protocol.lower() or 'dash' in protocol.lower()
        if is_hls:
            ok, err_reason = await asyncio.to_thread(download_vk_video_sync_worker, clean_url, output_path, quality, progress_dict)
        else:
            if direct_url:
                try:
                    ok = await download_vk_parallel(direct_url, output_path, size_mb, extra_headers=extra_headers, progress_dict=progress_dict, num_connections=16)
                except Exception:
                    ok = False
            if not ok:
                ok, err_reason = await asyncio.to_thread(download_vk_video_sync_worker, clean_url, output_path, quality, progress_dict)
        updater.cancel()
        if ok and os.path.exists(output_path) and os.path.getsize(output_path) > 1000:
            await safe_edit_text(status_msg, "Обработка и отправка...")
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
            await safe_edit_text(status_msg, f"Причина: {html.escape(err_reason)}")
    except Exception as e:
        await safe_edit_text(status_msg, f"Причина: {html.escape(str(e)[:150])}")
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


def download_video_sync(url: str, output_template: str, quality: str = "best") -> tuple[Optional[str], str, str]:
    is_audio = (quality == "audio")
    is_youtube = any(x in url.lower() for x in ["youtube.com", "youtu.be"])
    ydl_opts = {
        'outtmpl': output_template if not is_audio else output_template.replace(".%(ext)s", ".mp3"),
        'noplaylist': True,
        'quiet': True,
        'no_warnings': True,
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
                return None, "", "информация о видео не получена"
            filename = ydl.prepare_filename(info)
            base, _ = os.path.splitext(filename)
            for ext in ['.mp4', '.mkv', '.webm', '.jpg', '.png', '.mp3']:
                if os.path.exists(base + ext):
                    m_type = "audio" if ext == ".mp3" else ("photo" if ext in ['.jpg', '.png'] else "video")
                    return base + ext, m_type, ""
            return None, "", "файл после загрузки не найден"
        except Exception as e:
            return None, "", str(e)[:150]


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
    async with aiohttp.ClientSession(headers=headers, timeout=aiohttp.ClientTimeout(total=15)) as session:
        for r_base in ["https://redlib.tux.pizza", "https://redlib.catsarch.com"]:
            try:
                sub_path = clean_real_url.replace("https://www.reddit.com", "").replace("https://reddit.com", "")
                async with session.get(f"{r_base}{sub_path}.json") as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        post_data = data[0]["data"]["children"][0]["data"]
                        if post_data.get("is_video") and post_data.get("secure_media"):
                            hls_url = post_data["secure_media"]["reddit_video"].get("fallback_url") or post_data["secure_media"]["reddit_video"].get("hls_url")
                            if hls_url:
                                base_url = hls_url.split("?")[0].rsplit("/", 1)[0]
                                temp_v, temp_a = output_path.replace(".mp4", "_v.mp4"), output_path.replace(".mp4", "_a.mp4")
                                async with session.get(f"{base_url}/DASH_720.mp4") as vr, session.get(f"{base_url}/DASH_AUDIO_128.mp4") as ar:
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
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25)) as session:
        if story_match:
            try:
                api_url = f"https://api.storiesig.info/api/story?username={story_match.group(1)}&media_id={story_match.group(2)}"
                async with session.get(api_url, headers=headers) as resp:
                    if resp.status == 200:
                        s_data = await resp.json()
                        direct_url = s_data.get("video_url") or s_data.get("image_url") or s_data.get("url")
                        if direct_url:
                            target_file = output_path if not any(direct_url.lower().endswith(ext) for ext in [".jpg", ".png", ".webp"]) else output_path.replace(".mp4", ".jpg")
                            async with session.get(direct_url, headers=headers) as v_resp:
                                if v_resp.status == 200:
                                    with open(target_file, "wb") as f:
                                        f.write(await v_resp.read())
                                    if os.path.exists(target_file):
                                        return target_file, "photo" if target_file.endswith(".jpg") else "video"
            except Exception:
                pass
        for base in ["https://co.wuk.sh", "https://api.cobalt.tools", "https://cobalt-api.kwiatekm.tokyo"]:
            try:
                async with session.post(f"{base}/", json={"url": clean_url, "videoQuality": "max"}, headers={"Accept": "application/json", "Content-Type": "application/json", "User-Agent": headers["User-Agent"]}) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        direct_url = data.get("url")
                        if not direct_url and isinstance(data.get("picker"), list) and len(data["picker"]) > 0:
                            direct_url = data["picker"][0].get("url")
                        if direct_url:
                            target_file = output_path if not any(direct_url.lower().endswith(ext) for ext in [".jpg", ".png", ".webp"]) else output_path.replace(".mp4", ".jpg")
                            async with session.get(direct_url, headers=headers) as v_resp:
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
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25)) as session:
        try:
            async with session.post("https://www.tikwm.com/api/", data={"url": url, "hd": 1}, headers=headers) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    video_url = data.get("data", {}).get("play") or data.get("data", {}).get("wmplay")
                    if video_url:
                        async with session.get(video_url, headers=headers) as vid_resp:
                            if vid_resp.status == 200:
                                with open(output_path, "wb") as f:
                                    f.write(await vid_resp.read())
                                return True
        except Exception:
            pass
    return False


async def download_telegram_story(user_id: int, url: str, output_path: str) -> tuple[Optional[str], str, str]:
    match = re.search(r't\.me/([a-zA-Z0-9_]+)/s/(\d+)', url) or re.search(r't\.me/c/(\d+)/s/(\d+)', url)
    if not match:
        return None, "", "некорректная ссылка на историю"
    client, should_disconnect = await get_parser_client(user_id)
    if not client:
        return None, "", "нет рабочего аккаунта в пуле"
    try:
        peer_entity = int(match.group(1)) if match.group(1).isdigit() else await client.get_input_entity(match.group(1))
        if GetStoriesByIDRequest:
            res = await client(GetStoriesByIDRequest(peer=peer_entity, id=[int(match.group(2))]))
            if getattr(res, 'stories', []):
                media = getattr(res.stories[0], 'media', None)
                if media:
                    downloaded = await client.download_media(media, file=output_path)
                    if downloaded and os.path.exists(downloaded):
                        return downloaded, ("photo" if downloaded.lower().endswith(('.jpg', '.png')) else "video"), ""
            return None, "", "история удалена или истекла"
        return None, "", "метод историй не поддерживается версией Telethon"
    except Exception as e:
        return None, "", _format_tg_err_reason(e)
    finally:
        if should_disconnect:
            try:
                await client.disconnect()
            except Exception:
                pass


@dp.callback_query(F.data.startswith("yt_dl:"))
async def process_youtube_download_choice(callback: types.CallbackQuery):
    await callback.answer()
    parts = callback.data.split(":")
    if len(parts) != 3:
        return
    _, req_key, quality = parts
    yt_url = yt_pending_requests.pop(req_key, None)
    if not yt_url:
        await safe_edit_text(callback.message, "Ссылка устарела.")
        return
    status_msg = await callback.message.edit_text("Скачиваю с YouTube...")
    action_type = "upload_document" if quality == "audio" else "upload_video"
    action_task = asyncio.create_task(keep_upload_action(callback.message.chat.id, action_type))
    timestamp = int(time.time())
    output_template = os.path.join(TEMP_PHOTOS_DIR, f"yt_{callback.from_user.id}_{timestamp}_%(id)s.%(ext)s")
    downloaded_file = None
    final_file = None
    try:
        downloaded_file, m_type, err_msg = await asyncio.to_thread(download_youtube_with_quality, yt_url, output_template, quality)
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
            await safe_edit_text(status_msg, f"Причина: {html.escape(err_msg or 'не удалось скачать')}")
    except Exception as e:
        await safe_edit_text(status_msg, f"Причина: {html.escape(str(e)[:150])}")
    finally:
        action_task.cancel()
        for path in [downloaded_file, final_file]:
            if path and os.path.exists(path):
                try:
                    os.remove(path)
                except Exception:
                    pass


async def _run_general_video_download(message: types.Message, video_url: str, is_tg_story: bool = False):
    url_lower = video_url.lower()
    if any(x in url_lower for x in ["youtube.com", "youtu.be"]):
        req_key = f"yt_{message.from_user.id}_{int(time.time()) % 1000000}"
        yt_pending_requests[req_key] = video_url
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="1080p", callback_data=f"yt_dl:{req_key}:1080"), InlineKeyboardButton(text="720p", callback_data=f"yt_dl:{req_key}:720")],
            [InlineKeyboardButton(text="480p", callback_data=f"yt_dl:{req_key}:480"), InlineKeyboardButton(text="360p", callback_data=f"yt_dl:{req_key}:360")],
            [InlineKeyboardButton(text="MP3", callback_data=f"yt_dl:{req_key}:audio")],
            [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")],
        ])
        await message.answer("Выберите качество:", reply_markup=kb)
        return

    action_task = asyncio.create_task(keep_upload_action(message.chat.id, "upload_video"))
    timestamp = int(time.time())
    output_template = os.path.join(TEMP_PHOTOS_DIR, f"vid_{message.from_user.id}_{timestamp}_%(id)s.%(ext)s")
    temp_file = os.path.join(TEMP_PHOTOS_DIR, f"vid_{message.from_user.id}_{timestamp}.mp4")
    downloaded_file = None
    final_file = None
    media_type = "video"
    err_reason = ""
    is_tiktok = any(x in url_lower for x in ["tiktok.com", "douyin.com"])
    is_instagram = any(x in url_lower for x in ["instagram.com", "instagr.am"])
    is_reddit = any(x in url_lower for x in ["reddit.com", "redd.it"])
    try:
        if is_tg_story:
            downloaded_file, media_type, err_reason = await download_telegram_story(message.from_user.id, video_url, temp_file)
        elif is_reddit:
            downloaded_file, media_type = await download_reddit_media(video_url, temp_file)
        elif is_instagram:
            downloaded_file, media_type = await download_instagram_direct(video_url, temp_file)
        elif is_tiktok:
            if await download_tiktok_direct(video_url, temp_file):
                downloaded_file = temp_file
        if not downloaded_file and not is_tg_story:
            downloaded_file, media_type, err_reason = await asyncio.to_thread(download_video_sync, video_url, output_template)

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
        elif err_reason:
            await message.answer(f"Причина: {html.escape(err_reason)}")
    except Exception as e:
        await message.answer(f"Причина: {html.escape(str(e)[:150])}")
    finally:
        action_task.cancel()
        for path in [downloaded_file, final_file, temp_file]:
            if path and os.path.exists(path):
                try:
                    os.remove(path)
                except Exception:
                    pass

# =========================================================
# УМНЫЙ АВТО-ОБРАБОТЧИК ССЫЛОК, ТЕКСТА И .TXT ФАЙЛОВ
# =========================================================

def _looks_like_phones(lines: List[str]) -> List[str]:
    phones = []
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        digits = re.sub(r'[^\d]', '', s)
        if re.search(r'[a-zA-Zа-яА-Я]', s):
            return []
        has_phone_fmt = s.startswith("+") or ("-" in s) or ("(" in s) or (len(digits) == 11 and digits[0] in ("7", "8")) or (len(digits) >= 10 and digits.startswith(("380", "375", "99", "44", "49")))
        if not has_phone_fmt:
            return []
        norm = normalize_phone_number(s)
        if norm:
            phones.append(s)
    return phones


def _extract_tg_list_from_text(raw_text: str) -> List[str]:
    out = []
    for ln in raw_text.splitlines():
        s = _clean_tg_target_line(ln)
        if not s:
            continue
        if s.startswith("@") or "t.me/" in s.lower() or "telegram.me/" in s.lower():
            if "t.me/+" in s.lower() or "joinchat/" in s.lower():
                continue
            slug = re.sub(r'^https?://(www\.)?(t\.me|telegram\.me|telegram\.dog)/', '', s, flags=re.IGNORECASE)
            slug = re.sub(r'^(t\.me|telegram\.me|telegram\.dog)/', '', slug, flags=re.IGNORECASE)
            slug = slug.split("/")[0].split("?")[0].lstrip("@").strip()
            if slug and not slug.lower().endswith("bot"):
                out.append(f"@{slug}")
    return list(dict.fromkeys(out))


@dp.callback_query(F.data.startswith("auto_act:"))
async def handle_auto_detected_action(callback: types.CallbackQuery, state: FSMContext):
    if not await check_access(callback):
        return
    await callback.answer()
    parts = callback.data.split(":")
    if len(parts) != 3:
        return
    _, req_key, act = parts
    payload = auto_pending_actions.pop(req_key, None)
    if not payload:
        await safe_edit_text(callback.message, "Запрос устарел.")
        return

    kind = payload["kind"]
    if kind == "phones":
        status_msg = await callback.message.edit_text("Поиск...")
        await execute_phone_search_process(callback.from_user, payload["raw"], status_msg)
        return

    if kind == "tg_list":
        tg_list = payload["items"]
        if act == "clean":
            raw_src = payload.get("raw") or "\n".join(tg_list)
            cleaned, st = _clean_tg_base_content(raw_src)
            if not cleaned:
                await safe_edit_text(callback.message, "Валидных @username или ID не найдено.")
                return
            doc = BufferedInputFile("\n".join(cleaned).encode("utf-8"), filename=f"clean_base_{callback.from_user.id}.txt")
            await callback.message.answer_document(
                doc,
                caption=f"Очищено: <b>{st['clean']}</b> (дублей: {st['dups']}, ботов: {st['bots']})",
                parse_mode="HTML",
            )
            try:
                await callback.message.delete()
            except Exception:
                pass
        elif act == "masslook":
            status_msg = await callback.message.edit_text(f"Масслукинг: {len(tg_list)}...")
            clean_targets = [x.lstrip("@") for x in tg_list]
            asyncio.create_task(run_masslooking_process(callback.from_user, callback.message, clean_targets, status_msg))
        elif act in ("mail_dm", "mail_ch"):
            m_mode = "dm" if act == "mail_dm" else "channels"
            pre_t = tg_list if m_mode == "dm" else [x.lstrip("@") for x in tg_list]
            accs = get_shared_pool_accounts(preferred_owner_id=callback.from_user.id)
            if not accs and not SYSTEM_SESSION_ENV:
                await safe_edit_text(callback.message, "Причина: нет доступных аккаунтов в пуле.")
                return
            await state.update_data(mail_mode=m_mode, preloaded_targets=pre_t)
            buttons = []
            for r in accs[:20]:
                lbl = format_account_display_name(r[1], r[4], r[5], r[6], r[7])
                buttons.append([InlineKeyboardButton(text=lbl[:55], callback_data=f"mail_acc:{r[0]}")])
            if SYSTEM_SESSION_ENV:
                buttons.append([InlineKeyboardButton(text="Системный аккаунт", callback_data="mail_acc:0")])
            buttons.append([InlineKeyboardButton(text="Закрыть", callback_data="menu:close")])
            await safe_edit_text(callback.message, f"База: {len(pre_t)}\nВыберите аккаунт для старта:", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
        elif act == "invite":
            await state.update_data(preloaded_users=tg_list)
            await state.set_state(InvitingSG.waiting_for_target_chat)
            await safe_edit_text(callback.message, f"База: {len(tg_list)}\nОтправьте ссылку или @username целевого чата:", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Закрыть", callback_data="menu:close")]]))


@dp.message(StateFilter(None), F.document)
async def smart_auto_document_handler(message: types.Message):
    if not await check_access(message):
        return
    fname = (message.document.file_name or "").lower()
    if not fname.endswith((".txt", ".csv")):
        return

    fp = os.path.join(TEMP_PHOTOS_DIR, f"auto_doc_{message.from_user.id}_{int(time.time())}.txt")
    if not await download_tg_file(message.document, destination=fp):
        await message.answer(f"Причина: {html.escape(LAST_TG_DL_ERR or 'не удалось загрузить файл из Telegram')}", parse_mode="HTML")
        return
    try:
        with open(fp, "r", encoding="utf-8", errors="ignore") as f:
            raw_text = f.read()
    finally:
        if os.path.exists(fp):
            try:
                os.remove(fp)
            except Exception:
                pass

    lines = [l.strip() for l in raw_text.splitlines() if l.strip()]
    if not lines:
        await message.answer("Файл пуст.")
        return

    has_vk_marker = ("vk.com/" in raw_text.lower() or "vk.ru/" in raw_text.lower() or any(re.match(r'^(id|club|public)\d+$', l, re.IGNORECASE) for l in lines[:10]))
    if has_vk_marker:
        vk_slugs = _extract_vk_slugs_from_text(raw_text)
        if vk_slugs:
            status_msg = await message.answer(f"Проверка VK ({len(vk_slugs)})...")
            asyncio.create_task(execute_vk_action(message.from_user, message, vk_slugs, "check", status_msg))
            return

    req_key = f"ad_{message.from_user.id}_{int(time.time()) % 1000000}"

    phones = _looks_like_phones(lines)
    if phones:
        auto_pending_actions[req_key] = {"kind": "phones", "raw": raw_text}
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"Найти в Telegram ({len(phones)})", callback_data=f"auto_act:{req_key}:phones")],
            [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")],
        ])
        await message.answer(f"Номера телефонов ({len(phones)}):", reply_markup=kb)
        return

    tg_list = _extract_tg_list_from_text(raw_text)
    if tg_list:
        auto_pending_actions[req_key] = {"kind": "tg_list", "items": tg_list, "raw": raw_text}
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Масслукинг сторис", callback_data=f"auto_act:{req_key}:masslook")],
            [InlineKeyboardButton(text="Рассылка в ЛС", callback_data=f"auto_act:{req_key}:mail_dm")],
            [InlineKeyboardButton(text="Рассылка в комменты каналов", callback_data=f"auto_act:{req_key}:mail_ch")],
            [InlineKeyboardButton(text="Инвайтинг", callback_data=f"auto_act:{req_key}:invite")],
            [InlineKeyboardButton(text="Очистить базу (.txt)", callback_data=f"auto_act:{req_key}:clean")],
            [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")],
        ])
        await message.answer(f"База Telegram ({len(tg_list)}):", reply_markup=kb)


@dp.message(StateFilter(None), F.text)
async def smart_auto_text_handler(message: types.Message):
    text = (message.text or "").strip()
    if not text or text.startswith("/"):
        return
    if not await check_access(message):
        return

    text_low = text.lower()

    if ("t.me/" in text_low or "telegram.me/" in text_low) and "/s/" in text_low:
        m_st = re.search(r'https?://[^\s<>"]+', text)
        story_url = m_st.group(0) if m_st else f"https://{text.lstrip('/')}"
        await _run_general_video_download(message, story_url, is_tg_story=True)
        return

    if any(x in text_low for x in ("vk.com/", "vk.ru/", "vkvideo.ru/", "vk.me/")):
        if re.search(r'(video|clip)-?\d+_\d+', text_low) or "vkvideo.ru/video" in text_low:
            v_url = extract_supported_video_url(text)
            if v_url:
                await start_vk_video_download_flow(message, v_url)
                return

    video_url = extract_supported_video_url(text)
    if video_url and not any(x in video_url.lower() for x in ("vk.com/", "vk.ru/")):
        await _run_general_video_download(message, video_url, is_tg_story=False)
        return

    is_vk_text = (
        any(x in text_low for x in ("vk.com/", "vk.ru/"))
        or bool(re.search(r'(?m)^\s*(?:id|club|public)\d+\s*$', text_low))
    )
    if is_vk_text:
        vk_slugs = _extract_vk_slugs_from_text(text)
        if vk_slugs:
            action_mode = "check" if len(vk_slugs) > 1 else "friends"
            status_msg = await message.answer("Запуск VK...")
            asyncio.create_task(execute_vk_action(message.from_user, message, vk_slugs, action_mode, status_msg))
            return

    lines = [l.strip() for l in text.splitlines() if l.strip()]

    phones = _looks_like_phones(lines)
    if phones:
        req_key = f"aph_{message.from_user.id}_{int(time.time()) % 1000000}"
        auto_pending_actions[req_key] = {"kind": "phones", "raw": text}
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"Найти в Telegram ({len(phones)})", callback_data=f"auto_act:{req_key}:phones")],
            [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")],
        ])
        await message.answer(f"Номера ({len(phones)}):", reply_markup=kb)
        return

    if len(lines) == 1 and (
        text_low.startswith(("https://t.me/", "http://t.me/", "t.me/", "https://telegram.me/", "telegram.me/", "@", "+"))
    ):
        await show_comments_mode_prompt(message, message.from_user.id, text)
        return

    tg_list = _extract_tg_list_from_text(text)
    if len(tg_list) >= 2:
        req_key = f"atg_{message.from_user.id}_{int(time.time()) % 1000000}"
        auto_pending_actions[req_key] = {"kind": "tg_list", "items": tg_list, "raw": text}
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Масслукинг сторис", callback_data=f"auto_act:{req_key}:masslook")],
            [InlineKeyboardButton(text="Рассылка в ЛС", callback_data=f"auto_act:{req_key}:mail_dm")],
            [InlineKeyboardButton(text="Рассылка в комменты каналов", callback_data=f"auto_act:{req_key}:mail_ch")],
            [InlineKeyboardButton(text="Инвайтинг", callback_data=f"auto_act:{req_key}:invite")],
            [InlineKeyboardButton(text="Очистить базу (.txt)", callback_data=f"auto_act:{req_key}:clean")],
            [InlineKeyboardButton(text="Закрыть", callback_data="menu:close")],
        ])
        await message.answer(f"Список Telegram ({len(tg_list)}):", reply_markup=kb)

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
        init_business_db()
    except Exception as e:
        print(f"[main] init_db error: {e}")

    bot_info = await bot.get_me()
    global BOT_USERNAME, CAN_CONNECT_TO_BUSINESS
    BOT_USERNAME = bot_info.username
    CAN_CONNECT_TO_BUSINESS = getattr(bot_info, "can_connect_to_business", None)

    try:
        asyncio.create_task(auto_clean_temp_files())
    except Exception:
        pass

    try:
        await check_vk_proxy_at_startup()
    except Exception as e:
        print(f"[main] startup check error: {e}")

    try:
        await bot.delete_webhook(drop_pending_updates=True)
    except Exception as e:
        print(f"[main] delete_webhook warning: {e}")

    print(f"Бот @{BOT_USERNAME} запущен. Business Mode: {CAN_CONNECT_TO_BUSINESS}")
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
# === КОНЕЦ ЧАСТИ 4/4 ===
