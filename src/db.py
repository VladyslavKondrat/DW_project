import os
import psycopg
from dotenv import load_dotenv

load_dotenv()


def connect(timeout_sec: int = 5) -> psycopg.Connection:
    return psycopg.connect(
        host=os.environ["POSTGRES_HOST"],
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
        dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        connect_timeout=timeout_sec,
    )


def check_db() -> None:
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT version();")
        pg_version = cur.fetchone()[0]

        cur.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public'
            ORDER BY table_name;
            """
        )
        tables = [row[0] for row in cur.fetchall()]

        cur.execute(
            "SELECT source_key, category, enabled FROM dim_source ORDER BY source_key;"
        )
        sources = cur.fetchall()

    print(f"Connected: {pg_version}")
    print(f"Tables ({len(tables)}): {', '.join(tables)}")
    print(f"Seeded sources ({len(sources)}):")
    for key, cat, enabled in sources:
        print(f"  - {key:<12} [{cat}] enabled={enabled}")


if __name__ == "__main__":
    check_db()