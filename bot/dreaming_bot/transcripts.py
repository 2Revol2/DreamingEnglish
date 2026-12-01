"""English subtitles via youtube-transcript-api (1.x instance API)."""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import Literal

from youtube_transcript_api import (
    NoTranscriptFound,
    RequestBlocked,
    TranscriptsDisabled,
    YouTubeTranscriptApi,
)
from youtube_transcript_api.proxies import GenericProxyConfig

log = logging.getLogger(__name__)

MAX_TRANSCRIPT_CHARS = 50_000

TranscriptStatus = Literal["OK", "FAILED", "NONE"]

_TAG = re.compile(r"\[(?:[^\]]{0,40})\]")  # [Music], [Applause], [Laughter]
_SPACE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class TranscriptResult:
    status: TranscriptStatus
    text: str | None = None
    error: str | None = None
    blocked: bool = False  # YouTube blocked our IP (RequestBlocked / IpBlocked)


def clean_transcript(parts: list[str], limit: int = MAX_TRANSCRIPT_CHARS) -> str:
    text = " ".join(parts)
    text = _TAG.sub(" ", text)
    text = _SPACE.sub(" ", text).strip()
    return truncate(text, limit)


def truncate(text: str, limit: int = MAX_TRANSCRIPT_CHARS) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    space = cut.rfind(" ")
    if space > limit * 0.9:
        cut = cut[:space]
    return cut.rstrip()


def _is_english(language_code: str) -> bool:
    return language_code.lower() == "en" or language_code.lower().startswith("en-")


def fetch_transcript_sync(video_id: str, proxy_url: str | None = None) -> TranscriptResult:
    proxy = GenericProxyConfig(http_url=proxy_url, https_url=proxy_url) if proxy_url else None
    api = YouTubeTranscriptApi(proxy_config=proxy)
    try:
        transcripts = list(api.list(video_id))
        english = [t for t in transcripts if _is_english(t.language_code)]
        # Manual subtitles first, then auto-generated; plain "en" before regional variants.
        english.sort(key=lambda t: (t.is_generated, t.language_code.lower() != "en"))
        if not english:
            return TranscriptResult("NONE")
        fetched = english[0].fetch()
        text = clean_transcript([snippet.text for snippet in fetched])
        if not text:
            return TranscriptResult("NONE")
        return TranscriptResult("OK", text)
    except (TranscriptsDisabled, NoTranscriptFound):
        return TranscriptResult("NONE")
    except RequestBlocked as exc:  # IpBlocked is a subclass
        log.warning("Transcript fetch blocked for %s: %s", video_id, type(exc).__name__)
        return TranscriptResult("FAILED", error=type(exc).__name__, blocked=True)
    except Exception as exc:  # network errors, unplayable videos, parsing errors...
        log.warning("Transcript fetch failed for %s: %s", video_id, type(exc).__name__)
        return TranscriptResult("FAILED", error=f"{type(exc).__name__}: {str(exc)[:200]}")


async def fetch_transcript(video_id: str, proxy_url: str | None = None) -> TranscriptResult:
    return await asyncio.to_thread(fetch_transcript_sync, video_id, proxy_url)
