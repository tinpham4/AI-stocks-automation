"""Read-only local Streamlit application."""

from __future__ import annotations

import json
import os
from datetime import date
from html import escape
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from dotenv import load_dotenv
from plotly.subplots import make_subplots
from sqlalchemy.exc import SQLAlchemyError

from stock_intelligence.analytics import backtest, prices, query, statements
from stock_intelligence.db import create_database_engine
from stock_intelligence.learning_view import learning

st.set_page_config(
    page_title="Chipwatch · Market intelligence", layout="wide", initial_sidebar_state="collapsed"
)
load_dotenv(Path(__file__).with_name(".env"))
TEAL = "#08776d"
BLUE = "#546ac5"
RED = "#ba4b40"
SYMBOLS = {"AMD": "Advanced Micro Devices", "NVDA": "NVIDIA"}
st.html("""<style>
[data-testid="stMainBlockContainer"] {max-width:1400px;padding:2.4rem 3.8vw 4rem;}
header[data-testid="stHeader"] {background:transparent;height:1.8rem;}
[data-testid="stVerticalBlockBorderWrapper"],
[data-testid="stLayoutWrapper"] > div[style*="border: 1px"] {background:white;
}
[data-testid="stMetricValue"] {font-size:clamp(1.2rem,2vw,2rem);
font-weight:600;letter-spacing:-.04em}
[data-testid="stMetricLabel"] p {color:#526779;}
h1,h2,h3 {letter-spacing:-.04em}
.brand {display:flex;
align-items:center;gap:12px;font-size:23px;font-weight:750;letter-spacing:-.75px}
.brand small {font-size:13px;
font-weight:450;letter-spacing:.02em;color:#516777;border-left:1px solid #ccd7dc;padding-left:14px}
.mark {display:flex;
align-items:end;gap:3px;padding:7px;border-radius:10px;background:#102d3b;height:35px}
.mark i {display:block;width:5px;border-radius:1px;background:#67d7bd}
.eyebrow {font-size:12px;
color:#526779;letter-spacing:.08em;text-transform:uppercase;font-weight:600}
.company {font-size:clamp(21px,2.3vw,32px);font-weight:650;letter-spacing:-.04em}
.paper {font-size:16px;line-height:1.6;color:#203f55;}
[data-testid="stButtonGroup"] button {padding: .4rem .9rem}
@media(max-width:680px){.brand small{display:none}}
</style>""")


@st.cache_resource
def database():
    return create_database_engine(os.environ["DATABASE_READER_URL"])


@st.cache_data(ttl=180, max_entries=4, show_spinner=False)
def market(symbol):
    return prices(database(), symbol)


@st.cache_data(ttl=900, max_entries=4, show_spinner=False)
def quarters(symbol):
    return statements(database(), symbol)


@st.cache_data(ttl=90, max_entries=40, show_spinner=False)
def read(sql, **params):
    return query(database(), sql, **params)


def pct(value):
    return f"{value:+.2f}%" if pd.notna(value) else None


def layout(fig, height):
    fig.update_layout(
        height=height,
        margin=dict(l=5, t=12, r=10, b=10),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Arial", color="#506879", size=12),
        hovermode="x unified",
        legend=dict(orientation="h", y=1.09, x=0),
        hoverlabel=dict(bgcolor="white", font_size=13),
    )
    fig.update_xaxes(showgrid=False, showline=False, showspikes=False)
    fig.update_yaxes(gridcolor="#e6edf0", zeroline=False)
    st.plotly_chart(fig, theme=None, width="stretch", config={"displayModeBar": False})


