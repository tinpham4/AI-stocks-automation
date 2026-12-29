"""Reviewed target schema blueprint for later roadmap migrations.

This module is intentionally not imported by Alembic or runtime code yet. It
captures the normalized design for SEC sources, facts, calculated metrics,
news, and validated AI reports without creating unfinished database tables.
Ticker symbols are attributes with history, not permanent identifiers, and all
authoritative monetary values use ``NUMERIC`` rather than floating point.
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


class SecFiling(Base):
    __tablename__ = "sec_filings"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    accession_number: Mapped[str] = mapped_column(String(24), unique=True, nullable=False)
    form_type: Mapped[str] = mapped_column(String(16), nullable=False)
    filing_date: Mapped[date] = mapped_column(Date, nullable=False)
    report_date: Mapped[date | None] = mapped_column(Date)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    primary_document: Mapped[str | None] = mapped_column(String(255))
    filing_url: Mapped[str] = mapped_column(Text, nullable=False)
    is_amendment: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    amends_filing_id: Mapped[int | None] = mapped_column(
        ForeignKey("sec_filings.id", ondelete="SET NULL")
    )
    ingestion_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ingestion_runs.id", ondelete="SET NULL")
    )
    raw_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        Index("ix_sec_filings_company_filing_date", "company_id", "filing_date"),
        Index("ix_sec_filings_form", "form_type"),
    )


class SourceDocument(Base):
    __tablename__ = "source_documents"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    sec_filing_id: Mapped[int | None] = mapped_column(
        ForeignKey("sec_filings.id", ondelete="SET NULL")
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    document_type: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    canonical_url: Mapped[str] = mapped_column(Text, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    report_period_end: Mapped[date | None] = mapped_column(Date)
    local_audit_path: Mapped[str | None] = mapped_column(Text)
    mime_type: Mapped[str | None] = mapped_column(String(128))
    content_sha256: Mapped[str | None] = mapped_column(String(64))
    parse_status: Mapped[str] = mapped_column(String(24), nullable=False, server_default="pending")
    parser_name: Mapped[str | None] = mapped_column(String(64))
    parser_version: Mapped[str | None] = mapped_column(String(64))
    ingestion_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ingestion_runs.id", ondelete="SET NULL")
    )
    source_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    retrieved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("provider", "external_id", name="uq_source_documents_external"),
        CheckConstraint(
            "parse_status IN ('pending', 'parsed', 'validated', 'failed', 'not_required')",
            name="ck_source_documents_parse_status",
        ),
        Index("ix_source_documents_company_published", "company_id", "published_at"),
        Index("ix_source_documents_hash", "content_sha256"),
    )


class DocumentSection(Base):
    __tablename__ = "document_sections"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    source_document_id: Mapped[int] = mapped_column(
        ForeignKey("source_documents.id", ondelete="CASCADE"), nullable=False
    )
    section_key: Mapped[str | None] = mapped_column(String(128))
    title: Mapped[str | None] = mapped_column(Text)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    page_start: Mapped[int | None] = mapped_column(Integer)
    page_end: Mapped[int | None] = mapped_column(Integer)
    markdown_content: Mapped[str] = mapped_column(Text, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        UniqueConstraint("source_document_id", "ordinal", name="uq_document_sections_ordinal"),
        CheckConstraint("ordinal >= 0", name="ck_document_sections_ordinal"),
        CheckConstraint(
            "page_start IS NULL OR page_end IS NULL OR page_end >= page_start",
            name="ck_document_sections_pages",
        ),
    )


class DocumentTable(Base):
    __tablename__ = "document_tables"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    source_document_id: Mapped[int] = mapped_column(
        ForeignKey("source_documents.id", ondelete="CASCADE"), nullable=False
    )
    document_section_id: Mapped[int | None] = mapped_column(
        ForeignKey("document_sections.id", ondelete="SET NULL")
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    markdown_table: Mapped[str] = mapped_column(Text, nullable=False)
    structured_table: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    units: Mapped[str | None] = mapped_column(String(64))
    period_headers: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    footnotes: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    extraction_method: Mapped[str] = mapped_column(String(64), nullable=False)
    extraction_version: Mapped[str | None] = mapped_column(String(64))
    validation_status: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default="unvalidated"
    )

    __table_args__ = (
        UniqueConstraint("source_document_id", "ordinal", name="uq_document_tables_ordinal"),
        CheckConstraint("ordinal >= 0", name="ck_document_tables_ordinal"),
        CheckConstraint(
            "validation_status IN ('unvalidated', 'valid', 'warning', 'invalid')",
            name="ck_document_tables_validation",
        ),
    )


class XbrlFactObservation(Base):
    __tablename__ = "xbrl_fact_observations"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    fact_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    sec_filing_id: Mapped[int | None] = mapped_column(
        ForeignKey("sec_filings.id", ondelete="SET NULL")
    )
    taxonomy: Mapped[str] = mapped_column(String(64), nullable=False)
    concept: Mapped[str] = mapped_column(String(255), nullable=False)
    label: Mapped[str | None] = mapped_column(Text)
    value: Mapped[Decimal | None] = mapped_column(Numeric(38, 8))
    original_value: Mapped[str | None] = mapped_column(Text)
    unit: Mapped[str] = mapped_column(String(64), nullable=False)
    currency: Mapped[str | None] = mapped_column(String(3))
    decimals: Mapped[str | None] = mapped_column(String(32))
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    is_instant: Mapped[bool] = mapped_column(Boolean, nullable=False)
    fiscal_year: Mapped[int | None] = mapped_column(Integer)
    fiscal_period: Mapped[str | None] = mapped_column(String(16))
    form_type: Mapped[str | None] = mapped_column(String(16))
    filing_date: Mapped[date | None] = mapped_column(Date)
    accession_number: Mapped[str | None] = mapped_column(String(24))
    frame: Mapped[str | None] = mapped_column(String(32))
    context_id: Mapped[str | None] = mapped_column(String(255))
    dimensions: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default="{}")
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    ingestion_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ingestion_runs.id", ondelete="SET NULL")
    )
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "(is_instant AND period_start IS NULL) "
            "OR (NOT is_instant AND period_start IS NOT NULL)",
            name="ck_xbrl_fact_period_kind",
        ),
        CheckConstraint(
            "period_start IS NULL OR period_end >= period_start", name="ck_xbrl_fact_date_order"
        ),
        Index("ix_xbrl_facts_company_period", "company_id", "period_end"),
        Index("ix_xbrl_facts_concept", "taxonomy", "concept"),
        Index("ix_xbrl_facts_accession", "accession_number"),
        Index("ix_xbrl_facts_dimensions_gin", "dimensions", postgresql_using="gin"),
    )


class MetricDefinition(Base):
    __tablename__ = "metric_definitions"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    metric_code: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    statement_category: Mapped[str] = mapped_column(String(64), nullable=False)
    preferred_unit: Mapped[str | None] = mapped_column(String(64))
    description: Mapped[str | None] = mapped_column(Text)


class MetricMapping(Base):
    __tablename__ = "metric_mappings"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    metric_definition_id: Mapped[int] = mapped_column(
        ForeignKey("metric_definitions.id", ondelete="CASCADE"), nullable=False
    )
    company_id: Mapped[int | None] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE")
    )
    taxonomy: Mapped[str] = mapped_column(String(64), nullable=False)
    concept: Mapped[str] = mapped_column(String(255), nullable=False)
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, server_default="100")
    gaap_classification: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="GAAP"
    )

    __table_args__ = (
        UniqueConstraint(
            "metric_definition_id",
            "company_id",
            "taxonomy",
            "concept",
            "valid_from",
            name="uq_metric_mapping",
        ),
        CheckConstraint(
            "valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from",
            name="ck_metric_mapping_dates",
        ),
        CheckConstraint(
            "gaap_classification IN ('GAAP', 'NON_GAAP', 'OTHER')",
            name="ck_metric_mapping_gaap",
        ),
    )


class FinancialMetricValue(Base):
    __tablename__ = "financial_metric_values"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    metric_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    metric_definition_id: Mapped[int] = mapped_column(
        ForeignKey("metric_definitions.id", ondelete="RESTRICT"), nullable=False
    )
    source_filing_id: Mapped[int | None] = mapped_column(
        ForeignKey("sec_filings.id", ondelete="SET NULL")
    )
    fiscal_year: Mapped[int | None] = mapped_column(Integer)
    fiscal_period: Mapped[str | None] = mapped_column(String(16))
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    period_type: Mapped[str] = mapped_column(String(16), nullable=False)
    value: Mapped[Decimal] = mapped_column(Numeric(38, 8), nullable=False)
    unit: Mapped[str] = mapped_column(String(64), nullable=False)
    currency: Mapped[str | None] = mapped_column(String(3))
    gaap_classification: Mapped[str] = mapped_column(String(16), nullable=False)
    value_type: Mapped[str] = mapped_column(String(16), nullable=False)
    calculation_method: Mapped[str | None] = mapped_column(Text)
    calculation_version: Mapped[str] = mapped_column(String(32), nullable=False)
    known_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "period_type IN ('instant', 'quarter', 'YTD', 'annual', 'TTM')",
            name="ck_financial_metrics_period_type",
        ),
        CheckConstraint(
            "gaap_classification IN ('GAAP', 'NON_GAAP', 'OTHER')",
            name="ck_financial_metrics_gaap",
        ),
        CheckConstraint(
            "value_type IN ('reported', 'derived')", name="ck_financial_metrics_value_type"
        ),
        CheckConstraint(
            "period_start IS NULL OR period_end >= period_start",
            name="ck_financial_metrics_date_order",
        ),
        Index("ix_financial_metrics_company_period", "company_id", "period_end"),
        Index("ix_financial_metrics_definition", "metric_definition_id"),
        Index("ix_financial_metrics_known_at", "known_at"),
    )


class MetricDependency(Base):
    __tablename__ = "metric_dependencies"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    metric_value_id: Mapped[int] = mapped_column(
        ForeignKey("financial_metric_values.id", ondelete="CASCADE"), nullable=False
    )
    source_fact_id: Mapped[int | None] = mapped_column(
        ForeignKey("xbrl_fact_observations.id", ondelete="RESTRICT")
    )
    source_metric_value_id: Mapped[int | None] = mapped_column(
        ForeignKey("financial_metric_values.id", ondelete="RESTRICT")
    )
    role: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        CheckConstraint(
            "(source_fact_id IS NOT NULL)::int + (source_metric_value_id IS NOT NULL)::int = 1",
            name="ck_metric_dependencies_one_source",
        ),
        UniqueConstraint(
            "metric_value_id", "source_fact_id", name="uq_metric_dependencies_fact"
        ),
        UniqueConstraint(
            "metric_value_id",
            "source_metric_value_id",
            name="uq_metric_dependencies_metric",
        ),
    )


class NewsArticle(Base):
    __tablename__ = "news_articles"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_article_id: Mapped[str | None] = mapped_column(String(255))
    source_name: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    canonical_url: Mapped[str] = mapped_column(Text, nullable=False)
    canonical_url_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    content_sha256: Mapped[str | None] = mapped_column(String(64))
    provider_sentiment: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    ingestion_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("ingestion_runs.id", ondelete="SET NULL")
    )
    retrieved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("provider", "provider_article_id", name="uq_news_provider_article"),
        Index("ix_news_articles_published", "published_at"),
    )


class ArticleCompany(Base):
    __tablename__ = "article_companies"

    article_id: Mapped[int] = mapped_column(
        ForeignKey("news_articles.id", ondelete="CASCADE"), primary_key=True
    )
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), primary_key=True
    )
    relevance_score: Mapped[Decimal | None] = mapped_column(Numeric(8, 6))
    association_method: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        CheckConstraint(
            "relevance_score IS NULL OR (relevance_score >= 0 AND relevance_score <= 1)",
            name="ck_article_companies_relevance",
        ),
    )


class AiReportRun(Base):
    __tablename__ = "ai_report_runs"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    report_date: Mapped[date] = mapped_column(Date, nullable=False)
    report_type: Mapped[str] = mapped_column(String(32), nullable=False)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    model_version: Mapped[str | None] = mapped_column(String(128))
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    generation_parameters: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    evidence_bundle: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    context_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_response: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default="started")
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "status IN ('started', 'generated', 'schema_valid', 'evidence_valid', 'failed')",
            name="ck_ai_report_runs_status",
        ),
        Index("ix_ai_report_runs_company_date", "company_id", "report_date"),
    )


class AiReport(Base):
    __tablename__ = "ai_reports"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    ai_report_run_id: Mapped[int] = mapped_column(
        ForeignKey("ai_report_runs.id", ondelete="RESTRICT"), unique=True, nullable=False
    )
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    report_date: Mapped[date] = mapped_column(Date, nullable=False)
    report_type: Mapped[str] = mapped_column(String(32), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False)
    context_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    report_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    evidence_cutoff: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "company_id",
            "report_date",
            "report_type",
            "prompt_version",
            "context_sha256",
            name="uq_ai_reports_context",
        ),
        Index("ix_ai_reports_company_date", "company_id", "report_date"),
    )


class AiReportSource(Base):
    __tablename__ = "ai_report_sources"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    ai_report_id: Mapped[int] = mapped_column(
        ForeignKey("ai_reports.id", ondelete="CASCADE"), nullable=False
    )
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_record_id: Mapped[int | None] = mapped_column(BigInteger)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    reporting_period_end: Mapped[date | None] = mapped_column(Date)

    __table_args__ = (
        UniqueConstraint(
            "ai_report_id", "source_type", "source_url", name="uq_ai_report_sources"
        ),
    )


class AiReportClaim(Base):
    __tablename__ = "ai_report_claims"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    ai_report_id: Mapped[int] = mapped_column(
        ForeignKey("ai_reports.id", ondelete="CASCADE"), nullable=False
    )
    json_path: Mapped[str] = mapped_column(String(255), nullable=False)
    claim_text: Mapped[str] = mapped_column(Text, nullable=False)
    metric_code: Mapped[str | None] = mapped_column(String(100))
    reporting_period_end: Mapped[date | None] = mapped_column(Date)
    claimed_value: Mapped[Decimal | None] = mapped_column(Numeric(38, 8))
    claimed_unit: Mapped[str | None] = mapped_column(String(64))
    matched_metric_value_id: Mapped[int | None] = mapped_column(
        ForeignKey("financial_metric_values.id", ondelete="SET NULL")
    )
    validation_status: Mapped[str] = mapped_column(String(24), nullable=False)
    validation_message: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint(
            "validation_status IN ('valid', 'invalid', 'missing_evidence', 'not_numeric')",
            name="ck_ai_report_claims_validation",
        ),
        Index("ix_ai_report_claims_report", "ai_report_id"),
    )
