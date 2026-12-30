import json
import os
import resource
import time
from datetime import datetime, timezone
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

SOURCE_KEY = "quotes_js"
RAW_DATA_DIR = Path(os.environ.get("RAW_DATA_DIR", "/app/data/raw"))
TARGET_URL = os.environ.get("SPA_TARGET_URL", "https://quotes.toscrape.com/js/")
TIMEOUT_MS = int(os.environ.get("SPA_TIMEOUT_SEC", "30")) * 1000
QUOTE_SELECTOR = os.environ.get("SPA_ITEM_SELECTOR", ".quote")


def fetch_spa() -> dict:
    started_at = datetime.now(timezone.utc)
    stamp = started_at.strftime("%Y%m%dT%H%M%S_%fZ")
    folder = RAW_DATA_DIR / SOURCE_KEY
    folder.mkdir(parents=True, exist_ok=True)
    html_path = folder / f"{stamp}.html"
    meta_path = folder / f"{stamp}.meta.json"

    t0 = time.perf_counter()
    http_status: int | None = None
    rows_extracted = 0
    status = "error"
    error_message: str | None = None

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                resp = page.goto(TARGET_URL, wait_until="networkidle", timeout=TIMEOUT_MS)
                http_status = resp.status if resp else None
                try:
                    page.wait_for_selector(QUOTE_SELECTOR, timeout=TIMEOUT_MS)
                finally:
                    # Save DOM snapshot even if selector wait times out
                    html_path.write_bytes(page.content().encode("utf-8"))
                rows_extracted = page.locator(QUOTE_SELECTOR).count()
                if rows_extracted > 0:
                    status = "ok"
                else:
                    error_message = f"Selector '{QUOTE_SELECTOR}' matched 0 items"
            finally:
                browser.close()
    except PlaywrightError as exc:
        error_message = f"{type(exc).__name__}: {str(exc)[:300]}"

    duration_ms = int((time.perf_counter() - t0) * 1000)
    py_mem_mb = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 2)

    meta = {
        "source_key": SOURCE_KEY,
        "url": TARGET_URL,
        "started_at": started_at.isoformat(),
        "duration_ms": duration_ms,
        "http_status": http_status,
        "rows_extracted": rows_extracted,
        "rows_loaded": 0,
        "peak_mem_mb": py_mem_mb,
        "status": status,
        "error_message": error_message,
        "raw_html_file": str(html_path) if html_path.exists() else None,
    }
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(json.dumps(meta, indent=2))
    return meta


if __name__ == "__main__":
    fetch_spa()