def price_chart(df):
    left, right = st.columns([1, 1], vertical_alignment="center")
    left.markdown("#### Price & volume")
    window = (
        right.segmented_control(
            "Trading sessions", ["20D", "60D", "All"], default="All", label_visibility="collapsed"
        )
        or "All"
    )
    shown = df if window == "All" else df.tail(int(window[:-1]))
    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True, row_heights=[0.78, 0.22], vertical_spacing=0.08
    )
    for col, name, color in [
        ("close", "Close", TEAL),
        ("ma20", "20-day MA", BLUE),
        ("ma50", "50-day MA", "#c58a32"),
    ]:
        if shown[col].notna().any():
            fig.add_trace(
                go.Scatter(
                    x=shown.index,
                    y=shown[col],
                    mode="lines",
                    name=name,
                    line=dict(color=color, width=2.6 if col == "close" else 1.4),
                    hovertemplate="%{y:$,.2f}<extra></extra>",
                ),
                row=1,
                col=1,
            )
    colors = ["#85caba" if x >= 0 else "#e6aaa4" for x in shown.change]
    fig.add_trace(
        go.Bar(
            x=shown.index,
            y=shown.volume,
            marker_color=colors,
            name="Volume",
            showlegend=False,
            hovertemplate="%{y:,} shares<extra></extra>",
        ),
        row=2,
        col=1,
    )
    fig.update_yaxes(tickprefix="$", row=1, col=1)
    fig.update_xaxes(rangebreaks=[dict(bounds=["sat", "mon"])])
    layout(fig, 375)


def feed(symbol, limit=12):
    items = read(
        """SELECT n.title,n.url,n.publisher,n.published_at,max(a.sentiment) sentiment
        FROM news_articles n JOIN article_companies a ON n.id=a.article_id
        JOIN company_symbols s USING(company_id)
        WHERE s.symbol=:s GROUP BY n.id ORDER BY n.published_at DESC LIMIT :n""",
        s=symbol,
        n=limit,
    )
    if not items:
        st.info("No headlines saved yet.")
    for item in items:
        score = item["sentiment"]
        st.caption(
            f"{item['published_at']:%d %b %Y}  ·  {item['publisher']}"
            + (f"  ·  Provider sentiment {score:+.2f}" if score is not None else "")
        )
        st.link_button(item["title"], item["url"], type="tertiary")


def brief(symbol, compact=False):
    rows = read(
        """SELECT report,model,created_at FROM ai_reports JOIN company_symbols USING(company_id)
        WHERE symbol=:s ORDER BY created_at DESC LIMIT 20""",
        s=symbol,
    )
    if not rows:
        st.info("No validated report yet. Run make reports.")
        return
    idx = (
        0
        if compact
        else st.selectbox(
            "Saved reports",
            range(len(rows)),
            format_func=lambda i: rows[i]["created_at"].strftime("%Y-%m-%d %H:%M UTC"),
        )
    )
    row = rows[idx]
    data = row["report"]
    st.caption(f"{row['model']}  ·  {data['report_date']}  ·  Saved report")
    st.html('<div class="paper">' + escape(data["summary"]) + "</div>")
    st.markdown("**Interpretation**")
    st.write(data["interpretation"])
    if compact:
        st.caption("Open Daily report for evidence and sources.")
        return
    for key in [
        "market_performance",
        "financial_performance",
        "positive_developments",
        "news",
        "risks",
        "upcoming_events",
        "missing_information",
    ]:
        st.markdown("**" + key.replace("_", " ").capitalize() + "**")
        values = data[key] if isinstance(data[key], list) else [data[key]]
        for line in values or ["No verified items."]:
            st.html('<div class="paper">' + escape(line) + "</div>")
    for i, url in enumerate(data["sources"], 1):
        st.link_button(
            f"[{i}] {url.split('/')[-1] if i > 1 else 'Alpha Vantage daily prices'}",
            url,
            type="tertiary",
        )
    st.download_button(
        "Download JSON",
        json.dumps(data, indent=2),
        f"{symbol}-{data['report_date']}.json",
        mime="application/json",
    )


