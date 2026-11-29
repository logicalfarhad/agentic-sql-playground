# Agentic Data Analyst Playground

A natural-language data analyst over the open-source **Pagila** database (a DVD-rental
business), used as a hands-on playground for agentic AI patterns: tool calling, memory,
sub-agents, human-in-the-loop, MCP, A2A, evals and agent-harness design.

> Originally "CSV Demonstrator" (upload CSV → one-shot text-to-SQL). Phase 0 removed CSV
> upload, MySQL, the Express server and Keycloak, and replaced them with Postgres + FastAPI.

## Architecture

```
React UI ──► nginx (:8080) ──► FastAPI backend (:4000) ──► Postgres 18 + pgvector (:55432)
                                  │  agent (host)            ├─ pagila  (dataset, read-only role agent_ro)
                                  │                          └─ agent   (agent state/memory, role agent_app)
                                  ├─ MCP ──► MCP server (:8001) ──► pagila
                                  │          ▲ also usable from Claude Code, Claude Desktop, Inspector
                                  └─ A2A ──► Viz agent (:8002, its own model)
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
| `backend/app/agent/llm.py` | Models via `init_chat_model`: local open-weight models served by Ollama |
| `backend/tests/test_agent.py` | Deterministic graph tests with a scripted fake LLM (no API key needed) |

Models are listed in `backend/app/config.py` (`llm_models`) and shown in the UI's model picker.
Everything runs locally in Ollama: no API keys, and no data leaves your machine. Add a model
with `ollama pull <tag>` and an entry in `llm_models` (or the `LLM_MODELS` env var).
**Which local model?** Measured with `uv run python -m scripts.bench_models <labels...>`: six
questions with SQL-checked answers, through the supervisor, on a 12 GB RTX 4000 Ada laptop GPU,
thinking mode off.

| Model | Size | Correct | Median per question | Notes |
|---|---|---|---|---|
| `qwen3.5:9b` (default) | 6.6 GB, fits the GPU | 6/6 | 9.4 s | No tool errors. Answers use Markdown. |
| `gemma4` (e4b) | 9.6 GB | 5/6 | 6.4 s | Fastest. One empty final answer and one tool error. Used by the Viz agent. |
| `gemma4:26b` (MoE) | 17 GB, partly on CPU | 6/6 | 14.8 s | Steadiest answers, slower. Use it for harder questions and evals. |

Thinking mode (`OLLAMA_REASONING`, off by default) added about 28 s to every qwen3.5 call; with
5–10 calls per question that made answers take minutes. Six questions is a smoke test, not an eval:
Phase 7 measures this properly.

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

## MCP server (Phase 5)

The database tools now also run as an **MCP server** (`backend/app/mcp_server.py`, built with
the official SDK's `FastMCP`). Our agent is one MCP host among many. Claude Code, Claude Desktop,
Cursor and the MCP Inspector can use the same tools with the same safety.

| MCP primitive | What the server offers |
|---|---|
| Tools | `list_tables`, `describe_table`, `lookup_glossary`, `find_values`, `explain_sql`, `run_sql`. All are marked `readOnlyHint`. |
| Resources | `pagila://schema` (tables and columns the role may read), `pagila://semantic-layer` (the YAML) |
| Prompts | `answer_question(question)`: the explore → describe → query workflow as a template |

Transports: **stdio** (the host starts the server as a subprocess) and **streamable HTTP** at
`http://localhost:8001/mcp`. HTTP runs stateless: each request stands alone, so replicas can sit
behind a load balancer. The `mcp` service in `docker-compose.yml` runs the HTTP transport.

**How the agent uses it.** With `TOOL_SOURCE=mcp` (the Docker default) the backend calls MCP
`tools/list` at startup through `langchain-mcp-adapters` and builds the graphs from what it
finds. Every tool call then becomes an MCP `tools/call`. The graphs don't change, because they are
built from a `Toolset` (`backend/app/agent/toolset.py`). If the server offers a tool the agent
doesn't know by name, the SQL agent gets it anyway: adding a tool needs no change to the agent. If
the server can't be reached at startup, the backend falls back to local tools and says so on
`/health`. With `TOOL_SOURCE=local` (the default outside Docker and in tests) the same functions
run in-process.

**Who owns what** is the interview point:

- **The server owns safety.** It connects as `agent_ro`, and it runs every query through the SQL
  guard itself (single `SELECT`, `LIMIT` cap) instead of trusting the host. It sends numbers as JSON
  numbers, not `"1.99"`. Errors come back as `isError` results, and the adapter turns them into
  error `ToolMessage`s, so the model can still correct itself.
- **The host owns anything that involves the user.** The approval gate (Phase 4) stays in the
  agent. The model sees the agent's own `run_sql`, which calls the server's `explain_sql`, pauses
  for approval if the query is expensive, and then calls the server's `run_sql`. `ask_user`,
  `remember` and `profile_table` also stay local, because they need the graph's interrupts or
  store. (MCP's *elicitation* lets a server ask the user, but only through whatever UI the host
  provides.)
