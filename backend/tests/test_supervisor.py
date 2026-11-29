"""Phase 3: supervisor routing, guardrails, context isolation and the workers."""

import json

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command

from app.agent.context import AgentContext
from app.agent.supervisor import build_supervisor, enforce_rules, new_turn
from app.agent.workers import (
    ChartSpec,
    _handoff_messages,
    fallback_chart,
    profile_table,
    summarize_rows,
    validate_chart,
)
from tests.conftest import route, tool_call

CATEGORY_REVENUE = (
    "SELECT name, 10.5::numeric * category_id AS revenue FROM category ORDER BY 2 DESC"
)


async def run(model, question="Which categories earn the most?", thread="t1", graph=None):
    graph = graph or build_supervisor(InMemorySaver(), InMemoryStore())
    result = await graph.ainvoke(
        new_turn(question),
        {"configurable": {"thread_id": thread}},
        context=AgentContext(model=model),
    )
    return graph, result


async def test_supervisor_chains_sql_viz_and_analyst(make_model):
    spec = {
        "chart_type": "bar",
        "x": "name",
        "y": "revenue",
        "title": "Revenue",
        "description": "d",
    }
    model = make_model(
        [
            route("sql_agent"),
            tool_call("run_sql", {"sql": CATEGORY_REVENUE}, "c1"),
            AIMessage("Travel earns the most."),
            route("viz"),
            AIMessage(json.dumps(spec)),
            route("analyst"),
            AIMessage("Travel leads with 168.0; revenue rises with category id."),
            route("FINISH"),
        ]
    )
    _, result = await run(model)
    assert result["route"] == ["sql_agent", "viz", "analyst"]
    assert result["chart"]["chart_type"] == "bar"
    assert result["answer"].startswith("Travel leads")  # analyst's text is the final answer
    assert len(result["rows"]) == 16


async def test_context_isolation_keeps_tool_chatter_out_of_supervisor_thread(make_model):
    model = make_model(
        [
            route("sql_agent"),
            tool_call("list_tables", {}, "c1"),
            tool_call("run_sql", {"sql": "SELECT COUNT(*) AS n FROM film"}, "c2"),
            AIMessage("1000 films."),
            route("FINISH"),
        ]
    )
    _, result = await run(model, "How many films?")
    assert [m.type for m in result["messages"]] == ["human", "ai"]
    assert result["messages"][1].name == "sql_agent"
    assert [t["tool"] for t in result["trace"]] == ["list_tables", "run_sql"]


async def test_guardrail_redirects_analyst_without_data_to_sql_agent(make_model):
    model = make_model(
        [
            route("analyst"),  # wrong: no rows yet -> enforced to sql_agent
            tool_call("run_sql", {"sql": "SELECT COUNT(*) AS n FROM film"}, "c1"),
            AIMessage("1000 films."),
            route("sql_agent"),  # repeat -> enforced FINISH
        ]
    )
    _, result = await run(model, "How many films?")
    assert result["route"] == ["sql_agent"]


async def test_invalid_routing_output_falls_back_to_rules(make_model):
    model = make_model(
        [
            AIMessage("I think the SQL agent should go"),  # not JSON -> fallback: sql_agent
            AIMessage("Hello!"),
            AIMessage("still not json"),  # fallback after a worker ran: FINISH
        ]
    )
    _, result = await run(model, "hi")
    assert result["route"] == ["sql_agent"]
    assert result["answer"] == "Hello!"


async def test_bare_worker_name_instead_of_json_is_accepted(make_model):
    model = make_model(
        [
            AIMessage("sql_agent"),  # gemma4 sometimes answers like this instead of JSON
            tool_call("run_sql", {"sql": CATEGORY_REVENUE}, "c1"),
            AIMessage("Travel earns the most."),
            AIMessage("`viz`"),
            AIMessage("not a chart spec"),  # viz falls back to its rule-based chart
            AIMessage("FINISH"),
        ]
    )
    _, result = await run(model)
    assert result["route"] == ["sql_agent", "viz"]
    assert result["chart"]["chart_type"] == "bar"


