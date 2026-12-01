import asyncio
import dataclasses
import time
from datetime import UTC, datetime, timedelta

import pytest

from dreaming_bot.levels import ADVANCED, BEGINNER, INTERMEDIATE
from dreaming_bot.sync import (
    LAST_GLOBAL_SYNC_KEY,
    SyncInProgress,
    SyncService,
    is_sync_due,
    seconds_until_sync,
    skip_reason,
    suggest_level,
)
from dreaming_bot.transcripts import TranscriptResult
from tests.fakes import (
    FakeBotDb,
    FakeProdDb,
    FakeYouTube,
    make_channel,
    make_video,
    transcript_fetcher,
)


def vid(n):
    return f"vid{n:08d}"


def make_service(channels=(), playlist=(), videos=(), prod=(), transcripts=None, max_duration=7200):
    bot_db = FakeBotDb(channels)
    prod_db = FakeProdDb(prod)
    youtube = FakeYouTube(playlist, videos)
    service = SyncService(bot_db, prod_db, youtube, transcript_fetcher(transcripts), max_duration, (0, 0))
    return service, bot_db, prod_db, youtube


# --- pure helpers -------------------------------------------------------------


@pytest.mark.parametrize(
    ("video", "reason"),
    [
        (make_video(vid(1), duration=600), None),
        (make_video(vid(1), duration=59), "короче минуты (Shorts?)"),
        (make_video(vid(1), duration=60), None),
        (make_video(vid(1), duration=7200), None),
        (make_video(vid(1), duration=7201), "слишком длинное"),
        (make_video(vid(1), live="live"), "трансляция"),
        (make_video(vid(1), live="upcoming"), "трансляция"),
    ],
)
def test_skip_reason(video, reason):
    assert skip_reason(video, 7200) == reason


def test_suggest_level():
    assert suggest_level("B1 listening", ADVANCED) == INTERMEDIATE
    assert suggest_level("Daily vlog", ADVANCED) == ADVANCED
    assert suggest_level("Daily vlog", None) is None
    assert suggest_level("A2-B1 practice", BEGINNER) == BEGINNER


def test_is_sync_due():
    now = datetime(2026, 10, 20, 12, tzinfo=UTC)
    assert is_sync_due(None, 48, now)
    assert is_sync_due("garbage", 48, now)
    assert is_sync_due((now - timedelta(hours=49)).isoformat(), 48, now)
    assert not is_sync_due((now - timedelta(hours=47)).isoformat(), 48, now)
    assert not is_sync_due("2026-10-20T00:00:00", 48, now)  # naive -> UTC


# --- channel sync -------------------------------------------------------------


async def test_sync_creates_drafts_and_filters():
    channel = make_channel(default_level=BEGINNER)
    videos = [
        make_video(vid(1), title="Intermediate English story"),
        make_video(vid(2), title="My morning routine"),
        make_video(vid(3), duration=30),  # short
        make_video(vid(4), live="upcoming"),
        make_video(vid(5), duration=9000),  # too long
        make_video(vid(6)),  # already on the site
    ]
    service, bot_db, _, _ = make_service(
        [channel], playlist=[v.youtube_id for v in videos], videos=videos, prod=[vid(6)]
    )

    report = await service.sync_all()

    assert report.channels == 1
    assert report.errors == []
    created = {c.youtube_id: c for c in report.created}
    assert set(created) == {vid(1), vid(2)}
    assert created[vid(1)].suggested_level == INTERMEDIATE
    assert created[vid(2)].suggested_level == BEGINNER  # channel default
    assert created[vid(1)].transcript_status == "OK"
    assert created[vid(1)].channel_id == channel.id
    assert bot_db.channels[channel.id].last_synced_at is not None
    assert LAST_GLOBAL_SYNC_KEY in bot_db.state


async def test_repeated_sync_does_not_duplicate():
    channel = make_channel()
    videos = [make_video(vid(i)) for i in range(5)]
    service, bot_db, _, youtube = make_service(
        [channel], playlist=[v.youtube_id for v in videos], videos=videos
    )

    first = await service.sync_all()
    second = await service.sync_all()

    assert len(first.created) == 5
    assert second.created == []
    assert len(bot_db.candidates) == 5
    assert youtube.requested == [[v.youtube_id for v in videos]]  # nothing re-requested


async def test_first_sync_limited_to_20():
    channel = make_channel()
    videos = [make_video(vid(i)) for i in range(50)]
    service, _, _, _ = make_service([channel], playlist=[v.youtube_id for v in videos], videos=videos)

    report = await service.sync_all()

    assert [c.youtube_id for c in report.created] == [vid(i) for i in range(20)]


