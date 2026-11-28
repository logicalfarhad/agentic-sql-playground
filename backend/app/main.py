import logging
import uuid
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Path, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from pydantic import BaseModel, Field

from app.agent.context import AgentContext
from app.agent.graph import HARNESS
from app.agent.llm import UnknownModelError, get_chat_model, resolve_model_id
from app.agent.memory import (
    EXAMPLES_NS,
    USER_ID_PATTERN,
    facts_ns,
    open_memory,
    save_example,
    seed_examples,
    standalone_question,
    user_examples_ns,
)
from app.agent.supervisor import build_supervisor, new_turn
from app.agent.swarm import DEFAULT_AGENT, build_swarm, swarm_result, swarm_turn
from app.config import get_settings
from app.db import close_pools, list_schema, run_readonly

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Memory lives in Postgres (agent DB). If it is unreachable the app still starts, with
    # in-process memory that is lost on restart.
    memory = None
    try:
        memory = await open_memory(get_settings())
        app.state.graph = build_supervisor(memory.checkpointer, memory.store)
        app.state.memory_backend = "postgres" + (
            " + vector search"
            if memory.semantic_search
            else f" (no vector search: {memory.notice})"
        )
    except Exception:
        log.exception("Could not open Postgres memory; using in-memory fallback")
        await _use_in_memory(app)
    yield
    if memory:
        await memory.close()
    close_pools()


async def _use_in_memory(app: FastAPI) -> None:
    store = InMemoryStore()
    await seed_examples(store)
    app.state.graph = build_supervisor(InMemorySaver(), store)
    app.state.memory_backend = "in-memory"


async def get_graph(request: Request):
    if not hasattr(request.app.state, "graph"):  # e.g. TestClient used without lifespan
        await _use_in_memory(request.app)
    return request.app.state.graph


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
    return {
        "status": "ok",
        "data_db": db,
        "memory": getattr(app.state, "memory_backend", "not started"),
    }


@app.get("/schema")
async def schema() -> list[dict]:
    """Tables and columns of the dataset (what the agent's schema tools are built on)."""
    return await run_in_threadpool(list_schema)


# Used in store namespaces, which can't contain "." - so no emails as ids.
UserId = Annotated[str, Field(pattern=USER_ID_PATTERN)]


Mode = Literal["supervisor", "swarm"]


class ChatRequest(BaseModel):
    query: str
    locale: Literal["en", "de"] | str = "en"
    model: str | None = None  # a label from GET /models; default from settings
    # Same thread_id = same conversation (short-term memory). Omit to start a new one.
    thread_id: str | None = None
    # Whose long-term memories to use. No auth in this playground: the UI sends a random id.
    user_id: UserId = "anonymous"
    # Multi-agent design: a central supervisor, or a swarm of agents handing off directly.
    mode: Mode = "supervisor"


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
    examples: list[str] = []  # few-shot examples recalled from long-term memory
    route: list[str] = []  # which specialists worked on this turn, in order
    mode: Mode = "supervisor"
    analysis: str | None = None  # the analyst's explanation, if it ran
    chart: dict | None = None  # chart spec from the viz agent: chart_type, x, y, title, ...
    model: str
    thread_id: str
    # Identifies this turn's saved state, so feedback can refer to exactly this answer.
    checkpoint_id: str | None = None


def _jsonable(value):
    # Postgres numeric -> Decimal, which would be serialised as a *string* and break charts.
    return float(value) if isinstance(value, Decimal) else value


async def _graph_for(mode: Mode, request: Request, model, locale: str):
    """The compiled graph for a design, plus the checkpointer key for a thread.

    Both designs share the checkpointer and store, but keep their threads apart: their
    states have different shapes.
    """
    supervisor_graph = await get_graph(request)
    if mode == "supervisor":
        return supervisor_graph, lambda thread_id: thread_id
    swarm = build_swarm(
        model, locale, checkpointer=supervisor_graph.checkpointer, store=supervisor_graph.store
    )
    return swarm, lambda thread_id: f"swarm-{thread_id}"


@app.get("/models")
async def models() -> dict:
    s = get_settings()
    return {"models": list(s.llm_models), "default": s.default_model}