def overview(symbol, df, qs):
    if df.empty:
        st.info("No price history yet. Run make ingest-prices.")
        return
    p = df.iloc[-1]
    if (date.today() - df.index[-1]).days > 3:
        st.warning("The latest trading date is more than three calendar days old.")
    q = qs[0] if qs else {}
    with st.container(border=True):
        cards = st.columns(4)
        cards[0].metric("Closing price", f"${p['close']:,.2f}", pct(p["change"]))
        cards[1].metric("Trading volume", f"{p.volume / 1e6:,.2f}M")
        cards[2].metric(
            "Quarterly revenue",
            f"${q['Revenue'] / 1000000000:,.2f}B" if q else "—",
            (pct(q["YoY"]) + " YoY") if "YoY" in q else None,
        )
        cards[3].metric("Net margin", f"{q['Net margin']:.2f}%" if "Net margin" in q else "—")
    a, b = st.columns([2.1, 1])
    with a.container(border=True):
        price_chart(df)
        if pd.notna(p.volatility):
            st.caption(f"20-day volatility · {p.volatility:.2f}% annualized")
        st.caption(
            f"Unadjusted daily prices · last trading day {df.index[-1]} "
            f"· retrieved {p.source_retrieved_at:%Y-%m-%d %H:%M UTC}"
        )
    with b.container(border=True):
        st.markdown("#### Quarterly revenue")
        if qs:
            recent = qs[:6][::-1]
            st.caption(f"USD billions · {q['period']} ended {q['end']}")
            fig = go.Figure(
                go.Bar(
                    x=[r["period"].replace(" FY", "<br>") for r in recent],
                    y=[float(r["Revenue"]) / 1e9 for r in recent],
                    marker_color=["#a4d5ca"] * (len(recent) - 1) + [TEAL],
                    texttemplate="%{y:.1f}",
                    textposition="outside",
                    cliponaxis=False,
                )
            )
            fig.update_yaxes(
                rangemode="tozero", range=[0, max(float(r["Revenue"]) / 1e9 for r in recent) * 1.22]
            )
            layout(fig, 275)
            if "QoQ" in q:
                st.metric("Quarter-over-quarter growth", pct(q["QoQ"]))
            st.caption(f"SEC · filed {q['filed']} · Q4 derived from annual less nine months")
    a, b = st.columns(2)
    with a.container(border=True):
        st.markdown("#### Daily report")
        brief(symbol, True)
    with b.container(border=True):
        st.markdown("#### Latest headlines")
        feed(symbol, 3)


def financials(qs):
    if not qs:
        st.info("Run make ingest-sec for quarterly statements.")
        return
    st.subheader("Quarterly statements")
    st.caption(
        "US GAAP · USD millions except EPS, percentages and ratios. "
        "Q4 flows use annual less nine months. "
        "A blank cell indicates unavailable or conflicting data."
    )
    metrics = [
        "Revenue",
        "Gross profit",
        "Operating income",
        "Net income",
        "Diluted EPS",
        "Operating cash flow",
        "Cash",
        "Assets",
        "Liabilities",
        "Current assets",
        "Current liabilities",
        "Net margin",
        "Gross margin",
        "Operating margin",
        "Current ratio",
        "YoY",
        "QoQ",
    ]
    rows = []
    for q in qs:
        row = {"Quarter": q["period"], "End": q["end"], "Filed": q["filed"]}
        for key in metrics:
            ratio = key in ["Current ratio", "Diluted EPS"]
            percent = key in ["YoY", "QoQ"] or "margin" in key
            row[key + (" %" if percent else "")] = (
                round(float(q[key]) / (1 if ratio or percent else 1e6), 2)
                if q.get(key) is not None
                else None
            )
        rows.append(row)
    frame = pd.DataFrame(rows)
    st.dataframe(frame, hide_index=True, width="stretch")
    st.download_button("Download quarterly statements", frame.to_csv(index=False), "quarterly.csv")
    q = st.selectbox("Source quarter", qs, format_func=lambda x: x["period"])
    st.caption(f"{q['start']} through {q['end']}")
    for url in dict.fromkeys(q["sources"] + q.get("QoQ_sources", []) + q.get("YoY_sources", [])):
        st.link_button(url.split("/")[-1], url, type="tertiary")


