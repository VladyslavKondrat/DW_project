import argparse
import asyncio
import tempfile
from pathlib import Path

import httpx

from src.ingestion import fetch_apis


async def drill_429() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, headers={"Retry-After": "1"}, text="rate limited")
        if attempts == 2:
            return httpx.Response(429, text="rate limited (no Retry-After)")
        return httpx.Response(200, json={"bitcoin": {"usd": 99999}})

    original_dir = fetch_apis.RAW_DATA_DIR
    with tempfile.TemporaryDirectory() as tmp:
        fetch_apis.RAW_DATA_DIR = Path(tmp)
        try:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                res = await fetch_apis.fetch_one(
                    client,
                    asyncio.Semaphore(1),
                    "drill_429",
                    "https://example.test/crypto",
                    5,
                )
            print(f"[drill_429] attempts={attempts} result_status={res['status']} duration_ms={res['duration_ms']}")
        finally:
            fetch_apis.RAW_DATA_DIR = original_dir


async def drill_bad_json() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(
            200,
            content=b'{"rate": 1.05, "truncated":',
            headers={"content-type": "application/json"},
        )

    original_dir = fetch_apis.RAW_DATA_DIR
    with tempfile.TemporaryDirectory() as tmp:
        fetch_apis.RAW_DATA_DIR = Path(tmp)
        try:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
                res = await fetch_apis.fetch_one(
                    client,
                    asyncio.Semaphore(1),
                    "drill_bad_json",
                    "https://example.test/malformed",
                    5,
                )
            saved = list((Path(tmp) / "drill_bad_json").glob("*.json"))
            raw_preview = saved[0].read_text(encoding="utf-8") if saved else None
            print(
                f"[drill_bad_json] attempts={attempts} result_status={res['status']} "
                f"error={res['error_message']} saved_bytes={raw_preview!r}"
            )
        finally:
            fetch_apis.RAW_DATA_DIR = original_dir


async def main() -> None:
    parser = argparse.ArgumentParser(description="Fault-tolerance drills (no DB writes)")
    parser.add_argument("--drill", choices=["429", "bad-json", "all"], default="all")
    args = parser.parse_args()

    if args.drill in ("429", "all"):
        await drill_429()
    if args.drill in ("bad-json", "all"):
        await drill_bad_json()


if __name__ == "__main__":
    asyncio.run(main())