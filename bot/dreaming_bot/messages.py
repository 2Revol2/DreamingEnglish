"""Captions and inline keyboards. Pure functions (no I/O) so they can be unit-tested."""

from __future__ import annotations

from html import escape
from uuid import UUID

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from .bot_db import Candidate, Channel
from .durations import format_duration
from .levels import LEVEL_CODES, LEVEL_LABELS, LEVELS, detect_level
from .youtube_ids import canonical_video_url

CAPTION_LIMIT = 1024
TITLE_LIMIT = 300

LEVEL_BUTTON_LABELS = {
    "SUPER_BEGINNER": "Super",
    "BEGINNER": "Beginner",
    "INTERMEDIATE": "Inter",
    "ADVANCED": "Adv",
}


def _shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def format_count(n: int) -> str:
    """12345 -> '12 345'."""
    return f"{n:,}".replace(",", " ")


def level_source(candidate: Candidate) -> str:
    level = candidate.level
    if not level:
        return "не определён"
    if candidate.selected_level and candidate.selected_level != candidate.suggested_level:
        return "выбран вручную"
    if detect_level(candidate.title) == level:
        return "из названия"
    return "по каналу"


def transcript_line(candidate: Candidate) -> str:
    if candidate.has_transcript:
        return f"✅ {format_count(len(candidate.transcript or ''))} символов"
    if candidate.transcript_status == "FAILED":
        return "❌ не удалось"
    return "— нет"


def candidate_caption(candidate: Candidate, footer: str | None = None) -> str:
    url = canonical_video_url(candidate.youtube_id)
    level = candidate.level
    level_text = f"<b>{LEVEL_LABELS[level]}</b> ({level_source(candidate)})" if level else "не определён"
    meta = [f"📺 {escape(_shorten(candidate.channel_title or '—', 100))}"]
    meta.append(f"⏱ {format_duration(candidate.duration)}")
    if candidate.published_at:
        meta.append(f"📅 {candidate.published_at:%d.%m.%Y}")

    lines = [
        f"🎬 <b>{escape(_shorten(candidate.title, TITLE_LIMIT))}</b>",
        " · ".join(meta),
        f'🔗 <a href="{escape(url)}">{escape(url)}</a>',
        f"🎯 Уровень: {level_text}",
        f"📝 Транскрипция: {transcript_line(candidate)}",
    ]
    if footer:
        lines += ["", footer]
    # Telegram counts the 1024 limit on visible text (after HTML parsing); the
    # title/channel limits keep it well below that.
    return "\n".join(lines)


def approved_footer(level: str) -> str:
    return f"✅ Опубликовано как {LEVEL_LABELS[level]}"


REJECTED_FOOTER = "❌ Отклонено"


def final_caption(candidate: Candidate) -> str:
    if candidate.status == "APPROVED" and candidate.level:
        return candidate_caption(candidate, approved_footer(candidate.level))
    if candidate.status == "REJECTED":
        return candidate_caption(candidate, REJECTED_FOOTER)
    return candidate_caption(candidate)


def candidate_keyboard(candidate: Candidate) -> InlineKeyboardMarkup:
    cid = str(candidate.id)
    current = candidate.level
    levels = [
        InlineKeyboardButton(
            ("✓ " if level == current else "") + LEVEL_BUTTON_LABELS[level],
            callback_data=f"lv:{cid}:{LEVEL_CODES[level]}",
        )
        for level in LEVELS
    ]
    actions = [
        InlineKeyboardButton("✅ Approve", callback_data=f"ap:{cid}"),
        InlineKeyboardButton("❌ Reject", callback_data=f"rj:{cid}"),
        InlineKeyboardButton("📄 Transcript", callback_data=f"tr:{cid}"),
        InlineKeyboardButton("🔄 Retry transcript", callback_data=f"rt:{cid}"),
    ]
    return InlineKeyboardMarkup([levels, actions[:2], actions[2:]])


def parse_callback(data: str | None) -> tuple[str, UUID, str | None] | None:
    """'lv:<uuid>:B' -> ('lv', UUID, 'B'); 'ap:<uuid>' -> ('ap', UUID, None)."""
    if not data:
        return None
    parts = data.split(":")
    if len(parts) not in (2, 3):
        return None
    try:
        candidate_id = UUID(parts[1])
    except ValueError:
        return None
    return parts[0], candidate_id, parts[2] if len(parts) == 3 else None


# --- channels ------------------------------------------------------------------


def channel_level_label(level: str | None) -> str:
    return LEVEL_BUTTON_LABELS[level] if level else "—"


def next_default_level(level: str | None) -> str | None:
    """Cycle: none -> SUPER -> BEGINNER -> INTER -> ADV -> none."""
    order: list[str | None] = [None, *LEVELS]
    return order[(order.index(level) + 1) % len(order)]


def channels_text(channels: list[Channel]) -> str:
    if not channels:
        return "Каналов пока нет. Добавьте: /addchannel <url | @handle | UC id>"
    lines = ["<b>Каналы</b>", ""]
    for i, ch in enumerate(channels, 1):
        status = "🟢" if ch.is_active else "⏸"
        synced = f"{ch.last_synced_at:%d.%m %H:%M}" if ch.last_synced_at else "ещё нет"
        handle = f" {escape(ch.handle)}" if ch.handle else ""
        lines.append(
            f"{i}. {status} <b>{escape(ch.title)}</b>{handle}\n"
            f"    уровень по умолчанию: {channel_level_label(ch.default_level)} · синк: {synced}"
        )
    lines += ["", "Кнопки: вкл/выкл · уровень по умолчанию (по кругу) · удалить"]
    return "\n".join(lines)


def channels_keyboard(channels: list[Channel]) -> InlineKeyboardMarkup | None:
    if not channels:
        return None
    rows = []
    for i, ch in enumerate(channels, 1):
        cid = str(ch.id)
        rows.append(
            [
                InlineKeyboardButton(
                    f"{i}. {'⏸ выкл' if ch.is_active else '▶️ вкл'}", callback_data=f"ch:tg:{cid}"
                ),
                InlineKeyboardButton(
                    f"🎯 {channel_level_label(ch.default_level)}", callback_data=f"ch:lv:{cid}"
                ),
                InlineKeyboardButton("🗑", callback_data=f"ch:rm:{cid}"),
            ]
        )
    return InlineKeyboardMarkup(rows)


def channel_delete_confirm(channel: Channel) -> tuple[str, InlineKeyboardMarkup]:
    text = f"Удалить канал <b>{escape(channel.title)}</b>?\nЧерновики останутся, но без привязки к каналу."
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🗑 Да, удалить", callback_data=f"ch:rmy:{channel.id}"),
                InlineKeyboardButton("Отмена", callback_data="ch:ls"),
            ]
        ]
    )
    return text, keyboard


BLOCKED_MESSAGE = (
    "⏳ YouTube временно заблокировал IP для субтитров. Попробуйте через час "
    "или пришлите текст ответом на сообщение."
)
SYNC_BLOCKED_NOTE = (
    "⚠️ YouTube временно заблокировал IP для субтитров — остальные транскрипции не запрашивались. "
    "Бот повторит их на следующих синках (по 5 за раз), или нажмите 🔄 через час."
)


def sync_summary(channels: int, created: int, errors: int) -> str:
    return f"Синк: каналов {channels}, новых черновиков {created}, ошибок {errors}"
