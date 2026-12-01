"""Shared Postgres helpers: Neon-friendly pool and retry on dropped connections."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

import psycopg
from psycopg_pool import AsyncConnectionPool, PoolTimeout

log = logging.getLogger(__name__)

RETRY_DELAYS = (1.0, 3.0, 6.0)


def make_pool(conninfo: str, name: str, max_size: int = 3) -> AsyncConnectionPool:
    """Pool that keeps no idle connections, so Neon can suspend the compute.

    prepare_threshold=None: Neon's pooled endpoint is PgBouncer in transaction mode,
    which does not support server-side prepared statements.
    """
    return AsyncConnectionPool(
        conninfo,
        name=name,
        min_size=0,
        max_size=max_size,
        max_idle=120,
        timeout=30,
        open=False,
        check=AsyncConnectionPool.check_connection,
        kwargs={"autocommit": True, "prepare_threshold": None},
    )


async def with_retry[T](
    func: Callable[[], Awaitable[T]],
    what: str,
    delays: tuple[float, ...] = RETRY_DELAYS,
) -> T:
    """Run func, retrying on connection-level failures (Neon waking up, dropped sockets).

    func must be safe to re-run: each attempt is its own transaction.
    """
    for attempt, delay in enumerate((*delays, None), start=1):
        try:
            return await func()
        except (psycopg.OperationalError, PoolTimeout) as exc:
            if delay is None:
                raise
            log.warning("%s failed (attempt %d): %s; retrying in %.0fs", what, attempt, exc, delay)
            await asyncio.sleep(delay)
    raise AssertionError("unreachable")
