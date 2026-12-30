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

## Bugs, Failures & Pivots
<!-- Preserve real errors, root causes, and fixes here for the oral defense -->

## Module 6 Benchmark Results (Fill with real measurements only)
| Experiment | Config / Limits | Avg Duration (ms) | Peak RAM (MB) | CPU % | Status / Notes |
|---|---|---|---|---|---|
| 1. Source types | API vs HTML vs SPA | _TBD_ | _TBD_ | _TBD_ | _TBD_ |
| 2. Concurrency sweep | 1 vs 4 vs 8 async reqs | _TBD_ | _TBD_ | _TBD_ | _TBD_ |
| 3. ELT replay | Parser fix, 0 network | _TBD_ | _TBD_ | _TBD_ | _TBD_ |