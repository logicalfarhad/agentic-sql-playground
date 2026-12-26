"""Phase 2: threads (short-term memory), the store (long-term memory) and value linking."""

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app import main
from app.agent import graph as graph_module
from app.agent.context import AgentContext
from app.agent.graph import _history, build_graph, new_turn
from app.agent.tools import find_values
from tests.conftest import tool_call, via_sql


def _client(monkeypatch, make_model, script):
    model = make_model(script)
    monkeypatch.setattr(main, "get_chat_model", lambda _id: model)
    if hasattr(main.app.state, "graph"):  # fresh in-memory graph per test
        del main.app.state.graph
    return TestClient(main.app)


def test_thread_keeps_conversation_across_requests(make_model, monkeypatch):
    client = _client(
        monkeypatch,
        make_model,
        [
            *via_sql(
                tool_call("run_sql", {"sql": "SELECT COUNT(*) AS n FROM category"}, "c1"),
                AIMessage("There are 16 categories."),
            ),
            *via_sql(
                tool_call("run_sql", {"sql": "SELECT COUNT(*) AS n FROM language"}, "c2"),
                AIMessage("And 6 languages."),
            ),
        ],
    )
    first = client.post("/chat", json={"query": "How many categories?"}).json()
    second = client.post(
        "/chat", json={"query": "And languages?", "thread_id": first["thread_id"]}
    ).json()

    assert second["thread_id"] == first["thread_id"]
    assert second["queryResult"] == [{"n": 6}]
    assert len(second["trace"]) == 1  # only this turn's tool calls

    snapshot = main.app.state.graph.get_state({"configurable": {"thread_id": first["thread_id"]}})
    humans = [m.text for m in snapshot.values["messages"] if m.type == "human"]
    assert humans == ["How many categories?", "And languages?"]


def test_thumbs_up_turns_answer_into_few_shot_example(make_model, monkeypatch):
    client = _client(
        monkeypatch,
        make_model,
        via_sql(
            tool_call("run_sql", {"sql": "SELECT COUNT(*) AS n FROM film"}, "c1"),
            AIMessage("There are 1000 films."),
        ),
    )
    chat = client.post("/chat", json={"query": "How many films exist?", "user_id": "u1"}).json()
    r = client.post("/feedback", json={"thread_id": chat["thread_id"], "user_id": "u1"})
    assert r.status_code == 200

    examples = client.get("/memories/u1").json()["examples"]
    assert {"question": "How many films exist?", "source": "user:u1"} in examples


def test_feedback_rewrites_follow_up_into_standalone_question(make_model, monkeypatch):
    client = _client(
        monkeypatch,
        make_model,
        [
            *via_sql(
                tool_call("run_sql", {"sql": "SELECT COUNT(*) AS n FROM film"}, "c1"),
                AIMessage("1000 films."),
            ),
            *via_sql(
                tool_call(
                    "run_sql", {"sql": "SELECT COUNT(*) AS n FROM film WHERE rating = 'G'"}, "c2"
                ),
                AIMessage("178 of them."),
            ),
            AIMessage("How many films are rated G?"),  # the condensation call
        ],
    )
    first = client.post("/chat", json={"query": "How many films?", "user_id": "u3"}).json()
    client.post("/chat", json={"query": "and rated G?", "thread_id": first["thread_id"]})
    saved = client.post("/feedback", json={"thread_id": first["thread_id"], "user_id": "u3"})
    assert saved.json()["question"] == "How many films are rated G?"


def test_feedback_without_sql_is_rejected(make_model, monkeypatch):
    client = _client(monkeypatch, make_model, via_sql(AIMessage("Hello!")))
    chat = client.post("/chat", json={"query": "hi"}).json()
    assert client.post("/feedback", json={"thread_id": chat["thread_id"]}).status_code == 404


async def test_remember_tool_writes_user_fact_that_later_turns_see(make_model, monkeypatch):
    fact = "Reports revenue in EUR"
    client = _client(
        monkeypatch,
        make_model,
        via_sql(tool_call("remember", {"fact": fact}, "c1"), AIMessage("Noted.")),
    )
    client.post("/chat", json={"query": "Always report revenue in EUR", "user_id": "u2"})
    assert client.get("/memories/u2").json()["facts"] == [fact]
    assert client.get("/memories/someone-else").json()["facts"] == []

    # A *new* conversation of the same user recalls the fact (into the system prompt).
    sql_graph = build_graph(store=main.app.state.graph.store)
    result = await sql_graph.ainvoke(
        new_turn("hello again"),
        context=AgentContext(model=make_model([AIMessage("Hi!")]), user_id="u2"),
    )
    assert result["user_facts"] == [fact]


