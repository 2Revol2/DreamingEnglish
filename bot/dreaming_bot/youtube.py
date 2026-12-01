"""YouTube Data API v3 client (httpx, async)."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx

from .durations import parse_iso_duration
from .youtube_ids import ChannelRef

API_BASE = "https://www.googleapis.com/youtube/v3"
BATCH_SIZE = 50


class YouTubeError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ChannelInfo:
    youtube_channel_id: str
    title: str
    handle: str | None
    thumbnail: str | None
    uploads_playlist_id: str


@dataclass(frozen=True, slots=True)
class VideoInfo:
    youtube_id: str
    title: str
    channel_id: str
    channel_title: str
    published_at: datetime | None
    duration: int
    thumbnail: str
    live_broadcast_content: str  # "none" | "live" | "upcoming"


def best_thumbnail(thumbnails: dict[str, Any] | None) -> str | None:
    """maxres -> high -> default (spec), with medium/standard as last resort."""
    thumbnails = thumbnails or {}
    for key in ("maxres", "high", "default", "standard", "medium"):
        url = (thumbnails.get(key) or {}).get("url")
        if url:
            return url
    return None


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_video_item(item: dict[str, Any]) -> VideoInfo | None:
    """Turn a videos.list item into VideoInfo; None if essential data is missing."""
    snippet = item.get("snippet") or {}
    details = item.get("contentDetails") or {}
    video_id = item.get("id")
    raw_duration = details.get("duration")
    if not video_id or not snippet.get("title") or not raw_duration:
        return None
    try:
        duration = parse_iso_duration(raw_duration)
    except ValueError:
        return None
    return VideoInfo(
        youtube_id=video_id,
        title=snippet["title"],
        channel_id=snippet.get("channelId", ""),
        channel_title=snippet.get("channelTitle", ""),
        published_at=_parse_datetime(snippet.get("publishedAt")),
        duration=duration,
        thumbnail=best_thumbnail(snippet.get("thumbnails"))
        or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        live_broadcast_content=snippet.get("liveBroadcastContent") or "none",
    )


class YouTubeClient:
    def __init__(self, api_key: str, client: httpx.AsyncClient | None = None) -> None:
        self._api_key = api_key
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(20.0))

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _get(self, resource: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            response = await self._client.get(
                f"{API_BASE}/{resource}", params={**params, "key": self._api_key}
            )
        except httpx.HTTPError as exc:
            raise YouTubeError(f"YouTube API {resource}: network error: {exc}") from exc
        if response.status_code != 200:
            message = response.text[:300]
            with contextlib.suppress(ValueError, KeyError, TypeError):
                message = response.json()["error"]["message"]
            raise YouTubeError(f"YouTube API {resource}: HTTP {response.status_code}: {message}")
        return response.json()

    async def resolve_channel(self, ref: ChannelRef) -> ChannelInfo | None:
        params: dict[str, Any] = {"part": "snippet,contentDetails", "maxResults": 1}
        if ref.kind == "id":
            params["id"] = ref.value
        elif ref.kind == "handle":
            params["forHandle"] = ref.value
        else:
            params["forUsername"] = ref.value
        data = await self._get("channels", params)
        items = data.get("items") or []
        if not items:
            return None
        item = items[0]
        snippet = item.get("snippet") or {}
        uploads = ((item.get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads")
        if not uploads:
            raise YouTubeError(f"Channel {item.get('id')} has no uploads playlist")
        return ChannelInfo(
            youtube_channel_id=item["id"],
            title=snippet.get("title") or item["id"],
            handle=snippet.get("customUrl"),
            thumbnail=best_thumbnail(snippet.get("thumbnails")),
            uploads_playlist_id=uploads,
        )

    async def playlist_video_ids(self, playlist_id: str, limit: int = 50) -> list[str]:
        """Most recent video ids of a playlist (uploads playlists are newest-first)."""
        data = await self._get(
            "playlistItems",
            {"part": "contentDetails", "playlistId": playlist_id, "maxResults": min(limit, 50)},
        )
        ids: list[str] = []
        for item in data.get("items") or []:
            video_id = (item.get("contentDetails") or {}).get("videoId")
            if video_id and video_id not in ids:
                ids.append(video_id)
        return ids[:limit]

    async def get_videos(self, video_ids: list[str]) -> list[VideoInfo]:
        """videos.list in batches of 50; preserves input order, drops unknown/private videos."""
        found: dict[str, VideoInfo] = {}
        for start in range(0, len(video_ids), BATCH_SIZE):
            batch = video_ids[start : start + BATCH_SIZE]
            data = await self._get(
                "videos",
                {"part": "snippet,contentDetails", "id": ",".join(batch), "maxResults": BATCH_SIZE},
            )
            for item in data.get("items") or []:
                info = parse_video_item(item)
                if info:
                    found[info.youtube_id] = info
        return [found[v] for v in video_ids if v in found]