async def test_later_sync_not_limited():
    # Channel added before these uploads: all 30 are new, no first-sync cap.
    channel = make_channel(last_synced_at=datetime.now(UTC), created_at=datetime(2026, 9, 1, tzinfo=UTC))
    videos = [make_video(vid(i)) for i in range(30)]
    service, _, _, _ = make_service([channel], playlist=[v.youtube_id for v in videos], videos=videos)

    assert len((await service.sync_all()).created) == 30


async def test_second_sync_does_not_pull_videos_cut_by_first_sync():
    """Regression: add channel, sync (20 of 50), sync again -> the other 30 must not arrive."""
    added_at = datetime(2026, 10, 20, 8, tzinfo=UTC)
    channel = make_channel(created_at=added_at)
    old = [make_video(vid(i)) for i in range(50)]  # published 2026-10-01, before the channel was added
    service, _, _, youtube = make_service([channel], playlist=[v.youtube_id for v in old], videos=old)

    assert len((await service.sync_all()).created) == 20
    assert (await service.sync_all()).created == []

    # A real new upload still comes through.
    fresh = dataclasses.replace(make_video(vid(99)), published_at=added_at + timedelta(hours=1))
    youtube.videos[fresh.youtube_id] = fresh
    youtube.playlist.insert(0, fresh.youtube_id)
    assert [c.youtube_id for c in (await service.sync_all()).created] == [vid(99)]


async def test_inactive_channels_skipped():
    channel = make_channel(is_active=False)
    service, _, _, _ = make_service([channel], playlist=[vid(1)], videos=[make_video(vid(1))])
    report = await service.sync_all()
    assert report.channels == 0
    assert report.created == []


async def test_transcript_failure_still_creates_draft():
    channel = make_channel()
    service, _, _, _ = make_service(
        [channel],
        playlist=[vid(1), vid(2)],
        videos=[make_video(vid(1)), make_video(vid(2))],
        transcripts={vid(1): TranscriptResult("FAILED", error="blocked"), vid(2): TranscriptResult("NONE")},
    )
    report = await service.sync_all()
    statuses = {c.youtube_id: (c.transcript_status, c.transcript) for c in report.created}
    assert statuses == {vid(1): ("FAILED", None), vid(2): ("NONE", None)}


async def test_channel_error_is_reported_and_others_continue():
    bad = make_channel(title="Broken", youtube_channel_id="UC" + "b" * 22)
    good = make_channel(title="Good")
    service, _, _, youtube = make_service([bad, good], playlist=[vid(1)], videos=[make_video(vid(1))])

    original = youtube.playlist_video_ids

    async def flaky(playlist_id, limit=50):
        if playlist_id == "UUbroken":
            raise RuntimeError("quota")
        return await original(playlist_id, limit)

    bad.uploads_playlist_id = "UUbroken"
    youtube.playlist_video_ids = flaky

    report = await service.sync_all()
    assert report.errors == ["Broken: quota"]
    assert [c.youtube_id for c in report.created] == [vid(1)]


async def test_concurrent_sync_rejected():
    service, _, _, _ = make_service([make_channel()])
    async with service.lock:
        with pytest.raises(SyncInProgress):
            await service.sync_all()


# --- manual add ---------------------------------------------------------------


async def test_add_video():
    service, _, _, _ = make_service(videos=[make_video(vid(1), title="C1 podcast")])
    result = await service.add_video(f"https://youtu.be/{vid(1)}?si=abc")
    assert result.error is None
    assert result.candidate.channel_id is None
    assert result.candidate.suggested_level == ADVANCED


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("https://vimeo.com/1", "id видео"),
        (f"https://youtu.be/{vid(9)}", "не найдено"),
        (f"https://youtu.be/{vid(2)}", "уже есть на сайте"),
        (f"https://youtu.be/{vid(3)}", "трансляция"),
    ],
)
async def test_add_video_errors(url, message):
    service, _, _, _ = make_service(videos=[make_video(vid(3), live="live")], prod=[vid(2)])
    result = await service.add_video(url)
    assert result.candidate is None
    assert message in result.error


async def test_add_video_twice():
    service, _, _, _ = make_service(videos=[make_video(vid(1))])
    assert (await service.add_video(vid(1))).candidate
    second = await service.add_video(vid(1))
    assert second.candidate is None
    assert "уже есть в боте" in second.error


# --- approve ------------------------------------------------------------------


async def _draft(service):
    return (await service.add_video(vid(1))).candidate


async def test_approve_requires_level():
    service, _, prod, _ = make_service(videos=[make_video(vid(1), title="Daily vlog")])
    candidate = await _draft(service)
    result = await service.approve(candidate.id)
    assert not result.ok
    assert "уровень" in result.message
    assert prod.inserts == 0


