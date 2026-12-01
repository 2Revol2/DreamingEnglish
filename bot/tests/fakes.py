"""In-memory stand-ins for BotDb / ProdDb / YouTubeClient."""

from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, datetime

from dreaming_bot.bot_db import Candidate, Channel, NewCandidate
from dreaming_bot.prod_db import InsertResult, ProdVideo
from dreaming_bot.transcripts import TranscriptResult
from dreaming_bot.youtube import VideoInfo


def make_video(youtube_id, title="English video", duration=600, live="none", channel_title="Chan"):
    return VideoInfo(
        youtube_id=youtube_id,
        title=title,
        channel_id="UCchan",
        channel_title=channel_title,
        published_at=datetime(2026, 10, 1, tzinfo=UTC),
        duration=duration,
        thumbnail=f"https://i.ytimg.com/vi/{youtube_id}/maxresdefault.jpg",
        live_broadcast_content=live,
    )


def make_channel(**kwargs):
    defaults = dict(
        id=uuid.uuid4(),
        youtube_channel_id="UC" + "a" * 22,
        uploads_playlist_id="UU" + "a" * 22,
        title="Test channel",
        handle="@test",
        thumbnail=None,
        default_level=None,
        is_active=True,
        last_synced_at=None,
        created_at=datetime.now(UTC),
    )
    defaults.update(kwargs)
    return Channel(**defaults)


class FakeBotDb:
    def __init__(self, channels=()):
        self.channels = {c.id: c for c in channels}
        self.candidates: dict[uuid.UUID, Candidate] = {}
        self.state: dict[str, str] = {}

    async def list_channels(self, active_only=False):
        return [c for c in self.channels.values() if c.is_active or not active_only]

    async def mark_channel_synced(self, channel_id):
        self.channels[channel_id].last_synced_at = datetime.now(UTC)

    async def set_state(self, key, value):
        self.state[key] = value

    async def get_state(self, key):
        return self.state.get(key)

    async def known_youtube_ids(self, ids):
        known = {c.youtube_id for c in self.candidates.values()}
        return {i for i in ids if i in known}

    async def create_candidate(self, new: NewCandidate):
        if any(c.youtube_id == new.youtube_id for c in self.candidates.values()):
            return None
        candidate = Candidate(
            id=uuid.uuid4(),
            **dataclasses.asdict(new),
            selected_level=None,
            status="DRAFT",
            telegram_message_id=None,
            prod_video_id=None,
            created_at=datetime.now(UTC),
            reviewed_at=None,
        )
        self.candidates[candidate.id] = candidate
        return dataclasses.replace(candidate)

    async def get_candidate(self, candidate_id):
        c = self.candidates.get(candidate_id)
        return dataclasses.replace(c) if c else None

    async def get_candidate_by_youtube_id(self, youtube_id):
        for c in self.candidates.values():
            if c.youtube_id == youtube_id:
                return dataclasses.replace(c)
        return None

    async def get_candidate_by_message(self, message_id):
        for c in self.candidates.values():
            if c.telegram_message_id == message_id:
                return dataclasses.replace(c)
        return None

    async def set_message_id(self, candidate_id, message_id):
        self.candidates[candidate_id].telegram_message_id = message_id

    async def mark_rejected(self, candidate_id):
        c = self.candidates[candidate_id]
        if c.status != "DRAFT":
            return False
        c.status, c.reviewed_at = "REJECTED", datetime.now(UTC)
        return True

    async def set_selected_level(self, candidate_id, level):
        self.candidates[candidate_id].selected_level = level

    async def set_transcript(self, candidate_id, text, status):
        c = self.candidates[candidate_id]
        c.transcript, c.transcript_status = text, status
        c.transcript_checked_at = datetime.now(UTC)
        return dataclasses.replace(c)

    async def list_failed_transcripts(self, limit):
        failed = [
            c for c in self.candidates.values() if c.status == "DRAFT" and c.transcript_status == "FAILED"
        ]
        oldest = datetime.min.replace(tzinfo=UTC)
        failed.sort(
            key=lambda c: (
                c.transcript_checked_at is not None,
                c.transcript_checked_at or oldest,
                c.created_at,
            )
        )
        return [dataclasses.replace(c) for c in failed[:limit]]

    async def mark_approved(self, candidate_id, prod_video_id, level):
        c = self.candidates[candidate_id]
        c.status, c.prod_video_id, c.selected_level = "APPROVED", prod_video_id, level
        c.reviewed_at = datetime.now(UTC)


class FakeProdDb:
    def __init__(self, existing=()):
        self.videos: dict[str, ProdVideo | None] = {yid: None for yid in existing}
        self.ids: dict[str, str] = {yid: f"existing-{yid}" for yid in existing}
        self.inserts = 0

    async def existing_youtube_ids(self):
        return set(self.videos)

    async def find_video(self, youtube_id):
        return self.ids.get(youtube_id)

    async def insert_video(self, video: ProdVideo):
        if video.youtube_id in self.ids:
            return InsertResult(self.ids[video.youtube_id], created=False)
        self.inserts += 1
        self.videos[video.youtube_id] = video
        self.ids[video.youtube_id] = f"prod-{self.inserts}"
        return InsertResult(self.ids[video.youtube_id], created=True)


class FakeYouTube:
    def __init__(self, playlist=(), videos=()):
        self.playlist = list(playlist)
        self.videos = {v.youtube_id: v for v in videos}
        self.requested: list[list[str]] = []

    async def playlist_video_ids(self, playlist_id, limit=50):
        return self.playlist[:limit]

    async def get_videos(self, ids):
        self.requested.append(list(ids))
        return [self.videos[i] for i in ids if i in self.videos]


def transcript_fetcher(results: dict[str, TranscriptResult] | None = None):
    results = results or {}

    async def fetch(youtube_id):
        return results.get(youtube_id, TranscriptResult("OK", f"transcript of {youtube_id}"))

    return fetch
