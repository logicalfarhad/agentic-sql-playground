"""Compare local models on the real agent: correctness, routing and latency.

    uv run python -m scripts.bench_models "gemma4 (local)" "gemma4 26b (local)"

Each question has a gold value computed with SQL; a run counts as correct when the gold value
appears in the agent's answer or result rows. A crude preview of Phase 7's evals.
"""

import argparse
import asyncio
import json
import time

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command

from app.agent.context import AgentContext
from app.agent.llm import get_chat_model, resolve_model_id
from app.agent.supervisor import build_supervisor, new_turn
from app.db import run_readonly

CASES = [
    (
        "How many films are rated PG-13?",
        "SELECT COUNT(*)::text AS g FROM film WHERE rating = 'PG-13'",
    ),
    (
        "Which film category earns the most revenue?",
        (
            "SELECT c.name AS g FROM payment p JOIN rental r USING (rental_id) "
            "JOIN inventory i USING (inventory_id) JOIN film_category fc USING (film_id) "
            "JOIN category c USING (category_id) GROUP BY c.name ORDER BY SUM(p.amount) DESC LIMIT 1"
        ),
    ),
    (
        "Which actor appears in the most films?",
        (
            "SELECT a.last_name AS g FROM actor a JOIN film_actor USING (actor_id) "
            "GROUP BY a.actor_id, a.last_name ORDER BY COUNT(*) DESC LIMIT 1"
        ),
    ),
    (
        "How many customers live in Deutschland?",
        (
            "SELECT COUNT(*)::text AS g FROM customer JOIN address USING (address_id) "
            "JOIN city USING (city_id) JOIN country USING (country_id) WHERE country = 'Germany'"
        ),
    ),
    (
        "Who is our customer with the highest total payments?",
        (
            "SELECT c.last_name AS g FROM customer c JOIN payment p USING (customer_id) "
            "GROUP BY c.customer_id, c.last_name ORDER BY SUM(p.amount) DESC LIMIT 1"
        ),
    ),
    ("Plot the number of films per rating as a bar chart", None),  # routing to viz
]


def correct(gold: str | None, result: dict) -> bool:
    if gold is None:
        return bool(result.get("chart"))
    haystack = (result.get("answer") or "") + json.dumps(result.get("rows") or [], default=str)
    return gold.lower() in haystack.lower()


async def run_model(label: str) -> list[dict]:
    model = get_chat_model(resolve_model_id(label))
    out = []
    for i, (question, gold_sql) in enumerate(CASES):
        gold = run_readonly(gold_sql)[0]["g"] if gold_sql else None
        graph = build_supervisor(InMemorySaver(), InMemoryStore())
        start = time.perf_counter()
        config = {"configurable": {"thread_id": f"b{i}"}, "recursion_limit": 60}
        ctx = AgentContext(model=model)
        pauses = 0
        try:
            result = await graph.ainvoke(new_turn(question), config, context=ctx)
            # No human here: approve every gate, pick the first option of a clarifying question.
            while "__interrupt__" in result and pauses < 3:
                pauses += 1
                pending = result["__interrupt__"][0]
                answer = (
                    (pending.value.get("options") or ["any"])[0]
                    if pending.value.get("type") == "clarify"
                    else {"action": "approve"}
                )
                result = await graph.ainvoke(
                    Command(resume={pending.id: answer}), config, context=ctx
                )
            error = None
        except Exception as e:  # noqa: BLE001
            result, error = {}, f"{type(e).__name__}: {e}"[:120]
        secs = time.perf_counter() - start
        trace = result.get("trace") or []
        row = {
            "model": label,
            "question": question,
            "ok": correct(gold, result) and not error,
            "secs": round(secs, 1),
            "route": result.get("route"),
            "tool_errors": sum(not t["ok"] for t in trace),
            "pauses": pauses,
            "gold": gold,
            "answer": (error or result.get("answer") or "")[:140].replace("\n", " "),
        }
        print(json.dumps(row, ensure_ascii=False), flush=True)
        out.append(row)
    return out


async def main(labels: list[str]) -> None:
    rows = []
    for label in labels:
        rows += await run_model(label)
    print("\nmodel | correct | median s | tool errors")
    for label in labels:
        mine = [r for r in rows if r["model"] == label]
        secs = sorted(r["secs"] for r in mine)
        print(
            f"{label} | {sum(r['ok'] for r in mine)}/{len(mine)} | {secs[len(secs) // 2]} | "
            f"{sum(r['tool_errors'] for r in mine)}"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("models", nargs="+")
    asyncio.run(main(parser.parse_args().models))
