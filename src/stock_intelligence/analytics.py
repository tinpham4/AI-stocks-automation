"""Financial calculations shared by the report job and dashboard."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import Engine, text

Row = dict[str, Any]
METRICS = {
    "Revenues": "Revenue",
    "RevenueFromContractWithCustomerExcludingAssessedTax": "Revenue",
    "SalesRevenueNet": "Revenue",
    "GrossProfit": "Gross profit",
    "OperatingIncomeLoss": "Operating income",
    "NetIncomeLoss": "Net income",
    "Assets": "Assets",
    "Liabilities": "Liabilities",
    "AssetsCurrent": "Current assets",
    "LiabilitiesCurrent": "Current liabilities",
    "CashAndCashEquivalentsAtCarryingValue": "Cash",
    "NetCashProvidedByUsedInOperatingActivities": "Operating cash flow",
    "EarningsPerShareDiluted": "Diluted EPS",
}
INSTANT = {"Assets", "Liabilities", "Cash", "Current assets", "Current liabilities"}


def query(engine: Engine, sql: str, **params: Any) -> list[Row]:
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(text(sql), params).mappings()]


def prices(engine: Engine, symbol: str) -> pd.DataFrame:
    data = query(
        engine,
        """
        SELECT trading_date,open,high,low,close,volume,source_retrieved_at
        FROM stock_prices JOIN company_symbols USING(company_id)
        WHERE symbol=:symbol AND is_primary AND valid_to IS NULL
        AND provider='alpha_vantage' AND NOT adjusted AND interval='1d'
        ORDER BY trading_date
    """,
        symbol=symbol,
    )
    if not data:
        return pd.DataFrame()
    frame = pd.DataFrame.from_records(data, coerce_float=True).set_index("trading_date")
    return indicators(frame)


def indicators(frame: pd.DataFrame) -> pd.DataFrame:
    df = frame.sort_index().copy()
    close = df["close"]
    df["change"] = close.pct_change(fill_method=None) * 100
    df["ma20"] = close.rolling(20).mean()
    df["ma50"] = close.rolling(50).mean()
    df["volatility"] = df["change"].rolling(20).std() * np.sqrt(252)
    return df.replace([np.inf, -np.inf], np.nan)


def statements(engine: Engine, symbol: str, known_at: datetime | None = None) -> list[Row]:
    """Quarterly statements. known_at limits them to facts stored by that moment."""
    facts = query(
        engine,
        """
        SELECT fiscal_year AS fy, fiscal_period AS fp, period_type AS kind,
            period_start AS start, period_end AS ending, filing_date AS filed,
            source_url AS url, concept, value, unit, accession_number AS accession
        FROM sec_financials WHERE symbol=:symbol AND fiscal_year IS NOT NULL
            AND concept=ANY(:concepts) AND form_type IN ('10-Q','10-K','10-Q/A','10-K/A')
            AND filing_date <= CURRENT_DATE AND period_type <> 'other'
            AND (CAST(:known_at AS timestamptz) IS NULL
                OR (ingested_at <= :known_at AND coalesce(accepted_at, ingested_at) <= :known_at))
        ORDER BY filing_date, accession_number
    """,
        symbol=symbol,
        concepts=list(METRICS),
        known_at=known_at,
    )
    return quarterly(facts)


def quarterly(facts: list[Row]) -> list[Row]:
    """Align exact fiscal dates. Derive Q4 flows from annual less nine months."""
    groups: dict[tuple[int, str, str], Row] = {}
    values: dict[tuple[int, str, str, str], set[Any]] = defaultdict(set)
    for r in facts:
        metric = METRICS[r["concept"]]
        if r["unit"] != ("USD/shares" if metric == "Diluted EPS" else "USD"):
            continue
        key = (r["fy"], r["fp"], r["kind"])
        group = groups.setdefault(key, {"start": r["start"], "end": r["ending"], "sources": []})
        if (r["start"], r["ending"]) != (group["start"], group["end"]):
            group["ambiguous"] = True
        if r["url"] not in group["sources"]:
            group["sources"].append(r["url"])
        observations = values[(*key, metric)]
        observations.add((r["start"], r["ending"], r["value"]))
        group[metric] = r["value"] if len(observations) == 1 else None
        group["filed"] = max(group.get("filed", r["filed"]), r["filed"])
    groups = {key: g for key, g in groups.items() if not g.get("ambiguous")}
    results: dict[tuple[int, int], Row] = {}
    for (fy, fp, kind), group in groups.items():
        if kind == "annual" and fp == "FY":
            nine = groups.get((fy, "Q3", "YTD"))
            if (
                not nine
                or group["start"] != nine["start"]
                or (group["end"] - nine["end"]).days not in (91, 98)
            ):
                continue
            row = {
                "start": nine["end"] + timedelta(days=1),
                "end": group["end"],
                "filed": max(group["filed"], nine["filed"]),
                "sources": group["sources"] + nine["sources"],
                "derived": True,
            }
            for metric in set(METRICS.values()) - INSTANT - {"Diluted EPS"}:
                if group.get(metric) is not None and nine.get(metric) is not None:
                    row[metric] = group[metric] - nine[metric]
            q = 4
        elif kind == "quarter" and fp in ("Q1", "Q2", "Q3"):
            row = dict(group, derived=False)
            q = int(fp[1])
        else:
            continue
        if not row.get("Revenue"):
            continue
        balance = groups.get((fy, fp, "instant"), {})
        if balance.get("end") == row["end"]:
            row.update({m: balance.get(m) for m in INSTANT})
            row["sources"] = list(dict.fromkeys(row["sources"] + balance["sources"]))
            row["filed"] = max(row["filed"], balance["filed"])
        # Cash flows on most 10-Qs are cumulative.
        if q in (2, 3) and row.get("Operating cash flow") is None:
            ytd = groups.get((fy, fp, "YTD"), {})
            prior = groups.get((fy, f"Q{q - 1}", "quarter" if q == 2 else "YTD"), {})
            field = "Operating cash flow"
            if (
                ytd.get(field) is not None
                and prior.get(field) is not None
                and ytd["start"] == prior["start"]
                and ytd["end"] == row["end"]
                and prior["end"] + timedelta(days=1) == row["start"]
            ):
                row[field] = ytd[field] - prior[field]
                row["sources"] = list(
                    dict.fromkeys(row["sources"] + ytd["sources"] + prior["sources"])
                )
                row["filed"] = max(row["filed"], ytd["filed"], prior["filed"])
        row.update(period=f"Q{q} FY{fy}", fy=fy, q=q)
        for m, label in [
            ("Gross profit", "Gross margin"),
            ("Net income", "Net margin"),
            ("Operating income", "Operating margin"),
        ]:
            if row.get(m) is not None:
                row[label] = row[m] / row["Revenue"] * 100
        if row.get("Current liabilities") and row.get("Current assets") is not None:
            row["Current ratio"] = row["Current assets"] / row["Current liabilities"]
        results[(fy, q)] = row
    for (fy, q), row in results.items():
        for label, prior_period in [
            ("YoY", (fy - 1, q)),
            ("QoQ", (fy, q - 1) if q > 1 else (fy - 1, 4)),
        ]:
            previous = results.get(prior_period)
            if previous and previous["Revenue"] > 0:
                row[label] = (row["Revenue"] / previous["Revenue"] - 1) * 100
                row[label + "_sources"] = previous["sources"]
    return sorted(results.values(), key=lambda r: r["end"], reverse=True)


FEATURES = ["lag", "week", "risk"]
MIN_TRAINING = 40
MAX_TRAINING = 252


def features(close: pd.Series) -> pd.DataFrame:
    """Model inputs known at each close. They may only be used for a later session."""
    daily = close.pct_change(fill_method=None)
    return pd.DataFrame(
        {
            "lag": daily,
            "week": close.pct_change(5, fill_method=None),
            "risk": daily.rolling(10).std(),
        }
    )


def ridge(train: pd.DataFrame, inputs: pd.Series) -> float:
    """Fit standardized features on past sessions and predict one open-to-close return."""
    x = train[FEATURES].to_numpy(dtype=float)
    y = train["actual"].to_numpy(dtype=float)
    mean = x.mean(axis=0)
    scale = x.std(axis=0)
    scale[scale == 0] = 1
    z = (x - mean) / scale
    weights = np.linalg.solve(z.T @ z + 10 * np.eye(len(FEATURES)), z.T @ (y - y.mean()))
    return float(y.mean() + ((inputs[FEATURES].to_numpy(dtype=float) - mean) / scale) @ weights)


def training_sample(frame: pd.DataFrame) -> pd.DataFrame:
    sample = features(frame["close"]).shift(1)
    sample["actual"] = frame["close"] / frame["open"] - 1
    return sample.replace([np.inf, -np.inf], np.nan).dropna()


def backtest(frame: pd.DataFrame, fee_bps: float = 5) -> pd.DataFrame:
    """Expanding ridge fit. Predict next open-to-close return from prior closes only."""
    frame = frame.sort_index()
    if not frame.index.is_unique:
        raise ValueError("Duplicate trading dates")
    sample = training_sample(frame)
    # Limit the trailing training window to one trading year.
    predictions = [
        ridge(sample.iloc[max(0, i - MAX_TRAINING) : i], sample.iloc[i])
        for i in range(MIN_TRAINING, len(sample))
    ]
    out = sample.iloc[MIN_TRAINING:][["actual"]].copy()
    out["forecast"] = predictions
    cost = fee_bps / 10000
    out["strategy"] = np.where(out["forecast"] > cost, out["actual"] - cost, 0)
    out["benchmark"] = out["actual"] - cost
    return out
