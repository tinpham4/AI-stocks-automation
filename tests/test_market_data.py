from __future__ import annotations

import json
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from stock_intelligence.ingestion.market_data import (
    MarketDataError,
    ProviderEntitlementError,
    ProviderRateLimitError,
    ProviderResponseError,
    parse_daily_time_series,
)

FIXTURES = Path(__file__).parent / "fixtures"


class ParseDailyTimeSeriesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.payload = json.loads(
            (FIXTURES / "alpha_vantage_daily_amd.json").read_text(encoding="utf-8")
        )

    def test_normalizes_records_oldest_first_and_preserves_decimals(self) -> None:
        records = parse_daily_time_series(self.payload, "amd")

        self.assertEqual(len(records), 2)
        self.assertEqual(records[0].trading_date, date(2026, 12, 23))
        self.assertEqual(records[0].open, Decimal("215.0000"))
        self.assertEqual(records[1].close, Decimal("223.9000"))
        self.assertEqual(records[1].volume, 32_100_000)
        self.assertEqual(records[1].source_timezone, "US/Eastern")

    def test_rejects_response_symbol_mismatch(self) -> None:
        self.payload["Meta Data"]["2. Symbol"] = "NVDA"

        with self.assertRaisesRegex(ProviderResponseError, "Requested AMD"):
            parse_daily_time_series(self.payload, "AMD")

    def test_rejects_impossible_ohlc_relationship(self) -> None:
        self.payload["Time Series (Daily)"]["2026-12-24"]["2. high"] = "217.00"

        with self.assertRaisesRegex(ProviderResponseError, "High is below"):
            parse_daily_time_series(self.payload, "AMD")

    def test_rejects_negative_volume(self) -> None:
        self.payload["Time Series (Daily)"]["2026-12-24"]["5. volume"] = "-1"

        with self.assertRaisesRegex(ProviderResponseError, "Volume cannot be negative"):
            parse_daily_time_series(self.payload, "AMD")

    def test_detects_quota_message_in_http_200_payload(self) -> None:
        payload = {"Note": "Thank you for using Alpha Vantage. API call frequency exceeded."}

        with self.assertRaises(ProviderRateLimitError):
            parse_daily_time_series(payload, "AMD")

    def test_detects_premium_entitlement_message(self) -> None:
        payload = {"Information": "This endpoint requires a premium subscription."}

        with self.assertRaises(ProviderEntitlementError):
            parse_daily_time_series(payload, "AMD")

    def test_rejects_symbols_outside_project_scope(self) -> None:
        with self.assertRaises(MarketDataError):
            parse_daily_time_series(self.payload, "AAPL")


if __name__ == "__main__":
    unittest.main()

