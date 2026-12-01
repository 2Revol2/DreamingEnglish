"""/addchannel, /channels and channel management buttons."""

from __future__ import annotations

from html import escape
from uuid import UUID

from telegram import Update
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, filters

from ..levels import LEVEL_LABELS
from ..messages import (
    channel_delete_confirm,
    channels_keyboard,
    channels_text,
    next_default_level,
)
from ..services import get_services
from ..youtube import YouTubeError
from ..youtube_ids import parse_channel_ref


async def add_channel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    message = update.effective_message
    arg = " ".join(context.args or []).strip()
    ref = parse_channel_ref(arg)
    if not ref:
        await message.reply_text(
            "Использование: /addchannel <ссылка на канал | @handle | UC… id>\n"
            "Например: /addchannel https://www.youtube.com/@EnglishWithLucy"
        )
        return
    try:
        info = await services.youtube.resolve_channel(ref)
    except YouTubeError as exc:
        await message.reply_text(f"Ошибка YouTube API: {exc}")
        return
    if not info:
        await message.reply_text("Канал не найден.")
        return
    channel, created = await services.bot_db.upsert_channel(info)
    if created:
        text = (
            f"✅ Канал добавлен: <b>{escape(channel.title)}</b>\n"
            "При первом синке возьму до 20 последних видео. Запустить сейчас: /sync"
        )
    else:
        text = f"Канал <b>{escape(channel.title)}</b> уже был в списке — данные обновлены."
    await message.reply_text(text, parse_mode=ParseMode.HTML)


async def list_channels(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    channels = await get_services(context).bot_db.list_channels()
    await update.effective_message.reply_text(
        channels_text(channels), parse_mode=ParseMode.HTML, reply_markup=channels_keyboard(channels)
    )


async def _show_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    channels = await get_services(context).bot_db.list_channels()
    try:
        await update.callback_query.edit_message_text(
            channels_text(channels), parse_mode=ParseMode.HTML, reply_markup=channels_keyboard(channels)
        )
    except BadRequest as exc:
        if "not modified" not in str(exc).lower():
            raise


async def on_channel_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    bot_db = get_services(context).bot_db
    parts = (query.data or "").split(":")
    action = parts[1] if len(parts) > 1 else ""

    if action == "ls":
        await query.answer()
        await _show_list(update, context)
        return

    try:
        channel_id = UUID(parts[2])
    except (IndexError, ValueError):
        await query.answer()
        return
    channel = await bot_db.get_channel(channel_id)
    if not channel:
        await query.answer("Канал не найден.", show_alert=True)
        await _show_list(update, context)
        return

    if action == "tg":
        await bot_db.set_channel_active(channel.id, not channel.is_active)
        await query.answer("Выключен" if channel.is_active else "Включен")
    elif action == "lv":
        level = next_default_level(channel.default_level)
        await bot_db.set_channel_default_level(channel.id, level)
        await query.answer(f"Уровень по умолчанию: {LEVEL_LABELS[level] if level else 'нет'}")
    elif action == "rm":
        text, keyboard = channel_delete_confirm(channel)
        await query.answer()
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        return
    elif action == "rmy":
        await bot_db.delete_channel(channel.id)
        await query.answer("Канал удалён")
    else:
        await query.answer()
        return
    await _show_list(update, context)


def register(app: Application, admin_filter: filters.BaseFilter) -> None:
    app.add_handler(CommandHandler("addchannel", add_channel, filters=admin_filter))
    app.add_handler(CommandHandler("channels", list_channels, filters=admin_filter))
    app.add_handler(CallbackQueryHandler(on_channel_button, pattern=r"^ch:"))
