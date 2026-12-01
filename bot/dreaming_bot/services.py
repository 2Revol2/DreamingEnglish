"""Shared objects stored in application.bot_data."""

from __future__ import annotations

from dataclasses import dataclass

from telegram.ext import ContextTypes

from .bot_db import BotDb
from .config import Settings
from .prod_db import ProdDb
from .sync import SyncService
from .youtube import YouTubeClient

SERVICES_KEY = "services"


@dataclass(slots=True)
class Services:
    settings: Settings
    bot_db: BotDb
    prod_db: ProdDb
    youtube: YouTubeClient
    sync: SyncService


def get_services(context: ContextTypes.DEFAULT_TYPE) -> Services:
    return context.application.bot_data[SERVICES_KEY]
