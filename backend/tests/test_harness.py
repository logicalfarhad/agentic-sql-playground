"""Phase 8: routing rules, reflection, escalation, plan-and-execute, the deep agent, caching."""

import json

import pytest
from langchain_core.embeddings import Embeddings
from langchain_core.globals import set_llm_cache
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

from app.agent import graph as sql_graph
from app.agent.cache import SQLiteLLMCache, cache_hit, literals, same_literals
from app.agent.context import AgentContext
from app.agent.deep import build_deep_agent, result_file
from app.agent.deep import new_turn as deep_turn
from app.agent.graph import build_graph, new_turn
from app.agent.memory import EXAMPLES_NS
from app.agent.planner import build_planner, clean_plan, is_sql, plan_view
from app.agent.planner import new_turn as planner_turn
from app.agent.reflection import check, unsupported_numbers
from app.agent.semantic import metrics_in
from app.agent.supervisor import build_supervisor, intents, rule_route
from app.agent.supervisor import new_turn as supervisor_turn
from app.config import get_settings
from app.evals.scoring import contains_match
from tests.conftest import ScriptedChatModel, route, scripted, tool_call

COUNT_G = "SELECT COUNT(*) AS n FROM film WHERE rating = 'G'"  # 178
CATEGORY_REVENUE = """SELECT c.name, SUM(p.amount) AS revenue FROM payment p
JOIN rental r USING (rental_id) JOIN inventory i USING (inventory_id)
JOIN film_category fc USING (film_id) JOIN category c USING (category_id)
GROUP BY c.name ORDER BY revenue DESC"""


def ctx(model):
    return AgentContext(model=model)


async def ask(graph, turn, model, thread="t1"):
    return await graph.ainvoke(turn, {"configurable": {"thread_id": thread}}, context=ctx(model))


# --- routing: rules first, LLM for the rest -----------------------------------------------


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Plot the number of films per rating", {"viz"}),
        ("Which categories earn most, and what stands out?", {"analyst"}),
        ("Draw a diagram and explain the trend", {"viz", "analyst"}),
        ("Profile the customer table", {"profiler"}),
        ("How many films are rated G?", set()),
    ],
)
def test_intents(question, expected):
    assert intents(question) == expected


def test_rule_route():
    q = "Which categories earn most, and what stands out?"
    assert rule_route({"question": q, "route": []}) == "sql_agent"
    assert rule_route({"question": q, "route": ["sql_agent"], "rows": [{"a": 1}]}) == "analyst"
    assert rule_route({"question": q, "route": ["sql_agent", "analyst"], "rows": [{}]}) is None
    assert rule_route({"question": "How many films?", "route": ["sql_agent"], "rows": [{}]}) is None
    assert rule_route({"question": "Profile the film table", "route": []}) == "profiler"


async def test_explain_question_reaches_the_analyst_without_llm_routing(make_model):
    model = make_model(
        [
            tool_call("run_sql", {"sql": CATEGORY_REVENUE}, "c1"),
            AIMessage("Sports earns the most."),
            AIMessage("Sports leads; the spread between categories is small."),
            route("FINISH"),  # the only routing decision left to the LLM
        ]
    )
    graph = build_supervisor(InMemorySaver(), InMemoryStore())
    result = await ask(
        graph, supervisor_turn("Which categories earn most, and what stands out?"), model
    )
    assert result["route"] == ["sql_agent", "analyst"]
    assert result["answer"].startswith("Sports leads")


# --- glossary first ----------------------------------------------------------------------


def test_metrics_in():
    assert metrics_in("What is the revenue of each store?") == ["revenue"]
    assert metrics_in("Total SALES and active customers?") == ["revenue", "active customers"]
    assert metrics_in("Which films are about salesmen?") == []  # whole words only
    assert metrics_in("Who are our best customers?") == []  # ambiguous: the agent asks


