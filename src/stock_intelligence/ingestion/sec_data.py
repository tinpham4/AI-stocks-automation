"""Parse SEC columnar filing lists and issuer-wide US GAAP observations."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import quote

FORMS = ("10-K", "10-Q", "8-K")
FILING_FIELDS = (
    "accessionNumber",
    "form",
    "filingDate",
    "reportDate",
    "acceptanceDateTime",
    "primaryDocument",
    "items",
)
Row = dict[str, Any]


def check_cik(payload: Row, cik: str) -> None:
    if not cik.isdecimal() or len(cik) != 10 or str(payload["cik"]).zfill(10) != cik:
        raise ValueError("SEC response does not match issuer CIK")


def parse_filings(payload: Row, cik: str) -> dict[str, Row]:
    check_cik(payload, cik)
    recent = payload["filings"]["recent"]
    columns = [recent[name] for name in FILING_FIELDS]
    if not all(isinstance(column, list) for column in columns):
        raise ValueError("Unexpected SEC submissions format")
    filings = {}
    for accession, form, filed, end, accepted, document, items in zip(*columns, strict=True):
        if form.removesuffix("/A") not in FORMS:
            continue
        if not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession) or accession in filings:
            raise ValueError("Invalid or duplicate accession number")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+\.html?", document, re.I):
            raise ValueError(f"Invalid primary document for {accession}")
        timestamp = datetime.fromisoformat(accepted) if accepted else None
        if timestamp and not timestamp.tzinfo:
            raise ValueError(f"Missing time zone for {accession}")
        folder = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}"
        filings[accession] = {
            "accession_number": accession,
            "form_type": form,
            "filing_date": date.fromisoformat(filed),
            "report_date": date.fromisoformat(end) if end else None,
            "accepted_at": timestamp,
            "primary_document": document,
            "filing_url": f"{folder}/{quote(document)}",
            "items": items or "",
        }
    if not filings:
        raise ValueError("No supported SEC filings found")
    return filings


def period_type(start: date | None, end: date, report: date | None, fp: str | None) -> str:
    """Recognize standard week-based durations. Leave ambiguous intervals unclassified."""
    if start is None:
        return "instant"
    days = (end - start).days + 1
    if days <= 0:
        raise ValueError("Reversed XBRL period")
    if days in (91, 98):
        return "quarter"
    if days in (364, 371):
        return "annual"
    if end == report and (
        (fp == "Q2" and days in (182, 189)) or (fp == "Q3" and days in (273, 280))
    ):
        return "YTD"
    return "other"


def parse_facts(payload: Row, cik: str, filings: dict[str, Row]) -> Iterator[Row]:
    check_cik(payload, cik)
    for concept, definition in payload["facts"]["us-gaap"].items():
        for unit, observations in definition["units"].items():
            for item in observations:
                accession = item["accn"]
                if accession not in filings:
                    continue
                filing = filings[accession]
                if (
                    item["form"] != filing["form_type"]
                    or date.fromisoformat(item["filed"]) != filing["filing_date"]
                ):
                    raise ValueError(f"Filing metadata mismatch for {accession}")
                start = date.fromisoformat(item["start"]) if "start" in item else None
                end = date.fromisoformat(item["end"])
                value = Decimal(str(item["val"]))
                if not value.is_finite():
                    raise ValueError(f"Non-finite {concept} in {accession}")
                fp = item.get("fp")
                # Frame may move to a later comparative filing when the SEC refreshes.
                identity = [
                    cik,
                    accession,
                    "us-gaap",
                    concept,
                    unit,
                    item.get("start"),
                    item["end"],
                    item.get("fy"),
                    fp,
                    format(value, "f"),
                ]
                yield {
                    "fact_key": hashlib.sha256(json.dumps(identity).encode()).hexdigest(),
                    "accession_number": accession,
                    "taxonomy": "us-gaap",
                    "concept": concept,
                    "label": definition.get("label"),
                    "value": value,
                    "unit": unit,
                    "currency": "USD" if unit.split("/")[0] == "USD" else None,
                    "period_start": start,
                    "period_end": end,
                    "period_type": period_type(start, end, filing["report_date"], fp),
                    "filing_fiscal_year": item.get("fy"),
                    "filing_fiscal_period": fp,
                    "frame": item.get("frame"),
                }
