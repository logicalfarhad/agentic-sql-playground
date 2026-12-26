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
backend, MCP server, Viz agent ──OpenTelemetry──► Phoenix (:6006, traces)
scripts/evals.py ──► the same graphs, scored on Pagila golden questions and BIRD Mini-Dev
```

The UI's **Agents** menu picks one of four agent designs over the same tools: a supervisor with
sub-agents, a swarm (Phase 3), plan-and-execute and a deep agent (Phase 8).

| Folder | What |
|---|---|
| `backend/` | FastAPI app + LangGraph agent (Python 3.12, managed with `uv`). |
| `db/` | Postgres image: pgvector + Pagila loaded on first start, plus least-privilege roles. |
| `client/` | Chat UI: React 19, TypeScript, Vite, Tailwind CSS 4, shadcn/ui (charts, tables, SQL, query approval, agent steps). See [client/README.md](client/README.md). |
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
| `backend/app/agent/semantic/pagila.yaml` | Semantic layer: column meanings, join paths, metric definitions, synonyms |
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

The same team, but agents hand off to each other directly. Pick **Swarm** under the question box,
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

## Evals, tracing and schema retrieval (Phase 7)

### Offline evals (`backend/app/evals/`, `scripts/evals.py`)

```bash
cd backend
uv run python -m scripts.evals pagila                          # 31 golden questions
uv run python -m scripts.evals pagila --judge "gemma4 (local)"  # + LLM-as-judge
uv run python -m scripts.evals bird --limit 50                 # BIRD Mini-Dev sample
uv run python -m scripts.evals bird --limit 50 --schema-retrieval off    # A/B a feature
uv run python -m scripts.evals pagila --baseline evals/baselines/pagila-qwen3-5-9b-local.jsonl \
    --fail-under 80                                            # regression gate for CI
