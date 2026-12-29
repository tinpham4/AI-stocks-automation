from __future__ import annotations

import importlib.util
import unittest
from unittest.mock import patch

HTTPX_INSTALLED = importlib.util.find_spec("httpx") is not None


@unittest.skipUnless(HTTPX_INSTALLED, "httpx is installed with the project dependencies")
class AlphaVantageClientTests(unittest.TestCase):
    def test_spreads_consecutive_requests_apart(self) -> None:
        import httpx

        from stock_intelligence.ingestion import alpha_vantage

        request = httpx.Request("GET", alpha_vantage.AlphaVantageClient.base_url)
        response = httpx.Response(200, json={}, request=request)

        with (
            alpha_vantage.AlphaVantageClient("test-key") as client,
            patch.object(client._client, "get", return_value=response) as get,
            patch.object(alpha_vantage, "monotonic", side_effect=[10, 11, 11.2, 14.2]),
            patch.object(alpha_vantage, "sleep") as sleep,
        ):
            client.fetch_daily("AMD")
            sleep.assert_not_called()
            client.fetch_daily("NVDA")

        sleep.assert_called_once()
        self.assertAlmostEqual(sleep.call_args.args[0], 2.8)
        self.assertEqual(get.call_count, 2)

    def test_http_error_does_not_expose_api_key(self) -> None:
        import httpx

        from stock_intelligence.ingestion.alpha_vantage import (
            AlphaVantageClient,
            AlphaVantageRequestError,
        )

        secret = "super-secret-key"
        request = httpx.Request(
            "GET",
            "https://www.alphavantage.co/query",
            params={"apikey": secret},
        )
        response = httpx.Response(500, request=request)
        client = AlphaVantageClient(secret)
        try:
            with (
                patch.object(client._client, "get", return_value=response),
                self.assertRaises(AlphaVantageRequestError) as raised,
            ):
                client.fetch_daily("AMD")
        finally:
            client.close()

        self.assertNotIn(secret, str(raised.exception))
        self.assertEqual(str(raised.exception), "Alpha Vantage returned HTTP 500")
        self.assertTrue(raised.exception.retryable)


if __name__ == "__main__":
    unittest.main()
