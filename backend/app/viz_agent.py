"""Phase 6: the Viz agent as a remote A2A service.

A separate process (its own container, its own model) that other agents call over the
Agent2Agent protocol. It publishes an Agent Card describing what it can do, and accepts a
Message with a JSON DataPart {"question": str, "rows": [...]}. It answers with a Task that
completes with a "chart" Artifact, or is REJECTED when the input is unusable.

    GET  /.well-known/agent-card.json   discovery
    POST /a2a                           JSON-RPC: SendMessage, GetTask, CancelTask, ...

Run it:
    uv run uvicorn app.viz_agent:app --port 8002
"""

import logging

from a2a.helpers.proto_helpers import (
    get_data_parts,
    new_data_part,
    new_task_from_user_message,
    new_text_message,
)
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events.event_queue_v2 import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import (
    add_a2a_routes_to_fastapi,
    create_agent_card_routes,
    create_jsonrpc_routes,
)
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import AgentCapabilities, AgentCard, AgentInterface, AgentSkill
from fastapi import FastAPI

from app.agent.llm import get_chat_model, resolve_model_id
from app.agent.workers import choose_chart
from app.config import get_settings
from app.tracing import ASGI_OPTIONS, setup_tracing

log = logging.getLogger(__name__)

MAX_ROWS = 500
RPC_PATH = "/a2a"


def agent_card(public_url: str) -> AgentCard:
    return AgentCard(
        name="viz-agent",
        description="Chooses the best chart (bar, line, pie or none) for a table of query "
        "results, and returns a validated chart spec.",
        version="1.0.0",
        supported_interfaces=[
            AgentInterface(
                url=f"{public_url}{RPC_PATH}", protocol_binding="JSONRPC", protocol_version="1.0"
            )
        ],
        capabilities=AgentCapabilities(streaming=True, push_notifications=False),
        default_input_modes=["application/json"],
        default_output_modes=["application/json"],
        skills=[
            AgentSkill(
                id="choose-chart",
                name="Choose a chart",
                description='Input: DataPart {"question": str, "rows": [{column: value}]}. '
                'Output: a "chart" artifact {chart_type, x, y, title, description}, or '
                "chart null when no chart helps.",
                tags=["visualization", "charts"],
                examples=['{"question": "Revenue by month", "rows": [{"month": "2022-02", ...}]}'],
            )
        ],
    )


def _parse_input(context: RequestContext) -> tuple[str, list[dict]]:
    data = get_data_parts(context.message.parts) if context.message else []
    payload = next((d for d in data if isinstance(d, dict)), None)
    if payload is None:
        raise ValueError('expected a DataPart {"question": ..., "rows": [...]}')
    rows = payload.get("rows")
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ValueError('"rows" must be a list of objects')
    if len(rows) > MAX_ROWS:
        raise ValueError(f"at most {MAX_ROWS} rows")
    return str(payload.get("question", "")), rows


class VizExecutor(AgentExecutor):
    """The agent's logic. The SDK handles the protocol: tasks, events, JSON-RPC, the card."""

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        task = context.current_task or new_task_from_user_message(context.message)
        if not context.current_task:
            await event_queue.enqueue_event(task)
        updater = TaskUpdater(event_queue, task.id, task.context_id)

        try:
            question, rows = _parse_input(context)
        except ValueError as e:
            # REJECTED: the agent won't do it (bad input) - different from FAILED (it tried).
            await updater.reject(new_text_message(f"Invalid input: {e}"))
            return

        await updater.start_work(new_text_message("Choosing a chart"))
        try:
            model = get_chat_model(resolve_model_id(get_settings().viz_model))
        except Exception as e:  # noqa: BLE001 - e.g. missing API key: still do the job
            log.warning("Viz model unavailable (%s); using rule-based charts", e)
            model = None
        chart = await choose_chart(model, question, rows)
        await updater.add_artifact(
            [new_data_part({"chart": chart.model_dump() if chart else None})], name="chart"
        )
        await updater.complete()

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        updater = TaskUpdater(event_queue, context.task_id, context.context_id)
        await updater.cancel()


def create_app(public_url: str | None = None) -> FastAPI:
    card = agent_card(public_url or get_settings().viz_public_url)
    handler = DefaultRequestHandler(
        agent_executor=VizExecutor(), task_store=InMemoryTaskStore(), agent_card=card
    )
    app = FastAPI(title="Viz agent (A2A)")
    if setup_tracing("viz-agent"):
        # Continue the caller's trace: the chart model's span lands inside the supervisor's.
        from opentelemetry.instrumentation.asgi import OpenTelemetryMiddleware

        app.add_middleware(OpenTelemetryMiddleware, **ASGI_OPTIONS)
    add_a2a_routes_to_fastapi(
        app,
        agent_card_routes=create_agent_card_routes(card),
        jsonrpc_routes=create_jsonrpc_routes(handler, rpc_url=RPC_PATH),
    )

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok", "model": get_settings().viz_model}

    return app


app = create_app()
