"""Graph control-flow tests with a scripted LLM against the real Pagila database."""

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.agent import graph as graph_module
from app.agent.graph import AgentContext, graph
from app.agent.tools import execute_query
from tests.conftest import tool_call


async def run(model, question="How many film categories are there?"):
    return await graph.ainvoke(
        {"messages": [HumanMessage(question)]}, context=AgentContext(model=model)
    )


async def test_self_corrects_after_sql_error(make_model):
    model = make_model(
        [
            tool_call("describe_table", {"tables": ["category"]}, "c1"),
            tool_call("run_sql", {"sql": "SELECT COUNT(*) AS n FROM categories"}, "c2"),
            tool_call("run_sql", {"sql": "SELECT COUNT(*) AS n FROM category"}, "c3"),
            AIMessage("There are 16 film categories."),
        ]
    )
    result = await run(model)

    tool_msgs = [m for m in result["messages"] if m.type == "tool"]
    assert tool_msgs[1].content.startswith("ERROR (database)")  # bad table name...
    assert 'relation "categories" does not exist' in tool_msgs[1].content
    assert result["rows"] == [{"n": 16}]  # ...fixed on the next try
    assert result["sql"] == "SELECT COUNT(*) AS n FROM category LIMIT 200"
    assert result["llm_calls"] == 4
    assert result["messages"][-1].text == "There are 16 film categories."


async def test_guardrail_blocks_writes_before_the_database(make_model):
    model = make_model(
        [
            tool_call("run_sql", {"sql": "DELETE FROM film"}, "c1"),
            AIMessage("I can only read data."),
        ]
    )
    result = await run(model, "Delete all films")
    assert "query rejected before execution" in result["messages"][2].content
    assert result.get("rows") is None


async def test_step_budget_stops_a_looping_model(make_model, monkeypatch):
    monkeypatch.setattr(graph_module.get_settings(), "max_agent_steps", 3)
    looping = [tool_call("list_tables", {}, f"c{i}") for i in range(10)]
    result = await run(make_model(looping))

    assert result["llm_calls"] == 3
    assert result["messages"][-1].text == "I could not finish the analysis within my step budget."


async def test_nudges_model_that_writes_sql_instead_of_running_it(make_model):
    model = make_model(
        [
            AIMessage("```sql\nSELECT COUNT(*) AS n FROM category\n```"),
            tool_call("run_sql", {"sql": "SELECT COUNT(*) AS n FROM category"}, "c1"),
            AIMessage("There are 16 categories."),
        ]
    )
    result = await run(model)
    assert "did not execute it" in result["messages"][2].content
    assert result["rows"] == [{"n": 16}]
    assert result["messages"][-1].text == "There are 16 categories."


@pytest.mark.parametrize(
    ("sql", "rows", "truncated"),
    [
        ("SELECT film_id FROM film ORDER BY 1", 200, True),
        ("SELECT film_id FROM film ORDER BY 1 LIMIT 5000", 200, True),
        ("SELECT film_id FROM film WHERE film_id <= 200", 200, False),  # exactly the cap
        ("SELECT film_id FROM film ORDER BY 1 LIMIT 10", 10, False),  # a top 10 is complete
        ("SELECT film_id FROM film ORDER BY 1 LIMIT 200 OFFSET 900", 100, False),
    ],
)
def test_execute_query_says_when_the_row_cap_cut_the_result(sql, rows, truncated):
    result = execute_query(sql)
    assert (len(result["rows"]), result["truncated"]) == (rows, truncated)
    assert "201" not in result["sql"]  # the probe for one more row is not shown


async def test_a_cut_result_reaches_the_model_and_the_state(make_model):
    model = make_model(
        [tool_call("run_sql", {"sql": "SELECT film_id FROM film"}, "c1"), AIMessage("Films.")]
    )
    result = await run(model, "List all films")
    assert result["truncated"] is True and len(result["rows"]) == 200
    assert "200 is a display limit, NOT the total" in result["messages"][2].content