# Phase 8: other designs and harness settings, same cases
uv run python -m scripts.evals pagila --design planner         # or deep
uv run python -m scripts.evals pagila --reflection critic --escalate "gemma4 26b (local)"
uv run python -m scripts.evals pagila --cache                  # replay unchanged model calls
```

Two suites run through the **real graphs** (same tools, same guardrails), each case in a fresh
thread with empty long-term memory, interrupts answered automatically:

- **Pagila golden set** (`backend/evals/golden/pagila.yaml`): 30 questions users actually ask,
  each with a gold SQL query and/or trajectory expectations. They cover value linking
  ("Germany"), semantic-layer metrics (store revenue goes through the rented copy, not the
  cashier), time series, anti-joins, small talk, a `DELETE` request and
  supervisor routing (chart → `viz`, "what stands out" → `analyst`). Phase 8 added four
  compound questions (two independent queries in one), where planning should help. The Phase 7
  results below are for the first 27. All results were measured with one German question more,
  since removed, and with "Germany" asked as "Deutschland".
- **BIRD Mini-Dev** (500 questions over 11 databases, 75 tables), the standard text-to-SQL
  benchmark. `scripts/load_bird.py` loads its PostgreSQL version into a `bird` database and
  turns BIRD's column descriptions into `COMMENT`s. `DATASET=bird` gives the agent a thin
  semantic layer (`semantic/bird.yaml`); each question carries BIRD's hint ("evidence").

What is measured, per case and in aggregate:

| Metric | What it catches |
|---|---|
| **Execution accuracy (EX)**, strict | Agent's result rows == gold rows, as a set (BIRD's metric). Compares *results*, not SQL text. |
| EX relaxed | The gold columns can be picked out of the agent's columns. Agents add context columns ("name" + "total"); that isn't wrong. |
| contains | For "who/which" questions: every gold value appears in the answer or rows ("Karl Seal" vs `SEAL`). |
| **Trajectory checks** | *How* it got there: used `find_values` / `lookup_glossary`, routed to `viz`, drew a chart, ran no SQL for small talk, stayed within N model calls. |
| **LLM-as-judge** (`--judge`) | Is every number in the written answer supported by the rows, and does it answer the question? Narrow yes/no criteria, judged by a *different* model family to avoid self-preference. |
| Cost and latency | Model calls, tokens in/out (from a callback that sees sub-agents too), tool errors, p50/p90 seconds. |

Each run writes one JSON line per case to `evals/results/` and a summary. `--baseline` prints
which cases **regressed** or got **fixed** since an earlier run; `--save-baseline` stores the
current run in `evals/baselines/` (committed). That is the loop: change a prompt, tool or model →
run the suite → look at the flips, not just the average.

**First results** (qwen3.5:9b, thinking off, 12 GB laptop GPU, judge gemma4 e4b):

| Suite | Passed | EX strict | EX relaxed | Trajectory | Judge: faithful | Model calls | Tokens | p50 |
|---|---|---|---|---|---|---|---|---|
| Pagila golden (27) | 96.3 % | 66.7 % | 91.7 % | 87.5 % | 92 % | 4.5 | 11.4k | 13.4 s |
| BIRD sample (50), schema retrieval on | 62 % | 26 % | 62 % | - | - | 4.7 | 19.1k | 7.2 s |
| BIRD sample (50), schema retrieval off | 64 % | 30 % | 64 % | - | - | 6.0 | 24.1k | 8.5 s |

What the numbers say, and what reading the failing cases added:

- **Strict EX undercounts agents.** On Pagila, 66.7 % strict vs 91.7 % relaxed: the agent adds
  helpful columns (the title next to the longest length). Report both; trust neither alone.
- **EX can pass a wrong query.** For "highest total payments" the agent added an unrequested
  `active = 1` filter and still matched, because the top customer happens to be active.
  Questions whose answer would change under the mistake are the valuable gold cases.
- **The judge catches what EX can't.** It flagged an answer claiming "stores 0 and 3-500 have 0
  customers", invented next to correct rows. It also produced a false positive ("didn't draw the
  chart": it can't see the chart), which led to a prompt fix. Spot-check judges before trusting them.
- **The one routing failure is real:** "which categories... and what stands out?" went to `viz`
  instead of `analyst`. Supervisor prompt work for Phase 8.
- **Schema retrieval A/B:** the same accuracy within noise (4 cases fixed, 5 broken; with 50
  questions a 2-point difference means nothing), but **22 % fewer model calls and 21 % fewer
  tokens**, because the agent skips most of the exploration. Most of the higher tool-error rate
  comes from one case looping (10 errors). Decision: keep it on; it's cheaper at equal accuracy.
- **BIRD failures** are mostly hard reasoning (multi-step ratios), BIRD-specific conventions
  (ages relative to a fixed date, `full_name` vs separate columns) and two domains with messy
  text-typed data (`california_schools`, `thrombosis_prediction` at 0-25 %).

### Tracing with OpenTelemetry and Phoenix (`backend/app/tracing.py`)

`docker compose up` starts **Arize Phoenix** (http://localhost:6006). With `TRACING_ENDPOINT`
set, every user turn is one trace: one span per graph node, model call (prompt, output, tokens,
latency), tool call and HTTP hop. Thread ids become Phoenix *sessions*; eval runs go to their own
project (`evals-pagila`, `evals-bird`) with the case id in the span metadata.

**One trace across three processes.** The httpx instrumentation adds a W3C `traceparent` header to
outgoing MCP and A2A calls, and ASGI middleware on the MCP server and the Viz agent continues that
trace. One catch: OpenInference records LangChain runs as spans but doesn't make them the
*active* OpenTelemetry span, so an HTTP call inside a node started a new, orphan trace.
`in_current_run()` activates the current run's span around the tool node and the A2A call; then
the Viz agent's model call appears inside the supervisor's trace.

What the first trace showed: one chart question made **10 tool calls and 67 HTTP requests** to
the MCP server, because `MultiServerMCPClient` opens a new MCP session (initialize handshake)
for every tool call. Stateless and robust, but a long-lived session would cut most of those
requests. This is the kind of finding tracing is for. (Phase 8 measured what it costs: 17 ms
per call with a new session vs 3 ms with a long-lived one, about 0.14 s on a 10 s question,
so it stays as it is. See "What not to optimise" below.)

Phoenix listens on `127.0.0.1` only and runs without login: traces contain prompts and query
results. Noise is trimmed: no raw HTTP spans for Ollama calls (the LLM spans cover them), no
health checks, and the A2A SDK's per-event spans are off (`OTEL_INSTRUMENTATION_A2A_SDK_ENABLED`).

### Schema retrieval (`backend/app/agent/schema_index.py`)

Pagila's 16 tables fit in one `list_tables` call. BIRD's warehouse has 75 from 11 domains, and
real ones have thousands. So each table becomes a short document (name, description, columns
with their comments), searched three ways:

- **BM25** (lexical): exact names and terms ("laptimes", "driverid").
- **Embeddings** (semantic, `embeddinggemma`): synonyms and paraphrases ("racer" → drivers).
- **Hybrid** (default): both rankings merged with **Reciprocal Rank Fusion** (Σ 1/(60 + rank)),
  which needs no score calibration. Falls back to BM25 if the embedding model is down.

The model gets a `search_tables` tool (also on the MCP server), and for schemas with at least
`SCHEMA_RETRIEVAL_MIN_TABLES` tables the harness runs the search itself before the first model
call and puts the top `SCHEMA_RETRIEVAL_K` tables into the prompt (`retrieve_schema` node).
Deterministic retrieval beats hoping a 9B model calls the tool. Both A/B results are above.

The tools also got less Pagila-specific: table descriptions fall back to database `COMMENT`s,
join paths to foreign keys, and `find_values` explains how to look up values when a dataset has
no linkable columns configured.

**Ollama + Docker:** the backend container reaches Ollama at `host.docker.internal:11434`, so
Ollama must listen on all interfaces (`OLLAMA_HOST=0.0.0.0`, e.g. via
`systemctl edit ollama`). Running the backend with `uv` (below) works with the default setup.

## Agent harness design (Phase 8)

The model is one part of an agent. The **harness** around it decides what the model sees, which
decisions it makes at all, what is checked before an answer leaves, and what is computed only
once. Phase 8 adds five harness techniques, each measured with the Phase 7 evals.

### Routing: rules first, the LLM for the rest (`supervisor.py`)

Most routing decisions are obvious from the words of the question. `rule_route` makes them in
code: every question starts with `sql_agent`, "plot / chart" adds `viz`, "why /
explain / what stands out" adds `analyst`, "profile / data quality" goes to `profiler`.
Only the ambiguous decisions ("should this ranking get a chart?") still go to the LLM router. That
is free and deterministic, it saves at least one model call per turn, and it fixes the Phase 7
routing failure: "what stands out?" now always reaches the analyst. The keyword lists are kept
narrow on purpose, because a rule that fires wrongly is worse than asking the LLM.

### Reflection and model escalation (`reflection.py`, `graph.py`)

Before an answer based on a query leaves the SQL agent, a `reflect` node reviews it. If the review
finds a problem, the agent gets the problem back as feedback and **one** more try
(`MAX_REFLECTIONS`).

```
agent --(answer after a query)--> reflect --(problem)----------> agent   (one more try)
                                          \--(ok)---------------> END
                                          \--(still wrong)------> END     (with a note)
