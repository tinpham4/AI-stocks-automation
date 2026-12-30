"""Mistake rules, point-in-time behaviour and persistence of attempts."""

import importlib.util
import json
import os
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text

from stock_intelligence import jobs, reports
from stock_intelligence.analytics import query
from stock_intelligence.db import create_database_engine
from stock_intelligence.evaluation import (
    SCHEDULE,
    Context,
    Mistake,
    check,
    evaluate_all,
    last_slot,
    record,
)
from stock_intelligence.market_calendar import expected_price_date, is_session
from stock_intelligence.reports import render

# Tuesday Dec 29 2026, 6:20 PM in Chicago.
NOW = datetime(2026, 12, 30, 0, 20, tzinfo=UTC)


def bundle(**changes):
    data = dict(
        symbol="NVDA",
        report_date="2026-12-29",
        facts={
            "price": "NVDA closed at $140.00 on 2026-12-29, -1.41% from the prior close, "
            "on 1,000 shares [1].",
            "revenue": "Q3 FY2027 revenue was $200 million for 2026-07-27 through 2026-10-25 "
            "(reported) [2].",
            "YoY": "Revenue changed +100.00% year over year [2].",
            "QoQ": "Revenue changed +25.00% quarter over quarter [2].",
            "margin": "GAAP net margin was 56.00% [2].",
        },
        choices={
            "price": "A single trading session provides limited evidence.",
            "YoY": "Revenue growth year over year points to an expanding sales base.",
            "margin": "The company retained a profit after expenses.",
        },
        positives=["YoY"],
        risks=[],
        missing=[],
        sources=["https://prices", "https://filing"],
    )
    return data | changes


def quarter(period, margin, **extra):
    return dict(
        period=period,
        filed=date(2026, 12, 9),
        Revenue=Decimal(200_000_000),
        sources=["https://filing"],
        **{"Net margin": Decimal(margin), "Operating margin": Decimal(66)},
        **extra,
    )


def price(day, close):
    return dict(trading_date=day, close=Decimal(close), volume=1000, source_retrieved_at=NOW)


def context(lead="YoY", interpretation="YoY", evidence=None, **changes):
    data = evidence or bundle()
    selection = dict(lead=lead, interpretation=interpretation)
    base = Context(
        symbol="NVDA",
        created_at=NOW,
        evidence=dict(data, selection=selection),
        report=render(data, selection),
        quarters=[
            quarter("Q3 FY2027", 56, YoY=Decimal(100), QoQ=Decimal(25)),
            quarter("Q2 FY2027", 62),
        ],
        prices=[price(date(2026, 12, 29), "140"), price(date(2026, 12, 28), "142")],
        filings=[],
        job_runs=[
            dict(pipeline_name=j, status="succeeded", started_at=NOW - timedelta(minutes=30))
            for j in SCHEDULE
        ],
    )
    return replace(base, **changes)


def failures(ctx):
    return {k: v for k, v in check(ctx).items() if isinstance(v, Mistake)}


def test_growth_with_falling_margin_is_an_evidence_gap_awaiting_review():
    found = failures(context())
    assert set(found) == {"margin_decline_omitted"}
    mistake = found["margin_decline_omitted"]
    assert mistake.category == "evidence_gap" and not mistake.confirmed
    assert mistake.evidence["net_margin_drop_points"] == 6
    assert mistake.evidence["quarters"][0]["Operating margin"] == 66


def test_margin_rule_boundaries():
    steady = [context().quarters[0], quarter("Q2 FY2027", "57.99")]
    assert not failures(context(quarters=steady))
    assert not failures(context(lead="revenue", interpretation="margin"))
    disclosed = bundle()
    disclosed["facts"]["margin_change"] = "Net margin fell 6.00 points [2]."
    assert not failures(context(evidence=disclosed))


@pytest.mark.parametrize(
    ("key", "old", "new", "rule"),
    [
        ("price", "$140.00", "$150.00", "price_matches"),
        ("price", "1,000", "1,001", "price_matches"),
        ("YoY", "+100.00", "+90.00", "financials_match"),
        ("revenue", "$200", "$210", "financials_match"),
    ],
)
def test_wrong_figures_are_calculation_errors(key, old, new, rule):
    data = bundle()
    data["facts"][key] = data["facts"][key].replace(old, new)
    found = failures(context(evidence=data))[rule]
    assert found.category == "calculation" and found.confirmed


def test_price_revised_after_the_report_needs_review():
    rows = [
        dict(price(date(2026, 12, 29), "139"), source_retrieved_at=NOW + timedelta(days=1)),
        price(date(2026, 12, 28), "142"),
    ]
    found = failures(context(prices=rows))["price_matches"]
    assert found.category == "ingestion" and not found.confirmed


