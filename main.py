from __future__ import annotations

import asyncio
import html
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    CallbackQuery,
    ChatPermissions,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaAudio,
    InputMediaDocument,
    InputMediaPhoto,
    InputMediaVideo,
    Message,
    MessageOriginChannel,
    User,
)
import os
from dotenv import load_dotenv

load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")

TARGET_CHAT_ID = -1005878612599

CHANNEL_ID = -1005710504297

CHECK_SUBSCRIPTION = True

AUTO_PUBLISH = True

PUBLISH_CHAT_ID = CHANNEL_ID

PUBLISH_KEEP_EMOJI = True

DATA_DIR = Path(os.getenv("DATA_DIR", Path(__file__).parent))
BANS_FILE = DATA_DIR / "banned.json"
MODERATION_FILE = DATA_DIR / "moderation.json"
WARNS_FILE = DATA_DIR / "warns.json"

MAX_WARNS = 3

ALBUM_WAIT = 1.0

START_TEXT = (
    'Перед отправкой тейка ознакомьтесь с '
    '<a href="https://telegra.ph/Pravila-12-02-319">правилами</a>.'
)
COMMENT_TEXT = (
    'Не забудьте ознакомиться с '
    '<a href="https://telegra.ph/Pravila-12-02-319">правилами</a>.'
)
CHOICE_TEXT = "Как отправить тейк?"
ACCEPTED_TEXT = "Ваш тейк принят на рассмотрение администрацией."
CANCELLED_TEXT = "Отправка отменена."
EXPIRED_TEXT = "Это сообщение уже не найдено. Отправьте его заново."
SEND_FAILED_TEXT = "Не удалось отправить тейк. Попробуйте ещё раз."
CANCEL_UNAVAILABLE_TEXT = "Отмена недоступна: бот был перезапущен."
ALREADY_REVIEWED_TEXT = "Тейк уже рассмотрен."
BANNED_TEXT = "Вы заблокированы в боте."
NOT_SUBSCRIBED_TEXT = (
    'Для отправки тейка подпишитесь на '
    '<a href="https://t.me/transsexualcf/11">канал</a>.'
)
ONLY_TEXT = "текст"
TOO_LONG_TEXT = "Тейк слишком длинный. Сократите его и отправьте заново."

TAKE_PUBLISHED_TEXT = "Тейк принят и опубликован."
TAKE_ACCEPTED_TEXT = "Тейк принят. Ожидайте публикации."
TAKE_REJECTED_TEXT = "Тейк отклонен."
REJECT_PROMPT_TEXT = (
    "Укажите причину отклонения ответом на это сообщение."
)

TAKE_FOOTER = (
    '◟ #тейк <tg-emoji emoji-id="6037622221625626773">➡️</tg-emoji> '
    '@transsexualcf_bot ◞'
)

MAX_TEXT_LEN = 3900
MAX_CAPTION_LEN = 950

logging.basicConfig(level=logging.INFO)

bot = Bot(
    token=BOT_TOKEN,
    default=DefaultBotProperties(
        parse_mode=ParseMode.HTML,
        link_preview_is_disabled=True,
    ),
)
dp = Dispatcher()


@dataclass
class PendingTake:
    text: str
    length: int = 0
    source_message_id: int | None = None
    album: list[tuple[str, str]] = field(default_factory=list)


pending_takes: dict[tuple[int, int], PendingTake] = {}

album_buffer: dict[tuple[int, str], list[Message]] = {}
background_tasks: set[asyncio.Task] = set()

cancel_groups: dict[int, list[int]] = {}

reason_prompts: dict[int, int] = {}
processing: set[int] = set()

ALBUM_CLASSES = {
    "photo": InputMediaPhoto,
    "video": InputMediaVideo,
    "document": InputMediaDocument,
    "audio": InputMediaAudio,
}


def load_bans() -> set[int]:
    try:
        return set(json.loads(BANS_FILE.read_text(encoding="utf-8")))
    except (FileNotFoundError, ValueError):
        return set()


