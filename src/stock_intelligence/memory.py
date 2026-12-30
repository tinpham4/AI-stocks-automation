"""Lessons: proposed by fixed templates, approved by a person, retrieved for reports.

The ingestion login can only add pending proposals. PostgreSQL enforces that, so a
bug here cannot turn a proposal into a trusted lesson.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Iterable
from datetime import UTC, datetime

from sqlalchemy import Engine, select
from sqlalchemy.dialects.postgresql import insert

from stock_intelligence.analytics import Row, query
from stock_intelligence.intelligence_tables import feedback, lesson_versions, lessons

HALF_LIFE_DAYS = 90
MAX_LESSONS = 3
MAX_CHARACTERS = 600
COMPANY_WEIGHT = 1.25
TOPICS = ("margins", "growth", "price", "filings", "news", "other")
APPLIES = {
    "always": "Every report",
    "revenue_growth": "When revenue grew",
    "revenue_decline": "When revenue fell",
    "text_match": "When its words match the evidence",
}
ACTIONS = {
    "approve": "verified",
    "correct": "verified",
    "reject": "rejected",
    "archive": "archived",
}
CONTENT = ("mistake", "correction", "lesson", "applies_when", "companion")

# Only problems a different choice or an extra fact can fix. Ingestion, calculation and
# service problems need a repair, not a lesson.
TEMPLATES: dict[str, Row] = {
    "margin_decline_omitted": dict(
        topic="margins",
        mistake="A report highlighted revenue growth without mentioning that net margin fell.",
        correction="Show the change in net and operating margin next to the growth figure.",
        lesson="When revenue grew, also consider how net and operating margins changed.",
        applies_when="revenue_growth",
        companion="margin_change",
    ),
    "price_led": dict(
        topic="price",
        mistake="A report led with one day's price move although company results were available.",
        correction="Lead with a company result.",
        lesson="Lead with a company result instead of a single day's price move.",
        applies_when="always",
        companion=None,
    ),
    "newer_results_omitted": dict(
        topic="filings",
        mistake="A report used an older quarter without mentioning a newer earnings release.",
        correction="State that a newer earnings release exists and link to it.",
        lesson="When a newer earnings release exists, make clear which quarter is shown.",
        applies_when="always",
        companion="newer_release",
    ),
    "interpretation_direction": dict(
        topic="growth",
        mistake="The chosen interpretation pointed the opposite way to the figures.",
        correction="Choose an interpretation that agrees with the sign of the figures.",
        lesson="Choose an interpretation that agrees with the direction of the figures.",
        applies_when="always",
        companion=None,
    ),
}


def digest(*parts: object) -> str:
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()


def clean(lesson: str) -> str:
    """One short line of advice. Figures belong in evidence, never in a lesson."""
    value = " ".join(lesson.split())
    if not 10 <= len(value) <= 240:
        raise ValueError("Write between 10 and 240 characters.")
    if not value.isprintable():
        raise ValueError("Remove unusual characters.")
    if re.search(r"[$%€£]|\d[\d,]*\.\d|\d{4,}", value):
        raise ValueError("Leave figures out. Reports take those from the evidence.")
    return value


def propose(engine: Engine) -> int:
    """Create one pending lesson per rule. A rejected lesson is not proposed again."""
    rows = query(
        engine,
        """SELECT DISTINCT ON (rule) id,rule FROM current_mistakes
        WHERE rule=ANY(:rules) AND state <> 'dismissed' ORDER BY rule,id""",
        rules=list(TEMPLATES),
    )
    return sum(
        add(
            engine,
            key=digest("rule", row["rule"]),
            company_id=None,
            rule=row["rule"],
            source_mistake_id=row["id"],
            reason=f"Proposed from mistake {row['id']}",
            **TEMPLATES[row["rule"]],
        )
        for row in rows
    )


def add(
    engine: Engine,
    *,
    key: str,
    company_id: int | None,
    topic: str,
    reason: str,
    rule: str | None = None,
    source_mistake_id: int | None = None,
    **content: str | None,
) -> int:
    content["lesson"] = clean(str(content["lesson"]))
    with engine.begin() as conn:
        lesson_id = conn.scalar(
            insert(lessons)
            .values(
                dedupe_key=key,
                company_id=company_id,
                topic=topic,
                rule=rule,
                source_mistake_id=source_mistake_id,
            )
            .on_conflict_do_nothing()
            .returning(lessons.c.id)
        )
        if lesson_id is None:
            return 0
        conn.execute(
            insert(lesson_versions).values(
                lesson_id=lesson_id,
                version=1,
                status="pending",
                confidence=0.5,
                action="propose",
                reason=reason,
                **content,
            )
        )
    return 1


def write_lesson(
    engine: Engine, lesson: str, *, company_id: int | None, topic: str, applies_when: str
) -> int:
    """A person's own lesson. It still waits for approval like any other."""
    if topic not in TOPICS or applies_when not in APPLIES:
        raise ValueError("Unknown topic or condition")
    value = clean(lesson)
    return add(
        engine,
        key=digest("written", company_id, value.lower()),
        company_id=company_id,
        topic=topic,
        reason="Written in the dashboard",
        mistake="Noted by the reviewer.",
        correction=value,
        lesson=value,
        applies_when=applies_when,
        companion=None,
    )