def test_unsupported_and_contradictory_interpretations():
    ctx = context()
    altered = failures(replace(ctx, report=dict(ctx.report, interpretation="Buy now.")))
    assert altered["supported_text"].confirmed
    shrinking = [
        quarter("Q3 FY2027", 62, YoY=Decimal(-5), QoQ=Decimal(25)),
        quarter("Q2 FY2027", 62),
    ]
    assert "interpretation_direction" in failures(context(quarters=shrinking))


def test_price_lead_is_flagged_but_a_large_move_alone_is_not():
    assert "price_led" in failures(context(lead="price", interpretation="margin"))
    crash = bundle()
    crash["facts"]["price"] = (
        "NVDA closed at $71.00 on 2026-12-29, -50.00% from the prior close, on 1,000 shares [1]."
    )
    rows = [price(date(2026, 12, 29), "71"), price(date(2026, 12, 28), "142")]
    ctx = context(lead="revenue", interpretation="margin", evidence=crash, prices=rows)
    assert not failures(ctx)


def filing(discovered):
    return dict(
        accession_number="a-1",
        form_type="8-K",
        items="2.02,9.01",
        filing_date=date(2026, 12, 28),
        filing_url="https://release",
        discovered_at=discovered,
    )


def test_missing_filing_separates_ingestion_from_evidence_gap():
    late = failures(context(filings=[filing(NOW + timedelta(hours=1))]))
    assert late["filing_not_loaded"].category == "ingestion"
    assert "newer_results_omitted" not in late
    stored = failures(context(filings=[filing(NOW - timedelta(hours=1))]))
    assert stored["newer_results_omitted"].category == "evidence_gap"
    assert "filing_not_loaded" not in stored


def test_stale_price_and_missed_source_job():
    found = failures(context(created_at=NOW + timedelta(days=1)))
    assert found["price_stale"].evidence["expected"] == "2026-12-30"
    assert set(found["source_job_missed"].evidence["jobs"]) == set(SCHEDULE)
    assert check(context(job_runs=[]))["source_job_missed"] == "no job history before this report"


def test_market_calendar_and_schedule():
    closed = [(2026, 4, 3), (2026, 7, 3), (2026, 11, 26), (2026, 12, 25), (2027, 1, 1)]
    assert not any(is_session(date(*d)) for d in closed)
    # Saturday New Year's Day 2022 did not close the preceding Friday.
    assert is_session(date(2021, 12, 31)) and is_session(date(2026, 11, 11))
    assert expected_price_date(NOW) == date(2026, 12, 29)
    assert expected_price_date(NOW - timedelta(minutes=30)) == date(2026, 12, 28)
    assert expected_price_date(datetime(2027, 1, 3, 12, tzinfo=UTC)) == date(2026, 12, 31)
    monday = datetime(2026, 12, 28, 15, tzinfo=UTC)
    assert last_slot(monday, SCHEDULE["news"]).date() == date(2026, 12, 25)

    path = Path(__file__).parents[1] / "automation/install.py"
    spec = importlib.util.spec_from_file_location("install", path)
    install = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(install)
    for job, start in SCHEDULE.items():
        assert install.JOBS[job].split()[1:3] == [str(start.minute), str(start.hour)]


def test_repeats_share_a_pattern_but_not_a_key():
    found = failures(context())["margin_decline_omitted"]
    first, again, second = (record("r", o, "NVDA", found) for o in ("1", "1", "2"))
    assert first["mistake_key"] == again["mistake_key"] != second["mistake_key"]
    assert first["pattern"] == second["pattern"]


def test_one_company_failing_does_not_block_the_other(monkeypatch):
    seen = []

    def generate(engine, symbol):
        seen.append(symbol)
        if symbol == "AMD":
            raise ValueError("no")
        return 1

    monkeypatch.setattr(jobs, "generate", generate)
    monkeypatch.setattr(
        jobs, "query", lambda *a, **k: [dict(report_date="x", report={"summary": "s"})]
    )
    monkeypatch.setattr(jobs, "notify", lambda *a: seen.append(a[2]))
    with pytest.raises(RuntimeError, match="AMD"):
        jobs.execute(None, None, "reports")
    assert seen == ["AMD", "NVDA", "NVDAx"]


@pytest.fixture
def engine():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("requires an isolated TEST_DATABASE_URL")
    engine = create_database_engine(url)
    yield engine
    engine.dispose()


