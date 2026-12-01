"""Bot's own database (dreaming_bot): channels, candidates, state, migrations."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from psycopg.rows import class_row, dict_row
from psycopg_pool import AsyncConnectionPool

from .db import make_pool, with_retry
from .youtube import ChannelInfo

log = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"
_MIGRATION_NAME = re.compile(r"^(\d+)_.+\.sql$")


@dataclass(slots=True)
class Channel:
    id: UUID
    youtube_channel_id: str
    uploads_playlist_id: str
    title: str
    handle: str | None
    thumbnail: str | None
    default_level: str | None
    is_active: bool
    last_synced_at: datetime | None
    created_at: datetime


@dataclass(slots=True)
class Candidate:
    id: UUID
    youtube_id: str
    channel_id: UUID | None
    channel_title: str
    title: str
    thumbnail: str
    duration: int
    published_at: datetime | None
    suggested_level: str | None
    selected_level: str | None
    transcript: str | None
    transcript_status: str
    status: str
    telegram_message_id: int | None
    prod_video_id: str | None
    created_at: datetime
    reviewed_at: datetime | None
    transcript_checked_at: datetime | None = None

    @property
    def level(self) -> str | None:
        """Effective level: admin's choice, else the suggestion."""
        return self.selected_level or self.suggested_level

    @property
    def has_transcript(self) -> bool:
        return self.transcript_status == "OK" and bool(self.transcript and self.transcript.strip())


@dataclass(slots=True)
class NewCandidate:
    youtube_id: str
    channel_id: UUID | None
    channel_title: str
    title: str
    thumbnail: str
    duration: int
    published_at: datetime | None
    suggested_level: str | None
    transcript: str | None
    transcript_status: str


def discover_migrations(directory: Path = MIGRATIONS_DIR) -> list[tuple[int, Path]]:
    found: list[tuple[int, Path]] = []
    for path in directory.glob("*.sql"):
        match = _MIGRATION_NAME.match(path.name)
        if not match:
            raise ValueError(f"Bad migration file name: {path.name} (expected NNN_name.sql)")
        found.append((int(match.group(1)), path))
    found.sort()
    versions = [v for v, _ in found]
    if len(versions) != len(set(versions)):
        raise ValueError(f"Duplicate migration versions in {directory}")
    return found


_CANDIDATE_COLUMNS = ", ".join(Candidate.__dataclass_fields__)
_CHANNEL_COLUMNS = ", ".join(Channel.__dataclass_fields__)


