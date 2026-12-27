"""Phase 8: a "deep agent" - planning tool, sub-agents and a scratch filesystem.

A deep agent is the harness design behind Claude Code, Manus and LangChain's `deepagents`
package: a ReAct loop whose *tools* give it what a plain loop lacks on long tasks.

  write_todos  planning as a tool (TodoListMiddleware). The plan lives in state and is
               rewritten as the agent learns; it keeps a long task on track and shows the
               user what is happening.
  task         delegate a sub-task to a sub-agent with a fresh, isolated context. The SQL
               analyst's 10+ tool calls stay in *its* context; the main agent gets a short
               report back. That is how deep agents stay coherent over many steps.
  files        query results are written to a virtual filesystem (graph state, checkpointed
               with the thread) instead of being pasted into the conversation. The agent sees
               "42 rows saved to result_2.json" and reads only what it needs (`read_file`):
               context offloading.

Compared with the other designs here:
  * supervisor (Phase 3): an LLM router picks fixed workers; the workflow shape is ours.
  * planner (planner.py): plan once, fan out, combine - a workflow.
  * deep agent: the model plans, delegates and revises as it goes - most flexible, most
    model calls, and it needs a model that is good at tool use. Small local models follow
    the todo protocol unreliably; the evals show what that costs.

Built from LangChain v1 `create_agent` + middleware rather than the `deepagents` package,
so every part is visible here (and no extra dependency).
"""

import json
import re
from typing import Annotated, Literal

from langchain.agents import AgentState, create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    ModelCallLimitMiddleware,
    ModelRequest,
    TodoListMiddleware,
)
from langchain.tools import ToolRuntime, tool
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.store.base import BaseStore
from langgraph.types import Command

from app.agent.context import AgentContext
from app.agent.graph import build_graph, tool_trace
from app.agent.graph import new_turn as sql_turn
from app.agent.llm import get_chat_model, resolve_model_id
from app.agent.number_check import NumberCheck
from app.agent.reflection import checked_reply
from app.agent.tools import _to_json
from app.agent.toolset import Toolset, local_toolset
from app.agent.workers import ANALYST_PROMPT, summarize_rows
from app.config import get_settings

FILE_ROWS = 200  # rows kept per result file
READ_ROWS = 20  # rows read_file shows by default
MAX_MODEL_CALLS = 25  # the main agent's budget per turn (sub-agents have their own)

DEEP_PROMPT = """You are a lead data analyst for a PostgreSQL database. You don't query the \
database yourself: you plan, delegate and report.

Tools:
- write_todos: for questions with several parts, write a short plan first and keep it \
updated. Skip it for a single, simple question.
- task(subagent="sql_analyst"): give one standalone data question (name the year, the store, \
the metric - the sub-agent sees nothing else). It runs the SQL, and its result rows are saved \
to a file such as result_1.json.
- task(subagent="analyst", file=...): explain a saved result - trends, outliers, what stands \
out.
- ls / read_file: look at saved results when you need the actual rows.

Answer small talk directly, without tools. Finish with a short answer (2-5 sentences) that \
states the key numbers - only numbers from the sub-agents' reports or the files. The user \
sees the last result table next to your answer; don't paste tables or SQL."""


def merge_files(old: dict | None, new: dict | None) -> dict:
    return {**(old or {}), **(new or {})}


def add_or_reset(old: list | None, new: list | None) -> list:
    return [] if new is None else [*(old or []), *new]


def keep_last(old, new):
    """Several `task` calls in one step each report a result; the last one is shown."""
    return new


class DeepState(AgentState):
    files: Annotated[dict[str, str], merge_files]  # kept across turns: follow-ups reuse them
    # Per-turn fields (reset by new_turn), the same names the API reads for every design.
    question: str
    # The model may delegate several questions in one step; those tools run in parallel, and
    # without a reducer LangGraph rejects two writes to the same key.
    sql: Annotated[str | None, keep_last]
    rows: Annotated[list[dict] | None, keep_last]
    truncated: Annotated[bool, keep_last]  # the row cap cut `rows`
    trace: Annotated[list[dict], add_or_reset]


