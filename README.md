# Agentic Data Analyst Playground

A natural-language data analyst over the open-source **Pagila** database (a DVD-rental
business), used as a hands-on playground for agentic AI patterns: tool calling, memory,
sub-agents, human-in-the-loop, MCP, A2A, evals and agent-harness design.

> Originally "CSV Demonstrator" (upload CSV → one-shot text-to-SQL). Phase 0 removed CSV
> upload, MySQL, the Express server and Keycloak, and replaced them with Postgres + FastAPI.

## Architecture

```
React UI ──► nginx (:8080) ──► FastAPI backend (:4000) ──► Postgres 18 + pgvector (:55432)
                                                            ├─ pagila  (dataset, read-only role agent_ro)
                                                            └─ agent   (agent state/memory, role agent_app)
```

| Folder | What |
|---|---|
| `backend/` | FastAPI app (Python 3.12, managed with `uv`). LangGraph agent lands here in Phase 1. |
| `db/` | Postgres image: pgvector + Pagila loaded on first start, plus least-privilege roles. |
| `client/` | React chat UI (tables, charts, maps, PDF export). |
| `nginx/` | Reverse proxy: `/` → frontend, `/api/` → backend. |

**Safety by design:** the agent's SQL runs as `agent_ro`, which only has `SELECT` grants,
read-only transactions and a 15 s statement timeout. The database enforces this — not the prompt.

## Run it

```bash
cp .env.example .env          # optional: change passwords, add LLM keys
docker compose up -d --build
```

- App: http://localhost:8080
- API: http://localhost:4000/docs (`/health`, `/schema`, `/chat`)
- Postgres: `localhost:55432` (user `postgres`/`postgres`, or `agent_ro`/`agent_ro` for the dataset)

Reset the database (re-runs the init scripts): `docker compose down -v && docker compose up -d --build`.

### Backend without Docker

```bash
docker compose up -d postgres
cd backend && cp .env.example .env
uv sync
uv run uvicorn app.main:app --reload --port 4000
uv run pytest
```

### Frontend dev server

```bash
cd client && npm ci && npm start    # http://localhost:3000, talks to localhost:4000
```

## Roadmap

| Phase | Build | Concepts |
|---|---|---|
| 0 ✅ | Postgres + Pagila, read-only role, FastAPI skeleton, remove CSV upload/Keycloak | Least privilege |
| 1 | Tool-calling SQL agent (LangGraph), SQL validation, self-correction, semantic layer | ReAct, function calling, structured output, guardrails |
| 2 | Checkpointer + long-term store, pgvector few-shot / value linking | Short- vs long-term memory, agentic RAG |
| 3 | Supervisor + SQL / Analyst / Viz / Geo / Profiler sub-agents | Multi-agent patterns, handoffs, subgraphs |
| 4 | Clarifying questions, query approval, editable SQL | Human-in-the-loop, `interrupt()`, time travel |
| 5 | DB tools as an MCP server | MCP |
| 6 | Viz agent as a remote A2A service | Agent-to-agent protocol |
| 7 | BIRD Mini-Dev evals, tracing | Evals, observability |
| 8 | Planning, reflection, deep-agent variant, caching, routing | Agent harness design |

## Licence

CC BY-NC-SA 4.0 — see [LISCENCE](LISCENCE). Pagila is under the PostgreSQL licence.