def comparison():
    st.subheader("AMD and NVIDIA")
    series = {s: market(s) for s in SYMBOLS}
    if any(df.empty for df in series.values()):
        st.info("Load both issuers to compare.")
        return
    both = pd.concat([df.close.rename(s) for s, df in series.items()], axis=1).dropna()
    if both.empty or (both.iloc[0] <= 0).any():
        st.warning("No usable shared price interval.")
        return
    st.caption("Unadjusted closing prices indexed to 100 on the first shared trading day.")
    fig = go.Figure()
    for symbol, color in zip(SYMBOLS, [TEAL, BLUE], strict=True):
        fig.add_scatter(
            x=both.index,
            y=both[symbol] / both[symbol].iloc[0] * 100,
            name=symbol,
            line=dict(color=color, width=2.5),
        )
    layout(fig, 350)
    metrics = []
    for s in SYMBOLS:
        for q in quarters(s)[:1]:
            metrics.append(
                {
                    "Ticker": s,
                    "Fiscal period": q["period"],
                    "Period end": q["end"],
                    "Revenue ($M)": float(q["Revenue"]) / 1e6,
                    "YoY": pct(q.get("YoY")),
                    "QoQ": pct(q.get("QoQ")),
                    "Net margin": pct(q.get("Net margin")),
                }
            )
    st.dataframe(metrics, hide_index=True, width="stretch")


def library(symbol):
    st.subheader("Earnings and investor materials")
    docs = read(
        """SELECT d.id,d.kind,d.url,f.filing_date,d.sections->'guidance' AS guidance,
          d.sections->'segments' AS segments,d.sections->'pages' AS pages
          FROM source_documents d JOIN sec_filings f ON d.accession=f.accession_number
          JOIN company_symbols USING(company_id) WHERE symbol=:s
          ORDER BY f.filing_date DESC,d.kind""",
        s=symbol,
    )
    for doc in docs:
        with st.expander(f"{doc['kind']} · {doc['filing_date']}"):
            st.caption(f"Document ID {doc['id']}")
            st.link_button("Open original", doc["url"], key=f"source-{doc['id']}")
            for key in ["guidance", "segments"]:
                if doc[key]:
                    st.markdown("**" + key.title() + " · company excerpt**")
                    for line in doc[key]:
                        st.text(line)
            if doc["kind"] == "Transcript" and doc["pages"]:
                page = st.number_input("Page", 1, doc["pages"], key=f"p{doc['id']}")
                content = read(
                    "SELECT sections->'transcript'->>CAST(:page AS int) AS body "
                    "FROM source_documents WHERE id=:id",
                    id=doc["id"],
                    page=page - 1,
                )
                st.text(content[0]["body"])
    grids = read(
        """SELECT t.id, d.kind, d.id AS document, t.ordinal, t.parser
        FROM document_tables t JOIN source_documents d ON d.id=t.document_id
        JOIN sec_filings f ON d.accession=f.accession_number
        JOIN company_symbols USING(company_id) WHERE symbol=:s
        ORDER BY f.filing_date DESC,d.id,t.parser,t.ordinal""",
        s=symbol,
    )
    if grids:
        selected = st.selectbox(
            "Review an extracted table",
            grids,
            index=None,
            format_func=lambda g: (
                f"{g['kind']} · document {g['document']} · {g['parser']} · table {g['ordinal'] + 1}"
            ),
        )
        if selected:
            row = read(
                "SELECT markdown, structure FROM document_tables WHERE id=:id",
                id=selected["id"],
            )[0]
            st.caption("Check units, periods and footnotes against the original before use.")
            st.code(row["markdown"], language="markdown")
            st.download_button(
                "Download structure and context",
                json.dumps(row["structure"], indent=2),
                f"table-{selected['id']}.json",
                mime="application/json",
            )
    st.subheader("SEC filings")
    rows = read(
        """SELECT filing_date,form_type,report_date,items,accession_number,filing_url
        FROM sec_filings
        JOIN company_symbols USING(company_id) WHERE symbol=:s ORDER BY filing_date DESC""",
        s=symbol,
    )
    st.dataframe(
        rows,
        hide_index=True,
        column_config={
            "filing_url": st.column_config.LinkColumn("Document", display_text="Open SEC")
        },
        width="stretch",
    )