async def test_glossary_is_looked_up_before_the_model_starts(make_model):
    model = make_model([tool_call("run_sql", {"sql": COUNT_G}, "c1"), AIMessage("178.")])
    result = await ask(build_graph(), new_turn("Revenue of each store?"), model)
    steps = sql_graph.tool_trace(result["messages"])
    assert [s["tool"] for s in steps] == ["lookup_glossary", "run_sql"]
    assert steps[0] == {"tool": "lookup_glossary", "args": {"term": "revenue"}, "ok": True}
    looked_up = next(m for m in result["messages"] if m.type == "tool")
    assert "GROUP BY inventory.store_id" in " ".join(looked_up.text.split())
    assert result["llm_calls"] == 2  # the lookup cost no model call


# --- reflection ---------------------------------------------------------------------------


def test_unsupported_numbers_catches_hallucinations_and_accepts_arithmetic():
    rows = [{"rating": "G", "n": 178}, {"rating": "NC-17", "n": 210}]
    assert unsupported_numbers("178 G and 210 NC-17 films, 388 in total.", rows) == []
    assert unsupported_numbers("There are 1,000 G films.", rows) == ["1,000"]
    gap = [{"c": "Action", "v": 26505.44}, {"c": "Family", "v": 23714.46}]
    assert unsupported_numbers("Action is $780.98 ahead of Family.", gap) == ["780.98"]
    assert unsupported_numbers("Action is $2,790.98 ahead of Family.", gap) == []
    stores = [{"store": 1, "n": 526}, {"store": 2, "n": 473}]
    assert unsupported_numbers("Stores 0 and 3-500 have no customers.", stores) == ["500"]
    shares = [{"avg": 5.117369, "share": 0.2301}]
    assert unsupported_numbers("Average 5.12 (23% of films) in 2025.", shares, "in 2025") == []
    assert unsupported_numbers("About 1.2 million rentals.", shares) == []  # scaled: not checked


def test_check_flags_empty_and_null_results():
    assert check("q", "SELECT 1", None, "Hello!") is None  # no query ran: nothing to check
    assert "no rows" in check("q", "SELECT ...", [], "None found.")
    assert "NULL" in check("q", "SELECT SUM(x)", [{"sum": None}], "Nothing.")
    assert check("q", "SELECT ...", [{"n": 178}], "There are 178.") is None


async def test_reflection_sends_a_wrong_answer_back_once(make_model):
    model = make_model(
        [
            tool_call("run_sql", {"sql": COUNT_G}, "c1"),
            AIMessage("There are 1,780 G films."),  # misreads the result
            AIMessage("There are 178 G films."),  # after the review
        ]
    )
    result = await ask(build_graph(), new_turn("How many G films?"), model)
    assert result["messages"][-1].text == "There are 178 G films."
    assert result["reflections"] == 1  # one review; the retry's answer goes out
    steps = sql_graph.tool_trace(result["messages"])
    assert [s["tool"] for s in steps] == ["run_sql", "reflect:checks"]
    assert "1,780" in steps[1]["args"]["problem"]


@pytest.mark.parametrize(
    ("retry", "rows"),
    [
        ("SELECT film_id, title FROM film ORDER BY 1 LIMIT 20", 200),  # only a smaller limit
        ("SELECT film_id, title FROM film WHERE rating = 'G' ORDER BY 1 LIMIT 20", 20),
    ],
)
async def test_a_retry_does_not_shrink_the_table(make_model, retry, rows):
    model = make_model(
        [
            tool_call("run_sql", {"sql": "SELECT film_id, title FROM film ORDER BY 1"}, "c1"),
            AIMessage("There are 1,780 films."),  # a number no result shows
            tool_call("run_sql", {"sql": retry}, "c2"),
            AIMessage("Here are the films."),
        ]
    )
    result = await ask(build_graph(), new_turn("List the films"), model)
    assert len(result["rows"]) == rows and result["truncated"] is (rows == 200)


