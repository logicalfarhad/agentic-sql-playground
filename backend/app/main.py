import logging
import uuid
from contextlib import asynccontextmanager
from dataclasses import replace
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Path, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command
from pydantic import BaseModel, Field

from app.agent import deep, planner
from app.agent.cache import configure_llm_cache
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
from app.agent.toolset import Toolset, load_mcp_toolset, local_toolset
from app.config import get_settings
from app.db import close_pools, list_schema, run_readonly
from app.tracing import setup_tracing, shutdown_tracing

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Memory lives in Postgres (agent DB). If it is unreachable the app still starts, with
    # in-process memory that is lost on restart.
    memory = None
    setup_tracing("backend")  # before any HTTP client exists, so MCP/A2A calls are traced
    configure_llm_cache()
    app.state.toolset = await _load_toolset()
    try:
        memory = await open_memory(get_settings())
        _build_graphs(app, memory.checkpointer, memory.store)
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
    shutdown_tracing()


async def _load_toolset() -> Toolset:
    s = get_settings()
    if s.tool_source == "mcp":
        try:
            return await load_mcp_toolset(s.mcp_url)
        except Exception:
            log.exception("Could not load tools from the MCP server; using local tools")
            return replace(local_toolset(), source=f"local (MCP server {s.mcp_url} unreachable)")
    return local_toolset()


def _toolset(app: FastAPI) -> Toolset:
    return getattr(app.state, "toolset", None) or local_toolset()


def _build_graphs(app: FastAPI, checkpointer, store) -> None:
    """Compile every design once; they share the checkpointer, store and tools.

    (The swarm is compiled per request: its agents are built around the request's model.)
    """
    toolset = _toolset(app)
    app.state.graph = build_supervisor(checkpointer, store, toolset)
    app.state.graphs = {
        "supervisor": app.state.graph,
        "planner": planner.build_planner(checkpointer, store, toolset),
        "deep": deep.build_deep_agent(checkpointer, store, toolset),
    }


async def _use_in_memory(app: FastAPI) -> None:
    store = InMemoryStore()
    await seed_examples(store)
    _build_graphs(app, InMemorySaver(), store)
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
        "tools": _toolset(app).source,
    }


@app.get("/schema")
async def schema() -> list[dict]:
    """Tables and columns of the dataset (what the agent's schema tools are built on)."""
    return await run_in_threadpool(list_schema)


# Used in store namespaces, which can't contain "." - so no emails as ids.
UserId = Annotated[str, Field(pattern=USER_ID_PATTERN)]


# Agent designs: a central supervisor and a swarm (Phase 3), plan-and-execute and a deep
# agent (Phase 8). Each keeps its own threads (their states have different shapes).
Mode = Literal["supervisor", "swarm", "planner", "deep"]
TURN_INPUT = {"supervisor": new_turn, "planner": planner.new_turn, "deep": deep.new_turn}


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
    # Human-in-the-loop: pause before every query (costly ones always pause).
    review_sql: bool = False
    # Time travel: continue from this earlier checkpoint instead of the thread's latest
    # state. The turns after it are not lost; the thread forks (see /threads/{id}/history).
    fork_from: str | None = None


class ResumeRequest(BaseModel):
    """The user's answer to an interrupt (approval, edited SQL, or a clarification)."""

    thread_id: str
    interrupt_id: str
    value: dict | str  # e.g. {"action": "approve"}, {"action": "edit", "sql": ...}, "by revenue"
    locale: Literal["en", "de"] | str = "en"
    model: str | None = None
    user_id: UserId = "anonymous"
    mode: Mode = "supervisor"
    review_sql: bool = False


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
    # The plan: planner steps {step, status, sql, answer} or the deep agent's todos
    # {content, status}.
    plan: list[dict] | None = None
    model: str
    thread_id: str
    # Identifies this turn's saved state, so feedback can refer to exactly this answer.
    checkpoint_id: str | None = None
    # "interrupted": the graph paused for the user. Answer with POST /resume.
    status: Literal["done", "interrupted"] = "done"
    interrupt: dict | None = None  # {"id": ..., "type": "sql_approval" | "clarify" | ...}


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
    if mode in ("planner", "deep"):
        return request.app.state.graphs[mode], lambda thread_id: f"{mode}-{thread_id}"
    swarm = build_swarm(
        model,
        locale,
        checkpointer=supervisor_graph.checkpointer,
        store=supervisor_graph.store,
        toolset=_toolset(request.app),
    )
    return swarm, lambda thread_id: f"swarm-{thread_id}"


@app.get("/models")
async def models() -> dict:
    s = get_settings()
    return {"models": list(s.llm_models), "default": s.default_model}


def _model_for(label: str | None):
    label = label or get_settings().default_model
    try:
        return label, get_chat_model(resolve_model_id(label))
    except UnknownModelError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:  # e.g. provider package or API key missing
        raise HTTPException(503, f"Model '{label}' is not available: {e}") from e