- The exploration tools on the server are **the same Python functions** as the local ones, with
  the same docstrings, and the docstring is the tool's prompt. There is one implementation with
  two ways to reach it.
- Each call opens a short MCP session: one extra handshake per call, but nothing to reconnect after
  a server restart. In a real gemma4 run, one question made 4 `tools/call` requests (list,
  describe, explain, run) and gave the same answer as in earlier phases.

Connect Claude Code to it:

```bash
claude mcp add --transport http pagila http://localhost:8001/mcp
```

Or over stdio, without Docker (Postgres must be running):

```bash
claude mcp add pagila -- uv --directory /path/to/backend run python -m app.mcp_server
```

## Remote Viz agent over A2A (Phase 6)

The Viz agent now also runs as its own service (`backend/app/viz_agent.py`, container `viz`,
port 8002) and speaks the **Agent2Agent (A2A) protocol** (v1.0, using `a2a-sdk`). The supervisor
doesn't import its code or know its model or prompt. It only has a URL (`VIZ_AGENT_URL`).

1. **Discovery.** `GET /.well-known/agent-card.json` returns the **Agent Card**: name, version,
   skills (`choose-chart`, with its input and output described), accepted MIME types, and the
   endpoint and transport to use (`JSONRPC` at `/a2a`).
2. **Request.** `SendMessage` with a `Message` whose `DataPart` is `{question, rows}`.
3. **Response.** A **Task** with a lifecycle: `SUBMITTED → WORKING → COMPLETED` with a `chart`
   artifact. If the input is unusable (not a list of objects, or more than 500 rows), the task is
   `REJECTED` instead. The client could also stream these events.

**MCP vs A2A**, the interview one-liner: MCP connects an agent to **tools**, and the agent decides
how to use them. A2A connects an agent to **another agent**, an opaque peer that makes its own
decisions, keeps its own state and may run for a long time. Phase 5's server gives the agent
`run_sql`. This service gives it a colleague who returns a decision.

What the code shows:

- **Both sides validate.** The Viz agent checks its own model's spec (the columns must exist and
  the y value must be numeric). The supervisor checks the reply again with the same rules,
  because a remote agent's output is untrusted input. In a real run, a pie chart with 16 slices
  became a bar chart on the host side.
- **Graceful degradation, twice.** If the Viz agent is down, times out (`A2A_TIMEOUT_S`) or
  returns a failed task, the supervisor chooses the chart locally. The trace shows
  `a2a:viz-agent ok: false` and the step note says `(local)`. If the Viz agent has no usable model
  (for example a missing API key), it still answers with a rule-based chart instead of failing.
- **The agent runs its own model** (`VIZ_MODEL`). The caller's model choice doesn't reach it,
  which is how agents owned by different teams work.
- **The advertised URL matters.** The card's interface URL (`VIZ_PUBLIC_URL`) must be reachable
  by callers: `http://viz:8002` inside Docker. A wrong value means discovery succeeds and every
  call afterwards fails.

Found while testing with gemma4: the supervisor sometimes answers just `viz` instead of the JSON
`Route`. The router now accepts a bare worker name before falling back to its rules. Before, that
fallback ended the turn without drawing a chart.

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
- MCP server: http://localhost:8001/mcp (try `npx @modelcontextprotocol/inspector`)
- Viz agent (A2A): http://localhost:8002/.well-known/agent-card.json
- Postgres: `localhost:55432` (user `postgres`/`postgres`, or `agent_ro`/`agent_ro` for the dataset)

Reset the database (re-runs the init scripts): `docker compose down -v && docker compose up -d --build`.

### Backend without Docker

```bash
docker compose up -d postgres
cd backend && cp .env.example .env
uv sync
uv run uvicorn app.main:app --reload --port 4000
uv run pytest
# optional, Phase 5: serve the tools over MCP and let the agent use them
uv run python -m app.mcp_server --http --port 8001
TOOL_SOURCE=mcp uv run uvicorn app.main:app --port 4000
# optional, Phase 6: the Viz agent as a separate A2A service
uv run uvicorn app.viz_agent:app --port 8002
VIZ_AGENT_URL=http://localhost:8002 uv run uvicorn app.main:app --port 4000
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
| 5 ✅ | DB tools as an MCP server; the agent discovers them over MCP | MCP tools/resources/prompts, transports, host vs server responsibilities |
| 6 ✅ | Viz agent as a remote A2A service with its own model | A2A: Agent Cards, tasks, artifacts; MCP vs A2A; trust boundaries |
| 7 | BIRD Mini-Dev evals, tracing | Evals, observability |
| 8 | Planning, reflection, deep-agent variant, caching, routing | Agent harness design |

## Licence

CC BY-NC-SA 4.0 — see [LISCENCE](LISCENCE). Pagila is under the PostgreSQL licence.
