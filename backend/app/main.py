import logging
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from pydantic import BaseModel

from app.agent.graph import AgentContext, graph
from app.agent.llm import UnknownModelError, get_chat_model, resolve_model_id
from app.config import get_settings
from app.db import close_pools, list_schema, run_readonly

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    close_pools()


app = FastAPI(title="Agentic Data Analyst Playground", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health() -> dict:
    try:
        await run_in_threadpool(run_readonly, "SELECT 1 AS ok")
        db = "ok"
    except Exception as exc:  # noqa: BLE001 - health check reports, never raises
        db = f"error: {exc.__class__.__name__}"
    return {"status": "ok", "data_db": db}


@app.get("/schema")
async def schema() -> list[dict]:
    """Tables and columns of the dataset (what the agent's schema tools are built on)."""
    return await run_in_threadpool(list_schema)


class ChatRequest(BaseModel):
    query: str
    locale: Literal["en", "de"] | str = "en"
    model: str | None = None  # a label from GET /models; default from settings


class ToolStep(BaseModel):
    tool: str
    args: dict
    ok: bool


class ChatResponse(BaseModel):
    # `query` / `queryResult` keep the shape the React chat page already renders.
    query: str  # the agent's natural-language answer
    queryResult: list[dict] | Literal[False]
    sql: str | None = None  # last successful query, so the user can verify the answer
    trace: list[ToolStep] = []  # which tools the agent called, in order
    model: str


def _jsonable(value):
    # Postgres numeric -> Decimal, which would be serialised as a *string* and break charts.
    return float(value) if isinstance(value, Decimal) else value


def _trace(messages) -> list[ToolStep]:
    calls = {c["id"]: c for m in messages if isinstance(m, AIMessage) for c in m.tool_calls}
    return [
        ToolStep(
            tool=m.name,
            args=calls.get(m.tool_call_id, {}).get("args", {}),
            ok=not str(m.content).startswith("ERROR"),
        )
        for m in messages
        if isinstance(m, ToolMessage)
    ]


@app.get("/models")
async def models() -> dict:
    s = get_settings()
    return {"models": list(s.llm_models), "default": s.default_model}


@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest) -> ChatResponse:
    """Run the SQL agent on one question (stateless; conversation memory comes in Phase 2)."""
    s = get_settings()
    label = req.model or s.default_model
    try:
        model = get_chat_model(resolve_model_id(label))
    except UnknownModelError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:  # e.g. provider package or API key missing
        raise HTTPException(503, f"Model '{label}' is not available: {e}") from e

    try:
        result = await graph.ainvoke(
            {"messages": [HumanMessage(req.query)]},
            context=AgentContext(model=model, locale=req.locale),
            # Each loop is agent + tools + record_results; leave headroom over the budget.
            config={"recursion_limit": 3 * s.max_agent_steps + 5},
        )
    except Exception as e:
        log.exception("agent run failed")
        raise HTTPException(502, f"The agent failed ({e.__class__.__name__}): {e}") from e

    rows = result.get("rows")
    return ChatResponse(
        query=result["messages"][-1].text,
        queryResult=[{k: _jsonable(v) for k, v in r.items()} for r in rows] if rows else False,
        sql=result.get("sql"),
        trace=_trace(result["messages"]),
        model=label,
    )
