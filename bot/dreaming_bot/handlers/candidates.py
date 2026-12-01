"""Draft messages: sending, buttons, transcript replies."""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging

from telegram import Bot, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, TelegramError
from telegram.ext import Application, CallbackQueryHandler, ContextTypes, MessageHandler, filters

from ..bot_db import BotDb, Candidate
from ..levels import CODE_TO_LEVEL
from ..messages import (
    BLOCKED_MESSAGE,
    candidate_caption,
    candidate_keyboard,
    final_caption,
    format_count,
    parse_callback,
)
from ..services import Services, get_services
from ..transcripts import MAX_TRANSCRIPT_CHARS, truncate

log = logging.getLogger(__name__)

SEND_PAUSE_SECONDS = 1.0
MAX_UPLOAD_BYTES = 2 * 1024 * 1024


async def send_candidate(bot: Bot, chat_id: int, bot_db: BotDb, candidate: Candidate) -> None:
    """Send a draft as a photo with buttons and remember the message id."""
    caption = candidate_caption(candidate)
    keyboard = candidate_keyboard(candidate)
    try:
        message = await bot.send_photo(
            chat_id, candidate.thumbnail, caption=caption, parse_mode=ParseMode.HTML, reply_markup=keyboard
        )
    except BadRequest as exc:
        # Thumbnail Telegram can't fetch: fall back to a text message.
        log.warning("send_photo failed for %s: %s", candidate.youtube_id, exc)
        message = await bot.send_message(chat_id, caption, parse_mode=ParseMode.HTML, reply_markup=keyboard)
    await bot_db.set_message_id(candidate.id, message.message_id)


async def send_candidates(bot: Bot, chat_id: int, bot_db: BotDb, candidates: list[Candidate]) -> int:
    """Send drafts with a pause between them. Returns the number of failures."""
    failures = 0
    for i, candidate in enumerate(candidates):
        if i:
            await asyncio.sleep(SEND_PAUSE_SECONDS)
        try:
            await send_candidate(bot, chat_id, bot_db, candidate)
        except TelegramError:
            log.exception("Failed to send draft %s", candidate.id)
            failures += 1
    return failures


async def refresh_candidate_message(
    bot: Bot, chat_id: int, candidate: Candidate, final: bool = False
) -> None:
    """Re-render the draft message (photo caption, or text for the fallback message)."""
    if not candidate.telegram_message_id:
        return
    caption = final_caption(candidate) if final else candidate_caption(candidate)
    markup: InlineKeyboardMarkup | None = None if final else candidate_keyboard(candidate)
    try:
        await bot.edit_message_caption(
            chat_id=chat_id,
            message_id=candidate.telegram_message_id,
            caption=caption,
            parse_mode=ParseMode.HTML,
            reply_markup=markup,
        )
    except BadRequest as exc:
        text = str(exc).lower()
        if "not modified" in text:
            return
        if "no caption" in text or "there is no media" in text:
            await bot.edit_message_text(
                caption,
                chat_id=chat_id,
                message_id=candidate.telegram_message_id,
                parse_mode=ParseMode.HTML,
                reply_markup=markup,
            )
            return
        raise


async def _answer(update: Update, text: str | None = None, alert: bool = False) -> None:
    # BadRequest: query too old after a long operation — nothing to do.
    with contextlib.suppress(BadRequest):
        await update.callback_query.answer(text, show_alert=alert)