def save_bans() -> None:
    BANS_FILE.write_text(json.dumps(sorted(banned_users)), encoding="utf-8")


def load_moderation() -> dict[str, dict]:
    try:
        return json.loads(MODERATION_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def save_moderation() -> None:
    MODERATION_FILE.write_text(
        json.dumps(moderation, ensure_ascii=False), encoding="utf-8"
    )


banned_users: set[int] = load_bans()
moderation: dict[str, dict] = load_moderation()


async def is_admin(user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(TARGET_CHAT_ID, user_id)
    except TelegramAPIError as e:
        logging.error("Не удалось проверить админа: %s", e)
        return False
    return member.status in ("creator", "administrator")


def extract_user_id(message: Message, command: CommandObject) -> int | None:
    if command.args and command.args.strip().isdigit():
        return int(command.args.strip())

    reply = message.reply_to_message
    if reply and reply.entities:
        for ent in reply.entities:
            if ent.type == "text_mention" and ent.user:
                return ent.user.id
            if ent.type == "text_link" and ent.url and ent.url.startswith("tg://user?id="):
                return int(ent.url.split("=")[1])
    return None


@dp.message(Command("ban"))
async def cmd_ban(message: Message, command: CommandObject):
    if not await is_admin(message.from_user.id):
        return

    user_id = extract_user_id(message, command)
    if user_id is None:
        await message.reply(
            "Ответьте командой /ban на сообщение «Отправитель:..» "
            "или укажите ID: /ban 123456789"
        )
        return

    banned_users.add(user_id)
    save_bans()
    await message.reply(f"Пользователь <code>{user_id}</code> забанен.")


@dp.message(Command("unban"))
async def cmd_unban(message: Message, command: CommandObject):
    if not await is_admin(message.from_user.id):
        return

    user_id = extract_user_id(message, command)
    if user_id is None:
        await message.reply(
            "Ответьте командой /unban на сообщение «Отправитель:..» "
            "или укажите ID: /unban 123456789"
        )
        return

    banned_users.discard(user_id)
    save_bans()
    await message.reply(f"Пользователь <code>{user_id}</code> разбанен.")


async def is_subscribed(user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(CHANNEL_ID, user_id)
    except TelegramAPIError as e:
        logging.error("Не удалось проверить подписку: %s", e)
        return False

    if member.status in ("creator", "administrator", "member"):
        return True
    if member.status == "restricted" and getattr(member, "is_member", False):
        return True
    return False


@dp.message(CommandStart(), F.chat.type == ChatType.PRIVATE)
async def cmd_start(message: Message):
    await message.answer(START_TEXT)


def album_item(message: Message) -> tuple[str, str] | None:
    if message.photo:
        return "photo", message.photo[-1].file_id
    if message.video:
        return "video", message.video.file_id
    if message.document:
        return "document", message.document.file_id
    if message.audio:
        return "audio", message.audio.file_id
    return None


async def start_take(message: Message, album_messages: list[Message] | None = None):
    if message.from_user.id in banned_users:
        await message.answer(BANNED_TEXT)
        return

    if CHECK_SUBSCRIPTION and not await is_subscribed(message.from_user.id):
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="Перейти", url="https://t.me/transsexualcf/11")]]
        )
        await message.answer(NOT_SUBSCRIBED_TEXT, reply_markup=kb)
        return

    if album_messages:
        items = [it for it in (album_item(m) for m in album_messages) if it]
        if not items:
            await message.answer(ONLY_TEXT)
            return
        caption_msg = next((m for m in album_messages if m.caption), None)
        pending = PendingTake(
            text=caption_msg.html_text if caption_msg else "",
            length=len(caption_msg.caption) if caption_msg else 0,
            album=items[:10],
        )
        limit = MAX_CAPTION_LEN
    elif message.text is not None:
        pending = PendingTake(text=message.html_text, length=len(message.text))
        limit = MAX_TEXT_LEN
    else:
        pending = PendingTake(
            text=message.html_text if message.caption else "",
            length=len(message.caption or ""),
            source_message_id=message.message_id,
        )
        limit = MAX_CAPTION_LEN

    if pending.length > limit:
        await message.answer(TOO_LONG_TEXT)
        return

    kb = InlineKeyboardMarkup(
        inline_keyboard=[[
            InlineKeyboardButton(text="Анонимно", callback_data="send:right"),
            InlineKeyboardButton(text="Неанонимно", callback_data="send:left"),
        ]]
    )
    choice = await message.answer(CHOICE_TEXT, reply_markup=kb)
    pending_takes[(choice.chat.id, choice.message_id)] = pending