def test_check_accepts_numbers_from_earlier_results_of_the_turn():
    stores = [{"store_id": 1, "customers": 526}, {"store_id": 2, "customers": 473}]
    answer = "Of the 500 stores, store 1 has 526 customers and store 2 has 473."
    assert "500" in check("Customers per store?", "SELECT ...", stores, answer)
    assert check("Customers per store?", "SELECT ...", stores, answer, [[{"n": 500}]]) is None
    # An earlier result's totals count, its pairwise sums don't (only the last result's do).
    earlier = [[{"rating": "G", "n": 178}, {"rating": "NC-17", "n": 210}]]
    assert check("q", "SELECT ...", stores, "388 films, 999 customers.", earlier) is None
    assert "1,234" in check("q", "SELECT ...", stores, "1,234 films.", earlier)
    # Numbers from other tool outputs (sample rows, the glossary) were read, not made up.
    sample = 'Sample rows: [{"payment_date": "2022-01-29"}, {"payment_date": "2026-07-28"}]'
    answer = "42 films were never rented between 2022 and 2026."
    assert "2022" in check("q", "SELECT ...", [{"n": 42}], answer)
    assert check("q", "SELECT ...", [{"n": 42}], answer, seen=[sample]) is None


async def test_reflection_knows_every_query_of_the_turn(make_model):
    count_nc17 = "SELECT COUNT(*) AS n FROM film WHERE rating = 'NC-17'"  # 210
    model = make_model(
        [
            tool_call("run_sql", {"sql": COUNT_G}, "c1"),
            tool_call("run_sql", {"sql": count_nc17}, "c2"),
            AIMessage("178 films are rated G and 210 NC-17."),  # quotes both queries
        ]
    )
    result = await ask(build_graph(), new_turn("How many G and NC-17 films?"), model)
    assert result["messages"][-1].text == "178 films are rated G and 210 NC-17."
    steps = [s["tool"] for s in sql_graph.tool_trace(result["messages"])]
    assert steps == ["run_sql", "run_sql"]  # no review sent it back


async def test_review_feedback_keeps_the_draft_from_the_user(make_model):
    model = make_model(
        [
            tool_call("run_sql", {"sql": COUNT_G}, "c1"),
            AIMessage("There are 1,780 G films."),
            AIMessage("There are 178 G films."),
        ]
    )
    result = await ask(build_graph(), new_turn("How many G films?"), model)
    feedback = next(m for m in result["messages"] if m.additional_kwargs.get("reflection"))
    assert "has seen neither the draft nor this review" in feedback.text


async def test_reflection_gives_up_after_max_reflections(make_model):
    model = make_model(
        [
            tool_call("run_sql", {"sql": COUNT_G}, "c1"),
            AIMessage("There are 1,780 G films."),
            AIMessage("Still 1,780."),  # wrong again: the budget of one review is spent
        ]
    )
    result = await ask(build_graph(), new_turn("How many G films?"), model)
    # It goes out, but the user is told.
    assert result["messages"][-1].text.startswith("Still 1,780.\n\nPlease check: 1,780 could not")
    assert result["reflections"] == 1
    assert sum(m.text.startswith("Still") for m in result["messages"]) == 1  # replaced, not added


RATINGS = [
    {"rating": r, "film_count": n}
    for r, n in {"G": 178, "PG": 194, "PG-13": 223, "R": 195, "NC-17": 210}.items()
]


def test_feedback_contains_the_right_totals():
    problem = check("Films per rating?", "SELECT ...", RATINGS, "There are 800 films in total.")
    assert "show: 800." in problem and "film_count adds up to 1,000" in problem
    assert "highest 223" in problem and "highest minus lowest 45" in problem
    # The numbers the feedback offers must pass the next check.
    fixed = "1,000 films in total, 200 per rating on average, 45 between highest and lowest."
    assert check("Films per rating?", "SELECT ...", RATINGS, fixed) is None


def test_totals_use_every_row_and_skip_ids():
    rows = [{"customer_id": i, "payments": 2} for i in range(1, 501)]
    problem = check("q", "SELECT ...", rows, "They made 900 payments.")
    assert "payments adds up to 1,000" in problem and "customer_id" not in problem
    assert check("q", "SELECT ...", rows, "They made 1,000 payments.") is None


