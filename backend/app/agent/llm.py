"""Provider-agnostic chat model factory.

`init_chat_model("provider:model")` returns a LangChain chat model for OpenAI, Anthropic,
Ollama, ... behind one interface, so the agent code never imports a vendor SDK. Swapping
models is a config change - handy for comparing models in evals (Phase 7).
"""

from functools import lru_cache

from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel

from app.config import get_settings


class UnknownModelError(ValueError):
    pass


def resolve_model_id(label: str | None) -> str:
    s = get_settings()
    label = label or s.default_model
    if label in s.llm_models:
        return s.llm_models[label]
    # Case-insensitive match helps with labels stored in old browser localStorage.
    for known, model_id in s.llm_models.items():
        if known.lower() == label.lower():
            return model_id
    raise UnknownModelError(f"Unknown model '{label}'. Available: {sorted(s.llm_models)}")


@lru_cache
def get_chat_model(model_id: str) -> BaseChatModel:
    s = get_settings()
    provider = model_id.split(":", 1)[0]
    kwargs: dict = {"temperature": s.llm_temperature}
    if provider == "ollama":
        kwargs["base_url"] = s.ollama_base_url
        kwargs["num_ctx"] = s.ollama_num_ctx
    elif provider == "openai" and s.openai_base_url:
        kwargs["base_url"] = s.openai_base_url
    return init_chat_model(model_id, **kwargs)
