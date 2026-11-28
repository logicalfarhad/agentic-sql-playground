from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app.config import get_settings
from app.db import close_pools, list_schema, run_readonly


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    close_pools()


app = FastAPI(title="Agentic Data Analyst Playground", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health() -> dict:
    try:
        await run_in_threadpool(run_readonly, "SELECT 1 AS ok")
        db = "ok"
    except Exception as exc:  # noqa: BLE001 - health check reports, never raises
        db = f"error: {exc.__class__.__name__}"
    return {"status": "ok", "data_db": db}


@app.get("/schema")
async def schema() -> list[dict]:
    """Tables and columns of the dataset. Becomes the agent's `list_tables` tool in Phase 1."""
    return await run_in_threadpool(list_schema)


class ChatRequest(BaseModel):
    query: str
    locale: Literal["en", "de"] | str = "en"
    model: str | None = None


class ChatResponse(BaseModel):
    # Same shape the React chat page already renders.
    query: str
    queryResult: list[dict] | Literal[False]


@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest) -> ChatResponse:
    """Placeholder until the LangGraph SQL agent lands in Phase 1."""
    msg = {
        "de": "Der Agent ist noch nicht verbunden (kommt in Phase 1).",
    }.get(req.locale, "The agent is not wired up yet (coming in Phase 1).")
    return ChatResponse(query=f"{msg} You asked: {req.query!r}", queryResult=False)