@pytest.mark.parametrize(
    ("answer", "bad"),
    [
        ("English is nearly 60% of all films.", []),  # 58.5 %
        ("English is 58.5% of all films.", []),
        ("English is 48.5% of all films.", ["48.5"]),
        ("The others have between 70-90 films each.", []),  # 72 to 90
        ("The gap between first and last is about 510 films.", []),  # 513
        ("There are about 1,100 films.", ["1,100"]),  # 1,000: too far off for "about"
        ("There are ~1,000 films.", []),
        ("The average is 166.67 films per language.", []),
        ("The average is 166 films per language.", []),  # cut off, not rounded
        ("The average is 168 films per language.", ["168"]),
    ],
)
def test_rounded_numbers_and_shares(answer, bad):
    counts = {"English": 585, "Mandarin": 90, "German": 87, "Italian": 87, "French": 79}
    rows = [{"language": k, "films": n} for k, n in {**counts, "Japanese": 72}.items()]
    assert unsupported_numbers(answer, rows) == bad


def test_the_other_rows_can_be_counted():
    rows = [{"store": f"s{i}", "revenue": None} for i in range(500)]
    assert unsupported_numbers("The other 498 stores have no revenue.", rows) == []
    assert unsupported_numbers("The other 480 stores have no revenue.", rows) == ["480"]


async def test_reflection_off_lets_the_answer_out(make_model, monkeypatch):
    monkeypatch.setattr(get_settings(), "reflection", "off")
    model = make_model(
        [tool_call("run_sql", {"sql": COUNT_G}, "c1"), AIMessage("There are 1,780 G films.")]
    )
    result = await ask(build_graph(), new_turn("How many G films?"), model)
    assert result["messages"][-1].text == "There are 1,780 G films."


async def test_critic_finds_what_checks_cannot(make_model, monkeypatch):
    monkeypatch.setattr(get_settings(), "reflection", "critic")
    model = make_model(
        [
            tool_call("run_sql", {"sql": COUNT_G + " AND length > 60"}, "c1"),
            AIMessage("There are 156 G films."),  # numbers fine; the filter is the problem
            AIMessage(json.dumps({"ok": False, "problem": "The length filter was not asked for."})),
            tool_call("run_sql", {"sql": COUNT_G}, "c2"),
            AIMessage("There are 178 G films."),
        ]
    )
    result = await ask(build_graph(), new_turn("How many G films?"), model)
    assert result["messages"][-1].text == "There are 178 G films."
    steps = [s["tool"] for s in sql_graph.tool_trace(result["messages"])]
    assert steps == ["run_sql", "reflect:critic", "run_sql"]


async def test_failed_review_escalates_to_the_bigger_model(make_model, monkeypatch):
    big = scripted(AIMessage("There are 178 G films."))
    monkeypatch.setattr(get_settings(), "escalation_model", "big")
    monkeypatch.setattr(sql_graph, "escalation_model", lambda: big)
    small = make_model(
        [tool_call("run_sql", {"sql": COUNT_G}, "c1"), AIMessage("There are 1,780 G films.")]
    )
    result = await ask(build_graph(), new_turn("How many G films?"), small)
    assert result["escalated"] and result["messages"][-1].text == "There are 178 G films."
    review = sql_graph.tool_trace(result["messages"])[-1]
    assert review["args"]["escalated_to"] == "big"


async def test_analyst_numbers_are_reviewed(make_model):
    model = make_model(
        [
            tool_call("run_sql", {"sql": CATEGORY_REVENUE}, "c1"),
            AIMessage("Sports earns the most."),
            AIMessage("Sports is 99,999.99 ahead of the rest."),  # made up
            AIMessage("Sports leads; categories are close together."),
            route("FINISH"),
        ]
    )
    graph = build_supervisor(InMemorySaver(), InMemoryStore())
    result = await ask(graph, supervisor_turn("Which categories earn most, and why?"), model)
    assert result["answer"] == "Sports leads; categories are close together."
    assert any(t["tool"] == "reflect:checks" for t in result["trace"])


