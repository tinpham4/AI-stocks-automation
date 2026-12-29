"""Regression tests for calendars, evidence, document staging and research."""

from datetime import date, timedelta
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from stock_intelligence.analytics import backtest, indicators, quarterly
from stock_intelligence.document_parse import number
from stock_intelligence.reports import render, schema
from stock_intelligence.sources import av_news, exhibits, extract_html, markdown, parse_feed


def observation(fy, fp, kind, n, start, days=91, concept="Revenues", unit="USD"):
    end = start + timedelta(days=days - 1)
    return dict(
        concept=concept,
        fy=fy,
        fp=fp,
        kind=kind,
        value=Decimal(n),
        unit=unit,
        start=start,
        ending=end,
        filed=end + timedelta(days=25),
        url=f"https://test/{fy}/{fp}",
    )


def test_week_year_and_derived_fourth_quarter():
    start = date(2024, 1, 29)
    entries = [
        observation(2025, "FY", "annual", 500, start, 371),
        observation(2025, "Q3", "YTD", 360, start, 273),
        observation(2025, "FY", "annual", 3, start, 371, "EarningsPerShareDiluted", "USD/shares"),
        observation(2025, "Q3", "YTD", 2, start, 273, "EarningsPerShareDiluted", "USD/shares"),
        observation(2026, "Q1", "quarter", 154, start + timedelta(days=371)),
        observation(2025, "Q1", "quarter", 110, start),
        observation(2025, "Q1", "quarter", 22, start, concept="NetIncomeLoss"),
    ]
    q1, q4, prior = quarterly(entries)
    assert q1["period"] == "Q1 FY2026" and q1["start"].year == 2025
    assert q1["YoY"] == 40 and q1["QoQ"] == 10
    assert prior["Net margin"] == 20
    assert q4["Revenue"] == 140 and q4["derived"] and len(q4["sources"]) == 2
    assert "Diluted EPS" not in q4
    assert not quarterly(entries[:1])
    assert not quarterly([entries[0], dict(entries[1], start=start + timedelta(days=1))])


def test_ambiguous_values_and_units():
    a = observation(2026, "Q2", "quarter", 100, date(2025, 4, 28))
    assert len(quarterly([a, a])) == 1
    assert not quarterly([a, dict(a, value=110)])
    assert not quarterly([dict(a, unit="shares")])
    assert "QoQ" not in quarterly([a])[0]


def test_backtest_cannot_see_same_day_or_future_closes():
    x = np.arange(100)
    df = pd.DataFrame({"open": 100 + x, "close": 100 + x + np.sin(x)})
    computed = indicators(df)
    assert computed["ma20"].isna().sum() == 19 and computed.volatility.notna().sum() == 80
    expected = backtest(df)
    assert len(expected) == 49 and expected.index[0] == 51
    df.loc[75:, "close"] *= 2
    actual = backtest(df.iloc[::-1])
    pd.testing.assert_series_equal(expected.forecast.loc[:75], actual.forecast.loc[:75])
    assert expected.actual[75] != actual.actual[75]
    with pytest.raises(ValueError):
        backtest(pd.concat([df, df]))


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("($1,200)", -1200),
        ("25.5%", 25.5),
        ("Note 3", None),
        ("1,20", None),
        ("10)", None),
        ("—", None),
    ],
)
def test_display_values(raw, value):
    assert number(raw) == value


def test_exhibit_links_and_table_headers():
    base = "https://www.sec.gov/Archives/issuer/primary.htm"
    with pytest.raises(ValueError):
        exhibits(b'<a href="https://example.org/abc.htm">Press release</a>', base)
    assert exhibits(b'<a href="ex99.htm">Press release</a>', base)["Earnings release"] == (
        "https://www.sec.gov/Archives/issuer/ex99.htm"
    )
    sections, tables = extract_html(b"""<p>Outlook</p><p>Expect growth</p>
        <table><tr><th colspan="2">USD millions</th></tr><tr><td>Q1</td><td>3</td></tr></table>""")
    assert 'colspan="2"' in tables[0]["html"] and "Expect growth" in sections["guidance"]
    assert "USD millions" in markdown(tables[0]["rows"])
    assert r"a\|b" in markdown([["a|b"]])


def test_issuer_and_sentiment_validation():
    rss = b"""<rss><channel><item><title>A</title><link>https://example.org/item</link>
    <pubDate>Wed, 01 Jul 2026 16:30:00 GMT</pubDate></item></channel></rss>"""
    assert parse_feed(rss, "AMD")[0]["published_at"].tzinfo
    with pytest.raises(ValueError):
        parse_feed(rss.replace(b"https:", b"file:"), "AMD")
    mention = dict(ticker="AMD", ticker_sentiment_score="0.75", relevance_score="0.9")
    data = {
        "feed": [
            dict(
                title="News",
                url="https://example.org",
                source="Outlet",
                time_published="20260701T163000",
                ticker_sentiment=[mention],
            )
        ]
    }
    assert av_news(data, "AMD")[0]["sentiment"] == Decimal("0.75")
    assert av_news(data, "NVDA") == []
    mention["relevance_score"] = "12"
    with pytest.raises(ValueError):
        av_news(data, "AMD")
    with pytest.raises(ValueError):
        av_news({"Information": "Quota"}, "AMD")


def test_llm_may_only_select_supplied_evidence():
    bundle = dict(
        symbol="AMD",
        report_date="2026-11-01",
        facts={"price": "$100 [1]", "revenue": "$20M [2]", "headline0": "News [3]"},
        choices={"growth": "Sales grew."},
        positives=[],
        risks=[],
        missing=[],
        sources=["a", "b", "c"],
    )
    valid = dict(lead="revenue", interpretation="growth", headline="headline0")
    assert not schema(bundle)["additionalProperties"]
    assert render(bundle, valid)["summary"] == "$20M [2]"
    for bad in [
        {},
        dict(valid, lead="$900"),
        dict(valid, lead="headline0"),
        dict(valid, interpretation="buy"),
        dict(valid, extra=1),
    ]:
        with pytest.raises(ValueError):
            render(bundle, bad)
