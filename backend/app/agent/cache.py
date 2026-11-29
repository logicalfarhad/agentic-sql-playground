"""Phase 8: caching - three caches at three levels, each with its own risk.

1. LLM response cache (exact match). Same prompt + same model settings -> the stored
   response, no model call. Every chat model consults the global cache set here. With
   temperature 0 the agent is (nearly) deterministic, so an eval rerun after changing only
   the scoring, or a replayed demo, costs nothing. Risk: a cached answer hides changes -
   a new model version or a changed tool *output* (the prompt includes earlier tool
   results, so changed data does produce a new key; a changed tool *description* too).
   Off by default; the eval CLI turns it on with --cache.

2. Node cache (LangGraph `CachePolicy`): a graph node's output keyed by its input. Used for
   `retrieve_schema`: the same question searches the schema once (an embedding call plus
   an MCP round trip saved). Safe because the schema doesn't change while the app runs.

3. Semantic SQL cache. A *new* question that means the same as a verified one (a thumbs-up
   example in long-term memory) reuses its SQL: the harness runs the cached query directly
   and the model only phrases the answer - one model call instead of five. Two rules make
   it safe:
     * cache the SQL, never the answer: the query runs again, so the numbers are current;
     * embeddings can't tell "revenue in 2024" from "revenue in 2025" (similarity ~0.98),
       so a hit also needs the same literals - numbers, quoted strings and capitalised
       names - in both questions. Otherwise it is only a few-shot example (Phase 2).
"""

import re
import sqlite3
import threading
import warnings
from pathlib import Path

from langchain_core.caches import BaseCache
from langchain_core.globals import set_llm_cache
from langchain_core.load import dumps, loads
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, Generation

from app.config import get_settings

# Only what a model returns may come back out of the cache file (deserialisation allowlist).
_CACHED_TYPES = [Generation, ChatGeneration, ChatGenerationChunk, AIMessage, AIMessageChunk]


class SQLiteLLMCache(BaseCache):
    """A persistent exact-match LLM cache in one SQLite file (no extra dependency)."""

    def __init__(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS llm_cache (prompt TEXT, llm TEXT, response TEXT, "
                "PRIMARY KEY (prompt, llm))"
            )
            self._db.commit()
        self.hits = self.misses = 0

    def lookup(self, prompt: str, llm_string: str):
        with self._lock:
            row = self._db.execute(
                "SELECT response FROM llm_cache WHERE prompt = ? AND llm = ?", (prompt, llm_string)
            ).fetchone()
        if row is None:
            self.misses += 1
            return None
        self.hits += 1
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # `loads` is marked beta
            return loads(row[0], allowed_objects=_CACHED_TYPES)

    def update(self, prompt: str, llm_string: str, return_val) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO llm_cache VALUES (?, ?, ?)",
                (prompt, llm_string, dumps(list(return_val))),
            )
            self._db.commit()

    def clear(self, **kwargs) -> None:
        with self._lock:
            self._db.execute("DELETE FROM llm_cache")
            self._db.commit()


def configure_llm_cache(mode: str | None = None) -> BaseCache | None:
    """Install the global LLM cache from settings (or `mode`). Returns it, or None if off."""
    s = get_settings()
    mode = mode or s.llm_cache
    if mode == "off":
        set_llm_cache(None)
        return None
    if mode == "memory":
        from langchain_core.caches import InMemoryCache

        cache = InMemoryCache()
    else:
        cache = SQLiteLLMCache(s.llm_cache_path)
    set_llm_cache(cache)
    return cache


# --------------------------------------------------------------------- semantic SQL cache

_LITERAL = re.compile(
    r"""\d+(?:[.,]\d+)?          # numbers: years, amounts, top-N
      | '[^']+' | "[^"]+"        # quoted values
      | \b[A-ZÄÖÜ][\w-]+          # capitalised words: names, places, genres
    """,
    re.VERBOSE,
)
# Capitalised only because they start a sentence or are generic question words.
_COMMON = {
    "how", "what", "which", "who", "when", "where", "why", "show", "list", "give", "top",
    "the", "and", "per", "in", "of", "is", "are", "do", "does", "wie", "was", "welche",
    "welcher", "wer", "wann", "wo", "zeige", "liste", "gib", "die", "der", "das",
}  # fmt: skip


_SENTENCE_START = re.compile(r"(?:^|[.?!:]\s+)$")


def literals(question: str) -> set[str]:
    """The parts of a question an embedding is blind to: numbers, quoted values, names.

    A capitalised word only counts when it is not the first word of a sentence ("Total
    revenue in 2024" and "What was the total revenue in 2024?" have the same literals).
    """
    found = set()
    for m in _LITERAL.finditer(question):
        text = m.group(0)
        if text[0].isupper() and _SENTENCE_START.search(question[: m.start()]):
            continue
        found.add(text.strip("'\"").lower().replace(",", "."))
    return found - _COMMON


def same_literals(a: str, b: str) -> bool:
    return literals(a) == literals(b)


def cache_hit(question: str, examples: list[dict]) -> dict | None:
    """The verified example whose SQL can answer `question` directly, if any.

    `examples` are recalled from long-term memory with their similarity `score`.
    """
    threshold = get_settings().sql_cache_min_score
    if threshold <= 0 or threshold > 1:
        return None
    for e in examples:
        score = e.get("score")
        if score is not None and score >= threshold and same_literals(question, e["question"]):
            return e
    return None
