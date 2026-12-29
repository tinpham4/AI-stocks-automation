"""Company feeds, optional provider sentiment, and earnings archives."""

from __future__ import annotations

import hashlib
import io
import logging
import os
import re
from datetime import UTC, datetime
from decimal import Decimal
from email.utils import parsedate_to_datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urljoin, urlsplit
from xml.etree.ElementTree import Element

import httpx
from bs4 import BeautifulSoup
from defusedxml.ElementTree import fromstring  # type: ignore[import-untyped]
from pypdf import PdfReader
from sqlalchemy import Engine, select
from sqlalchemy.dialects.postgresql import insert

from stock_intelligence.analytics import Row, query
from stock_intelligence.config import Settings
from stock_intelligence.ingestion.edgar import EdgarClient
from stock_intelligence.intelligence_tables import documents, mentions, news, tables

FEEDS = {
    "AMD": "https://ir.amd.com/news-events/press-releases/rss",
    "NVDA": "https://nvidianews.nvidia.com/releases.xml",
}
AMD_RESULTS = "https://ir.amd.com/financial-information/financial-results"
NVDA_CDN = "https://s201.q4cdn.com/141608511/files/"


def parse_feed(body: bytes, symbol: str) -> list[Row]:
    root: Element = fromstring(body)
    rows = []
    for item in root.findall("./channel/item"):
        title = (item.findtext("title") or "").strip()
        url = (item.findtext("link") or "").strip()
        stamp = parsedate_to_datetime(item.findtext("pubDate") or "")
        if not title or not url.startswith("https://") or not stamp.tzinfo:
            raise ValueError(f"Invalid {symbol} release")
        rows.append(
            dict(
                symbol=symbol,
                url=url,
                title=title,
                published_at=stamp,
                publisher=symbol + " Investor Relations",
                provider="issuer",
            )
        )
    if not rows:
        raise ValueError(f"No releases for {symbol}")
    return rows


def av_news(payload: Row, symbol: str) -> list[Row]:
    if "feed" not in payload:
        raise ValueError("Alpha Vantage news unavailable. Check quota or entitlement.")
    rows = []
    for item in payload["feed"]:
        for mention in item["ticker_sentiment"]:
            if mention["ticker"] != symbol or not item["url"].startswith("https://"):
                continue
            score = Decimal(mention["ticker_sentiment_score"])
            relevance = Decimal(mention["relevance_score"])
            if not -1 <= score <= 1 or not 0 <= relevance <= 1:
                raise ValueError("Invalid provider scores")
            rows.append(
                dict(
                    symbol=symbol,
                    provider="alpha_vantage",
                    title=item["title"],
                    publisher=item["source"],
                    url=item["url"],
                    sentiment=score,
                    relevance=relevance,
                    published_at=datetime.strptime(item["time_published"], "%Y%m%dT%H%M%S").replace(
                        tzinfo=UTC
                    ),
                )
            )
    return rows


def save_news(engine: Engine, rows: list[Row]) -> int:
    ids = {
        r["symbol"]: r["company_id"]
        for r in query(
            engine,
            "SELECT symbol,company_id FROM company_symbols WHERE valid_to IS NULL AND is_primary",
        )
    }
    count = 0
    with engine.begin() as conn:
        for r in rows:
            url = r["url"].split("#")[0]
            article = insert(news).values(
                url=url, title=r["title"], published_at=r["published_at"], publisher=r["publisher"]
            )
            article_id = conn.scalar(article.on_conflict_do_nothing().returning(news.c.id))
            if article_id is None:
                article_id = conn.scalar(select(news.c.id).where(news.c.url == url))
            else:
                count += 1
            association = insert(mentions).values(
                article_id=article_id,
                company_id=ids[r["symbol"]],
                provider=r["provider"],
                sentiment=r.get("sentiment"),
                relevance=r.get("relevance"),
            )
            conn.execute(
                association.on_conflict_do_update(
                    index_elements=["article_id", "company_id", "provider"],
                    set_={
                        "sentiment": association.excluded.sentiment,
                        "relevance": association.excluded.relevance,
                    },
                )
            )
    return count


