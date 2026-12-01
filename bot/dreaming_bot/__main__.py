"""Entry point: `uv run python -m dreaming_bot`."""

from __future__ import annotations

import functools
import logging
import sys
from html import escape
from pathlib import Path

from telegram import BotCommand, Update
from telegram.constants import ParseMode
from telegram.ext import Application, ContextTypes, filters

from .bot_db import BotDb
from .config import ConfigError, Settings, load_dotenv
from .handlers import candidates, channels, commands
from .prod_db import ProdDb
from .services import SERVICES_KEY, Services
from .sync import SyncService
from .transcripts import fetch_transcript
from .youtube import YouTubeClient

log = logging.getLogger("dreaming_bot")

REPO_ROOT = Path(__file__).resolve().parent.parent

BOT_COMMANDS = [
    BotCommand("channels", "Каналы"),
    BotCommand("addchannel", "Добавить канал"),
    BotCommand("add", "Добавить видео по ссылке"),
    BotCommand("pending", "Переотправить черновики"),
    BotCommand("sync", "Синк сейчас"),
    BotCommand("help", "Справка"),
]


def build_services(settings: Settings) -> Services:
    bot_db = BotDb(settings.bot_database_url)
    prod_db = ProdDb(settings.prod_database_url)
    youtube = YouTubeClient(settings.youtube_api_key)
    sync = SyncService(
        bot_db,
        prod_db,
        youtube,
        functools.partial(fetch_transcript, proxy_url=settings.transcript_proxy_url),
        settings.max_duration_seconds,
        (settings.transcript_pause_min_seconds, settings.transcript_pause_max_seconds),
    )
    return Services(settings, bot_db, prod_db, youtube, sync)


async def post_init(application: Application) -> None:
    services: Services = application.bot_data[SERVICES_KEY]
    await services.bot_db.open()
    await services.prod_db.open()
    applied = await services.bot_db.migrate()
    if applied:
        log.info("Applied migrations: %s", applied)
    await application.bot.set_my_commands(BOT_COMMANDS)
    await commands.schedule_sync(application, services)


async def post_shutdown(application: Application) -> None:
    services: Services = application.bot_data[SERVICES_KEY]
    await services.youtube.aclose()
    await services.prod_db.close()
    await services.bot_db.close()


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.error("Unhandled error (update=%s)", update, exc_info=context.error)
    services: Services | None = context.application.bot_data.get(SERVICES_KEY)
    if not services:
        return
    try:
        await context.bot.send_message(
            services.settings.admin_chat_id,
            f"⚠️ Ошибка: {escape(type(context.error).__name__)}: {escape(str(context.error))[:500]}",
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        log.exception("Failed to report error to admin")


def build_application(settings: Settings) -> Application:
    application = (
        Application.builder()
        .token(settings.bot_token)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    application.bot_data[SERVICES_KEY] = build_services(settings)

    admin_filter = filters.Chat(chat_id=settings.admin_chat_id)
    commands.register(application, admin_filter)
    channels.register(application, admin_filter)
    candidates.register(application, admin_filter)
    application.add_error_handler(on_error)
    return application


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # httpx logs every request URL at INFO — that includes the bot token.
    logging.getLogger("httpx").setLevel(logging.WARNING)

    load_dotenv(REPO_ROOT / ".env")
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        log.error("%s", exc)
        sys.exit(2)

    application = build_application(settings)
    log.info("Starting polling (admin chat %s)", settings.admin_chat_id)
    application.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=False)


if __name__ == "__main__":
    main()