async def _run(graph_input, *, req, label, model, graph, config, thread_id) -> ChatResponse:
    """Run (or resume) a turn and shape the outcome - an answer, or a pending interrupt."""
    s = get_settings()
    context = AgentContext(
        model=model, locale=req.locale, user_id=req.user_id, review_sql=req.review_sql
    )
    try:
        result = await graph.ainvoke(
            graph_input,
            context=context,
            # Each loop is agent + tools + record_results; leave headroom over the budget.
            # The deep agent has its own, larger model-call budget (and middleware nodes).
            config={
                **config,
                "recursion_limit": 4 * deep.MAX_MODEL_CALLS
                if req.mode == "deep"
                else 3 * s.max_agent_steps + 10,
            },
        )
    except Exception as e:
        log.exception("agent run failed")
        raise HTTPException(502, f"The agent failed ({e.__class__.__name__}): {e}") from e

    # Read back from the thread itself (not a fork point we may have been given).
    snapshot = await graph.aget_state(
        {"configurable": {"thread_id": config["configurable"]["thread_id"]}}
    )
    common = {"model": label, "mode": req.mode, "thread_id": thread_id}
    if pending := result.get("__interrupt__"):
        # interrupt() paused the graph; its state is checkpointed until POST /resume.
        first = pending[0]
        return ChatResponse(
            query="",
            queryResult=False,
            status="interrupted",
            interrupt={"id": first.id, **first.value},
            checkpoint_id=snapshot.config["configurable"].get("checkpoint_id"),
            **common,
        )
    if req.mode == "swarm":
        result = {**swarm_result(result), "messages": result["messages"]}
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
        plan=_plan(req.mode, result),
        checkpoint_id=snapshot.config["configurable"].get("checkpoint_id"),
        **common,
    )


def _plan(mode: Mode, result: dict) -> list[dict] | None:
    if mode == "planner":
        return planner.plan_view(result)
    if mode == "deep":
        return result.get("todos") or None
    return None


@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest, request: Request) -> ChatResponse:
    """Run one turn: the supervisor delegates to specialist agents in a conversation thread."""
    label, model = _model_for(req.model)
    graph, thread_key = await _graph_for(req.mode, request, model, req.locale)
    thread_id = req.thread_id or str(uuid.uuid4())
    config = {
        "configurable": {"thread_id": thread_key(thread_id)},
        # Phoenix groups traces by session (thread) and user from this metadata.
        "metadata": {"session_id": thread_id, "user_id": req.user_id, "mode": req.mode},
    }
    if req.fork_from:
        config["configurable"]["checkpoint_id"] = req.fork_from
    if req.mode in TURN_INPUT:
        graph_input = TURN_INPUT[req.mode](req.query)
    else:
        started_with = (await graph.aget_state(config)).values.get("active_agent", DEFAULT_AGENT)
        graph_input = swarm_turn(req.query, started_with)
    return await _run(
        graph_input,
        req=req,
        label=label,
        model=model,
        graph=graph,
        config=config,
        thread_id=thread_id,
    )


@app.post("/resume", response_model=ChatResponse)
async def resume(req: ResumeRequest, request: Request) -> ChatResponse:
    """Continue a paused turn with the user's answer to its interrupt."""
    label, model = _model_for(req.model)
    graph, thread_key = await _graph_for(req.mode, request, model, req.locale)
    config = {"configurable": {"thread_id": thread_key(req.thread_id)}}
    state = await graph.aget_state(config)
    pending = {i.id for task in state.tasks for i in task.interrupts}
    if req.interrupt_id not in pending:
        raise HTTPException(409, "Nothing is waiting for this answer (already answered?).")
    # Command(resume=...) feeds the value back as the return value of interrupt().
    return await _run(
        Command(resume={req.interrupt_id: req.value}),
        req=req,
        label=label,
        model=model,
        graph=graph,
        config=config,
        thread_id=req.thread_id,
    )


@app.get("/threads/{thread_id}/history")
async def history(thread_id: str, request: Request, mode: Mode = "supervisor") -> list[dict]:
    """Completed turns of a thread, newest first - each a checkpoint you can fork from.

    Time travel: POST /chat with `fork_from=<checkpoint_id>` asks a new question as if the
    later turns never happened (they remain in the history as another branch).
    """
    model = None
    if mode == "swarm":  # the swarm graph is compiled with a model, but won't call it here
        _, model = _model_for(None)
    graph, thread_key = await _graph_for(mode, request, model, "en")
    turns = []
    async for snap in graph.aget_state_history(
        {"configurable": {"thread_id": thread_key(thread_id)}}
    ):
        messages = snap.values.get("messages") or []
        if snap.next or not messages or messages[-1].type != "ai":
            continue  # only checkpoints where a turn had finished
        humans = [m.text for m in messages if m.type == "human" and m.name != HARNESS]
        turns.append(
            {
                "checkpoint_id": snap.config["configurable"]["checkpoint_id"],
                "question": humans[-1] if humans else "",
                "answer": snap.values.get("answer") or messages[-1].text,
                "turns_so_far": len(humans),
                "created_at": snap.created_at,
            }
        )
    return turns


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
        values = {**values, **swarm_result(values)}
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
