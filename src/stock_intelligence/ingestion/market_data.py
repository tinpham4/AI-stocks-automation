"""Pure validation and normalization for daily OHLCV market data."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

TIME_SERIES_KEY = "Time Series (Daily)"
METADATA_KEY = "Meta Data"
SUPPORTED_SYMBOLS = frozenset({"AMD", "NVDA"})


class MarketDataError(ValueError):
    """Base exception for invalid or unavailable market data."""


class ProviderRateLimitError(MarketDataError):
    """The provider rejected the request because a quota was exhausted."""


class ProviderEntitlementError(MarketDataError):
    """The API key is not entitled to the requested provider function."""


class ProviderResponseError(MarketDataError):
    """The provider returned an error or an unexpected response shape."""


@dataclass(frozen=True, slots=True)
class DailyPrice:
    """Validated daily price record ready for a database upsert."""

    symbol: str
    trading_date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    provider: str = "alpha_vantage"
    source_timezone: str | None = None


def _provider_error(payload: dict[str, Any]) -> MarketDataError | None:
    error_message = payload.get("Error Message")
    if error_message:
        return ProviderResponseError(str(error_message))

    note = payload.get("Note")
    if note:
        return ProviderRateLimitError(str(note))

    information = payload.get("Information")
    if information:
        message = str(information)
        lowered = message.lower()
        if "rate limit" in lowered or "call frequency" in lowered or "requests per day" in lowered:
            return ProviderRateLimitError(message)
        if "premium" in lowered or "subscription" in lowered or "entitle" in lowered:
            return ProviderEntitlementError(message)
        return ProviderResponseError(message)
    return None


def _decimal(value: Any, field: str, trading_date: date) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError) as exc:
        raise ProviderResponseError(
            f"Invalid {field} value on {trading_date.isoformat()}: {value!r}"
        ) from exc
    if not parsed.is_finite() or parsed < 0:
        raise ProviderResponseError(
            f"{field} must be a finite non-negative number on {trading_date.isoformat()}"
        )
    return parsed


def _volume(value: Any, trading_date: date) -> int:
    try:
        parsed = int(str(value))
    except (TypeError, ValueError) as exc:
        raise ProviderResponseError(
            f"Invalid volume value on {trading_date.isoformat()}: {value!r}"
        ) from exc
    if parsed < 0:
        raise ProviderResponseError(f"Volume cannot be negative on {trading_date.isoformat()}")
    return parsed


def parse_daily_time_series(payload: dict[str, Any], requested_symbol: str) -> list[DailyPrice]:
    """Validate an Alpha Vantage ``TIME_SERIES_DAILY`` response.

    Rows are returned oldest-first to make downstream loads and tests
    deterministic. Decimal is used rather than binary floating point.
    """

    symbol = requested_symbol.strip().upper()
    if symbol not in SUPPORTED_SYMBOLS:
        raise MarketDataError(
            f"Unsupported symbol {symbol!r}; expected one of {sorted(SUPPORTED_SYMBOLS)}"
        )

    provider_error = _provider_error(payload)
    if provider_error:
        raise provider_error

    metadata = payload.get(METADATA_KEY)
    time_series = payload.get(TIME_SERIES_KEY)
    if not isinstance(metadata, dict) or not isinstance(time_series, dict) or not time_series:
        raise ProviderResponseError(
            f"Response must contain non-empty {METADATA_KEY!r} and {TIME_SERIES_KEY!r} objects"
        )

    response_symbol = str(metadata.get("2. Symbol", "")).strip().upper()
    if response_symbol != symbol:
        raise ProviderResponseError(
            f"Requested {symbol}, but provider metadata identified {response_symbol or 'no symbol'}"
        )
    source_timezone = str(metadata.get("5. Time Zone", "")).strip() or None

    records: list[DailyPrice] = []
    for raw_date, raw_values in time_series.items():
        try:
            trading_date = date.fromisoformat(str(raw_date))
        except ValueError as exc:
            raise ProviderResponseError(f"Invalid trading date: {raw_date!r}") from exc
        if not isinstance(raw_values, dict):
            value_type = type(raw_values).__name__
            raise ProviderResponseError(
                f"Expected an object for {trading_date.isoformat()}, got {value_type}"
            )

        open_price = _decimal(raw_values.get("1. open"), "open", trading_date)
        high_price = _decimal(raw_values.get("2. high"), "high", trading_date)
        low_price = _decimal(raw_values.get("3. low"), "low", trading_date)
        close_price = _decimal(raw_values.get("4. close"), "close", trading_date)
        volume = _volume(raw_values.get("5. volume"), trading_date)

        if high_price < max(open_price, low_price, close_price):
            raise ProviderResponseError(
                f"High is below another OHLC value on {trading_date.isoformat()}"
            )
        if low_price > min(open_price, high_price, close_price):
            raise ProviderResponseError(
                f"Low is above another OHLC value on {trading_date.isoformat()}"
            )

        records.append(
            DailyPrice(
                symbol=symbol,
                trading_date=trading_date,
                open=open_price,
                high=high_price,
                low=low_price,
                close=close_price,
                volume=volume,
                source_timezone=source_timezone,
            )
        )

    records.sort(key=lambda record: record.trading_date)
    return records

