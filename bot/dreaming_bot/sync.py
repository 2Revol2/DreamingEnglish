"""Sync logic: channels -> new drafts; manual /add; approve to prod.

Telegram-agnostic so it can be tested with fakes.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

from .bot_db import BotDb, Candidate, Channel, NewCandidate
from .levels import LEVEL_LABELS, detect_level
from .prod_db import ProdDb, ProdVideo
from .transcripts import TranscriptResult
from .youtube import VideoInfo, YouTubeClient, YouTubeError
from .youtube_ids import extract_video_id

log = logging.getLogger(__name__)

MIN_DURATION_SECONDS = 60
FIRST_SYNC_LIMIT = 20
PLAYLIST_LIMIT = 50
LAST_GLOBAL_SYNC_KEY = "last_global_sync_at"
# Each transcript is ~3 requests to youtube.com; back-to-back fetches get the IP blocked.
# Overridden by TRANSCRIPT_PAUSE_MIN/MAX_SECONDS.
TRANSCRIPT_PAUSE_SECONDS = (10.0, 20.0)
RETRY_FAILED_PER_SYNC = 5
BLOCKED_TRANSCRIPT = TranscriptResult("FAILED", error="skipped: IP blocked", blocked=True)

TranscriptFetcher = Callable[[str], Awaitable[TranscriptResult]]
CandidateCallback = Callable[[Candidate], Awaitable[None]]


class SyncInProgress(RuntimeError):
    pass


@dataclass(slots=True)
class SyncReport:
    channels: int = 0
    created: list[Candidate] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    recovered: list[Candidate] = field(default_factory=list)  # FAILED transcripts fetched now
    transcripts_blocked: bool = False


async def _notify(callback: CandidateCallback | None, candidate: Candidate) -> None:
    """A failing callback (e.g. Telegram down) must not abort the sync."""
    if callback is None:
        return
    try:
        await callback(candidate)
    except Exception:
        log.exception("Callback failed for draft %s", candidate.id)


def skip_reason(video: VideoInfo, max_duration: int) -> str | None:
    """Why a video should not become a draft (None = keep)."""
    if video.live_broadcast_content in ("live", "upcoming"):
        return "трансляция"
    if video.duration < MIN_DURATION_SECONDS:
        return "короче минуты (Shorts?)"
    if video.duration > max_duration:
        return "слишком длинное"
    return None


def is_new_upload(video: VideoInfo, channel: Channel) -> bool:
    """Published after the channel was added to the bot (unknown date: keep)."""
    return video.published_at is None or video.published_at >= channel.created_at


def suggest_level(title: str, channel_default: str | None) -> str | None:
    return detect_level(title) or channel_default


def seconds_until_sync(
    last_sync_iso: str | None, interval_hours: float, now: datetime | None = None
) -> float:
    """0 if a sync is due now (never synced / overdue), else seconds until it is."""
    if not last_sync_iso:
        return 0.0
    try:
        last = datetime.fromisoformat(last_sync_iso)
    except ValueError:
        return 0.0
    if last.tzinfo is None:
        last = last.replace(tzinfo=UTC)
    now = now or datetime.now(UTC)
    remaining = timedelta(hours=interval_hours) - (now - last)
    return max(0.0, remaining.total_seconds())


def is_sync_due(last_sync_iso: str | None, interval_hours: float, now: datetime | None = None) -> bool:
    return seconds_until_sync(last_sync_iso, interval_hours, now) == 0


@dataclass(frozen=True, slots=True)
class AddResult:
    candidate: Candidate | None
    error: str | None = None


@dataclass(frozen=True, slots=True)
class ApproveResult:
    ok: bool
    message: str
    candidate: Candidate | None = None


class SyncService:
    def __init__(
        self,
        bot_db: BotDb,
        prod_db: ProdDb,
        youtube: YouTubeClient,
        fetch_transcript: TranscriptFetcher,
        max_duration_seconds: int,
        transcript_pause: tuple[float, float] = TRANSCRIPT_PAUSE_SECONDS,
    ) -> None:
        self.bot_db = bot_db
        self.prod_db = prod_db
        self.youtube = youtube
        self.fetch_transcript = fetch_transcript
        self.max_duration = max_duration_seconds
        self.lock = asyncio.Lock()
        self.transcript_pause = transcript_pause
        # One transcript request at a time across sync, /add and the Retry button.
        self._transcript_lock = asyncio.Lock()
        self._last_transcript_at = float("-inf")
        self._blocked_in_sync = False
        # Approvals are serialized: double taps must not race the prod existence check.
        self._approve_lock = asyncio.Lock()

    # --- sync ----------------------------------------------------------------

    async def sync_all(
        self,
        on_created: CandidateCallback | None = None,
        on_recovered: CandidateCallback | None = None,
    ) -> SyncReport:
        """Sync all active channels. Raises SyncInProgress if one is already running.

        Callbacks fire as soon as each draft is created / gets its transcript, so with the
        slow transcript pace drafts reach Telegram during the sync, not all at the end.
        """
        if self.lock.locked():
            raise SyncInProgress()
        async with self.lock:
            self._blocked_in_sync = False
            report = SyncReport()
            # Failed drafts first: they have waited longest, new uploads come after them.
            try:
                report.recovered = await self.retry_failed_transcripts(on_recovered=on_recovered)
            except Exception as exc:
                log.exception("Retrying failed transcripts failed")
                report.errors.append(f"повтор транскрипций: {exc}")
            channels = await self.bot_db.list_channels(active_only=True)
            report.channels = len(channels)
            prod_ids = await self.prod_db.existing_youtube_ids() if channels else set()
            for channel in channels:
                try:
                    report.created.extend(await self.sync_channel(channel, prod_ids, on_created))
                except Exception as exc:
                    log.exception("Sync of channel %s failed", channel.title)
                    report.errors.append(f"{channel.title}: {exc}")
            report.transcripts_blocked = self._blocked_in_sync
            await self.bot_db.set_state(LAST_GLOBAL_SYNC_KEY, datetime.now(UTC).isoformat())
            return report

    async def sync_channel(
        self, channel: Channel, prod_ids: set[str], on_created: CandidateCallback | None = None
    ) -> list[Candidate]:
        ids = await self.youtube.playlist_video_ids(channel.uploads_playlist_id, PLAYLIST_LIMIT)
        known = await self.bot_db.known_youtube_ids(ids)
        new_ids = [v for v in ids if v not in known and v not in prod_ids]

        created: list[Candidate] = []
        if new_ids:
            videos = await self.youtube.get_videos(new_ids)
            videos = [v for v in videos if skip_reason(v, self.max_duration) is None]
            if channel.last_synced_at is None:
                videos = videos[:FIRST_SYNC_LIMIT]
            else:
                # Later syncs only pick up new uploads. Without this, the older videos the
                # first sync cut off (21st..50th) would arrive as drafts on the second sync.
                videos = [v for v in videos if is_new_upload(v, channel)]
            for video in videos:
                candidate = await self._create_candidate(video, channel, in_sync=True)
                if candidate:
                    created.append(candidate)
                    await _notify(on_created, candidate)
        await self.bot_db.mark_channel_synced(channel.id)
        return created

    # --- transcripts ---------------------------------------------------------

    async def _fetch_transcript(self, youtube_id: str, in_sync: bool = False) -> TranscriptResult:
        """Throttled fetch. Inside a sync, stop asking YouTube once it has blocked us."""
        async with self._transcript_lock:
            if in_sync and self._blocked_in_sync:
                return BLOCKED_TRANSCRIPT
            wait = random.uniform(*self.transcript_pause) - (time.monotonic() - self._last_transcript_at)
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                result = await self.fetch_transcript(youtube_id)
            finally:
                self._last_transcript_at = time.monotonic()
            if result.blocked and in_sync:
                self._blocked_in_sync = True
            return result

    async def retry_failed_transcripts(
        self, limit: int = RETRY_FAILED_PER_SYNC, on_recovered: CandidateCallback | None = None
    ) -> list[Candidate]:
        """Re-fetch a few FAILED transcripts (least recently tried first). Returns drafts that
        now have one."""
        recovered: list[Candidate] = []
        for candidate in await self.bot_db.list_failed_transcripts(limit):
            result = await self._fetch_transcript(candidate.youtube_id, in_sync=True)
            if result.blocked:
                break  # leave it as is; checked_at untouched so it stays first in line
            updated = await self.bot_db.set_transcript(
                candidate.id, result.text if result.status == "OK" else None, result.status
            )
            if updated and result.status == "OK":
                recovered.append(updated)
                await _notify(on_recovered, updated)
        return recovered

    async def _create_candidate(
        self, video: VideoInfo, channel: Channel | None, in_sync: bool = False
    ) -> Candidate | None:
        transcript = await self._fetch_transcript(video.youtube_id, in_sync=in_sync)
        return await self.bot_db.create_candidate(
            NewCandidate(
                youtube_id=video.youtube_id,
                channel_id=channel.id if channel else None,
                channel_title=video.channel_title or (channel.title if channel else ""),
                title=video.title,
                thumbnail=video.thumbnail,
                duration=video.duration,
                published_at=video.published_at,
                suggested_level=suggest_level(video.title, channel.default_level if channel else None),
                transcript=transcript.text if transcript.status == "OK" else None,
                transcript_status=transcript.status,
            )
        )

    # --- manual add ----------------------------------------------------------

    async def add_video(self, url: str) -> AddResult:
        youtube_id = extract_video_id(url)
        if not youtube_id:
            return AddResult(None, "Не удалось найти id видео в ссылке.")
        existing = await self.bot_db.get_candidate_by_youtube_id(youtube_id)
        if existing:
            return AddResult(None, f"Это видео уже есть в боте (статус {existing.status}).")
        if await self.prod_db.find_video(youtube_id):
            return AddResult(None, "Это видео уже есть на сайте.")
        try:
            videos = await self.youtube.get_videos([youtube_id])
        except YouTubeError as exc:
            return AddResult(None, f"Ошибка YouTube API: {exc}")
        if not videos:
            return AddResult(None, "Видео не найдено (удалено или приватное).")
        video = videos[0]
        if video.live_broadcast_content in ("live", "upcoming"):
            return AddResult(None, "Это трансляция (live/upcoming) — добавить можно после окончания.")
        candidate = await self._create_candidate(video, None)
        if not candidate:
            return AddResult(None, "Это видео уже есть в боте.")
        return AddResult(candidate)

    async def retry_transcript(self, candidate_id: UUID) -> tuple[Candidate | None, TranscriptResult]:
        candidate = await self.bot_db.get_candidate(candidate_id)
        if not candidate or candidate.status != "DRAFT":
            return candidate, TranscriptResult("FAILED", error="not a draft")
        result = await self._fetch_transcript(candidate.youtube_id)
        if result.blocked:
            return candidate, result  # keep the status; nothing new learned
        if result.status != "OK" and candidate.has_transcript:
            # Keep a transcript we already have (e.g. uploaded manually).
            return candidate, result
        updated = await self.bot_db.set_transcript(
            candidate_id, result.text if result.status == "OK" else None, result.status
        )
        return updated, result

    # --- approve -------------------------------------------------------------

    async def approve(self, candidate_id: UUID) -> ApproveResult:
        async with self._approve_lock:
            return await self._approve(candidate_id)

    async def _approve(self, candidate_id: UUID) -> ApproveResult:
        candidate = await self.bot_db.get_candidate(candidate_id)
        if not candidate:
            return ApproveResult(False, "Черновик не найден.")
        if candidate.status == "APPROVED":
            return ApproveResult(True, "Уже опубликовано.", candidate)
        if candidate.status != "DRAFT":
            return ApproveResult(False, "Черновик уже отклонён.", candidate)
        level = candidate.level
        if not level:
            return ApproveResult(False, "Сначала выберите уровень.", candidate)
        if not candidate.has_transcript:
            return ApproveResult(
                False,
                "Нет транскрипции. Нажмите «Retry transcript» или пришлите текст/.txt "
                "ответом на это сообщение.",
                candidate,
            )

        result = await self.prod_db.insert_video(
            ProdVideo(
                youtube_id=candidate.youtube_id,
                title=candidate.title,
                duration=candidate.duration,
                thumbnail=candidate.thumbnail,
                level=level,
                transcript=candidate.transcript or "",
            )
        )
        await self.bot_db.mark_approved(candidate.id, result.video_id, level)
        updated = await self.bot_db.get_candidate(candidate.id)
        message = f"Опубликовано как {LEVEL_LABELS[level]}"
        if not result.created:
            message += " (видео уже было на сайте, дубль не создан)"
        return ApproveResult(True, message, updated)
