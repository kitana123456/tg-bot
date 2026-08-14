import asyncio
import html
import os
import re
import random
from typing import Optional, List
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BufferedInputFile

from telethon import TelegramClient
from telethon.tl.functions.channels import JoinChannelRequest, GetFullChannelRequest
from telethon.tl.functions.messages import ImportChatInviteRequest, CheckChatInviteRequest
from telethon.tl.functions.contacts import ImportContactsRequest, DeleteContactsRequest, GetContactsRequest
from telethon.tl.types import InputPhoneContact, User
from telethon.errors import (
    UserAlreadyParticipantError,
    InviteHashInvalidError,
    InviteHashExpiredError,
    FloodWaitError,
)
from telethon.sessions import StringSession

# =========================================================
# ИНИЦИАЛИЗАЦИЯ И НАСТРОЙКИ
# =========================================================

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
API_ID = int(os.getenv("API_ID", 0)) if os.getenv("API_ID") else 0
API_HASH = os.getenv("API_HASH")
SYSTEM_SESSION_ENV = os.getenv("SYSTEM_SESSION", "")
DEFAULT_PROXY_ENV = os.getenv("DEFAULT_PROXY", "")
PROXIES_RAW_ENV = os.getenv("PROXIES_RAW", "")

TEMP_DIR = os.getenv("TEMP_PHOTOS_DIR", "temp_files")

if not BOT_TOKEN or not API_ID or not API_HASH:
    raise ValueError("Проверьте BOT_TOKEN, API_ID и API_HASH в вашем .env файле!")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

os.makedirs(TEMP_DIR, exist_ok=True)


# =========================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ И ПРОКСИ
# =========================================================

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
    """Выбирает случайный прокси из настроек."""
    if PROXIES_RAW_ENV:
        lines = [line.strip() for line in PROXIES_RAW_ENV.splitlines() if line.strip() and not line.startswith("#")]
        if lines:
            return parse_proxy(random.choice(lines))

    if DEFAULT_PROXY_ENV:
        return parse_proxy(DEFAULT_PROXY_ENV)

    return None


async def get_system_client() -> Optional[TelegramClient]:
    """Подключается к Telegram через системный аккаунт (SYSTEM_SESSION)."""
    if not SYSTEM_SESSION_ENV:
        return None

    client = TelegramClient(
        StringSession(SYSTEM_SESSION_ENV),
        API_ID,
        API_HASH,
        proxy=get_random_proxy(),
        timeout=10,
        connection_retries=2
    )

    try:
        await client.connect()
        if await client.is_user_authorized():
            return client
        await client.disconnect()
    except Exception:
        # Пробуем подключиться напрямую без прокси
        client = TelegramClient(
            StringSession(SYSTEM_SESSION_ENV),
            API_ID,
            API_HASH,
            proxy=None,
            timeout=10,
            connection_retries=2
        )
        try:
            await client.connect()
            if await client.is_user_authorized():
                return client
            await client.disconnect()
        except Exception:
            pass

    return None


def main_keyboard() -> types.ReplyKeyboardMarkup:
    """Главная клавиатура бота."""
    kb = [
        [
            types.KeyboardButton(text="🔎 Собрать комментарии"),
            types.KeyboardButton(text="📱 Поиск по номерам")
        ]
    ]
    return types.ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True)


# =========================================================
# FSM СОСТОЯНИЯ
# =========================================================

class PhoneSearchSG(StatesGroup):
    waiting_for_phones = State()

class CommentsSG(StatesGroup):
    waiting_for_link = State()


# =========================================================
# ХЭНДЛЕРЫ: START И МЕНЮ
# =========================================================

@dp.message(CommandStart())
async def start_cmd(message: types.Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "👋 <b>Добро пожаловать!</b>\n\n"
        "Бот позволяет собирать комментаторов каналов/чатов и искать аккаунты по номерам телефонов.\n"
        "Выберите нужное действие в меню ниже:",
        reply_markup=main_keyboard(),
        parse_mode="HTML"
    )


# =========================================================
# 1. ПОИСК ПО НОМЕРАМ ТЕЛЕФОНОВ
# =========================================================

@dp.message(F.text == "📱 Поиск по номерам")
async def phone_search_cmd(message: types.Message, state: FSMContext):
    await state.set_state(PhoneSearchSG.waiting_for_phones)
    await message.answer(
        "📱 <b>Поиск аккаунтов по номерам телефонов:</b>\n\n"
        "Отправьте номера телефонов <b>в столбик</b> (со знаком <code>+</code>) "
        "или загрузите <b>.txt файл</b> со списком номеров.\n\n"
        "Пример:\n"
        "<code>+79991234567</code>\n"
        "<code>+380991234567</code>",
        parse_mode="HTML"
    )


