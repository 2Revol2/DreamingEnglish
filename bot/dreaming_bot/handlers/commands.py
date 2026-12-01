"""/start, /help, /add, /pending, /sync, the scheduled sync job and the admin gate."""

from __future__ import annotations

import asyncio
import logging
from html import escape

from telegram import Message, Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    CommandHandler,
    ContextTypes,
    TypeHandler,
    filters,
)

from ..bot_db import Candidate
from ..messages import SYNC_BLOCKED_NOTE, sync_summary
from ..services import Services, get_services
from ..sync import LAST_GLOBAL_SYNC_KEY, SyncInProgress, seconds_until_sync
from .candidates import (
    SEND_PAUSE_SECONDS,
    refresh_candidate_message,
    send_candidate,
    send_candidates,
)

log = logging.getLogger(__name__)

SYNC_JOB_NAME = "sync"
STARTUP_SYNC_DELAY_SECONDS = 15

HELP_TEXT = """<b>DreamingEnglish bot</b>

Слежу за YouTube-каналами и присылаю новые видео черновиками. Одобренные публикую на сайт.

<b>Команды</b>
/channels — каналы: вкл/выкл, уровень по умолчанию, удалить
/addchannel &lt;url | @handle | UC id&gt; — добавить канал
/add &lt;ссылка на видео&gt; — добавить одно видео вручную
/pending — переотправить все черновики
/sync — синк сейчас
/help — эта справка

<b>Черновик</b>
Кнопки уровня → выбрать уровень; ✅ Approve — опубликовать; ❌ Reject — отклонить;
📄 — транскрипция файлом; 🔄 — ещё раз скачать субтитры.
Чтобы задать транскрипцию вручную — ответьте (reply) на сообщение черновика текстом или файлом .txt."""


async def admin_gate(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Runs before every handler: silently drop anything not from the admin chat."""
    admin_chat_id = get_services(context).settings.admin_chat_id
    chat = update.effective_chat
    if chat is None or chat.id != admin_chat_id:
        raise ApplicationHandlerStop


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(HELP_TEXT, parse_mode=ParseMode.HTML)


async def add_video(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    message = update.effective_message
    if not context.args:
        await message.reply_text("Использование: /add <ссылка на YouTube-видео>")
        return
    progress = await message.reply_text("⏳ Получаю данные и субтитры (может занять до минуты)…")
    # In the background: the transcript may wait its turn behind the request pause.
    context.application.create_task(
        _add_video(services, context.application, context.args[0], progress), update=update
    )


async def _add_video(services: Services, application: Application, url: str, progress: Message) -> None:
    result = await services.sync.add_video(url)
    if result.error:
        await progress.edit_text(result.error)
        return
    await progress.delete()
    await send_candidate(application.bot, services.settings.admin_chat_id, services.bot_db, result.candidate)


async def _resend_pending(services: Services, application: Application) -> None:
    chat_id = services.settings.admin_chat_id
    drafts = await services.bot_db.list_drafts()
    if not drafts:
        await application.bot.send_message(chat_id, "Черновиков нет.")
        return
    failures = await send_candidates(application.bot, chat_id, services.bot_db, drafts)
    text = f"Черновиков: {len(drafts)}"
    if failures:
        text += f", не удалось отправить: {failures}"
    await application.bot.send_message(chat_id, text)


async def pending(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.application.create_task(
        _resend_pending(get_services(context), context.application), update=update
    )


async def run_sync(application: Application, manual: bool = False) -> None:
    """Sync all channels, send new drafts, then a summary. Errors go to the admin."""
    services: Services = application.bot_data["services"]
    chat_id = services.settings.admin_chat_id
    bot = application.bot
    send_failures = 0
    sent_any = False

    async def send_new(candidate: Candidate) -> None:
        nonlocal send_failures, sent_any
        if sent_any:
            await asyncio.sleep(SEND_PAUSE_SECONDS)  # drafts can come fast when transcripts are skipped
        sent_any = True
        try:
            await send_candidate(bot, chat_id, services.bot_db, candidate)
        except TelegramError:
            log.exception("Failed to send draft %s", candidate.id)
            send_failures += 1

    async def refresh(candidate: Candidate) -> None:
        try:
            await refresh_candidate_message(bot, chat_id, candidate)
        except TelegramError:
            log.warning("Could not refresh draft %s after transcript retry", candidate.id)

    try:
        report = await services.sync.sync_all(on_created=send_new, on_recovered=refresh)
    except SyncInProgress:
        if manual:
            await bot.send_message(chat_id, "Синк уже идёт.")
        return
    except Exception as exc:
        log.exception("Sync failed")
        await bot.send_message(chat_id, f"❌ Синк упал: {escape(str(exc))[:500]}", parse_mode=ParseMode.HTML)
        return

    errors = list(report.errors)
    if send_failures:
        errors.append(f"не удалось отправить черновиков: {send_failures}")

    text = sync_summary(report.channels, len(report.created), len(errors))
    if report.recovered:
        text += f"\nДогружено транскрипций: {len(report.recovered)}"
    if report.transcripts_blocked:
        text += "\n\n" + SYNC_BLOCKED_NOTE
    if errors:
        text += "\n\n" + "\n".join(f"• {escape(e)[:300]}" for e in errors[:20])
    if report.created or report.recovered or report.transcripts_blocked or errors or manual:
        await bot.send_message(chat_id, text, parse_mode=ParseMode.HTML)
    else:
        log.info(text)


async def sync_now(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    if services.sync.lock.locked():
        await update.effective_message.reply_text("Синк уже идёт.")
        return
    await update.effective_message.reply_text(
        "⏳ Синк запущен. Черновики будут приходить по мере готовности "
        "(субтитры — с паузами), в конце — сводка."
    )
    context.application.create_task(run_sync(context.application, manual=True), update=update)


async def sync_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    await run_sync(context.application)


async def schedule_sync(application: Application, services: Services) -> None:
    """Repeat every SYNC_INTERVAL_HOURS; first run right away if the last sync is overdue
    (the PC may have been off), otherwise when it becomes due."""
    hours = services.settings.sync_interval_hours
    last = await services.bot_db.get_state(LAST_GLOBAL_SYNC_KEY)
    first = max(STARTUP_SYNC_DELAY_SECONDS, seconds_until_sync(last, hours))
    interval = hours * 3600
    application.job_queue.run_repeating(sync_job, interval=interval, first=first, name=SYNC_JOB_NAME)
    log.info("Sync scheduled: first in %.0f s, then every %.1f h", first, interval / 3600)


def register(app: Application, admin_filter: filters.BaseFilter) -> None:
    app.add_handler(TypeHandler(Update, admin_gate), group=-1)
    app.add_handler(CommandHandler(["start", "help"], start, filters=admin_filter))
    app.add_handler(CommandHandler("add", add_video, filters=admin_filter))
    app.add_handler(CommandHandler("pending", pending, filters=admin_filter))
    app.add_handler(CommandHandler("sync", sync_now, filters=admin_filter))
