"""Replay saved evidence with lessons and compare rule failures. Saves nothing."""

from __future__ import annotations

import argparse
import json
import os
from collections import Counter

from sqlalchemy import Engine

from stock_intelligence.analytics import Row, query
from stock_intelligence.config import Settings
from stock_intelligence.db import create_database_engine
from stock_intelligence.evaluation import Mistake, check, load_context
from stock_intelligence.memory import retrieve
from stock_intelligence.reports import ask, companions, model_options, prepare, render


def failures(engine: Engine, row: Row) -> set[str]:
    return {k for k, v in check(load_context(engine, row)).items() if isinstance(v, Mistake)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=4, help="most recent distinct reports")
    parser.add_argument("--pending", action="store_true", help="also try unapproved lessons")
    args = parser.parse_args()
    statuses = ("verified", "pending") if args.pending else ("verified",)
    engine = create_database_engine(Settings.from_env().database_url)
    rows = query(
        engine,
        """SELECT r.*,s.symbol FROM ai_reports r JOIN company_symbols s USING(company_id)
        JOIN ai_report_runs a ON a.report_id=r.id
        WHERE s.is_primary AND s.valid_to IS NULL AND a.prompt_version='v1'
        UNION ALL
        SELECT r.*,s.symbol FROM ai_reports r JOIN company_symbols s USING(company_id)
        WHERE s.is_primary AND s.valid_to IS NULL
        AND NOT EXISTS (SELECT 1 FROM ai_report_runs WHERE report_id=r.id)
        ORDER BY id DESC LIMIT :n""",
        n=args.limit,
    )
    before: Counter[str] = Counter()
    after: Counter[str] = Counter()
    used = 0
    options = model_options()
    for row in rows:
        base = {k: v for k, v in row["evidence"].items() if k != "selection"}
        extra = companions(engine, row["symbol"], row["created_at"])
        memory = retrieve(engine, row["company_id"], base, set(extra), statuses)
        bundle, memory = prepare(base, extra, memory, options)
        old = failures(engine, row)
        new = old
        if memory["chosen"]:
            used += 1
            selection = json.loads(
                ask(os.getenv("OLLAMA_MODEL", "qwen2.5:3b"), bundle, options, memory)
            )
            changed = dict(
                row,
                evidence=dict(bundle, selection=selection),
                report=render(bundle, selection),
            )
            new = failures(engine, changed)
            print(
                f"Report {row['id']} {row['symbol']}: {row['evidence']['selection']} -> {selection}"
            )
        before.update(old)
        after.update(new)
    print(f"{len(rows)} reports, {used} with lessons applied")
    for rule in sorted(before | after):
        print(f"{rule}: {before[rule]} without lessons, {after[rule]} with")
    print("Reports on the same quarter are not independent, so read small counts with care.")
    engine.dispose()


if __name__ == "__main__":
    main()