async def test_analyst_that_stays_wrong_gets_a_note(make_model):
    model = make_model(
        [
            tool_call("run_sql", {"sql": CATEGORY_REVENUE}, "c1"),
            AIMessage("Sports earns the most."),
            AIMessage("Sports is 99,999.99 ahead."),
            AIMessage("Sports is 88,888.88 ahead."),
            route("FINISH"),
        ]
    )
    graph = build_supervisor(InMemorySaver(), InMemoryStore())
    result = await ask(graph, supervisor_turn("Which categories earn most, and why?"), model)
    assert "Please check: 88,888.88 could not be confirmed" in result["answer"]


# --- plan-and-execute ---------------------------------------------------------------------


def test_clean_plan():
    assert clean_plan(["a", " A ", "", "b", "c", "d", "e"], "q") == ["a", "b", "c", "d"]
    assert clean_plan([], "the question") == ["the question"]


def test_is_sql():
    assert is_sql("SELECT COUNT(*) FROM films") and is_sql("```sql\nselect a\nfrom b")
    assert is_sql("WITH x AS (SELECT 1) SELECT * FROM x") and is_sql("DELETE FROM films")
    assert not is_sql("Which films were rented most in 2025?")
    assert not is_sql("Delete all films rated G")


async def planned(graph, question, model, thread="t1"):
    return (await ask(graph, planner_turn(question), model, thread))["plan"]


async def test_one_step_plan_keeps_the_users_words(make_model):
    question = "How many active customers are there?"
    for step in ("SELECT COUNT(*) FROM customers WHERE is_active", "How many customers exist?"):
        model = make_model([AIMessage(json.dumps({"steps": [step]})), AIMessage("584.")])
        assert await planned(build_planner(InMemorySaver()), question, model) == [question]


async def test_sql_plan_is_retried_then_replaced_by_the_question(make_model):
    sql = json.dumps({"steps": ["SELECT 1 FROM films", "SELECT 2 FROM movies"]})
    good = ["Longest film?", "Shortest film?"]
    model = make_model(
        [AIMessage(sql), AIMessage(json.dumps({"steps": good}))] + [AIMessage("x")] * 3
    )
    assert await planned(build_planner(InMemorySaver()), "Longest and shortest?", model) == good
    model = make_model([AIMessage(sql), AIMessage(sql), AIMessage("x")])
    question = "Longest and shortest?"
    assert await planned(build_planner(InMemorySaver()), question, model) == [question]


async def test_follow_up_plan_may_rewrite_the_question(make_model):
    graph = build_planner(InMemorySaver())
    full = "How many films are rated PG?"
    model = make_model(
        [
            AIMessage(json.dumps({"steps": ["How many films are rated G?"]})),
            AIMessage("178."),
            AIMessage(json.dumps({"steps": [full]})),
            AIMessage("194."),
        ]
    )
    await planned(graph, "How many films are rated G?", model)
    assert await planned(graph, "And PG?", model) == [full]


class PerQuestion(ScriptedChatModel):
    """Replies from a script chosen by the conversation's first question.

    Parallel steps call the model concurrently, in no fixed order; one script per step keeps
    the test deterministic. A key contained in the question also matches (synthesis).
    """

    scripts: dict

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        first = next(m.text for m in messages if m.type == "human")
        key = first if first in self.scripts else next(k for k in self.scripts if k in first)
        return ChatResult(generations=[ChatGeneration(message=self.scripts[key].pop(0))])


async def test_planner_runs_steps_in_parallel_and_combines():
    g, pg = "How many films are rated G?", "How many films are rated PG?"
    model = PerQuestion(
        messages=iter([]),
        scripts={
            "G vs PG?": [
                AIMessage(json.dumps({"steps": [g, pg]})),  # plan
                AIMessage("178 G films and 194 PG films."),  # synthesize
            ],
            g: [tool_call("run_sql", {"sql": COUNT_G}, "a"), AIMessage("178.")],
            pg: [
                tool_call("run_sql", {"sql": COUNT_G.replace("'G'", "'PG'")}, "b"),
                AIMessage("194."),
            ],
        },
    )
    result = await ask(build_planner(InMemorySaver()), planner_turn("G vs PG?"), model)
    assert result["answer"] == "178 G films and 194 PG films."
    view = plan_view(result)
    assert [p["status"] for p in view] == ["completed", "completed"]
    assert all(p["sql"] for p in view)
    assert [t["tool"] for t in result["trace"]] == ["run_sql", "run_sql"]


