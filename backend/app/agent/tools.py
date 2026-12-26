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

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time
from decimal import Decimal
from functools import lru_cache
from typing import Annotated

from langchain.tools import ToolRuntime
from langchain_core.tools import BaseTool, tool
from langgraph.types import interrupt
from psycopg import errors as pg_errors
from psycopg_pool import PoolTimeout
from pydantic import Field

from app.agent.context import AgentContext
from app.agent.memory import facts_ns
from app.agent.semantic import joins_for, load_semantic_layer, search_glossary, table_info
from app.agent.sql_guard import UnsafeSQLError, probe_sql, validate_sql
from app.config import get_settings
from app.db import list_foreign_keys, list_schema, run_readonly

PREVIEW_ROWS = 15  # rows of a result the LLM gets to see


@lru_cache
def _catalogue() -> list[dict]:
    return list_schema()


def _schema() -> dict[str, list[dict]]:
    return {t["table"]: t["columns"] for t in _catalogue()}


def _table_description(table: str) -> str:
    """Curated description from the semantic layer, else the database's COMMENT."""
    curated = table_info(table).get("description")
    if curated:
        return curated
    comment = next((t["description"] for t in _catalogue() if t["table"] == table), None)
    return comment or "(no description)"


@lru_cache
def _foreign_keys() -> tuple[str, ...]:
    return tuple(list_foreign_keys())


# Errors from the database or its connection pool. Tools return them as text instead of
# raising, so the model can retry (or explain) and one slow query doesn't fail the request.
DB_ERRORS = (pg_errors.Error, PoolTimeout)


def _db_error(e: Exception) -> str:
    if isinstance(e, PoolTimeout):  # subclass of psycopg's Error, so check it first
        return f"ERROR (database busy): {e}. Try again."
    if isinstance(e, pg_errors.Error):
        # Postgres error text is usually exactly what the model needs to self-correct,
        # e.g. 'column "name" does not exist  HINT: Perhaps you meant "c.name"'.
        msg = (e.diag.message_primary or str(e)).strip()
        hint = f"\nHINT: {e.diag.message_hint}" if e.diag.message_hint else ""
        return f"ERROR (database): {msg}{hint}"
    return f"ERROR (database): {e}"


def _to_json(obj) -> str:
    return json.dumps(obj, default=str, ensure_ascii=False)


def _json_value(v):
    # JSON has no Decimal or date: send numbers as numbers (not "1.99"), dates as ISO text.
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, date | datetime | time):
        return v.isoformat()
    return v


def json_rows(rows: list[dict]) -> list[dict]:
    """Rows as plain JSON values, for sending to another process (MCP, A2A)."""
    return [{k: _json_value(v) for k, v in r.items()} for r in rows]


@tool
def list_tables() -> str:
    """List every table in the database with a one-line description.

    Call this first to find out which tables might answer the question.
    """
    try:
        schema = _schema()
    except DB_ERRORS as e:
        return _db_error(e)
    lines = [f"- {name}: {_table_description(name)}" for name in sorted(schema)]
    conventions = "\n".join(f"- {c}" for c in load_semantic_layer()["dataset"]["conventions"])
    return "Tables:\n" + "\n".join(lines) + "\n\nConventions:\n" + conventions


@lru_cache
def _schema_index():
    from app.agent.schema_index import SchemaIndex, default_embeddings, table_docs

    curated = {
        t: info.get("description", "") for t, info in load_semantic_layer()["tables"].items()
    }
    return SchemaIndex(table_docs(_catalogue(), curated), default_embeddings())


def retrieve_tables(query: str, k: int | None = None, *, force: bool = False) -> str:
    """The most relevant tables for `query`, or "" when the schema is small enough to list."""
    s = get_settings()
    if s.schema_retrieval == "off":
        return ""
    schema = _schema()
    if not force and len(schema) < s.schema_retrieval_min_tables:
        return ""
    hits = _schema_index().search(query, k or s.schema_retrieval_k, s.schema_retrieval)
    lines = [
        f"- {d.table}: {d.description} | columns: {', '.join(c['name'] for c in schema[d.table])}"
        for d in hits
    ]
    return f"Most relevant of {len(schema)} tables for this question:\n" + "\n".join(lines)


@tool
def search_tables(
    query: Annotated[
        str, Field(description="What you are looking for, e.g. 'lap times of drivers in a race'")
    ],
) -> str:
    """Search the schema for the tables most relevant to a question or concept.

    Use it when the database has many tables, or when you can't find a table for something
    the question mentions. Returns table names, descriptions and column names.
    """
    try:
        return retrieve_tables(query, force=True) or "Schema retrieval is turned off."
    except DB_ERRORS as e:
        return _db_error(e)