def test_history_is_trimmed_to_token_budget(monkeypatch):
    monkeypatch.setattr(graph_module.get_settings(), "max_history_tokens", 200)
    old_turns = []
    for i in range(20):
        old_turns += [
            HumanMessage(f"question {i} " + "padding " * 20),
            AIMessage("", tool_calls=[{"name": "list_tables", "args": {}, "id": f"t{i}"}]),
            ToolMessage("tables " * 20, tool_call_id=f"t{i}", name="list_tables"),
            AIMessage(f"answer {i}"),
        ]
    kept = _history({"messages": [*old_turns, HumanMessage("latest question")]})
    assert kept[-1].text == "latest question"
    assert kept[0].type == "human"  # never starts with an orphaned tool result
    assert len(kept) < len(old_turns) / 4


def test_find_values_links_misspelled_names():
    assert '"Germany"' in find_values.invoke({"text": "germny"})
    assert '"Sci-Fi"' in find_values.invoke({"text": "scifi"})
    assert "No close match" in find_values.invoke({"text": "zzzzqqq"})


def test_history_keeps_current_turn_even_when_it_alone_is_over_budget(monkeypatch):
    monkeypatch.setattr(graph_module.get_settings(), "max_history_tokens", 500)
    msgs = [HumanMessage("old question"), AIMessage("old answer"), HumanMessage("current question")]
    for i in range(8):
        msgs += [
            AIMessage("", tool_calls=[{"name": "describe_table", "args": {}, "id": f"t{i}"}]),
            ToolMessage("x" * 4000, tool_call_id=f"t{i}", name="describe_table"),
        ]
    kept = _history({"messages": msgs})
    assert kept[0].text == "current question"
    assert len(kept) == 17  # the whole current turn; earlier turns dropped


def test_history_ignores_harness_nudge_as_turn_start():
    msgs = [
        HumanMessage("the question"),
        AIMessage("```sql\nSELECT 1\n```"),
        HumanMessage("You wrote SQL but did not execute it.", name=graph_module.HARNESS),
    ]
    assert _history({"messages": msgs})[0].text == "the question"


def test_feedback_on_older_answer_saves_that_answer(make_model, monkeypatch):
    client = _client(
        monkeypatch,
        make_model,
        [
            *via_sql(
                tool_call("run_sql", {"sql": "SELECT COUNT(*) AS n FROM film"}, "c1"),
                AIMessage("1000 films."),
            ),
            *via_sql(
                tool_call("run_sql", {"sql": "SELECT COUNT(*) AS n FROM actor"}, "c2"),
                AIMessage("200 actors."),
            ),
        ],
    )
    first = client.post("/chat", json={"query": "How many films?", "user_id": "u4"}).json()
    client.post(
        "/chat",
        json={"query": "How many actors?", "thread_id": first["thread_id"], "user_id": "u4"},
    )
    saved = client.post(
        "/feedback",
        json={
            "thread_id": first["thread_id"],
            "checkpoint_id": first["checkpoint_id"],
            "user_id": "u4",
        },
    ).json()
    assert saved["question"] == "How many films?"  # single question -> no condensation call
    store = main.app.state.graph.store
    item = store.get(("users", "u4", "examples"), saved["key"])
    assert "film" in item.value["sql"]


def test_learned_examples_are_private_to_the_user(make_model, monkeypatch):
    client = _client(
        monkeypatch,
        make_model,
        via_sql(
            tool_call("run_sql", {"sql": "SELECT COUNT(*) AS n FROM film"}, "c1"),
            AIMessage("1000 films."),
        ),
    )
    chat = client.post("/chat", json={"query": "Count the films", "user_id": "alice"}).json()
    client.post("/feedback", json={"thread_id": chat["thread_id"], "user_id": "alice"})
    alice = [e["question"] for e in client.get("/memories/alice").json()["examples"]]
    bob = [e["question"] for e in client.get("/memories/bob").json()["examples"]]
    assert "Count the films" in alice
    assert "Count the films" not in bob


async def test_seeding_does_not_overwrite_non_seed_examples():
    from langgraph.store.memory import InMemoryStore

    from app.agent.memory import EXAMPLES_NS, example_key, seed_examples

    store = InMemoryStore()
    key = example_key("Where are our customers?")
    await store.aput(
        EXAMPLES_NS, key, {"question": "Where are our customers?", "sql": "X", "source": "user:a"}
    )
    await seed_examples(store)
    assert (await store.aget(EXAMPLES_NS, key)).value["sql"] == "X"


def test_rejects_user_ids_that_break_store_namespaces(make_model, monkeypatch):
    client = _client(monkeypatch, make_model, via_sql(AIMessage("hi")))
    assert (
        client.post("/chat", json={"query": "hi", "user_id": "jane.doe@corp.com"}).status_code
        == 422
    )
    assert client.get("/memories/jane.doe").status_code == 422


def test_tools_return_db_errors_instead_of_raising(monkeypatch):
    from psycopg_pool import PoolTimeout

    from app.agent import tools

    def boom(*_a, **_k):
        raise PoolTimeout("couldn't get a connection after 5.00 sec")

    monkeypatch.setattr(tools, "run_readonly", boom)
    assert tools.find_values.invoke({"text": "germany"}).startswith("ERROR (database busy)")
    assert "ERROR (database busy)" in tools.describe_table.invoke({"tables": ["film"]})
