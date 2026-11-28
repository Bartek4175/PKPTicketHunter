"""Application settings loaded from environment variables (and an optional .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


class ConfigError(RuntimeError):
    """Raised when required configuration is missing or invalid."""


LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")


def parse_chat_ids(raw_value: str) -> frozenset[int]:
    try:
        chat_ids = frozenset(int(part) for part in raw_value.replace(" ", "").split(",") if part)
    except ValueError as error:
        raise ConfigError(f"TELEGRAM_CHAT_ID must be a comma separated list of numbers, got: {raw_value!r}") from error
    if not chat_ids:
        raise ConfigError("TELEGRAM_CHAT_ID must contain at least one chat id")
    return chat_ids


def _read_log_level() -> str:
    level = os.getenv("LOG_LEVEL", "INFO").upper()
    if level not in LOG_LEVELS:
        raise ConfigError(f"LOG_LEVEL must be one of {', '.join(LOG_LEVELS)}, got: {level!r}")
    return level


def _read_int(name: str, default: int, minimum: int) -> int:
    raw_value = os.getenv(name)
    if not raw_value:
        return default
    try:
        value = int(raw_value)
    except ValueError as error:
        raise ConfigError(f"{name} must be a number, got: {raw_value!r}") from error
    return max(value, minimum)


@dataclass(frozen=True)
class Settings:
    telegram_token: str
    allowed_chat_ids: frozenset[int]
    koleo_email: str
    koleo_password: str
    data_dir: Path
    check_interval_seconds: int
    hot_check_interval_seconds: int
    log_level: str

    @property
    def database_path(self) -> Path:
        return self.data_dir / "hunter.sqlite3"

    @classmethod
    def from_env(cls) -> Settings:
        load_dotenv()
        missing = [
            name
            for name in ("TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID", "KOLEO_EMAIL", "KOLEO_PASSWORD")
            if not os.getenv(name)
        ]
        if missing:
            raise ConfigError(f"Missing required settings: {', '.join(missing)} (see .env.example)")

        data_dir = Path(os.getenv("DATA_DIR", "data"))
        data_dir.mkdir(parents=True, exist_ok=True)

        return cls(
            telegram_token=os.environ["TELEGRAM_TOKEN"],
            allowed_chat_ids=parse_chat_ids(os.environ["TELEGRAM_CHAT_ID"]),
            koleo_email=os.environ["KOLEO_EMAIL"],
            koleo_password=os.environ["KOLEO_PASSWORD"],
            data_dir=data_dir,
            # Keep the polling polite: Koleo is a free public service.
            check_interval_seconds=_read_int("CHECK_INTERVAL_SECONDS", default=180, minimum=60),
            hot_check_interval_seconds=_read_int("HOT_CHECK_INTERVAL_SECONDS", default=60, minimum=30),
            log_level=_read_log_level(),
        )
