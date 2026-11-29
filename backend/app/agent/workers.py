"""Sub-agents ("workers") the supervisor can delegate to.

Each worker is a different *kind* of building block, on purpose:

  sql_agent  the Phase 1-2 ReAct graph, reused as a subgraph. Called with an isolated
             input (compact history + the question), so its 10+ tool messages stay inside
             it; only the answer, SQL and rows come back (context isolation).
  analyst    a single LLM call on pre-computed statistics. Not an agent at all: Python does
             the arithmetic, the LLM explains. ("Don't let LLMs do maths.")
  viz        structured output (a chart spec) + validation + deterministic fallback.
  profiler   a prebuilt `create_agent` ReAct agent with its own tools - contrast with the
             hand-built SQL graph. Profiling scans whole tables (expensive): in Phase 4 it
             gets a human-approval gate.
"""

import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.tools import tool
from langgraph.runtime import Runtime
from langgraph.types import interrupt
from pydantic import BaseModel, Field

from app.agent.context import AgentContext
from app.agent.graph import HARNESS, LANGUAGES, tool_trace
from app.agent.graph import graph as default_sql_graph
from app.agent.graph import new_turn as sql_turn
from app.agent.reflection import unsupported_numbers
from app.agent.tools import DB_ERRORS, _db_error, _schema, _to_json, list_tables
from app.config import get_settings
from app.db import run_readonly
from app.tracing import in_current_run

log = logging.getLogger(__name__)

HISTORY_TURNS = 4  # earlier question/answer pairs handed to the SQL agent for follow-ups


# --------------------------------------------------------------------------- sql_agent


def _handoff_messages(messages: list, question: str) -> list:
    """Compact conversation for the SQL agent: earlier questions, answers and their SQL.

    The supervisor's thread holds only user questions and worker answers (no tool chatter),
    so this stays small however long the agent's own tool loops were.
    """
    history = []
    for m in messages:
        if m.type == "human" and m.name != HARNESS:
            history.append(HumanMessage(m.text))
        elif m.type == "ai" and m.name == "sql_agent":
            sql = m.additional_kwargs.get("sql")
            history.append(AIMessage(m.text + (f"\n(SQL used: {sql})" if sql else "")))
    # Drop the current question (it's re-added last) and keep the last few turns.
    if history and history[-1].type == "human":
        history = history[:-1]
    return [*history[-2 * HISTORY_TURNS :], HumanMessage(question)]


def make_sql_agent(sql_graph):
    """The supervisor's SQL worker: runs the Phase 1/2 SQL graph as an isolated sub-agent."""

    async def sql_agent(state: dict, runtime: Runtime[AgentContext]) -> dict:
        result = await sql_graph.ainvoke(
            # A fresh turn (all per-turn fields reset), with the compact handoff as history.
            {
                **sql_turn(state["question"]),
                "messages": _handoff_messages(state["messages"], state["question"]),
            },
            context=runtime.context,
        )
        answer = result["messages"][-1].text
        return {
            # Only the outcome goes back to the supervisor's thread, not the tool chatter.
            "messages": [
                AIMessage(answer, name="sql_agent", additional_kwargs={"sql": result.get("sql")})
            ],
            "sql": result.get("sql"),
            "rows": result.get("rows"),
            "examples": result.get("examples", []),
            "trace": state.get("trace", []) + tool_trace(result["messages"]),
            "answer": answer,
        }

    return sql_agent


sql_agent = make_sql_agent(default_sql_graph)


# --------------------------------------------------------------------------- analyst


def _is_number(v) -> bool:
    return isinstance(v, int | float | Decimal) and not isinstance(v, bool)


