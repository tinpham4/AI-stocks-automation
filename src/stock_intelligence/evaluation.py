"""Check saved reports with fixed rules, using only data known when each was made.

Later prices and forecasts are deliberately never read. A surprising stock move
cannot turn a sound report into a mistake.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import Engine
from sqlalchemy.dialects.postgresql import insert

from stock_intelligence.analytics import Row, query, statements
from stock_intelligence.intelligence_tables import evaluations, mistakes
from stock_intelligence.market_calendar import expected_price_date

EVALUATOR_VERSION = "1"
# Percentage points against the prior quarter. A starting guess to tune from reviews.
MARGIN_DROP = 2.0
CHICAGO = ZoneInfo("America/Chicago")
# Weekday start times from automation/install.py. A test keeps the two in step.
SCHEDULE = {"filings": time(17, 30), "news": time(18, 0), "prices": time(18, 10)}
GROWTH = {"YoY", "QoQ", "growth"}


@dataclass(frozen=True)
class Mistake:
    category: str
    severity: str
    subject: str
    root_cause: str
    evidence: Row
    confirmed: bool = True


@dataclass(frozen=True)
class Context:
    """One report and the stored data that existed when it was created."""

    symbol: str
    created_at: datetime
    evidence: Row
    report: Row
    quarters: list[Row]
    prices: list[Row]  # newest first, up to the date quoted in the report
    filings: list[Row]
    job_runs: list[Row]

    @property
    def facts(self) -> Row:
        return dict(self.evidence["facts"])

    @property
    def selection(self) -> Row:
        return dict(self.evidence.get("selection", {}))


# A rule returns None when it passes, a reason string when it cannot run, or a Mistake.
Result = Mistake | str | None


def numeric(value: str) -> float:
    return float(value.replace(",", ""))


def price_fact(ctx: Context) -> tuple[float, date, float, float] | None:
    match = re.search(
        r"closed at \$([\d,.]+) on (\d{4}-\d\d-\d\d), ([+-][\d.]+)% .* on ([\d,]+) shares",
        ctx.facts.get("price", ""),
    )
    if not match:
        return None
    close, day, change, volume = match.groups()
    return numeric(close), date.fromisoformat(day), numeric(change), numeric(volume)


def supported_text(ctx: Context) -> Result:
    expected = {
        "lead": (ctx.facts.get(ctx.selection.get("lead", "")), ctx.report.get("summary")),
        "interpretation": (
            ctx.evidence["choices"].get(ctx.selection.get("interpretation")),
            ctx.report.get("interpretation"),
        ),
    }
    wrong = [k for k, (allowed, shown) in expected.items() if allowed is None or allowed != shown]
    if not wrong:
        return None
    return Mistake(
        "interpretation",
        "high",
        ",".join(wrong),
        "Published text does not match the evidence item the model selected.",
        {k: {"evidence": expected[k][0], "published": expected[k][1]} for k in wrong},
    )


def price_matches(ctx: Context) -> Result:
    quoted = price_fact(ctx)
    if not quoted:
        return "price sentence not recognised"
    close, day, change, volume = quoted
    if len(ctx.prices) < 2 or ctx.prices[0]["trading_date"] != day:
        return "stored prices for that session are unavailable"
    now, before = ctx.prices[:2]
    actual = (float(now["close"]), (float(now["close"] / before["close"]) - 1) * 100)
    if (
        abs(actual[0] - close) < 0.0051
        and abs(actual[1] - change) < 0.0051
        and int(now["volume"]) == volume
    ):
        return None
    # Refreshes overwrite price rows, so a later provider correction looks the same.
    refreshed = max(now["source_retrieved_at"], before["source_retrieved_at"]) > ctx.created_at
    return Mistake(
        "ingestion" if refreshed else "calculation",
        "low" if refreshed else "high",
        day.isoformat(),
        "Price figures differ from stored prices."
        + (" The provider may have revised them after the report." if refreshed else ""),
        {
            "reported": {"close": close, "change": change, "volume": volume},
            "stored": {
                "close": actual[0],
                "change": round(actual[1], 4),
                "volume": int(now["volume"]),
            },
        },
        confirmed=not refreshed,
    )


def financials_match(ctx: Context) -> Result:
    if not ctx.quarters:
        return "no quarterly statement was stored at the time"
    quarter = ctx.quarters[0]
    wrong: Row = {}
    seen = 0
    for key, pattern, field, scale, tolerance in [
        ("revenue", r"revenue was \$(-?[\d,]+) million", "Revenue", 1e6, 0.51),
        ("YoY", r"changed ([+-][\d,.]+)%", "YoY", 1, 0.0051),
        ("QoQ", r"changed ([+-][\d,.]+)%", "QoQ", 1, 0.0051),
        ("margin", r"net margin was (-?[\d,.]+)%", "Net margin", 1, 0.0051),
    ]:
        match = re.search(pattern, ctx.facts.get(key, ""))
        if not match:
            continue
        seen += 1
        actual = None if quarter.get(field) is None else float(quarter[field]) / scale
        if actual is None or abs(actual - numeric(match[1])) > tolerance:
            wrong[key] = {"reported": numeric(match[1]), "recalculated": actual}
    if not seen:
        return "financial sentences not recognised"
    if not wrong:
        return None
    return Mistake(
        "calculation",
        "high",
        quarter["period"],
        "Reported figures differ from a fresh calculation on the filings stored at the time.",
        {"figures": wrong, "sources": quarter["sources"]},
    )


def interpretation_direction(ctx: Context) -> Result:
    key = ctx.selection.get("interpretation")
    wording = str(ctx.report.get("interpretation", "")).lower()
    if key not in GROWTH | {"margin"}:
        return "interpretation makes no directional claim"
    fields = {"growth": ["YoY", "QoQ"], "margin": ["Net margin"]}.get(key, [key])
    values = {f: ctx.quarters[0].get(f) if ctx.quarters else None for f in fields}
    if any(v is None for v in values.values()):
        return "comparison data unavailable"
    claims_positive = any(w in wording for w in ("growth", "expanded", "retained a profit"))
    if all((float(v) > 0) == claims_positive for v in values.values() if v is not None):
        return None
    return Mistake(
        "interpretation",
        "high",
        f"{key}:{ctx.quarters[0]['period']}",
        "The interpretation points the opposite way to the financial data.",
        {"wording": wording, "values": {k: float(v) for k, v in values.items() if v is not None}},
    )


def margin_decline_omitted(ctx: Context) -> Result:
    chosen = {ctx.selection.get("lead"), ctx.selection.get("interpretation")}
    if not chosen & (GROWTH | {"margin_change"}):
        return "report did not highlight growth"
    if len(ctx.quarters) < 2 or "QoQ" not in ctx.quarters[0]:
        return "prior quarter unavailable"
    now, before = ctx.quarters[:2]
    if now.get("Net margin") is None or before.get("Net margin") is None:
        return "net margin unavailable"
    if not any(float(now[g]) > 0 for g in ("YoY", "QoQ") if g in now):
        return "revenue did not grow"
    drop = float(before["Net margin"] - now["Net margin"])
    shown = ctx.facts.get("margin_change")
    if drop < MARGIN_DROP or (shown and shown in str(ctx.report.get("financial_performance"))):
        return None
    return Mistake(
        "evidence_gap",
        "medium",
        now["period"],
        "Growth was highlighted, but the evidence offered to the model had no margin comparison.",
        {
            "threshold_points": MARGIN_DROP,
            "net_margin_drop_points": round(drop, 2),
            # Operating margin shows whether the fall came from outside operations.
            "quarters": [
                {
                    "period": q["period"],
                    **{
                        m: round(float(q[m]), 2)
                        for m in ("Net margin", "Operating margin")
                        if q.get(m) is not None
                    },
                }
                for q in (now, before)
            ],
            "sources": list(dict.fromkeys(now["sources"] + before["sources"])),
        },
        confirmed=False,
    )


def price_led(ctx: Context) -> Result:
    if ctx.selection.get("lead") != "price":
        return None
    if not {"revenue", "YoY", "QoQ"} & set(ctx.facts):
        return "no company results were available"
    return Mistake(
        "interpretation",
        "low",
        "lead",
        "One day's price move led the report although company results were available.",
        {"lead": ctx.facts["price"]},
        confirmed=False,
    )


def newer_results_omitted(ctx: Context) -> Result:
    if not ctx.quarters:
        return "no quarterly statement was stored at the time"
    quarter = ctx.quarters[0]
    newer = [
        f
        for f in ctx.filings
        if f["discovered_at"] <= ctx.created_at
        and "2.02" in f["items"].split(",")
        and f["filing_date"] > quarter["filed"]
    ]
    shown = ctx.facts.get("newer_release")
    if not newer or (shown and shown in ctx.report.get("missing_information", [])):
        return None
    return Mistake(
        "evidence_gap",
        "high",
        newer[0]["accession_number"],
        "A newer earnings release was stored but the report used the previous quarter.",
        {
            "reported_quarter": quarter["period"],
            "release": newer[0]["filing_url"],
            "filed": newer[0]["filing_date"].isoformat(),
        },
    )


def filing_not_loaded(ctx: Context) -> Result:
    late = [f for f in ctx.filings if f["discovered_at"] > ctx.created_at]
    if not late:
        return None
    return Mistake(
        "ingestion",
        "medium",
        late[0]["accession_number"],
        "A filing was public before the report but had not been loaded.",
        {"filings": [f["filing_url"] for f in late]},
    )


def price_stale(ctx: Context) -> Result:
    quoted = price_fact(ctx)
    if not quoted:
        return "price sentence not recognised"
    expected = expected_price_date(ctx.created_at)
    if quoted[1] >= expected:
        return None
    return Mistake(
        "ingestion",
        "medium",
        expected.isoformat(),
        "The report used an older closing price than expected. An unscheduled market "
        "closure would also cause this.",
        {"used": quoted[1].isoformat(), "expected": expected.isoformat()},
        confirmed=False,
    )


def last_slot(moment: datetime, start: time) -> datetime:
    local = moment.astimezone(CHICAGO)
    slot = datetime.combine(local.date(), start, CHICAGO)
    while slot > local or slot.weekday() > 4:
        slot = datetime.combine(slot.date() - timedelta(days=1), start, CHICAGO)
    return slot


def source_job_missed(ctx: Context) -> Result:
    missed: Row = {}
    for job, start in SCHEDULE.items():
        runs = [r for r in ctx.job_runs if r["pipeline_name"] == job]
        slot = last_slot(ctx.created_at, start)
        # A manual run earlier the same day counts.
        if runs and not any(
            r["status"] == "succeeded" and r["started_at"] >= slot - timedelta(hours=12)
            for r in runs
        ):
            missed[job] = {
                "expected": slot.isoformat(),
                "last_run": runs[0]["started_at"].isoformat(),
                "last_status": runs[0]["status"],
            }
    if missed:
        day = ctx.created_at.astimezone(CHICAGO).date()
        return Mistake(
            "ingestion",
            "medium",
            f"{day}:{','.join(missed)}",
            "A scheduled source job had not succeeded before the report was made.",
            {"jobs": missed},
        )
    if not ctx.job_runs:
        return "no job history before this report"
    return None


RULES: dict[str, Callable[[Context], Result]] = {
    rule.__name__: rule
    for rule in (
        supported_text,
        price_matches,
        financials_match,
        interpretation_direction,
        margin_decline_omitted,
        price_led,
        newer_results_omitted,
        filing_not_loaded,
        price_stale,
        source_job_missed,
    )
}

STAGES = {
    "evidence": ("ingestion", "Report inputs were missing or invalid."),
    "model": ("service", "The local model could not be reached or returned an error."),
    "response": ("interpretation", "The model did not return valid JSON."),
    "validation": ("interpretation", "The model chose something outside the allowed list."),
    "snapshot": ("ingestion", "Stored data changed while the report was being written."),
    "save": ("service", "The finished report could not be saved."),
    "interrupted": ("service", "The attempt stopped before it finished."),
}


def load_context(engine: Engine, row: Row) -> Context:
    known: Row = dict(company=row["company_id"], at=row["created_at"])
    draft = Context(
        row["symbol"],
        row["created_at"],
        row["evidence"],
        row["report"],
        statements(engine, row["symbol"], known_at=row["created_at"]),
        [],
        query(
            engine,
            """SELECT accession_number,form_type,items,filing_date,filing_url,discovered_at
            FROM sec_filings WHERE company_id=:company AND accepted_at <= :at
            ORDER BY accepted_at DESC""",
            **known,
        ),
        query(
            engine,
            """SELECT pipeline_name,status,started_at FROM ingestion_runs
            WHERE pipeline_name=ANY(:jobs) AND started_at <= :at ORDER BY started_at DESC""",
            jobs=list(SCHEDULE),
            at=row["created_at"],
        ),
    )
    quoted = price_fact(draft)
    if quoted:
        draft.prices.extend(
            query(
                engine,
                """SELECT trading_date,close,volume,source_retrieved_at FROM stock_prices
                WHERE company_id=:company AND trading_date <= :day
                AND provider='alpha_vantage' AND NOT adjusted AND interval='1d'
                ORDER BY trading_date DESC LIMIT 2""",
                company=row["company_id"],
                day=quoted[1],
            )
        )
    return draft


def check(ctx: Context) -> dict[str, Result]:
    return {name: rule(ctx) for name, rule in RULES.items()}


def record(rule: str, origin: str, symbol: str, found: Mistake) -> Row:
    """origin keeps reruns unique. pattern links the same problem across reports."""
    pattern = f"{rule}:{symbol}:{found.subject}"
    return dict(
        mistake_key=hashlib.sha256(f"{origin}|{pattern}".encode()).hexdigest(),
        evaluator_version=EVALUATOR_VERSION,
        rule=rule,
        pattern=pattern,
        category=found.category,
        severity=found.severity,
        verification="confirmed" if found.confirmed else "needs_review",
        confidence=1 if found.confirmed else 0.5,
        root_cause=found.root_cause,
        evidence=found.evidence,
    )


def evaluate_report(engine: Engine, row: Row) -> None:
    results = check(load_context(engine, row))
    found = {rule: r for rule, r in results.items() if isinstance(r, Mistake)}
    skipped = {rule: r for rule, r in results.items() if isinstance(r, str)}
    checks = {
        rule: {"result": "failed"}
        if rule in found
        else {"result": "skipped", "reason": skipped[rule]}
        if rule in skipped
        else {"result": "passed"}
        for rule in results
    }
    with engine.begin() as conn:
        conn.execute(
            insert(evaluations)
            .values(
                report_id=row["id"],
                evaluator_version=EVALUATOR_VERSION,
                checks=checks,
                passed=len(results) - len(found) - len(skipped),
                failed=len(found),
                skipped=len(skipped),
            )
            .on_conflict_do_nothing()
        )
        for rule, mistake in found.items():
            conn.execute(
                insert(mistakes)
                .values(
                    report_id=row["id"],
                    company_id=row["company_id"],
                    **record(rule, f"report:{row['id']}", row["symbol"], mistake),
                )
                .on_conflict_do_nothing()
            )


def record_failed_runs(engine: Engine) -> int:
    rows = query(
        engine,
        """SELECT r.*,s.symbol FROM ai_report_runs r JOIN company_symbols s USING(company_id)
        WHERE s.is_primary AND s.valid_to IS NULL
        AND (r.status='failed' OR (r.status='started' AND r.started_at < :cutoff))
        AND NOT EXISTS (SELECT 1 FROM report_mistakes m WHERE m.run_id=r.id) ORDER BY r.id""",
        cutoff=datetime.now(UTC) - timedelta(hours=1),
    )
    for row in rows:
        stage = row["error_stage"] or "interrupted"
        category, cause = STAGES[stage]
        found = Mistake(
            category,
            "medium",
            stage,
            cause,
            {"error": row["error_class"], "model_answer": (row["raw_response"] or "")[:500]},
        )
        with engine.begin() as conn:
            conn.execute(
                insert(mistakes)
                .values(
                    run_id=row["id"],
                    company_id=row["company_id"],
                    **record("report_attempt_failed", f"run:{row['id']}", row["symbol"], found),
                )
                .on_conflict_do_nothing()
            )
    return len(rows)


def evaluate_all(engine: Engine) -> int:
    """Evaluate whatever this evaluator version has not seen. Safe to rerun."""
    done = record_failed_runs(engine)
    failed = []
    for row in query(
        engine,
        """SELECT r.*,s.symbol FROM ai_reports r JOIN company_symbols s USING(company_id)
        WHERE s.is_primary AND s.valid_to IS NULL AND NOT EXISTS (
            SELECT 1 FROM report_evaluations e
            WHERE e.report_id=r.id AND e.evaluator_version=:version)
        ORDER BY r.id""",
        version=EVALUATOR_VERSION,
    ):
        try:
            evaluate_report(engine, row)
            done += 1
        except Exception as exc:
            logging.error("Report %s not evaluated: %s", row["id"], type(exc).__name__)
            failed.append(str(row["id"]))
    if failed:
        raise RuntimeError("Could not evaluate reports " + ", ".join(failed))
    return done
