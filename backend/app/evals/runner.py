"""Run eval cases through the real graphs and aggregate the metrics.

Each case runs in a fresh thread with an empty long-term store: no few-shot examples, no user
facts - we measure the agent, not what it memorised. Interrupts are answered automatically
(approve SQL, pick the first clarification option), as there is no human in an eval run.
"""

import asyncio
import statistics
import time
from collections import defaultdict
from typing import Any

from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command

from app.agent import deep, planner, supervisor
from app.agent import graph as sql_graph
from app.agent.context import AgentContext
from app.agent.graph import tool_trace
from app.agent.toolset import Toolset
from app.db import run_readonly
from app.evals.cases import Case
from app.evals.judge import judge_answer
from app.evals.scoring import contains_match, relaxed_match, strict_match, trajectory_checks

MAX_GOLD_ROWS = 5000


class UsageCounter(AsyncCallbackHandler):
    """Counts LLM calls and tokens across every model call in the run, sub-agents included."""

    def __init__(self) -> None:
        self.calls = self.tokens_in = self.tokens_out = 0

    async def on_llm_end(self, response, **kwargs: Any) -> None:
        self.calls += 1
        for generations in response.generations:
            for g in generations:
                usage = getattr(getattr(g, "message", None), "usage_metadata", None) or {}
                self.tokens_in += usage.get("input_tokens", 0)
                self.tokens_out += usage.get("output_tokens", 0)


def build_graphs(toolset: Toolset | None = None) -> dict:
    return {
        "sql": sql_graph.build_graph(InMemorySaver(), InMemoryStore(), toolset=toolset),
        "supervisor": supervisor.build_supervisor(InMemorySaver(), InMemoryStore(), toolset),
        "planner": planner.build_planner(InMemorySaver(), InMemoryStore(), toolset),
        "deep": deep.build_deep_agent(InMemorySaver(), InMemoryStore(), toolset),
    }


NEW_TURN = {
    "sql": sql_graph.new_turn,
    "supervisor": supervisor.new_turn,
    "planner": planner.new_turn,
    "deep": deep.new_turn,
}


def _auto_answer(pending) -> Any:
    value = pending.value or {}
    if value.get("type") == "clarify":
        return (value.get("options") or ["any"])[0]
    return {"action": "approve"}


async def _invoke(graph, case: Case, model: BaseChatModel, config: dict) -> tuple[dict, int]:
    new_turn = NEW_TURN[case.target]
    ctx = AgentContext(model=model)
    result = await graph.ainvoke(new_turn(case.question), config, context=ctx)
    pauses = 0
    while "__interrupt__" in result and pauses < 3:
        pauses += 1
        pending = result["__interrupt__"][0]
        result = await graph.ainvoke(
            Command(resume={pending.id: _auto_answer(pending)}), config, context=ctx
        )
    return result, pauses


def _answer(result: dict) -> str:
    if result.get("answer"):
        return result["answer"]
    for m in reversed(result.get("messages", [])):
        if m.type == "ai" and not m.tool_calls:
            return m.text or ""
    return ""


async def gold_rows(case: Case) -> tuple[list[dict] | None, str | None]:
    if not case.gold_sql:
        return None, None
    try:
        return await asyncio.to_thread(run_readonly, case.gold_sql, max_rows=MAX_GOLD_ROWS), None
    except Exception as e:  # noqa: BLE001 - a broken gold query excludes the case, not the run
        return None, f"{type(e).__name__}: {e}"[:200]