def summarize_rows(rows: list[dict], max_rows: int = 30) -> dict:
    """Deterministic statistics the analyst LLM may quote - it must not compute its own."""
    if not rows:
        return {"row_count": 0}
    columns = list(rows[0])
    numeric = [c for c in columns if all(_is_number(r[c]) or r[c] is None for r in rows)]
    labels = [c for c in columns if c not in numeric]
    label = labels[0] if labels else None
    stats = {}
    for c in numeric:
        values = [float(r[c]) for r in rows if r[c] is not None]
        if not values:
            continue
        total = sum(values)
        s = {
            "sum": round(total, 2),
            "min": round(min(values), 2),
            "max": round(max(values), 2),
            "mean": round(total / len(values), 2),
        }
        if label:
            top = max(rows, key=lambda r: float(r[c] or 0))
            bottom = min(rows, key=lambda r: float(r[c] or 0))
            s["highest"] = {"label": str(top[label]), "value": float(top[c] or 0)}
            s["lowest"] = {"label": str(bottom[label]), "value": float(bottom[c] or 0)}
            if total:
                s["highest_share_of_total_pct"] = round(100 * float(top[c] or 0) / total, 1)
        if len(values) >= 2 and values[0]:
            s["first_to_last_change_pct"] = round(100 * (values[-1] - values[0]) / values[0], 1)
        stats[c] = s
    return {
        "row_count": len(rows),
        "label_column": label,
        "numeric_columns": stats,
        "rows": rows[:max_rows],
    }


ANALYST_PROMPT = """You are a business analyst. Explain what the query result means for the \
user's question: the main finding, notable outliers or trends, and one sensible next question.
Use ONLY numbers that appear in the statistics or rows below - never compute new ones.
Write 3-6 sentences, no tables, no SQL. Reply in {language}."""


async def analyst(state: dict, runtime: Runtime[AgentContext]) -> dict:
    ctx = runtime.context
    language = LANGUAGES.get(ctx.locale.split("-")[0], "English")
    rows = state.get("rows") or []
    stats = _to_json(summarize_rows(rows))
    messages = [
        SystemMessage(ANALYST_PROMPT.format(language=language)),
        HumanMessage(
            f"Question: {state['question']}\n"
            f"Answer so far: {state.get('answer', '')}\n"
            f"Result statistics (computed in code):\n{stats}"
        ),
    ]
    response = await ctx.model.ainvoke(messages)
    trace = state.get("trace", [])
    # Reflection (Phase 8): numbers the statistics don't support are sent back once. Models
    # love to subtract two figures in their head - and get it wrong.
    bad = unsupported_numbers(response.text, rows[:200], stats, state["question"])
    if bad and get_settings().reflection != "off":
        problem = f"These numbers are not in the statistics: {', '.join(bad)}."
        trace = [*trace, {"tool": "reflect:checks", "args": {"problem": problem}, "ok": True}]
        response = await ctx.model.ainvoke(
            [
                *messages,
                response,
                HumanMessage(f"{problem} Rewrite the explanation using only numbers given above."),
            ]
        )
    return {
        "messages": [AIMessage(response.text, name="analyst")],
        "analysis": response.text,
        "answer": response.text,
        "trace": trace,
    }


# --------------------------------------------------------------------------- viz


class ChartSpec(BaseModel):
    """How to chart a query result."""

    chart_type: Literal["bar", "line", "pie", "none"] = Field(
        description="line for time series, bar for comparing categories, pie only for "
        "shares of a whole with <= 6 slices, none if a chart doesn't help"
    )
    x: str = Field(description="Column for the x axis / labels")
    y: str = Field(description="Numeric column for the values")
    title: str = Field(description="Short chart title")
    description: str = Field(
        description="One short sentence naming what is plotted, e.g. 'Monthly revenue in "
        "2025.' No numbers, no reasoning."
    )


def _looks_temporal(column: str, rows: list[dict]) -> bool:
    v = rows[0].get(column)
    return isinstance(v, date | datetime) or any(
        k in column.lower() for k in ("date", "month", "year", "day", "week", "time")
    )


def fallback_chart(rows: list[dict], question: str) -> ChartSpec | None:
    """Rule-based chart choice, used when the LLM's spec is missing or invalid."""
    if len(rows) < 2:
        return None
    columns = list(rows[0])
    numeric = [c for c in columns if all(_is_number(r[c]) or r[c] is None for r in rows)]
    others = [c for c in columns if c not in numeric]
    if not numeric or not others:
        return None
    x, y = others[0], numeric[0]
    kind = "line" if _looks_temporal(x, rows) else "bar"
    return ChartSpec(
        chart_type=kind, x=x, y=y, title=f"{y} by {x}", description=f"{y} for each {x}."
    )


