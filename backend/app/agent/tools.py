"""Tools the SQL agent can call.

Design notes (the interview-relevant bits):

* Progressive disclosure: the prompt does NOT contain the whole schema. The agent calls
  `list_tables` -> `describe_table` for the few tables it needs. This scales to databases
  with hundreds of tables and keeps the context small.
* Docstrings and argument descriptions ARE the tool's prompt - the LLM only sees the name,
  docstring and JSON schema, so they are written for the model.
* Errors are returned, not raised: an error message like "column x does not exist" is fed
  back to the model so it can fix its own query (self-correction loop).
* `run_sql` uses `response_format="content_and_artifact"`: the model sees a short text
  preview (content), while the full rows travel alongside as an artifact for the UI. The
  LLM never has to read (or pay tokens for) 200 rows.
"""

import json
from functools import lru_cache
from typing import Annotated

from langchain_core.tools import tool
from psycopg import errors as pg_errors
from pydantic import Field

from app.agent.semantic import joins_for, load_semantic_layer, search_glossary, table_info
from app.agent.sql_guard import UnsafeSQLError, validate_sql
from app.config import get_settings
from app.db import list_schema, run_readonly

PREVIEW_ROWS = 15  # rows of a result the LLM gets to see


@lru_cache
def _schema() -> dict[str, list[dict]]:
    return {t["table"]: t["columns"] for t in list_schema()}


def _to_json(obj) -> str:
    return json.dumps(obj, default=str, ensure_ascii=False)


@tool
def list_tables() -> str:
    """List every table in the database with a one-line description.

    Call this first to find out which tables might answer the question.
    """
    lines = [
        f"- {name}: {table_info(name).get('description', '(no description)')}"
        for name in sorted(_schema())
    ]
    conventions = "\n".join(f"- {c}" for c in load_semantic_layer()["dataset"]["conventions"])
    return "Tables:\n" + "\n".join(lines) + "\n\nConventions:\n" + conventions


@tool
def describe_table(
    tables: Annotated[
        list[str], Field(description="Table names to describe, e.g. ['film', 'category']")
    ],
) -> str:
    """Show columns (name, type, meaning), how to join, and 3 sample rows for the given tables.

    Always describe every table you plan to use before writing SQL.
    """
    schema = _schema()
    unknown = [t for t in tables if t not in schema]
    if unknown:
        return f"ERROR: unknown table(s) {unknown}. Valid tables: {sorted(schema)}"

    parts = []
    for t in tables:
        info = table_info(t)
        col_notes = info.get("columns", {})
        cols = schema[t]
        col_lines = "\n".join(
            f"  - {c['name']} ({c['type']})"
            + (
                f": {col_notes.get(c['name']) or c['description']}"
                if col_notes.get(c["name"]) or c["description"]
                else ""
            )
            for c in cols
        )
        # Sample rows show the model real value formats (UPPER CASE titles, enum spellings...).
        # Table and column names come from the catalogue above, never from the model.
        sample_cols = [
            f'"{c["name"]}"'
            for c in cols
            if c["type"] not in ("bytea", "tsvector") and not c["type"].startswith("vector")
        ]
        samples = run_readonly(f'SELECT {", ".join(sample_cols)} FROM "{t}" LIMIT 3')
        parts.append(
            f"## {t}\n{info.get('description', '')}\nColumns:\n{col_lines}\n"
            f"Sample rows: {_to_json(samples)}"
        )

    joins = joins_for(set(tables))
    parts.append("## Join paths\n" + "\n".join(f"- {j}" for j in joins))
    return "\n\n".join(parts)


@tool
def lookup_glossary(
    term: Annotated[str, Field(description="A business word from the question, e.g. 'revenue'")],
) -> str:
    """Look up the official definition of a business metric or term (revenue, active customers,
    rentals, ...) and which table/column a word refers to.

    Use this whenever the question contains a business concept, so your numbers match the
    company's definitions.
    """
    hits = search_glossary(term)
    if not hits["metrics"] and not hits["synonyms"]:
        known = sorted(load_semantic_layer()["metrics"])
        return f"No glossary entry for '{term}'. Known metrics: {known}"
    return _to_json(hits)


@tool(response_format="content_and_artifact")
def run_sql(
    sql: Annotated[str, Field(description="One PostgreSQL SELECT statement.")],
) -> tuple[str, dict | None]:
    """Execute one read-only PostgreSQL SELECT query and return the result.

    A LIMIT is added automatically if missing. If you get an error, read it carefully,
    fix the query and try again.
    """
    try:
        safe_sql = validate_sql(sql, max_rows=get_settings().max_result_rows)
    except UnsafeSQLError as e:
        return f"ERROR (query rejected before execution): {e}", None

    try:
        rows = run_readonly(safe_sql)
    except pg_errors.Error as e:
        # Postgres error text is usually exactly what the model needs to self-correct,
        # e.g. 'column "name" does not exist  HINT: Perhaps you meant "c.name"'.
        msg = (e.diag.message_primary or str(e)).strip()
        hint = f"\nHINT: {e.diag.message_hint}" if e.diag.message_hint else ""
        return f"ERROR (database): {msg}{hint}", None

    preview = rows[:PREVIEW_ROWS]
    more = f" (showing first {PREVIEW_ROWS})" if len(rows) > PREVIEW_ROWS else ""
    content = f"{len(rows)} row(s){more}:\n{_to_json(preview)}"
    return content, {"sql": safe_sql, "rows": rows}


TOOLS = [list_tables, describe_table, lookup_glossary, run_sql]