@tool
def describe_table(
    tables: Annotated[
        list[str], Field(description="Table names to describe, e.g. ['film', 'category']")
    ],
) -> str:
    """Show columns (name, type, meaning), how to join, and 3 sample rows for the given tables.

    Always describe every table you plan to use before writing SQL.
    """
    try:
        schema = _schema()
    except DB_ERRORS as e:
        return _db_error(e)
    unknown = [t for t in tables if t not in schema]
    if unknown:
        return f"ERROR: unknown table(s) {unknown}. Valid tables: {sorted(schema)}"

    parts = []
    for t in tables:
        col_notes = table_info(t).get("columns", {})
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
        try:
            samples = run_readonly(f'SELECT {", ".join(sample_cols)} FROM "{t}" LIMIT 3')
        except DB_ERRORS as e:
            samples = _db_error(e)
        parts.append(
            f"## {t}\n{_table_description(t)}\nColumns:\n{col_lines}\n"
            f"Sample rows: {_to_json(samples)}"
        )

    try:
        foreign_keys = _foreign_keys()
    except DB_ERRORS:
        foreign_keys = ()
    joins = joins_for(set(tables), list(foreign_keys))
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


def estimate_cost(sql: str) -> tuple[float, float]:
    """Planner estimate (total cost, rows) via EXPLAIN - the query itself does not run."""
    plan = run_readonly(f"EXPLAIN (FORMAT JSON) {sql}")[0]["QUERY PLAN"][0]["Plan"]
    return plan["Total Cost"], plan["Plan Rows"]


class QueryError(Exception):
    """A query was refused or failed; the message is written for the model to act on."""


def explain_query(sql: str) -> dict:
    """Validate a SELECT and estimate its cost. Returns the SQL that would actually run."""
    try:
        safe_sql = validate_sql(sql, max_rows=get_settings().max_result_rows)
        cost, rows = estimate_cost(safe_sql)
    except UnsafeSQLError as e:
        raise QueryError(f"ERROR (query rejected before execution): {e}") from e
    except DB_ERRORS as e:
        raise QueryError(_db_error(e)) from e
    return {"sql": safe_sql, "estimated_cost": cost, "estimated_rows": rows}


def execute_query(sql: str) -> dict:
    """Validate and run a SELECT. Validates again: never trust that the caller did."""
    max_rows = get_settings().max_result_rows
    try:
        safe_sql = validate_sql(sql, max_rows=max_rows)
        rows = run_readonly(probe_sql(safe_sql, max_rows=max_rows), max_rows=max_rows + 1)
    except UnsafeSQLError as e:
        raise QueryError(f"ERROR (query rejected before execution): {e}") from e
    except DB_ERRORS as e:
        raise QueryError(_db_error(e)) from e
    return {"sql": safe_sql, "rows": rows[:max_rows], "truncated": len(rows) > max_rows}


# How run_sql reaches the database: in-process (below) or through the MCP server
# (toolset.py). Both take SQL and return the dicts above, or raise QueryError.
Explain = Callable[[str], Awaitable[dict]]
Execute = Callable[[str], Awaitable[dict]]


async def _local_explain(sql: str) -> dict:
    return await asyncio.to_thread(explain_query, sql)


async def _local_execute(sql: str) -> dict:
    return await asyncio.to_thread(execute_query, sql)


def make_run_sql(explain: Explain, execute: Execute) -> BaseTool:
    """The agent's run_sql: a human-approval gate in front of explain + execute.

    The gate lives in the *host* (this agent), not in the database tools: only the host
    talks to the user and can pause the graph. Whoever provides explain/execute - our own
    code or an MCP server - enforces safety (read-only, SQL guard, row cap) on its side.
    """

    @tool(response_format="content_and_artifact")
    async def run_sql(
        sql: Annotated[str, Field(description="One PostgreSQL SELECT statement.")],
        runtime: ToolRuntime[AgentContext],
    ) -> tuple[str, dict | None]:
        """Execute one read-only PostgreSQL SELECT query and return the result.

        A LIMIT is added automatically if missing. Expensive queries are shown to the user
        for approval first. If you get an error, read it carefully, fix the query and try
        again.
        """
        threshold = get_settings().sql_approval_cost
        try:
            plan = await explain(sql)
        except QueryError as e:
            return str(e), None
        to_run, cost = plan["sql"], plan["estimated_cost"]

        # Human-in-the-loop, gated by risk: only expensive queries (or every query, if the
        # user asked to review SQL) pause the graph. Approval on everything leads to
        # rubber-stamping. NOTE: on resume this tool runs again from the top - everything
        # above is read-only and repeatable, which is what makes that safe.
        review = getattr(runtime.context, "review_sql", False)
        user_edited = False
        if review or cost > threshold:
            decision = interrupt(
                {
                    "type": "sql_approval",
                    "sql": to_run,
                    "estimated_cost": round(cost),
                    "reason": "You asked to review SQL before it runs."
                    if review and cost <= threshold
                    else f"This query looks expensive (planner cost {cost:,.0f}).",
                }
            )
            action = (decision or {}).get("action", "reject")
            if action == "reject":
                note = (decision or {}).get("comment") or "no reason given"
                message = (
                    f"The user rejected this query ({note}). Do not run it again unchanged; "
                    "ask what they want instead, or answer without it."
                )
                return message, None
            if action == "edit":
                to_run, user_edited = decision.get("sql", ""), True

        try:
            result = await execute(to_run)
        except QueryError as e:
            return (f"The user's edited query failed. {e}" if user_edited else str(e)), None

        rows, truncated = result["rows"], result.get("truncated", False)
        preview = rows[:PREVIEW_ROWS]
        more = f" (showing first {PREVIEW_ROWS})" if len(rows) > PREVIEW_ROWS else ""
        edited = " (the user edited the query; this is the edited result)" if user_edited else ""
        # Without this the model takes the cap for the total ("the database has 200 films").
        count = (
            f"Only the first {len(rows)} rows came back; the full result has more. {len(rows)} is "
            "a display limit, NOT the total: never report it as a count. The user already sees "
            "these rows as a table, so do not list them again with another query: answer now and "
            "say that only the first rows are shown. Query again only if the question needs a "
            "total (COUNT, SUM). First rows"
            if truncated
            else f"{len(rows)} row(s)"
        )
        content = f"{count}{more}{edited}:\n{_to_json(preview)}"
        return content, {"sql": result["sql"], "rows": rows, "truncated": truncated}

    return run_sql