class RequestModel(AgentMiddleware):
    """Use the model the user picked for this request.

    `create_agent` binds a model when the graph is built; the API compiles the graph once
    and passes the request's model in the runtime context. `wrap_model_call` is the
    middleware hook that sees (and may change) every model request.
    """

    async def awrap_model_call(self, request: ModelRequest, handler):
        ctx: AgentContext = request.runtime.context
        system = f"{request.system_message.text}\n\nReply in English."
        return await handler(
            request.override(model=ctx.model, system_message=SystemMessage(system))
        )


class TraceTools(AgentMiddleware):
    """Record every tool call of the main agent in `trace` ("How I got this" in the UI).

    `wrap_tool_call` sees each call and its result; it turns the result into a state update
    that also appends to the trace. A sub-agent's own steps (from `task`) follow its entry.
    """

    async def awrap_tool_call(self, request, handler):
        result = await handler(request)
        call = request.tool_call
        if isinstance(result, Command):
            update = dict(result.update or {})
            message = update["messages"][-1]
        else:
            update, message = {"messages": [result]}, result
        ok = message.status != "error" and not str(message.content).lower().startswith("error")
        name = call["name"]
        if name == "task":
            name = f"task:{call['args'].get('subagent')}"
        entry = {"tool": name, "args": call["args"], "ok": ok}
        update["trace"] = [entry, *(update.get("trace") or [])]
        return Command(update=update)


def _reply(runtime: ToolRuntime, text: str, **update) -> Command:
    """A tool result that also updates the graph state (files, sql, rows, trace)."""
    return Command(
        update={"messages": [ToolMessage(text, tool_call_id=runtime.tool_call_id)], **update}
    )


_DECIMAL = re.compile(r"-?\d+\.\d+")


def _with_numbers(rows: list[dict]) -> list[dict]:
    """Rows read back from a file: Decimals were saved as text ("26505.44")."""
    return [
        {k: float(v) if isinstance(v, str) and _DECIMAL.fullmatch(v) else v for k, v in row.items()}
        for row in rows
    ]


def saved_results(state: dict) -> list[list[dict]]:
    """Every result the agent may quote: the saved files, then this turn's last result.

    Files outlive the turn (follow-ups reuse them), so an answer without a new query is
    checked against them too.
    """
    results = []
    for name, content in sorted((state.get("files") or {}).items()):
        if name.startswith("result_"):
            results.append(_with_numbers(json.loads(content)["rows"]))
    return [*results, state["rows"]] if state.get("rows") else results


_RESULT_FILE = re.compile(r"result_(\d+)\.json")


def result_file(state: dict, tool_call_id: str) -> str:
    """The file for this call's rows: the next free number, plus its place among the step's
    `task` calls. Parallel calls all see the same files, so counting files isn't enough."""
    used = [int(m.group(1)) for f in state.get("files") or {} if (m := _RESULT_FILE.fullmatch(f))]
    calls = getattr(state["messages"][-1], "tool_calls", [])
    ids = [c["id"] for c in calls if c["name"] == "task"]
    place = ids.index(tool_call_id) if tool_call_id in ids else 0
    return f"result_{max(used, default=0) + 1 + place}.json"


