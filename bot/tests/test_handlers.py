from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from telegram.ext import ApplicationHandlerStop

from dreaming_bot.config import Settings
from dreaming_bot.handlers import candidates as h
from dreaming_bot.handlers import commands
from dreaming_bot.handlers.commands import admin_gate
from dreaming_bot.levels import ADVANCED
from dreaming_bot.services import SERVICES_KEY, Services
from dreaming_bot.sync import SyncService
from dreaming_bot.transcripts import TranscriptResult
from tests.fakes import (
    FakeBotDb,
    FakeProdDb,
    FakeYouTube,
    make_channel,
    make_video,
    transcript_fetcher,
)

ADMIN = 1000
MSG_ID = 555


def make_env(videos=(), transcripts=None):
    settings = Settings(
        bot_token="t", admin_chat_id=ADMIN, youtube_api_key="k", bot_database_url="b", prod_database_url="p"
    )
    bot_db, prod_db, youtube = FakeBotDb(), FakeProdDb(), FakeYouTube(videos=videos)
    sync = SyncService(bot_db, prod_db, youtube, transcript_fetcher(transcripts), 7200, (0, 0))
    services = Services(settings, bot_db, prod_db, youtube, sync)
    bot = AsyncMock()
    tasks = []
    application = SimpleNamespace(
        bot_data={SERVICES_KEY: services},
        bot=bot,
        create_task=lambda coro, update=None: tasks.append(coro),
        tasks=tasks,
    )
    context = SimpleNamespace(application=application, bot=bot)
    return services, context, bot


async def run_tasks(context):
    """Run what handlers scheduled with application.create_task."""
    while context.application.tasks:
        await context.application.tasks.pop(0)


def callback_update(data, message_id=MSG_ID, chat_id=ADMIN):
    query = MagicMock()
    query.data = data
    query.answer = AsyncMock()
    query.message.message_id = message_id
    return SimpleNamespace(callback_query=query, effective_chat=SimpleNamespace(id=chat_id))


async def make_draft(services):
    result = await services.sync.add_video("vid00000001")
    await services.bot_db.set_message_id(result.candidate.id, MSG_ID)
    return result.candidate


# --- admin gate -----------------------------------------------------------------


async def test_admin_gate_blocks_strangers():
    _, context, _ = make_env()
    with pytest.raises(ApplicationHandlerStop):
        await admin_gate(SimpleNamespace(effective_chat=SimpleNamespace(id=999)), context)
    with pytest.raises(ApplicationHandlerStop):
        await admin_gate(SimpleNamespace(effective_chat=None), context)


async def test_admin_gate_allows_admin():
    _, context, _ = make_env()
    await admin_gate(SimpleNamespace(effective_chat=SimpleNamespace(id=ADMIN)), context)


# --- buttons ----------------------------------------------------------------------


async def test_level_button_sets_level_and_rerenders():
    services, context, bot = make_env([make_video("vid00000001", title="Daily vlog")])
    draft = await make_draft(services)
    update = callback_update(f"lv:{draft.id}:A")

    await h.on_candidate_button(update, context)

    assert services.bot_db.candidates[draft.id].selected_level == ADVANCED
    kwargs = bot.edit_message_caption.call_args.kwargs
    assert kwargs["message_id"] == MSG_ID
    assert "Advanced" in kwargs["caption"]
    assert kwargs["reply_markup"] is not None


async def test_approve_without_level_alerts():
    services, context, bot = make_env([make_video("vid00000001", title="Daily vlog")])
    draft = await make_draft(services)
    update = callback_update(f"ap:{draft.id}")

    await h.on_candidate_button(update, context)

    update.callback_query.answer.assert_awaited_once()
    args, kwargs = update.callback_query.answer.call_args
    assert "уровень" in args[0]
    assert kwargs["show_alert"] is True
    assert services.prod_db.inserts == 0
    bot.edit_message_caption.assert_not_awaited()


