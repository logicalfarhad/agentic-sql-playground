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
| `backend/` | FastAPI app + LangGraph agent (Python 3.12, managed with `uv`). |
| `db/` | Postgres image: pgvector + Pagila loaded on first start, plus least-privilege roles. |
| `client/` | React chat UI (tables, charts, maps, PDF export). |
| `nginx/` | Reverse proxy: `/` → frontend, `/api/` → backend. |

**Safety by design:** the agent's SQL runs as `agent_ro`, which only has `SELECT` grants,
read-only transactions and a 15 s statement timeout. The database enforces this — not the prompt.

## The SQL agent (Phase 1)

```
START -> agent --(tool calls)-----------> tools -> record_results -> agent -> ...
               |--(SQL in text, not run)-> nudge -> agent
               \--(final answer)---------> END
```

| File | What it teaches |
|---|---|
| `backend/app/agent/graph.py` | Hand-built ReAct loop: state + reducers, conditional edges, runtime context, step budget, output check |
| `backend/app/agent/tools.py` | Tool design: progressive schema disclosure, errors returned for self-correction, `content_and_artifact` |
| `backend/app/agent/sql_guard.py` | Guardrails on the AST (sqlglot): one SELECT only, no writes/locks/`pg_sleep`, auto `LIMIT` |
| `backend/app/agent/semantic/pagila.yaml` | Semantic layer: column meanings, join paths, metric definitions, synonyms (EN/DE) |
| `backend/app/agent/llm.py` | Provider-agnostic models via `init_chat_model` (OpenAI, Anthropic, Ollama, OpenAI-compatible gateways) |
| `backend/tests/test_agent.py` | Deterministic graph tests with a scripted fake LLM (no API key needed) |

Models are listed in `backend/app/config.py` (`llm_models`) and shown in the UI's model picker.
Set `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` in `.env`, or use a local Ollama model.
Each answer shows "How I got this": the tool calls and the SQL that produced the numbers.

Watch the loop step by step from the terminal:

```bash
cd backend && uv run python -m scripts.ask "Which film categories earn the most?" --model "gemma4 (local)"
```

## Memory (Phase 2)

| Kind | Where | What it holds |
|---|---|---|
| Short-term | `AsyncPostgresSaver` (checkpointer), keyed by `thread_id` | The conversation: follow-ups like "only for 2025" reuse the previous query. Older turns are trimmed to `MAX_HISTORY_TOKENS` before each LLM call. |
| Long-term, episodic | `AsyncPostgresStore` namespace `("sql_examples",)` + pgvector | Verified question→SQL pairs, retrieved by similarity as few-shot examples. Seeded from `semantic/examples.yaml`; grows when you click 👍. Follow-ups are rewritten into standalone questions before saving. |
| Long-term, semantic | Store namespace `("users", <id>, "facts")` | Preferences the user asked the agent to `remember`. |
| Value linking | `find_values` tool, `pg_trgm` on Pagila | Maps "germny" or "scifi" to the stored spellings `Germany` and `Sci-Fi`. |