def import_news(engine: Engine, settings: Settings) -> int:
    with httpx.Client(timeout=settings.http_timeout_seconds) as client:
        total = 0
        for symbol, url in FEEDS.items():
            body = client.get(url).raise_for_status().content
            total += save_news(engine, parse_feed(body, symbol))
        if os.getenv("ENABLE_AV_NEWS") == "1":
            from stock_intelligence.ingestion.alpha_vantage import reserve_call

            if not settings.alpha_vantage_api_key:
                raise ValueError("Alpha Vantage key required for sentiment")
            for symbol in FEEDS:
                reserve_call(engine, "news")
                try:
                    result = client.get(
                        "https://www.alphavantage.co/query",
                        params={
                            "function": "NEWS_SENTIMENT",
                            "tickers": symbol,
                            "limit": 30,
                            "apikey": settings.alpha_vantage_api_key,
                        },
                    )
                    result.raise_for_status()
                except httpx.HTTPError:
                    raise ValueError("Alpha Vantage news request failed") from None
                total += save_news(engine, av_news(result.json(), symbol))
    return total


def exhibits(body: bytes, base: str) -> dict[str, str]:
    links = {}
    for a in BeautifulSoup(body, "html.parser").select("a[href]"):
        href = str(a["href"])
        if not re.fullmatch(r"[\w.-]+\.html?", href, re.I):
            continue
        title = a.get_text(" ", strip=True).lower()
        for prefix, kind in [
            ("press release", "Earnings release"),
            ("cfo commentary", "CFO commentary"),
            ("supplemental", "Supplemental financials"),
        ]:
            if prefix in title:
                links[kind] = urljoin(base, href)
    if "Earnings release" not in links:
        raise ValueError("Earnings exhibit link missing")
    return links


def extract_html(body: bytes) -> tuple[Row, list[Row]]:
    soup = BeautifulSoup(body, "html.parser")
    for node in soup.select("script,style"):
        node.decompose()
    paragraphs = [
        " ".join(p.stripped_strings)
        for p in soup.find_all(["p", "div", "li"])
        if not p.find(["div", "p", "li", "table"]) and not p.find_parent("table")
    ]
    guidance = []
    for i, paragraph in enumerate(paragraphs):
        if re.fullmatch(r"(current )?outlook", paragraph, re.I):
            guidance = list(dict.fromkeys(p for p in paragraphs[i : i + 10] if p))[
                : 4 if paragraph.lower() == "current outlook" else 8
            ]
            break
    segments = [
        p
        for p in paragraphs
        if re.search(
            r"(data center|client and gaming|embedded|compute & networking|graphics)", p, re.I
        )
        and re.search(r"(revenue|million|billion)", p, re.I)
        and len(p) < 900
    ]
    extracted: list[Row] = []
    for table in soup.find_all("table"):
        rows = []
        for tr in table.find_all("tr"):
            cells = [
                c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"], recursive=False)
            ]
            if any(cells):
                rows.append(cells)
        if len(rows) > 1 and len(extracted) < 80:
            # The original HTML retains merged spans, styles, headings and footnote anchors.
            extracted.append({"html": str(table), "rows": rows})
    return {"guidance": guidance, "segments": segments[:10]}, extracted


def supplements(client: httpx.Client, symbol: str, fy: int, q: int) -> dict[str, str]:
    if symbol == "NVDA":
        # These CDN paths are candidates. Check the cover before associating a PDF.
        yy = str(fy)[-2:]
        return {
            "Transcript": NVDA_CDN + f"content_files/NVDA-{q}Q{yy}-Earnings-Transcript.pdf",
            "Presentation": NVDA_CDN
            + f"doc_financials/{fy}/Q{q}{yy}/NVDA-F{q}Q{yy}-Quarterly-Presentation.pdf",
        }
    page = BeautifulSoup(client.get(AMD_RESULTS).raise_for_status().content, "html.parser")
    links: dict[str, str] = {}
    for a in page.select("a[aria-label]"):
        href = str(a.get("href", ""))
        if f"Q{q} {fy}" not in str(a["aria-label"]) or not href.startswith(
            "https://d1io3yog0oux5.cloudfront.net/"
        ):
            continue
        for path, kind in [
            ("webcast_transcript", "Transcript"),
            ("presentation", "Presentation"),
            ("financial_tables_xlsx", "Financial tables"),
        ]:
            if "/" + path + "/" in href:
                links.setdefault(kind, href)
    return links