async def test_approve_publishes_and_removes_keyboard():
    services, context, bot = make_env([make_video("vid00000001", title="B2 podcast")])
    draft = await make_draft(services)

    await h.on_candidate_button(callback_update(f"ap:{draft.id}"), context)
    await h.on_candidate_button(callback_update(f"ap:{draft.id}"), context)  # double tap

    assert services.prod_db.inserts == 1
    kwargs = bot.edit_message_caption.call_args.kwargs
    assert kwargs["caption"].endswith("✅ Опубликовано как Intermediate")
    assert kwargs["reply_markup"] is None


async def test_reject():
    services, context, bot = make_env([make_video("vid00000001")])
    draft = await make_draft(services)
    await h.on_candidate_button(callback_update(f"rj:{draft.id}"), context)
    assert services.bot_db.candidates[draft.id].status == "REJECTED"
    kwargs = bot.edit_message_caption.call_args.kwargs
    assert kwargs["caption"].endswith("❌ Отклонено")
    assert kwargs["reply_markup"] is None


async def test_transcript_button_sends_file():
    services, context, bot = make_env([make_video("vid00000001")])
    draft = await make_draft(services)
    await h.on_candidate_button(callback_update(f"tr:{draft.id}"), context)
    kwargs = bot.send_document.call_args.kwargs
    assert kwargs["filename"] == "vid00000001.txt"
    assert kwargs["document"].getvalue() == b"transcript of vid00000001"


async def test_transcript_button_without_transcript():
    services, context, bot = make_env(
        [make_video("vid00000001")], transcripts={"vid00000001": TranscriptResult("NONE")}
    )
    draft = await make_draft(services)
    update = callback_update(f"tr:{draft.id}")
    await h.on_candidate_button(update, context)
    bot.send_document.assert_not_awaited()
    assert update.callback_query.answer.call_args.kwargs["show_alert"] is True


async def test_unknown_candidate():
    _, context, _ = make_env()
    update = callback_update("ap:00000000-0000-0000-0000-000000000000")
    await h.on_candidate_button(update, context)
    assert "не найден" in update.callback_query.answer.call_args.args[0]


# --- transcript reply ---------------------------------------------------------------


def reply_update(text=None, document=None, reply_to=MSG_ID):
    message = MagicMock()
    message.text = text
    message.document = document
    message.reply_to_message.message_id = reply_to
    message.reply_text = AsyncMock()
    return SimpleNamespace(effective_message=message, effective_chat=SimpleNamespace(id=ADMIN))


async def test_reply_with_text_sets_transcript():
    services, context, bot = make_env(
        [make_video("vid00000001")], transcripts={"vid00000001": TranscriptResult("FAILED")}
    )
    draft = await make_draft(services)
    update = reply_update(text="  Hello world.\r\nSecond line.  ")

    await h.on_transcript_reply(update, context)

    stored = services.bot_db.candidates[draft.id]
    assert stored.transcript == "Hello world.\nSecond line."
    assert stored.transcript_status == "OK"
    bot.edit_message_caption.assert_awaited_once()
    assert "сохранена" in update.effective_message.reply_text.call_args.args[0]


async def test_reply_with_txt_document():
    services, context, _ = make_env([make_video("vid00000001")])
    draft = await make_draft(services)
    file = MagicMock()
    file.download_as_bytearray = AsyncMock(return_value=bytearray("﻿Привет text".encode()))
    document = MagicMock(file_name="t.TXT", mime_type="text/plain", file_size=100)
    document.get_file = AsyncMock(return_value=file)

    await h.on_transcript_reply(reply_update(document=document), context)

    assert services.bot_db.candidates[draft.id].transcript == "Привет text"


