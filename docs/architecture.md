# Architecture and schema decisions

## Design principles

The system separates six layers so an AI-generated sentence can be traced back
to evidence:

1. Immutable provider payloads and source documents.
2. Validated source-specific observations.
3. Canonical reported and calculated financial metrics.
4. Versioned evidence bundles prepared for the LLM.
5. Raw AI generation runs and validation results.
6. Published reports read by Streamlit.

The dashboard never performs ingestion or invokes Ollama. n8n schedules jobs;
Python validates and persists; Streamlit issues cached, read-only queries.

## Database isolation

One PostgreSQL 16 instance hosts two databases:

- `stock_market`: application data, owned/migrated by `stock_owner`.
- `n8n`: n8n's internal state, owned by `n8n_user`.

`stock_ingest` receives only schema usage plus SELECT/INSERT/UPDATE on
application tables. `stock_reader` receives SELECT only. Neither application
role can access the n8n database. PostgreSQL and n8n bind to `127.0.0.1`.

The owner password is reserved for Alembic migrations. Runtime ingestion uses
`DATABASE_URL`; dashboards will use `DATABASE_READER_URL`.

## Why the initial table list was normalized

A single `financial_statements` table cannot safely combine raw SEC facts,
company non-GAAP tables, and calculated ratios. The reviewed target design in
`schema_blueprint.py` instead uses:

- `sec_filings` and `source_documents` for provenance.
- `document_sections` and `document_tables` for layout-preserving extraction.
- `xbrl_fact_observations` for immutable filing-specific facts.
- `metric_definitions` and `metric_mappings` for canonical concepts.
- `financial_metric_values` for reported and derived values.
- `metric_dependencies` to reproduce calculations.
- `ai_report_runs` for every raw model attempt.
- `ai_reports` only for schema- and evidence-validated output.
- `ai_report_sources` and `ai_report_claims` for traceability.

For the active schema use `models.py` and the migrations. The SEC import uses
the accession as the filing key and links source archives through `raw_payloads`.
The earlier blueprint contains provisional alternatives for later phases.

## Fiscal-period policy

AMD and NVIDIA use 52/53-week fiscal calendars. The system must not calculate a
fiscal quarter from a calendar month or a fixed company year-end day.

Every financial observation will preserve:

- issuer fiscal-year and fiscal-period labels;
- exact period start and end dates;
- instant versus duration semantics;
- filing date, form, and accession number;
- taxonomy, concept, unit, decimals, and dimensional context;
- source URL and ingestion timestamp.

Quarter, YTD, annual, and TTM are explicit `period_type` values. A later amended
filing creates a new observation; it never overwrites the earlier fact. A
`known_at` timestamp supports future as-of queries and prevents look-ahead bias.

## Identity and deduplication

- Company CIK is stable; ticker symbols have effective-date history.
- Price uniqueness: company, provider, trading date, interval, adjusted flag.
- SEC filing uniqueness: accession number.
- Raw retrieval uniqueness: ingestion run, provider, and SHA-256. The same
  content in a later run creates a new audit event rather than inheriting the
  first retrieval's timestamp.
- Document uniqueness: provider plus external ID, with a checksum index.
- XBRL fact identity will hash company, taxonomy/concept, unit, period,
  dimensional context, accession/context, and source metadata.
- AI report identity includes company, report date/type, prompt version, and the
  hash of the exact evidence bundle.

All prices and financial values use PostgreSQL `NUMERIC`. Dates represent market
and reporting periods; `TIMESTAMPTZ` represents retrieval/publication events.

## AI safety boundary

Python or SQL calculates changes, growth, margins, ratios, moving averages, and
volatility. The LLM receives compact, display-ready values and source links.

The eventual report pipeline is:

```text
evidence query -> deterministic calculations -> versioned JSON context
-> Ollama JSON Schema generation -> JSON validation
-> numerical-claim matching -> publish or reject
```

Malformed output remains on `ai_report_runs`; it is never inserted as a valid
`ai_reports` row. Reports progress through generated, schema-valid,
evidence-valid, and published states.

## Report evaluation

`generate()` writes an `ai_report_runs` row for every attempt, including the raw
answer and the stage that failed. An unchanged evidence bundle still returns the
saved report without a new attempt. One company failing does not stop the other,
but the job is still marked failed.

The `learning` job (`evaluation.py`) applies fixed rules to each saved report. No
LLM is involved. Financial facts are limited to those stored by the report's
creation time. Forecasts and later prices are not read, so a stock move cannot
make a report wrong. Price refreshes overwrite rows, so a mismatch after a later
refresh is held for review instead of being called a calculation error.

Mistakes are labelled `ingestion`, `calculation`, `evidence_gap` (Python never
offered the fact), `interpretation` (the model chose badly) or `service`. Exact
checks are `confirmed`. Rules that need judgment are `needs_review`.

`mistake_key` makes reruns safe. `pattern` links the same problem across reports.
The ingestion login cannot update evaluations or mistakes. Lessons, review,
retrieval, live forecasts and the n8n schedule are later phases.

## Phase 4 orchestration boundary

n8n runs in a Node-based container and should not be assumed to share the host
Python virtual environment. Phase 4 will add a small, explicit job-runner
boundary (a lightweight ETL container or a local authenticated HTTP runner) and
then import version-controlled n8n workflow JSON. Until that choice is reviewed,
the Python CLI is run manually.

