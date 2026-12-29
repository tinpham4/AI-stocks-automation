"""On-demand, serialized Docling staging. Never turns unreviewed cells into facts."""

from __future__ import annotations

import argparse
import hashlib
import re
from decimal import Decimal
from importlib import import_module
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert

from stock_intelligence.analytics import Row, query
from stock_intelligence.config import Settings
from stock_intelligence.db import create_database_engine
from stock_intelligence.intelligence_tables import tables


def number(raw: str) -> Decimal | None:
    """Keep the original scale including percentages, accounting signs and currency."""
    token = raw.strip().replace("−", "-")
    if not re.fullmatch(r"\(?-?\$?\s*(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?%?\)?", token):
        return None
    if token.startswith("(") != token.endswith(")") or token.startswith("(-"):
        return None
    digits = token.strip("()").strip("%").replace("$", "").replace(",", "").replace(" ", "")
    return Decimal(digits) * (-1 if token.startswith("(") else 1)


def convert(path: Path, page: int | None) -> list[Row]:
    # Keep torch and model downloads out of the dashboard and scheduled jobs.
    converter = import_module("docling.document_converter")
    formats = import_module("docling.datamodel.base_models").InputFormat
    options: dict[str, Any] = {}
    pdf = path.suffix == ".pdf"
    if pdf:
        opts = import_module("docling.datamodel.pipeline_options").PdfPipelineOptions(
            do_ocr=False, do_table_structure=True, layout_batch_size=1, table_batch_size=1
        )
        opts.accelerator_options.num_threads = 1
        opts.accelerator_options.device = "cpu"
        options[formats.PDF] = converter.PdfFormatOption(pipeline_options=opts)
    elif path.suffix != ".xlsx" or page:
        raise ValueError("Choose a PDF page or a complete workbook.")
    reader = converter.DocumentConverter(
        allowed_formats=[formats.PDF if pdf else formats.XLSX], format_options=options
    )
    result = reader.convert(path, **({"page_range": (page, page)} if page else {}))
    if result.status.value != "success":
        raise ValueError(f"Incomplete conversion: {result.status}")
    doc = result.document
    grids = []
    for table in doc.tables:
        pages = sorted({item.page_no for item in table.prov})
        data = table.model_dump(mode="json")
        for cell in data["data"]["table_cells"]:
            n = number(cell["text"])
            if n is not None:
                cell["display_number"] = str(n)
        grids.append(
            dict(
                table=data,
                pages=pages,
                context=[doc.export_to_markdown(page_no=p) for p in pages],
                markdown=table.export_to_markdown(doc=doc),
            )
        )
    return grids


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("document_id", type=int)
    parser.add_argument("--page", type=int)
    args = parser.parse_args()
    engine = create_database_engine(Settings.from_env().database_url)
    with engine.begin() as lock:
        if not lock.scalar(text("SELECT pg_try_advisory_xact_lock(441022)")):
            raise RuntimeError("Wait until the running job finishes")
        rows = query(
            engine, "SELECT path,sha256 FROM source_documents WHERE id=:id", id=args.document_id
        )
        if not rows:
            raise ValueError("Unknown document ID")
        path = Path(rows[0]["path"])
        if hashlib.sha256(path.read_bytes()).hexdigest() != rows[0]["sha256"]:
            raise ValueError("Archive checksum mismatch")
        if path.suffix == ".pdf" and (not args.page or args.page < 1):
            raise ValueError("Use --page N to keep PDF memory use bounded")
        grids = convert(path, args.page)
        for i, grid in enumerate(grids):
            lock.execute(
                insert(tables)
                .values(
                    document_id=args.document_id,
                    ordinal=i,
                    markdown=grid.pop("markdown"),
                    structure=grid,
                    parser="docling-" + str(args.page or "workbook"),
                )
                .on_conflict_do_nothing()
            )
    print(f"Docling found {len(grids)} tables. Review the context before using any values.")


if __name__ == "__main__":
    main()
