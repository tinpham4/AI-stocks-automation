-- The latest regular 10-Q for each issuer. Comparatives and YTD values are excluded.
WITH latest AS (
    SELECT DISTINCT ON (company_id) company_id, accession_number, report_date, filing_date
    FROM sec_filings
    WHERE form_type = '10-Q' AND report_date IS NOT NULL
    ORDER BY company_id, report_date DESC, filing_date DESC, accession_number DESC
)
SELECT s.symbol, x.fiscal_year, x.fiscal_period, f.report_date, f.filing_date,
       x.period_start,
       CASE WHEN count(DISTINCT x.value) FILTER (WHERE x.concept <> 'NetIncomeLoss') = 1
            THEN max(x.value) FILTER (WHERE x.concept <> 'NetIncomeLoss') / 1000000::numeric
       END::numeric(18,2) AS revenue_usd_millions,
       CASE WHEN count(DISTINCT x.value) FILTER (WHERE x.concept = 'NetIncomeLoss') = 1
            THEN max(x.value) FILTER (WHERE x.concept = 'NetIncomeLoss') / 1000000::numeric
       END::numeric(18,2) AS net_income_usd_millions
FROM latest f
JOIN company_symbols s ON s.company_id = f.company_id AND s.is_primary AND s.valid_to IS NULL
LEFT JOIN sec_financials x ON x.accession_number = f.accession_number
    AND x.period_end = f.report_date AND x.period_type = 'quarter' AND x.unit = 'USD'
    AND x.concept IN ('Revenues', 'RevenueFromContractWithCustomerExcludingAssessedTax',
                      'SalesRevenueNet', 'NetIncomeLoss')
GROUP BY s.symbol, x.fiscal_year, x.fiscal_period, f.report_date, f.filing_date, x.period_start
ORDER BY s.symbol;