async def on_candidate_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    bot_db = services.bot_db
    chat_id = services.settings.admin_chat_id
    parsed = parse_callback(update.callback_query.data)
    if not parsed:
        await _answer(update)
        return
    action, candidate_id, arg = parsed

    candidate = await bot_db.get_candidate(candidate_id)
    if not candidate:
        await _answer(update, "Черновик не найден.", alert=True)
        return
    # Messages re-sent by /pending: keep editing the latest one.
    if candidate.telegram_message_id != update.callback_query.message.message_id:
        await bot_db.set_message_id(candidate.id, update.callback_query.message.message_id)
        candidate.telegram_message_id = update.callback_query.message.message_id

    if candidate.status != "DRAFT" and action != "tr":
        await _answer(update, "Черновик уже обработан.")
        await refresh_candidate_message(context.bot, chat_id, candidate, final=True)
        return

    if action == "lv":
        level = CODE_TO_LEVEL.get(arg or "")
        if not level:
            await _answer(update)
            return
        await bot_db.set_selected_level(candidate.id, level)
        candidate.selected_level = level
        await refresh_candidate_message(context.bot, chat_id, candidate)
        await _answer(update)

    elif action == "ap":
        result = await services.sync.approve(candidate.id)
        if not result.ok:
            await _answer(update, result.message, alert=True)
            return
        await _answer(update, result.message)
        await refresh_candidate_message(context.bot, chat_id, result.candidate, final=True)

    elif action == "rj":
        await bot_db.mark_rejected(candidate.id)
        candidate.status = "REJECTED"
        await refresh_candidate_message(context.bot, chat_id, candidate, final=True)
        await _answer(update, "Отклонено")

    elif action == "tr":
        if not candidate.has_transcript:
            await _answer(update, "Транскрипции нет.", alert=True)
            return
        await _answer(update)
        await context.bot.send_document(
            chat_id,
            document=io.BytesIO((candidate.transcript or "").encode("utf-8")),
            filename=f"{candidate.youtube_id}.txt",
            caption=f"Транскрипция: {format_count(len(candidate.transcript or ''))} символов",
            reply_to_message_id=candidate.telegram_message_id,
        )

    elif action == "rt":
        # Answer right away: the request may wait its turn behind the pause between
        # subtitle requests, and Telegram rejects late answers. The result comes as a message.
        await _answer(update, "⏳ Запрашиваю субтитры…")
        context.application.create_task(_retry_transcript(services, context.bot, candidate), update=update)

    else:
        await _answer(update)


async def _retry_transcript(services: Services, bot: Bot, candidate: Candidate) -> None:
    chat_id = services.settings.admin_chat_id
    updated, result = await services.sync.retry_transcript(candidate.id)
    if updated:
        await refresh_candidate_message(bot, chat_id, updated)
    if result.status == "OK":
        return  # the caption now shows ✅
    if result.blocked:
        text = BLOCKED_MESSAGE
    elif result.status == "NONE":
        text = "У видео нет английских субтитров. Можно прислать текст ответом на сообщение."
    else:
        text = f"❌ Не удалось получить субтитры: {result.error or 'ошибка'}"
    await bot.send_message(chat_id, text, reply_to_message_id=candidate.telegram_message_id)


async def _read_reply_text(update: Update) -> tuple[str | None, str | None]:
    """(text, error) from a reply: plain text or a .txt document."""
    message = update.effective_message
    if message.document:
        doc = message.document
        name = (doc.file_name or "").lower()
        if not name.endswith(".txt") and doc.mime_type != "text/plain":
            return None, "Пришлите текст или файл .txt"
        if doc.file_size and doc.file_size > MAX_UPLOAD_BYTES:
            return None, "Файл слишком большой (максимум 2 МБ)."
        file = await doc.get_file()
        data = bytes(await file.download_as_bytearray())
        try:
            return data.decode("utf-8-sig"), None
        except UnicodeDecodeError:
            return data.decode("cp1251", errors="replace"), None
    return message.text, None


async def on_transcript_reply(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    message = update.effective_message
    candidate = await services.bot_db.get_candidate_by_message(message.reply_to_message.message_id)
    if not candidate:
        return  # reply to something that isn't a draft — ignore
    if candidate.status != "DRAFT":
        await message.reply_text("Этот черновик уже обработан.")
        return

    text, error = await _read_reply_text(update)
    if error:
        await message.reply_text(error)
        return
    text = (text or "").replace("\r\n", "\n").strip()
    if not text:
        await message.reply_text("Пустой текст — транскрипция не изменена.")
        return
    note = ""
    if len(text) > MAX_TRANSCRIPT_CHARS:
        text = truncate(text)
        note = f" (обрезано до {format_count(MAX_TRANSCRIPT_CHARS)} символов)"

    updated = await services.bot_db.set_transcript(candidate.id, text, "OK")
    if updated:
        await refresh_candidate_message(context.bot, services.settings.admin_chat_id, updated)
    await message.reply_text(f"✅ Транскрипция сохранена: {format_count(len(text))} символов{note}")


def register(app: Application, admin_filter: filters.BaseFilter) -> None:
    app.add_handler(CallbackQueryHandler(on_candidate_button, pattern=r"^(lv|ap|rj|tr|rt):"))
    app.add_handler(
        MessageHandler(
            admin_filter & filters.REPLY & ((filters.TEXT & ~filters.COMMAND) | filters.Document.ALL),
            on_transcript_reply,
        )
    )