async def test_planner_one_step_needs_no_synthesis_and_resets_per_turn(make_model):
    graph = build_planner(InMemorySaver())
    first = make_model(
        [
            AIMessage(json.dumps({"steps": ["a", "b"]})),
            AIMessage("A."),
            AIMessage("B."),
            AIMessage("Both."),
        ]
    )
    await ask(graph, planner_turn("a and b"), first)
    second = make_model([AIMessage("not a plan"), AIMessage("Hello!")])
    result = await ask(graph, planner_turn("hi"), second)
    assert result["plan"] == ["hi"] and len(result["steps"]) == 1
    assert result["answer"] == "Hello!"


# --- deep agent ---------------------------------------------------------------------------


async def test_deep_agent_plans_delegates_and_offloads_results(make_model):
    model = make_model(
        [
            tool_call(
                "write_todos", {"todos": [{"content": "Count", "status": "in_progress"}]}, "1"
            ),
            tool_call("task", {"description": "How many G films?", "subagent": "sql_analyst"}, "2"),
            tool_call("run_sql", {"sql": COUNT_G}, "s1"),  # inside the sub-agent
            AIMessage("There are 178 G films."),
            tool_call("read_file", {"path": "result_1.json"}, "3"),
            tool_call("write_todos", {"todos": [{"content": "Count", "status": "completed"}]}, "4"),
            AIMessage("178 films are rated G."),
        ]
    )
    graph = build_deep_agent(InMemorySaver())
    result = await ask(graph, deep_turn("How many G films?"), model)
    assert result["messages"][-1].text == "178 films are rated G."
    assert result["todos"] == [{"content": "Count", "status": "completed"}]
    assert json.loads(result["files"]["result_1.json"])["rows"] == [{"n": 178}]
    assert result["rows"] == [{"n": 178}] and "rating = 'G'" in result["sql"]
    tools = [t["tool"] for t in result["trace"]]
    assert tools == ["write_todos", "task:sql_analyst", "run_sql", "read_file", "write_todos"]
    # The sub-agent's tool chatter stays in its own context.
    assert not any(m.type == "tool" and m.name == "run_sql" for m in result["messages"])


async def test_deep_agent_files_survive_the_turn_but_per_turn_fields_reset(make_model):
    graph = build_deep_agent(InMemorySaver())
    first = make_model(
        [
            tool_call("task", {"description": "How many G films?", "subagent": "sql_analyst"}, "1"),
            tool_call("run_sql", {"sql": COUNT_G}, "s1"),
            AIMessage("178."),
            AIMessage("178 G films."),
        ]
    )
    await ask(graph, deep_turn("How many G films?"), first)
    second = make_model([tool_call("read_file", {"path": "missing.json"}, "1"), AIMessage("Done.")])
    result = await ask(graph, deep_turn("And now?"), second)
    assert "result_1.json" in result["files"]
    assert result["rows"] is None and result["trace"][0]["ok"] is False  # missing file


async def test_deep_agent_delegates_two_questions_in_one_step():
    """Parallel `task` calls: both results are kept, in their own files."""
    g, pg = "How many films are rated G?", "How many films are rated PG?"
    both = AIMessage(
        "",
        tool_calls=[
            {"name": "task", "args": {"description": q, "subagent": "sql_analyst"}, "id": i}
            for i, q in (("1", g), ("2", pg))
        ],
    )
    count_pg = COUNT_G.replace("'G'", "'PG'")
    model = PerQuestion(
        messages=iter([]),
        scripts={
            "G vs PG?": [both, AIMessage("178 G films and 194 PG films.")],
            g: [tool_call("run_sql", {"sql": COUNT_G}, "a"), AIMessage("178.")],
            pg: [tool_call("run_sql", {"sql": count_pg}, "b"), AIMessage("194.")],
        },
    )
    result = await ask(build_deep_agent(InMemorySaver()), deep_turn("G vs PG?"), model)
    assert result["messages"][-1].text == "178 G films and 194 PG films."
    saved = {name: json.loads(content)["rows"] for name, content in result["files"].items()}
    assert saved == {"result_1.json": [{"n": 178}], "result_2.json": [{"n": 194}]}
    # The table and its SQL belong together: both are the last call's.
    assert result["rows"] == [{"n": 194}] and "'PG'" in result["sql"]
    tools = [t["tool"] for t in result["trace"]]
    assert tools == ["task:sql_analyst", "run_sql", "task:sql_analyst", "run_sql"]


