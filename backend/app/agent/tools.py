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
import uuid
from functools import lru_cache
from typing import Annotated

from langchain.tools import ToolRuntime
from langchain_core.tools import tool
from langgraph.types import interrupt
from psycopg import errors as pg_errors
from psycopg_pool import PoolTimeout
from pydantic import Field

from app.agent.context import AgentContext
from app.agent.memory import facts_ns
from app.agent.semantic import joins_for, load_semantic_layer, search_glossary, table_info
from app.agent.sql_guard import UnsafeSQLError, validate_sql
from app.config import get_settings
from app.db import list_schema, run_readonly

PREVIEW_ROWS = 15  # rows of a result the LLM gets to see


@lru_cache
def _schema() -> dict[str, list[dict]]:
    return {t["table"]: t["columns"] for t in list_schema()}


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


@tool
def list_tables() -> str:
    """List every table in the database with a one-line description.

    Call this first to find out which tables might answer the question.
    """
    try:
        schema = _schema()
    except DB_ERRORS as e:
        return _db_error(e)
    lines = [
        f"- {name}: {table_info(name).get('description', '(no description)')}"
        for name in sorted(schema)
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
    try:
        schema = _schema()
    except DB_ERRORS as e:
        return _db_error(e)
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
        try:
            samples = run_readonly(f'SELECT {", ".join(sample_cols)} FROM "{t}" LIMIT 3')
        except DB_ERRORS as e:
            samples = _db_error(e)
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


def estimate_cost(sql: str) -> tuple[float, float]:
    """Planner estimate (total cost, rows) via EXPLAIN - the query itself does not run."""
    plan = run_readonly(f"EXPLAIN (FORMAT JSON) {sql}")[0]["QUERY PLAN"][0]["Plan"]
    return plan["Total Cost"], plan["Plan Rows"]


@tool(response_format="content_and_artifact")
def run_sql(
    sql: Annotated[str, Field(description="One PostgreSQL SELECT statement.")],
    runtime: ToolRuntime[AgentContext],
) -> tuple[str, dict | None]:
    """Execute one read-only PostgreSQL SELECT query and return the result.

    A LIMIT is added automatically if missing. Expensive queries are shown to the user
    for approval first. If you get an error, read it carefully, fix the query and try again.
    """
    settings = get_settings()
    try:
        safe_sql = validate_sql(sql, max_rows=settings.max_result_rows)
        cost, _ = estimate_cost(safe_sql)
    except UnsafeSQLError as e:
        return f"ERROR (query rejected before execution): {e}", None
    except DB_ERRORS as e:
        return _db_error(e), None

    # Human-in-the-loop, gated by risk: only expensive queries (or every query, if the user
    # asked to review SQL) pause the graph. Approval on everything leads to rubber-stamping.
    # NOTE: on resume this tool runs again from the top - everything above is read-only
    # and repeatable, which is what makes that safe.
    review = getattr(runtime.context, "review_sql", False)
    user_edited = False
    if review or cost > settings.sql_approval_cost:
        decision = interrupt(
            {
                "type": "sql_approval",
                "sql": safe_sql,
                "estimated_cost": round(cost),
                "reason": "You asked to review SQL before it runs."
                if review and cost <= settings.sql_approval_cost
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
            try:
                safe_sql = validate_sql(decision.get("sql", ""), max_rows=settings.max_result_rows)
            except UnsafeSQLError as e:
                return f"ERROR (the user's edited query was rejected): {e}", None
            user_edited = True

    try:
        rows = run_readonly(safe_sql, max_rows=settings.max_result_rows)
    except DB_ERRORS as e:
        return _db_error(e), None

    preview = rows[:PREVIEW_ROWS]
    more = f" (showing first {PREVIEW_ROWS})" if len(rows) > PREVIEW_ROWS else ""
    edited = " (the user edited the query; this is the edited result)" if user_edited else ""
    content = f"{len(rows)} row(s){more}{edited}:\n{_to_json(preview)}"
    return content, {"sql": safe_sql, "rows": rows}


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
    stored spelling. Translate non-English place names to English first (Deutschland ->
    Germany).
    """
    # Value linking: lexical (trigram) matching handles typos and casing. It does NOT know
    # that "Deutschland" means "Germany" - semantic matching would need embeddings.
    linkable = load_semantic_layer()["linkable_columns"]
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


TOOLS = [list_tables, describe_table, lookup_glossary, find_values, ask_user, run_sql, remember]