async def process_album(key: tuple[int, str]):
    await asyncio.sleep(ALBUM_WAIT)
    messages = album_buffer.pop(key, [])
    if messages:
        messages.sort(key=lambda m: m.message_id)
        await start_take(messages[0], messages)


TAKE_CONTENT = (
    F.text | F.photo | F.document | F.video | F.animation | F.audio | F.voice
)


@dp.message(F.chat.type == ChatType.PRIVATE, TAKE_CONTENT)
async def handle_take(message: Message):
    if message.media_group_id:
        key = (message.from_user.id, message.media_group_id)
        if key in album_buffer:
            album_buffer[key].append(message)
        else:
            album_buffer[key] = [message]
            task = asyncio.create_task(process_album(key))
            background_tasks.add(task)
            task.add_done_callback(background_tasks.discard)
        return

    await start_take(message)


def make_cancel_data(ids: list[int]) -> str:
    data = "cancel:" + ":".join(map(str, ids))
    if len(data.encode()) <= 64:
        return data
    cancel_groups[ids[-1]] = ids
    return f"cancelg:{ids[-1]}"


@dp.callback_query(F.data.startswith("send:"))
async def choose_mode(callback: CallbackQuery):
    key = (callback.message.chat.id, callback.message.message_id)
    pending = pending_takes.pop(key, None)

    if callback.from_user.id in banned_users:
        await callback.message.edit_text(BANNED_TEXT)
        await callback.answer()
        return

    if pending is None:
        await callback.message.edit_text(EXPIRED_TEXT)
        await callback.answer()
        return

    body = f"{pending.text}\n\n{TAKE_FOOTER}" if pending.text else TAKE_FOOTER
    try:
        if pending.album:
            media = []
            for i, (kind, file_id) in enumerate(pending.album):
                kwargs = {"media": file_id}
                if i == 0:
                    kwargs.update(caption=body, parse_mode=ParseMode.HTML)
                media.append(ALBUM_CLASSES[kind](**kwargs))
            sent_messages = await bot.send_media_group(TARGET_CHAT_ID, media)
            sent_ids = [m.message_id for m in sent_messages]
        elif pending.source_message_id is not None:
            sent = await bot.copy_message(
                chat_id=TARGET_CHAT_ID,
                from_chat_id=callback.message.chat.id,
                message_id=pending.source_message_id,
                caption=body,
                parse_mode=ParseMode.HTML,
            )
            sent_ids = [sent.message_id]
        else:
            sent = await bot.send_message(TARGET_CHAT_ID, body)
            sent_ids = [sent.message_id]
    except TelegramAPIError as e:
        logging.error("Не удалось отправить тейк: %s", e)
        await callback.message.edit_text(SEND_FAILED_TEXT)
        await callback.answer()
        return

    user = callback.from_user
    author = f'<a href="tg://user?id={user.id}">{html.escape(user.full_name)}</a>'
    if user.username:
        author += f" (@{user.username})"
    info_text = f"Отправитель: {author}"

    mod_kb = InlineKeyboardMarkup(
        inline_keyboard=[[
            InlineKeyboardButton(text="Принять", callback_data="mod:accept"),
            InlineKeyboardButton(text="Отклонить", callback_data="mod:reject"),
        ]]
    )
    info_msg = await bot.send_message(TARGET_CHAT_ID, info_text, reply_markup=mod_kb)

    moderation[str(info_msg.message_id)] = {
        "user_id": user.id,
        "user_msg_id": callback.message.message_id,
        "take_ids": sent_ids,
        "info_text": info_text,
        "body": body,
        "album": pending.album,
        "is_media": pending.source_message_id is not None,
    }
    save_moderation()

    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(
            text="Отменить",
            callback_data=make_cancel_data(sent_ids + [info_msg.message_id]),
        )]]
    )
    await callback.message.edit_text(ACCEPTED_TEXT, reply_markup=kb)
    await callback.answer()