class BotDb:
    def __init__(self, conninfo: str, pool: AsyncConnectionPool | None = None) -> None:
        self.pool = pool or make_pool(conninfo, name="bot")

    async def open(self) -> None:
        await self.pool.open()

    async def close(self) -> None:
        await self.pool.close()

    # --- helpers -------------------------------------------------------------

    async def _fetch_all(self, sql: str, params: Any = None, row_type: type | None = None) -> list:
        async def run():
            async with self.pool.connection() as conn:
                factory = class_row(row_type) if row_type else dict_row
                async with conn.cursor(row_factory=factory) as cur:
                    await cur.execute(sql, params)
                    return await cur.fetchall()

        return await with_retry(run, "bot db query")

    async def _fetch_one(self, sql: str, params: Any = None, row_type: type | None = None):
        rows = await self._fetch_all(sql, params, row_type)
        return rows[0] if rows else None

    async def _execute(self, sql: str, params: Any = None) -> int:
        async def run():
            async with self.pool.connection() as conn:
                cur = await conn.execute(sql, params)
                return cur.rowcount

        return await with_retry(run, "bot db execute")

    # --- migrations ----------------------------------------------------------

    async def migrate(self, directory: Path = MIGRATIONS_DIR) -> list[int]:
        """Apply pending migrations, each in its own transaction. Returns applied versions."""
        migrations = discover_migrations(directory)

        async def run() -> list[int]:
            applied_now: list[int] = []
            async with self.pool.connection() as conn:
                await conn.execute(
                    "CREATE TABLE IF NOT EXISTS schema_version ("
                    " version integer PRIMARY KEY,"
                    " name text NOT NULL,"
                    " applied_at timestamptz NOT NULL DEFAULT now())"
                )
                cur = await conn.execute("SELECT version FROM schema_version")
                applied = {row[0] for row in await cur.fetchall()}
                for version, path in migrations:
                    if version in applied:
                        continue
                    log.info("Applying migration %s", path.name)
                    async with conn.transaction():
                        await conn.execute(path.read_text(encoding="utf-8"))
                        await conn.execute(
                            "INSERT INTO schema_version (version, name) VALUES (%s, %s)",
                            (version, path.name),
                        )
                    applied_now.append(version)
            return applied_now

        return await with_retry(run, "migrations")

    # --- state ---------------------------------------------------------------

    async def get_state(self, key: str) -> str | None:
        row = await self._fetch_one("SELECT value FROM bot_state WHERE key = %s", (key,))
        return row["value"] if row else None

    async def set_state(self, key: str, value: str) -> None:
        await self._execute(
            "INSERT INTO bot_state (key, value) VALUES (%s, %s)"
            " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
            (key, value),
        )

    # --- channels ------------------------------------------------------------

    async def upsert_channel(self, info: ChannelInfo) -> tuple[Channel, bool]:
        """Insert or refresh a channel. Returns (channel, created)."""
        row = await self._fetch_one(
            f"""
            INSERT INTO channels (youtube_channel_id, uploads_playlist_id, title, handle, thumbnail)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (youtube_channel_id) DO UPDATE SET
                uploads_playlist_id = EXCLUDED.uploads_playlist_id,
                title = EXCLUDED.title,
                handle = EXCLUDED.handle,
                thumbnail = EXCLUDED.thumbnail
            RETURNING {_CHANNEL_COLUMNS}, (xmax = 0) AS created
            """,
            (
                info.youtube_channel_id,
                info.uploads_playlist_id,
                info.title,
                info.handle,
                info.thumbnail,
            ),
        )
        created = row.pop("created")
        return Channel(**row), created

    async def list_channels(self, active_only: bool = False) -> list[Channel]:
        where = "WHERE is_active" if active_only else ""
        return await self._fetch_all(
            f"SELECT {_CHANNEL_COLUMNS} FROM channels {where} ORDER BY created_at",
            row_type=Channel,
        )

    async def get_channel(self, channel_id: UUID | str) -> Channel | None:
        return await self._fetch_one(
            f"SELECT {_CHANNEL_COLUMNS} FROM channels WHERE id = %s", (channel_id,), Channel
        )

    async def set_channel_active(self, channel_id: UUID | str, active: bool) -> None:
        await self._execute("UPDATE channels SET is_active = %s WHERE id = %s", (active, channel_id))

    async def set_channel_default_level(self, channel_id: UUID | str, level: str | None) -> None:
        await self._execute("UPDATE channels SET default_level = %s WHERE id = %s", (level, channel_id))

    async def delete_channel(self, channel_id: UUID | str) -> bool:
        return await self._execute("DELETE FROM channels WHERE id = %s", (channel_id,)) > 0

    async def mark_channel_synced(self, channel_id: UUID | str) -> None:
        await self._execute("UPDATE channels SET last_synced_at = now() WHERE id = %s", (channel_id,))

    # --- candidates ----------------------------------------------------------

    async def known_youtube_ids(self, youtube_ids: list[str]) -> set[str]:
        if not youtube_ids:
            return set()
        rows = await self._fetch_all(
            "SELECT youtube_id FROM candidates WHERE youtube_id = ANY(%s)", (youtube_ids,)
        )
        return {row["youtube_id"] for row in rows}

    async def create_candidate(self, new: NewCandidate) -> Candidate | None:
        """Insert a draft; None if this youtube_id is already known (no duplicates)."""
        return await self._fetch_one(
            f"""
            INSERT INTO candidates (
                youtube_id, channel_id, channel_title, title, thumbnail, duration,
                published_at, suggested_level, transcript, transcript_status
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (youtube_id) DO NOTHING
            RETURNING {_CANDIDATE_COLUMNS}
            """,
            (
                new.youtube_id,
                new.channel_id,
                new.channel_title,
                new.title,
                new.thumbnail,
                new.duration,
                new.published_at,
                new.suggested_level,
                new.transcript,
                new.transcript_status,
            ),
            Candidate,
        )

    async def get_candidate(self, candidate_id: UUID | str) -> Candidate | None:
        return await self._fetch_one(
            f"SELECT {_CANDIDATE_COLUMNS} FROM candidates WHERE id = %s", (candidate_id,), Candidate
        )

    async def get_candidate_by_youtube_id(self, youtube_id: str) -> Candidate | None:
        return await self._fetch_one(
            f"SELECT {_CANDIDATE_COLUMNS} FROM candidates WHERE youtube_id = %s",
            (youtube_id,),
            Candidate,
        )

    async def get_candidate_by_message(self, message_id: int) -> Candidate | None:
        return await self._fetch_one(
            f"SELECT {_CANDIDATE_COLUMNS} FROM candidates WHERE telegram_message_id = %s"
            " ORDER BY created_at DESC LIMIT 1",
            (message_id,),
            Candidate,
        )

    async def list_drafts(self) -> list[Candidate]:
        return await self._fetch_all(
            f"SELECT {_CANDIDATE_COLUMNS} FROM candidates WHERE status = 'DRAFT' ORDER BY created_at",
            row_type=Candidate,
        )

    async def set_message_id(self, candidate_id: UUID | str, message_id: int) -> None:
        await self._execute(
            "UPDATE candidates SET telegram_message_id = %s WHERE id = %s", (message_id, candidate_id)
        )

    async def set_selected_level(self, candidate_id: UUID | str, level: str) -> None:
        await self._execute(
            "UPDATE candidates SET selected_level = %s WHERE id = %s AND status = 'DRAFT'",
            (level, candidate_id),
        )

    async def set_transcript(
        self, candidate_id: UUID | str, text: str | None, status: str
    ) -> Candidate | None:
        return await self._fetch_one(
            f"""
            UPDATE candidates SET transcript = %s, transcript_status = %s, transcript_checked_at = now()
            WHERE id = %s AND status = 'DRAFT'
            RETURNING {_CANDIDATE_COLUMNS}
            """,
            (text, status, candidate_id),
            Candidate,
        )

    async def list_failed_transcripts(self, limit: int) -> list[Candidate]:
        """Drafts whose transcript fetch failed, least recently tried first."""
        return await self._fetch_all(
            f"SELECT {_CANDIDATE_COLUMNS} FROM candidates"
            " WHERE status = 'DRAFT' AND transcript_status = 'FAILED'"
            " ORDER BY transcript_checked_at NULLS FIRST, created_at LIMIT %s",
            (limit,),
            Candidate,
        )

    async def mark_approved(self, candidate_id: UUID | str, prod_video_id: str, level: str) -> None:
        await self._execute(
            "UPDATE candidates SET status = 'APPROVED', prod_video_id = %s, selected_level = %s,"
            " reviewed_at = now() WHERE id = %s",
            (prod_video_id, level, candidate_id),
        )

    async def mark_rejected(self, candidate_id: UUID | str) -> bool:
        return (
            await self._execute(
                "UPDATE candidates SET status = 'REJECTED', reviewed_at = now()"
                " WHERE id = %s AND status = 'DRAFT'",
                (candidate_id,),
            )
            > 0
        )
