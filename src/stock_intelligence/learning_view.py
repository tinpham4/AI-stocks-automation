"""Learning tab. Reads with the reader login and writes only through the reviewer login."""

from __future__ import annotations

import os
from collections.abc import Callable
from html import escape
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from sqlalchemy import Engine
from sqlalchemy.exc import IntegrityError

from stock_intelligence.analytics import Row, query
from stock_intelligence.db import create_database_engine
from stock_intelligence.forecasts import ENOUGH, metrics
from stock_intelligence.memory import (
    ACTIONS,
    APPLIES,
    TOPICS,
    judge,
    outcomes,
    review,
    write_lesson,
)

RULES = {
    "supported_text": "Text did not match its evidence",
    "price_matches": "Price figures differ from stored prices",
    "financials_match": "Financial figures differ from the filings",
    "interpretation_direction": "Interpretation contradicts the figures",
    "margin_decline_omitted": "Growth shown without the margin fall",
    "price_led": "One day's price move led the report",
    "newer_results_omitted": "Newer earnings release not mentioned",
    "filing_not_loaded": "A public filing was not loaded",
    "price_stale": "Older closing price than expected",
    "source_job_missed": "A source job had not run",
    "report_attempt_failed": "Report attempt failed",
}
CATEGORIES = {
    "ingestion": "Data ingestion",
    "calculation": "Calculation",
    "evidence_gap": "Missing evidence",
    "interpretation": "AI interpretation",
    "service": "Service or API",
}
STATES = {"needs_review": "Needs review", "confirmed": "Confirmed", "dismissed": "Dismissed"}


@st.cache_resource
def reviewer(url: str) -> Engine:
    return create_database_engine(url)


def share(part: int, whole: int) -> str:
    return f"{part / whole:.0%} ({part} of {whole})" if whole else "Not enough data"


def table(title: str, note: str, rows: list[tuple[str, str]]) -> None:
    body = "".join(
        f"<tr><th scope='row'>{escape(k)}</th><td>{escape(v)}</td></tr>" for k, v in rows
    )
    st.html(
        f"<table class='facts'><caption>{escape(title)} <span>{escape(note)}</span></caption>"
        f"<tbody>{body}</tbody></table>"
    )


def act(message: str, change: Callable[[], Any]) -> None:
    try:
        change()
    except ValueError as exc:
        st.warning(str(exc))
        return
    except IntegrityError:
        st.warning("This has already changed. Reload and try again.")
        return
    st.session_state["learning_message"] = message
    st.cache_data.clear()
    st.rerun()


def summary(engine: Engine) -> None:
    row = query(
        engine,
        """SELECT
        (SELECT count(*) FROM current_lessons WHERE status='verified') AS verified,
        (SELECT count(*) FROM current_lessons WHERE status='pending') AS pending,
        (SELECT count(*) FROM current_lessons WHERE status='archived') AS archived,
        (SELECT count(*) FROM current_mistakes WHERE state<>'dismissed') AS mistakes,
        (SELECT count(*) FROM current_mistakes WHERE state<>'dismissed'
            AND report_id IS NOT NULL) AS in_reports,
        (SELECT count(*) FROM current_mistakes m WHERE state<>'dismissed'
            AND report_id IS NOT NULL AND EXISTS (SELECT 1 FROM current_mistakes o
            WHERE o.pattern=m.pattern AND o.state<>'dismissed'
            AND o.report_id < m.report_id)) AS repeats,
        (SELECT count(*) FROM ai_report_runs WHERE status='published') AS published,
        (SELECT count(*) FROM ai_report_runs WHERE status<>'started') AS attempts""",
    )[0]
    table(
        "So far",
        "all reports",
        [
            ("Verified lessons", str(row["verified"])),
            ("Waiting for review", str(row["pending"])),
            ("Archived lessons", str(row["archived"])),
            ("Detected mistakes", str(row["mistakes"])),
            ("Repeated mistakes", share(row["repeats"], row["in_reports"])),
            ("Reports that passed validation", share(row["published"], row["attempts"])),
        ],
    )
    st.caption(
        "A repeated mistake is the same problem found in an earlier report. "
        "Reports on the same quarter often repeat for the same reason."
    )


