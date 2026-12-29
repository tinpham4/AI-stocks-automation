from __future__ import annotations

import hashlib
import json
import os
import unittest
from datetime import UTC, datetime
from pathlib import Path

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
FIXTURE = Path(__file__).parent / "fixtures" / "alpha_vantage_daily_amd.json"


@unittest.skipUnless(TEST_DATABASE_URL, "requires an isolated TEST_DATABASE_URL")
class PostgresRepositoryIntegrationTests(unittest.TestCase):
    def test_price_upsert_and_repeated_payload_keep_correct_identity(self) -> None:
        from sqlalchemy import func, select

        from stock_intelligence.db import create_database_engine, session_scope
        from stock_intelligence.ingestion.market_data import parse_daily_time_series
        from stock_intelligence.models import RawPayload, StockPrice
        from stock_intelligence.repositories.market_data import (
            finish_ingestion_run,
            record_raw_payload,
            start_ingestion_run,
            upsert_daily_prices,
        )

        assert TEST_DATABASE_URL is not None
        engine = create_database_engine(TEST_DATABASE_URL)
        payload_bytes = FIXTURE.read_bytes()
        payload = json.loads(payload_bytes)
        payload_hash = hashlib.sha256(payload_bytes).hexdigest()
        records = parse_daily_time_series(payload, "AMD")
        retrieved_at = datetime(2026, 12, 28, 15, 0, tzinfo=UTC)

        try:
            run_ids: list[int] = []
            for attempt in range(2):
                with session_scope(engine) as session:
                    run = start_ingestion_run(session, provider="alpha_vantage")
                    run_ids.append(run.id)

                with session_scope(engine) as session:
                    record_raw_payload(
                        session,
                        ingestion_run_id=run_ids[-1],
                        provider="alpha_vantage",
                        request_url=(
                            "https://www.alphavantage.co/query?"
                            "function=TIME_SERIES_DAILY&symbol=AMD&apikey=REDACTED"
                        ),
                        http_status=200,
                        retrieved_at=retrieved_at,
                        content_sha256=payload_hash,
                        storage_path=Path(f"data/raw/test/attempt-{attempt}.json"),
                        content_type="application/json",
                    )
                    upsert_daily_prices(
                        session,
                        records,
                        source_retrieved_at=retrieved_at,
                        ingestion_run_id=run_ids[-1],
                    )
                    finish_ingestion_run(
                        session,
                        ingestion_run_id=run_ids[-1],
                        status="succeeded",
                        records_seen=len(records),
                        records_upserted=len(records),
                        records_rejected=0,
                        error_summary=None,
                    )

            with session_scope(engine) as session:
                price_count = session.execute(
                    select(func.count()).select_from(StockPrice)
                ).scalar_one()
                payload_count = session.execute(
                    select(func.count()).select_from(RawPayload)
                ).scalar_one()

            self.assertEqual(price_count, 2)
            self.assertEqual(payload_count, 2)
        finally:
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
