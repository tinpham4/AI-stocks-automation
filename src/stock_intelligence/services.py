"""Application services invoked by the CLI today and n8n later."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from stock_intelligence.config import Settings
from stock_intelligence.db import session_scope
from stock_intelligence.ingestion.alpha_vantage import (
    AlphaVantageClient,
    AlphaVantageRequestError,
    reserve_call,
)
from stock_intelligence.ingestion.market_data import (
    SUPPORTED_SYMBOLS,
    ProviderEntitlementError,
    ProviderRateLimitError,
    parse_daily_time_series,
)
from stock_intelligence.ingestion.raw_storage import store_json_payload
from stock_intelligence.repositories.market_data import (
    finish_ingestion_run,
    record_ingestion_error,
    record_raw_payload,
    start_ingestion_run,
    upsert_daily_prices,
)

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class IngestionSummary:
    status: str
    symbols_requested: int
    symbols_succeeded: int
    records_seen: int
    records_upserted: int
    records_rejected: int


def _record_error_safely(
    engine: Engine,
    *,
    ingestion_run_id: int,
    stage: str,
    error: Exception,
    symbol: str | None,
    raw_payload_id: int | None,
) -> None:
    """Persist an error without masking the original failure if the DB is unavailable."""

    retryable = isinstance(error, AlphaVantageRequestError) and error.retryable
    try:
        with session_scope(engine) as session:
            record_ingestion_error(
                session,
                ingestion_run_id=ingestion_run_id,
                stage=stage,
                error=error,
                retryable=retryable,
                symbol=symbol,
                raw_payload_id=raw_payload_id,
            )
    except Exception:
        LOGGER.exception("Could not persist the ingestion error for run %d", ingestion_run_id)


def ingest_daily_prices(
    engine: Engine,
    settings: Settings,
    *,
    symbols: list[str],
    output_size: str,
) -> IngestionSummary:
    """Fetch, archive, validate, and idempotently upsert sequential symbol data."""

    if not settings.alpha_vantage_api_key:
        raise ValueError("ALPHA_VANTAGE_API_KEY is required for live ingestion")

    normalized_symbols = list(dict.fromkeys(symbol.strip().upper() for symbol in symbols))
    if not normalized_symbols:
        raise ValueError("At least one symbol is required")
    unsupported_symbols = sorted(set(normalized_symbols) - SUPPORTED_SYMBOLS)
    if unsupported_symbols:
        raise ValueError(f"Unsupported symbols: {', '.join(unsupported_symbols)}")
    if output_size not in {"compact", "full"}:
        raise ValueError("output_size must be either 'compact' or 'full'")

    records_seen = 0
    records_upserted = 0
    records_rejected = 0
    symbols_succeeded = 0
    error_messages: list[str] = []

    with session_scope(engine) as session:
        run = start_ingestion_run(session, provider="alpha_vantage")
        run_id = run.id

    fatal_error = False
    try:
        with AlphaVantageClient(
            settings.alpha_vantage_api_key,
            timeout_seconds=settings.http_timeout_seconds,
        ) as client:
            for symbol in normalized_symbols:
                raw_payload_id: int | None = None
                try:
                    reserve_call(engine, "prices")
                    fetched = client.fetch_daily(symbol, output_size=output_size)
                    stored = store_json_payload(
                        fetched.payload,
                        root=settings.raw_data_dir,
                        provider="alpha_vantage",
                        symbol=symbol,
                        retrieved_at=fetched.retrieved_at,
                    )
                    with session_scope(engine) as session:
                        raw_payload_id = record_raw_payload(
                            session,
                            ingestion_run_id=run_id,
                            provider="alpha_vantage",
                            request_url=fetched.request_url,
                            http_status=fetched.http_status,
                            retrieved_at=fetched.retrieved_at,
                            content_sha256=stored.sha256,
                            storage_path=stored.path,
                            content_type=fetched.content_type,
                        )

                    records = parse_daily_time_series(fetched.payload, symbol)
                    records_seen += len(records)
                    with session_scope(engine) as session:
                        loaded = upsert_daily_prices(
                            session,
                            records,
                            source_retrieved_at=fetched.retrieved_at,
                            ingestion_run_id=run_id,
                        )
                    records_upserted += loaded
                    symbols_succeeded += 1
                    LOGGER.info("Loaded %d validated rows for %s", len(records), symbol)
                except Exception as error:
                    message = f"{symbol}: {type(error).__name__}: {error}"
                    error_messages.append(message)
                    LOGGER.error("Price ingestion failed for %s: %s", symbol, error)
                    _record_error_safely(
                        engine,
                        ingestion_run_id=run_id,
                        stage="fetch_or_transform",
                        error=error,
                        symbol=symbol,
                        raw_payload_id=raw_payload_id,
                    )
                    records_rejected += 1
                    must_stop = isinstance(
                        error,
                        (
                            ProviderRateLimitError,
                            ProviderEntitlementError,
                            SQLAlchemyError,
                            OSError,
                        ),
                    )
                    if must_stop:
                        LOGGER.error(
                            "Stopping remaining provider calls after a non-localized failure"
                        )
                        break
    except Exception as error:
        fatal_error = True
        message = f"job: {type(error).__name__}: {error}"
        error_messages.append(message)
        records_rejected += 1
        LOGGER.error("Price-ingestion job failed outside symbol processing: %s", error)
        _record_error_safely(
            engine,
            ingestion_run_id=run_id,
            stage="job_setup_or_teardown",
            error=error,
            symbol=None,
            raw_payload_id=None,
        )

    if not fatal_error and symbols_succeeded == len(normalized_symbols):
        status = "succeeded"
    elif symbols_succeeded:
        status = "partial"
    else:
        status = "failed"

    with session_scope(engine) as session:
        finish_ingestion_run(
            session,
            ingestion_run_id=run_id,
            status=status,
            records_seen=records_seen,
            records_upserted=records_upserted,
            records_rejected=records_rejected,
            error_summary=" | ".join(error_messages) or None,
        )

    return IngestionSummary(
        status=status,
        symbols_requested=len(normalized_symbols),
        symbols_succeeded=symbols_succeeded,
        records_seen=records_seen,
        records_upserted=records_upserted,
        records_rejected=records_rejected,
    )