async def test_follow_up_hands_previous_sql_to_the_sql_agent(make_model):
    graph = build_supervisor(InMemorySaver(), InMemoryStore())
    first = make_model(
        [
            route("sql_agent"),
            tool_call("run_sql", {"sql": "SELECT COUNT(*) AS n FROM film"}, "c1"),
            AIMessage("1000 films."),
            route("FINISH"),
        ]
    )
    await run(first, "How many films?", graph=graph)
    state = graph.get_state({"configurable": {"thread_id": "t1"}}).values
    handoff = _handoff_messages([*state["messages"], HumanMessage("and rated G?")], "and rated G?")
    assert [m.type for m in handoff] == ["human", "ai", "human"]
    assert "SQL used: SELECT COUNT(*) AS n FROM film" in handoff[1].text


def test_enforce_rules():
    with_rows = {"route": ["sql_agent"], "rows": [{"a": 1}]}
    assert enforce_rules("viz", with_rows) == "viz"
    assert enforce_rules("sql_agent", with_rows) == "FINISH"
    assert enforce_rules("viz", {"route": [], "rows": None}) == "sql_agent"
    assert enforce_rules("profiler", {"route": ["a"] * 5}) == "FINISH"


def test_summarize_rows_does_the_maths():
    rows = [{"month": "2024-01", "revenue": 100}, {"month": "2024-02", "revenue": 150}]
    s = summarize_rows(rows)["numeric_columns"]["revenue"]
    assert s["sum"] == 250 and s["highest"] == {"label": "2024-02", "value": 150.0}
    assert s["first_to_last_change_pct"] == 50.0
    assert s["highest_share_of_total_pct"] == 60.0


def test_chart_spec_is_validated_against_the_data():
    rows = [{"month": "2024-01", "revenue": 1.0}, {"month": "2024-02", "revenue": 2.0}]
    bad = ChartSpec(chart_type="bar", x="month", y="month", title="t", description="d")
    assert validate_chart(bad, rows) is None  # y must be numeric
    assert fallback_chart(rows, "trend").chart_type == "line"  # month column -> time series
    many = [{"c": str(i), "v": i} for i in range(10)]
    pie = ChartSpec(chart_type="pie", x="c", y="v", title="t", description="d")
    assert validate_chart(pie, many).chart_type == "bar"  # too many slices for a pie


def test_profile_table_reports_nulls_and_distincts(monkeypatch):
    from app.agent import workers

    monkeypatch.setattr(workers, "interrupt", lambda payload: {"action": "approve"})
    call = {"name": "profile_table", "args": {"table": "rental"}, "id": "1", "type": "tool_call"}
    msg = profile_table.invoke(call)
    assert msg.content.startswith("rental: ")
    by_col = {p["column"]: p for p in msg.artifact}
    assert by_col["rental_id"]["null_pct"] == 0.0
    assert by_col["return_date"]["null_pct"] > 0  # outstanding rentals
    assert by_col["uuid"]["min"] is None  # no ordering for uuid


async def test_profiler_runs_as_prebuilt_agent(make_model):
    model = make_model(
        [
            route("profiler"),
            tool_call("profile_table", {"table": "category"}, "p1"),
            AIMessage("category has 16 rows and no missing values."),
            route("FINISH"),
        ]
    )
    graph, paused = await run(model, "Profile the category table")
    (pending,) = paused["__interrupt__"]
    assert pending.value["type"] == "profile_approval" and pending.value["table"] == "category"
    result = await graph.ainvoke(
        Command(resume={pending.id: {"action": "approve"}}),
        {"configurable": {"thread_id": "t1"}},
        context=AgentContext(model=model),
    )
    assert result["route"] == ["profiler"]
    assert {r["column"] for r in result["rows"]} >= {"category_id", "name"}
    assert result["trace"][0]["tool"] == "profile_table"


def test_chart_caption_is_cut_to_one_sentence():
    rows = [{"m": "2024-01", "v": 1.0}, {"m": "2024-02", "v": 2.0}]
    spec = ChartSpec(
        chart_type="line",
        x="m",
        y="v",
        title="t",
        description="Monthly revenue. A line chart is best because the data is a trend.",
    )
    assert validate_chart(spec, rows).description == "Monthly revenue."
