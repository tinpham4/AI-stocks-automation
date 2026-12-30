"""Read-only local Streamlit application."""

from __future__ import annotations

import json
import os
import re
from datetime import date, timedelta
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from dotenv import load_dotenv
from plotly.subplots import make_subplots
from sqlalchemy.exc import SQLAlchemyError

from stock_intelligence.analytics import backtest, prices, query, statements
from stock_intelligence.db import create_database_engine

st.set_page_config(page_title="Chipwatch", layout="wide", initial_sidebar_state="collapsed")
load_dotenv(Path(__file__).with_name(".env"))
INK = "#16181d"
MUTED = "#63666d"
RULE = "#d9d9d5"
SYMBOLS = {"AMD": "Advanced Micro Devices", "NVDA": "NVIDIA"}
# A company keeps its color on every chart.
COLORS = {"AMD": "#d9541e", "NVDA": "#2a52be"}
FONT = "'Helvetica Neue', Helvetica, Arial, sans-serif"
CHART = {"displayModeBar": False}
st.html("""<style>
.stApp, .stApp button, .stApp input, .stApp p, .stApp h2, .stApp h3 {
  font-family:'Helvetica Neue',Helvetica,Arial,sans-serif}
[data-testid="stMainBlockContainer"] {max-width:1240px;padding:1.5rem 2rem 4rem}
header[data-testid="stHeader"] {background:transparent;height:1.5rem}
.stApp h2 {font-size:26px;font-weight:700;letter-spacing:-.02em;padding:0 0 4px}
.stApp h3 {font-size:16px;font-weight:700;letter-spacing:0;padding:8px 0 2px}
.stApp [data-testid="stCaptionContainer"] {opacity:1;color:#63666d}
.stApp [data-testid="stCaptionContainer"] p {font-size:13px;color:#63666d;line-height:1.45}

/* Masthead and navigation */
.st-key-masthead {border-bottom:2px solid #16181d;padding-bottom:8px}
.wordmark {font-size:20px;font-weight:700;letter-spacing:-.02em;line-height:32px}
.st-key-masthead [data-testid="stButtonGroup"] button,
.st-key-views [data-testid="stButtonGroup"] button,
.st-key-window [data-testid="stButtonGroup"] button {
  border:0;border-radius:0;background:none;color:#63666d;padding:4px 0;margin:0 20px 0 0;
  min-height:32px;box-shadow:inset 0 0 0 transparent}
.stApp [data-testid="stButtonGroup"] button:hover {color:#16181d}
.stApp [data-testid="stButtonGroup"] button[aria-checked="true"] {
  color:#16181d;background:none !important;box-shadow:inset 0 -2px 0 #16181d}
.stApp [data-testid="stButtonGroup"] button:focus-visible {
  outline:2px solid #16181d;outline-offset:2px}
.st-key-masthead [data-testid="stButtonGroup"] button p {font-size:15px}
.st-key-window [data-testid="stButtonGroup"] button {min-height:24px;margin:0 0 0 16px;padding:0}
.st-key-window [data-testid="stButtonGroup"] button p {font-size:13px}
.st-key-views [data-testid="stButtonGroup"] > div,
.st-key-views [role="radiogroup"] {
  flex-wrap:nowrap;overflow-x:auto;max-width:100%;scrollbar-width:none}
.st-key-views [data-testid="stButtonGroup"] button {flex:none}

/* Quote */
.quote {display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 18px;margin-top:10px}
.quote .name {flex-basis:100%;font-size:17px;font-weight:700}
.quote .name span {font-weight:400;color:#63666d}
.quote .last {font-size:clamp(44px,6vw,68px);font-weight:700;letter-spacing:-.045em;line-height:1}
.quote .move {font-size:20px;font-weight:500}
.quote .when {font-size:13px;color:#63666d}
.up {color:#1c7a3e}.down {color:#b3261e}

/* Label and value tables */
.facts {width:100%;border-collapse:collapse;font-size:14px;margin:0 0 18px}
.facts caption {text-align:left;font-weight:700;font-size:14px;padding:0 0 6px;
  border-bottom:1px solid #16181d}
.facts caption span {font-weight:400;color:#63666d}
.facts th,.facts td {padding:6px 0;border:0;border-bottom:1px solid #e6e6e2}
.facts th {font-weight:400;color:#63666d;text-align:left}
.facts td {text-align:right;font-weight:500;font-variant-numeric:tabular-nums}

/* Financial statements */
.scroll {overflow-x:auto}
.statement {border-collapse:separate;border-spacing:0;font-size:14px;width:100%;
  font-variant-numeric:tabular-nums}
.statement th,.statement td {padding:7px 0 7px 22px;text-align:right;white-space:nowrap;
  border:0;border-bottom:1px solid #e6e6e2}
.statement thead th {font-weight:700;border-bottom:1px solid #16181d;vertical-align:bottom}
.statement thead small {display:block;font-weight:400;font-size:12px;color:#63666d}
.statement th:first-child {position:sticky;left:0;background:#fff;text-align:left;
  padding:7px 12px 7px 0;font-weight:400}
.statement tr.group th {font-weight:700;padding-top:20px;border-bottom:1px solid #16181d}
.statement:not(.pair) tbody td:nth-child(2) {font-weight:700}
.st-key-result {max-width:420px}

/* Expanders as ruled rows */
[data-testid="stExpander"] details {border:0;border-bottom:1px solid #e6e6e2;border-radius:0}
[data-testid="stExpander"] summary {padding-left:0}
[data-testid="stExpander"] summary:hover {background:none;text-decoration:underline}
.st-key-materials {gap:0;border-top:1px solid #16181d}

/* Headlines, reports, sources */
.stApp .items {list-style:none;margin:4px 0 0;padding:0}
.stApp .items li {margin:0;padding:10px 0;border-bottom:1px solid #e6e6e2;
  font-size:15px;line-height:1.4}
.stApp .items li:first-child {border-top:1px solid #16181d}
.items small {display:block;font-size:13px;color:#63666d;margin-top:2px}
.stApp .items a,.stApp .report a {color:#16181d;text-decoration:none}
.stApp .items a:hover,.stApp .report a:hover {text-decoration:underline}
.log li {display:grid;grid-template-columns:110px 1fr;gap:16px;font-size:14px}
.log small {margin:0}
.items.wide li {display:grid;grid-template-columns:110px 1fr;gap:16px}
.report {max-width:900px;font-size:16px;line-height:1.55}
.report section {display:grid;grid-template-columns:190px 1fr;gap:24px;
  border-top:1px solid #d9d9d5;padding:14px 0}
.report h4 {font-size:14px;font-weight:700;margin:0;padding:2px 0 0;letter-spacing:0}
.report p {margin:0 0 8px;font-size:16px;line-height:1.55}
.report p:last-child {margin:0}
.report .lead {font-size:21px;line-height:1.4;font-weight:500;margin:8px 0 20px}
.stApp .report a.ref {font-size:12px;color:#63666d;vertical-align:2px}
.short p {margin:0 0 10px;font-size:15px;line-height:1.5}
.short {border-top:1px solid #16181d;padding-top:10px;margin-top:4px}
@media(max-width:680px){
  .st-key-views [data-testid="stButtonGroup"] > div,
  .st-key-views [role="radiogroup"] {flex-wrap:wrap}
  .statement.pair thead th {white-space:normal}
  .statement.pair th,.statement.pair td {padding-left:10px}
  .statement.pair th:first-child {padding-left:0}
  [data-testid="stMainBlockContainer"] {padding:1.25rem 1rem 3rem}
  .report section,.log li,.items.wide li {grid-template-columns:1fr;gap:2px}
}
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


def day(value):
    return f"{value:%b} {value.day}, {value:%Y}"


def link(url, label, css=""):
    """External link. Anything that is not http(s) is shown as plain text."""
    if urlsplit(url).scheme not in ("http", "https"):
        return escape(label)
    return (
        f'<a class="{css}" href="{escape(url, quote=True)}" target="_blank" '
        f'rel="noopener noreferrer">{escape(label)}</a>'
    )


def facts(title, note, rows):
    body = "".join(
        f"<tr><th scope='row'>{escape(label)}</th><td>{escape(value)}</td></tr>"
        for label, value in rows
        if value
    )
    st.html(
        f"<table class='facts'><caption>{escape(title)} <span>{escape(note)}</span></caption>"
        f"<tbody>{body}</tbody></table>"
    )


def span(index):
    """Date axis limits that stop at the data instead of the next round date."""
    return [index[0] - timedelta(days=1), index[-1] + timedelta(days=1)]


def layout(fig, height, right=12):
    fig.update_layout(
        height=height,
        margin=dict(l=4, t=14, r=right, b=8),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family=FONT, color=MUTED, size=12),
        hovermode="x unified",
        showlegend=False,
        hoverlabel=dict(bgcolor="white", bordercolor=RULE, font_size=13, font_color=INK),
        bargap=0.25,
    )
    # automargin keeps tick labels inside the figure at any width.
    fig.update_xaxes(showgrid=False, showline=True, linecolor=INK, automargin=True)
    fig.update_yaxes(gridcolor="#e6e6e2", zeroline=False, automargin=True)
    st.plotly_chart(fig, theme=None, width="stretch", config=CHART)


def end_labels(fig, ends, gap):
    """Name each line at its right end, nudging labels apart when they would collide."""
    placed = None
    for x, y, text, color in sorted(ends, key=lambda e: e[1]):
        spot = y if placed is None else max(y, placed + gap)
        placed = spot
        fig.add_annotation(
            x=x,
            y=spot,
            text=text,
            showarrow=False,
            xanchor="left",
            xshift=7,
            font=dict(color=color, size=12),
        )


def price_chart(symbol, df):
    left, right = st.columns([1, 1], vertical_alignment="center")
    left.markdown("### Price and volume")
    window = (
        right.container(key="window", horizontal_alignment="right").segmented_control(
            "Trading sessions",
            ["20D", "60D", "All"],
            default="All",
            label_visibility="collapsed",
        )
        or "All"
    )
    shown = df if window == "All" else df.tail(int(window[:-1]))
    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True, row_heights=[0.82, 0.18], vertical_spacing=0.06
    )
    ends = []
    for col, name, line in [
        ("ma50", "50-day", dict(color="#8b8e94", width=1.3, dash="dot")),
        ("ma20", "20-day", dict(color="#63666d", width=1.3)),
        ("close", "Close", dict(color=COLORS[symbol], width=2.2)),
    ]:
        points = shown[col].dropna()
        if points.empty:
            continue
        fig.add_scatter(
            x=points.index,
            y=points,
            mode="lines",
            name=name,
            line=line,
            hovertemplate="%{y:$,.2f}",
            row=1,
            col=1,
        )
        label = f"<b>{name}</b>" if col == "close" else name
        ends.append((points.index[-1], points.iloc[-1], label, INK if col == "close" else MUTED))
    values = shown[["close", "ma20", "ma50"]]
    end_labels(fig, ends, (values.max().max() - values.min().min()) * 0.075)
    fig.add_bar(
        x=shown.index,
        y=shown.volume,
        marker_color="#b9bbbf",
        name="Volume",
        hovertemplate="%{y:,} shares",
        row=2,
        col=1,
    )
    fig.update_yaxes(tickprefix="$", nticks=6, row=1, col=1)
    fig.update_yaxes(nticks=3, row=2, col=1)
    fig.update_xaxes(
        range=span(shown.index),
        rangebreaks=[dict(bounds=["sat", "mon"])],
        tickformat="%b %-d",
        hoverformat="%b %-d, %Y",
    )
    fig.update_xaxes(nticks=7, row=2, col=1)
    layout(fig, 420, right=54)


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
        return
    full = limit > 3
    body = ""
    for item in items:
        when, score = day(item["published_at"]), item["sentiment"]
        source = escape(item["publisher"]) + (
            f", provider sentiment {score:+.2f}" if score is not None else ""
        )
        title = link(item["url"], item["title"])
        body += (
            f"<li><small>{when}</small><div>{title}<small>{source}</small></div></li>"
            if full
            else f"<li>{title}<small>{when}, {source}</small></li>"
        )
    st.html(f'<ul class="items{" wide" if full else ""}">{body}</ul>')


def cited(text, sources):
    """Escape report text and turn [n] into a link to source n."""

    def replace(match):
        number = int(match[1])
        if not 1 <= number <= len(sources):
            return match[0]
        return link(sources[number - 1], match[0], "ref")

    return re.sub(r"\[(\d+)\]", replace, escape(text))


def source_name(url):
    if "alphavantage" in url:
        return "Alpha Vantage daily prices"
    parts = urlsplit(url)
    return f"{parts.path.rstrip('/').split('/')[-1] or 'Home page'} ({parts.netloc})"


def brief(symbol, compact=False):
    rows = read(
        """SELECT report,model,created_at FROM ai_reports JOIN company_symbols USING(company_id)
        WHERE symbol=:s ORDER BY created_at DESC LIMIT 20""",
        s=symbol,
    )
    if not rows:
        st.info("No validated report yet. Run make reports.")
        return
    if compact:
        data = rows[0]["report"]
        st.html(
            f"<div class='report short'><p>{cited(data['summary'], data['sources'])}</p>"
            f"<p>{cited(data['interpretation'], data['sources'])}</p></div>"
        )
        st.caption(
            f"Written by {rows[0]['model']} for {day(date.fromisoformat(data['report_date']))}. "
            "Evidence and sources are in Daily report."
        )
        return
    title, picker = st.columns([2, 1], vertical_alignment="bottom")
    idx = picker.selectbox(
        "Saved reports",
        range(len(rows)),
        format_func=lambda i: rows[i]["created_at"].strftime("%b %-d, %Y, %H:%M UTC"),
    )
    row = rows[idx]
    data, sources = row["report"], row["report"]["sources"]
    title.markdown("## Daily report")
    title.caption(f"{day(date.fromisoformat(data['report_date']))}, written by {row['model']}")
    body = f"<p class='lead'>{cited(data['summary'], sources)}</p>"
    for key in [
        "interpretation",
        "market_performance",
        "financial_performance",
        "positive_developments",
        "news",
        "risks",
        "upcoming_events",
        "missing_information",
    ]:
        values = data[key] if isinstance(data[key], list) else [data[key]]
        lines = "".join(f"<p>{cited(v, sources)}</p>" for v in values or ["No verified items."])
        heading = key.replace("_", " ").capitalize()
        body += f"<section><h4>{heading}</h4><div>{lines}</div></section>"
    listed = "".join(
        f"<p>[{i}] {link(url, source_name(url))}</p>" for i, url in enumerate(sources, 1)
    )
    st.html(
        f"<div class='report'>{body}<section><h4>Sources</h4><div>{listed}</div></section></div>"
    )
    st.download_button(
        "Download JSON",
        json.dumps(data, indent=2),
        f"{symbol}-{data['report_date']}.json",
        mime="application/json",
    )


def quote(symbol, df):
    p = df.iloc[-1]
    move = ""
    if len(df) > 1 and pd.notna(p["change"]):
        diff = p["close"] - df.iloc[-2]["close"]
        css, arrow = ("up", "▲") if diff > 0 else ("down", "▼") if diff < 0 else ("", "")
        move = f"<span class='move {css}'>{arrow} {abs(diff):,.2f} ({pct(p['change'])})</span>"
    st.html(
        f"<div class='quote'><div class='name'>{SYMBOLS[symbol]} <span>{symbol}</span></div>"
        f"<span class='last'>${p['close']:,.2f}</span>{move}"
        f"<span class='when'>Close, {day(df.index[-1])}</span></div>"
    )


def revenue_chart(symbol, qs):
    recent = qs[:6][::-1]
    values = [float(r["Revenue"]) / 1e9 for r in recent]
    fig = go.Figure(
        go.Bar(
            x=[r["period"].replace(" FY", "<br>") for r in recent],
            y=values,
            marker_color=["#c9cacd"] * (len(recent) - 1) + [COLORS[symbol]],
            texttemplate="%{y:.1f}",
            textposition="outside",
            textfont=dict(color=INK, size=13),
            cliponaxis=False,
            hovertemplate="$%{y:.2f}B<extra></extra>",
        )
    )
    # Every bar carries its value, so the value axis would only repeat it.
    fig.update_yaxes(visible=False, range=[0, max(values) * 1.15])
    layout(fig, 260)


def overview(symbol, df, qs):
    if df.empty:
        st.info("No price history yet. Run make ingest-prices.")
        return
    p = df.iloc[-1]
    quote(symbol, df)
    if (date.today() - df.index[-1]).days > 3:
        st.warning("The latest trading date is more than three calendar days old.")
    q = qs[0] if qs else {}
    a, b = st.columns([2.6, 1], gap="large")
    with a:
        price_chart(symbol, df)
        st.caption(
            "Daily prices, not adjusted for splits or dividends. "
            f"Retrieved {p.source_retrieved_at:%b %-d, %Y at %H:%M UTC}."
        )
    with b:
        usual = df.volume.tail(20).mean()
        facts(
            "Trading",
            f"{len(df)} sessions on file",
            [
                ("Volume", f"{p.volume / 1e6:,.1f}M"),
                ("20-day average volume", f"{usual / 1e6:,.1f}M"),
                ("20-day average price", f"${p.ma20:,.2f}" if pd.notna(p.ma20) else None),
                ("50-day average price", f"${p.ma50:,.2f}" if pd.notna(p.ma50) else None),
                ("Highest close", f"${df.close.max():,.2f}"),
                ("Lowest close", f"${df.close.min():,.2f}"),
                (
                    "Volatility, annualized",
                    f"{p.volatility:.1f}%" if pd.notna(p.volatility) else None,
                ),
            ],
        )
        if q:
            facts(
                q["period"],
                f"ended {day(q['end'])}",
                [
                    ("Revenue", f"${float(q['Revenue']) / 1e9:,.2f}B"),
                    ("From a year earlier", pct(q.get("YoY"))),
                    ("From prior quarter", pct(q.get("QoQ"))),
                    ("Gross margin", f"{q['Gross margin']:.1f}%" if "Gross margin" in q else None),
                    ("Net margin", f"{q['Net margin']:.1f}%" if "Net margin" in q else None),
                ],
            )
    a, b, c = st.columns([1.3, 1.3, 1], gap="large")
    with a:
        st.markdown("### Quarterly revenue, $ billions")
        if qs:
            revenue_chart(symbol, qs)
            st.caption(
                f"SEC filing of {day(q['filed'])}. Q4 is the annual figure less nine months."
            )
        else:
            st.info("Run make ingest-sec for quarterly statements.")
    with b:
        st.markdown("### Daily report")
        brief(symbol, True)
    with c:
        st.markdown("### Latest headlines")
        feed(symbol, 3)


STATEMENT = {
    "Income": ["Revenue", "Gross profit", "Operating income", "Net income", "Diluted EPS"],
    "Growth": ["YoY", "QoQ"],
    "Margins": ["Gross margin", "Operating margin", "Net margin"],
    "Cash and balance sheet": [
        "Operating cash flow",
        "Cash",
        "Assets",
        "Liabilities",
        "Current assets",
        "Current liabilities",
        "Current ratio",
    ],
}
NAMES = {"YoY": "Revenue from a year earlier", "QoQ": "Revenue from prior quarter"}


def is_percent(key):
    return key in ("YoY", "QoQ") or "margin" in key


def scaled(q, key):
    if q.get(key) is None:
        return None
    plain = is_percent(key) or key in ("Current ratio", "Diluted EPS")
    return round(float(q[key]) / (1 if plain else 1e6), 2)


def cell(q, key):
    if q.get(key) is None:
        return "–"
    plain = is_percent(key) or key in ("Current ratio", "Diluted EPS")
    value = float(q[key]) / (1 if plain else 1e6)
    if key in NAMES:
        return f"{value:+.1f}%"
    if is_percent(key):
        return f"{value:.1f}%"
    return f"{value:,.2f}" if key in ("Current ratio", "Diluted EPS") else f"{value:,.0f}"


def statement_table(qs):
    head = "".join(
        f"<th scope='col'>{escape(q['period'])}<small>{day(q['end'])}</small></th>" for q in qs
    )
    body = ""
    for group, keys in STATEMENT.items():
        body += f"<tr class='group'><th scope='rowgroup' colspan='{len(qs) + 1}'>{group}</th></tr>"
        for key in keys:
            cells = "".join(f"<td>{cell(q, key)}</td>" for q in qs)
            body += f"<tr><th scope='row'>{NAMES.get(key, key)}</th>{cells}</tr>"
    st.html(
        "<div class='scroll'><table class='statement'><thead><tr>"
        f"<th scope='col'>$ millions</th>{head}</tr></thead><tbody>{body}</tbody></table></div>"
    )


def financials(symbol, qs):
    if not qs:
        st.info("Run make ingest-sec for quarterly statements.")
        return
    st.markdown("## Quarterly statements")
    st.caption(
        f"{SYMBOLS[symbol]}, US GAAP, newest quarter first. Fourth-quarter flows are the annual "
        "figure less nine months. A dash means the data is unavailable or conflicting."
    )
    statement_table(qs)
    frame = pd.DataFrame(
        [
            {"Quarter": q["period"], "End": q["end"], "Filed": q["filed"]}
            | {
                key + (" %" if is_percent(key) else ""): scaled(q, key)
                for keys in STATEMENT.values()
                for key in keys
            }
            for q in qs
        ]
    )
    st.download_button("Download as CSV", frame.to_csv(index=False), f"{symbol}-quarterly.csv")
    st.markdown("### Source filings")
    q = st.selectbox("Quarter", qs, format_func=lambda x: x["period"], width=220)
    urls = dict.fromkeys(q["sources"] + q.get("QoQ_sources", []) + q.get("YoY_sources", []))
    st.html(
        "<ul class='items'>"
        + "".join(f"<li>{link(url, source_name(url))}</li>" for url in urls)
        + "</ul>"
    )


def comparison():
    st.markdown("## AMD and NVIDIA")
    series = {s: market(s) for s in SYMBOLS}
    if any(df.empty for df in series.values()):
        st.info("Load both issuers to compare.")
        return
    both = pd.concat([df.close.rename(s) for s, df in series.items()], axis=1).dropna()
    if both.empty or (both.iloc[0] <= 0).any():
        st.warning("No usable shared price interval.")
        return
    st.caption(
        f"Closing price indexed to 100 on {day(both.index[0])}, not adjusted for splits "
        "or dividends."
    )
    indexed = both / both.iloc[0] * 100
    fig = go.Figure()
    ends = []
    for symbol, color in COLORS.items():
        fig.add_scatter(
            x=indexed.index,
            y=indexed[symbol],
            name=symbol,
            mode="lines",
            line=dict(color=color, width=2.2),
            hovertemplate="%{y:.1f}",
        )
        last = indexed[symbol].iloc[-1]
        ends.append((indexed.index[-1], last, f"<b>{symbol}</b> {last:.0f}", INK))
    end_labels(fig, ends, (indexed.max().max() - indexed.min().min()) * 0.06)
    fig.add_hline(y=100, line=dict(color="#8b8e94", width=1))
    fig.update_xaxes(
        range=span(indexed.index),
        rangebreaks=[dict(bounds=["sat", "mon"])],
        nticks=7,
        tickformat="%b %-d",
        hoverformat="%b %-d, %Y",
    )
    layout(fig, 400, right=72)
    latest = {s: quarters(s)[0] for s in SYMBOLS if quarters(s)}
    if not latest:
        return
    st.markdown("### Latest reported quarter")
    head = "".join(
        f"<th scope='col'>{s}<small>{escape(q['period'])}, ended {day(q['end'])}</small></th>"
        for s, q in latest.items()
    )
    body = "".join(
        f"<tr><th scope='row'>{NAMES.get(key, key)}{unit}</th>"
        + "".join(f"<td>{cell(q, key)}</td>" for q in latest.values())
        + "</tr>"
        for key, unit in [
            ("Revenue", ", $ millions"),
            ("YoY", ""),
            ("QoQ", ""),
            ("Gross margin", ""),
            ("Operating margin", ""),
            ("Net margin", ""),
        ]
    )
    st.html(
        "<div class='scroll'><table class='statement pair'><thead><tr><th scope='col'></th>"
        f"{head}</tr></thead><tbody>{body}</tbody></table></div>"
    )


def library(symbol):
    st.markdown("## Filings")
    st.markdown("### Earnings and investor materials")
    docs = read(
        """SELECT d.id,d.kind,d.url,f.filing_date,d.sections->'guidance' AS guidance,
          d.sections->'segments' AS segments,d.sections->'pages' AS pages
          FROM source_documents d JOIN sec_filings f ON d.accession=f.accession_number
          JOIN company_symbols USING(company_id) WHERE symbol=:s
          ORDER BY f.filing_date DESC,d.kind""",
        s=symbol,
    )
    materials = st.container(key="materials")
    for doc in docs:
        with materials.expander(f"{doc['kind']}, {day(doc['filing_date'])}"):
            st.caption(f"Document ID {doc['id']}")
            st.link_button("Open original", doc["url"], key=f"source-{doc['id']}")
            for key in ["guidance", "segments"]:
                if doc[key]:
                    st.markdown("**" + key.capitalize() + ", company excerpt**")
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
                f"{g['kind']}, document {g['document']}, table {g['ordinal'] + 1} ({g['parser']})"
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
    st.markdown("### SEC filings")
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
            "filing_date": st.column_config.DateColumn("Filed", format="MMM D, YYYY"),
            "form_type": "Form",
            "report_date": st.column_config.DateColumn("Period", format="MMM D, YYYY"),
            "items": "Items",
            "accession_number": "Accession number",
            "filing_url": st.column_config.LinkColumn("Document", display_text="Open on SEC.gov"),
        },
        width="stretch",
    )


def research(symbol, df):
    st.markdown("## Walk-forward test")
    st.caption(
        f"{SYMBOLS[symbol]}. Experimental and historical only. "
        "Raw prices can distort returns around splits."
    )
    if len(df) < 51:
        st.info("At least 51 sessions required.")
        return
    st.write(
        "Each morning the model uses the previous close, momentum and volatility to "
        "estimate the open-to-close return. It fits only earlier sessions. "
        "Both simulated portfolios exit at the close."
    )
    fee = st.slider("Round-trip cost in basis points", 0, 50, 5, width=420)
    result = backtest(df, fee)
    if result.empty:
        st.info("No valid evaluation dates.")
        return
    with st.container(key="result"):
        facts(
            "Result",
            f"{day(result.index[0])} to {day(result.index[-1])}",
            [
                ("Out-of-sample sessions", f"{len(result)}"),
                (
                    "Model mean absolute error",
                    f"{(result.forecast - result.actual).abs().mean():.2%}",
                ),
                ("Zero-return baseline error", f"{result.actual.abs().mean():.2%}"),
            ],
        )
    st.markdown("### Simulated cumulative return")
    curves = ((1 + result[["strategy", "benchmark"]]).cumprod() - 1) * 100
    fig = go.Figure()
    ends = []
    for key, name, line in [
        ("benchmark", "Every session", dict(color="#63666d", width=1.5, dash="dot")),
        ("strategy", "Model", dict(color=COLORS[symbol], width=2.2)),
    ]:
        fig.add_scatter(
            x=curves.index,
            y=curves[key],
            name=name,
            mode="lines",
            line=line,
            hovertemplate="%{y:.1f}%",
        )
        ends.append((curves.index[-1], curves[key].iloc[-1], name, INK))
    end_labels(fig, ends, (curves.max().max() - curves.min().min()) * 0.08)
    fig.update_yaxes(ticksuffix="%")
    fig.update_xaxes(
        range=span(curves.index), nticks=7, tickformat="%b %-d", hoverformat="%b %-d, %Y"
    )
    layout(fig, 340, right=96)
    st.caption(
        "The model (ridge regression) trades only when its forecast exceeds the cost. "
        "40 training sessions minimum, expanding to 252. The small evaluation sample "
        "limits conclusions. No live predictions or orders."
    )
    st.download_button("Download test results", result.to_csv(), "walk-forward.csv")


def activity():
    st.markdown("## Activity")
    st.markdown("### Notifications")
    notes = read(
        "SELECT created_at,category,message FROM notifications ORDER BY created_at DESC LIMIT 30"
    )
    if notes:
        st.html(
            "<ul class='items log'>"
            + "".join(
                f"<li><small>{n['created_at']:%b %-d, %H:%M}</small>"
                f"<div>{escape(n['message'])}</div></li>"
                for n in notes
            )
            + "</ul>"
        )
    else:
        st.info("No notifications yet.")
    st.markdown("### Job history")
    st.dataframe(
        read("""SELECT pipeline_name,provider,started_at,status,records_seen,records_upserted
        FROM ingestion_runs ORDER BY started_at DESC LIMIT 35"""),
        hide_index=True,
        width="stretch",
        column_config={
            "pipeline_name": "Job",
            "provider": "Provider",
            "started_at": st.column_config.DatetimeColumn("Started (UTC)", format="MMM D, HH:mm"),
            "status": "Status",
            "records_seen": "Records seen",
            "records_upserted": "Records saved",
        },
    )
    st.caption("All times are UTC.")


def main():
    with st.container(key="masthead"):
        bar = st.container(horizontal=True, vertical_alignment="center", gap="medium")
    bar.html('<div class="wordmark">Chipwatch</div>')
    symbol = (
        bar.segmented_control("Company", list(SYMBOLS), default="AMD", label_visibility="collapsed")
        or "AMD"
    )
    if bar.button("Reload", type="tertiary", help="Read the latest saved data"):
        st.cache_data.clear()
    view = (
        st.container(key="views").segmented_control(
            "Workspace",
            [
                "Overview",
                "Financials",
                "Compare",
                "News",
                "Filings",
                "Daily report",
                "Research",
                "Activity",
            ],
            default="Overview",
            label_visibility="collapsed",
        )
        or "Overview"
    )
    if view == "Compare":
        comparison()
    elif view == "Activity":
        activity()
    elif view == "Overview":
        overview(symbol, market(symbol), quarters(symbol))
    elif view == "Financials":
        financials(symbol, quarters(symbol))
    elif view == "Daily report":
        brief(symbol)
    elif view == "News":
        st.markdown("## News")
        st.caption(f"Company releases from {SYMBOLS[symbol]}")
        feed(symbol, 30)
    elif view == "Filings":
        library(symbol)
    elif view == "Research":
        research(symbol, market(symbol))


try:
    main()
except (SQLAlchemyError, KeyError):
    st.error("Database unavailable. Check Docker, DATABASE_READER_URL and the latest migration.")
