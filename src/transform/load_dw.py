import json
import os
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from bs4 import BeautifulSoup
from dotenv import load_dotenv

from src.db import connect

load_dotenv()

RAW_DATA_DIR = Path(os.environ.get("RAW_DATA_DIR", "/app/data/raw"))
COINGECKO_CODES = {"bitcoin": ("BTC", "Bitcoin"), "ethereum": ("ETH", "Ethereum")}
DATE_RE = re.compile(r"\b(\d{1,2}\s+[A-Za-z]+\s+\d{4})\b")


def latest_file(source_key: str, pattern: str) -> Path | None:
    folder = RAW_DATA_DIR / source_key
    if not folder.exists():
        return None
    files = sorted(folder.glob(pattern))
    return files[-1] if files else None


def date_from_filename(path: Path) -> date:
    return datetime.strptime(path.name[:8], "%Y%m%d").date()


def to_decimal(raw: object) -> Decimal:
    return Decimal(str(raw))


def parse_nbp_fx(path: Path) -> list[tuple]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = []
    for table in payload:
        obs_date = date.fromisoformat(table["effectiveDate"])
        for rate in table["rates"]:
            rows.append(
                (
                    obs_date,
                    rate["code"].upper(),
                    "fiat",
                    rate["currency"],
                    "PLN",
                    to_decimal(rate["mid"]),
                )
            )
    return rows


def parse_nbp_gold(path: Path) -> list[tuple]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return [
        (
            date.fromisoformat(item["data"]),
            "XAU",
            "metal",
            "Gold (1g, 1000 fineness)",
            "PLN",
            to_decimal(item["cena"]),
        )
        for item in payload
    ]


def parse_frankfurter(path: Path) -> list[tuple]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return [
        (
            date.fromisoformat(item["date"]),
            item["quote"].upper(),
            "fiat",
            f"{item['quote'].upper()} (Frankfurter)",
            item["base"].upper(),
            to_decimal(item["rate"]),
        )
        for item in payload
    ]


def parse_coingecko(path: Path) -> list[tuple]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    obs_date = date_from_filename(path)
    rows = []
    for coin_id, quotes in payload.items():
        code, name = COINGECKO_CODES.get(coin_id, (coin_id.upper(), coin_id.title()))
        for vs_curr, price in quotes.items():
            if price is not None:
                rows.append((obs_date, code, "crypto", name, vs_curr.upper(), to_decimal(price)))
    return rows


def parse_gus_bdl(path: Path) -> list[tuple]:
    # Parses subject metadata count; swap to /api/v1/data/by-variable/{id} when BDL is healthy
    payload = json.loads(path.read_text(encoding="utf-8"))
    obs_date = date_from_filename(path)
    count = len(payload.get("results", []))
    return [(obs_date, "BDL_SUBJECTS", "macro", "GUS BDL Subject Count", "NONE", to_decimal(count))]


def parse_ecb_date(soup: BeautifulSoup, fallback: date) -> date:
    for el in soup.select("h1, h2, h3, h4, caption"):
        match = DATE_RE.search(el.get_text(" ", strip=True))
        if match:
            try:
                return datetime.strptime(match.group(1), "%d %B %Y").date()
            except ValueError:
                continue
    print(f"[ecb_html] WARNING: could not parse date heading, falling back to {fallback}")
    return fallback


def parse_ecb_html(path: Path) -> list[tuple]:
    soup = BeautifulSoup(path.read_bytes(), "html.parser")
    obs_date = parse_ecb_date(soup, date_from_filename(path))
    rows = []
    for tr in soup.select("table.forextable tr"):
        cells = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
        if len(cells) < 3:
            continue
        cleaned = re.sub(r"[^0-9.\-]", "", cells[2])
        if not cleaned:
            continue
        try:
            value = Decimal(cleaned)
        except InvalidOperation:
            continue
        rows.append((obs_date, cells[0].upper(), "fiat", cells[1], "EUR", value))
    return rows


def parse_quotes_js(path: Path) -> list[tuple]:
    soup = BeautifulSoup(path.read_bytes(), "html.parser")
    valid_quotes = [
        q for q in soup.select("div.quote") if q.select_one("span.text") and q.select_one("small.author")
    ]
    obs_date = date_from_filename(path)
    return [
        (
            obs_date,
            "QUOTES_COUNT",
            "text_demo",
            "JS-rendered quotes count (page 1)",
            "NONE",
            to_decimal(len(valid_quotes)),
        )
    ]


