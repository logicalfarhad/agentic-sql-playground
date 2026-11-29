from dataclasses import dataclass

from langchain_core.language_models import BaseChatModel


@dataclass
class AgentContext:
    """Per-request, read-only dependencies passed to the graph via `context=`.

    Unlike state, context is not checkpointed and the model cannot change it. Nodes read it
    from `runtime.context`, tools from `ToolRuntime.context`.
    """

    model: BaseChatModel
    locale: str = "en"
    user_id: str = "anonymous"
    review_sql: bool = False  # pause for approval before *every* query, not only costly ones
