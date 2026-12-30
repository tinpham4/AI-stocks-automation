"""Lesson approval, history, ranking and decay."""

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError, SQLAlchemyError

from stock_intelligence.analytics import query
from stock_intelligence.memory import (
    HALF_LIFE_DAYS,
    TEMPLATES,
    choose,
    clean,
    digest,
    judge,
    propose,
    review,
    snapshot,
    weight,
    write_lesson,
)

NOW = datetime(2026, 12, 30, tzinfo=UTC)


def row(number, **changes):
    return (
        dict(
            id=number,
            version=1,
            company_id=None,
            topic=f"topic{number}",
            lesson="Consider how margins changed.",
            applies_when="always",
            companion=None,
            status="verified",
            confidence=1,
            support=0,
            last_supported=NOW,
            overlap=0,
            times_retrieved=0,
        )
        | changes
    )


def pick(*rows, signals=("always",), companions=()):
    return choose(list(rows), set(signals), set(companions), NOW)


def test_decay_lowers_rank_but_never_removes_a_lesson():
    old = row(1, last_supported=NOW - timedelta(days=HALF_LIFE_DAYS))
    assert weight(old, NOW) == pytest.approx(weight(row(2), NOW) / 2)
    assert [c["id"] for c in pick(old, row(2))["chosen"]] == [2, 1]
    ancient = row(3, last_supported=NOW - timedelta(days=3650))
    assert [c["id"] for c in pick(ancient)["chosen"]] == [3]


def test_ranking_prefers_company_and_supported_lessons_not_popular_ones():
    assert weight(row(1, company_id=2), NOW) > weight(row(1), NOW)
    assert weight(row(1, support=3), NOW) > weight(row(1), NOW)
    assert weight(row(1, times_retrieved=500), NOW) == weight(row(1), NOW)


def test_only_applicable_verified_and_distinct_lessons_are_used():
    result = pick(
        row(1, status="pending"),
        row(2, applies_when="revenue_growth"),
        row(3, companion="margin_change"),
        row(4, topic="margins", support=2),
        row(5, topic="margins"),
        row(6, applies_when="text_match", overlap=1),
        row(7, applies_when="text_match", overlap=2),
    )
    assert {c["id"] for c in result["chosen"]} == {4, 7}
    assert {d["id"]: d["reason"] for d in result["dropped"]} == {
        1: "not verified",
        2: "does not apply",
        3: "nothing to add",
        5: "same topic as a stronger lesson",
        6: "does not apply",
    }


def test_budget_and_snapshot_do_not_depend_on_scores():
    long = "x" * 239
    assert len(pick(*(row(i, lesson=long) for i in range(1, 6)))["chosen"]) == 2
    assert len(pick(*(row(i) for i in range(1, 6)))["chosen"]) == 3
    first = pick(row(1), row(2, support=9))
    second = pick(row(1, support=9), row(2))
    assert first["chosen"][0]["id"] != second["chosen"][0]["id"]
    assert snapshot(first) == snapshot(second) == [[1, 1], [2, 1]]


@pytest.mark.parametrize("bad", ["short", "x" * 241, "Margin was 56.36 last time", "It is $5 now"])
def test_lessons_cannot_carry_figures_or_run_long(bad):
    with pytest.raises(ValueError):
        clean(bad)


def test_templates_are_valid():
    for template in TEMPLATES.values():
        assert clean(template["lesson"]) == template["lesson"]


def mistake(engine, rule="margin_decline_omitted", verification="needs_review"):
    token = uuid.uuid4().hex
    with engine.begin() as conn:
        company = conn.scalar(text("SELECT company_id FROM company_symbols WHERE symbol='NVDA'"))
        report = conn.scalar(
            text("""INSERT INTO ai_reports
            (company_id,report_date,model,evidence,report,context_hash)
            VALUES (:c,'2026-12-01','m','{}','{}',:h) RETURNING id"""),
            dict(c=company, h=hashlib.sha256(token.encode()).hexdigest()),
        )
        # Marked as evaluated so other tests do not try to check this empty report.
        conn.execute(
            text("""INSERT INTO report_evaluations
            (report_id,evaluator_version,checks,passed,failed,skipped)
            VALUES (:r,'1',:checks,0,1,0)"""),
            dict(r=report, checks=json.dumps({rule: {"result": "failed"}})),
        )
        return conn.scalar(
            text("""INSERT INTO report_mistakes (mistake_key,company_id,report_id,
            evaluator_version,rule,pattern,category,severity,verification,confidence,root_cause,
            evidence) VALUES (:k,:c,:r,'1',:rule,:pattern,'evidence_gap','low',:v,0.5,'x','{}')
            RETURNING id"""),
            dict(k=token, c=company, r=report, rule=rule, pattern=rule, v=verification),
        )


