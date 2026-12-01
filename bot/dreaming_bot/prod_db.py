"""Site's production database. Role `bot` may only SELECT/INSERT "Video" and "VideoTranscript".

Never changes the schema. Ids are generated here (Prisma's @default(cuid()) is client-side).
"""

from __future__ import annotations

from dataclasses import dataclass

from cuid2 import Cuid
from psycopg_pool import AsyncConnectionPool

from .db import make_pool, with_retry
from .levels import is_valid_level
from .youtube_ids import canonical_video_url, extract_video_id

_cuid = Cuid()


def new_id() -> str:
    return _cuid.generate()


@dataclass(frozen=True, slots=True)
class ProdVideo:
    youtube_id: str
    title: str
    duration: int
    thumbnail: str
    level: str
    transcript: str


@dataclass(frozen=True, slots=True)
class InsertResult:
    video_id: str
    created: bool  # False if the video already existed in prod


def youtube_ids_from_urls(urls: list[str]) -> set[str]:
    return {vid for url in urls if (vid := extract_video_id(url))}


class ProdDb:
    def __init__(self, conninfo: str, pool: AsyncConnectionPool | None = None) -> None:
        self.pool = pool or make_pool(conninfo, name="prod", max_size=2)

    async def open(self) -> None:
        await self.pool.open()

    async def close(self) -> None:
        await self.pool.close()

    async def existing_youtube_ids(self) -> set[str]:
        async def run() -> set[str]:
            async with self.pool.connection() as conn:
                cur = await conn.execute('SELECT url FROM "Video"')
                return youtube_ids_from_urls([row[0] for row in await cur.fetchall()])

        return await with_retry(run, "prod: list videos")

    @staticmethod
    async def _find_video_id(conn, youtube_id: str) -> str | None:
        # The id may appear in different url shapes (watch?v=, youtu.be/...?si=), so
        # pre-filter with LIKE and confirm by parsing. "_" and "-" are valid id chars;
        # "_" is a LIKE wildcard, which only widens the pre-filter.
        cur = await conn.execute('SELECT id, url FROM "Video" WHERE url LIKE %s', (f"%{youtube_id}%",))
        for video_id, url in await cur.fetchall():
            if extract_video_id(url) == youtube_id:
                return video_id
        return None

    async def find_video(self, youtube_id: str) -> str | None:
        async def run() -> str | None:
            async with self.pool.connection() as conn:
                return await self._find_video_id(conn, youtube_id)

        return await with_retry(run, "prod: find video")

    async def insert_video(self, video: ProdVideo) -> InsertResult:
        """Idempotent: if the youtube id is already in prod, returns the existing id.

        "Video" and "VideoTranscript" are inserted in one transaction.
        """
        if not is_valid_level(video.level):
            raise ValueError(f"Invalid level: {video.level!r}")
        if not video.transcript.strip():
            raise ValueError("Transcript is empty")

        async def run() -> InsertResult:
            async with self.pool.connection() as conn, conn.transaction():
                existing = await self._find_video_id(conn, video.youtube_id)
                if existing:
                    return InsertResult(existing, created=False)
                video_id = new_id()
                await conn.execute(
                    'INSERT INTO "Video" (id, title, duration, url, thumbnail, level)'
                    ' VALUES (%s, %s, %s, %s, %s, %s::"VideoLevel")',
                    (
                        video_id,
                        video.title,
                        video.duration,
                        canonical_video_url(video.youtube_id),
                        video.thumbnail,
                        video.level,
                    ),
                )
                await conn.execute(
                    'INSERT INTO "VideoTranscript" (id, "videoId", content) VALUES (%s, %s, %s)',
                    (new_id(), video_id, video.transcript),
                )
                return InsertResult(video_id, created=True)

        return await with_retry(run, "prod: insert video")
