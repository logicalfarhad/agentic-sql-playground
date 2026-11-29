"""Phase 5: where the agent's tools come from - this process, or an MCP server.

    local:  the agent imports the database tools (app/agent/tools.py) and calls them in-process.
    mcp:    the agent *discovers* them at startup from the MCP server (app/mcp_server.py)
            via `tools/list`, and every call is an MCP `tools/call` over HTTP.

The graphs don't care which: they are built from a `Toolset`. What stays in the host either
way: `ask_user` and `remember` (they need the graph's interrupts and store) and the
human-approval gate of `run_sql`, which wraps the server's `explain_sql` / `run_sql`.
"""

from dataclasses import dataclass, field

from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool

from app.agent.tools import TOOLS, QueryError, ask_user, make_run_sql, remember

# The SQL agent's tools, in the order the model sees them.
SQL_AGENT_TOOLS = (
    "list_tables",
    "search_tables",
    "describe_table",
    "lookup_glossary",
    "find_values",
    "ask_user",
    "run_sql",
    "remember",
)
# Server tools the host wraps in its approval gate instead of handing them to the model.
GATED = ("explain_sql", "run_sql")


@dataclass(frozen=True)
class Toolset:
    source: str  # "local" or "mcp <url>", shown on /health
    tools: dict[str, BaseTool]
    # Tools the server offers beyond the ones we wired by name - the model gets them too.
    extra: tuple[str, ...] = field(default=())

    def pick(self, *names: str) -> list[BaseTool]:
        return [self.tools[n] for n in names]

    def sql_agent_tools(self) -> list[BaseTool]:
        return [*self.pick(*SQL_AGENT_TOOLS), *self.pick(*self.extra)]


def local_toolset() -> Toolset:
    return Toolset(source="local", tools={t.name: t for t in TOOLS})


def _call_mcp(tool: BaseTool):
    """explain/execute function for run_sql's gate that calls a server tool over MCP."""

    async def call(sql: str) -> dict:
        # Invoking with a full ToolCall returns a ToolMessage, which carries the server's
        # structured output (artifact) and whether the call failed (status).
        msg: ToolMessage = await tool.ainvoke(
            {"type": "tool_call", "id": "gate", "name": tool.name, "args": {"sql": sql}}
        )
        if msg.status == "error" or not msg.artifact:
            raise QueryError(msg.text or f"ERROR: {tool.name} failed on the MCP server")
        return msg.artifact["structured_content"]

    return call


def mcp_toolset(server_tools: list[BaseTool], source: str) -> Toolset:
    """Build the toolset from tools discovered on an MCP server."""
    by_name = {t.name: t for t in server_tools}
    # Everything except the host-only tools, plus the gated pair behind our run_sql.
    needed = (set(SQL_AGENT_TOOLS) - {"ask_user", "remember", "run_sql"}) | set(GATED)
    missing = needed - set(by_name)
    if missing:
        raise RuntimeError(f"MCP server is missing tools: {sorted(missing)}")
    run_sql = make_run_sql(_call_mcp(by_name["explain_sql"]), _call_mcp(by_name["run_sql"]))
    tools = {n: t for n, t in by_name.items() if n not in GATED}
    tools |= {"ask_user": ask_user, "remember": remember, "run_sql": run_sql}
    extra = tuple(n for n in by_name if n not in GATED and n not in SQL_AGENT_TOOLS)
    return Toolset(source=source, tools=tools, extra=extra)


async def load_mcp_toolset(url: str) -> Toolset:
    from langchain_mcp_adapters.client import MultiServerMCPClient

    # No long-lived session: each tool call opens a short MCP session. Simple and robust
    # (server restarts don't break us); costs one handshake per call.
    client = MultiServerMCPClient({"pagila": {"transport": "streamable_http", "url": url}})
    return mcp_toolset(await client.get_tools(), source=f"mcp {url}")
