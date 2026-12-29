"""Create the audited market-data foundation.

Revision ID: 0001_core_market_data
Revises: None
Create Date: 2026-12-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_core_market_data"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "companies",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("cik", sa.String(length=10), nullable=False),
        sa.Column("legal_name", sa.String(length=255), nullable=False),
        sa.Column("fiscal_year_end_month", sa.SmallInteger(), nullable=True),
        sa.Column("fiscal_year_end_day", sa.SmallInteger(), nullable=True),
        sa.Column("fiscal_calendar_notes", sa.Text(), nullable=True),
        sa.Column("exchange", sa.String(length=32), nullable=True),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "fiscal_year_end_day IS NULL OR fiscal_year_end_day BETWEEN 1 AND 31",
            name="ck_companies_fye_day",
        ),
        sa.CheckConstraint(
            "fiscal_year_end_month IS NULL OR fiscal_year_end_month BETWEEN 1 AND 12",
            name="ck_companies_fye_month",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("cik"),
    )

    op.create_table(
        "company_symbols",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("company_id", sa.BigInteger(), nullable=False),
        sa.Column("symbol", sa.String(length=16), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("is_primary", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_to >= valid_from", name="ck_company_symbols_date_order"
        ),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "company_id", "symbol", "valid_from", name="uq_company_symbols_history"
        ),
    )
    op.create_index(
        "ix_company_symbols_symbol_current",
        "company_symbols",
        ["symbol", "valid_to"],
        unique=False,
    )
    op.create_index(
        "uq_company_symbols_current_symbol",
        "company_symbols",
        ["symbol"],
        unique=True,
        postgresql_where=sa.text("valid_to IS NULL AND is_primary"),
    )
    op.create_index(
        "uq_company_symbols_current_primary",
        "company_symbols",
        ["company_id"],
        unique=True,
        postgresql_where=sa.text("valid_to IS NULL AND is_primary"),
    )

    op.create_table(
        "ingestion_runs",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("pipeline_name", sa.String(length=100), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column(
            "status", sa.String(length=24), server_default=sa.text("'running'"), nullable=False
        ),
        sa.Column("idempotency_key", sa.String(length=255), nullable=True),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("records_seen", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "records_upserted", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "records_rejected", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("cursor_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("code_version", sa.String(length=64), nullable=True),
        sa.CheckConstraint(
            "records_seen >= 0 AND records_upserted >= 0 AND records_rejected >= 0",
            name="ck_ingestion_runs_counts",
        ),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'partial', 'failed')",
            name="ck_ingestion_runs_status",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index(
        "ix_ingestion_runs_pipeline_started",
        "ingestion_runs",
        ["pipeline_name", "started_at"],
        unique=False,
    )

    op.create_table(
        "raw_payloads",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("ingestion_run_id", sa.BigInteger(), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("request_url", sa.Text(), nullable=False),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column(
            "retrieved_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("content_type", sa.String(length=128), nullable=True),
        sa.Column("response_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint(
            "http_status IS NULL OR http_status BETWEEN 100 AND 599", name="ck_raw_http"
        ),
        sa.ForeignKeyConstraint(
            ["ingestion_run_id"], ["ingestion_runs.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "ingestion_run_id",
            "provider",
            "content_sha256",
            name="uq_raw_payload_retrieval",
        ),
    )
    op.create_index(
        "ix_raw_payload_provider_hash",
        "raw_payloads",
        ["provider", "content_sha256"],
        unique=False,
    )

    op.create_table(
        "ingestion_errors",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("ingestion_run_id", sa.BigInteger(), nullable=False),
        sa.Column("stage", sa.String(length=64), nullable=False),
        sa.Column("error_class", sa.String(length=128), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("retryable", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("request_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("raw_payload_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["ingestion_run_id"], ["ingestion_runs.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["raw_payload_id"], ["raw_payloads.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "stock_prices",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("company_id", sa.BigInteger(), nullable=False),
        sa.Column("trading_date", sa.Date(), nullable=False),
        sa.Column("interval", sa.String(length=16), server_default=sa.text("'1d'"), nullable=False),
        sa.Column("open", sa.Numeric(precision=20, scale=6), nullable=False),
        sa.Column("high", sa.Numeric(precision=20, scale=6), nullable=False),
        sa.Column("low", sa.Numeric(precision=20, scale=6), nullable=False),
        sa.Column("close", sa.Numeric(precision=20, scale=6), nullable=False),
        sa.Column("volume", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), server_default=sa.text("'USD'"), nullable=False),
        sa.Column("adjusted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("source_timezone", sa.String(length=64), nullable=True),
        sa.Column("source_retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ingestion_run_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "high >= open AND high >= low AND high >= close", name="ck_stock_prices_high"
        ),
        sa.CheckConstraint(
            "low <= open AND low <= high AND low <= close", name="ck_stock_prices_low"
        ),
        sa.CheckConstraint(
            "open >= 0 AND high >= 0 AND low >= 0 AND close >= 0",
            name="ck_stock_prices_nonnegative",
        ),
        sa.CheckConstraint("volume >= 0", name="ck_stock_prices_volume"),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["ingestion_run_id"], ["ingestion_runs.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "company_id",
            "provider",
            "trading_date",
            "interval",
            "adjusted",
            name="uq_stock_prices_observation",
        ),
    )
    op.create_index(
        "ix_stock_prices_company_date",
        "stock_prices",
        ["company_id", "trading_date"],
        unique=False,
    )

    op.execute(
        sa.text(
            """
            INSERT INTO companies
                (cik, legal_name, fiscal_calendar_notes, exchange)
            VALUES
                (
                    '0000002488',
                    'Advanced Micro Devices, Inc.',
                    '52/53-week fiscal year; preserve exact reported dates',
                    'NASDAQ'
                ),
                (
                    '0001045810',
                    'NVIDIA Corporation',
                    '52/53-week fiscal year; preserve exact reported dates',
                    'NASDAQ'
                )
            """
        )
    )
    op.execute(
        sa.text(
            """
            INSERT INTO company_symbols
                (company_id, symbol, valid_from, valid_to, is_primary)
            SELECT id, 'AMD', DATE '1972-09-27', NULL::date, true
            FROM companies WHERE cik = '0000002488'
            UNION ALL
            SELECT id, 'NVDA', DATE '1999-01-22', NULL::date, true
            FROM companies WHERE cik = '0001045810'
            """
        )
    )


def downgrade() -> None:
    op.drop_index("ix_stock_prices_company_date", table_name="stock_prices")
    op.drop_table("stock_prices")
    op.drop_table("ingestion_errors")
    op.drop_index("ix_raw_payload_provider_hash", table_name="raw_payloads")
    op.drop_table("raw_payloads")
    op.drop_index("ix_ingestion_runs_pipeline_started", table_name="ingestion_runs")
    op.drop_table("ingestion_runs")
    op.drop_index("ix_company_symbols_symbol_current", table_name="company_symbols")
    op.drop_index("uq_company_symbols_current_primary", table_name="company_symbols")
    op.drop_index("uq_company_symbols_current_symbol", table_name="company_symbols")
    op.drop_table("company_symbols")
    op.drop_table("companies")