def current(engine, lesson_id):
    return query(engine, "SELECT * FROM current_lessons WHERE id=:i", i=lesson_id)[0]


def test_pipeline_proposes_once_and_a_person_decides(engine, ingest, reviewer, reader):
    source = mistake(engine)
    assert propose(ingest) == 1
    mistake(engine)
    assert propose(ingest) == 0
    lesson = query(reader, "SELECT * FROM current_lessons WHERE rule='margin_decline_omitted'")[0]
    assert lesson["status"] == "pending" and lesson["source_mistake_id"] == source
    assert lesson["support"] == 0

    assert review(reviewer, lesson["id"], 1, "approve") == 2
    approved = current(reader, lesson["id"])
    assert approved["status"] == "verified" and approved["support"] == 1
    assert approved["changed_by"].startswith("test_reviewer")
    with pytest.raises(ValueError, match="changed"):
        review(reviewer, lesson["id"], 1, "reject")

    review(reviewer, lesson["id"], 2, "correct", lesson="Always compare margins with growth.")
    review(reviewer, lesson["id"], 3, "archive", "No longer needed")
    review(reviewer, lesson["id"], 4, "rollback", restore=2)
    restored = current(reader, lesson["id"])
    assert restored["version"] == 5 and restored["status"] == "verified"
    assert restored["lesson"] == lesson["lesson"]
    history = query(
        reader,
        "SELECT action FROM lesson_versions WHERE lesson_id=:i ORDER BY version",
        i=lesson["id"],
    )
    assert [h["action"] for h in history] == [
        "propose",
        "approve",
        "correct",
        "archive",
        "rollback",
    ]


@pytest.mark.parametrize(
    "change",
    [
        "status='verified'",
        "action='approve'",
        "version=2",
        "changed_by='stock_reviewer'",
    ],
)
def test_pipeline_login_cannot_approve(engine, ingest, change):
    mistake(engine, "price_led")
    propose(ingest)
    column, value = change.split("=")
    values = dict(
        version="1", status="'pending'", action="'propose'", changed_by="CURRENT_USER"
    ) | {column: value}
    with engine.begin() as conn:
        target = conn.scalar(
            text("INSERT INTO lessons (dedupe_key,topic) VALUES (:k,'other') RETURNING id"),
            dict(k=uuid.uuid4().hex),
        )
    statement = f"""INSERT INTO lesson_versions (lesson_id,version,mistake,correction,lesson,
        applies_when,status,confidence,action,reason,changed_by)
        VALUES ({target},{values["version"]},'m','c','A lesson long enough','always',
        {values["status"]},1,{values["action"]},'r',{values["changed_by"]})"""
    with pytest.raises(ProgrammingError, match="row-level security"), ingest.begin() as conn:
        conn.execute(text(statement))


def test_nobody_rewrites_history_and_reader_stays_read_only(ingest, reviewer, reader):
    attempts = [
        (ingest, "UPDATE lesson_versions SET status='verified'"),
        (ingest, "INSERT INTO report_feedback (report_id,kind,body) VALUES (1,'comment','x')"),
        (reviewer, "UPDATE lesson_versions SET lesson='x'"),
        (reviewer, "DELETE FROM lesson_versions"),
        (reviewer, "UPDATE ai_reports SET model='x'"),
        (reviewer, "INSERT INTO report_lessons VALUES (1,1,1,1,1)"),
        (reader, "INSERT INTO lessons (dedupe_key,topic) VALUES ('x','other')"),
    ]
    for login, statement in attempts:
        with pytest.raises(SQLAlchemyError, match="permission denied"), login.begin() as conn:
            conn.execute(text(statement))


def test_written_lessons_wait_and_feedback_changes_a_mistake(engine, reviewer, reader):
    details = dict(company_id=None, topic="news", applies_when="always")
    assert write_lesson(reviewer, "Prefer the newest headline.", **details) == 1
    assert write_lesson(reviewer, "prefer  the newest headline.", **details) == 0
    key = digest("written", None, "prefer the newest headline.")
    found = query(
        reader,
        "SELECT c.status FROM current_lessons c JOIN lessons USING(id) WHERE dedupe_key=:k",
        k=key,
    )
    assert found == [{"status": "pending"}]

    number = mistake(engine, "newer_results_omitted")
    judge(reviewer, "dismissed", "Not a problem", mistake_ids=[number])
    state = "SELECT state FROM current_mistakes WHERE id=:i"
    assert query(reader, state, i=number) == [{"state": "dismissed"}]
    assert propose(engine) == 0
    judge(reviewer, "confirmed", mistake_ids=[number])
    assert query(reader, state, i=number) == [{"state": "confirmed"}]
    with pytest.raises(ValueError):
        judge(reviewer, "comment", " ", mistake_ids=[number])
