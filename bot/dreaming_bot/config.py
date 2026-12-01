"""Settings loaded from environment variables (and an optional .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


class ConfigError(RuntimeError):
    pass


def load_dotenv(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines, # comments, optional quotes.

    Values already present in the environment win (systemd EnvironmentFile, shell exports).
    """
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :]
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        os.environ.setdefault(key, value)


@dataclass(frozen=True, slots=True)
class Settings:
    bot_token: str
    admin_chat_id: int
    youtube_api_key: str
    bot_database_url: str
    prod_database_url: str
    sync_interval_hours: float = 48
    max_duration_seconds: int = 7200
    transcript_proxy_url: str | None = None
    # Random pause between subtitle requests (seconds), to stay under YouTube's IP limits.
    transcript_pause_min_seconds: float = 10
    transcript_pause_max_seconds: float = 20

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        env = dict(os.environ) if env is None else env

        def required(name: str) -> str:
            value = env.get(name, "").strip()
            if not value:
                raise ConfigError(f"Environment variable {name} is required")
            return value

        def number(name: str, default: float, cast: type, allow_zero: bool = False) -> float:
            raw = env.get(name, "").strip()
            if not raw:
                return default
            try:
                value = cast(raw)
            except ValueError as exc:
                raise ConfigError(f"{name} must be a number, got {raw!r}") from exc
            if value < 0 or (value == 0 and not allow_zero):
                raise ConfigError(f"{name} must be positive, got {raw!r}")
            return value

        try:
            admin_chat_id = int(required("ADMIN_CHAT_ID"))
        except ValueError as exc:
            raise ConfigError("ADMIN_CHAT_ID must be an integer") from exc

        pause_min = number("TRANSCRIPT_PAUSE_MIN_SECONDS", 10, float, allow_zero=True)
        pause_max = number("TRANSCRIPT_PAUSE_MAX_SECONDS", max(20, pause_min), float, allow_zero=True)
        if pause_max < pause_min:
            raise ConfigError("TRANSCRIPT_PAUSE_MAX_SECONDS must be >= TRANSCRIPT_PAUSE_MIN_SECONDS")

        return cls(
            bot_token=required("BOT_TOKEN"),
            admin_chat_id=admin_chat_id,
            youtube_api_key=required("YOUTUBE_API_KEY"),
            bot_database_url=required("BOT_DATABASE_URL"),
            prod_database_url=required("PROD_DATABASE_URL"),
            sync_interval_hours=number("SYNC_INTERVAL_HOURS", 48, float),
            max_duration_seconds=int(number("MAX_DURATION_SECONDS", 7200, int)),
            transcript_proxy_url=env.get("TRANSCRIPT_PROXY_URL", "").strip() or None,
            transcript_pause_min_seconds=pause_min,
            transcript_pause_max_seconds=pause_max,
        )