async def do_cancel(callback: CallbackQuery, msg_ids: list[int]):
    info_id = msg_ids[-1]

    if str(info_id) not in moderation or info_id in processing:
        await callback.answer(ALREADY_REVIEWED_TEXT, show_alert=True)
        await callback.message.edit_reply_markup(reply_markup=None)
        return

    deleted_any = False
    for msg_id in msg_ids:
        try:
            await bot.delete_message(TARGET_CHAT_ID, msg_id)
            deleted_any = True
        except TelegramAPIError as e:
            logging.warning("Не удалось удалить сообщение %s: %s", msg_id, e)

    moderation.pop(str(info_id), None)
    save_moderation()

    if not deleted_any:
        await callback.answer("Не удалось отменить: тейк уже обработан.", show_alert=True)
        await callback.message.edit_reply_markup(reply_markup=None)
        return

    await callback.message.edit_text(CANCELLED_TEXT)
    await callback.answer()


@dp.callback_query(F.data.startswith("cancel:"))
async def cancel_take(callback: CallbackQuery):
    msg_ids = [int(x) for x in callback.data.split(":")[1:]]
    await do_cancel(callback, msg_ids)


@dp.callback_query(F.data.startswith("cancelg:"))
async def cancel_group(callback: CallbackQuery):
    msg_ids = cancel_groups.pop(int(callback.data.split(":")[1]), None)
    if msg_ids is None:
        await callback.answer(CANCEL_UNAVAILABLE_TEXT, show_alert=True)
        await callback.message.edit_reply_markup(reply_markup=None)
        return
    await do_cancel(callback, msg_ids)


async def publish_take(rec: dict) -> None:
    if PUBLISH_KEEP_EMOJI:
        await bot.forward_messages(
            chat_id=PUBLISH_CHAT_ID,
            from_chat_id=TARGET_CHAT_ID,
            message_ids=rec["take_ids"],
        )
        return

    body = rec.get("body")
    if body is None:
        await bot.copy_messages(
            chat_id=PUBLISH_CHAT_ID,
            from_chat_id=TARGET_CHAT_ID,
            message_ids=rec["take_ids"],
        )
        return

    if rec["album"]:
        media = []
        for i, (kind, file_id) in enumerate(rec["album"]):
            kwargs = {"media": file_id}
            if i == 0:
                kwargs.update(caption=body, parse_mode=ParseMode.HTML)
            media.append(ALBUM_CLASSES[kind](**kwargs))
        await bot.send_media_group(PUBLISH_CHAT_ID, media)
    elif rec["is_media"]:
        await bot.copy_message(
            chat_id=PUBLISH_CHAT_ID,
            from_chat_id=TARGET_CHAT_ID,
            message_id=rec["take_ids"][0],
            caption=body,
            parse_mode=ParseMode.HTML,
        )
    else:
        await bot.send_message(PUBLISH_CHAT_ID, body)