@dp.message(PhoneSearchSG.waiting_for_phones, F.text | F.document)
async def process_phone_search_input(message: types.Message, state: FSMContext):
    phones_raw = []

    if message.document:
        if not message.document.file_name.endswith(('.txt', '.csv')):
            await message.answer("❌ Пожалуйста, отправьте файл в формате .txt")
            return

        file_path = os.path.join(TEMP_DIR, f"phones_{message.from_user.id}.txt")
        await bot.download(message.document, destination=file_path)

        try:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                phones_raw = f.readlines()
        except Exception as e:
            await message.answer(f"❌ Ошибка чтения файла: {html.escape(str(e))}")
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
        phone = re.sub(r'[^\d+]', '', line_clean)
        if not phone.startswith("+"):
            phone = "+" + phone
        if len(phone) >= 8:
            cleaned_phones.append(phone)

    cleaned_phones = list(dict.fromkeys(cleaned_phones))

    if not cleaned_phones:
        await message.answer("❌ Номера телефонов не найдены. Попробуйте снова:")
        return

    status_msg = await message.answer(f"⏳ Подключение и обработка <b>{len(cleaned_phones)}</b> номеров...", parse_mode="HTML")

    client = await get_system_client()
    if not client:
        await status_msg.edit_text("❌ <b>Ошибка подключения к системному аккаунту.</b>\nПроверьте переменную SYSTEM_SESSION в .env")
        await state.clear()
        return

    results = []
    found_with_username = 0
    found_without_username = 0

    try:
        try:
            saved_contacts = await client(GetContactsRequest(hash=0))
            if hasattr(saved_contacts, 'users') and saved_contacts.users:
                await client(DeleteContactsRequest(id=[u.id for u in saved_contacts.users]))
        except Exception:
            pass

        chunk_size = 10
        for i in range(0, len(cleaned_phones), chunk_size):
            chunk = cleaned_phones[i:i + chunk_size]

            contacts_to_import = [
                InputPhoneContact(
                    client_id=idx,
                    phone=ph,
                    first_name=f"C_{idx}",
                    last_name=""
                )
                for idx, ph in enumerate(chunk)
            ]

            try:
                res = await client(ImportContactsRequest(contacts=contacts_to_import))
                users_map = {u.id: u for u in getattr(res, 'users', [])}
                imported_map = {imp.client_id: imp.user_id for imp in getattr(res, 'imported', [])}

                for idx, ph in enumerate(chunk):
                    if idx in imported_map:
                        uid = imported_map[idx]
                        u_obj = users_map.get(uid)
                        username = getattr(u_obj, 'username', None) if u_obj else None

                        if u_obj and not username:
                            try:
                                full_ent = await client.get_entity(u_obj.id)
                                username = getattr(full_ent, 'username', None)
                            except Exception:
                                pass

                        if username:
                            results.append(f"{ph}   @{username}")
                            found_with_username += 1
                        else:
                            results.append(f"{ph}   (ID: {uid})")
                            found_without_username += 1
                    else:
                        results.append(f"{ph}   (Не найден / Скрыт)")

                if getattr(res, 'users', None):
                    try:
                        await client(DeleteContactsRequest(id=[u.id for u in res.users]))
                    except Exception:
                        pass

            except FloodWaitError as e:
                await status_msg.edit_text(f"⏳ Ограничение Telegram. Ожидание {e.seconds} сек...")
                await asyncio.sleep(e.seconds)
            except Exception:
                for ph in chunk:
                    results.append(f"{ph}   (Ошибка)")

            await asyncio.sleep(2.0)

        file_content = "\n".join(results)
        doc = BufferedInputFile(
            file_content.encode("utf-8"),
            filename=f"phone_search_{message.from_user.id}.txt"
        )

        caption = (
            f"✅ <b>Поиск по номерам завершен!</b>\n\n"
            f"📱 Всего номеров: <b>{len(cleaned_phones)}</b>\n"
            f"👤 С юзернеймом: <b>{found_with_username}</b>\n"
            f"❌ Без юзернейма / скрыты: <b>{found_without_username}</b>\n\n"
            f"📁 <i>Результаты сохранены в файле.</i>"
        )

        await message.answer_document(doc, caption=caption, parse_mode="HTML")
        await status_msg.delete()

    except Exception as e:
        await status_msg.edit_text(f"❌ Произошла ошибка во время поиска:\n<code>{html.escape(str(e))}</code>", parse_mode="HTML")
    finally:
        await client.disconnect()
        await state.clear()


# =========================================================
# 2. СБОР КОММЕНТАРИЕВ И ПОДАРКОВ ПРОФИЛЯ
# =========================================================

@dp.message(F.text == "🔎 Собрать комментарии")
async def ask_channel(message: types.Message, state: FSMContext):
    await state.set_state(CommentsSG.waiting_for_link)
    await message.answer(
        "🔎 <b>Отправьте ссылку или юзернейм:</b>\n"
        "• <b>Канал / Чат</b>: соберёт комментаторов\n"
        "• <b>Профиль пользователя</b>: соберёт подаривших подарки\n\n"
        "Примеры: <code>@username</code> или <code>https://t.me/...</code>",
        parse_mode="HTML"
    )


