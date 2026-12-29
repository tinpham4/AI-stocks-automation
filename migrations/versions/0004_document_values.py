"""Expose Docling numeric cells in their source coordinates and original scale."""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE VIEW document_values AS
        SELECT t.id AS table_id, d.id AS document_id, d.url, d.accession,
            t.structure->'pages' AS pages,
            (cell->>'start_row_offset_idx')::int AS row_index,
            (cell->>'start_col_offset_idx')::int AS column_index,
            cell->>'text' AS raw_text,
            (cell->>'display_number')::numeric AS display_number
        FROM document_tables t JOIN source_documents d ON t.document_id=d.id
        CROSS JOIN LATERAL jsonb_array_elements(
           t.structure#>'{table,data,table_cells}') AS cell
        WHERE cell ? 'display_number'
    """)


def downgrade() -> None:
    op.execute("DROP VIEW document_values")
