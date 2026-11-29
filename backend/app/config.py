from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All configuration comes from environment variables (or backend/.env for local runs)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Read-only connection to the dataset the agent queries (Pagila).
    data_db_url: str = "postgresql://agent_ro:agent_ro@localhost:55432/pagila"
    # Read/write connection for agent state: checkpoints, long-term memory (Phase 2).
    agent_db_url: str = "postgresql://agent_app:agent_app@localhost:55432/agent"

    cors_origins: list[str] = ["http://localhost:3000"]

    # --- LLM -------------------------------------------------------------------------
    # UI label -> LangChain `init_chat_model` id ("<provider>:<model>"). Override with a
    # JSON env var, e.g. LLM_MODELS='{"my-model": "openai:gpt-4.1-mini"}'.
    # Provider keys come from the usual env vars (OPENAI_API_KEY, ANTHROPIC_API_KEY, ...).
    llm_models: dict[str, str] = {
        "gpt-4o-mini": "openai:gpt-4o-mini",
        "claude-sonnet-5-5": "anthropic:claude-sonnet-5-5",
        "claude-haiku-5-5": "anthropic:claude-haiku-5-5",
        "gemma4 (local)": "ollama:gemma4:latest",
    }
    default_model: str = "gpt-4o-mini"
    ollama_base_url: str = "http://localhost:11434"
    # Ollama's default context window is small and silently truncates the prompt (losing the
    # system prompt / tool results). Schema descriptions need room.
    ollama_num_ctx: int = 16384
    # OpenAI-compatible gateway (e.g. a self-hosted vLLM); applies to "openai:" models.
    openai_base_url: str | None = None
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


@lru_cache
def get_settings() -> Settings:
    return Settings()
