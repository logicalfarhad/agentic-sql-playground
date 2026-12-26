"""Phase 5: the database tools as an MCP server.

Any MCP host - our LangGraph agent, Claude Code, Claude Desktop, Cursor, the MCP Inspector -
can now explore and query Pagila through the same tools, with the same safety:

  * tools      list_tables, describe_table, lookup_glossary, find_values  (exploration)
               explain_sql, run_sql                                        (querying)
  * resources  pagila://schema, pagila://semantic-layer   (context the host may attach)
  * prompts    answer_question                             (a reusable workflow template)

The server owns *safety*: it connects as the read-only role, runs every query through the
SQL guard (single SELECT, LIMIT cap) itself - it never trusts the host to have done it - and
marks its tools read-only so hosts can decide how much to confirm. The *host* owns policy
that needs the user: our agent asks for approval of expensive queries before calling run_sql.

Run it:
    uv run python -m app.mcp_server                       # stdio (Claude Code / Desktop)
    uv run python -m app.mcp_server --http --port 8001    # streamable HTTP at /mcp
"""

import argparse
import asyncio
import functools
import json
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from app.agent.semantic import semantic_layer_path
from app.agent.tools import (
    DB_TOOLS,
    QueryError,
    execute_query,
    explain_query,
    json_rows,
)
from app.db import list_schema
from app.tracing import instrument_asgi, setup_tracing

SEMANTIC_LAYER = semantic_layer_path()
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

mcp = FastMCP(
    "pagila",
    instructions=(
        "Read-only access to the Pagila DVD-rental database (PostgreSQL). Explore with "
        "list_tables (or search_tables for large schemas), lookup_glossary, find_values and "
        "describe_table before writing SQL; "
        "check expensive queries with explain_sql; run one SELECT at a time with run_sql."
    ),
    # Every request is self-contained: no session state, so any replica can serve it.
    stateless_http=True,
    json_response=True,
)


def _in_thread(fn):
    """Run a blocking (psycopg) function off the event loop, keeping its signature."""

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        return await asyncio.to_thread(fn, *args, **kwargs)

    return wrapper


# The exploration tools are the very functions the in-process agent uses: same docstrings
# (= the tool's prompt), same argument schema. One implementation, two ways to reach it.
for t in DB_TOOLS:
    mcp.add_tool(_in_thread(t.func), name=t.name, description=t.description, annotations=READ_ONLY)


class QueryPlan(BaseModel):
    sql: str = Field(description="The SQL that would run (the guard may have added a LIMIT)")
    estimated_cost: float = Field(description="PostgreSQL planner cost (arbitrary units)")
    estimated_rows: float


class QueryResult(BaseModel):
    sql: str = Field(description="The SQL that ran")
    row_count: int
    truncated: bool = Field(description="True if the row cap cut the result: there are more rows")
    rows: list[dict[str, Any]]


@mcp.tool(annotations=READ_ONLY)
async def explain_sql(sql: str) -> QueryPlan:
    """Check one PostgreSQL SELECT without running it: validate it and estimate its cost.

    Use it before run_sql when a query may be expensive (large joins, no filters).
    """
    try:
        return QueryPlan(**await asyncio.to_thread(explain_query, sql))
    except QueryError as e:
        raise ToolError(str(e)) from e  # -> isError result; the message goes to the model


@mcp.tool(annotations=READ_ONLY)
async def run_sql(sql: str) -> QueryResult:
    """Execute one read-only PostgreSQL SELECT query and return the rows.

    A LIMIT is added automatically if missing. If you get an error, read it carefully, fix
    the query and try again.
    """
    try:
        result = await asyncio.to_thread(execute_query, sql)
    except QueryError as e:
        raise ToolError(str(e)) from e
    rows = json_rows(result["rows"])
    return QueryResult(
        sql=result["sql"], row_count=len(rows), truncated=result["truncated"], rows=rows
    )


@mcp.resource("pagila://schema", mime_type="application/json")
async def schema() -> str:
    """Every table and column (name, type, comment) the read-only role may select."""
    return json.dumps(await asyncio.to_thread(list_schema), ensure_ascii=False)


@mcp.resource("pagila://semantic-layer", mime_type="application/yaml")
def semantic_layer() -> str:
    """Business definitions: table/column meanings, join paths, metrics and synonyms."""
    return SEMANTIC_LAYER.read_text()


@mcp.prompt()
def answer_question(question: str) -> str:
    """Answer a business question from the Pagila database, step by step."""
    return (
        f"Answer this question from the Pagila database: {question}\n\n"
        "1. list_tables, then lookup_glossary for business terms (revenue, active, ...).\n"
        "2. find_values for any name, place, genre or title the question mentions.\n"
        "3. describe_table for every table you will use - never guess column names.\n"
        "4. run_sql with one SELECT; on an error, fix the query and retry.\n"
        "5. Answer in 2-4 sentences with the key numbers, and show the SQL."
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Pagila MCP server")
    parser.add_argument("--http", action="store_true", help="streamable HTTP instead of stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        help="extra Host header to accept, e.g. mcp:8001 (DNS-rebinding protection)",
    )
    args = parser.parse_args()
    if args.http:
        mcp.settings.host, mcp.settings.port = args.host, args.port
        # A browser page could otherwise reach a local MCP server via DNS rebinding; only
        # requests addressed to a known host name are served.
        mcp.settings.transport_security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*", *args.allowed_host],
        )
        import uvicorn

        # Same as mcp.run(transport="streamable-http"), plus tracing: the ASGI middleware
        # continues the caller's trace from its `traceparent` header (Phase 7).
        setup_tracing("mcp-server")
        app = instrument_asgi(mcp.streamable_http_app())
        uvicorn.run(app, host=args.host, port=args.port)  # serves http://<host>:<port>/mcp
    else:
        mcp.run()  # stdio: the host starts this process and talks over stdin/stdout


if __name__ == "__main__":
    main()
