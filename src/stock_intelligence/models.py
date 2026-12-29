"""SQLAlchemy models that are active in the current migration.

Future document, financial-metric, news, and AI-report entities are kept
in ``schema_blueprint.py`` until their roadmap phase receives a reviewed
migration. Keeping active metadata aligned with the database prevents accidental
table creation from an unfinished design.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Declarative metadata used by Alembic."""


class SecFiling(Base):
    __tablename__ = "sec_filings"

    accession_number: Mapped[str] = mapped_column(String(20), primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    form_type: Mapped[str] = mapped_column(String(10))
    filing_date: Mapped[date]
    report_date: Mapped[date | None]
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    primary_document: Mapped[str]
    filing_url: Mapped[str]
    items: Mapped[str]
    submissions_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))
    primary_payload_id: Mapped[int | None] = mapped_column(ForeignKey("raw_payloads.id"))
    discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        Index("ix_sec_company_form_date", "company_id", "form_type", "filing_date"),
        CheckConstraint(
            "form_type IN ('10-K','10-Q','8-K','10-K/A','10-Q/A','8-K/A')",
            name="ck_sec_form",
        ),
    )


class SecFact(Base):
    __tablename__ = "xbrl_fact_observations"

    fact_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    accession_number: Mapped[str] = mapped_column(ForeignKey("sec_filings.accession_number"))
    facts_payload_id: Mapped[int] = mapped_column(ForeignKey("raw_payloads.id"))
    taxonomy: Mapped[str]
    concept: Mapped[str]
    label: Mapped[str | None]
    value: Mapped[Decimal] = mapped_column(Numeric())
    unit: Mapped[str]
    currency: Mapped[str | None] = mapped_column(String(3))
    period_start: Mapped[date | None]
    period_end: Mapped[date]
    period_type: Mapped[str]
    filing_fiscal_year: Mapped[int | None]
    filing_fiscal_period: Mapped[str | None]
    frame: Mapped[str | None]
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        Index("ix_sec_fact_accession", "accession_number"),
        Index("ix_sec_fact_concept_period", "concept", "period_end"),
        CheckConstraint(
            "(period_start IS NULL AND period_type = 'instant') OR "
            "(period_start IS NOT NULL AND period_start <= period_end AND "
            "period_type IN ('quarter', 'YTD', 'annual', 'other'))",
            name="ck_sec_period",
        ),
    )


class Company(Base):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    cik: Mapped[str] = mapped_column(String(10), unique=True, nullable=False)
    legal_name: Mapped[str] = mapped_column(String(255), nullable=False)
    fiscal_year_end_month: Mapped[int | None] = mapped_column(SmallInteger)
    fiscal_year_end_day: Mapped[int | None] = mapped_column(SmallInteger)
    fiscal_calendar_notes: Mapped[str | None] = mapped_column(Text)
    exchange: Mapped[str | None] = mapped_column(String(32))
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "fiscal_year_end_month IS NULL OR fiscal_year_end_month BETWEEN 1 AND 12",
            name="ck_companies_fye_month",
        ),
        CheckConstraint(
            "fiscal_year_end_day IS NULL OR fiscal_year_end_day BETWEEN 1 AND 31",
            name="ck_companies_fye_day",
        ),
    )


class CompanySymbol(Base):
    __tablename__ = "company_symbols"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    symbol: Mapped[str] = mapped_column(String(16), nullable=False)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    valid_to: Mapped[date | None] = mapped_column(Date)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")

    __table_args__ = (
        UniqueConstraint("company_id", "symbol", "valid_from", name="uq_company_symbols_history"),
        CheckConstraint(
            "valid_to IS NULL OR valid_to >= valid_from", name="ck_company_symbols_date_order"
        ),
        Index("ix_company_symbols_symbol_current", "symbol", "valid_to"),
        Index(
            "uq_company_symbols_current_symbol",
            "symbol",
            unique=True,
            postgresql_where=text("valid_to IS NULL AND is_primary"),
        ),
        Index(
            "uq_company_symbols_current_primary",
            "company_id",
            unique=True,
            postgresql_where=text("valid_to IS NULL AND is_primary"),
        ),
    )


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    pipeline_name: Mapped[str] = mapped_column(String(100), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default="running")
    idempotency_key: Mapped[str | None] = mapped_column(String(255), unique=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    records_seen: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    records_upserted: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    records_rejected: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cursor_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error_summary: Mapped[str | None] = mapped_column(Text)
    code_version: Mapped[str | None] = mapped_column(String(64))

    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'succeeded', 'partial', 'failed')",
            name="ck_ingestion_runs_status",
        ),
        CheckConstraint(
            "records_seen >= 0 AND records_upserted >= 0 AND records_rejected >= 0",
            name="ck_ingestion_runs_counts",
        ),
        Index("ix_ingestion_runs_pipeline_started", "pipeline_name", "started_at"),
    )


class RawPayload(Base):
    __tablename__ = "raw_payloads"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    ingestion_run_id: Mapped[int] = mapped_column(
        ForeignKey("ingestion_runs.id", ondelete="RESTRICT"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    request_url: Mapped[str] = mapped_column(Text, nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer)
    retrieved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    content_type: Mapped[str | None] = mapped_column(String(128))
    response_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    __table_args__ = (
        UniqueConstraint(
            "ingestion_run_id",
            "provider",
            "content_sha256",
            name="uq_raw_payload_retrieval",
        ),
        Index("ix_raw_payload_provider_hash", "provider", "content_sha256"),
        CheckConstraint(
            "http_status IS NULL OR http_status BETWEEN 100 AND 599", name="ck_raw_http"
        ),
    )


class IngestionError(Base):
    __tablename__ = "ingestion_errors"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    ingestion_run_id: Mapped[int] = mapped_column(
        ForeignKey("ingestion_runs.id", ondelete="CASCADE"), nullable=False
    )
    stage: Mapped[str] = mapped_column(String(64), nullable=False)
    error_class: Mapped[str] = mapped_column(String(128), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    retryable: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    request_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payloads.id", ondelete="SET NULL")
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class StockPrice(Base):
    __tablename__ = "stock_prices"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    trading_date: Mapped[date] = mapped_column(Date, nullable=False)
    interval: Mapped[str] = mapped_column(String(16), nullable=False, server_default="1d")
    open: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    high: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    low: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    close: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    volume: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default="USD")
    adjusted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    source_timezone: Mapped[str | None] = mapped_column(String(64))
    source_retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ingestion_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ingestion_runs.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "provider",
            "trading_date",
            "interval",
            "adjusted",
            name="uq_stock_prices_observation",
        ),
        CheckConstraint(
            "open >= 0 AND high >= 0 AND low >= 0 AND close >= 0",
            name="ck_stock_prices_nonnegative",
        ),
        CheckConstraint(
            "high >= open AND high >= low AND high >= close", name="ck_stock_prices_high"
        ),
        CheckConstraint("low <= open AND low <= high AND low <= close", name="ck_stock_prices_low"),
        CheckConstraint("volume >= 0", name="ck_stock_prices_volume"),
        Index("ix_stock_prices_company_date", "company_id", "trading_date"),
    )