def test_attempts_evaluations_and_reruns_persist(engine, monkeypatch):
    day = [0]

    def evidence(_, symbol):
        return bundle(symbol=symbol, report_date=f"2026-12-{10 + day[0]}")

    monkeypatch.setattr(reports, "evidence", evidence)

    def attempt(answer, number):
        day[0] = number

        def ask(*_):
            if isinstance(answer, Exception):
                raise answer
            return answer

        monkeypatch.setattr(reports, "ask", ask)
        return reports.generate(engine, "NVDA")

    good = json.dumps(dict(lead="YoY", interpretation="YoY"))
    assert attempt(good, 0) == 1
    assert attempt(good, 0) == 0
    for number, answer in enumerate(
        [ConnectionError(), "not json", json.dumps(dict(lead="$9", interpretation="YoY"))], 1
    ):
        with pytest.raises((ConnectionError, ValueError)):
            attempt(answer, number)

    def broken(*_):
        raise ValueError("missing price or filing history")

    monkeypatch.setattr(reports, "evidence", broken)
    with pytest.raises(ValueError):
        reports.generate(engine, "NVDA")

    runs = query(engine, "SELECT * FROM ai_report_runs ORDER BY id")
    assert [(r["status"], r["error_stage"]) for r in runs] == [
        ("published", None),
        ("failed", "model"),
        ("failed", "response"),
        ("failed", "validation"),
        ("failed", "evidence"),
    ]
    assert runs[2]["raw_response"] == "not json" and runs[4]["evidence"] is None

    assert evaluate_all(engine) == 5
    before = query(engine, "SELECT * FROM report_mistakes ORDER BY id")
    categories = [m["category"] for m in before if m["run_id"]]
    assert categories == ["service", "interpretation", "interpretation", "ingestion"]
    assert evaluate_all(engine) == 0
    assert query(engine, "SELECT * FROM report_mistakes ORDER BY id") == before
    assert len(query(engine, "SELECT * FROM report_evaluations")) == 1


def test_ingestion_login_cannot_rewrite_the_record(engine):
    rights = query(
        engine,
        """SELECT t, p, has_table_privilege(r.rolname, t, p) AS allowed
        FROM pg_roles r, unnest(ARRAY['ai_report_runs','report_evaluations','report_mistakes']) t,
        unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE']) p WHERE r.rolname='stock_ingest'""",
    )
    if not rights:
        pytest.skip("project roles are not installed on this server")
    allowed = {(r["t"], r["p"]) for r in rights if r["allowed"]}
    assert ("ai_report_runs", "UPDATE") in allowed
    assert ("report_mistakes", "INSERT") in allowed
    assert ("report_mistakes", "UPDATE") not in allowed
    assert ("report_evaluations", "UPDATE") not in allowed
    assert not any(p == "DELETE" for _, p in allowed)


def test_later_filings_are_invisible_to_an_earlier_report(engine):
    from stock_intelligence.analytics import statements

    with engine.begin() as conn:
        run = conn.scalar(
            text(
                "INSERT INTO ingestion_runs (pipeline_name,provider,status) "
                "VALUES ('t','sec','succeeded') RETURNING id"
            )
        )
        payload = conn.scalar(
            text(
                "INSERT INTO raw_payloads (ingestion_run_id,provider,request_url,"
                "content_sha256,storage_path) VALUES (:r,'sec','u','h','p') RETURNING id"
            ),
            dict(r=run),
        )
        company = conn.scalar(text("SELECT company_id FROM company_symbols WHERE symbol='AMD'"))
        conn.execute(
            text("""INSERT INTO sec_filings (accession_number,company_id,form_type,filing_date,
            report_date,accepted_at,primary_document,filing_url,items,submissions_payload_id)
            VALUES ('t-1',:c,'10-Q','2026-11-04','2026-09-26','2026-11-03T23:00Z','d','u','',:p)
            """),
            dict(c=company, p=payload),
        )
        conn.execute(
            text("""INSERT INTO xbrl_fact_observations (fact_key,accession_number,taxonomy,concept,
            label,value,unit,period_start,period_end,period_type,filing_fiscal_year,
            filing_fiscal_period,facts_payload_id,ingested_at)
            VALUES ('k','t-1','us-gaap','Revenues','R',100,'USD','2026-06-28','2026-09-26',
            'quarter',2026,'Q3',:p,'2026-11-05T00:00Z')"""),
            dict(p=payload),
        )
    try:
        assert statements(engine, "AMD")
        assert statements(engine, "AMD", datetime(2026, 11, 6, tzinfo=UTC))
        assert not statements(engine, "AMD", datetime(2026, 11, 4, tzinfo=UTC))
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM xbrl_fact_observations WHERE fact_key='k'"))
            conn.execute(text("DELETE FROM sec_filings WHERE accession_number='t-1'"))
            conn.execute(text("DELETE FROM raw_payloads WHERE id=:p"), dict(p=payload))
            conn.execute(text("DELETE FROM ingestion_runs WHERE id=:r"), dict(r=run))
