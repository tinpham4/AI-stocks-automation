"""Chipwatch, public view-only copy. Everything comes from data.json; there is no database."""

import json
import re
from datetime import date, datetime
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

st.set_page_config(page_title="Chipwatch", layout="wide", initial_sidebar_state="collapsed")
INK = "#16181d"
MUTED = "#63666d"
RULE = "#d9d9d5"
SYMBOLS = {"AMD": "Advanced Micro Devices", "NVDA": "NVIDIA"}
# A company keeps its color on every chart.
COLORS = {"AMD": "#d9541e", "NVDA": "#2a52be"}
FONT = "'Helvetica Neue', Helvetica, Arial, sans-serif"
DATA = Path(__file__).with_name("data.json")
MARGINS = ("Gross margin", "Operating margin", "Net margin")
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


def parse(row):
    """Dates arrive as text in the JSON file."""
    return row | {k: date.fromisoformat(row[k]) for k in ("start", "end", "filed") if row.get(k)}


@st.cache_data
def load(stamp):
    data = json.loads(DATA.read_text())
    for company in data["companies"].values():
        company["quarters"] = [parse(q) for q in company["quarters"]]
    return data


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


def cited(text, sources):
    """Escape report text and turn [n] into a link to source n."""

    def replace(match):
        number = int(match[1])
        if not 1 <= number <= len(sources):
            return match[0]
        return link(sources[number - 1], match[0], "ref")

    return re.sub(r"\[(\d+)\]", replace, escape(text))


def source_name(url):
    parts = urlsplit(url)
    return f"{parts.path.rstrip('/').split('/')[-1] or 'Home page'} ({parts.netloc})"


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
        st.info("No quarterly statements yet.")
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


def headlines(items, wide=False):
    body = ""
    for n in items:
        when, title = day(date.fromisoformat(n["date"])), link(n["url"], n["title"])
        body += (
            f"<li><small>{when}</small><div>{title}</div></li>"
            if wide
            else f"<li>{title}<small>{when}</small></li>"
        )
    st.html(f"<ul class='items{' wide' if wide else ''}'>{body}</ul>")


def overview(symbol, company):
    q = company["quarters"][0]
    st.markdown(f"## {SYMBOLS[symbol]}")
    a, b = st.columns([2, 1], gap="large")
    with a:
        st.markdown("### Quarterly revenue, $ billions")
        revenue_chart(symbol, company["quarters"])
        st.caption(f"SEC filing of {day(q['filed'])}. Q4 is the annual figure less nine months.")
    with b:
        facts(
            q["period"],
            f"ended {day(q['end'])}",
            [
                ("Revenue", f"${q['Revenue'] / 1e9:,.2f}B"),
                ("From a year earlier", pct(q.get("YoY"))),
                ("From prior quarter", pct(q.get("QoQ"))),
                *[(k, f"{q[k]:.1f}%" if q.get(k) is not None else None) for k in MARGINS],
            ],
        )
    a, b = st.columns(2, gap="large")
    with a:
        st.markdown("### Latest report")
        report(company["report"], True)
    with b:
        st.markdown("### Latest headlines")
        headlines(company["news"][:3])


def report(data, compact=False):
    if not data:
        st.info("No report yet.")
        return
    sources = data["sources"]
    if compact:
        lines = [x for x in (data["summary"], data["interpretation"]) if x]
        body = "".join(f"<p>{cited(x, sources)}</p>" for x in lines)
        st.html(f"<div class='report short'>{body}</div>")
        return
    st.markdown("## Report")
    st.caption(
        f"{day(date.fromisoformat(data['report_date']))}. {data['model']} chose what to highlight "
        "from facts Python calculated. Price details are left out of this public copy."
    )
    body = f"<p class='lead'>{cited(data['summary'], sources)}</p>" if data["summary"] else ""
    for key in ("interpretation", "financial_performance", "news", "missing_information"):
        if data[key]:
            lines = data[key] if isinstance(data[key], list) else [data[key]]
            text = "".join(f"<p>{cited(x, sources)}</p>" for x in lines)
            title = key.replace("_", " ").capitalize()
            body += f"<section><h4>{title}</h4><div>{text}</div></section>"
    listed = "".join(
        f"<p>[{i}] {link(url, source_name(url))}</p>" for i, url in enumerate(sources, 1)
    )
    body += f"<section><h4>Sources</h4><div>{listed}</div></section>"
    st.html(f"<div class='report'>{body}</div>")


