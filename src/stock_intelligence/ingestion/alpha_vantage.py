"""HTTP adapter for Alpha Vantage.

Alpha Vantage often reports quota and entitlement errors inside HTTP 200 JSON,
so callers must always run responses through the market-data validator.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic, sleep
from typing import Any

import httpx
from sqlalchemy import Engine, text

from stock_intelligence.ingestion.market_data import ProviderRateLimitError

MIN_REQUEST_INTERVAL_SECONDS = 3.0


def reserve_call(engine: Engine, operation: str) -> None:
    """Serialize requests across local processes and count attempts, even failed ones."""
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(441021)"))
        row = conn.execute(
            text("""
            SELECT count(*), extract(epoch FROM clock_timestamp()-max(requested_at))
            FROM provider_calls WHERE requested_at > clock_timestamp()-interval '24 hours'
        """)
        ).one()
        count, elapsed = row[0], row[1]
        if count >= 25:
            raise ProviderRateLimitError("Local rolling 24-hour request budget exhausted")
        if elapsed is not None:
            sleep(max(0, MIN_REQUEST_INTERVAL_SECONDS - float(elapsed)))
        conn.execute(
            text("""
            INSERT INTO provider_calls(operation,requested_at) VALUES (:op, clock_timestamp())
        """),
            {"op": operation},
        )


class AlphaVantageRequestError(RuntimeError):
    """Sanitized transport/status error that never includes the API key URL."""

    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class FetchedPayload:
    """Provider response plus audit metadata, with the API key excluded."""

    payload: dict[str, Any]
    retrieved_at: datetime
    request_url: str
    http_status: int
    content_type: str | None


class AlphaVantageClient:
    """Small synchronous client suitable for an n8n-invoked Python job."""

    base_url = "https://www.alphavantage.co/query"

    def __init__(self, api_key: str, *, timeout_seconds: float = 30.0) -> None:
        if not api_key.strip():
            raise ValueError("Alpha Vantage API key cannot be empty")
        self._api_key = api_key
        self._next_request_at = 0.0
        self._client = httpx.Client(
            timeout=httpx.Timeout(timeout_seconds),
            headers={"User-Agent": "stock-intelligence-platform/0.1"},
        )

    def __enter__(self) -> AlphaVantageClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def fetch_daily(self, symbol: str, *, output_size: str = "compact") -> FetchedPayload:
        """Fetch raw daily OHLCV data; transformation happens separately."""

        normalized_symbol = symbol.strip().upper()
        normalized_output_size = output_size.strip().lower()
        if normalized_output_size not in {"compact", "full"}:
            raise ValueError("output_size must be either 'compact' or 'full'")

        remaining_wait = self._next_request_at - monotonic()
        if remaining_wait > 0:
            sleep(remaining_wait)

        try:
            response = self._client.get(
                self.base_url,
                params={
                    "function": "TIME_SERIES_DAILY",
                    "symbol": normalized_symbol,
                    "outputsize": normalized_output_size,
                    "apikey": self._api_key,
                },
            )
            response.raise_for_status()
        except (httpx.TimeoutException, httpx.NetworkError) as error:
            raise AlphaVantageRequestError(
                f"Alpha Vantage request failed before a response: {type(error).__name__}",
                retryable=True,
            ) from None
        except httpx.HTTPStatusError as error:
            status_code = error.response.status_code
            raise AlphaVantageRequestError(
                f"Alpha Vantage returned HTTP {status_code}",
                retryable=status_code == 429 or status_code >= 500,
            ) from None
        finally:
            self._next_request_at = monotonic() + MIN_REQUEST_INTERVAL_SECONDS
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("Alpha Vantage returned JSON that was not an object")
        for key in ("Note", "Information", "Error Message"):
            if isinstance(payload.get(key), str):
                payload[key] = payload[key].replace(self._api_key, "REDACTED")
        safe_request_url = (
            f"{self.base_url}?function=TIME_SERIES_DAILY"
            f"&symbol={normalized_symbol}&outputsize={normalized_output_size}&apikey=REDACTED"
        )
        return FetchedPayload(
            payload=payload,
            retrieved_at=datetime.now(UTC),
            request_url=safe_request_url,
            http_status=response.status_code,
            content_type=response.headers.get("content-type"),
        )
