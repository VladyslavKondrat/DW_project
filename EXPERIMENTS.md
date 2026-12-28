# Experiments & Engineering Log

## Initial Assumptions & Constraints
- Scope: 6 low-friction sources (4 keyless APIs, 1 static HTML table, 1 dynamic SPA).
- Architecture: ELT with timestamped raw payloads in `./data/raw/{source}/` before loading PostgreSQL 18.
- Non-goals: No anti-bot bypassing, proxy pools, message brokers, or frontend UI unless justified by a real bottleneck.
- Open check: Confirm with professor that `https://quotes.toscrape.com/js/` is acceptable for the SPA benchmark.

## Run History & Observations
<!-- Append 2-4 lines after each module -->

## Bugs, Failures & Pivots
<!-- Preserve real errors, root causes, and fixes here for the oral defense -->

## Module 6 Benchmark Results (Fill with real measurements only)
| Experiment | Config / Limits | Avg Duration (ms) | Peak RAM (MB) | CPU % | Status / Notes |
|---|---|---|---|---|---|
| 1. Source types | API vs HTML vs SPA | _TBD_ | _TBD_ | _TBD_ | _TBD_ |
| 2. Concurrency sweep | 1 vs 4 vs 8 async reqs | _TBD_ | _TBD_ | _TBD_ | _TBD_ |
| 3. ELT replay | Parser fix, 0 network | _TBD_ | _TBD_ | _TBD_ | _TBD_ |