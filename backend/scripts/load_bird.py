"""Load BIRD Mini-Dev (PostgreSQL version) into a `bird` database for the evals.

    curl -L -o data/bird/minidev.zip https://bird-bench.oss-cn-beijing.aliyuncs.com/minidev.zip
    (cd data/bird && unzip minidev.zip)
    cd backend && uv run python -m scripts.load_bird

BIRD's dump puts the tables of all 11 databases into one `public` schema (81 tables). That
is a realistic "big warehouse" for schema retrieval: the agent must find the 2-5 relevant
tables among 81. The script also turns BIRD's per-column description CSVs into Postgres
COMMENTs, so `list_schema` (and therefore the agent's tools) see them like any other schema
documentation, and tags each table with the BIRD database it came from.
"""

import argparse
import csv
import json
import subprocess
from pathlib import Path

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[2]
BIRD = ROOT / "data" / "bird" / "minidev"


def load_dump(dump: Path, admin_db: str) -> None:
    """Recreate the database and stream the 1 GB dump through psql in the Postgres container."""
    with psycopg.connect(admin_db, autocommit=True) as conn:
        conn.execute("DROP DATABASE IF EXISTS bird")
        conn.execute("CREATE DATABASE bird")
    psql = ["docker", "compose", "exec", "-T", "postgres", "psql", "-q", "-U", "postgres"]
    with dump.open("rb") as f:
        # The dump's `ALTER ... OWNER TO xiaolongli` lines name a role we don't have.
        filtered = subprocess.Popen(["grep", "-v", " OWNER TO "], stdin=f, stdout=subprocess.PIPE)
        subprocess.run(
            [*psql, "-v", "ON_ERROR_STOP=1", "-d", "bird"],
            stdin=filtered.stdout,
            stdout=subprocess.DEVNULL,
            check=True,
            cwd=ROOT,
        )
        filtered.wait()


def _short(text: str, limit: int = 300) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def comments(conn: psycopg.Connection) -> int:
    """COMMENT ON TABLE/COLUMN from BIRD's database_description/*.csv files."""
    tables = {
        r[0]
        for r in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
        ).fetchall()
    }
    n = 0
    for db_dir in sorted((BIRD / "MINIDEV" / "dev_databases").iterdir()):
        for path in sorted((db_dir / "database_description").glob("*.csv")):
            table = path.stem.lower()
            if table not in tables:
                continue
            # COMMENT takes no bind parameters: compose identifiers and literals safely.
            conn.execute(
                sql.SQL("COMMENT ON TABLE {} IS {}").format(
                    sql.Identifier(table), sql.Literal(f"[{db_dir.name}] {table.replace('_', ' ')}")
                )
            )
            columns = {
                r[0]
                for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = %s",
                    (table,),
                ).fetchall()
            }
            # The CSVs come in several encodings; utf-8-sig handles the BOM, the rest is lenient.
            with path.open(encoding="utf-8-sig", errors="replace", newline="") as f:
                for row in csv.DictReader(f):
                    col = (row.get("original_column_name") or "").strip().lower()
                    if col not in columns:
                        continue
                    text = _short(row.get("column_description") or row.get("column_name") or "")
                    values = _short(row.get("value_description") or "", 200)
                    if values:
                        text = f"{text}. Values: {values}"
                    if text:
                        conn.execute(
                            sql.SQL("COMMENT ON COLUMN {} IS {}").format(
                                sql.Identifier(table, col), sql.Literal(text)
                            )
                        )
                        n += 1
    return n


def grant(conn: psycopg.Connection) -> None:
    # agent_ro already has read-only transactions and a statement timeout at the role level.
    conn.execute("GRANT CONNECT ON DATABASE bird TO agent_ro")
    conn.execute("GRANT USAGE ON SCHEMA public TO agent_ro")
    conn.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO agent_ro")
    conn.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--admin-url", default="postgresql://postgres:postgres@localhost:55432")
    parser.add_argument("--dump", type=Path, default=BIRD / "MINIDEV_postgresql" / "BIRD_dev.sql")
    parser.add_argument("--skip-load", action="store_true", help="only comments and grants")
    args = parser.parse_args()

    if not args.skip_load:
        print(f"Loading {args.dump} (takes a few minutes)...", flush=True)
        load_dump(args.dump, f"{args.admin_url}/postgres")
    with psycopg.connect(f"{args.admin_url}/bird", autocommit=True) as conn:
        print(f"{comments(conn)} column comments added", flush=True)
        grant(conn)
        conn.execute("ANALYZE")
        count = conn.execute("SELECT count(*) FROM pg_tables WHERE schemaname='public'").fetchone()
    print(f"Database bird ready: {count[0]} tables.")
    questions = json.loads((BIRD / "MINIDEV" / "mini_dev_postgresql.json").read_text())
    print(f"{len(questions)} BIRD questions in mini_dev_postgresql.json")


if __name__ == "__main__":
    main()