async def finalize(
    info_id: int, admin: User, accepted: bool, reason: str | None = None
) -> str | None:
    rec = moderation.get(str(info_id))
    if rec is None or info_id in processing:
        return ALREADY_REVIEWED_TEXT

    processing.add(info_id)
    try:
        published = False
        if accepted and AUTO_PUBLISH:
            try:
                await publish_take(rec)
                published = True
            except TelegramAPIError as e:
                logging.error("Не удалось опубликовать тейк: %s", e)
                return f"Не удалось опубликовать: {e.message}"

        moderation.pop(str(info_id), None)
        save_moderation()

        if accepted:
            user_text = TAKE_PUBLISHED_TEXT if published else TAKE_ACCEPTED_TEXT
            status = "Принято и опубликовано" if published else "Принято"
        else:
            user_text = TAKE_REJECTED_TEXT
            status = "Отклонено"
            if reason:
                user_text += f"\n\nПричина: {html.escape(reason)}"

        try:
            await bot.send_message(rec["user_id"], user_text)
        except TelegramAPIError as e:
            logging.warning("Не удалось написать тейкеру: %s", e)

        try:
            await bot.edit_message_reply_markup(
                chat_id=rec["user_id"], message_id=rec["user_msg_id"], reply_markup=None
            )
        except TelegramAPIError:
            pass

        admin_link = f'<a href="tg://user?id={admin.id}">{html.escape(admin.full_name)}</a>'
        result = f"{rec['info_text']}\n\n{status}: {admin_link}"
        if not accepted and reason:
            result += f"\nПричина: {html.escape(reason)}"
        try:
            await bot.edit_message_text(
                result, chat_id=TARGET_CHAT_ID, message_id=info_id, reply_markup=None
            )
        except TelegramAPIError as e:
            logging.warning("Не удалось обновить сообщение в чате: %s", e)
        return None
    finally:
        processing.discard(info_id)


async def alert_or_ok(callback: CallbackQuery, error: str | None, ok_text: str):
    if error:
        await callback.answer(error[:200], show_alert=True)
    else:
        await callback.answer(ok_text)


@dp.callback_query(F.data == "mod:accept")
async def mod_accept(callback: CallbackQuery):
    if not await is_admin(callback.from_user.id):
        await callback.answer("Только для админов.", show_alert=True)
        return
    error = await finalize(callback.message.message_id, callback.from_user, True)
    await alert_or_ok(callback, error, "Тейк принят.")


@dp.callback_query(F.data == "mod:reject")
async def mod_reject(callback: CallbackQuery):
    if not await is_admin(callback.from_user.id):
        await callback.answer("Только для админов.", show_alert=True)
        return

    info_id = callback.message.message_id
    if str(info_id) not in moderation:
        await callback.answer(ALREADY_REVIEWED_TEXT, show_alert=True)
        return

    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Без причины", callback_data=f"noreason:{info_id}")]]
    )
    prompt = await callback.message.reply(REJECT_PROMPT_TEXT, reply_markup=kb)
    reason_prompts[prompt.message_id] = info_id
    await callback.answer()


@dp.callback_query(F.data.startswith("noreason:"))
async def mod_reject_no_reason(callback: CallbackQuery):
    if not await is_admin(callback.from_user.id):
        await callback.answer("Только для админов.", show_alert=True)
        return

    info_id = int(callback.data.split(":")[1])
    reason_prompts.pop(callback.message.message_id, None)
    error = await finalize(info_id, callback.from_user, False)
    try:
        await callback.message.delete()
    except TelegramAPIError:
        pass
    await alert_or_ok(callback, error, "Тейк отклонён.")


@dp.message(F.chat.id == TARGET_CHAT_ID, F.reply_to_message, F.text)
async def mod_reason(message: Message):
    prompt_id = message.reply_to_message.message_id
    info_id = reason_prompts.get(prompt_id)
    if info_id is None or not await is_admin(message.from_user.id):
        return

    reason_prompts.pop(prompt_id, None)
    error = await finalize(info_id, message.from_user, False, message.text.strip() or None)
    if error:
        await message.reply(error)
    try:
        await bot.delete_message(TARGET_CHAT_ID, prompt_id)
    except TelegramAPIError:
        pass