def review(
    engine: Engine,
    lesson_id: int,
    seen_version: int,
    action: str,
    reason: str = "",
    *,
    lesson: str | None = None,
    restore: int | None = None,
) -> int:
    """Append the next version. Fails if someone changed the lesson after it was shown."""
    with engine.begin() as conn:
        # Append-only rows cannot be locked by this login, so the primary key settles races.
        history = {
            r["version"]: dict(r)
            for r in conn.execute(
                select(lesson_versions).where(lesson_versions.c.lesson_id == lesson_id)
            ).mappings()
        }
        if not history or max(history) != seen_version:
            raise ValueError("This lesson has changed. Reload and review it again.")
        current = history[seen_version]
        values: Row = {k: current[k] for k in CONTENT}
        if action == "rollback":
            if restore not in history or restore == seen_version:
                raise ValueError("Choose an earlier version")
            old = history[restore]
            values = {k: old[k] for k in CONTENT}
            status, confidence = old["status"], old["confidence"]
            reason = reason or f"Restored version {restore}"
        elif action in ACTIONS:
            status = ACTIONS[action]
            confidence = 1 if status == "verified" else current["confidence"]
            if action == "correct":
                values["lesson"] = clean(lesson or "")
        else:
            raise ValueError("Unknown action")
        conn.execute(
            insert(lesson_versions).values(
                lesson_id=lesson_id,
                version=seen_version + 1,
                status=status,
                confidence=confidence,
                action=action,
                reason=reason.strip()[:500] or action.capitalize(),
                **values,
            )
        )
        if status == "verified" and current["status"] == "pending":
            # Approving a lesson confirms the mistake behind it.
            source = conn.scalar(
                select(lessons.c.source_mistake_id).where(lessons.c.id == lesson_id)
            )
            if source:
                conn.execute(
                    insert(feedback).values(
                        mistake_id=source, kind="confirmed", body="Confirmed by approving a lesson"
                    )
                )
    return seen_version + 1


def judge(
    engine: Engine,
    kind: str,
    body: str = "",
    *,
    mistake_ids: Iterable[int] = (),
    report_id: int | None = None,
) -> int:
    rows = [dict(report_id=report_id, mistake_id=i) for i in mistake_ids] or [
        dict(report_id=report_id, mistake_id=None)
    ]
    text = body.strip()[:2000]
    if kind == "comment" and not text:
        raise ValueError("Write a comment first.")
    with engine.begin() as conn:
        for row in rows:
            conn.execute(insert(feedback).values(kind=kind, body=text or kind, **row))
    return len(rows)


def weight(row: Row, now: datetime) -> float:
    """Usage is left out on purpose, or popular lessons would keep promoting themselves."""
    age = max(0.0, (now - row["last_supported"]).total_seconds() / 86400)
    return float(
        float(row["confidence"])
        * 0.5 ** (age / HALF_LIFE_DAYS)
        * (COMPANY_WEIGHT if row["company_id"] else 1)
        * (1 + math.log1p(row["support"]))
    )


