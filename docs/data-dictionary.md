# Active data dictionary

Migration `0001_core_market_data` sets up market data and run logs.
Migration `0002_sec_edgar` adds the following SEC tables and view.

## `sec_filings`

Each accession identifies one filing. Amendments retain their own accession.
The issuer, form, filing date, acceptance time, report date, items and source
URL come from submissions. The two payload IDs link to submissions and optional
primary HTML. The raw archive includes the retrieval time, path and checksum.

## `xbrl_fact_observations`

Each row stores an issuer-wide US GAAP concept from Company Facts, its exact
numeric value, unit, currency when applicable, start and end, frame, filing
labels and source payload. The identity includes the accession and value.
Repeated prior-period disclosures across filings are separate observations.
Avoid summing the same period across accessions.

## `sec_financials`

This view joins facts to issuer and filing metadata. The SEC's `fy` and `fp`
describe the filing. The view exposes them as `filing_fiscal_year` and
`filing_fiscal_period`. It populates `fiscal_year` and `fiscal_period` only
when the fact ends on the filing's report date. Earlier comparisons keep
their exact dates. Week-based durations of 13 or 14 weeks are classified as
quarterly and 52 or 53 weeks as annual. Q2 and Q3 cumulative durations ending
on the report date are YTD. Other durations retain the label `other`.
An instant such as a balance-sheet value has a null start.

## Report evaluation tables

Migration `0005` adds these. Existing tables are unchanged.

- `ai_report_runs`: one row per generation attempt, with model, prompt version,
  parameters, evidence, raw answer, status, and the failed stage if any.
- `report_evaluations`: one row per report and evaluator version, with the result
  of each check and why any check was skipped.
- `report_mistakes`: one row per detected problem, linked to a report or attempt,
  with category, severity, verification, confidence, root cause and evidence.

## Lesson tables

Migration `0006` adds these and a `memory` column on `ai_report_runs`.

- `lessons`: identity, company (null means both), topic, rule and source mistake.
- `lesson_versions`: the append-only history, with wording, condition, companion
  fact, status, confidence, action, reason and who made the change.
- `report_feedback`: comments on reports and verdicts on mistakes.
- `report_lessons`: which lesson version influenced which attempt, with rank and score.
- `current_lessons`: view of the latest version with support, times retrieved and
  last use.
- `current_mistakes`: view that applies the latest verdict to each mistake.

## Forecast tables

Migration `0007` adds these.

- `forecasts`: target session, predicted open-to-close return, input features, model
  version and training range. One per company, session and model version.
- `forecast_outcomes`: the prices used, actual return, error (predicted minus
  actual) and whether the direction was right, or `void`.

## `companies`

Permanent issuer identity. `cik` is stored as ten-character text so leading
zeros survive. Fiscal year-end month/day are nullable because 52/53-week fiscal
calendars cannot be represented safely by one fixed date.

## `company_symbols`

Effective-dated ticker mapping. Application facts reference `company_id`, never
the mutable ticker as their permanent identity.

## `ingestion_runs`

One row per pipeline attempt, including lifecycle status and accepted/rejected
counts. A failed provider response is observable rather than silently discarded.

## `raw_payloads`

Audit metadata for canonical provider JSON stored outside PostgreSQL. API keys
are redacted from `request_url`. Run + provider + SHA-256 prevents duplicate
events inside one run while preserving a separate audit event when identical
content is retrieved again later.

## `ingestion_errors`

Stage, exception class, message, retryability, symbol metadata, and optional
raw-payload link for each rejected operation.

## `stock_prices`

Validated daily raw OHLCV observations. Price values are `NUMERIC(20,6)` and
volume is `BIGINT`. Database checks enforce non-negative values and valid
high/low relationships. The source retrieval timestamp is separate from the
trading date.

The initial endpoint returns unadjusted daily prices, so `adjusted=false`.
Adjusted and raw observations may coexist later without collision.

