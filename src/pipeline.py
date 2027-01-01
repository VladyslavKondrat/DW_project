import argparse
import asyncio
import sys
import time

import httpx

from src.db import connect
from src.ingestion.fetch_apis import USER_AGENT, fetch_one, log_runs
from src.ingestion.fetch_ecb_html import DEFAULT_SELECTOR, fetch_ecb_html
from src.transform.load_dw import PARSERS, import_spa_meta, latest_file, load_source_rows


def get_sources(target: str) -> list[tuple[str, str, str, bool, int]]:
    with connect() as conn, conn.cursor() as cur:
        if target == "all":
            cur.execute(
                """
                SELECT source_key, category, url, enabled, timeout_sec
                FROM dim_source
                ORDER BY source_key;
                """
            )
        else:
            cur.execute(
                """
                SELECT source_key, category, url, enabled, timeout_sec
                FROM dim_source
                WHERE source_key = %s;
                """,
                (target,),
            )
        return cur.fetchall()


async def fetch_api_batch(
    api_rows: list[tuple[str, str, int]], concurrency: int
) -> list[dict]:
    semaphore = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
    ) as client:
        tasks = [
            fetch_one(client, semaphore, key, url, timeout_sec)
            for key, url, timeout_sec in api_rows
        ]
        results = await asyncio.gather(*tasks)
    log_runs(results)
    return results


def load_selected(source_keys: list[str], failed_fetches: set[str]) -> int:
    if "quotes_js" in source_keys:
        with connect() as conn:
            imported = import_spa_meta(conn)
        print(f"[quotes_js] imported {imported} new .meta.json log row(s)")

    total = 0
    for key in source_keys:
        if key not in PARSERS:
            continue
        if key in failed_fetches:
            print(f"[{key}] load skipped (fetch failed in this run)")
            continue
        pattern, parser = PARSERS[key]
        raw_path = latest_file(key, pattern)
        if raw_path is None:
            print(f"[{key}] load skipped (no raw {pattern} file)")
            continue
        try:
            rows = parser(raw_path)
            with connect() as conn:
                loaded = load_source_rows(conn, key, raw_path, rows)
            total += loaded
            print(f"[{key}] loaded {loaded} row(s) from {raw_path.name}")
        except (ValueError, KeyError, OSError) as exc:
            print(f"[{key}] load ERROR (isolated) on {raw_path.name}: {exc}")
    return total


def run_once(args: argparse.Namespace) -> None:
    rows = get_sources(args.source)
    if not rows:
        print(f"Unknown source_key '{args.source}'. Check dim_source.")
        sys.exit(1)

    failed_fetches: set[str] = set()
    if not args.skip_fetch:
        api_batch = []
        for key, cat, url, enabled, timeout_sec in rows:
            if not enabled:
                print(f"[{key}] skipped (enabled=FALSE in dim_source)")
                failed_fetches.add(key)
                continue
            if cat == "api":
                api_batch.append((key, url, timeout_sec))
            elif cat == "html":
                rec = fetch_ecb_html(selector=args.selector)
                if rec.get("status") != "ok":
                    failed_fetches.add(key)
            elif cat == "spa":
                print(
                    f"[{key}] SPA fetch runs in spa_worker: "
                    "docker compose --profile spa run --rm spa_worker "
                    "python -m src.ingestion.fetch_spa_quotes"
                )

        if api_batch:
            results = asyncio.run(fetch_api_batch(api_batch, args.concurrency))
            for rec in results:
                if rec.get("status") != "ok":
                    failed_fetches.add(rec["source_key"])

    load_keys = [r[0] for r in rows]
    total = load_selected(load_keys, failed_fetches)
    print(f"Cycle complete: {total} fact row(s) upserted.")


def main() -> None:
    parser = argparse.ArgumentParser(description="DW currency rates ELT runner")
    parser.add_argument("--source", default="all", help="dim_source key or 'all'")
    parser.add_argument("--skip-fetch", action="store_true", help="replay raw files only")
    parser.add_argument("--concurrency", type=int, default=4, help="async API semaphore limit")
    parser.add_argument("--selector", default=DEFAULT_SELECTOR, help="override ECB CSS selector")
    parser.add_argument("--interval-sec", type=int, default=0, help="0=run once; >0=repeat")
    parser.add_argument("--max-runs", type=int, default=0, help="stop after N scheduled runs (0=forever)")
    args = parser.parse_args()

    if args.concurrency < 1:
        parser.error("--concurrency must be >= 1")

    run_num = 0
    try:
        while True:
            run_num += 1
            print(f"\n=== Pipeline run #{run_num} (source={args.source}) ===")
            run_once(args)
            if args.interval_sec <= 0 or (args.max_runs and run_num >= args.max_runs):
                break
            print(f"Sleeping {args.interval_sec}s before next run...")
            time.sleep(args.interval_sec)
    except KeyboardInterrupt:
        print("\nStopped cleanly.")


if __name__ == "__main__":
    main()