def choose(rows: list[Row], signals: set[str], companions: set[str], now: datetime) -> Row:
    """Rank applicable lessons, keep one per topic and stay inside the budget."""
    ranked = sorted(
        (dict(r, score=round(weight(r, now), 6)) for r in rows),
        key=lambda r: (-r["score"], r["id"]),
    )
    chosen: list[Row] = []
    dropped: list[Row] = []
    used = 0
    for row in ranked:
        reason = None
        if row["status"] != "verified":
            reason = "not verified"
        elif row["companion"] and row["companion"] not in companions:
            reason = "nothing to add"
        elif row["applies_when"] not in signals and not (
            row["applies_when"] == "text_match" and row["overlap"] >= 2
        ):
            reason = "does not apply"
        elif any(c["topic"] == row["topic"] for c in chosen):
            reason = "same topic as a stronger lesson"
        elif len(chosen) == MAX_LESSONS or used + len(row["lesson"]) > MAX_CHARACTERS:
            reason = "over budget"
        if reason:
            dropped.append(dict(id=row["id"], version=row["version"], reason=reason))
            continue
        used += len(row["lesson"])
        chosen.append(
            {k: row[k] for k in ("id", "version", "topic", "lesson", "companion", "score")}
        )
    return dict(chosen=chosen, dropped=dropped)


def retrieve(
    engine: Engine,
    company_id: int,
    bundle: Row,
    companions: set[str],
    statuses: tuple[str, ...] = ("verified",),
) -> Row:
    """Statuses other than verified are only for comparison runs that save nothing."""
    rows = query(
        engine,
        """SELECT l.*, cardinality(ARRAY(
            SELECT unnest(tsvector_to_array(to_tsvector('english', l.lesson)))
            INTERSECT SELECT unnest(tsvector_to_array(to_tsvector('english', :evidence)))
        )) AS overlap FROM current_lessons l
        WHERE status=ANY(:statuses) AND (company_id IS NULL OR company_id=:company)
        ORDER BY l.id""",
        evidence=" ".join([*bundle["facts"].values(), *bundle["choices"].values()]),
        statuses=list(statuses),
        company=company_id,
    )
    signals = {"always"}
    if bundle["positives"]:
        signals.add("revenue_growth")
    if any("contracted" in text for text in bundle["choices"].values()):
        signals.add("revenue_decline")
    now = datetime.now(UTC)
    return choose([dict(r, status="verified") for r in rows], signals, companions, now)


def snapshot(memory: Row) -> list[list[int]]:
    """Versions never change, so ids and versions identify the exact text."""
    return sorted([c["id"], c["version"]] for c in memory["chosen"])


def outcomes(engine: Engine) -> list[Row]:
    """How often each approved lesson's mistake occurred before and after approval."""
    return query(
        engine,
        """WITH approved AS (
            SELECT l.id, l.rule, l.company_id, min(v.created_at) AS since
            FROM lessons l JOIN lesson_versions v ON v.lesson_id=l.id
            WHERE v.status='verified' AND l.rule IS NOT NULL GROUP BY l.id),
        latest AS (
            SELECT DISTINCT ON (report_id) report_id, checks FROM report_evaluations
            ORDER BY report_id, id DESC)
        SELECT a.id, a.rule, a.since,
            count(r.id) FILTER (WHERE r.created_at <  a.since) AS before_reports,
            count(r.id) FILTER (WHERE r.created_at <  a.since
                AND e.checks->a.rule->>'result'='failed') AS before_mistakes,
            count(r.id) FILTER (WHERE r.created_at >= a.since) AS after_reports,
            count(r.id) FILTER (WHERE r.created_at >= a.since
                AND e.checks->a.rule->>'result'='failed') AS after_mistakes
        FROM approved a CROSS JOIN latest e JOIN ai_reports r ON r.id=e.report_id
        WHERE (a.company_id IS NULL OR r.company_id=a.company_id)
            AND e.checks->a.rule->>'result' <> 'skipped'
        GROUP BY a.id,a.rule,a.since ORDER BY a.id""",
    )
