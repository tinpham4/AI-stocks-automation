"""Record report attempts, evaluations and detected mistakes."""

import os

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

TABLES = ("ai_report_runs", "report_evaluations", "report_mistakes")


def identity():
    return sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True)


def timestamp(name):
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def jsonb(name, nullable=False):
    return sa.Column(name, postgresql.JSONB(), nullable=nullable)


def link(name, target, nullable=False):
    return sa.Column(name, sa.BigInteger(), sa.ForeignKey(target), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "ai_report_runs",
        identity(),
        link("company_id", "companies.id"),
        link("report_id", "ai_reports.id", nullable=True),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("prompt_version", sa.String(32), nullable=False),
        jsonb("parameters"),
        jsonb("evidence", nullable=True),
        sa.Column("context_hash", sa.String(64)),
        sa.Column("raw_response", sa.Text()),
        sa.Column("status", sa.String(16), nullable=False, server_default="started"),
        sa.Column("error_stage", sa.String(16)),
        sa.Column("error_class", sa.String(128)),
        timestamp("started_at"),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("report_id"),
        sa.CheckConstraint(
            "status IN ('started','published','failed')", name="ck_report_runs_status"
        ),
        sa.CheckConstraint(
            "(status = 'published') = (report_id IS NOT NULL)", name="ck_report_runs_published"
        ),
        sa.CheckConstraint(
            "(status = 'failed') = (error_stage IS NOT NULL)", name="ck_report_runs_failed"
        ),
    )
    op.create_index("ix_report_runs_recent", "ai_report_runs", ["company_id", "started_at"])
    op.create_table(
        "report_evaluations",
        identity(),
        link("report_id", "ai_reports.id"),
        sa.Column("evaluator_version", sa.String(32), nullable=False),
        jsonb("checks"),
        sa.Column("passed", sa.Integer(), nullable=False),
        sa.Column("failed", sa.Integer(), nullable=False),
        sa.Column("skipped", sa.Integer(), nullable=False),
        timestamp("evaluated_at"),
        sa.UniqueConstraint("report_id", "evaluator_version"),
    )
    op.create_table(
        "report_mistakes",
        identity(),
        sa.Column("mistake_key", sa.String(64), nullable=False),
        link("company_id", "companies.id"),
        link("report_id", "ai_reports.id", nullable=True),
        link("run_id", "ai_report_runs.id", nullable=True),
        sa.Column("evaluator_version", sa.String(32), nullable=False),
        sa.Column("rule", sa.String(64), nullable=False),
        sa.Column("pattern", sa.Text(), nullable=False),
        sa.Column("category", sa.String(16), nullable=False),
        sa.Column("severity", sa.String(8), nullable=False),
        sa.Column("verification", sa.String(16), nullable=False),
        sa.Column("confidence", sa.Numeric(3, 2), nullable=False),
        sa.Column("root_cause", sa.Text(), nullable=False),
        jsonb("evidence"),
        timestamp("detected_at"),
        sa.UniqueConstraint("mistake_key"),
        sa.CheckConstraint(
            "report_id IS NOT NULL OR run_id IS NOT NULL", name="ck_mistakes_origin"
        ),
        sa.CheckConstraint(
            "category IN ('ingestion','calculation','evidence_gap','interpretation','service')",
            name="ck_mistakes_category",
        ),
        sa.CheckConstraint("severity IN ('low','medium','high')", name="ck_mistakes_severity"),
        sa.CheckConstraint(
            "verification IN ('confirmed','needs_review')", name="ck_mistakes_verified"
        ),
        sa.CheckConstraint("confidence BETWEEN 0 AND 1", name="ck_mistakes_confidence"),
    )
    op.create_index("ix_mistakes_pattern", "report_mistakes", ["pattern", "detected_at"])

    # Database defaults give the ingestion login UPDATE on every new table. Evaluations and
    # mistakes are append-only, so take it back. Roles are absent on a bare test server.
    connection = op.get_bind()
    quote = connection.dialect.identifier_preparer.quote
    ingest = os.getenv("STOCK_DB_INGEST_USER", "stock_ingest")
    reader = os.getenv("STOCK_DB_READER_USER", "stock_reader")
    for role in (ingest, reader):
        found = connection.scalar(
            sa.text("SELECT 1 FROM pg_roles WHERE rolname=:role"), {"role": role}
        )
        if not found:
            continue
        for table in TABLES:
            op.execute(f"REVOKE ALL ON {table} FROM {quote(role)}")
            rights = "SELECT"
            if role == ingest:
                rights += ", INSERT" + (", UPDATE" if table == "ai_report_runs" else "")
            op.execute(f"GRANT {rights} ON {table} TO {quote(role)}")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
