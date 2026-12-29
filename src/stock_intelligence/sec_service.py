"""SEC ingestion jobs. Commit source archives separately from each issuer's parsed data."""

from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime
from itertools import islice
from pathlib import Path

import httpx
from sqlalchemy import Engine, select, text, update
from sqlalchemy.dialects.postgresql import insert

from stock_intelligence.config import Settings
from stock_intelligence.db import session_scope
from stock_intelligence.ingestion.edgar import Archive, EdgarClient, endpoints
from stock_intelligence.ingestion.sec_data import FORMS, Row, parse_facts, parse_filings
from stock_intelligence.models import (
    Company,
    CompanySymbol,
    IngestionError,
    IngestionRun,
    RawPayload,
    SecFact,
    SecFiling,
)
from stock_intelligence.repositories.market_data import record_raw_payload

LOGGER = logging.getLogger(__name__)


def save_archive(engine: Engine, run_id: int, archive: Archive) -> int:
    with session_scope(engine) as session:
        return record_raw_payload(
            session,
            ingestion_run_id=run_id,
            provider="sec",
            request_url=archive.url,
            http_status=200,
            retrieved_at=archive.retrieved_at,
            content_sha256=archive.digest,
            storage_path=archive.path,
            content_type=archive.content_type,
        )


def load_statements(
    engine: Engine, client: EdgarClient, run_id: int, symbol: str, company_id: int, cik: str
) -> tuple[dict[str, Row], int, int]:
    urls = endpoints(cik)
    submissions = client.fetch(symbol, "submissions", urls["submissions"])
    submissions_id = save_archive(engine, run_id, submissions)
    filings = parse_filings(submissions.json(), cik)
    companyfacts = client.fetch(symbol, "companyfacts", urls["companyfacts"])
    facts_id = save_archive(engine, run_id, companyfacts)
    # Both complete payloads must match a successful run of this parser.
    # Still check archived documents on every run in case a file has gone missing.
    with engine.connect() as conn:
        prior = conn.scalar(
            text("""
            SELECT r.records_seen FROM ingestion_runs r
            JOIN raw_payloads s ON s.ingestion_run_id=r.id
            JOIN raw_payloads f ON f.ingestion_run_id=r.id
            WHERE r.status='succeeded' AND r.pipeline_name='sec_filings_and_facts'
              AND r.cursor_json->>'symbol'=:symbol AND r.cursor_json->>'parser'='1'
              AND s.content_sha256=:submissions AND f.content_sha256=:facts
            ORDER BY r.id DESC LIMIT 1
        """),
            dict(symbol=symbol, submissions=submissions.digest, facts=companyfacts.digest),
        )
    if prior:
        return filings, int(prior), 0
    facts = parse_facts(companyfacts.json(), cik, filings)
    seen = 0
    inserted = 0
    with session_scope(engine) as session:
        statement = insert(SecFiling).values(
            company_id=company_id, submissions_payload_id=submissions_id
        )
        # The accession identifies the filing. Corrections filed as /A have new accessions.
        session.execute(
            statement.on_conflict_do_nothing(index_elements=["accession_number"]),
            list(filings.values()),
        )
        while batch := list(islice(facts, 500)):
            seen += len(batch)
            fact_insert = (
                insert(SecFact)
                .values(facts_payload_id=facts_id)
                .on_conflict_do_nothing(index_elements=["fact_key"])
                .returning(SecFact.fact_key)
            )
            inserted += len(session.execute(fact_insert, batch).all())
        if not seen:
            raise ValueError(f"No matching US GAAP observations for {symbol}")
    return filings, seen, inserted


def recent_documents(filings: dict[str, Row]) -> list[Row]:
    chosen: dict[str, Row] = {}
    for row in sorted(
        filings.values(), key=lambda r: (r["filing_date"], r["accession_number"]), reverse=True
    ):
        form = row["form_type"]
        if form in FORMS:
            chosen.setdefault(form, row)
        if form == "8-K" and "2.02" in row["items"].split(","):
            chosen.setdefault("earnings", row)
    return list({r["accession_number"]: r for r in chosen.values()}.values())


def archive_document(
    engine: Engine, client: EdgarClient, run_id: int, symbol: str, row: Row
) -> None:
    accession = row["accession_number"]
    with session_scope(engine) as session:
        stored = session.execute(
            select(RawPayload.storage_path, RawPayload.content_sha256)
            .join(SecFiling, SecFiling.primary_payload_id == RawPayload.id)
            .where(SecFiling.accession_number == accession)
        ).one_or_none()
    if stored:
        path = Path(stored.storage_path)
        if (
            path.is_file()
            and hashlib.sha256(path.read_bytes()).hexdigest() == stored.content_sha256
        ):
            return
    archive = client.fetch(symbol, "primary", row["filing_url"])
    payload_id = save_archive(engine, run_id, archive)
    with session_scope(engine) as session:
        session.execute(
            update(SecFiling)
            .where(SecFiling.accession_number == accession)
            .values(primary_payload_id=payload_id)
        )


def ingest_sec(engine: Engine, settings: Settings, symbols: list[str]) -> bool:
    client = EdgarClient(settings.raw_data_dir, settings.http_timeout_seconds)
    succeeded = True
    with client.http:
        for symbol in dict.fromkeys(symbols):
            with session_scope(engine) as session:
                company_id, cik = session.execute(
                    select(Company.id, Company.cik)
                    .join(CompanySymbol)
                    .where(
                        CompanySymbol.symbol == symbol,
                        CompanySymbol.is_primary,
                        CompanySymbol.valid_to.is_(None),
                    )
                ).one()
                run = IngestionRun(
                    pipeline_name="sec_filings_and_facts",
                    provider="sec",
                    cursor_json={"symbol": symbol},
                )
                session.add(run)
                session.flush()
                run_id = run.id

            seen = inserted = documents = filing_count = 0
            failure: IngestionError | None = None
            stage = "submissions_and_facts"
            stop = False
            try:
                filings, seen, inserted = load_statements(
                    engine, client, run_id, symbol, company_id, cik
                )
                filing_count = len(filings)
                stage = "primary_document"
                for row in recent_documents(filings):
                    archive_document(engine, client, run_id, symbol, row)
                    documents += 1
            except Exception as error:
                succeeded = False
                stop = isinstance(error, httpx.HTTPStatusError) and error.response.status_code in {
                    403,
                    429,
                }
                message = str(error).splitlines()[0][:500] if str(error) else type(error).__name__
                LOGGER.error("%s %s: %s", symbol, stage, message)
                failure = IngestionError(
                    ingestion_run_id=run_id,
                    stage=stage,
                    error_class=type(error).__name__,
                    message=message,
                    retryable=isinstance(error, httpx.TransportError),
                    request_metadata={"symbol": symbol},
                )
            status = "succeeded" if failure is None else ("partial" if seen else "failed")
            with session_scope(engine) as session:
                if failure:
                    session.add(failure)
                session.execute(
                    update(IngestionRun)
                    .where(IngestionRun.id == run_id)
                    .values(
                        finished_at=datetime.now(UTC),
                        status=status,
                        records_seen=seen,
                        records_upserted=inserted,
                        error_summary=failure.message if failure else None,
                        cursor_json={
                            "symbol": symbol,
                            "filings": filing_count,
                            "documents": documents,
                            "parser": "1",
                        },
                    )
                )
            print(
                f"{symbol} status={status} filings={filing_count} facts={seen} "
                f"new_facts={inserted} documents={documents}",
                flush=True,
            )
            if stop:
                break
    return succeeded
