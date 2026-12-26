"""Phase 7: eval scoring, the runner, schema retrieval and tracing helpers."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from app.agent.graph import make_retrieve_schema
from app.agent.schema_index import BM25, SchemaIndex, TableDoc, rrf, table_docs, tokenize
from app.config import get_settings
from app.evals.cases import BIRD_FILE, Case, load_bird, load_golden
from app.evals.runner import build_graphs, diff, run_case, summarize
from app.evals.scoring import (
    contains_match,
    norm,
    relaxed_match,
    strict_match,
    trajectory_checks,
)
from app.tracing import in_current_run, setup_tracing
from tests.conftest import tool_call

# --- scoring ------------------------------------------------------------------------------


def test_norm_makes_equivalent_values_equal():
    assert norm(Decimal(223)) == norm(223.0) == 223
    assert norm(Decimal("3.05185567")) == 3.0519
    assert norm(datetime(2025, 1, 1, tzinfo=UTC)) == norm(date(2025, 1, 1))
    assert norm("2025-01-01T00:00:00+00:00") == "2025-01-01"
    assert norm("  Action ") == "Action"


def test_strict_match_is_order_insensitive_set_equality():
    gold = [{"name": "A", "n": 1}, {"name": "B", "n": 2}]
    assert strict_match([{"x": "B", "y": 2}, {"x": "A", "y": 1}], gold)  # names don't matter
    assert not strict_match([{"x": "A", "y": 1}], gold)
    assert not strict_match([{"n": 1, "name": "A"}, {"n": 2, "name": "B"}], gold)  # col order
    assert not strict_match(None, gold)


def test_relaxed_match_accepts_extra_and_reordered_columns():
    gold = [{"first": "GINA", "last": "DEGENERES"}]
    pred = [{"films": 42, "last_name": "DEGENERES", "first_name": "GINA"}]
    assert not strict_match(pred, gold)
    assert relaxed_match(pred, gold)
    assert not relaxed_match([{"films": 42, "last_name": "TORN", "first": "GINA"}], gold)


def test_relaxed_match_rounds_to_two_decimals():
    assert relaxed_match([{"avg": 5.12}], [{"avg": Decimal("5.11736969")}])
    assert not relaxed_match([{"avg": 5.2}], [{"avg": Decimal("5.11736969")}])


def test_contains_match_finds_gold_values_in_the_answer():
    gold = [{"first_name": "KARL", "last_name": "SEAL"}]
    assert contains_match("Our top customer is Karl Seal ($358.12).", None, gold)
    assert not contains_match("Our top customer is Eleanor Hunt.", None, gold)


def test_trajectory_checks():
    run = {
        "trace": [{"tool": "find_values", "ok": True}, {"tool": "run_sql", "ok": True}],
        "route": ["sql_agent", "viz"],
        "chart": {"chart_type": "bar"},
        "rows": [{"n": 1}],
        "llm_calls": 4,
    }
    expect = {
        "tools_include": ["find_values"],
        "tools_exclude": ["ask_user"],
        "route_include": ["viz"],
        "chart": True,
        "max_llm_calls": 3,
    }
    assert trajectory_checks(expect, run) == {
        "used:find_values": True,
        "avoided:ask_user": True,
        "route:viz": True,
        "chart": True,
        "max_llm_calls": False,
    }
    assert trajectory_checks({"no_sql": True}, run) == {"no_sql": False}


# --- cases --------------------------------------------------------------------------------


def test_golden_set_is_well_formed():
    cases = load_golden("pagila")
    assert len(cases) >= 25
    for c in cases:
        assert c.gold_sql or c.expect, f"{c.id} checks nothing"
        assert c.target in ("sql", "supervisor")


@pytest.mark.skipif(not BIRD_FILE.exists(), reason="BIRD Mini-Dev not downloaded")
def test_bird_sample_is_reproducible_and_includes_the_hint():
    a, b = load_bird(limit=10, seed=3), load_bird(limit=10, seed=3)
    assert [c.id for c in a] == [c.id for c in b]
    assert len(load_bird(db="formula_1")) == 66
    assert any("\nHint: " in c.question for c in a)


# --- runner -------------------------------------------------------------------------------


async def test_run_case_scores_a_correct_run(make_model):
    case = Case(
        id="pg13",
        question="How many films are rated PG-13?",
        gold_sql="SELECT COUNT(*) FROM film WHERE rating = 'PG-13'",
        expect={"tools_include": ["run_sql"]},
    )
    model = make_model(
        [
            tool_call(
                "run_sql", {"sql": "SELECT COUNT(*) AS n FROM film WHERE rating='PG-13'"}, "c1"
            ),
            AIMessage("There are 223 PG-13 films."),
        ]
    )
    r = await run_case(case, build_graphs(), model, run_id="t")
    assert r["passed"] and r["ex"] and r["ex_relaxed"]
    assert r["checks"] == {"used:run_sql": True}
    assert r["llm_calls"] == 2
    assert r["answer"] == "There are 223 PG-13 films."


async def test_run_case_fails_on_wrong_result(make_model):
    case = Case(id="g", question="How many G films?", gold_sql="SELECT 178")
    model = make_model(
        [
            tool_call("run_sql", {"sql": "SELECT COUNT(*) FROM film"}, "c1"),
            AIMessage("There are 1000 films."),
        ]
    )
    r = await run_case(case, build_graphs(), model, run_id="t")
    assert not r["passed"] and r["ex"] is False
    assert r["sql"].startswith("SELECT COUNT(*) FROM film")


def test_summarize_and_diff():
    base = {"checks": {}, "judge": None, "tags": ["x"], "error": None, "gold_error": None}
    base |= {"secs": 1.0, "llm_calls": 2, "tokens_in": 10, "tokens_out": 5, "tool_calls": 2}
    a = base | {"id": "a", "passed": True, "ex": True, "ex_relaxed": True, "tool_errors": 0}
    b = base | {"id": "b", "passed": False, "ex": False, "ex_relaxed": False, "tool_errors": 1}
    s = summarize([a, b])
    assert s["passed_pct"] == 50.0 and s["ex_pct"] == 50.0 and s["tool_error_pct"] == 25.0
    assert s["by_tag"] == {"x": 50.0}
    assert diff([a, b], [a | {"passed": False}, b | {"passed": True}]) == {
        "regressed": ["a"],
        "fixed": ["b"],
        "only_in_current": [],
    }


# --- schema retrieval ---------------------------------------------------------------------

DOCS = table_docs(
    [
        {"table": "drivers", "description": "[formula_1] drivers", "columns": [
            {"name": "forename", "description": "first name"},
            {"name": "nationality", "description": None}]},
        {"table": "laptimes", "description": "[formula_1] lap times", "columns": [
            {"name": "milliseconds", "description": "lap time in ms"}]},
        {"table": "superhero", "description": "[superhero] heroes", "columns": [
            {"name": "superhero_name", "description": "name of the hero"}]},
    ]
)  # fmt: skip


def test_tokenize_splits_snake_case():
    assert tokenize("driver_standings.Points") == ["driver", "standings", "points"]


def test_bm25_ranks_the_matching_table_first():
    scores = BM25([tokenize(d.text) for d in DOCS]).scores(tokenize("fastest lap time"))
    assert max(range(3), key=scores.__getitem__) == 1
    assert scores[2] == 0


def test_rrf_rewards_agreement():
    assert rrf([0, 1, 2], [1, 0, 2])[:2] in ([0, 1], [1, 0])
    assert rrf([0, 1], [1, 2], [1])[0] == 1


class FakeEmbeddings:
    """'Semantic' = shares a word with a tiny synonym list, so 'racer' finds drivers."""

    VOCAB = ("driver racer", "lap", "hero")

    def _vec(self, text):
        return [float(any(w in text.lower() for w in v.split())) + 0.01 for v in self.VOCAB]

    def embed_documents(self, texts):
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        return self._vec(text)


def test_hybrid_search_finds_synonyms_that_bm25_misses():
    index = SchemaIndex(DOCS, FakeEmbeddings())
    assert index.search("which racer is from Brazil", k=1, mode="lexical") == []
    assert index.search("which racer is from Brazil", k=1, mode="hybrid")[0].table == "drivers"


def test_search_falls_back_to_bm25_when_embeddings_fail():
    class Broken:
        def embed_documents(self, texts):
            raise ConnectionError("ollama down")

    index = SchemaIndex(DOCS, Broken())
    assert index.search("lap time", k=1)[0].table == "laptimes"
    assert index.embeddings is None  # don't retry a dead server on every question


def _search_tool(text):
    @tool
    def search_tables(query: str) -> str:
        """test"""
        if text is None:
            raise RuntimeError("down")
        return text

    return search_tables


@pytest.mark.parametrize(
    ("tool_output", "expected"),
    [
        ("Most relevant of 75 tables for this question:\n- drivers", "drivers"),
        ("Most relevant of 15 tables for this question:\n- film", ""),  # small: no hint
        (None, ""),  # retrieval broke: carry on without it
    ],
)
async def test_retrieve_schema_node(tool_output, expected):
    node = make_retrieve_schema(_search_tool(tool_output))
    out = await node({"question": "q"})
    assert (expected in out["schema_hint"]) if expected else out["schema_hint"] == ""


async def test_retrieve_schema_node_stops_searching_a_small_schema():
    calls = []

    @tool
    def search_tables(query: str) -> str:
        """test"""
        calls.append(query)
        return "Most relevant of 15 tables for this question:\n- film"

    node = make_retrieve_schema(search_tables)
    await node({"question": "a"})
    await node({"question": "b"})
    assert calls == ["a"]


async def test_retrieve_schema_node_respects_off(monkeypatch):
    monkeypatch.setattr(get_settings(), "schema_retrieval", "off")
    node = make_retrieve_schema(_search_tool("Most relevant of 75 tables"))
    assert await node({"question": "q"}) == {"schema_hint": ""}


def test_search_tables_tool_on_pagila(monkeypatch):
    from app.agent import tools

    monkeypatch.setattr(get_settings(), "schema_retrieval", "lexical")
    monkeypatch.setattr(
        tools, "_schema_index", lambda: SchemaIndex(table_docs(tools._catalogue()), None)
    )
    out = tools.search_tables.invoke({"query": "payment amount revenue"})
    assert out.startswith(f"Most relevant of {len(tools._schema())} tables")
    assert "- payment:" in out.splitlines()[1]


def test_table_doc_text_includes_column_comments():
    doc = DOCS[0]
    assert isinstance(doc, TableDoc)
    assert "forename (first name)" in doc.text and "nationality" in doc.text


# --- tracing ------------------------------------------------------------------------------


def test_tracing_is_off_without_endpoint():
    assert get_settings().tracing_endpoint == "" or pytest.skip("TRACING_ENDPOINT set")
    assert setup_tracing("test") is False
    with in_current_run():  # a no-op, not an error
        pass