async def test_approve_requires_transcript():
    service, _, prod, _ = make_service(
        videos=[make_video(vid(1), title="B1 story")], transcripts={vid(1): TranscriptResult("NONE")}
    )
    candidate = await _draft(service)
    result = await service.approve(candidate.id)
    assert not result.ok
    assert "транскрипц" in result.message.lower()
    assert prod.inserts == 0


async def test_approve_inserts_once():
    service, bot_db, prod, _ = make_service(videos=[make_video(vid(1), title="Daily vlog")])
    candidate = await _draft(service)
    await bot_db.set_selected_level(candidate.id, ADVANCED)

    first = await service.approve(candidate.id)
    second = await service.approve(candidate.id)

    assert first.ok and second.ok
    assert prod.inserts == 1
    stored = prod.videos[vid(1)]
    assert stored.level == ADVANCED
    assert stored.transcript == f"transcript of {vid(1)}"
    assert first.candidate.status == "APPROVED"
    assert first.candidate.prod_video_id == "prod-1"


async def test_concurrent_approve_inserts_once():
    service, _, prod, _ = make_service(videos=[make_video(vid(1), title="B2 talk")])
    candidate = await _draft(service)
    results = await asyncio.gather(*(service.approve(candidate.id) for _ in range(5)))
    assert all(r.ok for r in results)
    assert prod.inserts == 1


async def test_approve_when_already_in_prod():
    """Bot crashed after prod insert but before marking APPROVED: no duplicate on retry."""
    service, bot_db, prod, _ = make_service(videos=[make_video(vid(1), title="B2 talk")])
    candidate = await _draft(service)
    prod.ids[vid(1)] = "already"

    result = await service.approve(candidate.id)

    assert result.ok
    assert "дубль не создан" in result.message
    assert prod.inserts == 0
    assert bot_db.candidates[candidate.id].prod_video_id == "already"


async def test_retry_transcript_keeps_existing_on_failure():
    service, bot_db, _, _ = make_service(videos=[make_video(vid(1))])
    candidate = await _draft(service)
    await bot_db.set_transcript(candidate.id, "manual text", "OK")
    service.fetch_transcript = transcript_fetcher({vid(1): TranscriptResult("FAILED", error="x")})

    updated, result = await service.retry_transcript(candidate.id)

    assert result.status == "FAILED"
    assert updated.transcript == "manual text"


async def test_retry_transcript_success():
    service, _, _, _ = make_service(
        videos=[make_video(vid(1))], transcripts={vid(1): TranscriptResult("FAILED")}
    )
    candidate = await _draft(service)
    assert candidate.transcript_status == "FAILED"
    service.fetch_transcript = transcript_fetcher()
    updated, result = await service.retry_transcript(candidate.id)
    assert result.status == "OK"
    assert updated.transcript_status == "OK"


def test_seconds_until_sync():
    now = datetime(2026, 10, 20, 12, tzinfo=UTC)
    assert seconds_until_sync(None, 48, now) == 0
    assert seconds_until_sync((now - timedelta(hours=50)).isoformat(), 48, now) == 0
    assert seconds_until_sync((now - timedelta(hours=46)).isoformat(), 48, now) == 7200


# --- transcript throttling / IP block -------------------------------------------------

BLOCKED = TranscriptResult("FAILED", error="IpBlocked", blocked=True)


def recording_fetcher(outcome):
    """outcome(youtube_id, call_number) -> TranscriptResult; records calls with timestamps."""
    calls: list[tuple[str, float]] = []

    async def fetch(youtube_id):
        calls.append((youtube_id, time.monotonic()))
        return outcome(youtube_id, len(calls))

    return fetch, calls


def ok(youtube_id, _n):
    return TranscriptResult("OK", f"transcript of {youtube_id}")


async def test_transcripts_are_spaced_out():
    videos = [make_video(vid(i)) for i in range(3)]
    service, _, _, _ = make_service([make_channel()], playlist=[v.youtube_id for v in videos], videos=videos)
    service.fetch_transcript, calls = recording_fetcher(ok)
    service.transcript_pause = (0.05, 0.05)

    await service.sync_all()

    gaps = [b[1] - a[1] for a, b in zip(calls, calls[1:], strict=False)]
    assert len(calls) == 3
    assert all(gap >= 0.045 for gap in gaps)


