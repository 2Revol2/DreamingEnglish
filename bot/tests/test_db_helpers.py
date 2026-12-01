import psycopg
import pytest

from dreaming_bot.bot_db import MIGRATIONS_DIR, discover_migrations
from dreaming_bot.db import with_retry
from dreaming_bot.prod_db import new_id, youtube_ids_from_urls


def test_discover_migrations_repo():
    migrations = discover_migrations(MIGRATIONS_DIR)
    assert migrations[0][0] == 1
    assert migrations[0][1].name == "001_init.sql"


def test_discover_migrations_order_and_validation(tmp_path):
    (tmp_path / "010_b.sql").write_text("")
    (tmp_path / "002_a.sql").write_text("")
    assert [v for v, _ in discover_migrations(tmp_path)] == [2, 10]

    (tmp_path / "bad.sql").write_text("")
    with pytest.raises(ValueError, match="Bad migration"):
        discover_migrations(tmp_path)


def test_discover_migrations_duplicates(tmp_path):
    (tmp_path / "001_a.sql").write_text("")
    (tmp_path / "1_b.sql").write_text("")
    with pytest.raises(ValueError, match="Duplicate"):
        discover_migrations(tmp_path)


def test_youtube_ids_from_prod_urls():
    # Real url shapes found in prod "Video".url
    urls = [
        "https://www.youtube.com/watch?v=FO-4eJwv1iE",
        "https://youtu.be/iEc63QNbHpw?si=KMA-rwQthWFFRG9K",
        "https://www.youtube.com/watch?v=MzR7Mc82xuQ&list=PLUCskyzT0rc7w8S71oh0u1DDcOR2YhsOT&index=5",
        "garbage",
    ]
    assert youtube_ids_from_urls(urls) == {"FO-4eJwv1iE", "iEc63QNbHpw", "MzR7Mc82xuQ"}


def test_new_id_shape():
    ids = {new_id() for _ in range(100)}
    assert len(ids) == 100
    assert all(i.isalnum() and i.islower() and len(i) >= 20 for i in ids)


async def test_with_retry_recovers():
    calls = []

    async def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise psycopg.OperationalError("SSL connection has been closed unexpectedly")
        return "ok"

    assert await with_retry(flaky, "test", delays=(0, 0, 0)) == "ok"
    assert len(calls) == 3


async def test_with_retry_gives_up():
    async def broken():
        raise psycopg.OperationalError("down")

    with pytest.raises(psycopg.OperationalError):
        await with_retry(broken, "test", delays=(0, 0))


async def test_with_retry_does_not_retry_other_errors():
    calls = []

    async def bad():
        calls.append(1)
        raise psycopg.errors.UniqueViolation("dup")

    with pytest.raises(psycopg.IntegrityError):
        await with_retry(bad, "test", delays=(0, 0))
    assert len(calls) == 1
