"""Phase 7: tracing with OpenTelemetry, viewed in Arize Phoenix (http://localhost:6006).

One trace per user turn, one span per graph node, LLM call, tool call and HTTP hop:

  * OpenInference's LangChain instrumentor turns every LangGraph node, model call (prompt,
    output, tokens, latency) and tool call into a span. Thread ids become Phoenix sessions.
  * The httpx instrumentor puts the W3C `traceparent` header on outgoing requests - the MCP
    tool calls and the A2A call to the Viz agent - and the ASGI middleware on the MCP server
    and the Viz agent continues that trace. So the remote agent's model call shows up *inside*
    the supervisor's trace, three processes deep. That is "tracing across MCP and A2A".

Off unless TRACING_ENDPOINT is set. Tracing must never break the app: if the collector is
down, spans are dropped in the background (batch exporter), requests carry on.
"""

import logging
import os
from contextlib import contextmanager

from app.config import get_settings

log = logging.getLogger(__name__)

_provider = None
# One span per request: no per-chunk send/receive spans, no health checks.
ASGI_OPTIONS = {"exclude_spans": ["receive", "send"], "excluded_urls": "health"}


def setup_tracing(service: str) -> bool:
    """Instrument this process once. Returns whether tracing is on."""
    global _provider
    s = get_settings()
    if _provider is not None:
        return True
    if not s.tracing_endpoint:
        return False
    # Model calls already have LLM spans (prompt, tokens); their raw HTTP spans would only be
    # noise - and orphans, see `in_current_run`.
    os.environ.setdefault("OTEL_PYTHON_HTTPX_EXCLUDED_URLS", "api/chat,api/embed,api/generate")
    try:
        from openinference.instrumentation.langchain import LangChainInstrumentor
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        from opentelemetry.sdk.resources import Resource
        from phoenix.otel import register

        _provider = register(
            endpoint=f"{s.tracing_endpoint.rstrip('/')}/v1/traces",
            project_name=s.tracing_project,
            batch=True,
            verbose=False,
            # Which process a span came from; all services share one project so a trace
            # that crosses them stays in one place.
            resource=Resource.create({"service.name": service}),
        )
        LangChainInstrumentor().instrument(tracer_provider=_provider)
        HTTPXClientInstrumentor().instrument(tracer_provider=_provider)
    except Exception as e:  # noqa: BLE001 - observability is optional
        log.warning("Tracing disabled: %s", e)
        _provider = None
        return False
    log.info("Tracing to %s (project %s)", s.tracing_endpoint, s.tracing_project)
    return True


@contextmanager
def in_current_run():
    """Make the current LangChain run's span the *active* OpenTelemetry span.

    OpenInference records LangChain runs as spans but doesn't activate them in the OTel
    context. An HTTP call made inside a node would then start a new trace, and the remote
    service (MCP server, A2A agent) would continue that orphan instead of the agent's trace.
    Wrap outgoing calls in this so `traceparent` carries the right parent.
    """
    if _provider is None:
        yield
        return
    from openinference.instrumentation.langchain import get_current_span
    from opentelemetry import trace

    span = get_current_span()
    if span is None:
        yield
        return
    with trace.use_span(span, end_on_exit=False):
        yield


async def traced_tool_call(request, execute):
    """ToolNode wrapper: tool calls (e.g. over MCP) join the agent's trace."""
    with in_current_run():
        return await execute(request)


def instrument_asgi(app):
    """Wrap an ASGI app so incoming requests continue the caller's trace."""
    if _provider is None:
        return app
    from opentelemetry.instrumentation.asgi import OpenTelemetryMiddleware

    return OpenTelemetryMiddleware(app, tracer_provider=_provider, **ASGI_OPTIONS)


def shutdown_tracing() -> None:
    """Flush buffered spans (call at exit, e.g. after an eval run)."""
    if _provider is not None:
        _provider.force_flush()
