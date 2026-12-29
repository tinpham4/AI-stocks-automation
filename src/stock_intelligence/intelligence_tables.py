"""Additional tables for company news, documents, scheduled jobs and reports."""

from sqlalchemy import (
    BigInteger,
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