run_sql = make_run_sql(_local_explain, _local_execute)


@tool
def ask_user(
    question: Annotated[str, Field(description="A short clarifying question")],
    options: Annotated[list[str], Field(description="2-4 likely answers the user can pick from")],
) -> str:
    """Ask the user a clarifying question and wait for the answer.

    Only when the question is ambiguous in a way that changes the result (e.g. "best
    customers": by revenue or by number of rentals?) and no sensible default exists.
    """
    answer = interrupt({"type": "clarify", "question": question, "options": options})
    return f"The user answered: {answer}"


@tool
def find_values(
    text: Annotated[
        str, Field(description="A name the user mentioned, e.g. 'Germany', 'sci fi', 'Tom Hanks'")
    ],
) -> str:
    """Find how a name, place, genre or film title the user mentioned is spelled in the database.

    Fuzzy-matches against countries, cities, categories, languages, film titles and actor
    names. Use it before filtering on such a value so your WHERE clause uses the exact
    stored spelling.
    """
    # Value linking: lexical (trigram) matching handles typos and casing. It does NOT know
    # that "Holland" means "Netherlands" - semantic matching would need embeddings.
    linkable = load_semantic_layer()["linkable_columns"]
    if not linkable:
        return (
            "Value lookup is not set up for this database. Check the stored spelling with "
            "run_sql, e.g. SELECT DISTINCT col FROM t WHERE col ILIKE '%word%' LIMIT 20."
        )
    parts = []
    for i, (label, expr) in enumerate(linkable.items()):
        table = label.split(".")[0]
        # Labels and expressions come from our YAML, never from the model.
        parts.append(
            f"SELECT '{label}' AS column_ref, {expr} AS value, "
            f"word_similarity(lower(unaccent(%(q)s)), lower(unaccent({expr}))) AS score "
            f'FROM "{table}"'
        )
    sql = (
        "SELECT column_ref, value, round(score::numeric, 2)::float AS score FROM ("
        + " UNION ALL ".join(parts)
        + ") m WHERE score >= 0.4 ORDER BY score DESC, length(value) LIMIT 8"
    )
    try:
        rows = run_readonly(sql, {"q": text})
    except DB_ERRORS as e:
        return _db_error(e)
    if not rows:
        return f"No close match for '{text}'. It may not exist in the data."
    return _to_json(rows)


@tool
async def remember(
    fact: Annotated[
        str,
        Field(
            description="One self-contained fact, e.g. 'Prefers revenue in EUR (1 USD = 0.92 EUR)'"
        ),
    ],
    runtime: ToolRuntime[AgentContext],
) -> str:
    """Save a lasting fact or preference about the user for future conversations.

    Only use it when the user states a preference or asks you to remember something - not
    for facts from the data.
    """
    # `runtime` is injected by LangGraph and hidden from the model: it gives tools access
    # to the long-term store and the per-request context without global variables.
    if runtime.store is None:
        return "Memory is not available right now."
    await runtime.store.aput(
        facts_ns(runtime.context.user_id), str(uuid.uuid4()), {"text": fact}, index=False
    )
    return f"Saved: {fact}"


# The database tools: they only read the database, so they can live in any process - here,
# or behind the MCP server (app/mcp_server.py). `ask_user`, `remember` and the approval gate
# in run_sql need the agent's runtime (interrupts, store), so they always stay in the host.
DB_TOOLS = [list_tables, search_tables, describe_table, lookup_glossary, find_values]
TOOLS = [*DB_TOOLS, ask_user, run_sql, remember]
