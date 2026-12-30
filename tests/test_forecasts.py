"""Forecasts use only the past, are timed by the database and are scored once."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from stock_intelligence import forecasts, jobs
from stock_intelligence.analytics import backtest, query
from stock_intelligence.forecasts import create_forecasts, metrics, predict, score_forecasts
from stock_intelligence.market_calendar import (
    expected_price_date,
    is_session,
    next_session,
    session_close,
)


def frame(count=100, last=date(2026, 12, 29)):
    days = []
    while len(days) < count:
        if is_session(last):
            days.append(last)
        last -= timedelta(days=1)
    x = np.arange(count)
    close = 100 + x + 3 * np.sin(x)
    return pd.DataFrame({"open": close - np.cos(x), "close": close}, index=days[::-1])


def test_live_forecast_equals_the_backtest_and_ignores_the_future():
    prices = frame()
    expected = backtest(prices).forecast
    for i in (60, 80, 98):
        past = predict(prices.iloc[: i + 1])
        assert past["predicted_return"] == pytest.approx(expected.loc[prices.index[i + 1]])
        assert past["trained_through"] == prices.index[i]
    changed = prices.copy()
    changed.iloc[81:] *= 5
    assert predict(changed.iloc[:81]) == predict(prices.iloc[:81])
    assert predict(prices.iloc[:45]) is None


def test_sessions_skip_weekends_and_holidays():
    assert next_session(date(2026, 12, 31)) == date(2027, 1, 4)
    assert next_session(date(2026, 12, 24)) == date(2026, 12, 28)


def test_metrics_against_a_zero_forecast():
    rows = [
        dict(error=Decimal("0.01"), actual_return=Decimal("0.02"), direction_correct=True),
        dict(error=Decimal("-0.03"), actual_return=Decimal("0"), direction_correct=None),
        dict(error=Decimal("0.02"), actual_return=Decimal("-0.01"), direction_correct=False),
    ]
    result = metrics(rows)
    assert result["mae"] == pytest.approx(0.02)
    assert result["rmse"] == pytest.approx((0.0014 / 3) ** 0.5)
    assert result["zero_mae"] == pytest.approx(0.01)
    assert result["zero_rmse"] == pytest.approx((0.0005 / 3) ** 0.5)
    assert result["direction"] == 0.5
    assert metrics([]) == {"count": 0}


def test_learning_steps_run_independently(monkeypatch):
    seen = []

    def broken(_):
        raise ValueError

    def fine(_):
        seen.append(1)
        return 1

    fine.__name__ = "fine"
    monkeypatch.setattr(jobs, "evaluate_all", broken)
    for name in ("propose", "score_forecasts", "create_forecasts"):
        monkeypatch.setattr(jobs, name, fine)
    with pytest.raises(RuntimeError, match="broken"):
        jobs.learn(None)
    assert len(seen) == 3


@pytest.fixture
def companies(engine):
    """Each test gets its own companies and removes them afterwards."""
    with engine.begin() as conn:
        ids = [
            conn.scalar(
                text("INSERT INTO companies (cik,legal_name) VALUES (:c,'Test') RETURNING id"),
                dict(c=f"99999{i:05}"),
            )
            for i in range(2)
        ]
    yield ids
    with engine.begin() as conn:
        for statement in (
            "DELETE FROM forecast_outcomes WHERE forecast_id IN "
            "(SELECT id FROM forecasts WHERE company_id=ANY(:i))",
            "DELETE FROM forecasts WHERE company_id=ANY(:i)",
            "DELETE FROM stock_prices WHERE company_id=ANY(:i)",
            "DELETE FROM companies WHERE id=ANY(:i)",
        ):
            conn.execute(text(statement), dict(i=ids))


def store(engine, company, day, open_, close, retrieved):
    with engine.begin() as conn:
        conn.execute(
            text("""INSERT INTO stock_prices (company_id,trading_date,open,high,low,close,volume,
            provider,source_retrieved_at) VALUES (:c,:d,:o,greatest(:o,:p),least(:o,:p),:p,1,
            'alpha_vantage',:r)"""),
            dict(c=company, d=day, o=Decimal(open_), p=Decimal(close), r=retrieved),
        )


def plant(engine, company, target, predicted):
    """The owner may backdate a row to set up a finished session."""
    with engine.begin() as conn:
        return conn.scalar(
            text("""INSERT INTO forecasts (company_id,target_date,model_version,predicted_return,
            features,trained_through,training_sessions,created_at)
            VALUES (:c,:t,'test',:p,'{}',CAST(:t AS date)-1,40,CAST(:t AS date)-1)
            RETURNING id"""),
            dict(c=company, t=target, p=predicted),
        )


def test_outcomes_wait_for_the_close_and_are_scored_once(engine, ingest, companies):
    early, holiday = companies
    day = date(2026, 12, 22)
    waiting = plant(engine, early, day, Decimal("0.01"))
    missing = plant(engine, holiday, day, Decimal("0.01"))
    store(engine, early, day, "100", "98", session_close(day) - timedelta(hours=2))
    assert score_forecasts(ingest) == 0

    with engine.begin() as conn:
        conn.execute(
            text("UPDATE stock_prices SET source_retrieved_at=:r WHERE company_id=:c"),
            dict(r=session_close(day) + timedelta(hours=1), c=early),
        )
    store(engine, holiday, date(2026, 12, 23), "100", "98", datetime.now(UTC))
    assert score_forecasts(ingest) == 2
    rows = {r["forecast_id"]: r for r in query(engine, "SELECT * FROM forecast_outcomes")}
    assert rows[missing]["status"] == "void" and rows[missing]["error"] is None
    assert rows[waiting]["actual_return"] == Decimal("-0.02")
    assert rows[waiting]["error"] == Decimal("0.03")
    assert rows[waiting]["direction_correct"] is False
    assert score_forecasts(ingest) == 0


def test_forecast_is_saved_once_and_only_before_the_open(engine, ingest, monkeypatch):
    now = datetime.now(UTC)
    last = expected_price_date(now)
    monkeypatch.setattr(forecasts, "prices", lambda *_: frame(last=last))
    target = next_session(last)
    late = datetime(target.year, target.month, target.day, 20, tzinfo=UTC)
    monkeypatch.setattr(forecasts, "expected_price_date", lambda _: last)
    assert create_forecasts(ingest, late) == 0
    if now >= forecasts.session_open(target):
        pytest.skip("the target session is already open")
    assert create_forecasts(ingest) == 2
    assert create_forecasts(ingest) == 0
    saved = query(engine, "SELECT * FROM forecasts WHERE model_version='ridge-1'")
    assert {r["target_date"] for r in saved} == {target}
    assert set(saved[0]["features"]) == {"lag", "week", "risk"}

    monkeypatch.setattr(forecasts, "expected_price_date", lambda _: target)
    with pytest.raises(ValueError, match="old prices"):
        create_forecasts(ingest)


def test_database_refuses_late_or_backdated_forecasts(engine, ingest):
    company = query(engine, "SELECT id FROM companies ORDER BY id LIMIT 1")[0]["id"]
    columns = (
        "company_id,target_date,model_version,predicted_return,features,"
        "trained_through,training_sessions"
    )
    values = f"{company},'2026-12-01','late',0,'{{}}','2026-11-30',40"
    with pytest.raises(IntegrityError, match="before_open"), ingest.begin() as conn:
        conn.execute(text(f"INSERT INTO forecasts ({columns}) VALUES ({values})"))
    with pytest.raises(ProgrammingError, match="permission denied"), ingest.begin() as conn:
        conn.execute(
            text(f"INSERT INTO forecasts ({columns},created_at) VALUES ({values},'2026-11-30')")
        )
    with pytest.raises(ProgrammingError, match="permission denied"), ingest.begin() as conn:
        conn.execute(text("UPDATE forecasts SET predicted_return=0"))