def research(df):
    st.subheader("Walk-forward test")
    st.caption("Experimental historical analysis · raw prices can distort returns around splits.")
    if len(df) < 51:
        st.info("At least 51 sessions required.")
        return
    st.write(
        "Each morning the model uses the previous close, momentum and volatility to "
        "estimate the open-to-close return. It fits only earlier sessions. "
        "Both simulated portfolios exit at the close."
    )
    fee = st.slider("Round-trip cost in basis points", 0, 50, 5)
    result = backtest(df, fee)
    if result.empty:
        st.info("No valid evaluation dates.")
        return
    a, b, c = st.columns(3)
    a.metric("Out-of-sample sessions", len(result))
    b.metric("Model mean absolute error", f"{(result.forecast - result.actual).abs().mean():.2%}")
    c.metric("Zero-return baseline error", f"{result.actual.abs().mean():.2%}")
    curves = ((1 + result[["strategy", "benchmark"]]).cumprod() - 1) * 100
    fig = go.Figure()
    for key, name, color in [
        ("strategy", "Ridge · forecast above cost", TEAL),
        ("benchmark", "Every session", BLUE),
    ]:
        fig.add_scatter(x=curves.index, y=curves[key], name=name, line=dict(color=color))
    fig.update_yaxes(ticksuffix="%")
    layout(fig, 320)
    st.caption(
        "40 training sessions minimum, expanding to 252. The small evaluation sample "
        "limits conclusions. No live predictions or orders."
    )
    st.download_button("Download test results", result.to_csv(), "walk-forward.csv")


def main():
    heading, select, refresh = st.columns([5, 2, 1], vertical_alignment="center")
    heading.html(
        '<div class="brand"><span class="mark"><i style="height:8px"></i>'
        '<i style="height:14px"></i><i style="height:21px"></i></span>Chipwatch '
        "<small>Market intelligence</small></div>"
    )
    symbol = (
        select.segmented_control(
            "Company", list(SYMBOLS), default="AMD", label_visibility="collapsed"
        )
        or "AMD"
    )
    if refresh.button("Refresh", icon=":material/refresh:"):
        st.cache_data.clear()
    view = (
        st.segmented_control(
            "Workspace",
            [
                "Overview",
                "Financials",
                "Compare",
                "News",
                "Filings",
                "Daily report",
                "Research",
                "Learning",
                "Activity",
            ],
            default="Overview",
            label_visibility="collapsed",
        )
        or "Overview"
    )
    if view == "Compare":
        comparison()
        return
    if view == "Learning":
        learning(database(), SYMBOLS, {"AMD": TEAL, "NVDA": BLUE})
        return
    if view == "Activity":
        st.subheader("Local notifications")
        for row in read(
            "SELECT created_at,category,message FROM notifications "
            "ORDER BY created_at DESC LIMIT 30"
        ):
            st.text(f"{row['created_at']:%b %d · %H:%M UTC}   {row['message']}")
        st.subheader("Job history")
        st.dataframe(
            read("""SELECT pipeline_name,provider,started_at,status,records_seen,records_upserted
            FROM ingestion_runs ORDER BY started_at DESC LIMIT 35"""),
            hide_index=True,
            width="stretch",
        )
        return
    st.html(
        f'<div class="eyebrow">NASDAQ · {symbol}</div><div class="company">{SYMBOLS[symbol]}</div>'
    )
    if view == "Overview":
        overview(symbol, market(symbol), quarters(symbol))
    elif view == "Financials":
        financials(quarters(symbol))
    elif view == "Daily report":
        brief(symbol)
    elif view == "News":
        feed(symbol, 30)
    elif view == "Filings":
        library(symbol)
    elif view == "Research":
        research(market(symbol))


try:
    main()
except (SQLAlchemyError, KeyError):
    st.error("Database unavailable. Check Docker, DATABASE_READER_URL and the latest migration.")
