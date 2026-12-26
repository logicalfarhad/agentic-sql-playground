"""Static SQL validation - the application-level guardrail.

The database role (`agent_ro`) is the real security boundary: it can only SELECT and runs
read-only transactions with a timeout. This module is a second, *earlier* layer that:

  * gives the model a precise, fixable error message instead of a Postgres permission error,
  * blocks things the role technically allows but we don't want (pg_sleep, file readers,
    multiple statements, unbounded result sets),
  * normalises the query (adds a LIMIT) so the UI never receives 50k rows.

It parses SQL into an AST with sqlglot instead of using regexes, so `SELECT 'drop table'`
is fine while `WITH x AS (DELETE ...) SELECT ...` is rejected.
"""

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError


class UnsafeSQLError(ValueError):
    """The query is not allowed. The message is written for the LLM to act on."""


# Statement types that must never appear anywhere in the tree (also inside CTEs).
_FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.TruncateTable,
    exp.Command,  # anything sqlglot can't model: COPY, VACUUM, DO, CALL, SET ...
    exp.Into,  # SELECT ... INTO new_table
    exp.Lock,  # SELECT ... FOR UPDATE
)

# Functions that are read-only but dangerous or useless for analytics.
_FORBIDDEN_FUNCTIONS = {
    "pg_sleep",
    "pg_sleep_for",
    "pg_sleep_until",
    "pg_read_file",
    "pg_read_binary_file",
    "pg_ls_dir",
    "pg_stat_file",
    "lo_import",
    "lo_export",
    "lo_get",
    "dblink",
    "dblink_exec",
    "set_config",
    "current_setting",
    "pg_terminate_backend",
    "pg_cancel_backend",
    "pg_reload_conf",
    "query_to_xml",
}


def _function_name(node: exp.Func) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.this).lower()
    return node.sql_name().lower()


def _row_limit(tree: exp.Query) -> int | None:
    """The query's literal row limit, or None if it has none or it isn't a plain integer."""
    node = tree.args.get("limit")
    if isinstance(node, exp.Limit):
        value = node.expression
    elif isinstance(node, exp.Fetch):
        value = node.args.get("count")
    else:
        return None
    if isinstance(value, exp.Literal) and not value.is_string and value.this.isdigit():
        return int(value.this)
    return None


def validate_sql(sql: str, *, max_rows: int) -> str:
    """Return a safe, normalised version of `sql` or raise UnsafeSQLError."""
    sql = sql.strip().rstrip(";").strip()
    if not sql:
        raise UnsafeSQLError("Empty query.")

    try:
        statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except ParseError as e:
        raise UnsafeSQLError(f"SQL syntax error: {e}") from e

    if len(statements) != 1:
        raise UnsafeSQLError(
            f"Exactly one statement is allowed, got {len(statements)}. Combine them with "
            "CTEs (WITH ...) or UNION instead."
        )
    tree = statements[0]

    if not isinstance(tree, exp.Query):
        raise UnsafeSQLError(
            f"Only read queries (SELECT / WITH ... SELECT) are allowed, got {tree.key.upper()}."
        )

    for node in tree.walk():
        if isinstance(node, _FORBIDDEN_NODES):
            raise UnsafeSQLError(
                f"{node.key.upper()} is not allowed - this is a read-only analyst."
            )
        if isinstance(node, exp.Func) and _function_name(node) in _FORBIDDEN_FUNCTIONS:
            raise UnsafeSQLError(f"Function {_function_name(node)}() is not allowed.")

    # Cap result size. Keep the query's own LIMIT / FETCH FIRST only if it is a plain number
    # within the cap; LIMIT ALL, expressions and large numbers are replaced.
    if _row_limit(tree) is None or _row_limit(tree) > max_rows:
        tree.set("limit", None)
        tree = tree.limit(max_rows)

    return tree.sql(dialect="postgres")


def probe_sql(safe_sql: str, *, max_rows: int) -> str:
    """The query to run for a validated one: asks for one row more if it is limited to the cap.

    Whether that extra row comes back tells a complete result from one that was cut off.
    """
    tree = sqlglot.parse_one(safe_sql, read="postgres")
    if _row_limit(tree) != max_rows:
        return safe_sql
    tree.set("limit", None)
    return tree.limit(max_rows + 1).sql(dialect="postgres")


def same_but_limit(sql: str, other: str) -> bool:
    """True if two validated queries differ at most in their row limit."""
    trees = [sqlglot.parse_one(q, read="postgres") for q in (sql, other)]
    for tree in trees:
        tree.set("limit", None)
    return trees[0] == trees[1]
