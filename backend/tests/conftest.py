from collections.abc import Iterable

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage


class ScriptedChatModel(GenericFakeChatModel):
    """A fake LLM that replays a fixed list of messages (incl. tool calls).

    Lets us test the graph's control flow - tool routing, self-correction, step budget -
    deterministically, without an API key. Testing *answer quality* is what evals are for
    (Phase 7).
    """

    def bind_tools(self, tools, **kwargs):
        return self


def scripted(*messages: AIMessage) -> ScriptedChatModel:
    return ScriptedChatModel(messages=iter(messages))


def tool_call(name: str, args: dict, call_id: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


@pytest.fixture
def make_model():
    def _make(messages: Iterable[AIMessage]) -> ScriptedChatModel:
        return scripted(*messages)

    return _make
