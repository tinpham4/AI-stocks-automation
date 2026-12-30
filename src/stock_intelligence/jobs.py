"""Fixed, authenticated job endpoints used by local n8n workflows."""

from __future__ import annotations

import argparse
import hmac
import json
import logging
import os
import subprocess
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

from sqlalchemy import Engine, text, update
from sqlalchemy.dialects.postgresql import insert

from stock_intelligence.analytics import prices, query
from stock_intelligence.config import Settings
from stock_intelligence.db import create_database_engine
from stock_intelligence.evaluation import evaluate_all
from stock_intelligence.forecasts import create_forecasts, score_forecasts
from stock_intelligence.intelligence_tables import alerts
from stock_intelligence.memory import propose
from stock_intelligence.models import IngestionRun
from stock_intelligence.reports import generate
from stock_intelligence.sec_service import ingest_sec
from stock_intelligence.services import ingest_daily_prices
from stock_intelligence.sources import collect_documents, import_news

JOBS = ("filings", "news", "prices", "reports", "learning")
SYMBOLS = ["AMD", "NVDA"]


def notify(engine: Engine, category: str, key: str, message: str) -> None:
    if category not in os.getenv("ALERT_TYPES", "report,earnings,filing,move,news").split(","):
        return
    with engine.begin() as conn:
        created = conn.scalar(
            insert(alerts)
            .values(category=category, event_key=category + ":" + key, message=message)
            .on_conflict_do_nothing()
            .returning(alerts.c.id)
        )
    if created and os.getenv("MAC_NOTIFICATIONS") == "1":
        subprocess.run(
            [
                "osascript",
                "-e",
                "on run argv",
                "-e",
                'display notification (item 1 of argv) with title "Stock intelligence"',
                "-e",
                "end run",
                message,
            ],
            timeout=10,
            check=False,
        )


def execute(engine: Engine, settings: Settings, job: str) -> int:
    if job == "prices":
        summary = ingest_daily_prices(engine, settings, symbols=SYMBOLS, output_size="compact")
        if summary.status != "succeeded":
            raise ValueError("Incomplete market data. See ingestion_errors.")
        for symbol in SYMBOLS:
            df = prices(engine, symbol)
            change = df.iloc[-1]["change"]
            if abs(change) >= float(os.getenv("ALERT_MOVE_PERCENT", "5")):
                notify(
                    engine,
                    "move",
                    symbol + str(df.index[-1]),
                    f"{symbol} closed {change:+.2f}% on {df.index[-1]} (unadjusted).",
                )
        return summary.records_upserted
    if job == "filings":
        if not ingest_sec(engine, settings, SYMBOLS):
            raise ValueError("Incomplete SEC sync. See ingestion_errors.")
        for r in query(
            engine,
            """SELECT symbol,accession_number,form_type,items,filing_date
            FROM sec_filings JOIN company_symbols USING(company_id)
            WHERE discovered_at >= now()-interval '2 days' AND filing_date>=CURRENT_DATE-7""",
        ):
            kind = "earnings" if "2.02" in r["items"] else "filing"
            notify(
                engine,
                kind,
                r["accession_number"],
                f"{r['symbol']} filed {r['form_type']} on {r['filing_date']}.",
            )
        return collect_documents(engine, settings)
    if job == "news":
        count = import_news(engine, settings)
        for item in query(
            engine,
            """SELECT id,title FROM news_articles
            WHERE published_at BETWEEN now()-interval '48 hours' AND now()
            AND title ~* '(acquisition|merger|earnings|financial results|leadership|guidance)'""",
        ):
            notify(engine, "news", str(item["id"]), item["title"])
        return count
    if job == "learning":
        return learn(engine)
    if job != "reports":
        raise ValueError("Unknown job")
    saved = 0
    failed = []
    for symbol in SYMBOLS:
        try:
            saved += generate(engine, symbol)
        except Exception as exc:
            # The attempt is already recorded. Let the other company continue.
            logging.error("%s report failed: %s", symbol, type(exc).__name__)
            failed.append(symbol)
            continue
        row = query(
            engine,
            """SELECT report,report_date FROM ai_reports
             JOIN company_symbols USING(company_id) WHERE symbol=:s
             ORDER BY created_at DESC LIMIT 1""",
            s=symbol,
        )[0]
        notify(
            engine,
            "report",
            symbol + str(row["report_date"]),
            f"{symbol} · {row['report']['summary']}",
        )
    if failed:
        raise RuntimeError("Report failed for " + ", ".join(failed) + ". See ai_report_runs.")
    return saved


def learn(engine: Engine) -> int:
    """Each step runs even if an earlier one failed. The job still reports the failure."""
    done = 0
    failed = []
    for step in (evaluate_all, propose, score_forecasts, create_forecasts):
        try:
            done += step(engine)
        except Exception as exc:
            logging.error("%s failed: %s", step.__name__, type(exc).__name__)
            failed.append(step.__name__)
    if failed:
        raise RuntimeError("Learning steps failed: " + ", ".join(failed))
    return done


def run_job(engine: Engine, settings: Settings, job: str) -> int:
    with engine.connect() as lock:
        if not lock.scalar(text("SELECT pg_try_advisory_lock(441022)")):
            raise RuntimeError("A job is already running")
        try:
            with engine.begin() as conn:
                run_id = conn.scalar(
                    insert(IngestionRun)
                    .values(pipeline_name=job, provider="local", status="running")
                    .returning(IngestionRun.id)
                )
            error = None
            count = 0
            try:
                count = execute(engine, settings, job)
                return count
            except Exception as exc:
                error = type(exc).__name__
                raise
            finally:
                with engine.begin() as conn:
                    conn.execute(
                        update(IngestionRun)
                        .where(IngestionRun.id == run_id)
                        .values(
                            status="failed" if error else "succeeded",
                            finished_at=datetime.now(UTC),
                            records_seen=count,
                            records_upserted=count,
                            error_summary=error,
                        )
                    )
        finally:
            lock.execute(text("SELECT pg_advisory_unlock(441022)"))


def serve(engine: Engine, settings: Settings) -> None:
    token = os.environ["RUNNER_TOKEN"]
    if len(token) < 32:
        raise ValueError("Run automation/install.py first")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200 if self.path == "/health" else 404)
            self.end_headers()

        def do_POST(self) -> None:
            if not hmac.compare_digest(
                self.headers.get("X-Stock-Token", "").encode(), token.encode()
            ):
                self.send_error(403)
                return
            if self.path not in ["/jobs/" + job for job in JOBS]:
                self.send_error(404)
                return
            job = self.path.split("/")[-1]
            try:
                result = run_job(engine, settings, job)
            except Exception as exc:
                logging.error("%s failed: %s", job, type(exc).__name__)
                self.send_error(500, "Job failed. Check ingestion_runs.")
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(
                json.dumps({"job": job, "status": "succeeded", "records": result}).encode()
            )

    with HTTPServer(("127.0.0.1", 8765), Handler) as server:
        server.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("job", choices=[*JOBS, "serve"])
    args = parser.parse_args()
    settings = Settings.from_env()
    engine = create_database_engine(settings.database_url)
    try:
        if args.job == "serve":
            serve(engine, settings)
        else:
            print(args.job, run_job(engine, settings, args.job))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