PARSERS = {
    "nbp_fx": ("*.json", parse_nbp_fx),
    "nbp_gold": ("*.json", parse_nbp_gold),
    "frankfurter": ("*.json", parse_frankfurter),
    "coingecko": ("*.json", parse_coingecko),
    "gus_bdl": ("*.json", parse_gus_bdl),
    "ecb_html": ("*.html", parse_ecb_html),
    "quotes_js": ("*.html", parse_quotes_js),
}


def import_spa_meta(conn) -> int:
    folder = RAW_DATA_DIR / "quotes_js"
    if not folder.exists():
        return 0
    imported = 0
    with conn.cursor() as cur:
        for meta_file in sorted(folder.glob("*.meta.json")):
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            started_at = datetime.fromisoformat(meta["started_at"])
            cur.execute(
                "SELECT 1 FROM etl_run_log WHERE source_key = %s AND started_at = %s;",
                (meta["source_key"], started_at),
            )
            if cur.fetchone():
                continue
            cur.execute(
                """
                INSERT INTO etl_run_log (
                    source_key, started_at, duration_ms, http_status,
                    rows_extracted, rows_loaded, peak_mem_mb, status, error_message
                )
                VALUES (%s, %s, %s, %s, %s, 0, %s, %s, %s);
                """,
                (
                    meta["source_key"],
                    started_at,
                    meta.get("duration_ms"),
                    meta.get("http_status"),
                    meta.get("rows_extracted", 0),
                    meta.get("peak_mem_mb"),
                    meta.get("status", "error"),
                    meta.get("error_message"),
                ),
            )
            imported += 1
    return imported


def load_source_rows(conn, source_key: str, raw_path: Path, rows: list[tuple]) -> int:
    if not rows:
        return 0
    with conn.cursor() as cur:
        for obs_date, code, asset_type, name, base_currency, value in rows:
            date_key = int(obs_date.strftime("%Y%m%d"))
            cur.execute(
                """
                INSERT INTO dim_date (date_key, full_date, year, month, day, is_weekend)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (date_key) DO NOTHING;
                """,
                (date_key, obs_date, obs_date.year, obs_date.month, obs_date.day, obs_date.weekday() >= 5),
            )
            cur.execute(
                """
                INSERT INTO dim_asset (code, asset_type, name)
                VALUES (%s, %s, %s)
                ON CONFLICT (code, asset_type) DO UPDATE SET name = EXCLUDED.name
                RETURNING asset_key;
                """,
                (code, asset_type, name),
            )
            asset_key = cur.fetchone()[0]
            cur.execute(
                """
                INSERT INTO fact_rate (
                    date_key, asset_key, source_key, base_currency, value, raw_payload_path, ingested_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, NOW())
                ON CONFLICT (date_key, asset_key, source_key, base_currency)
                DO UPDATE SET
                    value = EXCLUDED.value,
                    raw_payload_path = EXCLUDED.raw_payload_path,
                    ingested_at = NOW();
                """,
                (date_key, asset_key, source_key, base_currency, value, str(raw_path)),
            )
        cur.execute(
            """
            UPDATE etl_run_log
            SET rows_loaded = %s
            WHERE run_id = (
                SELECT run_id FROM etl_run_log
                WHERE source_key = %s AND status = 'ok'
                ORDER BY started_at DESC
                LIMIT 1
            );
            """,
            (len(rows), source_key),
        )
    return len(rows)


def run_load() -> None:
    with connect() as conn:
        imported = import_spa_meta(conn)
        print(f"[quotes_js] imported {imported} new .meta.json log row(s)")

        total_loaded = 0
        for source_key, (pattern, parser) in PARSERS.items():
            raw_path = latest_file(source_key, pattern)
            if raw_path is None:
                print(f"[{source_key}] skipped (no raw {pattern} file)")
                continue
            rows = parser(raw_path)
            loaded = load_source_rows(conn, source_key, raw_path, rows)
            total_loaded += loaded
            print(f"[{source_key}] loaded {loaded} row(s) from {raw_path.name}")

    print(f"Done: {total_loaded} total fact row(s) upserted.")


if __name__ == "__main__":
    run_load()