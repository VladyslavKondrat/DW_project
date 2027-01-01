# Experiments & Engineering Log

## Initial Assumptions & Constraints
- Scope: 6 low-friction sources (4 keyless APIs, 1 static HTML table, 1 dynamic SPA).
- Architecture: ELT with timestamped raw payloads in `./data/raw/{source}/` before loading PostgreSQL 18.
- Non-goals: No anti-bot bypassing, proxy pools, message brokers, or frontend UI unless justified by a real bottleneck.
- Open check: Confirm with professor that `https://quotes.toscrape.com/js/` is acceptable for the SPA benchmark.

## Run History & Observations
<!-- Append 2-4 lines after each module -->
- **Module 0 (Setup):** Initialized lean repo skeleton, `.env.example`, `.gitignore` (excluding raw payloads and `.env`), and minimal `requirements.txt` without `playwright`/`pandas` to isolate Chromium overhead and keep container RAM measurable. *Limitation:* Dependency versions use major/minor bounds until locked inside Docker in Module 1.

**Module 1 (Infra & Schema):** Added `postgres:18` (volume at `/var/lib/postgresql`), lightweight `pipeline` (`python:3.12-slim`), and profiled `spa_worker` (`init: true`, `ipc: host`, no DB coupling). Created star schema with `NUMERIC(20, 6)` values, composite PK on `fact_rate` for idempotent upserts, and 7 `dim_source` rows covering 6 logical sources. *Limitation:* `docker-entrypoint-initdb.d` executes only on an empty volume; later schema changes require manual `psql` execution or `down -v`.

- **Module 2 (Async API Ingestion):** Added `src/ingestion/fetch_apis.py` reading enabled `category='api'` rows from `dim_source`, fetching concurrently via `httpx.AsyncClient` + `asyncio.Semaphore`, writing UTC-timestamped raw JSON to `data/raw/{source_key}/`, and retrying `429`/`5xx`/network errors with exponential backoff + jitter + `Retry-After`. *Limitation:* `ru_maxrss` records process-wide peak RAM rather than per-source RAM, and `rows_extracted` is only a top-level item count until Module 4 parsing.

**Module 2/3 live baseline (`etl_run_log`):** APIs `coingecko` (141 ms), `frankfurter` (169 ms), `nbp_fx` (154 ms), `nbp_gold` (136 ms) all hit HTTP 200 at 45.71–45.87 MB `ru_maxrss`; `ecb_html` hit HTTP 200 (29 rows, 376 ms, 49.30 MB). Saved snapshot `20261230T220228_757616Z.html` shows columns `Currency | Spot | Chart`.

**Module 4 (Transform, Load & Reconciliation):** Added `src/transform/load_dw.py` parsing raw snapshots into `dim_date`, `dim_asset`, and `fact_rate` via `ON CONFLICT` upserts with `Decimal(str(...))` precision and `.meta.json` import for `quotes_js`. Added `sql/02_checks.sql` reconciling `ecb_html` vs `frankfurter` (accounting for date lag and Frankfurter v2 default multi-provider blending). *Limitation:* `gus_bdl` currently maps only `results` subject count until the endpoint recovers from HTTP 503 and we switch to a numeric indicator.

**Module 5 fault drills (`src.drills --drill all`):** `drill_429` succeeded on attempt 3 in `3288 ms` (`1.00 s` `Retry-After` + `2.28 s` exponential backoff w/ jitter + ~8 ms overhead). `drill_bad_json` failed fast on attempt 1 (`0 ms`, HTTP 200) while preserving raw bytes `'{"rate": 1.05, "truncated":'` on disk before raising `Expecting value: line 1 column 28 (char 27)`. *Limitation:* `retry_delay()` handles numeric `Retry-After` seconds; HTTP-date values fall back to exponential backoff.

**Module 6 (Benchmarks setup):** Added `docker-compose.bench.yml` (`0.25 CPU / 128M RAM` cap on `pipeline`) and stdlib-safe `src/bench.py` reading cgroup v2 `memory.peak`, `memory.stat`, and `cpu.stat` (`usage_usec`, `nr_throttled`) to capture multi-process Chromium overhead and throttling beyond `ru_maxrss`. Excluded CoinGecko/GUS BDL from the 8-request sweep to avoid shared-IP 429s and known 503 noise. *Fill the table below only after pasting real JSON outputs.*



