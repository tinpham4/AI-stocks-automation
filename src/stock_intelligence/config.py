"""Environment-backed application settings.

Settings deliberately use the standard library so parsing and validation tests
can run before the project's third-party dependencies are installed.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


class ConfigurationError(ValueError):
    """Raised when required configuration is absent or invalid."""


def load_dotenv_if_available(path: str | Path = ".env") -> None:
    """Load a local .env when python-dotenv is installed.

    Docker Compose reads .env itself. This helper makes the Python CLI behave
    the same way without making imports fail before dependencies are installed.
    """

    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(dotenv_path=path, override=False)


def _positive_float(name: str, default: str) -> float:
    raw_value = os.getenv(name, default)
    try:
        value = float(raw_value)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be a number, got {raw_value!r}") from exc
    if value <= 0:
        raise ConfigurationError(f"{name} must be greater than zero")
    return value


@dataclass(frozen=True, slots=True)
class Settings:
    """Runtime configuration required by the first ingestion milestone."""

    database_url: str
    alpha_vantage_api_key: str | None
    alpha_vantage_output_size: str
    http_timeout_seconds: float
    log_level: str
    raw_data_dir: Path

    @classmethod
    def from_env(cls, *, require_alpha_vantage_key: bool = False) -> Settings:
        load_dotenv_if_available()
        database_url = os.getenv(
            "DATABASE_URL",
            "postgresql+psycopg://stock_ingest:change-me@localhost:5432/stock_market",
        )
        raw_api_key = os.getenv("ALPHA_VANTAGE_API_KEY", "")
        api_key = raw_api_key.strip() or None
        if require_alpha_vantage_key and not api_key:
            raise ConfigurationError(
                "ALPHA_VANTAGE_API_KEY is required. Add it to .env; do not commit the key."
            )

        output_size = os.getenv("ALPHA_VANTAGE_OUTPUT_SIZE", "compact").lower()
        if output_size not in {"compact", "full"}:
            raise ConfigurationError(
                "ALPHA_VANTAGE_OUTPUT_SIZE must be either 'compact' or 'full'"
            )

        return cls(
            database_url=database_url,
            alpha_vantage_api_key=api_key,
            alpha_vantage_output_size=output_size,
            http_timeout_seconds=_positive_float("HTTP_TIMEOUT_SECONDS", "30"),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
            raw_data_dir=Path(os.getenv("RAW_DATA_DIR", "data/raw")),
        )

