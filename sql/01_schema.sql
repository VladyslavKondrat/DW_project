-- Star schema for Currency & Macro Rates DW (PostgreSQL 18)

CREATE TABLE IF NOT EXISTS dim_source (
    source_key  TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    category    TEXT NOT NULL CHECK (category IN ('api', 'html', 'spa')),
    url         TEXT NOT NULL,
    enabled     BOOLEAN NOT NULL DEFAULT TRUE,
    timeout_sec INTEGER NOT NULL DEFAULT 15 CHECK (timeout_sec > 0),
    notes       TEXT
);

CREATE TABLE IF NOT EXISTS dim_date (
    date_key   INTEGER PRIMARY KEY, -- YYYYMMDD
    full_date  DATE NOT NULL UNIQUE,
    year       SMALLINT NOT NULL,
    month      SMALLINT NOT NULL CHECK (month BETWEEN 1 AND 12),
    day        SMALLINT NOT NULL CHECK (day BETWEEN 1 AND 31),
    is_weekend BOOLEAN NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_asset (
    asset_key  INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code       TEXT NOT NULL,
    asset_type TEXT NOT NULL CHECK (asset_type IN ('fiat', 'metal', 'crypto', 'macro', 'text_demo')),
    name       TEXT NOT NULL,
    UNIQUE (code, asset_type)
);

CREATE TABLE IF NOT EXISTS fact_rate (
    date_key         INTEGER NOT NULL REFERENCES dim_date(date_key),
    asset_key        INTEGER NOT NULL REFERENCES dim_asset(asset_key),
    source_key       TEXT NOT NULL REFERENCES dim_source(source_key),
    base_currency    TEXT NOT NULL DEFAULT 'NONE',
    value            NUMERIC(20, 6) NOT NULL,
    raw_payload_path TEXT NOT NULL,
    ingested_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (date_key, asset_key, source_key, base_currency)
);

CREATE INDEX IF NOT EXISTS idx_fact_rate_source_date
    ON fact_rate (source_key, date_key);

CREATE TABLE IF NOT EXISTS etl_run_log (
    run_id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_key     TEXT NOT NULL REFERENCES dim_source(source_key),
    started_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    duration_ms    INTEGER CHECK (duration_ms >= 0),
    http_status    INTEGER,
    rows_extracted INTEGER NOT NULL DEFAULT 0 CHECK (rows_extracted >= 0),
    rows_loaded    INTEGER NOT NULL DEFAULT 0 CHECK (rows_loaded >= 0),
    peak_mem_mb    NUMERIC(10, 2),
    status         TEXT NOT NULL CHECK (status IN ('ok', 'error', 'skipped', 'retry_exhausted')),
    error_message  TEXT
);

CREATE INDEX IF NOT EXISTS idx_etl_run_log_source_started
    ON etl_run_log (source_key, started_at DESC);

-- Seed 6 logical data sources (7 endpoint rows: NBP Table A and Gold split for 1NF & isolated retries)
INSERT INTO dim_source (source_key, name, category, url, enabled, timeout_sec, notes)
VALUES
    (
        'nbp_fx',
        'NBP Table A Exchange Rates',
        'api',
        'https://api.nbp.pl/api/exchangerates/tables/a/?format=json',
        TRUE,
        15,
        'Source #1a: keyless HTTPS JSON; official PLN mid rates.'
    ),
    (
        'nbp_gold',
        'NBP Gold Prices (last 30)',
        'api',
        'https://api.nbp.pl/api/cenyzlota/last/30/?format=json',
        TRUE,
        15,
        'Source #1b: keyless HTTPS JSON; PLN per gram of gold.'
    ),
    (
        'frankfurter',
        'Frankfurter EUR Rates',
        'api',
        'https://api.frankfurter.dev/v2/rates?quotes=usd,gbp',
        TRUE,
        15,
        'Source #2: keyless EUR reference rates; reconciles against ecb_html.'
    ),
    (
        'gus_bdl',
        'GUS BDL Subjects',
        'api',
        'https://bdl.stat.gov.pl/api/v1/subjects?format=json',
        TRUE,
        20,
        'Source #3: keyless Polish stats; 5 req/s & 100 req/15m anon limit. Add 1 indicator endpoint in Module 2.'
    ),
    (
        'coingecko',
        'CoinGecko Spot Crypto',
        'api',
        'https://api.coingecko.com/api/v3/simple/price?ids=bitcoin,ethereum&vs_currencies=usd',
        TRUE,
        15,
        'Source #4: shared IP limit (~5 req/min); ideal for real HTTP 429 backoff.'
    ),
    (
        'ecb_html',
        'ECB Reference Rates HTML',
        'html',
        'https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html',
        TRUE,
        15,
        'Source #5: static HTML table; cross-checks Frankfurter ECB-derived rates.'
    ),
    (
        'quotes_js',
        'Quotes to Scrape (JS SPA)',
        'spa',
        'https://quotes.toscrape.com/js/',
        TRUE,
        30,
        'Source #6: isolated Playwright benchmark. Confirm acceptability with professor.'
    )
ON CONFLICT (source_key) DO NOTHING;