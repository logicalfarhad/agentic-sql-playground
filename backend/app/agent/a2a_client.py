"""Phase 6: calling a remote agent over A2A (Agent2Agent protocol).

The supervisor knows nothing about how the Viz agent works - which framework, model or
prompt it uses. It only knows a URL. The protocol does the rest:

  1. discovery  GET <url>/.well-known/agent-card.json -> the Agent Card: name, skills,
                input/output modes and the endpoint + transport (here JSON-RPC) to use
  2. request    SendMessage with a Message whose DataPart holds {question, rows}
  3. response   a Task that ends COMPLETED with an Artifact (DataPart: the chart spec),
                or FAILED / REJECTED with a status message

MCP vs A2A, in one line: MCP connects an agent to *tools* (it decides how to use them);
A2A connects an agent to another *agent* (an opaque peer that decides for itself).
"""

import uuid

import httpx
from a2a.client import ClientConfig, create_client
from a2a.helpers.proto_helpers import get_data_parts, get_message_text, new_data_part
from a2a.types import Message, Role, SendMessageRequest, TaskState

from app.agent.tools import json_rows
from app.config import get_settings


class RemoteAgentError(Exception):
    pass


async def ask_viz_agent(
    url: str, question: str, rows: list[dict], *, http: httpx.AsyncClient | None = None
) -> dict | None:
    """The remote agent's chart spec (a dict), None for "no useful chart", or raises."""
    if http is None:
        timeout = httpx.Timeout(get_settings().a2a_timeout_s, connect=5.0)
        async with httpx.AsyncClient(timeout=timeout) as owned:
            return await ask_viz_agent(url, question, rows, http=owned)
    # Discovery: fetches the Agent Card and picks the endpoint + transport it advertises.
    # Non-streaming: one request, the final Task comes back in the response. (With
    # streaming=True the same call yields status/artifact events as they happen.)
    client = await create_client(url, ClientConfig(streaming=False, httpx_client=http))
    message = Message(
        role=Role.ROLE_USER,
        message_id=str(uuid.uuid4()),
        parts=[new_data_part({"question": question, "rows": json_rows(rows)})],
    )
    task = None
    async for event in client.send_message(SendMessageRequest(message=message)):
        if event.HasField("task"):
            task = event.task
        elif event.HasField("message"):  # an agent may answer with a plain message
            raise RemoteAgentError(get_message_text(event.message) or "unexpected message")

    if task is None:
        raise RemoteAgentError("no task in the response")
    if task.status.state != TaskState.TASK_STATE_COMPLETED:
        reason = get_message_text(task.status.message) if task.status.HasField("message") else ""
        raise RemoteAgentError(f"{TaskState.Name(task.status.state)}: {reason}")
    for artifact in task.artifacts:
        for data in get_data_parts(artifact.parts):
            if isinstance(data, dict) and "chart" in data:
                return data["chart"]
    raise RemoteAgentError("completed without a chart artifact")
