import pytest

from dreaming_bot.config import ConfigError, Settings, load_dotenv

BASE = {
    "BOT_TOKEN": "123:abc",
    "ADMIN_CHAT_ID": "42",
    "YOUTUBE_API_KEY": "key",
    "BOT_DATABASE_URL": "postgresql://bot",
    "PROD_DATABASE_URL": "postgresql://prod",
}


def test_defaults():
    s = Settings.from_env(dict(BASE))
    assert s.admin_chat_id == 42
    assert s.sync_interval_hours == 48
    assert s.max_duration_seconds == 7200
    assert s.transcript_proxy_url is None
    assert (s.transcript_pause_min_seconds, s.transcript_pause_max_seconds) == (10, 20)


def test_transcript_pause():
    s = Settings.from_env(
        {**BASE, "TRANSCRIPT_PAUSE_MIN_SECONDS": "30", "TRANSCRIPT_PAUSE_MAX_SECONDS": "45"}
    )
    assert (s.transcript_pause_min_seconds, s.transcript_pause_max_seconds) == (30, 45)
    s = Settings.from_env({**BASE, "TRANSCRIPT_PAUSE_MIN_SECONDS": "30"})  # max follows min
    assert (s.transcript_pause_min_seconds, s.transcript_pause_max_seconds) == (30, 30)
    s = Settings.from_env({**BASE, "TRANSCRIPT_PAUSE_MIN_SECONDS": "0", "TRANSCRIPT_PAUSE_MAX_SECONDS": "0"})
    assert s.transcript_pause_max_seconds == 0
    with pytest.raises(ConfigError, match="MAX"):
        Settings.from_env({**BASE, "TRANSCRIPT_PAUSE_MIN_SECONDS": "20", "TRANSCRIPT_PAUSE_MAX_SECONDS": "5"})


def test_overrides():
    s = Settings.from_env(
        {
            **BASE,
            "SYNC_INTERVAL_HOURS": "12",
            "MAX_DURATION_SECONDS": "3600",
            "TRANSCRIPT_PROXY_URL": "http://p:1",
        }
    )
    assert s.sync_interval_hours == 12
    assert s.max_duration_seconds == 3600
    assert s.transcript_proxy_url == "http://p:1"


@pytest.mark.parametrize("missing", list(BASE))
def test_missing_required(missing):
    env = {k: v for k, v in BASE.items() if k != missing}
    with pytest.raises(ConfigError, match=missing):
        Settings.from_env(env)


@pytest.mark.parametrize(
    ("key", "value"),
    [("ADMIN_CHAT_ID", "abc"), ("SYNC_INTERVAL_HOURS", "x"), ("MAX_DURATION_SECONDS", "-1")],
)
def test_invalid_numbers(key, value):
    with pytest.raises(ConfigError):
        Settings.from_env({**BASE, key: value})


def test_load_dotenv(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("# comment\nDB_TEST_A=1\nexport DB_TEST_B='two'\nDB_TEST_C=\"x=y\"\nDB_TEST_D=keep\n")
    monkeypatch.delenv("DB_TEST_A", raising=False)
    monkeypatch.delenv("DB_TEST_B", raising=False)
    monkeypatch.delenv("DB_TEST_C", raising=False)
    monkeypatch.setenv("DB_TEST_D", "existing")
    load_dotenv(env_file)
    import os

    assert os.environ["DB_TEST_A"] == "1"
    assert os.environ["DB_TEST_B"] == "two"
    assert os.environ["DB_TEST_C"] == "x=y"
    assert os.environ["DB_TEST_D"] == "existing"