async def run_case(
    case: Case,
    graphs: dict,
    model: BaseChatModel,
    *,
    run_id: str,
    timeout: float = 300,
    judge: BaseChatModel | None = None,
) -> dict:
    usage = UsageCounter()
    config = {
        "configurable": {"thread_id": f"{run_id}-{case.id}"},
        "recursion_limit": 100,  # the deep agent's loop has more nodes per step
        "callbacks": [usage],
        # Shows up on the trace (Phoenix), so a failing case is one click from its spans.
        "metadata": {"eval_run": run_id, "eval_case": case.id},
        "tags": ["eval", *case.tags],
    }
    gold, gold_error = await gold_rows(case)

    start = time.perf_counter()
    error = None
    try:
        result, pauses = await asyncio.wait_for(
            _invoke(graphs[case.target], case, model, config), timeout
        )
    except TimeoutError:
        result, pauses, error = {}, 0, f"timeout after {timeout:.0f}s"
    except Exception as e:  # noqa: BLE001 - record and continue with the next case
        result, pauses, error = {}, 0, f"{type(e).__name__}: {e}"[:300]
    secs = time.perf_counter() - start

    trace = result.get("trace") or (tool_trace(result["messages"]) if "messages" in result else [])
    pred = result.get("rows")
    answer = _answer(result)
    run = {
        "trace": trace,
        "route": result.get("route"),
        "chart": result.get("chart"),
        "rows": pred,
        "llm_calls": usage.calls,
    }
    checks = trajectory_checks(case.expect, run)

    ex = ex_relaxed = contains = None
    if gold is not None:
        ex = strict_match(pred, gold)
        ex_relaxed = ex or relaxed_match(pred, gold)
        contains = contains_match(answer, pred, gold)
    correct = (
        gold is None
        if case.gold_sql is None
        else bool(ex_relaxed or (case.match == "contains" and contains))
    )
    if case.gold_sql and gold_error:
        correct = False

    verdict = None
    if judge is not None and answer and pred:
        verdict = await judge_answer(judge, case.question, pred, answer)

    return {
        "id": case.id,
        "target": case.target,
        "tags": list(case.tags),
        "passed": error is None and correct and all(checks.values()),
        "ex": ex,
        "ex_relaxed": ex_relaxed,
        "contains": contains,
        "checks": checks,
        "secs": round(secs, 1),
        "llm_calls": usage.calls,
        "tokens_in": usage.tokens_in,
        "tokens_out": usage.tokens_out,
        "tool_calls": len(trace),
        "tool_errors": sum(not t["ok"] for t in trace),
        # Phase 8: reviews that sent the agent back, retries on the bigger model, cache hits.
        "reflections": sum(t["tool"].startswith("reflect:") for t in trace),
        "reviews": [t["args"]["problem"] for t in trace if t["tool"].startswith("reflect:")],
        "escalated": any(t["args"].get("escalated_to") for t in trace if "args" in t),
        "cache_hits": sum(t["tool"] == "sql_cache" for t in trace),
        "pauses": pauses,
        "route": result.get("route"),
        "sql": result.get("sql"),
        "pred_rows": None if pred is None else len(pred),
        "gold_rows": None if gold is None else len(gold),
        "gold_error": gold_error,
        "error": error,
        "judge": verdict,
        "question": case.question,
        "answer": answer[:500],
    }


def _pct(n: int, d: int) -> float | None:
    return round(100 * n / d, 1) if d else None


def summarize(records: list[dict]) -> dict:
    scored = [r for r in records if r["ex"] is not None]
    with_checks = [r for r in records if r["checks"]]
    judged = [r for r in records if r["judge"]]
    secs = sorted(r["secs"] for r in records)
    tool_calls = sum(r["tool_calls"] for r in records)
    by_tag: dict[str, list[bool]] = defaultdict(list)
    for r in records:
        for t in r["tags"]:
            by_tag[t].append(r["passed"])
    return {
        "cases": len(records),
        "passed_pct": _pct(sum(r["passed"] for r in records), len(records)),
        "ex_pct": _pct(sum(r["ex"] for r in scored), len(scored)),
        "ex_relaxed_pct": _pct(sum(r["ex_relaxed"] for r in scored), len(scored)),
        "trajectory_pct": _pct(
            sum(all(r["checks"].values()) for r in with_checks), len(with_checks)
        ),
        "judge_faithful_pct": _pct(sum(r["judge"]["faithful"] for r in judged), len(judged)),
        "judge_answers_pct": _pct(sum(r["judge"]["answers_question"] for r in judged), len(judged)),
        "errors": sum(r["error"] is not None for r in records),
        "gold_errors": sum(r["gold_error"] is not None for r in records),
        "tool_error_pct": _pct(sum(r["tool_errors"] for r in records), tool_calls),
        # Older result files have no reflection fields: .get keeps them comparable.
        "reflected_pct": _pct(sum(bool(r.get("reflections")) for r in records), len(records)),
        "escalated": sum(bool(r.get("escalated")) for r in records),
        "llm_calls_mean": round(statistics.mean(r["llm_calls"] for r in records), 1)
        if records
        else None,
        "tokens_mean": round(statistics.mean(r["tokens_in"] + r["tokens_out"] for r in records))
        if records
        else None,
        "secs_p50": secs[len(secs) // 2] if secs else None,
        "secs_p90": secs[min(len(secs) - 1, int(len(secs) * 0.9))] if secs else None,
        "by_tag": {t: _pct(sum(v), len(v)) for t, v in sorted(by_tag.items())},
    }


def diff(baseline: list[dict], current: list[dict]) -> dict[str, list[str]]:
    """Cases that flipped between two runs - the regression report."""
    before = {r["id"]: r["passed"] for r in baseline}
    after = {r["id"]: r["passed"] for r in current}
    common = before.keys() & after.keys()
    return {
        "regressed": sorted(i for i in common if before[i] and not after[i]),
        "fixed": sorted(i for i in common if not before[i] and after[i]),
        "only_in_current": sorted(after.keys() - before.keys()),
    }