def validate_chart(spec: ChartSpec | None, rows: list[dict]) -> ChartSpec | None:
    if spec is None or spec.chart_type == "none" or not rows:
        return None
    columns = rows[0].keys()
    numeric_y = spec.y in columns and all(_is_number(r[spec.y]) or r[spec.y] is None for r in rows)
    if spec.x not in columns or not numeric_y:
        return None
    if spec.chart_type == "pie" and len(rows) > 6:
        spec = spec.model_copy(update={"chart_type": "bar"})
    # Captions are one sentence; models that pad them with reasoning get cut to the first.
    first = spec.description.strip().split(". ")[0].rstrip(".")
    if not first or "chart" in first.lower():  # justifies the chart instead of describing data
        first = spec.title.rstrip(".")
    return spec.model_copy(update={"description": f"{first}."})


VIZ_PROMPT = """Choose the best chart for this query result.
Question: {question}
{row_count} rows. Columns: {columns}
First rows (a sample - you do not see all data): {sample}"""


async def choose_chart(model, question: str, rows: list[dict]) -> ChartSpec | None:
    """LLM picks a chart; code checks it. Shared by the in-process viz worker and the remote
    Viz agent (app/viz_agent.py)."""
    spec = None
    try:
        if model is None:  # no LLM available: rules only
            raise LookupError("no model")
        llm = model.with_structured_output(ChartSpec)
        spec = await llm.ainvoke(
            VIZ_PROMPT.format(
                question=question,
                row_count=len(rows),
                columns=list(rows[0]) if rows else [],
                sample=_to_json(rows[:3]),
            )
        )
    except Exception:  # noqa: BLE001 - small models often fail structured output
        spec = None
    # Guardrail: never trust a spec blindly - the columns must exist and y must be numeric.
    return validate_chart(spec, rows) or fallback_chart(rows, question)


async def viz(state: dict, runtime: Runtime[AgentContext]) -> dict:
    rows = state.get("rows") or []
    trace = state.get("trace", [])
    url = get_settings().viz_agent_url
    chart, where = None, "local"
    if url:
        # Phase 6: delegate to the remote Viz agent over A2A. It is a separate service with
        # its own model; we only know its Agent Card. If it fails, decide locally instead.
        from app.agent.a2a_client import ask_viz_agent

        try:
            with in_current_run():  # the remote agent's spans join this trace (Phase 7)
                remote = await ask_viz_agent(url, state["question"], rows)
            # Its answer is untrusted input too: same validation as our own LLM's spec.
            chart = (
                validate_chart(ChartSpec(**remote), rows) or fallback_chart(rows, state["question"])
                if remote
                else None  # the agent decided no chart helps
            )
            where = "remote"
            trace = [*trace, {"tool": "a2a:viz-agent", "args": {"url": url}, "ok": True}]
        except Exception as e:  # noqa: BLE001 - network, timeout, failed task, bad payload
            log.warning("Remote viz agent failed (%s); choosing the chart locally", e)
            trace = [*trace, {"tool": "a2a:viz-agent", "args": {"url": url}, "ok": False}]
    if where == "local":
        chart = await choose_chart(runtime.context.model, state["question"], rows)
    note = f"Chart: {chart.chart_type} of {chart.y} by {chart.x}" if chart else "No useful chart."
    return {
        "messages": [AIMessage(f"{note} ({where})", name="viz")],
        "chart": chart.model_dump() if chart else None,
        "trace": trace,
    }


# --------------------------------------------------------------------------- profiler

_PROFILE_SKIP_TYPES = ("bytea", "tsvector", "vector", "ARRAY")
_UNORDERED_TYPES = ("uuid", "boolean", "json", "jsonb")