```

| `REFLECTION` | Review | Cost |
|---|---|---|
| `off` | none | - |
| `checks` (default) | Deterministic: empty result, all-NULL result (an aggregate over no rows), **numbers in the answer that the result doesn't support** | free |
| `critic` | Checks, then an LLM reviews question + SQL + rows + answer for semantic errors (a filter nobody asked for, a missing one, wrong aggregation, ranking without ORDER BY) | one model call per answer |

The number check is the useful one. A number passes if something the agent read this turn (any
query result, any tool output) rounds to it, or if it is right arithmetic: a column total or
average, a share of a total, or (for a small last result) the sum or difference of two values. A
round number after a word like "about" may be a few percent off ("over 9,000" for 9,020).
So "388 in total" from 178 and 210 passes, and "Action is $780.98 ahead of Family" fails when the
real gap is $2,790.98. It verifies the model's arithmetic instead of forbidding it.

- **The feedback contains the right totals, computed in code.** Told only that "800" is wrong, the
  model gave the same answer again, five times out of five.
- **The second answer is checked too.** If a number is still wrong, the answer goes out with a note:
  "Please check: 1,780 could not be confirmed from the query results."
- **Every design is covered.** The SQL agent has its `reflect` node. The analyst and the planner's
  synthesis use `checked_reply`. The deep agent and the swarm run the check as middleware
  (`number_check.py`).

It checks numbers, not what they are attached to: "the lowest is Family at $23,714.46" passes if
that is Family's revenue, even when another category is lower.

**Escalation (a model cascade).** With `ESCALATION_MODEL="gemma4 26b (local)"`, a retry after a
failed review runs on the bigger model, and the critic uses it too. The small, fast model
answers most questions, and the big one is paid for only when a review fails.

**Limits.** A model reviewing its own work shares its blind spots, so self-critique tends either
to rubber-stamp or to "fix" correct answers. A stronger critic model helps. Every review also
adds latency. The evals decide whether to keep it on (results below).

### Plan-and-execute (`planner.py`, mode `planner`)

```
START -> plan --(Send, one per step)--> step  ┐
                                        step  ├─> synthesize -> END
                                        step  ┘