def test_result_files_are_never_overwritten():
    """A parallel call without rows leaves a gap; the next file goes after the highest number."""
    calls = [{"name": "task", "args": {}, "id": i} for i in ("a", "b")]
    state = {
        "files": {"result_2.json": "", "note.md": ""},
        "messages": [AIMessage("", tool_calls=calls)],
    }
    assert [result_file(state, i) for i in ("a", "b")] == ["result_3.json", "result_4.json"]


async def test_deep_agent_answer_is_checked(make_model):
    ask_analyst = tool_call("task", {"description": "Revenue?", "subagent": "sql_analyst"}, "1")
    run = tool_call("run_sql", {"sql": CATEGORY_REVENUE}, "s1")
    wrong = "The top category earns 77,777 more than the last."

    graph = build_deep_agent(InMemorySaver())
    model = make_model(
        [ask_analyst, run, AIMessage("Done."), AIMessage(wrong), AIMessage("They are close.")]
    )
    result = await ask(graph, deep_turn("Revenue per category?"), model)
    assert result["messages"][-1].text == "They are close."
    tools = [t["tool"] for t in result["trace"]]
    assert tools == ["task:sql_analyst", "lookup_glossary", "run_sql", "reflect:checks"]
    assert "adds up to" in result["trace"][-1]["args"]["problem"]

    model = make_model([ask_analyst, run, AIMessage("Done."), AIMessage(wrong), AIMessage(wrong)])
    result = await ask(graph, deep_turn("Revenue per category?"), model, "t2")
    assert "Please check: 77,777 could not be confirmed" in result["messages"][-1].text


async def test_planner_synthesis_is_checked():
    g, pg = "How many films are rated G?", "How many films are rated PG?"
    model = PerQuestion(
        messages=iter([]),
        scripts={
            "G and PG together?": [
                AIMessage(json.dumps({"steps": [g, pg]})),
                AIMessage("178 and 194, so 400 in total."),
                AIMessage("178 and 194, so 372 in total."),
            ],
            g: [tool_call("run_sql", {"sql": COUNT_G}, "a"), AIMessage("178.")],
            pg: [
                tool_call("run_sql", {"sql": COUNT_G.replace("'G'", "'PG'")}, "b"),
                AIMessage("194."),
            ],
        },
    )
    result = await ask(build_planner(InMemorySaver()), planner_turn("G and PG together?"), model)
    assert result["answer"] == "178 and 194, so 372 in total."
    assert result["trace"][-1]["tool"] == "reflect:checks"


# --- caching ------------------------------------------------------------------------------


def test_literals_catch_what_embeddings_miss():
    assert same_literals("How many films are rated PG-13?", "How many PG-13 films are there?")
    assert not same_literals("Total revenue in 2024", "Total revenue in 2025")
    assert not same_literals("Top 5 actors by films", "Top 10 actors by films")
    assert not same_literals("Customers in Germany", "Customers in France")
    assert literals("Which film is called 'ACE GOLDFINGER'?") >= {"ace goldfinger"}


def test_cache_hit_needs_score_and_literals(monkeypatch):
    example = {"question": "Total revenue in 2024", "sql": "SELECT 1", "score": 0.97}
    assert cache_hit("What was the total revenue in 2024?", [example]) == example
    assert cache_hit("Total revenue in 2025", [example]) is None  # different year
    assert cache_hit("Total revenue in 2024", [example | {"score": 0.7}]) is None
    monkeypatch.setattr(get_settings(), "sql_cache_min_score", 2.0)  # off
    assert cache_hit("Total revenue in 2024", [example]) is None