Inspect it: `GET /memories/<user_id>` (the UI's user id is `localStorage.userId`), and `GET /health`
shows which memory backend is active. Vector search needs the embedding model
(`EMBEDDING_MODEL`, default `ollama:embeddinggemma`, run `ollama pull embeddinggemma`); without it
the store still works but returns the most recent examples instead of the most similar ones.

## Supervisor and sub-agents (Phase 3)

```
START -> supervisor --(route)--> sql_agent | analyst | viz | profiler --> supervisor
                    \--(FINISH)--> END
```

| Worker | Kind of building block | What it does |
|---|---|---|
| `sql_agent` | The Phase 1–2 ReAct graph, reused as a subgraph | Answers from the database; gets a compact handoff (earlier questions, answers and their SQL) instead of the whole thread |
| `analyst` | One LLM call on statistics computed in Python | Explains trends and outliers; may only quote numbers it was given |
| `viz` | Structured output + validation + rule-based fallback | Picks chart type and axes; the UI opens the chart with that choice |
| `profiler` | Prebuilt `create_agent` with its own tools | Data-quality profile of whole tables (nulls, distinct counts, min/max) |

Ideas to look at in `backend/app/agent/supervisor.py` and `workers.py`:

- **Routing with structured output**: the supervisor returns `Route(next=..., reason=...)` and moves
  with `Command(goto=...)`.
- **Guardrails around the router, in code**: analyst and viz need rows first, no specialist runs
  twice per turn, at most 5 routes per turn, and rule-based fallback if the JSON is invalid.
- **Context isolation**: a worker's tool calls stay inside it. The supervisor's thread holds only
  questions and worker answers, so it stays small and readable.
- **Not every sub-agent needs to be an agent**: analyst and viz are single calls with deterministic
  code around them. They are cheaper, faster and easier to test.

### Swarm variant (`backend/app/agent/swarm.py`)

The same team, but agents hand off to each other directly. Pick **Agents: Swarm** in the navbar,
or send `"mode": "swarm"` to `/chat`. A handoff is a tool that returns
`Command(goto="analyst", graph=Command.PARENT)`: it leaves the agent's own graph and tells the
parent swarm graph where to go. `active_agent` is checkpointed, so the next message goes straight
to whoever spoke last. The agents are prebuilt `create_agent` agents that share one message history.

| | Supervisor | Swarm |
|---|---|---|
| Who decides the next step | Central LLM router, every step | The active agent, by calling `transfer_to_<agent>` |
| Context | Isolated: workers return only results | Shared: every agent sees all tool calls |
| Next user turn starts at | The supervisor | The last active agent |
| Guardrails | Central: budgets, "needs rows first", no repeats | Per agent: its tools and prompt, plus `recursion_limit` |
| Measured with gemma4 (trend question + "And 2024?") | 47 s, 44 s | 25 s, 21 s |

Both designs returned the same numbers. The swarm was about 2× faster (no routing call per hop), but
the trace shows its typical failure: on the follow-up the analyst was still active, saw `run_sql`
calls in the shared history and tried to call it (a tool it doesn't have), then recovered by handing
off. Choose a supervisor when you need central control, budgets and auditing; choose a swarm for
conversational flows where the active agent should keep the user until it hands over.

## Human-in-the-loop (Phase 4)

The graph can pause with `interrupt(payload)`. Its state is checkpointed, `/chat` returns
`status: "interrupted"` with the payload, and `POST /resume` continues with
`Command(resume={interrupt_id: value})`. The value becomes the return value of `interrupt()`.

| Interrupt | Raised in | When | The user can |
|---|---|---|---|
| `sql_approval` | `run_sql` tool | EXPLAIN cost > `SQL_APPROVAL_COST` (100k), or **Review SQL** is on | run, **edit the SQL** then run, or reject |
| `clarify` | `ask_user` tool | The question is ambiguous and no sensible default exists | pick an option or type an answer |
| `profile_approval` | `profile_table` tool | Always: profiling scans whole tables | approve or cancel |

Things worth knowing:

- **Risk-based gating.** Typical Pagila queries cost under 15k and run straight away; an accidental
  cross join (about 16M) waits. Asking for approval on everything trains people to click "yes".
- **Resume re-runs the node from its start.** Code before `interrupt()` runs twice, so it must be
  safe to repeat. Here it is validation, `EXPLAIN` and catalogue reads, all read-only.
- **Interrupts work through nesting**: a tool inside the SQL agent, inside the supervisor's worker
  node, or inside a swarm agent. The inner graph resumes from its own checkpoint and does not call
  the model again.
- **Time travel**: `GET /threads/{id}/history` lists finished turns as checkpoints. `POST /chat` with
  `fork_from=<checkpoint_id>` asks a new question from that point. Later turns stay in history on
  the old branch.

**Ollama + Docker:** the backend container reaches Ollama at `host.docker.internal:11434`, so
Ollama must listen on all interfaces (`OLLAMA_HOST=0.0.0.0`, e.g. via
`systemctl edit ollama`). Running the backend with `uv` (below) works with the default setup.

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
| 1 ✅ | Tool-calling SQL agent (LangGraph), SQL validation, self-correction, semantic layer | ReAct, function calling, structured output, guardrails |
| 2 ✅ | Checkpointer + long-term store, pgvector few-shot / value linking | Short- vs long-term memory, agentic RAG |
| 3 ✅ | Supervisor + SQL / Analyst / Viz / Profiler sub-agents (Geo deferred) | Multi-agent patterns, handoffs, subgraphs |
| 4 ✅ | Clarifying questions, query approval, editable SQL | Human-in-the-loop, `interrupt()`, time travel |
| 5 | DB tools as an MCP server | MCP |
| 6 | Viz agent as a remote A2A service | Agent-to-agent protocol |
| 7 | BIRD Mini-Dev evals, tracing | Evals, observability |
| 8 | Planning, reflection, deep-agent variant, caching, routing | Agent harness design |

## Licence

CC BY-NC-SA 4.0 — see [LISCENCE](LISCENCE). Pagila is under the PostgreSQL licence.
