from functools import lru_cache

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

    # --- Agent guardrails ------------------------------------------------------------
    max_agent_steps: int = 12  # LLM <-> tool round trips before we give up
    max_result_rows: int = 200  # LIMIT injected into queries that have none


@lru_cache
def get_settings() -> Settings:
    return Settings()
