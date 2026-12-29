"""Sequential SEC access and byte-for-byte response archives."""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic, sleep
from typing import Any

import httpx

from stock_intelligence.config import ConfigurationError


def endpoints(cik: str) -> dict[str, str]:
    return {
        "submissions": f"https://data.sec.gov/submissions/CIK{cik}.json",
        "companyfacts": f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json",
    }


@dataclass(frozen=True)
class Archive:
    url: str
    path: Path
    digest: str
    retrieved_at: datetime
    content_type: str

    def json(self) -> dict[str, Any]:
        body = self.path.read_bytes()
        if hashlib.sha256(body).hexdigest() != self.digest:
            raise ValueError("SEC archive checksum mismatch")
        data = json.loads(body, parse_float=Decimal)
        if not isinstance(data, dict):
            raise ValueError("Expected an SEC JSON object")
        return data


class EdgarClient:
    def __init__(self, root: Path, timeout: float) -> None:
        agent = os.getenv("SEC_USER_AGENT", "").strip()
        if (
            not re.fullmatch(r"[ -~]+ [^@\s]+@[^@\s]+\.[^@\s]+", agent)
            or "example.com" in agent.lower()
            or not agent.isascii()
        ):
            raise ConfigurationError("Set SEC_USER_AGENT to an app name and contact email.")
        try:
            rate = float(os.getenv("SEC_REQUESTS_PER_SECOND", "2"))
        except ValueError as exc:
            raise ConfigurationError("Invalid SEC_REQUESTS_PER_SECOND") from exc
        if not 0 < rate <= 10:
            raise ConfigurationError("SEC_REQUESTS_PER_SECOND must be positive and at most 10.")
        self.interval = 1 / rate
        self.ready_at = 0.0
        self.root = root / "sec"
        self.http = httpx.Client(headers={"User-Agent": agent}, timeout=timeout)

    def fetch(self, symbol: str, kind: str, url: str) -> Archive:
        if not url.startswith(("https://data.sec.gov/", "https://www.sec.gov/Archives/")):
            raise ValueError("Unexpected SEC host")
        for attempt in range(3):
            sleep(max(0.0, self.ready_at - monotonic()))
            self.ready_at = monotonic() + self.interval
            try:
                response = self.http.get(url)
            except httpx.TransportError:
                if attempt == 2:
                    raise
                sleep(2**attempt)
                continue
            if response.status_code not in {500, 502, 503, 504} or attempt == 2:
                response.raise_for_status()
                break
            sleep(2**attempt)
        body = response.content
        suffix = ".html" if kind == "primary" else ".json"
        if suffix == ".html" and (
            b"<html" not in body[:8192].lower()
            or b"undeclared automated tool" in body[:8192].lower()
            or b"request rate threshold exceeded" in body[:8192].lower()
        ):
            raise ValueError(f"Invalid SEC document at {url}")
        digest = hashlib.sha256(body).hexdigest()
        folder = self.root / symbol / kind
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (digest + suffix)
        if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            with NamedTemporaryFile(dir=folder, delete=False) as tmp:
                tmp.write(body)
            Path(tmp.name).replace(path)
        return Archive(
            url, path, digest, datetime.now(UTC), response.headers.get("content-type", "")
        )