def comparison(companies):
    st.markdown("## AMD and NVIDIA")
    st.markdown("### Revenue growth from a year earlier")
    fig, ends = go.Figure(), []
    for symbol, color in COLORS.items():
        qs = [q for q in companies[symbol]["quarters"][:8] if q.get("YoY") is not None][::-1]
        x, y = [q["end"] for q in qs], [q["YoY"] for q in qs]
        fig.add_scatter(
            x=x,
            y=y,
            name=symbol,
            mode="lines+markers",
            line=dict(color=color, width=2.2),
            hovertemplate="%{y:+.1f}%",
        )
        ends.append((x[-1], y[-1], f"<b>{symbol}</b> {y[-1]:+.0f}%", INK))
    values = [v for trace in fig.data for v in trace.y]
    end_labels(fig, ends, (max(values) - min(values)) * 0.06)
    fig.update_yaxes(ticksuffix="%")
    fig.update_xaxes(tickformat="%b %Y", hoverformat="%b %-d, %Y", nticks=7)
    layout(fig, 360, right=86)
    st.caption("By quarter end. The two companies' quarters end on different dates.")
    st.markdown("### Latest reported quarter")
    latest = {s: companies[s]["quarters"][0] for s in SYMBOLS}
    head = "".join(
        f"<th scope='col'>{s}<small>{escape(q['period'])}, ended {day(q['end'])}</small></th>"
        for s, q in latest.items()
    )
    body = "".join(
        f"<tr><th scope='row'>{NAMES.get(key, key)}{', $ millions' if key == 'Revenue' else ''}"
        "</th>" + "".join(f"<td>{cell(q, key)}</td>" for q in latest.values()) + "</tr>"
        for key in ("Revenue", "YoY", "QoQ", *MARGINS)
    )
    st.html(
        "<div class='scroll'><table class='statement pair'><thead><tr><th scope='col'></th>"
        f"{head}</tr></thead><tbody>{body}</tbody></table></div>"
    )


def filings(company):
    st.markdown("## Filings")
    if company["documents"]:
        st.markdown("### Earnings and investor materials")
        st.html(
            "<ul class='items wide'>"
            + "".join(
                f"<li><small>{day(date.fromisoformat(d['date']))}</small>"
                f"<div>{link(d['url'], d['kind'])}</div></li>"
                for d in company["documents"]
            )
            + "</ul>"
        )
    st.markdown("### SEC filings")
    st.dataframe(
        [{"Filed": f["date"], "Form": f["form"], "Document": f["url"]} for f in company["filings"]],
        hide_index=True,
        width="stretch",
        column_config={
            "Document": st.column_config.LinkColumn(display_text="Open on SEC.gov"),
        },
    )


def about(learning):
    st.markdown("## How it works")
    st.markdown(
        """
Chipwatch follows AMD and NVIDIA. It normally runs on one laptop with 8 GB of memory.

1. Scheduled jobs collect SEC filings and company news into PostgreSQL.
2. Python calculates every number and keeps a link to its source.
3. A small local AI model picks which facts to highlight. It can't write numbers or sentences,
   and a pick that isn't on the list is rejected.
4. Each saved report is checked for mistakes. A mistake can become a proposed lesson, and a
   person has to approve a lesson before any report uses it.
"""
    )
    facts(
        "Learning so far",
        "all reports",
        [
            ("Mistakes found", str(learning["mistakes"])),
            ("Lessons waiting for review", str(learning["pending"])),
            ("Lessons approved", str(learning["verified"])),
        ],
    )
    st.caption("There is no evidence yet that lessons have improved the reports.")


def main():
    data = load(DATA.stat().st_mtime)
    with st.container(key="masthead"):
        bar = st.container(horizontal=True, vertical_alignment="center", gap="medium")
    bar.html('<div class="wordmark">Chipwatch</div>')
    symbol = (
        bar.segmented_control("Company", list(SYMBOLS), default="AMD", label_visibility="collapsed")
        or "AMD"
    )
    views = ["Overview", "Financials", "Compare", "News", "Filings", "Report", "How it works"]
    view = (
        st.container(key="views").segmented_control(
            "View", views, default="Overview", label_visibility="collapsed"
        )
        or "Overview"
    )
    company = data["companies"][symbol]
    if view == "Overview":
        overview(symbol, company)
    elif view == "Financials":
        financials(symbol, company["quarters"])
    elif view == "Compare":
        comparison(data["companies"])
    elif view == "News":
        st.markdown("## News")
        st.caption(f"Company releases from {SYMBOLS[symbol]}")
        headlines(company["news"], True)
    elif view == "Filings":
        filings(company)
    elif view == "Report":
        report(company["report"])
    else:
        about(data["learning"])
    st.caption(
        f"Saved data, updated {day(datetime.fromisoformat(data['updated']))}. "
        "For information only, not investment advice."
    )


main()