def lesson_text(row: Row, names: dict[int, str]) -> None:
    st.text(row["lesson"])
    scope = names.get(row["company_id"], "Both companies")
    used = (
        f"used {row['times_retrieved']} times, last on {row['last_used']:%b %-d, %Y}"
        if row["times_retrieved"]
        else "not used yet"
    )
    st.caption(
        f"{scope} · {APPLIES[row['applies_when']]} · "
        f"confidence {float(row['confidence']):.0%} · {used}"
    )


def lesson_details(engine: Engine, row: Row) -> list[Row]:
    st.markdown("**Mistake**")
    st.text(row["mistake"])
    st.markdown("**Correction**")
    st.text(row["correction"])
    if row["companion"]:
        st.caption("Python also adds the missing fact to the report whenever this lesson applies.")
    if row["source_mistake_id"]:
        source = query(
            engine,
            "SELECT report_id,evidence FROM report_mistakes WHERE id=:i",
            i=row["source_mistake_id"],
        )[0]
        st.markdown(f"**Evidence** from report {source['report_id']}")
        st.json(source["evidence"], expanded=False)
    history = query(
        engine,
        """SELECT version,created_at,action,status,lesson,reason,changed_by
        FROM lesson_versions WHERE lesson_id=:i ORDER BY version DESC""",
        i=row["id"],
    )
    if len(history) > 1:
        st.markdown("**History**")
        st.dataframe(history, hide_index=True, width="stretch")
    return history


def lesson_form(writer: Engine, row: Row, history: list[Row]) -> None:
    number, version = row["id"], row["version"]
    with st.form(f"lesson-{number}-{version}", border=False):
        wording = st.text_input("Lesson wording", row["lesson"], max_chars=240)
        reason = st.text_input("Reason (optional)", max_chars=500)
        restore = None
        if len(history) > 1:
            restore = st.selectbox(
                "Earlier version",
                [h["version"] for h in history[1:]],
                index=None,
                placeholder="Choose one to restore",
            )
        labels = {
            "pending": {"approve": "Approve", "reject": "Reject"},
            "verified": {"archive": "Archive"},
        }.get(row["status"], {})
        labels |= {"correct": "Save wording and approve"}
        if len(history) > 1:
            labels["rollback"] = "Restore version"
        pressed = None
        with st.container(horizontal=True):
            for action, label in labels.items():
                if st.form_submit_button(label, key=f"{action}-{number}-{version}"):
                    pressed = action
    if pressed == "correct" and " ".join(wording.split()) == row["lesson"]:
        st.warning("Change the wording first.")
    elif pressed:
        if pressed == "approve" and " ".join(wording.split()) != row["lesson"]:
            st.warning("The wording was changed. Use Save wording and approve.")
            return
        done = ACTIONS.get(pressed, "restored")
        act(
            f"Lesson {number} {done}.",
            lambda: review(
                writer, number, version, pressed, reason, lesson=wording, restore=restore
            ),
        )


def lesson_section(
    engine: Engine, writer: Engine | None, names: dict[int, str], title: str, statuses: list[str]
) -> None:
    rows = query(
        engine,
        "SELECT * FROM current_lessons WHERE status=ANY(:s) ORDER BY changed_at DESC,id",
        s=statuses,
    )
    st.markdown(f"### {title}")
    if not rows:
        st.caption("None yet.")
    for row in rows:
        suffix = "" if len(statuses) == 1 else f" ({row['status']})"
        lesson_text(row, names)
        with st.expander(f"Lesson {row['id']} details{suffix}"):
            history = lesson_details(engine, row)
            if writer:
                lesson_form(writer, row, history)