def load_warns() -> dict[str, dict[str, int]]:
    try:
        return json.loads(WARNS_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def save_warns() -> None:
    WARNS_FILE.write_text(json.dumps(warns), encoding="utf-8")


warns: dict[str, dict[str, int]] = load_warns()

SECONDS = ("секунду", "секунды", "секунд")
MINUTES = ("минуту", "минуты", "минут")
HOURS = ("час", "часа", "часов")
DAYS = ("день", "дня", "дней")
WEEKS = ("неделю", "недели", "недель")
MONTHS = ("месяц", "месяца", "месяцев")

DURATION_UNITS = [
    ("мес", 30 * 86400, MONTHS), ("сек", 1, SECONDS), ("мин", 60, MINUTES),
    ("час", 3600, HOURS), ("сут", 86400, DAYS), ("нед", 604800, WEEKS),
    ("ден", 86400, DAYS), ("дне", 86400, DAYS), ("дн", 86400, DAYS),
    ("ч", 3600, HOURS), ("м", 60, MINUTES), ("с", 1, SECONDS),
    ("д", 86400, DAYS), ("н", 604800, WEEKS),
]

MUTE_PERMISSIONS = ChatPermissions(
    can_send_messages=False,
    can_send_audios=False,
    can_send_documents=False,
    can_send_photos=False,
    can_send_videos=False,
    can_send_video_notes=False,
    can_send_voice_notes=False,
    can_send_polls=False,
    can_send_other_messages=False,
    can_add_web_page_previews=False,
)

UNMUTE_PERMISSIONS = ChatPermissions(
    can_send_messages=True,
    can_send_audios=True,
    can_send_documents=True,
    can_send_photos=True,
    can_send_videos=True,
    can_send_video_notes=True,
    can_send_voice_notes=True,
    can_send_polls=True,
    can_send_other_messages=True,
    can_add_web_page_previews=True,
)

MOD_COMMAND_RE = re.compile(
    r"(бан|варн|мут|разбан|размут|снять\s+варн)(?:\s+(\d+)(?:\s+(\S+))?)?"
)

UNDO_ACTIONS = {"разбан", "размут", "снять варн"}


def plural(number: int, forms: tuple[str, str, str]) -> str:
    if 11 <= number % 100 <= 14:
        return forms[2]
    if number % 10 == 1:
        return forms[0]
    if 2 <= number % 10 <= 4:
        return forms[1]
    return forms[2]


def parse_duration(number: int, unit: str | None) -> tuple[timedelta, str] | None:
    if not unit:
        return None
    unit = unit.lower()
    for prefix, seconds, forms in DURATION_UNITS:
        if unit.startswith(prefix):
            try:
                delta = timedelta(seconds=number * seconds)
            except OverflowError:
                return None
            return delta, f"{number} {plural(number, forms)}"
    return None


def chat_mod_filter(message: Message):
    first, _, rest = (message.text or "").strip().partition("\n")
    match = MOD_COMMAND_RE.fullmatch(first.strip().lower())
    if not match:
        return False

    action, number, unit = match.groups()
    action = re.sub(r"\s+", " ", action)
    if action in UNDO_ACTIONS:
        if unit:
            return False
    elif action != "мут" and number:
        return False

    result = {
        "action": action,
        "duration": None,
        "duration_label": None,
        "forever": action == "мут" and number is None,
        "reason": rest.strip() or None,
    }

    if action in UNDO_ACTIONS and number:
        result.update(target_id=int(number), target_name=None)
        return result

    reply = message.reply_to_message
    if reply is None:
        return False

    target = reply.from_user
    if target is None or target.is_bot or target.id == 777000:
        return False

    if action == "мут" and number:
        parsed = parse_duration(int(number), unit)
        if parsed:
            result["duration"], result["duration_label"] = parsed

    result.update(target_id=target.id, target_name=target.full_name)
    return result


async def can_restrict(chat_id: int, user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except TelegramAPIError:
        return False
    if member.status == "creator":
        return True
    return member.status == "administrator" and bool(
        getattr(member, "can_restrict_members", False)
    )


async def is_chat_staff(chat_id: int, user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except TelegramAPIError:
        return False
    return member.status in ("creator", "administrator")


@dp.message(F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}), F.text, chat_mod_filter)
async def chat_moderation(
    message: Message,
    action: str,
    duration: timedelta | None,
    duration_label: str | None,
    forever: bool,
    reason: str | None,
    target_id: int,
    target_name: str | None,
):
    chat_id = message.chat.id

    if not await can_restrict(chat_id, message.from_user.id):
        return

    if target_id == message.from_user.id or await is_chat_staff(chat_id, target_id):
        return

    mention = f'<a href="tg://user?id={target_id}">{html.escape(target_name or str(target_id))}</a>'
    reason_line = f"\nПричина: {html.escape(reason)}" if reason else ""
    chat_warns = warns.setdefault(str(chat_id), {})

    try:
        if action == "бан":
            await bot.ban_chat_member(chat_id, target_id)
            chat_warns.pop(str(target_id), None)
            save_warns()
            text = f"{mention} заблокирован.{reason_line}"

        elif action == "разбан":
            await bot.unban_chat_member(chat_id, target_id, only_if_banned=True)
            text = f"{mention} разблокирован.{reason_line}"

        elif action == "размут":
            chat = await bot.get_chat(chat_id)
            await bot.restrict_chat_member(
                chat_id, target_id, permissions=chat.permissions or UNMUTE_PERMISSIONS
            )
            text = f"{mention} размучен.{reason_line}"

        elif action == "снять варн":
            count = chat_warns.get(str(target_id), 0)
            if count <= 0:
                await message.reply("У этого пользователя нет предупреждений.")
                return
            count -= 1
            if count:
                chat_warns[str(target_id)] = count
            else:
                chat_warns.pop(str(target_id), None)
            save_warns()
            text = f"С {mention} снято предупреждение ({count}/{MAX_WARNS}).{reason_line}"

        elif action == "мут" and forever:
            await bot.restrict_chat_member(
                chat_id, target_id, permissions=MUTE_PERMISSIONS
            )
            text = f"{mention} замучен бессрочно.{reason_line}"

        elif action == "мут":
            if duration is None or duration.total_seconds() < 30:
                await message.reply("Укажите время мута, например: мут 5 минут")
                return
            await bot.restrict_chat_member(
                chat_id, target_id, permissions=MUTE_PERMISSIONS, until_date=duration
            )
            text = f"{mention} замучен на {html.escape(duration_label)}.{reason_line}"

        else:
            count = chat_warns.get(str(target_id), 0) + 1
            if count >= MAX_WARNS:
                await bot.ban_chat_member(chat_id, target_id)
                chat_warns.pop(str(target_id), None)
                text = (
                    f"{mention} получил предупреждение ({count}/{MAX_WARNS}) "
                    f"и заблокирован.{reason_line}"
                )
            else:
                chat_warns[str(target_id)] = count
                text = f"{mention} получил предупреждение ({count}/{MAX_WARNS}).{reason_line}"
            save_warns()

    except TelegramAPIError as e:
        logging.error("Не удалось выполнить действие в чате: %s", e)
        await message.reply("Не удалось выполнить: проверьте, что у бота есть права администратора.")
        return

    await message.answer(text)


seen_comment_groups: set[str] = set()


@dp.message(F.is_automatic_forward)
async def first_comment(message: Message):
    origin = message.forward_origin
    from_our_channel = (
        message.sender_chat is not None and message.sender_chat.id == PUBLISH_CHAT_ID
    ) or (
        isinstance(origin, MessageOriginChannel) and origin.chat.id == PUBLISH_CHAT_ID
    )
    if not from_our_channel:
        return

    if message.media_group_id:
        if message.media_group_id in seen_comment_groups:
            return
        if len(seen_comment_groups) > 1000:
            seen_comment_groups.clear()
        seen_comment_groups.add(message.media_group_id)

    try:
        await message.reply(COMMENT_TEXT)
    except TelegramAPIError as e:
        logging.error("Не удалось оставить комментарий: %s", e)


@dp.message(F.chat.type == ChatType.PRIVATE)
async def handle_other(message: Message):
    await message.answer(ONLY_TEXT)


async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