def make_task_tool(sql_graph):
    @tool
    async def task(
        description: str,
        subagent: Literal["sql_analyst", "analyst"],
        runtime: ToolRuntime[AgentContext, DeepState],
        file: str | None = None,
    ) -> Command:
        """Delegate a sub-task to a sub-agent with its own fresh context.

        Args:
            description: For sql_analyst, one standalone data question. For analyst, what to
                explain about the result.
            subagent: "sql_analyst" runs SQL and saves the rows to a file; "analyst" explains
                a saved result file.
            file: For analyst: the result file to explain, e.g. "result_1.json".
        """
        files = runtime.state.get("files") or {}
        if subagent == "analyst":
            if not file or file not in files:
                return _reply(
                    runtime, f"ERROR: give an existing result file. Files: {sorted(files)}"
                )
            data = json.loads(files[file])
            rows = data["rows"]
            ctx = runtime.context
            rows = _with_numbers(rows)
            stats = _to_json(summarize_rows(rows, truncated=data.get("truncated", False)))
            messages = [
                SystemMessage(ANALYST_PROMPT),
                HumanMessage(
                    f"Question: {description}\nResult statistics (computed in code):\n{stats}"
                ),
            ]
            text, reviews = await checked_reply(ctx.model, messages, [rows], stats, description)
            return _reply(runtime, text, trace=reviews)

        # Context isolation: the sub-agent sees only the description, not our conversation.
        result = await sql_graph.ainvoke(
            sql_turn(description),  # isolated: only the standalone question
            context=runtime.context,
        )
        answer = result["messages"][-1].text
        sql, rows = result.get("sql"), result.get("rows")
        truncated = result.get("truncated", False)
        update = {"trace": tool_trace(result["messages"])}
        if rows is None:
            return _reply(runtime, f"{answer}\n(No query result.)", **update)
        name = result_file(runtime.state, runtime.tool_call_id)
        content = json.dumps(
            {
                "question": description,
                "sql": sql,
                "rows": rows[:FILE_ROWS],
                "truncated": truncated or len(rows) > FILE_ROWS,
            },
            default=str,
        )
        columns = list(rows[0]) if rows else []
        cut = "The first " if truncated else ""
        report = (
            f"{answer}\n\n{cut}{len(rows)} rows saved to {name} (columns: {', '.join(columns)})."
        )
        return _reply(
            runtime,
            report,
            files={name: content},
            sql=sql,
            rows=rows,
            truncated=truncated,
            **update,
        )

    return task


@tool
def ls(runtime: ToolRuntime[AgentContext, DeepState]) -> str:
    """List the saved files."""
    files = runtime.state.get("files") or {}
    if not files:
        return "No files yet."
    lines = []
    for name, content in sorted(files.items()):
        try:
            data = json.loads(content)
            lines.append(f"{name}: {len(data['rows'])} rows - {data['question']}")
        except (ValueError, KeyError, TypeError):
            lines.append(f"{name}: {len(content)} characters")
    return "\n".join(lines)


@tool
def read_file(
    path: str,
    runtime: ToolRuntime[AgentContext, DeepState],
    offset: int = 0,
    limit: int = READ_ROWS,
) -> str:
    """Read a saved file. For result files, `offset` and `limit` page through the rows."""
    files = runtime.state.get("files") or {}
    if path not in files:
        return f"ERROR: no file '{path}'. Files: {sorted(files)}"
    try:
        data = json.loads(files[path])
        rows = data["rows"]
    except (ValueError, KeyError, TypeError):
        return files[path]
    page = rows[offset : offset + limit]
    return (
        f"{path}: {data['question']}\nSQL: {data['sql']}\n"
        f"Rows {offset + 1}-{offset + len(page)} of {len(rows)}:\n{_to_json(page)}"
    )


@tool
def write_file(path: str, content: str, runtime: ToolRuntime[AgentContext, DeepState]) -> Command:
    """Write a note (e.g. intermediate findings) to a file, to keep it out of the conversation."""
    if path.startswith("result_"):
        return _reply(runtime, "ERROR: result_* files are written by the sql_analyst.")
    return _reply(runtime, f"Saved {path}.", files={path: content})


def build_deep_agent(
    checkpointer: BaseCheckpointSaver | None = None,
    store: BaseStore | None = None,
    toolset: Toolset | None = None,
):
    toolset = toolset or local_toolset()
    sql_graph = build_graph(toolset=toolset)
    # Only a default: RequestModel swaps in the request's model on every call.
    default = get_chat_model(resolve_model_id(get_settings().default_model))
    return create_agent(
        default,
        tools=[make_task_tool(sql_graph), ls, read_file, write_file],
        system_prompt=DEEP_PROMPT,
        middleware=[
            RequestModel(),
            TraceTools(),
            TodoListMiddleware(),
            NumberCheck(saved_results, own_trace=True),
            ModelCallLimitMiddleware(run_limit=MAX_MODEL_CALLS, exit_behavior="end"),
        ],
        state_schema=DeepState,
        context_schema=AgentContext,
        checkpointer=checkpointer,
        store=store,
        name="deep_agent",
    )


def new_turn(question: str) -> dict:
    return {
        "messages": [HumanMessage(question)],
        "question": question,
        "sql": None,
        "rows": None,
        "truncated": False,
        "trace": None,
        "todos": [],
    }
