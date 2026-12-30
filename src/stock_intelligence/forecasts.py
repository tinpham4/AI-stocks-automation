"""Experimental forecasts made before a session and scored after it.

These are separate from daily reports and from the backtest. Nothing here trades.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime

import pandas as pd
from sqlalchemy import Engine
from sqlalchemy.dialects.postgresql import insert

from stock_intelligence.analytics import (
    FEATURES,
    MAX_TRAINING,
    MIN_TRAINING,
    Row,
    features,
    prices,
    query,
    ridge,
    training_sample,
)
from stock_intelligence.intelligence_tables import forecast_outcomes, forecasts
from stock_intelligence.market_calendar import (
    expected_price_date,
    next_session,
    session_close,
    session_open,
)

MODEL_VERSION = "ridge-1"
# Fewer scored sessions than this say very little about skill.
ENOUGH = 60


def predict(frame: pd.DataFrame) -> Row | None:
    """Forecast the session after the last stored close. Returns None without enough history."""
    frame = frame.sort_index()
    if not frame.index.is_unique:
        raise ValueError("Duplicate trading dates")
    train = training_sample(frame).iloc[-MAX_TRAINING:]
    inputs = features(frame["close"]).iloc[-1]
    if len(train) < MIN_TRAINING or not all(math.isfinite(v) for v in inputs):
        return None
    return dict(
        predicted_return=ridge(train, inputs),
        features={k: float(inputs[k]) for k in FEATURES},
        trained_through=frame.index[-1],
        training_sessions=len(train),
    )


def create_forecasts(engine: Engine, now: datetime | None = None) -> int:
    """One forecast per company and session. Skips a session that has already opened."""
    now = now or datetime.now(UTC)
    saved = 0
    stale = []
    for company in query(
        engine,
        "SELECT company_id,symbol FROM company_symbols WHERE is_primary AND valid_to IS NULL "
        "ORDER BY symbol",
    ):
        frame = prices(engine, company["symbol"])
        if frame.empty:
            continue
        if frame.index[-1] < expected_price_date(now):
            stale.append(company["symbol"])
            continue
        target = next_session(frame.index[-1])
        result = predict(frame)
        if result is None or now >= session_open(target):
            continue
        with engine.begin() as conn:
            created = conn.scalar(
                insert(forecasts)
                .values(
                    company_id=company["company_id"],
                    target_date=target,
                    model_version=MODEL_VERSION,
                    **result,
                )
                .on_conflict_do_nothing()
                .returning(forecasts.c.id)
            )
        saved += created is not None
    if stale:
        raise ValueError("No forecast from old prices for " + ", ".join(stale))
    return saved


def score_forecasts(engine: Engine) -> int:
    """Score forecasts whose session has closed. A session that never happened is void."""
    waiting = query(
        engine,
        """SELECT f.id,f.target_date,f.predicted_return,p.open,p.close,p.source_retrieved_at,
            EXISTS (SELECT 1 FROM stock_prices l WHERE l.company_id=f.company_id
                AND l.trading_date > f.target_date AND l.provider='alpha_vantage'
                AND NOT l.adjusted AND l.interval='1d') AS passed
        FROM forecasts f LEFT JOIN stock_prices p ON p.company_id=f.company_id
            AND p.trading_date=f.target_date AND p.provider='alpha_vantage'
            AND NOT p.adjusted AND p.interval='1d'
        WHERE NOT EXISTS (SELECT 1 FROM forecast_outcomes o WHERE o.forecast_id=f.id)
        ORDER BY f.id""",
    )
    scored = 0
    for row in waiting:
        values: Row = dict(forecast_id=row["id"], status="void")
        if row["close"] is not None:
            # A price fetched before the close is not the final one.
            if row["source_retrieved_at"] < session_close(row["target_date"]) or not row["open"]:
                continue
            actual = row["close"] / row["open"] - 1
            predicted = row["predicted_return"]
            values = dict(
                forecast_id=row["id"],
                status="scored",
                open=row["open"],
                close=row["close"],
                actual_return=actual,
                error=predicted - actual,
                direction_correct=None if actual == 0 else (predicted > 0) == (actual > 0),
                price_retrieved_at=row["source_retrieved_at"],
            )
        elif not row["passed"]:
            continue
        with engine.begin() as conn:
            conn.execute(insert(forecast_outcomes).values(**values).on_conflict_do_nothing())
        scored += 1
    return scored


def metrics(rows: list[Row]) -> Row:
    """Errors next to those of always predicting no change."""
    if not rows:
        return dict(count=0)
    errors = [float(r["error"]) for r in rows]
    actual = [float(r["actual_return"]) for r in rows]
    directions = [r["direction_correct"] for r in rows if r["direction_correct"] is not None]
    count = len(rows)
    return dict(
        count=count,
        mae=sum(map(abs, errors)) / count,
        rmse=math.sqrt(sum(e * e for e in errors) / count),
        zero_mae=sum(map(abs, actual)) / count,
        zero_rmse=math.sqrt(sum(a * a for a in actual) / count),
        direction=sum(directions) / len(directions) if directions else None,
    )
