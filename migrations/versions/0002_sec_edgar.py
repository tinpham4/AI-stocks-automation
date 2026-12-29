"""Store filing metadata and accession-specific SEC Company Facts."""

from alembic import op

revision = "0002_sec_edgar"
down_revision = "0001_core_market_data"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE sec_filings (
            accession_number VARCHAR(20) NOT NULL,
            company_id BIGINT NOT NULL,
            form_type VARCHAR(10) NOT NULL,
            filing_date DATE NOT NULL,
            report_date DATE,
            accepted_at TIMESTAMP WITH TIME ZONE,
            primary_document VARCHAR NOT NULL,
            filing_url VARCHAR NOT NULL,
            items VARCHAR NOT NULL,
            submissions_payload_id BIGINT NOT NULL,
            primary_payload_id BIGINT,
            discovered_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (accession_number),
            CONSTRAINT ck_sec_form CHECK (
                form_type IN ('10-K','10-Q','8-K','10-K/A','10-Q/A','8-K/A')
            ),
            FOREIGN KEY(company_id) REFERENCES companies (id),
            FOREIGN KEY(submissions_payload_id) REFERENCES raw_payloads (id),
            FOREIGN KEY(primary_payload_id) REFERENCES raw_payloads (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_sec_company_form_date ON sec_filings (company_id, form_type, filing_date)
    """)
    op.execute("""
        CREATE TABLE xbrl_fact_observations (
            fact_key VARCHAR(64) NOT NULL,
            accession_number VARCHAR(20) NOT NULL,
            facts_payload_id BIGINT NOT NULL,
            taxonomy VARCHAR NOT NULL,
            concept VARCHAR NOT NULL,
            label VARCHAR,
            value NUMERIC NOT NULL,
            unit VARCHAR NOT NULL,
            currency VARCHAR(3),
            period_start DATE,
            period_end DATE NOT NULL,
            period_type VARCHAR NOT NULL,
            filing_fiscal_year INTEGER,
            filing_fiscal_period VARCHAR,
            frame VARCHAR,
            ingested_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            PRIMARY KEY (fact_key),
            CONSTRAINT ck_sec_period CHECK (
                (period_start IS NULL AND period_type = 'instant') OR
                (period_start IS NOT NULL AND period_start <= period_end
                    AND period_type IN ('quarter', 'YTD', 'annual', 'other'))
            ),
            FOREIGN KEY(accession_number) REFERENCES sec_filings (accession_number),
            FOREIGN KEY(facts_payload_id) REFERENCES raw_payloads (id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_sec_fact_concept_period ON xbrl_fact_observations (concept, period_end)
    """)
    op.execute("""
        CREATE INDEX ix_sec_fact_accession ON xbrl_fact_observations (accession_number)
    """)
    op.execute("""
        CREATE VIEW sec_financials AS
        SELECT s.symbol, c.legal_name, c.cik, f.form_type, f.accession_number,
               f.filing_date, f.accepted_at, f.report_date, f.filing_url AS source_url,
               x.concept, x.label, x.taxonomy, 'GAAP'::text AS gaap_classification,
               x.value, x.unit, x.currency, x.period_start, x.period_end, x.period_type,
               x.filing_fiscal_year, x.filing_fiscal_period, x.frame,
               CASE WHEN x.period_end = f.report_date THEN x.filing_fiscal_year END
                   AS fiscal_year,
               CASE WHEN x.period_end = f.report_date THEN x.filing_fiscal_period END
                   AS fiscal_period,
               x.ingested_at, x.fact_key
        FROM xbrl_fact_observations x
        JOIN sec_filings f USING (accession_number)
        JOIN companies c ON c.id = f.company_id
        JOIN company_symbols s ON s.company_id = c.id AND s.is_primary AND s.valid_to IS NULL
        WHERE x.taxonomy = 'us-gaap'
    """)


def downgrade() -> None:
    op.execute("DROP VIEW sec_financials")
    op.drop_table("xbrl_fact_observations")
    op.drop_table("sec_filings")