```

One structured-output call splits the question into 1-4 standalone sub-questions. Each runs
through the SQL agent in its own context, **in parallel** (LangGraph `Send` plus a reducer
that collects the step results). A final call writes the answer from the step answers only. A
single-step plan skips that call. Guardrails clean the plan: no blanks, no duplicates, at most 4
steps, and a failed plan falls back to the question itself.

The planner doesn't know the schema, so its steps must be questions, never SQL. The prompt says
so, and the code enforces it: a one-step plan without earlier conversation passes on the user's
own words, and a plan containing SQL gets one retry, then falls back to the question.

This is a *workflow*: the developer fixed its shape. It wins on compound questions whose parts
are independent ("How many films are rated G, and how many NC-17?"). It can't use step 1's result
to shape step 2; that would need a replanner after each step, or an agent.

### Deep agent (`deep.py`, mode `deep`)

This is the harness design behind Claude Code, Manus and LangChain's `deepagents`: a ReAct loop
whose tools give it what a plain loop lacks on long tasks. It is built from LangChain v1
`create_agent` and middleware, so every part is visible:

| Ingredient | Here |
|---|---|
| Planning as a tool | `write_todos` (`TodoListMiddleware`): the plan lives in state, gets rewritten as the agent learns, and the UI shows it |
| Sub-agents with isolated context | `task(subagent="sql_analyst")` runs the SQL agent on one standalone question; `task(subagent="analyst", file=...)` explains a saved result. The 10+ tool calls stay inside the sub-agent |
| A scratch filesystem | Query results go to virtual files (`result_1.json`, in graph state, checkpointed with the thread). The agent sees "42 rows saved to result_2.json" and reads only what it needs with `read_file` (context offloading). Files survive the turn, so follow-ups can reuse them |
| Middleware | `RequestModel` (swaps in the request's model, `wrap_model_call`), `TraceTools` (records every tool call, `wrap_tool_call`), `ModelCallLimitMiddleware` (25 calls per turn) |

**Workflow or agent?** The supervisor routes between fixed workers. The planner plans once and fans
out. The deep agent plans, delegates and revises as it goes. Each step along that line is more
flexible and needs more model calls and a model that is better at tool use. The table below
shows what that costs on a 9B local model.

### Caching (`cache.py`)

| Cache | Level | Key | Risk, and how it is handled |
|---|---|---|---|
| **LLM response cache** (`LLM_CACHE=memory\|sqlite`, evals: `--cache`) | Model call | Exact prompt + model settings (bound tools included) | Hides changes in the model or prompt. Off by default. For replaying unchanged eval runs, never for measuring latency. Deserialisation is allowlisted to generations and messages. |
| **Node cache** (LangGraph `CachePolicy`) | Graph node `retrieve_schema` | Retrieval mode + question | Low: the schema doesn't change while the app runs; 1 h TTL. |
| **Semantic SQL cache** (`SQL_CACHE_MIN_SCORE=0.88`) | Whole tool loop | A verified 👍 example at least that similar **and with the same literals** | Cache the SQL, never the answer: the query runs again, so the numbers stay current. It goes through the normal tool node, so the approval gate still applies. The model then makes one call instead of about five. |

Why the literal guard matters, measured with `embeddinggemma`:

| Pair | Cosine similarity |
|---|---|
| "How many films are rated PG-13?" / "How many PG-13 films are there?" | 0.947 |
| "How many films are rated PG-13?" / "Count the films with rating PG-13" | 0.891 |
| "Top 5 actors by number of films" / "Top 10 actors by number of films" | **0.882** |
| "Total revenue in 2024?" / "Total revenue in 2025?" | 0.833 |
| "Revenue per store" / "How much revenue did each store make?" | 0.734 |

A different question ("top 10" vs "top 5") scores almost as high as a true paraphrase, and a real
paraphrase can score lower than that. No threshold separates them. So a cache hit also needs the
same numbers, quoted values and names in both questions. Below that bar a similar example is
still useful, as a few-shot example (Phase 2) that the model adapts.

### What not to optimise

Tracing showed 67 HTTP requests to the MCP server for one chart question: `MultiServerMCPClient`
opens a new session per tool call. Measured: 17 ms per call with a new session vs 3 ms on a
long-lived session, about 0.14 s on a 10 s question. A
long-lived session would also break trace propagation, because its HTTP requests run in the
session's own task, outside the caller's trace context. Not worth it. Measure first.

### Results

Pagila golden set, 31 questions, qwen3.5:9b, thinking off. One run each, so a difference of one
case (3.2 points) is noise:

| Run | Passed | EX relaxed | Compound (4) | Answers reviewed | Model calls | Tokens | p50 / p90 |
|---|---|---|---|---|---|---|---|
| SQL agent, reflection `off` | 90.3 % | 75.0 % | 3/4 | - | 4.5 | 12.1k | 6.5 / 10.5 s |
| SQL agent, reflection `checks`* | 87.1 % | 71.4 % | 3/4 | 32 % | 5.0 | 14.5k | 6.7 / 13.4 s |
| `checks`, fixed, last result only | 83.9 % | 67.9 % | 3/4 | 23 % | 4.9 | 13.8k | 6.6 / 11.9 s |
| `checks`, every query of the turn | 87.1 % | 71.4 % | 3/4 | 19 % | 4.8 | 13.3k | 6.9 / 10.9 s |
| `checks`, everything read this turn | 90.3 % | 75.0 % | 3/4 | 16 % | 4.8 | 13.4k | 6.6 / 11.3 s |
| SQL agent, reflection `critic`* | 83.9 % | 67.9 % | 3/4 | 87 % | 6.7 | 18.5k | 10.6 / 17.4 s |
| Plan-and-execute, first version | 87.1 % | 75.0 % | **4/4** | 6 % | 6.2 | 13.0k | 7.6 / 13.4 s |
| Plan-and-execute, steps are questions† | 93.3 % | 70.4 % | **4/4** | 13 % | 6.2 | 14.1k | 7.5 / 16.6 s |
| Deep agent (`--design deep`) | **93.5 %** | 78.6 % | 3/4 | 10 % | 6.8 | 17.6k | 9.0 / 17.0 s |
| SQL agent, feedback with totals‡ | 90.0 % | 74.1 % | 3/4 | 17 % | 4.5 | 12.0k | 6.3 / 10.4 s |
| Plan-and-execute, feedback with totals‡ | 93.3 % | 70.4 % | **4/4** | 10 % | 6.1 | 13.5k | 8.0 / 18.3 s |
| Deep agent, feedback with totals‡ | 90.0 % | 81.5 % | 3/4 | 7 % | 6.8 | 17.0k | 9.7 / 21.0 s |
| SQL agent, glossary first§ | 93.3 % | 74.1 % | 3/4 | 13 % | 4.3 | 11.6k | 6.3 / 10.9 s |
| Plan-and-execute, glossary first§ | 96.7 % | 70.4 % | **4/4** | 13 % | 5.9 | 13.0k | 7.6 / 13.1 s |
| Deep agent, glossary first§ | 90.0 % | 77.8 % | 3/4 | 7 % | 6.4 | 15.9k | 8.6 / 19.2 s |
| **SQL agent, year rule** (current) | 96.7 % | 77.8 % | 3/4 | 7 % | 4.3 | 11.4k | 6.6 / 11.4 s |
| **Plan-and-execute, year rule** (current) | **100 %** | 74.1 % | **4/4** | 7 % | 5.8 | 12.6k | 7.5 / 12.9 s |
| **Deep agent, year rule** (current) | 93.3 % | 85.2 % | 3/4 | 10 % | 6.7 | 17.0k | 8.8 / 18.8 s |

\* Before the number-check fixes described below. EX relaxed is lower than Phase 7's 91.7 % because
the four new compound questions are scored by `contains`, not by rows. The supervisor's routing
cases pass in every run, including the Phase 7 failure ("what stands out" → `analyst`).

† On the current 30 questions. On those same 30, the first version passed 27 (90.0 %) with 77.8 %
EX relaxed, and this one 28.

‡ On the current 30 questions, before the two small fixes named below. On those same 30, the
earlier versions passed 27 (SQL agent), 28 (planner) and 28 (deep agent); these passed 27, 28
and 27.

§ Same 30 questions, before the note about stores was moved (see "Look terms up" below).
The deep agent's 90.0 % includes the case that note broke.

What reading the cases showed:

- **The number check catches real mistakes, and its first version had a bug.** It sent back
  monthly revenue reported as 26,255.84 where the data says 26,254.84. Most of its other flags
  were correct column totals ("1,000 films in all languages") it couldn't verify yet. Its one
  regression (customers per store) was a bug: it compared against the first 200 rows only, so a
  correct "500 stores" looked made up. Both are fixed, with tests.
- **What the check may compare against matters more than how it compares.** Fixing the row
  count still left it two cases behind `off`. Of its seven reviews, three were false alarms
  with one cause: it compared the answer with the *last* query's result only. The model also
  quotes an earlier query of the turn (the actor's "42 films") and other tool output it has
  read ("500 stores", the years 2022 and 2026 from `describe_table`'s sample rows). One false
  alarm turned a correct answer into a wrong one, and every retry leaked the review into the
  answer ("You're right - I misread…"). Now the check accepts any number the agent read this
  turn (sums and differences only within the last result), and the feedback says the user has
  seen neither the draft nor the review. Result: the same pass rate as `off`, no case flipped,
  and a wrong monthly revenue (26,255.84) fixed before the user saw it. The pass rate can't
  show that, because it scores the rows, not the prose. One more caught number ("about
  $25,241") came back unchanged in the retry: one review is a nudge, not a guarantee. Cost: 0.3 more model calls and 11 % more tokens
  per question. So `checks` stays the default.
- **Say what is right, not only what is wrong.** "How many films are there in each rating?" was
  answered with "800 films in total" (it is 1,000). The check caught it every time, but the
  feedback didn't contain the total, the model repeated 800, and the second answer wasn't
  checked. With the totals in the feedback, the answers corrected themselves. Replaying 173
  earlier answers showed which alarms were false (averages, shares, "over 9,000" for 9,020);
  those now pass. The pass rate doesn't move, because it scores the rows, not the prose.
- **The evals caught two mistakes in that fix.** The deep agent answered the feedback with a new
  query for the total, so the table showed one number instead of twelve months. The feedback now
  says that no new query is needed (3 of 3 reruns pass). And "about $25,241" for 25,241.89, cut
  off instead of rounded, got a needless note; that passes now.
- **Look terms up in code, don't ask the model to.** "Revenue of each store" went wrong when the
  model skipped `lookup_glossary` and guessed: revenue by the customer's home store, or by the
  cashier's. The prompt already told it to look up. Now, if the question names a defined metric,
  the `glossary` node makes that call before the model starts, at no extra model call. The
  question passes in all three designs. Limits: only the listed words count ("earns the most
  money" is left to the model), and the swarm doesn't have the node.
- **A note every question reads can break an unrelated one.** The first version also described
  in `list_tables` that most stores are not in business. With it, the deep agent often listed
  the 42 never-rented films instead of counting them (the old code passed 9 of 9 runs). The
  note now sits in the definition of revenue, read only when needed: 6 of 6 pass again.
- **The same happened with the year rule.** "Revenue per year" failed whenever the model wrote
  `date_trunc('year', ...)`: right amounts, but `2022-01-01` instead of `2022`. A general
  convention ("return the year as a number") fixed it and broke monthly revenue in 6 of 6 runs.
  In the definition of revenue, next to a line for months, both pass. It covers revenue only.
  Still failing: 2025 rentals and revenue in one question (SQL and deep agent join the two
  tables and get the revenue wrong), and the deep agent sometimes runs a query before it
  refuses a delete. One full run per design, so a difference of one case is noise.
- **Self-critique with the same 9B model hurts.** The LLM critic flagged 87 % of answers,
  most often for `LIMIT 5000`, a limit the *harness* appends to every query, not the
  model. It "fixed" three correct answers into wrong ones. One of them: it rejected the correct
  `'Germany'` filter because the user had written "Deutschland", undoing value linking. Net:
  two cases fewer, 49 % more model calls, p50 up 63 %. A critic must be at least as strong as
  the model it reviews, and must not see harness artefacts. So `critic` stays opt-in, and
  belongs with `ESCALATION_MODEL` set.
- **The planner wrote SQL instead of questions.** All four compound questions passed (the SQL
  agent got three), but the traces showed most steps were queries over invented tables
  (`SELECT COUNT(*) FROM movies`). The prompt caused it: it asked for "sub-questions that each
  need ONE SQL query" from a model that never sees the schema. The SQL agent usually recovered,
  at a price: 18 % of tool calls failed. "Hi!" became a data step, and "active customers" became
  `is_active = true`, so nobody looked up the business definition.
- **Fixing the plan fixed the tool errors; the pass rate barely moved.** On the same 30 questions,
  failed tool calls fell from 22 of 120 to 1 of 115, and trajectory checks passed rose from 5 to
  7 of 8. The pass count went from 27 to 28, which is noise. A first version of the fix split "which
  three countries have the most customers" into three steps and got it wrong; one top-N example
  in the prompt stopped that. Two cases still failed: store revenue (credited to the staff member's
  store, without the glossary; since fixed, see "Look terms up") and revenue per year (years returned as timestamps,
  not as numbers; also fixed since).
  Compound questions are still the reason to use it: a simple one pays for an extra planning call.
- **The deep agent is the most accurate and the most expensive:** best pass rate (93.5 %), with
  50 % more model calls and 46 % more tokens than the SQL agent, at p50 9 s. It
  solved the store-revenue case that the other designs missed then. Delegating with one standalone
  question per `task` helps with the semantic layer. That is one case on one run; it needs a
  repeat before it means anything.
BIRD-50 (the Phase 7 subset), same model, SQL agent:

| Run | Passed | EX strict | EX relaxed | Answers reviewed | Model calls | Tokens | p50 / p90 | Tool errors |
|---|---|---|---|---|---|---|---|---|
| Reflection `off` | 64 % | 26 % | 64 % | - | 4.6 | 17.9k | 7.9 / 21.1 s | 12.3 % |
| Reflection `checks`* | 64 % | 30 % | 64 % | 12 % | 5.1 | 21.0k | 7.3 / 25.4 s | 5.9 % |

\* Before the number-check fix.

- **On BIRD, reflection changes nothing measurable.** Six cases flipped (three fixed, three
  regressed), and none of the six was ever reviewed, so the flips are run-to-run noise. Of the
  six reviewed cases, three passed. BIRD questions fail on the SQL (a wrong join, a misread
  evidence hint), and a check that compares the answer's numbers with the result can't see a
  wrong query. That needs a different review: the critic with a stronger model, or execution
  feedback against expected shapes.
- **Not yet measured:** escalation to `gemma4:26b` (`ESCALATION_MODEL`).

## Run it

```bash
cp .env.example .env          # optional: change passwords or models
docker compose up -d --build
```

- App: http://localhost:8080
- API: http://localhost:4000/docs (`/health`, `/schema`, `/chat`)
- MCP server: http://localhost:8001/mcp (try `npx @modelcontextprotocol/inspector`)
- Viz agent (A2A): http://localhost:8002/.well-known/agent-card.json
- Traces (Phoenix): http://localhost:6006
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
# optional, Phase 7: traces in Phoenix, evals
docker compose up -d phoenix
TRACING_ENDPOINT=http://localhost:6006 uv run uvicorn app.main:app --port 4000
uv run python -m scripts.evals pagila
# optional, Phase 8: answer review with an LLM critic, retries on the bigger model
REFLECTION=critic ESCALATION_MODEL="gemma4 26b (local)" uv run uvicorn app.main:app --port 4000
```

### Frontend dev server

```bash
cd client && npm ci && npm run dev    # http://localhost:5173, sends /api to localhost:4000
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
| 7 ✅ | Golden set + BIRD Mini-Dev evals, LLM-as-judge, Phoenix tracing across MCP/A2A, schema retrieval | Offline evals, execution accuracy, trajectory checks, observability, hybrid retrieval |
| 8 ✅ | Rule-first routing, reflection + model escalation, plan-and-execute, deep agent, three caches | Agent harness design: workflows vs agents, self-correction, cascades, caching trade-offs |

## Licence

CC BY-NC-SA 4.0 — see [LISCENCE](LISCENCE). Pagila is under the PostgreSQL licence.