def mistakes(engine: Engine, writer: Engine | None, names: dict[int, str]) -> None:
    st.markdown("### Detected mistakes")
    rows = query(
        engine,
        """SELECT rule,pattern,category,company_id,state,count(*) AS times,
        max(detected_at) AS latest,array_agg(id ORDER BY id) AS ids,
        (array_agg(root_cause ORDER BY id DESC))[1] AS cause,
        (array_agg(evidence ORDER BY id DESC))[1] AS evidence
        FROM current_mistakes GROUP BY rule,pattern,category,company_id,state
        ORDER BY latest DESC,pattern""",
    )
    if not rows:
        st.caption("None yet.")
        return
    st.dataframe(
        [
            {
                "Problem": RULES.get(r["rule"], r["rule"]),
                "Company": names[r["company_id"]],
                "Type": CATEGORIES[r["category"]],
                "Status": STATES[r["state"]],
                "Times": r["times"],
                "Latest (UTC)": r["latest"],
            }
            for r in rows
        ],
        hide_index=True,
        width="stretch",
        column_config={
            "Latest (UTC)": st.column_config.DatetimeColumn(format="MMM D, HH:mm"),
        },
    )
    chosen = st.selectbox(
        "Look at a mistake",
        rows,
        index=None,
        placeholder="Choose one",
        format_func=lambda r: (
            f"{names[r['company_id']]}: {RULES.get(r['rule'], r['rule'])} "
            f"({STATES[r['state']].lower()})"
        ),
    )
    if not chosen:
        return
    st.text(chosen["cause"])
    st.json(chosen["evidence"])
    if not writer:
        return
    with st.form("verdict", border=False):
        note = st.text_input("Note (optional)", max_chars=2000)
        with st.container(horizontal=True):
            confirm = st.form_submit_button("Confirm mistake")
            dismiss = st.form_submit_button("Not a mistake")
    if confirm or dismiss:
        kind = "confirmed" if confirm else "dismissed"
        act(
            f"Marked as {kind}.",
            lambda: judge(writer, kind, note, mistake_ids=chosen["ids"]),
        )


def progress(engine: Engine) -> None:
    st.markdown("### Did approved lessons help?")
    rows = outcomes(engine)
    if not any(r["after_reports"] for r in rows):
        st.caption("Not enough data. This needs reports made after a lesson was approved.")
        return
    st.dataframe(
        [
            {
                "Mistake": RULES.get(r["rule"], r["rule"]),
                "Before approval": share(r["before_mistakes"], r["before_reports"]),
                "After approval": share(r["after_mistakes"], r["after_reports"]),
            }
            for r in rows
        ],
        hide_index=True,
        width="stretch",
    )
    st.caption(
        "Counts reports where the check could run. Reports on the same quarter are not independent."
    )


def forecast_section(engine: Engine, symbols: dict[str, str], colors: dict[str, str]) -> None:
    st.markdown("### Live forecasts")
    st.caption(
        "Experimental. Made before each session and scored after it. Backtests are not included."
    )
    rows = query(
        engine,
        """SELECT s.symbol,f.target_date,f.predicted_return,f.model_version,f.created_at,
        o.status,o.actual_return,o.error,o.direction_correct FROM forecasts f
        JOIN company_symbols s ON s.company_id=f.company_id AND s.is_primary AND s.valid_to IS NULL
        LEFT JOIN forecast_outcomes o ON o.forecast_id=f.id ORDER BY f.target_date,s.symbol""",
    )
    if not rows:
        st.info("No live forecasts yet.")
        return
    cards = []
    for symbol in symbols:
        scored = [r for r in rows if r["symbol"] == symbol and r["status"] == "scored"]
        result = metrics(scored)
        if not scored:
            continue
        card = {
            "Company": symbol,
            "Sessions": result["count"],
            "Average error": f"{result['mae']:.2%}",
            "Zero forecast": f"{result['zero_mae']:.2%}",
            "RMSE": f"{result['rmse']:.2%}",
            "Zero RMSE": f"{result['zero_rmse']:.2%}",
            "Direction right": "–" if result["direction"] is None else f"{result['direction']:.0%}",
        }
        cards.append(card)
    if cards:
        st.dataframe(cards, hide_index=True, width="stretch")
        fewest = min(c["Sessions"] for c in cards)
        if fewest < ENOUGH:
            st.caption(f"{fewest} scored sessions is too few to judge the model.")
        fig = go.Figure()
        for symbol in symbols:
            scored = [r for r in rows if r["symbol"] == symbol and r["status"] == "scored"]
            if len(scored) < 2:
                continue
            days = [r["target_date"] for r in scored]
            for column, label, dash in [
                ("error", "model", "solid"),
                ("actual_return", "zero forecast", "dot"),
            ]:
                running = pd.Series([abs(float(r[column])) for r in scored]).expanding().mean()
                fig.add_scatter(
                    x=days,
                    y=running * 100,
                    name=f"{symbol} {label}",
                    mode="lines",
                    line=dict(color=colors.get(symbol), dash=dash, width=2),
                    hovertemplate="%{y:.2f}%",
                )
        if fig.data:
            fig.update_layout(
                height=300,
                margin=dict(l=48, r=16, t=36, b=36),
                hovermode="x unified",
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
                legend=dict(orientation="h", y=1.15, x=0),
            )
            fig.update_yaxes(ticksuffix="%", rangemode="tozero", gridcolor="#e6e6e2")
            fig.update_xaxes(showgrid=False, tickformat="%b %-d", nticks=7)
            st.markdown("**Average error so far**")
            st.plotly_chart(fig, theme=None, width="stretch", config={"displayModeBar": False})
    else:
        st.caption("No session has been scored yet.")
    st.dataframe(
        [
            {
                "Session": r["target_date"],
                "Company": r["symbol"],
                "Forecast": f"{float(r['predicted_return']):+.2%}",
                "Actual": "–"
                if r["actual_return"] is None
                else f"{float(r['actual_return']):+.2%}",
                "Status": {None: "Waiting", "scored": "Scored", "void": "No session"}[r["status"]],
                "Model": r["model_version"],
            }
            for r in rows[::-1][:20]
        ],
        hide_index=True,
        width="stretch",
    )


