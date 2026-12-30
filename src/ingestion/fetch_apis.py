import asyncio
import os
import random
import resource
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv

from src.db import connect

load_dotenv()

RAW_DATA_DIR = Path(os.environ.get("RAW_DATA_DIR", "/app/data/raw"))
MAX_RETRIES = 3
BASE_DELAY_SEC = 1.0
MAX_BACKOFF_SEC = 30.0
USER_AGENT = "dw-currency-rates/1.0 (university coursework)"


def get_api_sources() -> list[tuple[str, str, int]]:
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT source_key, url, timeout_sec
            FROM dim_source
            WHERE category = 'api' AND enabled = TRUE
            ORDER BY source_key;
            """
        )
        return cur.fetchall()


def save_raw(source_key: str, content: bytes, ext: str = "json") -> Path:
    folder = RAW_DATA_DIR / source_key
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    path = folder / f"{stamp}.{ext}"
    path.write_bytes(content)
    return path


def retry_delay(attempt: int, retry_after: str | None) -> float:
    if retry_after:
        try:
            return min(max(float(retry_after), 0.0), MAX_BACKOFF_SEC)
        except ValueError:
            pass  # Fall back to exponential backoff for HTTP-date headers
    return min(BASE_DELAY_SEC * (2**attempt), MAX_BACKOFF_SEC) + random.uniform(0, 0.5)


def count_top_level(payload: object) -> int:
    # Rough pre-transform count; Module 4 computes exact fact rows
    if isinstance(payload, (list, dict)):
        return len(payload)
    return 1


async def fetch_one(
    client: httpx.AsyncClient,
    semaphore: asyncio.Semaphore,
    source_key: str,
    url: str,
    timeout_sec: int,
) -> dict:
    async with semaphore:
        started_at = datetime.now(timezone.utc)
        t0 = time.perf_counter()
        http_status: int | None = None
        rows_extracted = 0
        status = "error"
        error_message: str | None = None
        saved_path: str | None = None

        for attempt in range(MAX_RETRIES + 1):
            try:
                resp = await client.get(url, timeout=timeout_sec)
                http_status = resp.status_code

                if resp.status_code == 200:
                    path = save_raw(source_key, resp.content, "json")
                    saved_path = str(path)
                    try:
                        payload = resp.json()
                    except ValueError as exc:
                        status = "error"
                        error_message = f"Invalid JSON (saved to {path.name}): {exc}"
                        break
                    rows_extracted = count_top_level(payload)
                    status = "ok"
                    break

                if resp.status_code == 429 or resp.status_code >= 500:
                    if attempt < MAX_RETRIES:
                        delay = retry_delay(attempt, resp.headers.get("Retry-After"))
                        print(
                            f"[{source_key}] HTTP {resp.status_code} on attempt "
                            f"{attempt + 1}; retrying in {delay:.2f}s"
                        )
                        await asyncio.sleep(delay)
                        continue
                    status = "retry_exhausted"
                    error_message = f"HTTP {resp.status_code} after {MAX_RETRIES} retries"
                    break

                # Non-retryable client/redirect error (e.g., 400, 403, 404)
                status = "error"
                error_message = f"HTTP {resp.status_code}: {resp.text[:200]}"
                break

            except httpx.RequestError as exc:
                if attempt < MAX_RETRIES:
                    delay = retry_delay(attempt, None)
                    print(
                        f"[{source_key}] {type(exc).__name__} on attempt "
                        f"{attempt + 1}; retrying in {delay:.2f}s"
                    )
                    await asyncio.sleep(delay)
                    continue
                status = "retry_exhausted"
                error_message = f"{type(exc).__name__} after {MAX_RETRIES} retries: {exc}"
                break

        duration_ms = int((time.perf_counter() - t0) * 1000)
        peak_mem_mb = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 2)
        print(
            f"[{source_key}] status={status} http={http_status} "
            f"items={rows_extracted} time={duration_ms}ms file={saved_path or '-'}"
        )
        return {
            "source_key": source_key,
            "started_at": started_at,
            "duration_ms": duration_ms,
            "http_status": http_status,
            "rows_extracted": rows_extracted,
            "rows_loaded": 0,
            "peak_mem_mb": peak_mem_mb,
            "status": status,
            "error_message": error_message,
        }


def log_runs(rows: list[dict]) -> None:
    if not rows:
        return
    with connect() as conn, conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO etl_run_log (
                source_key, started_at, duration_ms, http_status,
                rows_extracted, rows_loaded, peak_mem_mb, status, error_message
            )
            VALUES (
                %(source_key)s, %(started_at)s, %(duration_ms)s, %(http_status)s,
                %(rows_extracted)s, %(rows_loaded)s, %(peak_mem_mb)s, %(status)s, %(error_message)s
            );
            """,
            rows,
        )


async def run_all(concurrency: int = 4) -> list[dict]:
    sources = get_api_sources()
    if not sources:
        print("No enabled API sources found in dim_source.")
        return []

    semaphore = asyncio.Semaphore(concurrency)
    t0 = time.perf_counter()
    async with httpx.AsyncClient(
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
    ) as client:
        tasks = [
            fetch_one(client, semaphore, key, url, timeout_sec)
            for key, url, timeout_sec in sources
        ]
        results = await asyncio.gather(*tasks)

    wall_ms = int((time.perf_counter() - t0) * 1000)
    log_runs(results)
    print(f"Done: {len(results)} API source(s) processed in {wall_ms}ms wall time.")
    return results


if __name__ == "__main__":
    asyncio.run(run_all())