async def test_block_stops_transcript_requests_for_rest_of_sync():
    videos = [make_video(vid(i)) for i in range(6)]
    service, bot_db, _, _ = make_service(
        [make_channel()], playlist=[v.youtube_id for v in videos], videos=videos
    )
    service.fetch_transcript, calls = recording_fetcher(lambda yid, n: BLOCKED if n >= 3 else ok(yid, n))

    report = await service.sync_all()

    assert len(calls) == 3  # 2 OK, 1 blocked, then no more requests
    assert len(report.created) == 6  # drafts are still created
    assert [c.transcript_status for c in report.created] == [
        "OK",
        "OK",
        "FAILED",
        "FAILED",
        "FAILED",
        "FAILED",
    ]
    assert report.transcripts_blocked
    assert report.recovered == []


async def test_block_flag_resets_on_next_sync():
    channel = make_channel(created_at=datetime(2026, 9, 1, tzinfo=UTC))
    service, _, _, youtube = make_service([channel], playlist=[vid(1)], videos=[make_video(vid(1))])
    service.fetch_transcript, calls = recording_fetcher(lambda yid, n: BLOCKED if n == 1 else ok(yid, n))

    assert (await service.sync_all()).transcripts_blocked
    youtube.videos[vid(2)] = make_video(vid(2))
    youtube.playlist.insert(0, vid(2))
    second = await service.sync_all()

    assert not second.transcripts_blocked
    assert [c.transcript_status for c in second.created] == ["OK"]


async def _failed_drafts(service, bot_db, n):
    for i in range(n):
        service.youtube.videos[vid(i)] = make_video(vid(i))
    service.fetch_transcript = transcript_fetcher({vid(i): TranscriptResult("FAILED") for i in range(n)})
    for i in range(n):
        await service.add_video(vid(i))


async def test_sync_retries_failed_transcripts_in_rotation():
    service, bot_db, _, _ = make_service()
    await _failed_drafts(service, bot_db, 7)
    service.fetch_transcript, calls = recording_fetcher(ok)

    first = await service.sync_all()
    second = await service.sync_all()

    assert [c.youtube_id for c in first.recovered] == [vid(i) for i in range(5)]
    assert [c.youtube_id for c in second.recovered] == [vid(5), vid(6)]
    assert all(c.transcript_status == "OK" for c in bot_db.candidates.values())


async def test_sync_retries_failed_before_new_videos():
    channel = make_channel(created_at=datetime(2026, 9, 1, tzinfo=UTC))
    service, _, _, youtube = make_service([channel])
    await _failed_drafts(service, None, 2)
    youtube.videos[vid(9)] = make_video(vid(9))
    youtube.playlist.insert(0, vid(9))
    service.fetch_transcript, calls = recording_fetcher(ok)

    report = await service.sync_all()

    assert [yid for yid, _ in calls] == [vid(0), vid(1), vid(9)]
    assert [c.youtube_id for c in report.recovered] == [vid(0), vid(1)]
    assert [c.youtube_id for c in report.created] == [vid(9)]


async def test_failed_retry_rotates_to_back_of_queue():
    service, bot_db, _, _ = make_service()
    await _failed_drafts(service, bot_db, 7)
    # vid(0) keeps failing with a non-block error; it must not hog a slot every sync.
    service.fetch_transcript, calls = recording_fetcher(
        lambda yid, n: TranscriptResult("FAILED", error="VideoUnplayable") if yid == vid(0) else ok(yid, n)
    )

    await service.sync_all()
    await service.sync_all()

    assert [yid for yid, _ in calls] == [vid(i) for i in range(5)] + [vid(5), vid(6), vid(0)]


async def test_failed_retry_stops_on_block_and_keeps_queue_position():
    service, bot_db, _, _ = make_service()
    await _failed_drafts(service, bot_db, 3)
    service.fetch_transcript, calls = recording_fetcher(lambda yid, n: BLOCKED)

    report = await service.sync_all()

    assert len(calls) == 1
    assert report.transcripts_blocked
    assert all(c.transcript_checked_at is None for c in bot_db.candidates.values())  # untouched
    queue = await bot_db.list_failed_transcripts(5)
    assert queue[0].youtube_id == vid(0)


async def test_failed_retry_none_stops_retrying():
    service, bot_db, _, _ = make_service()
    await _failed_drafts(service, bot_db, 1)
    service.fetch_transcript, _ = recording_fetcher(lambda yid, n: TranscriptResult("NONE"))

    await service.sync_all()

    assert await bot_db.list_failed_transcripts(5) == []


async def test_retry_button_when_blocked_keeps_status():
    service, bot_db, _, _ = make_service(
        videos=[make_video(vid(1))], transcripts={vid(1): TranscriptResult("FAILED")}
    )
    candidate = await _draft(service)
    service.fetch_transcript, _ = recording_fetcher(lambda yid, n: BLOCKED)

    updated, result = await service.retry_transcript(candidate.id)

    assert result.blocked
    assert bot_db.candidates[candidate.id].transcript_status == "FAILED"