## Bugs, Failures & Pivots
<!-- Preserve real errors, root causes, and fixes here for the oral defense -->

## Module 6 Benchmark Results (Fill with real measurements only)
| Experiment | Config / Limits | Avg Duration (ms) | Peak RAM (MB) | CPU % | Status / Notes |
|---|---|---|---|---|---|
| 1. Source types | API vs HTML vs SPA | _TBD_ | _TBD_ | _TBD_ | _TBD_ |
| 2. Concurrency sweep | 1 vs 4 vs 8 async reqs | _TBD_ | _TBD_ | _TBD_ | _TBD_ |
| 3. ELT replay | Parser fix, 0 network | _TBD_ | _TBD_ | _TBD_ | _TBD_ |




### Experiment 0 — Confirm Limits Are Actually Enforced

docker compose -f docker-compose.yml -f docker-compose.bench.yml config --services
docker inspect -f '{{.Name}} mem={{.HostConfig.Memory}} nanocpus={{.HostConfig.NanoCpus}}' dw_project-db-1
docker stats --no-stream --format "table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.MemPerc}}"


### Experiment 1 — API vs. Static HTML vs. Playwright SPA

docker compose run --rm pipeline python -m src.bench cgroup-run --label api_frankfurter -- python -m src.pipeline --source frankfurter
docker compose run --rm pipeline python -m src.bench cgroup-run --label html_ecb -- python -m src.pipeline --source ecb_html
docker compose --profile spa run --rm spa_worker python -m src.bench cgroup-run --label spa_quotes -- python -m src.ingestion.fetch_spa_quotes


### Experiment 2 — Concurrency Sweep

docker compose -f docker-compose.yml -f docker-compose.bench.yml run --rm pipeline python -m src.bench exp2-sweep --concurrency 1 --requests 8
docker compose -f docker-compose.yml -f docker-compose.bench.yml run --rm pipeline python -m src.bench exp2-sweep --concurrency 4 --requests 8
docker compose -f docker-compose.yml -f docker-compose.bench.yml run --rm pipeline python -m src.bench exp2-sweep --concurrency 8 --requests 8


### Experiment 3 — Zero-Network ELT Replay Proof

# 1. Baseline snapshot (raw files, log count, fact count, latest XAU price)
ls -1 data/raw/nbp_gold | wc -l
docker compose exec db psql -U dw_user -d dw_rates -c "SELECT (SELECT COUNT(*) FROM etl_run_log) AS log_cnt, (SELECT COUNT(*) FROM fact_rate) AS fact_cnt;"
docker compose exec db psql -U dw_user -d dw_rates -c "SELECT d.full_date, f.value FROM fact_rate f JOIN dim_asset a ON a.asset_key=f.asset_key JOIN dim_date d ON d.date_key=f.date_key WHERE f.source_key='nbp_gold' AND a.code='XAU' ORDER BY d.full_date DESC LIMIT 2;"

# 2. Inject simulated 10x parser bug and verify corrupted DB value
docker compose run --rm pipeline python -m src.bench exp3-bug
docker compose exec db psql -U dw_user -d dw_rates -c "SELECT d.full_date, f.value FROM fact_rate f JOIN dim_asset a ON a.asset_key=f.asset_key JOIN dim_date d ON d.date_key=f.date_key WHERE f.source_key='nbp_gold' AND a.code='XAU' ORDER BY d.full_date DESC LIMIT 2;"

# 3. Replay fixed real parser from ./data/raw/ with ZERO network calls (--skip-fetch)
docker compose run --rm pipeline python -m src.pipeline --source nbp_gold --skip-fetch

# 4. Prove XAU restored, row count unchanged, etl_run_log unchanged, raw file count unchanged
ls -1 data/raw/nbp_gold | wc -l
docker compose exec db psql -U dw_user -d dw_rates -c "SELECT (SELECT COUNT(*) FROM etl_run_log) AS log_cnt, (SELECT COUNT(*) FROM fact_rate) AS fact_cnt;"
docker compose exec db psql -U dw_user -d dw_rates -c "SELECT d.full_date, f.value FROM fact_rate f JOIN dim_asset a ON a.asset_key=f.asset_key JOIN dim_date d ON d.date_key=f.date_key WHERE f.source_key='nbp_gold' AND a.code='XAU' ORDER BY d.full_date DESC LIMIT 2;"

