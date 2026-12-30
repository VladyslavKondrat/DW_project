import os
import resource
import time
from datetime import datetime, timezone

import httpx
from bs4 import BeautifulSoup
from dotenv import load_dotenv

from src.db import connect
from src.ingestion.fetch_apis import USER_AGENT, log_runs, save_raw

load_dotenv()

SOURCE_KEY = "ecb_html"
DEFAULT_SELECTOR = os.environ.get("ECB_TABLE_SELECTOR", "table.forextable tr")


def get_source_config(source_key: str) -> tuple[str, int] | None:
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT url, timeout_sec
            FROM dim_source
            WHERE source_key = %s AND enabled = TRUE;
            """,
            (source_key,),
        )
        return cur.fetchone()


def fetch_ecb_html(selector: str = DEFAULT_SELECTOR) -> dict:
    config = get_source_config(SOURCE_KEY)
    if config is None:
        print(f"[{SOURCE_KEY}] skipped (disabled or missing in dim_source)")
        return {"source_key": SOURCE_KEY, "status": "skipped"}

    url, timeout_sec = config
    started_at = datetime.now(timezone.utc)
    t0 = time.perf_counter()
    http_status: int | None = None
    rows_extracted = 0
    status = "error"
    error_message: str | None = None
    saved_path: str | None = None

    try:
        resp = httpx.get(
            url,
            headers={"User-Agent": USER_AGENT},
            timeout=timeout_sec,
            follow_redirects=True,
        )
        http_status = resp.status_code

        if resp.status_code == 200:
            path = save_raw(SOURCE_KEY, resp.content, "html")
            saved_path = str(path)

            soup = BeautifulSoup(resp.content, "html.parser")
            rows = [tr for tr in soup.select(selector) if tr.find("td")]
            rows_extracted = len(rows)

            if rows_extracted > 0:
                status = "ok"
            else:
                tables = [t.get("class") for t in soup.find_all("table")]
                status = "error"
                error_message = (
                    f"Selector '{selector}' matched 0 data rows (saved {path.name}); "
                    f"found tables={tables}"
                )
        else:
            error_message = f"HTTP {resp.status_code}"
    except httpx.RequestError as exc:
        error_message = f"{type(exc).__name__}: {exc}"

    duration_ms = int((time.perf_counter() - t0) * 1000)
    peak_mem_mb = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 2)

    print(
        f"[{SOURCE_KEY}] status={status} http={http_status} "
        f"rows={rows_extracted} time={duration_ms}ms file={saved_path or '-'}"
    )
    if error_message:
        print(f"[{SOURCE_KEY}] error={error_message}")

    record = {
        "source_key": SOURCE_KEY,
        "started_at": started_at,
        "duration_ms": duration_ms,
        "http_status": http_status,
        "rows_extracted": rows_extracted,
        "rows_loaded": 0,
        "peak_mem_mb": peak_mem_mb,
        "status": status,
        "error_message": error_message,
    }
    log_runs([record])
    return record


if __name__ == "__main__":
    fetch_ecb_html()