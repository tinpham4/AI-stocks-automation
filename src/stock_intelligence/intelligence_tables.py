"""Additional tables for company news, documents, scheduled jobs and reports."""

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB

from stock_intelligence.models import Base

metadata = Base.metadata


def identity() -> Column[int]:
    return Column("id", BigInteger, Identity(), primary_key=True)


def timestamp(name: str) -> Column[object]:
    return Column(name, DateTime(timezone=True), server_default=func.now(), nullable=False)


news = Table(
    "news_articles",
    metadata,
    identity(),
    Column("url", Text, unique=True, nullable=False),
    Column("title", Text, nullable=False),
    Column("publisher", Text, nullable=False),
    Column("published_at", DateTime(timezone=True), nullable=False, index=True),
    timestamp("retrieved_at"),
)
mentions = Table(
    "article_companies",
    metadata,
    Column("article_id", ForeignKey("news_articles.id"), primary_key=True),
    Column("company_id", ForeignKey("companies.id"), primary_key=True),
    Column("provider", String, primary_key=True),
    Column("sentiment", Numeric),
    Column("relevance", Numeric),
)
documents = Table(
    "source_documents",
    metadata,
    identity(),
    Column("accession", ForeignKey("sec_filings.accession_number"), nullable=False),
    Column("kind", String, nullable=False),
    Column("url", Text, nullable=False),
    Column("sha256", String(64), nullable=False),
    Column("path", Text, nullable=False),
    Column("sections", JSONB, nullable=False),
    timestamp("retrieved_at"),
    UniqueConstraint("accession", "url", "sha256"),
)
tables = Table(
    "document_tables",
    metadata,
    identity(),
    Column("document_id", ForeignKey("source_documents.id"), nullable=False),
    Column("ordinal", Integer, nullable=False),
    Column("markdown", Text, nullable=False),
    Column("structure", JSONB, nullable=False),
    Column("parser", String, nullable=False),
    UniqueConstraint("document_id", "ordinal", "parser"),
)
reports = Table(
    "ai_reports",
    metadata,
    identity(),
    Column("company_id", ForeignKey("companies.id"), nullable=False),
    Column("report_date", Date, nullable=False),
    Column("model", Text, nullable=False),
    Column("evidence", JSONB, nullable=False),
    Column("report", JSONB, nullable=False),
    Column("context_hash", String(64), unique=True, nullable=False),
    timestamp("created_at"),
    Index("ix_reports_recent", "company_id", "created_at"),
)
alerts = Table(
    "notifications",
    metadata,
    identity(),
    Column("event_key", Text, nullable=False, unique=True),
    Column("category", String, nullable=False),
    Column("message", Text, nullable=False),
    timestamp("created_at"),
)
calls = Table(
    "provider_calls",
    metadata,
    identity(),
    timestamp("requested_at"),
    Column("operation", Text, nullable=False),
)
report_runs = Table(
    "ai_report_runs",
    metadata,
    identity(),
    Column("company_id", ForeignKey("companies.id"), nullable=False),
    Column("report_id", ForeignKey("ai_reports.id"), unique=True),
    Column("model", Text, nullable=False),
    Column("prompt_version", String(32), nullable=False),
    Column("parameters", JSONB, nullable=False),
    Column("evidence", JSONB),
    Column("context_hash", String(64)),
    Column("raw_response", Text),
    Column("status", String(16), nullable=False, server_default="started"),
    Column("error_stage", String(16)),
    Column("error_class", String(128)),
    timestamp("started_at"),
    Column("finished_at", DateTime(timezone=True)),
    CheckConstraint("status IN ('started','published','failed')", name="ck_report_runs_status"),
    CheckConstraint(
        "(status = 'published') = (report_id IS NOT NULL)", name="ck_report_runs_published"
    ),
    CheckConstraint(
        "(status = 'failed') = (error_stage IS NOT NULL)", name="ck_report_runs_failed"
    ),
    Index("ix_report_runs_recent", "company_id", "started_at"),
)
evaluations = Table(
    "report_evaluations",
    metadata,
    identity(),
    Column("report_id", ForeignKey("ai_reports.id"), nullable=False),
    Column("evaluator_version", String(32), nullable=False),
    Column("checks", JSONB, nullable=False),
    Column("passed", Integer, nullable=False),
    Column("failed", Integer, nullable=False),
    Column("skipped", Integer, nullable=False),
    timestamp("evaluated_at"),
    UniqueConstraint("report_id", "evaluator_version"),
)
mistakes = Table(
    "report_mistakes",
    metadata,
    identity(),
    Column("mistake_key", String(64), unique=True, nullable=False),
    Column("company_id", ForeignKey("companies.id"), nullable=False),
    Column("report_id", ForeignKey("ai_reports.id")),
    Column("run_id", ForeignKey("ai_report_runs.id")),
    Column("evaluator_version", String(32), nullable=False),
    Column("rule", String(64), nullable=False),
    Column("pattern", Text, nullable=False),
    Column("category", String(16), nullable=False),
    Column("severity", String(8), nullable=False),
    Column("verification", String(16), nullable=False),
    Column("confidence", Numeric(3, 2), nullable=False),
    Column("root_cause", Text, nullable=False),
    Column("evidence", JSONB, nullable=False),
    timestamp("detected_at"),
    CheckConstraint("report_id IS NOT NULL OR run_id IS NOT NULL", name="ck_mistakes_origin"),
    CheckConstraint(
        "category IN ('ingestion','calculation','evidence_gap','interpretation','service')",
        name="ck_mistakes_category",
    ),
    CheckConstraint("severity IN ('low','medium','high')", name="ck_mistakes_severity"),
    CheckConstraint("verification IN ('confirmed','needs_review')", name="ck_mistakes_verified"),
    CheckConstraint("confidence BETWEEN 0 AND 1", name="ck_mistakes_confidence"),
    Index("ix_mistakes_pattern", "pattern", "detected_at"),
)