class SameVector(Embeddings):
    """Embeddings where every text gets the same vector: every search scores 1.0."""

    def embed_documents(self, texts):
        return [[1.0, 0.0] for _ in texts]

    def embed_query(self, text):
        return [1.0, 0.0]


async def test_sql_cache_hit_skips_the_tool_loop(make_model):
    store = InMemoryStore(index={"dims": 2, "embed": SameVector(), "fields": ["question"]})
    await store.aput(EXAMPLES_NS, "g", {"question": "How many G films are there?", "sql": COUNT_G})
    model = make_model([AIMessage("There are 178 G films.")])  # one model call in total
    graph = build_graph(InMemorySaver(), store)
    result = await ask(graph, new_turn("How many G films are there?"), model)
    assert result["messages"][-1].text == "There are 178 G films."
    assert result["rows"] == [{"n": 178}]
    steps = sql_graph.tool_trace(result["messages"])
    assert [s["tool"] for s in steps] == ["sql_cache", "run_sql"]


async def test_sql_cache_ignores_a_different_literal(make_model):
    store = InMemoryStore(index={"dims": 2, "embed": SameVector(), "fields": ["question"]})
    await store.aput(EXAMPLES_NS, "g", {"question": "How many G films are there?", "sql": COUNT_G})
    model = make_model(
        [
            tool_call("run_sql", {"sql": COUNT_G.replace("'G'", "'PG'")}, "c1"),
            AIMessage("Counted."),
        ]
    )
    result = await ask(build_graph(InMemorySaver(), store), new_turn("How many PG films?"), model)
    assert "sql_cache" not in [s["tool"] for s in sql_graph.tool_trace(result["messages"])]


def test_sqlite_llm_cache_replays_a_model_call(tmp_path):
    cache = SQLiteLLMCache(tmp_path / "llm.sqlite")
    set_llm_cache(cache)
    try:
        model = scripted(AIMessage("first"), AIMessage("second"))
        assert model.invoke([HumanMessage("hi")]).text == "first"
        assert model.invoke([HumanMessage("hi")]).text == "first"  # from the cache
        assert model.invoke([HumanMessage("other")]).text == "second"
        assert (cache.hits, cache.misses) == (1, 2)
    finally:
        set_llm_cache(None)


def test_contains_match_ignores_thousands_separators():
    gold = [{"rentals": 9092}]
    assert contains_match("There were 9,092 rentals.", None, gold)


# --- API ----------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["planner", "deep"])
def test_chat_api_serves_the_new_designs(mode, make_model, monkeypatch):
    from fastapi.testclient import TestClient

    from app import main

    script = {
        "planner": [AIMessage(json.dumps({"steps": ["How many G films?"]})), AIMessage("Hi.")],
        "deep": [
            tool_call(
                "write_todos", {"todos": [{"content": "Say hi", "status": "completed"}]}, "1"
            ),
            AIMessage("Hi."),
        ],
    }[mode]
    model = make_model(script)
    monkeypatch.setattr(main, "get_chat_model", lambda _id: model)
    if hasattr(main.app.state, "graph"):
        del main.app.state.graph
    # No lifespan: the app falls back to in-memory state and builds every design.
    body = TestClient(main.app).post("/chat", json={"query": "How many G films?", "mode": mode})
    body = body.json()
    assert body["query"] == "Hi." and body["mode"] == mode
    assert body["plan"][0]["status"] == "completed"


def test_number_check_knows_totals_and_the_real_row_count():
    rows = [{"language": "English", "films": 1000}, {"language": "German", "films": 0}]
    assert unsupported_numbers("1,000 films in all.", rows) == []
    many = [{"store": i, "n": 0} for i in range(500)]
    assert (
        check("Customers per store?", "SELECT ...", many, "The query returned 500 stores.") is None
    )