@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest, request: Request) -> ChatResponse:
    """Run one turn: the supervisor delegates to specialist agents in a conversation thread."""
    s = get_settings()
    label = req.model or s.default_model
    try:
        model = get_chat_model(resolve_model_id(label))
    except UnknownModelError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:  # e.g. provider package or API key missing
        raise HTTPException(503, f"Model '{label}' is not available: {e}") from e

    graph, thread_key = await _graph_for(req.mode, request, model, req.locale)
    thread_id = req.thread_id or str(uuid.uuid4())
    config = {"configurable": {"thread_id": thread_key(thread_id)}}
    if req.mode == "swarm":
        started_with = (await graph.aget_state(config)).values.get("active_agent", DEFAULT_AGENT)
    try:
        result = await graph.ainvoke(
            new_turn(req.query) if req.mode == "supervisor" else swarm_turn(req.query),
            context=AgentContext(model=model, locale=req.locale, user_id=req.user_id),
            config={
                # The checkpointer loads and saves this thread's state around the run.
                **config,
                # Each loop is agent + tools + record_results; leave headroom over the budget.
                "recursion_limit": 3 * s.max_agent_steps + 10,
            },
        )
    except Exception as e:
        log.exception("agent run failed")
        raise HTTPException(502, f"The agent failed ({e.__class__.__name__}): {e}") from e

    snapshot = await graph.aget_state(config)
    if req.mode == "swarm":
        result = {**swarm_result(result, started_with), "messages": result["messages"]}
    rows = result.get("rows")
    return ChatResponse(
        query=result.get("answer") or result["messages"][-1].text,
        queryResult=[{k: _jsonable(v) for k, v in r.items()} for r in rows] if rows else False,
        sql=result.get("sql"),
        trace=result.get("trace", []),
        examples=[e["question"] for e in result.get("examples", [])],
        route=result.get("route", []),
        analysis=result.get("analysis"),
        chart=result.get("chart"),
        model=label,
        mode=req.mode,
        thread_id=thread_id,
        checkpoint_id=snapshot.config["configurable"].get("checkpoint_id"),
    )


class FeedbackRequest(BaseModel):
    thread_id: str
    # The answer being rated (from ChatResponse). Without it, the thread's latest answer.
    checkpoint_id: str | None = None
    user_id: UserId = "anonymous"
    model: str | None = None  # used to rewrite follow-ups into standalone questions
    mode: Mode = "supervisor"


@app.post("/feedback")
async def feedback(req: FeedbackRequest, request: Request) -> dict:
    """Thumbs-up: save the thread's latest question->SQL pair as a few-shot example.

    Only human-verified pairs become examples. Saving every answer automatically would
    let wrong SQL teach the agent wrong patterns (memory poisoning).
    """
    model = None
    if req.mode == "swarm":  # the swarm graph is compiled with a model
        try:
            model = get_chat_model(resolve_model_id(req.model))
        except Exception as e:
            raise HTTPException(503, f"Model not available: {e}") from e
    graph, thread_key = await _graph_for(req.mode, request, model, "en")
    # Load the state as it was right after the rated answer - not the thread's latest turn.
    configurable = {"thread_id": thread_key(req.thread_id)}
    if req.checkpoint_id:
        configurable["checkpoint_id"] = req.checkpoint_id
    snapshot = await graph.aget_state({"configurable": configurable})
    if not snapshot.values:
        raise HTTPException(404, "Unknown thread or checkpoint.")
    values = snapshot.values
    if req.mode == "swarm":  # the swarm keeps no per-turn fields; read them from history
        values = {**values, **swarm_result(values, DEFAULT_AGENT)}
    question, sql = values.get("question"), values.get("sql")
    if not question or not sql:
        raise HTTPException(404, "No answered SQL question in this thread to learn from.")
    user_questions = [m.text for m in values["messages"] if m.type == "human" and m.name != HARNESS]
    if len(user_questions) > 1:
        try:
            model = model or get_chat_model(resolve_model_id(req.model))
            question = await standalone_question(model, user_questions)
        except Exception as e:
            raise HTTPException(503, f"Could not rewrite the follow-up question: {e}") from e
    key = await save_example(graph.store, question, sql, req.user_id)
    return {"saved": True, "key": key, "question": question}


@app.get("/memories/{user_id}")
async def memories(
    user_id: Annotated[str, Path(pattern=USER_ID_PATTERN)], request: Request
) -> dict:
    """What the agent remembers about a user, and the few-shot examples it can use."""
    graph = await get_graph(request)
    facts = await graph.store.asearch(facts_ns(user_id), limit=100)
    examples = await graph.store.asearch(EXAMPLES_NS, limit=100)
    examples += await graph.store.asearch(user_examples_ns(user_id), limit=100)
    return {
        "facts": [f.value["text"] for f in facts],
        "examples": [
            {"question": e.value["question"], "source": e.value["source"]} for e in examples
        ],
    }
