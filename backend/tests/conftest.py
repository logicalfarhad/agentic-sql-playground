import json
from collections.abc import Iterable

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda


class ScriptedChatModel(GenericFakeChatModel):
    """A fake LLM that replays a fixed list of messages (incl. tool calls).

    Lets us test the graph's control flow - tool routing, self-correction, step budget -
    deterministically, without an API key. Testing *answer quality* is what evals are for
    (Phase 7).
    """

    def bind_tools(self, tools, **kwargs):
        return self

    def with_structured_output(self, schema, *, include_raw=False, **kwargs):
        # The next scripted message's text is the JSON the "LLM" returns.
        def parse(x):
            raw = self.invoke(x)
            if not include_raw:
                return schema.model_validate_json(raw.text)
            try:
                return {"raw": raw, "parsed": schema.model_validate_json(raw.text)}
            except ValueError as e:
                return {"raw": raw, "parsed": None, "parsing_error": e}

        return RunnableLambda(parse)


def scripted(*messages: AIMessage) -> ScriptedChatModel:
    return ScriptedChatModel(messages=iter(messages))


def tool_call(name: str, args: dict, call_id: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


@pytest.fixture
def make_model():
    def _make(messages: Iterable[AIMessage]) -> ScriptedChatModel:
        return scripted(*messages)

    return _make


def route(next_: str) -> AIMessage:
    """A scripted supervisor decision."""
    return AIMessage(json.dumps({"next": next_, "reason": "test"}))


def via_sql(*messages: AIMessage) -> list[AIMessage]:
    """One turn that the supervisor sends to the SQL agent (a rule, no LLM call) and then
    finishes (the LLM router decides)."""
    return [*messages, route("FINISH")]
