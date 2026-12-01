"""Parsing YouTube video ids and channel references out of user input / stored urls."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import parse_qs, urlparse

_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_CHANNEL_ID = re.compile(r"^UC[A-Za-z0-9_-]{22}$")
_HANDLE = re.compile(r"^@?[A-Za-z0-9._-]{3,30}$")

_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}
_SHORT_HOSTS = {"youtu.be", "www.youtu.be"}
_PATH_PREFIXES = ("embed", "shorts", "live", "v", "e")


def _parse_url(value: str):
    value = value.strip()
    if not re.match(r"^[a-z][a-z0-9+.-]*://", value, re.IGNORECASE):
        value = "https://" + value
    return urlparse(value)


def extract_video_id(value: str | None) -> str | None:
    """Extract an 11-char video id from a YouTube url (or a bare id)."""
    if not value:
        return None
    value = value.strip()
    if _VIDEO_ID.match(value):
        return value

    parsed = _parse_url(value)
    host = (parsed.hostname or "").lower()
    segments = [s for s in parsed.path.split("/") if s]

    candidate: str | None = None
    if host in _SHORT_HOSTS:
        candidate = segments[0] if segments else None
    elif host in _YOUTUBE_HOSTS:
        if not segments or segments[0] == "watch":
            candidate = (parse_qs(parsed.query).get("v") or [None])[0]
        elif len(segments) >= 2 and segments[0] in _PATH_PREFIXES:
            candidate = segments[1]

    if candidate and _VIDEO_ID.match(candidate):
        return candidate
    return None


def canonical_video_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


@dataclass(frozen=True, slots=True)
class ChannelRef:
    kind: Literal["id", "handle", "username"]
    value: str


def parse_channel_ref(value: str | None) -> ChannelRef | None:
    """Accepts a channel url, @handle, or UC... id."""
    if not value:
        return None
    value = value.strip()
    if _CHANNEL_ID.match(value):
        return ChannelRef("id", value)
    if value.startswith("@") and _HANDLE.match(value):
        return ChannelRef("handle", value)

    parsed = _parse_url(value)
    host = (parsed.hostname or "").lower()
    if host not in _YOUTUBE_HOSTS:
        return None
    segments = [s for s in parsed.path.split("/") if s]
    if not segments:
        return None

    first = segments[0]
    if first.startswith("@") and _HANDLE.match(first):
        return ChannelRef("handle", first)
    if len(segments) >= 2:
        second = segments[1]
        if first == "channel" and _CHANNEL_ID.match(second):
            return ChannelRef("id", second)
        if first == "user" and _HANDLE.match(second):
            return ChannelRef("username", second)
        # Legacy /c/<name> custom urls usually match the handle.
        if first == "c" and _HANDLE.match(second):
            return ChannelRef("handle", "@" + second.lstrip("@"))
    return None
