from __future__ import annotations

import os
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

from stock_intelligence.config import ConfigurationError
from stock_intelligence.ingestion.edgar import EdgarClient
from stock_intelligence.ingestion.sec_data import parse_facts, parse_filings, period_type

CIK = "0001045810"
ACCESSION = "0001045810-26-000101"


def submissions():
    return {
        "cik": CIK,
        "filings": {
            "recent": {
                "accessionNumber": [ACCESSION],
                "form": ["10-Q"],
                "filingDate": ["2026-12-09"],
                "reportDate": ["2026-10-25"],
                "acceptanceDateTime": ["2026-12-09T18:00:00Z"],
                "primaryDocument": ["nvda-20261025.htm"],
                "items": [""],
            }
        },
    }


def test_issuer_periods_and_amendments():
    filings = parse_filings(submissions(), CIK)
    assert "/1045810/000104581026000101/nvda-20261025.htm" in filings[ACCESSION]["filing_url"]
    amendment = "0001045810-26-000102"
    filings[amendment] = dict(filings[ACCESSION], accession_number=amendment, form_type="10-Q/A")
    fact = {
        "accn": ACCESSION,
        "form": "10-Q",
        "fy": 2027,
        "fp": "Q3",
        "filed": "2026-12-09",
        "val": Decimal("2.35"),
        "start": "2026-07-27",
        "end": "2026-10-25",
    }
    items = [
        fact,
        dict(fact, start="2026-01-26"),
        dict(fact, form="10-Q/A", accn=amendment),
        dict(fact, frame="CY2026Q3"),
        dict(fact, accn="out-of-scope"),
    ]
    payload = {
        "cik": 1045810,
        "facts": {"us-gaap": {"EarningsPerShareDiluted": {"units": {"USD/shares": items}}}},
    }
    quarter, ytd, revised, reframed = parse_facts(payload, CIK, filings)
    assert quarter["filing_fiscal_year"] == 2027
    assert quarter["period_type"] == "quarter"
    assert quarter["value"] == Decimal("2.35")
    assert quarter["currency"] == "USD"
    assert ytd["period_type"] == "YTD"
    assert len({row["fact_key"] for row in [quarter, ytd, revised]}) == 3
    assert reframed["fact_key"] == quarter["fact_key"]
    fact["val"] = "NaN"
    with pytest.raises(ValueError, match="Non-finite"):
        list(parse_facts(payload, CIK, filings))


def test_comparative_and_fifty_three_week_periods():
    end = date(2026, 10, 25)
    assert period_type(None, end, end, "Q3") == "instant"
    assert period_type(date(2026, 1, 26), end, date(2027, 10, 31), "Q3") == "other"
    assert period_type(date(2025, 10, 20), end, end, "FY") == "annual"
    with pytest.raises(ValueError, match="Reversed"):
        period_type(date(2027, 1, 1), end, end, "Q3")


def test_misaligned_submissions_or_wrong_company():
    data = submissions()
    with pytest.raises(ValueError, match="CIK"):
        parse_filings(data, "0000002488")
    data["filings"]["recent"]["reportDate"].clear()
    with pytest.raises(ValueError):
        parse_filings(data, CIK)


def test_no_placeholder_contact(monkeypatch):
    monkeypatch.setenv("SEC_USER_AGENT", "Test your-email@example.com")
    with pytest.raises(ConfigurationError):
        EdgarClient(Path("."), 1)


def test_sec_archive_and_rate_limit(tmp_path):
    url = "https://data.sec.gov/submissions/CIK0001045810.json"
    request = httpx.Request("GET", url)
    ok = httpx.Response(200, request=request, content=b'{"val": 1.0090}')
    blocked = httpx.Response(429, request=request)
    with patch.dict(
        os.environ, {"SEC_USER_AGENT": "Test contact@project.test", "SEC_REQUESTS_PER_SECOND": "2"}
    ):
        client = EdgarClient(tmp_path, 1)
    with (
        client.http,
        patch.object(client.http, "get", side_effect=[ok, blocked]) as get,
        patch("stock_intelligence.ingestion.edgar.sleep") as sleep,
        patch("stock_intelligence.ingestion.edgar.monotonic", side_effect=[0, 0, 0.1, 0.5]),
    ):
        archive = client.fetch("NVDA", "submissions", url)
        assert archive.path.read_bytes() == ok.content
        assert archive.json()["val"] == Decimal("1.0090")
        with pytest.raises(httpx.HTTPStatusError):
            client.fetch("NVDA", "submissions", url)
        sleep.assert_called_with(0.4)
        assert get.call_count == 2
