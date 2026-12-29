"""PostgreSQL persistence for daily market-data ingestion."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from stock_intelligence.ingestion.market_data import DailyPrice
from stock_intelligence.models import (
    Company,
    CompanySymbol,
    IngestionError,
    IngestionRun,
    RawPayload,
    StockPrice,
)


def start_ingestion_run(session: Session, *, provider: str) -> IngestionRun:
    run = IngestionRun(pipeline_name="daily_stock_prices", provider=provider, status="running")
    session.add(run)
    session.flush()
    return run


def record_raw_payload(
    session: Session,
    *,
    ingestion_run_id: int,
    provider: str,
    request_url: str,
    http_status: int,
    retrieved_at: datetime,
    content_sha256: str,
    storage_path: Path,
    content_type: str | None,
) -> int:
    statement = (
        insert(RawPayload)
        .values(
            ingestion_run_id=ingestion_run_id,
            provider=provider,
            request_url=request_url,
            http_status=http_status,
            retrieved_at=retrieved_at,
            content_sha256=content_sha256,
            storage_path=str(storage_path),
            content_type=content_type,
        )
        .on_conflict_do_nothing(constraint="uq_raw_payload_retrieval")
        .returning(RawPayload.id)
    )
    inserted_id = session.execute(statement).scalar_one_or_none()
    if inserted_id is not None:
        return int(inserted_id)
    existing_id = session.execute(
        select(RawPayload.id).where(
            RawPayload.ingestion_run_id == ingestion_run_id,
            RawPayload.provider == provider,
            RawPayload.content_sha256 == content_sha256,
        )
    ).scalar_one()
    return int(existing_id)


def _company_id_for_symbol(session: Session, symbol: str) -> int:
    company_id = session.execute(
        select(Company.id)
        .join(CompanySymbol, CompanySymbol.company_id == Company.id)
        .where(
            CompanySymbol.symbol == symbol,
            CompanySymbol.valid_to.is_(None),
            CompanySymbol.is_primary.is_(True),
        )
    ).scalar_one_or_none()
    if company_id is None:
        raise LookupError(f"No current company mapping exists for symbol {symbol}")
    return int(company_id)


def upsert_daily_prices(
    session: Session,
    records: list[DailyPrice],
    *,
    source_retrieved_at: datetime,
    ingestion_run_id: int,
) -> int:
    if not records:
        return 0
    symbols = {record.symbol for record in records}
    if len(symbols) != 1:
        raise ValueError("A single upsert batch must contain exactly one symbol")
    company_id = _company_id_for_symbol(session, records[0].symbol)

    rows = [
        {
            "company_id": company_id,
            "trading_date": record.trading_date,
            "interval": "1d",
            "open": record.open,
            "high": record.high,
            "low": record.low,
            "close": record.close,
            "volume": record.volume,
            "currency": "USD",
            "adjusted": False,
            "provider": record.provider,
            "source_timezone": record.source_timezone,
            "source_retrieved_at": source_retrieved_at,
            "ingestion_run_id": ingestion_run_id,
        }
        for record in records
    ]
    statement = insert(StockPrice).values(rows)
    excluded = statement.excluded
    statement = statement.on_conflict_do_update(
        constraint="uq_stock_prices_observation",
        set_={
            "open": excluded.open,
            "high": excluded.high,
            "low": excluded.low,
            "close": excluded.close,
            "volume": excluded.volume,
            "currency": excluded.currency,
            "source_timezone": excluded.source_timezone,
            "source_retrieved_at": excluded.source_retrieved_at,
            "ingestion_run_id": excluded.ingestion_run_id,
            "updated_at": datetime.now(UTC),
        },
    )
    session.execute(statement)
    return len(rows)


def record_ingestion_error(
    session: Session,
    *,
    ingestion_run_id: int,
    stage: str,
    error: Exception,
    retryable: bool,
    symbol: str | None = None,
    raw_payload_id: int | None = None,
) -> None:
    metadata = {"symbol": symbol} if symbol else None
    session.add(
        IngestionError(
            ingestion_run_id=ingestion_run_id,
            stage=stage,
            error_class=type(error).__name__,
            message=str(error),
            retryable=retryable,
            request_metadata=metadata,
            raw_payload_id=raw_payload_id,
        )
    )


def finish_ingestion_run(
    session: Session,
    *,
    ingestion_run_id: int,
    status: str,
    records_seen: int,
    records_upserted: int,
    records_rejected: int,
    error_summary: str | None,
) -> None:
    session.execute(
        update(IngestionRun)
        .where(IngestionRun.id == ingestion_run_id)
        .values(
            status=status,
            finished_at=datetime.now(UTC),
            records_seen=records_seen,
            records_upserted=records_upserted,
            records_rejected=records_rejected,
            error_summary=error_summary,
        )
    )