def store_document(
    engine: Engine,
    accession: str,
    kind: str,
    url: str,
    path: Path,
    sections: Row,
    grids: list[Row],
    parser: str = "html",
) -> None:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with engine.begin() as conn:
        doc_id = conn.scalar(
            insert(documents)
            .values(
                accession=accession,
                kind=kind,
                url=url,
                sha256=digest,
                path=str(path),
                sections=sections,
            )
            .on_conflict_do_nothing()
            .returning(documents.c.id)
        )
        if doc_id is None:
            doc_id = conn.scalar(
                select(documents.c.id).where(
                    documents.c.accession == accession,
                    documents.c.url == url,
                    documents.c.sha256 == digest,
                )
            )
        for i, grid in enumerate(grids):
            conn.execute(
                insert(tables)
                .values(
                    document_id=doc_id,
                    ordinal=i,
                    markdown=grid.get("markdown") or markdown(grid["rows"]),
                    structure=grid,
                    parser=parser,
                )
                .on_conflict_do_nothing()
            )


def markdown(rows: list[list[str]]) -> str:
    width = max(map(len, rows))
    lines = []
    for i, row in enumerate(rows):
        cells = [str(value).replace("|", r"\|").replace("\n", " ") for value in row]
        lines.append("| " + " | ".join(cells + [""] * (width - len(cells))) + " |")
        if i == 0:
            lines.append("|" + "---|" * width)
    return "\n".join(lines)


def collect_documents(engine: Engine, settings: Settings) -> int:
    from stock_intelligence.analytics import statements

    sec = EdgarClient(settings.raw_data_dir, settings.http_timeout_seconds)
    count = 0
    with sec.http, httpx.Client(timeout=40) as client:
        for symbol in FEEDS:
            filing = query(
                engine,
                """SELECT accession_number,filing_url,storage_path,filing_date
               FROM sec_filings f JOIN company_symbols USING(company_id)
               JOIN raw_payloads p ON f.primary_payload_id=p.id
               WHERE symbol=:s AND f.form_type='8-K' AND f.items LIKE '%2.02%'
               ORDER BY filing_date DESC LIMIT 1""",
                s=symbol,
            )[0]
            accession = filing["accession_number"]
            links = exhibits(Path(filing["storage_path"]).read_bytes(), filing["filing_url"])
            last = statements(engine, symbol)[0]
            if 0 <= (filing["filing_date"] - last["end"]).days <= 90:
                links.update(supplements(client, symbol, last["fy"], last["q"]))
            for kind, url in links.items():
                saved = query(
                    engine,
                    "SELECT path,sha256 FROM source_documents WHERE accession=:a AND url=:url",
                    a=accession,
                    url=url,
                )
                if any(
                    Path(r["path"]).exists()
                    and hashlib.sha256(Path(r["path"]).read_bytes()).hexdigest() == r["sha256"]
                    for r in saved
                ):
                    continue
                sections: Row = {}
                grids: list[Row] = []
                if url.startswith("https://www.sec.gov/Archives/"):
                    path = sec.fetch(symbol, "primary", url).path
                    sections, grids = extract_html(path.read_bytes())
                else:
                    response = client.get(url)
                    if symbol == "NVDA" and response.status_code in (403, 404):
                        logging.warning("Optional %s unavailable at %s", kind, url)
                        continue
                    body = response.raise_for_status().content
                    suffix = Path(urlsplit(url).path).suffix.lower()
                    if suffix == ".pdf" and body.startswith(b"%PDF"):
                        reader = PdfReader(io.BytesIO(body))
                        if symbol == "NVDA":
                            fy, q = last["fy"], last["q"]
                            pattern = rf"\bQ{q}\s*(?:FY\s*)?(?:{fy}|{fy % 100:02d})\b"
                            if not re.search(pattern, reader.pages[0].extract_text(), re.I):
                                raise ValueError("NVIDIA PDF fiscal period not confirmed")
                        sections = {"pages": len(reader.pages)}
                        if kind == "Transcript":
                            sections["transcript"] = [
                                page.extract_text().replace("\x00", "") for page in reader.pages
                            ]
                    elif suffix != ".xlsx" or not body.startswith(b"PK"):
                        raise ValueError("Unexpected IR file")
                    folder = settings.raw_data_dir / "ir" / symbol
                    folder.mkdir(parents=True, exist_ok=True)
                    path = folder / (hashlib.sha256(body).hexdigest() + suffix)
                    with NamedTemporaryFile(dir=folder, delete=False) as tmp:
                        tmp.write(body)
                    Path(tmp.name).replace(path)
                store_document(engine, accession, kind, url, path, sections, grids)
                count += 1
    return count
