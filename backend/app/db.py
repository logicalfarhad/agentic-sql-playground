"""Database access.

The agent only ever talks to the dataset through `data_pool`, which logs in as the
`agent_ro` role. That role has SELECT-only grants, `default_transaction_read_only = on`
and a statement timeout (see db/init/20-roles.sh), so even a malicious or hallucinated
query cannot modify data. Defence in depth: we also open every transaction read-only here.
"""

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import get_settings

_data_pool: ConnectionPool | None = None


def get_data_pool() -> ConnectionPool:
    global _data_pool
    if _data_pool is None:
        _data_pool = ConnectionPool(
            get_settings().data_db_url,
            min_size=1,
            max_size=10,
            timeout=5,
            open=True,
            kwargs={"row_factory": dict_row},
        )
    return _data_pool


def close_pools() -> None:
    global _data_pool
    if _data_pool is not None:
        _data_pool.close()
        _data_pool = None


def run_readonly(
    sql: str, params: tuple | dict | None = None, *, max_rows: int | None = None
) -> list[dict]:
    """Run a query inside a read-only transaction and return rows as dicts.

    `max_rows` is a last line of defence on top of the LIMIT the SQL guard adds.
    """
    with get_data_pool().connection() as conn:
        conn.read_only = True
        with conn.cursor() as cur:
            cur.execute(sql, params)
            if not cur.description:
                return []
            return cur.fetchmany(max_rows) if max_rows else cur.fetchall()


def list_schema() -> list[dict]:
    """Tables in the public schema with their columns, types and comments.

    Partitions (e.g. Pagila's monthly payment_pYYYY_MM tables) are hidden; only the
    parent table is listed, which is what a query should target anyway.
    """
    rows = run_readonly(
        """
        SELECT cls.relname AS table_name,
               att.attname AS column_name,
               format_type(att.atttypid, att.atttypmod) AS data_type,
               col_description(cls.oid, att.attnum) AS description
        FROM pg_class cls
        JOIN pg_namespace ns ON ns.oid = cls.relnamespace
        JOIN pg_attribute att ON att.attrelid = cls.oid
        WHERE ns.nspname = 'public'
          AND cls.relkind IN ('r', 'p')      -- ordinary + partitioned parent tables
          AND NOT cls.relispartition
          AND att.attnum > 0 AND NOT att.attisdropped
          AND has_column_privilege(cls.oid, att.attnum, 'SELECT')  -- hide e.g. staff.password
        ORDER BY cls.relname, att.attnum
        """
    )
    tables: dict[str, list[dict]] = {}
    for r in rows:
        tables.setdefault(r["table_name"], []).append(
            {"name": r["column_name"], "type": r["data_type"], "description": r["description"]}
        )
    return [{"table": name, "columns": cols} for name, cols in tables.items()]
