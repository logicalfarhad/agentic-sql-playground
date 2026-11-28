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


@lru_cache
def get_settings() -> Settings:
    return Settings()
