"""Agent memory, persisted in the `agent` database (Postgres + pgvector).

Two kinds of memory, two LangGraph components:

* Short-term memory = the **checkpointer** (`AsyncPostgresSaver`). After every node, the
  graph state of a *thread* is saved. Calling the graph again with the same `thread_id`
  continues the conversation; it is also what makes interrupts and time travel possible
  (Phase 4).

* Long-term memory = the **store** (`AsyncPostgresStore`). A namespaced key-value store
  shared *across* threads, with optional vector search (pgvector). We keep:
    - ("sql_examples",)           episodic memory shared by everyone: curated question -> SQL
                                  pairs, searched by similarity, used as few-shot examples
    - ("users", <user_id>, "examples")  the same, but verified by this user with a thumbs-up.
                                  Per-user so one user's mistake can't mislead everyone else
                                  (promoting to the shared set would need a review step)
    - ("users", <user_id>, "facts")  semantic memory: facts/preferences a user asked the
                                  agent to remember
"""

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path

import yaml
from langchain.embeddings import init_embeddings
from langchain_core.language_models import BaseChatModel
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.store.base import BaseStore
from langgraph.store.postgres.aio import AsyncPostgresStore
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.config import Settings

log = logging.getLogger(__name__)

EXAMPLES_NS = ("sql_examples",)
_SEED_EXAMPLES = Path(__file__).parent / "semantic" / "examples.yaml"


# Store namespace labels must not contain "." - user ids are validated against this.
USER_ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"


def facts_ns(user_id: str) -> tuple[str, ...]:
    return ("users", user_id, "facts")


def user_examples_ns(user_id: str) -> tuple[str, ...]:
    return ("users", user_id, "examples")


def example_key(question: str) -> str:
    return hashlib.sha1(question.strip().lower().encode()).hexdigest()[:16]


@dataclass
class Memory:
    pool: AsyncConnectionPool
    checkpointer: AsyncPostgresSaver
    store: AsyncPostgresStore
    semantic_search: bool
    notice: str | None = None  # why vector search is off, shown by /health

    async def close(self) -> None:
        await self.pool.close()


async def _embedding_index(settings: Settings) -> tuple[dict | None, str | None]:
    """Vector index config for the store (or None) and, if None, the reason."""
    kwargs = {}
    if settings.embedding_model.startswith("ollama:"):
        kwargs["base_url"] = settings.ollama_base_url
    try:
        embeddings = init_embeddings(settings.embedding_model, **kwargs)
        dims = len(await embeddings.aembed_query("ping"))
    except Exception as e:  # noqa: BLE001 - degrade gracefully, memory still works
        log.warning(
            "Embedding model %s unavailable (%s); long-term memory falls back to recency.",
            settings.embedding_model,
            e,
        )
        return None, f"embedding model {settings.embedding_model} unavailable"
    return {"dims": dims, "embed": embeddings, "fields": ["question"]}, None


async def _existing_vector_dims(pool: AsyncConnectionPool) -> int | None:
    """Dimensions of the store's existing vector column (pgvector keeps them in atttypmod)."""
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT atttypmod AS dims FROM pg_attribute "
            "WHERE attrelid = to_regclass('store_vectors') AND attname = 'embedding'"
        )
        row = await cur.fetchone()
    return row["dims"] if row and row["dims"] > 0 else None


async def open_memory(settings: Settings) -> Memory:
    # The saver and store need autocommit + no prepared statements (they manage their own
    # transactions and are used through poolers like pgbouncer).
    pool = AsyncConnectionPool(
        settings.agent_db_url,
        min_size=1,
        max_size=10,
        timeout=5,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    await pool.open(wait=True, timeout=10)
    try:
        checkpointer = AsyncPostgresSaver(pool)
        await checkpointer.setup()  # creates checkpoint tables (idempotent migrations)

        index, notice = await _embedding_index(settings)
        existing = await _existing_vector_dims(pool)
        if index is not None and existing is not None and existing != index["dims"]:
            # store.setup() does not migrate the vector column; writes would fail.
            notice = (
                f"{settings.embedding_model} returns {index['dims']}-dim vectors but the store "
                f"holds {existing}-dim ones. Drop the store_vectors table (it is rebuilt and "
                "re-embedded on start) or switch back to the previous model."
            )
            log.error("Vector search disabled: %s", notice)
            index = None

        store = AsyncPostgresStore(pool, index=index)
        await store.setup()

        await seed_examples(store)
        if index is not None:
            await reembed_examples(store)
    except BaseException:
        await pool.close()  # don't leak connections when falling back to in-memory
        raise
    return Memory(pool, checkpointer, store, semantic_search=index is not None, notice=notice)


async def seed_examples(store: BaseStore) -> None:
    """Put the curated few-shot examples (keys are hashes of the question).

    Re-putting on every start applies edits to examples.yaml and (re-)embeds the seeds,
    e.g. after switching the embedding model. Only items that are still seeds are written.
    """
    examples = yaml.safe_load(_SEED_EXAMPLES.read_text(encoding="utf-8"))
    for ex in examples:
        key = example_key(ex["question"])
        existing = await store.aget(EXAMPLES_NS, key)
        if existing is not None and existing.value.get("source") != "seed":
            continue
        await store.aput(
            EXAMPLES_NS,
            key,
            {"question": ex["question"], "sql": ex["sql"].strip(), "source": "seed"},
        )


CONDENSE_PROMPT = """Rewrite the user's LAST question so it can be understood on its own, \
without the conversation. Keep every filter, time range and grouping it inherits from the \
earlier questions. Reply with the rewritten question only, in English.

Earlier questions:
{earlier}

Last question: {last}"""


async def standalone_question(model: BaseChatModel, questions: list[str]) -> str:
    """Question condensation: "and only for 2025?" -> "Top 3 categories by revenue in 2025".

    A follow-up is meaningless as a few-shot example (or a search query) without its thread.
    """
    *earlier, last = questions
    if not earlier:
        return last
    prompt = CONDENSE_PROMPT.format(earlier="\n".join(f"- {q}" for q in earlier), last=last)
    response = await model.ainvoke(prompt)
    return response.text.strip().strip('"') or last


async def reembed_examples(store: BaseStore) -> None:
    """Re-put learned examples so all of them have vectors for the current embedding model.

    Items saved while no embedding model was available (or with a different one) have no
    usable vector and would never be found by similarity search.
    """
    for prefix in (EXAMPLES_NS, ("users",)):
        offset = 0
        while batch := await store.asearch(prefix, limit=100, offset=offset):
            for item in batch:
                is_example = item.namespace == EXAMPLES_NS or item.namespace[-1] == "examples"
                if is_example and item.value.get("source") != "seed":  # seeds were just put
                    await store.aput(item.namespace, item.key, item.value)
            offset += len(batch)


async def save_example(store: BaseStore, question: str, sql: str, user_id: str) -> str:
    """Store a thumbs-up'd question -> SQL pair in the user's own example namespace."""
    key = example_key(question)
    await store.aput(
        user_examples_ns(user_id),
        key,
        {"question": question, "sql": sql, "source": f"user:{user_id}"},
    )
    return key