@dp.message(CommentsSG.waiting_for_link, F.text)
async def process_channel(message: types.Message, state: FSMContext):
    text = message.text.strip()
    if not (text.startswith("https://t.me/") or text.startswith("http://t.me/") or text.startswith("@") or text.startswith("+")):
        await message.answer("❌ Неверный формат ссылки. Отправьте юзернейм (например, @channel) или ссылку.")
        return

    status_msg = await message.answer("⏳ Анализ ссылки и подключение...")

    client = await get_system_client()
    if not client:
        await status_msg.edit_text("❌ <b>Ошибка подключения к системному аккаунту.</b>\nПроверьте переменную SYSTEM_SESSION в .env")
        await state.clear()
        return

    try:
        channel = None

        if "+" in text or "joinchat/" in text:
            invite_hash = text.split("+")[-1].split("?")[0].split("/")[0].strip() if "+" in text else \
                text.split("joinchat/")[-1].split("?")[0].split("/")[0].strip()
            try:
                res = await client(ImportChatInviteRequest(invite_hash))
                if hasattr(res, 'chats') and res.chats:
                    channel = res.chats[0]
                elif hasattr(res, 'updates') and hasattr(res.updates, 'chats') and res.updates.chats:
                    channel = res.updates.chats[0]
            except UserAlreadyParticipantError:
                check = await client(CheckChatInviteRequest(invite_hash))
                channel = getattr(check, 'chat', None)
            except (InviteHashInvalidError, InviteHashExpiredError):
                await status_msg.edit_text("❌ Недействительная ссылка-приглашение.")
                await state.clear()
                return

        if not channel:
            channel = await client.get_entity(text)

        # Если это пользователь -> Парсим подарки
        if isinstance(channel, User):
            await status_msg.edit_text("🎁 Сканирование подарков пользователя...")
            usernames, user_ids = set(), set()

            try:
                from telethon.tl.functions.payments import GetSavedStarGiftsRequest
                res = await client(GetSavedStarGiftsRequest(peer=channel, offset='', limit=100))
                gifts = getattr(res, 'gifts', [])

                for gift in gifts:
                    from_id = getattr(gift, 'from_id', None)
                    if from_id:
                        try:
                            sender_ent = await client.get_entity(from_id)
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
                await status_msg.edit_text("❌ У этого профиля нет открытых подарков или дарителей.")
                await state.clear()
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
                caption=f"✅ <b>Дарители подарков ({total}):</b>\n\n<pre>{html.escape(preview_text)}</pre>",
                parse_mode="HTML"
            )
            await status_msg.delete()
            await state.clear()
            return

        # Если это Канал / Группа -> Парсим комментаторов
        await status_msg.edit_text("🔄 Подключение к каналу/чату...")
        try:
            await client(JoinChannelRequest(channel=channel))
        except Exception:
            pass

        full = await client(GetFullChannelRequest(channel=channel))
        linked_chat_id = getattr(full.full_chat, 'linked_chat_id', None)

        discussion_chat = None
        if linked_chat_id:
            discussion_chat = next((c for c in full.chats if c.id == linked_chat_id), None)
            if not discussion_chat:
                try:
                    discussion_chat = await client.get_entity(linked_chat_id)
                except Exception:
                    pass

        if not discussion_chat:
            if getattr(channel, 'megagroup', False) or getattr(channel, 'gigagroup', False):
                discussion_chat = channel
            else:
                await status_msg.edit_text("❌ У этого канала нет подключенной группы комментариев.")
                await state.clear()
                return

        try:
            await client(JoinChannelRequest(channel=discussion_chat))
        except Exception:
            pass

        await status_msg.edit_text("⏳ Идет сбор комментаторов (до 5000 сообщений)...")
        usernames, user_ids = set(), set()

        async for comment in client.iter_messages(discussion_chat, limit=5000):
            if not comment:
                continue

            sender = comment.sender
            if isinstance(sender, User) and not sender.bot:
                if sender.username:
                    usernames.add("@" + sender.username)
                else:
                    user_ids.add(str(sender.id))

        if not usernames and not user_ids:
            await status_msg.edit_text("❌ Комментаторы не найдены.")
            await state.clear()
            return

        content = "\n".join(sorted(usernames))
        if usernames and user_ids:
            content += "\n\n"
        content += "\n".join(sorted(user_ids))

        doc = BufferedInputFile(content.encode("utf-8"), filename=f"comments_{message.from_user.id}.txt")
        total = len(usernames) + len(user_ids)

        await message.answer_document(doc, caption=f"✅ <b>Готово! Собрано уникальных участников: {total}</b>", parse_mode="HTML")
        await status_msg.delete()

    except Exception as e:
        await status_msg.edit_text(f"❌ Ошибка при сборе:\n<code>{html.escape(str(e))}</code>", parse_mode="HTML")
    finally:
        await client.disconnect()
        await state.clear()


# =========================================================
# ЗАПУСК БОТА
# =========================================================

async def main():
    bot_info = await bot.get_me()
    print(f"✅ Бот @{bot_info.username} успешно запущен.")

    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