async def test_reply_with_non_txt_document_rejected():
    services, context, _ = make_env([make_video("vid00000001")])
    draft = await make_draft(services)
    document = MagicMock(file_name="t.pdf", mime_type="application/pdf", file_size=100)
    update = reply_update(document=document)

    await h.on_transcript_reply(update, context)

    assert services.bot_db.candidates[draft.id].transcript == "transcript of vid00000001"
    assert ".txt" in update.effective_message.reply_text.call_args.args[0]


async def test_reply_to_unrelated_message_ignored():
    services, context, bot = make_env([make_video("vid00000001")])
    await make_draft(services)
    update = reply_update(text="hi", reply_to=1)
    await h.on_transcript_reply(update, context)
    update.effective_message.reply_text.assert_not_awaited()
    bot.edit_message_caption.assert_not_awaited()


async def test_retry_button_when_ip_blocked():
    services, context, bot = make_env(
        [make_video("vid00000001")], transcripts={"vid00000001": TranscriptResult("FAILED")}
    )
    draft = await make_draft(services)
    services.sync.fetch_transcript = transcript_fetcher(
        {"vid00000001": TranscriptResult("FAILED", error="IpBlocked", blocked=True)}
    )
    update = callback_update(f"rt:{draft.id}")

    await h.on_candidate_button(update, context)
    # Button is answered immediately, before the (slow) fetch.
    assert "Запрашиваю" in update.callback_query.answer.call_args.args[0]
    await run_tasks(context)

    args, kwargs = bot.send_message.call_args
    assert "заблокировал IP" in args[1]
    assert "через час" in args[1]
    assert kwargs["reply_to_message_id"] == MSG_ID
    assert services.bot_db.candidates[draft.id].transcript_status == "FAILED"


async def test_retry_button_success_updates_caption_without_message():
    services, context, bot = make_env(
        [make_video("vid00000001")], transcripts={"vid00000001": TranscriptResult("FAILED")}
    )
    draft = await make_draft(services)
    services.sync.fetch_transcript = transcript_fetcher()

    await h.on_candidate_button(callback_update(f"rt:{draft.id}"), context)
    await run_tasks(context)

    assert services.bot_db.candidates[draft.id].transcript_status == "OK"
    assert "✅" in bot.edit_message_caption.call_args.kwargs["caption"]
    bot.send_message.assert_not_awaited()


async def test_add_command_runs_in_background():
    services, context, bot = make_env([make_video("vid00000001", title="B1 story")])
    progress = AsyncMock()
    message = MagicMock(reply_text=AsyncMock(return_value=progress))
    update = SimpleNamespace(effective_message=message, effective_chat=SimpleNamespace(id=ADMIN))
    context.args = ["https://youtu.be/vid00000001"]

    await commands.add_video(update, context)
    assert services.bot_db.candidates == {}  # nothing done yet
    await run_tasks(context)

    progress.delete.assert_awaited_once()
    assert bot.send_photo.await_count == 1
    assert len(services.bot_db.candidates) == 1


async def test_sync_sends_drafts_as_they_are_created(monkeypatch):
    channel = make_channel(created_at=datetime(2026, 9, 1, tzinfo=UTC))
    videos = [make_video(f"vid0000000{i}") for i in range(3)]
    services, context, bot = make_env(videos)
    services.bot_db.channels[channel.id] = channel
    services.youtube.playlist = [v.youtube_id for v in videos]
    monkeypatch.setattr(commands, "SEND_PAUSE_SECONDS", 0)

    sent_before_fetch = []
    original = services.sync.fetch_transcript

    async def fetch(youtube_id):
        sent_before_fetch.append(bot.send_photo.await_count)
        return await original(youtube_id)

    services.sync.fetch_transcript = fetch
    await commands.run_sync(context.application, manual=True)

    # Draft N was already in Telegram before transcript N+1 was requested.
    assert sent_before_fetch == [0, 1, 2]
    assert bot.send_photo.await_count == 3
    assert "новых черновиков 3" in bot.send_message.call_args.args[1]