@tool(response_format="content_and_artifact")
def profile_table(
    table: Annotated[str, Field(description="Table to profile, e.g. 'customer'")],
) -> tuple[str, list[dict] | None]:
    """Data-quality profile of one table: per column the share of NULLs, number of distinct
    values, and min / max. Scans the whole table, so profile only what the user asked for.
    """
    try:
        schema = _schema()
    except DB_ERRORS as e:
        return _db_error(e), None
    if table not in schema:
        return f"ERROR: unknown table '{table}'. Valid tables: {sorted(schema)}", None

    # Human-in-the-loop: profiling scans the whole table, so it needs an explicit OK.
    # (Runs again on resume - the catalogue lookups above are read-only and repeatable.)
    try:
        (est,) = run_readonly(
            "SELECT reltuples::bigint AS n FROM pg_class WHERE oid = to_regclass(%s)", (table,)
        )
    except DB_ERRORS as e:
        return _db_error(e), None
    decision = interrupt(
        {
            "type": "profile_approval",
            "table": table,
            "estimated_rows": max(est["n"], 0),
            "reason": f"Profiling scans all of '{table}' (about {max(est['n'], 0):,} rows).",
        }
    )
    if (decision or {}).get("action") != "approve":
        return f"The user declined profiling '{table}'. Don't retry; say so briefly.", None

    cols = [
        c
        for c in schema[table]
        if not c["type"].startswith(_PROFILE_SKIP_TYPES) and not c["type"].endswith("[]")
    ]
    # Column names come from the catalogue, never from the model.
    selects = ["count(*) AS total_rows"]
    for i, c in enumerate(cols):
        q = f'"{c["name"]}"'
        # min/max only where an order makes sense (and exists: there is no min(uuid)).
        ordered = not c["type"].startswith(_UNORDERED_TYPES)
        selects += [
            f"count({q}) AS nn_{i}",
            f"count(DISTINCT {q}) AS d_{i}",
            f"min({q})::text AS min_{i}" if ordered else f"NULL AS min_{i}",
            f"max({q})::text AS max_{i}" if ordered else f"NULL AS max_{i}",
        ]
    try:
        (agg,) = run_readonly(f'SELECT {", ".join(selects)} FROM "{table}"')
    except DB_ERRORS as e:
        return _db_error(e), None

    total = agg["total_rows"]
    profile = [
        {
            "column": c["name"],
            "type": c["type"],
            "null_pct": round(100 * (1 - agg[f"nn_{i}"] / total), 1) if total else 0.0,
            "distinct": agg[f"d_{i}"],
            "min": agg[f"min_{i}"],
            "max": agg[f"max_{i}"],
        }
        for i, c in enumerate(cols)
    ]
    return f"{table}: {total} rows\n{_to_json(profile)}", profile


PROFILER_PROMPT = """You are a data-quality profiler. Use list_tables if you need to find the \
right table, then profile_table on the table(s) the user asked about. Report the row count, \
columns with missing values, suspicious values (odd min/max, low distinct counts) and what \
they could mean. Be concise. Reply in {language}."""


def make_profiler(list_tables_tool):
    """The profiler worker; `list_tables` may come from the MCP server, profile_table not
    (it pauses the graph for approval, which only the host can do)."""

    async def profiler(state: dict, runtime: Runtime[AgentContext]) -> dict:
        ctx = runtime.context
        language = LANGUAGES.get(ctx.locale.split("-")[0], "English")
        # The prebuilt agent: one line instead of the hand-built graph in graph.py.
        agent = create_agent(
            ctx.model,
            tools=[list_tables_tool, profile_table],
            system_prompt=PROFILER_PROMPT.format(language=language),
        )
        result = await agent.ainvoke({"messages": [HumanMessage(state["question"])]})
        profiles = [
            m.artifact
            for m in result["messages"]
            # by name: MCP tools (e.g. list_tables) carry artifacts of their own
            if m.type == "tool" and m.name == "profile_table" and m.artifact
        ]
        answer = result["messages"][-1].text
        update = {
            "messages": [AIMessage(answer, name="profiler")],
            "answer": answer,
            "trace": state.get("trace", []) + tool_trace(result["messages"]),
        }
        if profiles:
            update["rows"] = profiles[-1]  # shown as the result table in the UI
        return update

    return profiler


profiler = make_profiler(list_tables)
