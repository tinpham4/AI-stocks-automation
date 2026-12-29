from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

from stock_intelligence.ingestion.raw_storage import store_json_payload


class StoreJsonPayloadTests(unittest.TestCase):
    def test_canonical_hash_and_path_are_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            retrieved_at = datetime(2026, 12, 28, 10, 30, tzinfo=UTC)
            first = store_json_payload(
                {"b": 2, "a": 1},
                root=root,
                provider="alpha_vantage",
                symbol="AMD",
                retrieved_at=retrieved_at,
            )
            second = store_json_payload(
                {"a": 1, "b": 2},
                root=root,
                provider="alpha_vantage",
                symbol="amd",
                retrieved_at=retrieved_at,
            )

            self.assertEqual(first, second)
            self.assertTrue(first.path.exists())
            self.assertEqual(first.path.read_text(encoding="utf-8"), '{"a":1,"b":2}\n')
            self.assertEqual(len(first.sha256), 64)


if __name__ == "__main__":
    unittest.main()
