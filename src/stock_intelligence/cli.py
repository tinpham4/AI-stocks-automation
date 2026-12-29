"""Command-line entry points for local development and scheduled job runners."""

from __future__ import annotations

import argparse
import logging
import sys

from stock_intelligence.config import ConfigurationError, Settings
from stock_intelligence.db import create_database_engine
from stock_intelligence.ingestion.market_data import SUPPORTED_SYMBOLS
from stock_intelligence.sec_service import ingest_sec
from stock_intelligence.services import ingest_daily_prices


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="stock-intel")
    subparsers = parser.add_subparsers(dest="command", required=True)

    ingest = subparsers.add_parser(
        "ingest-prices", help="Fetch, validate, archive, and upsert daily OHLCV data"
    )
    ingest.add_argument(
        "--symbols",
        nargs="+",
        default=sorted(SUPPORTED_SYMBOLS),
        type=str.upper,
        choices=sorted(SUPPORTED_SYMBOLS),
    )
    ingest.add_argument(
        "--output-size",
        choices=("compact", "full"),
        default=None,
        help="Use compact on a standard free key; full currently requires entitlement",
    )
    sec = subparsers.add_parser("ingest-sec", help="Archive SEC filings and load GAAP facts")
    sec.add_argument(
        "--symbols",
        nargs="+",
        default=sorted(SUPPORTED_SYMBOLS),
        type=str.upper,
        choices=sorted(SUPPORTED_SYMBOLS),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        settings = Settings.from_env(require_alpha_vantage_key=args.command == "ingest-prices")
    except ConfigurationError as error:
        print(f"Configuration error: {error}", file=sys.stderr)
        return 2

    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # httpx logs full request URLs at debug level; Alpha Vantage authenticates
    # in the query string, so keep dependency logs above that threshold.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    if args.command == "ingest-sec":
        engine = create_database_engine(settings.database_url)
        try:
            return 0 if ingest_sec(engine, settings, args.symbols) else 1
        except (ConfigurationError, ValueError) as error:
            logging.error("SEC configuration or data error: %s", error)
            return 2
        finally:
            engine.dispose()

    if args.command == "ingest-prices":
        output_size = args.output_size or settings.alpha_vantage_output_size
        if output_size == "full":
            logging.warning(
                "Alpha Vantage currently reserves full daily history for entitled keys; "
                "the provider may return an entitlement response."
            )
        engine = create_database_engine(settings.database_url)
        try:
            try:
                summary = ingest_daily_prices(
                    engine,
                    settings,
                    symbols=args.symbols,
                    output_size=output_size,
                )
            except Exception as error:
                logging.error("Price ingestion did not complete: %s", error)
                return 1
        finally:
            engine.dispose()
        print(
            f"status={summary.status} symbols={summary.symbols_succeeded}/"
            f"{summary.symbols_requested} rows_seen={summary.records_seen} "
            f"rows_upserted={summary.records_upserted} "
            f"rows_rejected={summary.records_rejected}"
        )
        return 0 if summary.status == "succeeded" else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