def write(engine: Engine, writer: Engine, names: dict[int, str]) -> None:
    st.markdown("### Add your own")
    with st.expander("Write a lesson"), st.form("write-lesson", border=False, clear_on_submit=True):
        text = st.text_input("Lesson", max_chars=240, help="Advice only. Leave figures out.")
        company = st.selectbox(
            "Company", [None, *names], format_func=lambda i: names.get(i, "Both companies")
        )
        topic = st.selectbox("Topic", TOPICS, format_func=str.capitalize)
        when = st.selectbox("Use it", list(APPLIES), format_func=APPLIES.__getitem__)
        if st.form_submit_button("Add to review list"):

            def save() -> None:
                if not write_lesson(
                    writer, text, company_id=company, topic=topic, applies_when=when
                ):
                    raise ValueError("That lesson already exists.")

            act("Added. Approve it above before reports can use it.", save)
    with (
        st.expander("Comment on a report"),
        st.form("comment", border=False, clear_on_submit=True),
    ):
        recent = query(
            engine,
            "SELECT id,company_id,report_date FROM ai_reports ORDER BY id DESC LIMIT 20",
        )
        report = st.selectbox(
            "Report",
            recent,
            format_func=lambda r: f"{names[r['company_id']]}, {r['report_date']} (#{r['id']})",
        )
        comment = st.text_area("What was wrong or missing?", max_chars=2000)
        if st.form_submit_button("Save comment") and report:
            act("Comment saved.", lambda: judge(writer, "comment", comment, report_id=report["id"]))
    comments = query(
        engine,
        """SELECT f.created_at,f.report_id,f.body FROM report_feedback f
        WHERE kind='comment' ORDER BY id DESC LIMIT 10""",
    )
    if comments:
        st.dataframe(comments, hide_index=True, width="stretch")


def learning(engine: Engine, symbols: dict[str, str], colors: dict[str, str]) -> None:
    st.markdown("## Learning")
    message = st.session_state.pop("learning_message", None)
    if message:
        st.success(message)
    url = os.getenv("DATABASE_REVIEWER_URL")
    writer = reviewer(url) if url else None
    if not writer:
        st.info("Viewing only. Run make reviewer, then make start, to review lessons here.")
    names = {
        r["company_id"]: r["symbol"]
        for r in query(
            engine,
            "SELECT company_id,symbol FROM company_symbols WHERE is_primary AND valid_to IS NULL",
        )
    }
    summary(engine)
    lesson_section(engine, writer, names, "Waiting for your review", ["pending"])
    lesson_section(engine, writer, names, "Verified lessons", ["verified"])
    progress(engine)
    mistakes(engine, writer, names)
    forecast_section(engine, symbols, colors)
    lesson_section(engine, writer, names, "Archived and rejected", ["archived", "rejected"])
    if writer:
        write(engine, writer, names)
