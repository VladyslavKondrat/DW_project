-- 1. Row counts and date coverage per source in fact_rate
SELECT
    f.source_key,
    s.category,
    COUNT(*) AS fact_rows,
    MIN(d.full_date) AS min_date,
    MAX(d.full_date) AS max_date
FROM fact_rate f
JOIN dim_source s ON s.source_key = f.source_key
JOIN dim_date d   ON d.date_key = f.date_key
GROUP BY f.source_key, s.category
ORDER BY f.source_key;

-- 2. Cross-source reconciliation: latest ECB HTML vs. latest Frankfurter (EUR base)
-- Uses DISTINCT ON so date lag between sources is surfaced instead of returning 0 rows
WITH ecb AS (
    SELECT DISTINCT ON (a.code)
        a.code,
        d.full_date AS ecb_date,
        f.value     AS ecb_rate
    FROM fact_rate f
    JOIN dim_asset a ON a.asset_key = f.asset_key
    JOIN dim_date d  ON d.date_key = f.date_key
    WHERE f.source_key = 'ecb_html' AND f.base_currency = 'EUR'
    ORDER BY a.code, d.full_date DESC
),
ff AS (
    SELECT DISTINCT ON (a.code)
        a.code,
        d.full_date AS ff_date,
        f.value     AS ff_rate
    FROM fact_rate f
    JOIN dim_asset a ON a.asset_key = f.asset_key
    JOIN dim_date d  ON d.date_key = f.date_key
    WHERE f.source_key = 'frankfurter' AND f.base_currency = 'EUR'
    ORDER BY a.code, d.full_date DESC
)
SELECT
    ff.code,
    ecb.ecb_date,
    ff.ff_date,
    (ecb.ecb_date = ff.ff_date) AS same_date,
    ecb.ecb_rate,
    ff.ff_rate,
    ROUND(ff.ff_rate - ecb.ecb_rate, 6) AS diff,
    ROUND(ABS(ff.ff_rate - ecb.ecb_rate) / NULLIF(ecb.ecb_rate, 0) * 100, 4) AS pct_diff
FROM ff
FULL OUTER JOIN ecb ON ecb.code = ff.code
WHERE ff.code IS NOT NULL
ORDER BY ff.code;

-- 3. Basic data quality checks (all should return 0)
SELECT 'non_positive_values' AS check_name, COUNT(*) AS violations
FROM fact_rate WHERE value <= 0
UNION ALL
SELECT 'blank_raw_path', COUNT(*)
FROM fact_rate WHERE raw_payload_path = ''
UNION ALL
SELECT 'future_dates', COUNT(*)
FROM fact_rate f JOIN dim_date d ON d.date_key = f.date_key
WHERE d.full_date > CURRENT_DATE + 1;

-- 4. Unified run log across API, HTML, and SPA
SELECT
    run_id,
    source_key,
    http_status,
    duration_ms,
    rows_extracted,
    rows_loaded,
    peak_mem_mb,
    status,
    error_message
FROM etl_run_log
ORDER BY run_id;