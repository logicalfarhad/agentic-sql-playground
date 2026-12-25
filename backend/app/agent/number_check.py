"""Phase 8: the number check as middleware, for agents built with `create_agent`.

The SQL agent is our own graph and has a `reflect` node. The deep agent and the swarm's agents
are prebuilt loops, so the same check hooks in after every model call instead (`after_model`):

    draft ok                     -> nothing happens
    wrong numbers, first time    -> feedback, and `jump_to: "model"` for another try
    wrong numbers again          -> the answer goes out with a note
"""

from collections.abc import Callable

from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.messages import AIMessage, HumanMessage

from app.agent.graph import HARNESS, turn_start, turn_tool_text
from app.agent.reflection import NOTE, number_problem, with_note
from app.config import get_settings


class NumberCheck(AgentMiddleware):
    """`results(state)` returns the query results the answer may quote, the latest last."""

    def __init__(self, results: Callable[[dict], list[list[dict]]], *, own_trace: bool = False):
        super().__init__()
        self.results = results
        self.own_trace = own_trace  # the state has a `trace` list to add the review to

    @hook_config(can_jump_to=["model"])
    def after_model(self, state, runtime) -> dict | None:
        settings = get_settings()
        messages = state["messages"]
        last = messages[-1]
        if settings.reflection == "off" or not isinstance(last, AIMessage) or last.tool_calls:
            return None
        results = [rows for rows in self.results(state) if rows]
        if not results:
            return None  # small talk, a refusal, a data profile: nothing to compare with
        turn = messages[turn_start(messages) :]
        # A sub-agent's report whose numbers are marked as wrong doesn't support them.
        read = [turn[0].text, *(t for t in turn_tool_text(messages) if NOTE not in t)]
        reviews = sum("reflection" in m.additional_kwargs for m in turn)
        if reviews >= settings.max_reflections:
            text = with_note(last.text, results, *read)
            if text == last.text:
                return None
            return {"messages": [last.model_copy(update={"content": text})]}  # same id: replaces
        problem = number_problem(last.text, results, *read)
        if problem is None:
            return None
        review = {"check": "checks", "problem": problem}
        feedback = HumanMessage(
            f"Review of your draft answer: {problem}\nWrite the final answer to the user's "
            "question. The user has seen neither the draft nor this review: answer as if for "
            "the first time, without mentioning either.",
            name=HARNESS,
            additional_kwargs={"reflection": review},
        )
        update = {"messages": [feedback], "jump_to": "model"}
        if self.own_trace:
            update["trace"] = [{"tool": "reflect:checks", "args": review, "ok": True}]
        return update
