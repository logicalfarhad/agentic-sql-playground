from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All configuration comes from environment variables (or backend/.env for local runs)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Read-only connection to the dataset the agent queries (Pagila).
    data_db_url: str = "postgresql://agent_ro:agent_ro@localhost:55432/pagila"
    # Which semantic layer (app/agent/semantic/<dataset>.yaml) describes that database.
    # "bird" + DATA_DB_URL=.../bird points the agent at the BIRD eval warehouse (Phase 7).
    dataset: str = "pagila"
    # Read/write connection for agent state: checkpoints, long-term memory (Phase 2).
    agent_db_url: str = "postgresql://agent_app:agent_app@localhost:55432/agent"

    cors_origins: list[str] = ["http://localhost:3000"]

    # --- LLM -------------------------------------------------------------------------
    # Local, open-weight models only, served by Ollama. UI label -> LangChain
    # `init_chat_model` id ("ollama:<tag>"). Add a model with `ollama pull <tag>` and a JSON
    # env var, e.g. LLM_MODELS='{"qwen3.5 9b (local)": "ollama:qwen3.5:9b"}'.
    llm_models: dict[str, str] = {
        "gemma4 (local)": "ollama:gemma4:latest",
        "gemma4 26b (local)": "ollama:gemma4:26b",
        "qwen3.5 9b (local)": "ollama:qwen3.5:9b",
    }
    default_model: str = "qwen3.5 9b (local)"
    ollama_base_url: str = "http://localhost:11434"
    # Ollama's default context window is small and silently truncates the prompt (losing the
    # system prompt / tool results). Schema descriptions need room.
    ollama_num_ctx: int = 16384
    # Thinking ("reasoning") mode of models that have one, e.g. qwen3.5. Off by default: it
    # added ~28 s to every call on a 12 GB laptop GPU, and the agent makes 5-10 calls per
    # question. None = the model's own default.
    ollama_reasoning: bool | None = False
    llm_temperature: float = 0.0

    # --- Memory (Phase 2) --------------------------------------------------------------
    # LangChain `init_embeddings` id. Used to search the long-term store semantically.
    # If the model can't be reached at startup, memory still works without vector search.
    embedding_model: str = "ollama:embeddinggemma"
    embedding_dims: int = 768
    # Older turns are trimmed before each LLM call so long threads fit the context window.
    max_history_tokens: int = 6000
    few_shot_examples: int = 3  # similar past question->SQL pairs injected into the prompt
    # Cosine similarity below this = not similar enough; an irrelevant example misleads more
    # than no example. Tune it by looking at scores for real questions.
    min_example_score: float = 0.5

    # --- Schema retrieval (Phase 7) -----------------------------------------------------
    # For databases with at least `schema_retrieval_min_tables` tables, the harness searches
    # the schema for the question's most relevant tables before the first LLM call and puts
    # them in the prompt; the model can also call `search_tables`. "off" disables both.
    schema_retrieval: Literal["off", "lexical", "semantic", "hybrid"] = "hybrid"
    schema_retrieval_k: int = 8
    schema_retrieval_min_tables: int = 30

    # --- Reflection and model escalation (Phase 8) ------------------------------------
    # Review an answer based on a query before it leaves the SQL agent: "checks" =
    # deterministic (empty/NULL result, numbers not in the result), "critic" = checks plus an
    # LLM review of the SQL. A failed review sends the agent back `max_reflections` times.
    reflection: Literal["off", "checks", "critic"] = "checks"
    max_reflections: int = 1
    # A label from llm_models. Retries after a failed review (and the critic) use this
    # stronger model: a cascade - the small model answers, the big one fixes. Empty = off.
    escalation_model: str = ""

    # --- Caching (Phase 8, app/agent/cache.py) ------------------------------------------
    # Exact-match LLM response cache: off, memory (per process) or sqlite (llm_cache_path).
    llm_cache: Literal["off", "memory", "sqlite"] = "off"
    llm_cache_path: str = ".cache/llm.sqlite"
    # Semantic SQL cache: a verified example at least this similar, with the same literals,
    # answers by re-running its SQL. Above 1 = off.
    sql_cache_min_score: float = 0.88

    # --- Tracing (Phase 7) --------------------------------------------------------------
    # OpenTelemetry collector of Arize Phoenix, e.g. http://localhost:6006. Empty = off.
    tracing_endpoint: str = ""
    tracing_project: str = "agent-playground"

    # --- Agent guardrails ------------------------------------------------------------
    max_agent_steps: int = 12  # LLM <-> tool round trips before we give up
    max_result_rows: int = 200  # LIMIT injected into queries that have none
    # Human-in-the-loop (Phase 4): queries whose EXPLAIN cost exceeds this wait for approval.
    # Typical analyst queries on Pagila cost < 15k; an accidental cross join ~16M.
    sql_approval_cost: float = 100_000

    # --- Tools (Phase 5) ---------------------------------------------------------------
    # "local": the database tools run in this process. "mcp": they are discovered from the
    # MCP server (app/mcp_server.py) at startup and every call goes over MCP.
    tool_source: Literal["local", "mcp"] = "local"
    mcp_url: str = "http://localhost:8001/mcp"

    # --- Remote agents (Phase 6) -------------------------------------------------------
    # Base URL of the Viz agent's A2A service (app/viz_agent.py). Empty = choose charts
    # in-process. The client reads <url>/.well-known/agent-card.json to find the endpoint.
    viz_agent_url: str = ""
    a2a_timeout_s: float = 60.0
    # Settings of the Viz agent service itself: the model it uses and the URL it advertises.
    viz_model: str = "gemma4 (local)"
    viz_public_url: str = "http://localhost:8002"


@lru_cache
def get_settings() -> Settings:
    return Settings()
