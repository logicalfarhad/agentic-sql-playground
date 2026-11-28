"""Ask the agent a question from the command line and print every step.

uv run python -m scripts.ask "Which film categories earn the most?" --model "gemma4 (local)"
"""

import argparse
import asyncio
import time

from langchain_core.messages import HumanMessage

from app.agent.graph import AgentContext, graph
from app.agent.llm import get_chat_model, resolve_model_id
from app.config import get_settings


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("question")
    p.add_argument("--model", default=get_settings().default_model)
    p.add_argument("--locale", default="en")
    args = p.parse_args()

    ctx = AgentContext(model=get_chat_model(resolve_model_id(args.model)), locale=args.locale)
    start = time.perf_counter()
    # stream_mode="updates" yields one dict per node execution - a live view of the loop.
    async for update in graph.astream(
        {"messages": [HumanMessage(args.question)]}, context=ctx, stream_mode="updates"
    ):
        for node, delta in update.items():
            for msg in (delta or {}).get("messages", []):
                if msg.type == "ai" and msg.tool_calls:
                    for c in msg.tool_calls:
                        print(f"[{node}] -> {c['name']}({c['args']})")
                elif msg.type == "tool":
                    print(f"[{node}] <- {msg.name}: {str(msg.content)[:300]}")
                else:
                    print(f"[{node}] ANSWER: {msg.text}")
            if delta and delta.get("sql"):
                print(f"[{node}] sql = {delta['sql']}")
    print(f"\n{time.perf_counter() - start:.1f}s")


if __name__ == "__main__":
    asyncio.run(main())
