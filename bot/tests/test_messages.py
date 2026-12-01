import re
import uuid
from datetime import UTC, datetime

import pytest

from dreaming_bot.bot_db import Candidate
from dreaming_bot.levels import ADVANCED, BEGINNER, INTERMEDIATE, LEVELS
from dreaming_bot.messages import (
    CAPTION_LIMIT,
    candidate_caption,
    candidate_keyboard,
    channels_keyboard,
    final_caption,
    format_count,
    level_source,
    next_default_level,
    parse_callback,
    sync_summary,
)
from tests.fakes import make_channel


def make_candidate(**kwargs):
    defaults = dict(
        id=uuid.uuid4(),
        youtube_id="FO-4eJwv1iE",
        channel_id=None,
        channel_title="English with Lucy",
        title="B1 English Listening",
        thumbnail="https://i.ytimg.com/vi/FO-4eJwv1iE/maxresdefault.jpg",
        duration=1523,
        published_at=datetime(2026, 10, 1, tzinfo=UTC),
        suggested_level=INTERMEDIATE,
        selected_level=None,
        transcript="hello " * 2000,
        transcript_status="OK",
        status="DRAFT",
        telegram_message_id=None,
        prod_video_id=None,
        created_at=datetime.now(UTC),
        reviewed_at=None,
    )
    defaults.update(kwargs)
    return Candidate(**defaults)


def visible(html: str) -> str:
    return re.sub(r"<[^>]+>", "", html).replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def test_caption_contents():
    caption = candidate_caption(make_candidate())
    assert "B1 English Listening" in caption
    assert "English with Lucy" in caption
    assert "25:23" in caption
    assert "01.10.2026" in caption
    assert "https://www.youtube.com/watch?v=FO-4eJwv1iE" in caption
    assert "Intermediate</b> (из названия)" in caption
    assert "12 000 символов" in caption


def test_caption_escapes_html():
    caption = candidate_caption(make_candidate(title='<script> & Tom\'s "B1"', channel_title="A&B <ch>"))
    assert "<script>" not in caption
    assert "&lt;script&gt; &amp;" in caption
    assert "A&amp;B &lt;ch&gt;" in caption


def test_caption_length_limit_with_huge_title():
    caption = candidate_caption(make_candidate(title="x" * 5000, channel_title="y" * 5000), "footer")
    assert len(visible(caption)) <= CAPTION_LIMIT


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({}, "из названия"),
        ({"title": "Daily vlog", "suggested_level": BEGINNER}, "по каналу"),
        ({"selected_level": ADVANCED}, "выбран вручную"),
        ({"selected_level": INTERMEDIATE}, "из названия"),
        ({"title": "Daily vlog", "suggested_level": None}, "не определён"),
    ],
)
def test_level_source(kwargs, expected):
    assert level_source(make_candidate(**kwargs)) == expected


@pytest.mark.parametrize(
    ("kwargs", "text"),
    [
        ({"transcript": None, "transcript_status": "FAILED"}, "❌ не удалось"),
        ({"transcript": None, "transcript_status": "NONE"}, "— нет"),
    ],
)
def test_transcript_status_text(kwargs, text):
    assert text in candidate_caption(make_candidate(**kwargs))


def test_final_captions():
    approved = final_caption(make_candidate(status="APPROVED", selected_level=BEGINNER))
    assert approved.endswith("✅ Опубликовано как Beginner")
    assert final_caption(make_candidate(status="REJECTED")).endswith("❌ Отклонено")


def test_keyboard_marks_effective_level_and_fits_callback_limit():
    candidate = make_candidate(selected_level=ADVANCED)
    keyboard = candidate_keyboard(candidate)
    buttons = [b for row in keyboard.inline_keyboard for b in row]
    marked = [b.text for b in buttons if b.text.startswith("✓")]
    assert marked == ["✓ Adv"]
    assert all(len(b.callback_data.encode()) <= 64 for b in buttons)
    assert {b.callback_data.split(":")[0] for b in buttons} == {"lv", "ap", "rj", "tr", "rt"}


def test_keyboard_defaults_to_suggested_level():
    keyboard = candidate_keyboard(make_candidate())
    marked = [b.text for row in keyboard.inline_keyboard for b in row if b.text.startswith("✓")]
    assert marked == ["✓ Inter"]


def test_channels_keyboard_callback_limit():
    channels = [make_channel(), make_channel(is_active=False, default_level=BEGINNER)]
    keyboard = channels_keyboard(channels)
    assert all(len(b.callback_data.encode()) <= 64 for row in keyboard.inline_keyboard for b in row)
    assert channels_keyboard([]) is None


def test_parse_callback():
    cid = uuid.uuid4()
    assert parse_callback(f"lv:{cid}:B") == ("lv", cid, "B")
    assert parse_callback(f"ap:{cid}") == ("ap", cid, None)
    assert parse_callback("ap:not-a-uuid") is None
    assert parse_callback("garbage") is None
    assert parse_callback(None) is None


def test_next_default_level_cycles():
    seen = [None]
    for _ in range(len(LEVELS) + 1):
        seen.append(next_default_level(seen[-1]))
    assert seen == [None, *LEVELS, None]


def test_sync_summary():
    assert sync_summary(3, 5, 1) == "Синк: каналов 3, новых черновиков 5, ошибок 1"


def test_format_count():
    assert format_count(50000) == "50 000"
