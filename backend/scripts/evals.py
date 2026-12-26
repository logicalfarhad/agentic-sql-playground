"""Offline evals: run a suite, score it, compare with a baseline.

    uv run python -m scripts.evals pagila                         # 27 golden questions
    uv run python -m scripts.evals bird --limit 50                # BIRD Mini-Dev sample
    uv run python -m scripts.evals bird --limit 50 --schema-retrieval off   # A/B a feature
    uv run python -m scripts.evals pagila --judge "gemma4 26b (local)"     # + LLM-as-judge
    uv run python -m scripts.evals pagila --design planner --tags compound  # another design
    uv run python -m scripts.evals pagila --reflection critic --escalate "gemma4 26b (local)"
    uv run python -m scripts.evals pagila --cache                 # replay unchanged model calls
    uv run python -m scripts.evals pagila --baseline evals/baselines/pagila-qwen3-5-9b-local.jsonl \
        --fail-under 80                                             # regression gate (CI)

Results go to evals/results/<suite>-<model>-<time>.jsonl (one line per case) plus a
.summary.json. `--save-baseline` also copies them to evals/baselines/ for later comparison.
BIRD needs the `bird` database first: `uv run python -m scripts.load_bird`.
"""

import argparse
import asyncio
import json
import os
import re
import shutil
import sys
import time
import uuid
from dataclasses import replace
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
RESULTS = BACKEND / "evals" / "results"
BASELINES = BACKEND / "evals" / "baselines"


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("suite", choices=["pagila", "bird"])
    p.add_argument("--model", help="model label from /models (default: DEFAULT_MODEL)")
    p.add_argument("--judge", help="model label for LLM-as-judge (use a different model)")
    p.add_argument("--limit", type=int, help="BIRD: sample size (fixed seed)")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--db", help="BIRD: only this database, e.g. formula_1")
    p.add_argument("--difficulty", choices=["simple", "moderate", "challenging"])
    p.add_argument("--ids", nargs="+", help="only these case ids")
    p.add_argument("--tags", nargs="+", help="only cases with any of these tags")
    p.add_argument("--schema-retrieval", choices=["off", "lexical", "semantic", "hybrid"])
    p.add_argument(
        "--design",
        choices=["sql", "planner", "deep"],
        help="run the SQL-agent cases through this design instead (routing cases unchanged)",
    )
    p.add_argument("--reflection", choices=["off", "checks", "critic"])
    p.add_argument("--escalate", metavar="MODEL", help="escalation model label (cascade)")
    p.add_argument(
        "--cache",
        action="store_true",
        help="exact-match LLM cache (.cache/llm.sqlite): reruns replay unchanged model calls. "
        "Off by default - a cached run measures nothing about latency or model variance.",
    )
    p.add_argument("--timeout", type=float, default=300, help="seconds per case")
    p.add_argument("--baseline", type=Path, help="earlier results .jsonl to diff against")
    p.add_argument("--save-baseline", action="store_true")
    p.add_argument("--fail-under", type=float, help="exit 1 if passed%% is below this")
    p.add_argument("--label", default="", help="free text stored in the summary")
    return p.parse_args()


def configure(args: argparse.Namespace) -> None:
    """Environment for the run. Must happen before app settings are first read."""
    if args.suite == "bird":
        os.environ["DATASET"] = "bird"
        os.environ["DATA_DB_URL"] = os.environ.get(
            "BIRD_DB_URL", "postgresql://agent_ro:agent_ro@localhost:55432/bird"
        )
    if args.schema_retrieval:
        os.environ["SCHEMA_RETRIEVAL"] = args.schema_retrieval
    if args.reflection:
        os.environ["REFLECTION"] = args.reflection
    if args.escalate:
        os.environ["ESCALATION_MODEL"] = args.escalate
    if args.cache:
        os.environ["LLM_CACHE"] = "sqlite"
    # Eval traces go to their own Phoenix project, apart from interactive use.
    os.environ.setdefault("TRACING_PROJECT", f"evals-{args.suite}")
    # Compare full results, not the first 200 rows the app shows.
    os.environ.setdefault("MAX_RESULT_ROWS", "5000")
    # Every query runs unattended: don't pause for approval on cost.
    os.environ.setdefault("SQL_APPROVAL_COST", "1e12")


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def print_summary(summary: dict) -> None:
    keys = [
        "cases", "passed_pct", "ex_pct", "ex_relaxed_pct", "trajectory_pct",
        "judge_faithful_pct", "judge_answers_pct", "errors", "gold_errors", "tool_error_pct",
        "reflected_pct", "escalated",
        "llm_calls_mean", "tokens_mean", "secs_p50", "secs_p90",
    ]  # fmt: skip
    for k in keys:
        if summary.get(k) is not None:
            print(f"  {k:<20} {summary[k]}")
    print("  by tag: " + ", ".join(f"{t} {v}%" for t, v in summary["by_tag"].items()))


async def main() -> int:
    args = parse_args()
    configure(args)

    from app.agent.cache import configure_llm_cache
    from app.agent.llm import get_chat_model, resolve_model_id
    from app.config import get_settings
    from app.evals.cases import load_bird, load_golden
    from app.evals.runner import build_graphs, diff, run_case, summarize
    from app.tracing import setup_tracing, shutdown_tracing

    tracing = setup_tracing("evals")
    cache = configure_llm_cache()

    settings = get_settings()
    label = args.model or settings.default_model
    model = get_chat_model(resolve_model_id(label))
    judge = get_chat_model(resolve_model_id(args.judge)) if args.judge else None

    cases = (
        load_golden("pagila")
        if args.suite == "pagila"
        else load_bird(limit=args.limit, seed=args.seed, db=args.db, difficulty=args.difficulty)
    )
    if args.ids:
        cases = [c for c in cases if c.id in args.ids]
    if args.tags:
        cases = [c for c in cases if set(c.tags) & set(args.tags)]
    if args.design and args.design != "sql":
        cases = [replace(c, target=args.design) if c.target == "sql" else c for c in cases]
    if not cases:
        print("No cases selected.")
        return 1

    design = f"-{args.design}" if args.design and args.design != "sql" else ""
    run_id = f"{args.suite}{design}-{slug(label)}-{time.strftime('%Y%m%d-%H%M%S')}"
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"{run_id}.jsonl"
    print(
        f"{run_id}: {len(cases)} cases, model {label}, dataset {settings.dataset}, "
        f"schema retrieval {settings.schema_retrieval}, reflection {settings.reflection}"
        f"{' -> ' + settings.escalation_model if settings.escalation_model else ''}, "
        f"LLM cache {settings.llm_cache}, tracing {'on' if tracing else 'off'}"
        f"\n-> {out}",
        flush=True,
    )

    graphs = build_graphs()
    records = []
    tag = uuid.uuid4().hex[:6]
    with out.open("w", encoding="utf-8") as f:
        for i, case in enumerate(cases, 1):
            r = await run_case(
                case, graphs, model, run_id=f"{run_id}-{tag}", timeout=args.timeout, judge=judge
            )
            records.append(r)
            f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
            f.flush()
            mark = "PASS" if r["passed"] else "FAIL"
            why = r["error"] or ", ".join(k for k, v in r["checks"].items() if not v) or ""
            print(f"[{i}/{len(cases)}] {mark} {case.id:<24} {r['secs']:>6}s  {why}", flush=True)

    summary = summarize(records) | {
        "run_id": run_id,
        "model": label,
        "suite": args.suite,
        "dataset": settings.dataset,
        "schema_retrieval": settings.schema_retrieval,
        "judge": args.judge,
        "design": args.design or "sql",
        "reflection": settings.reflection,
        "escalation_model": settings.escalation_model or None,
        "llm_cache": None if cache is None else getattr(cache, "hits", "on"),
        "label": args.label,
    }
    shutdown_tracing()
    out.with_suffix(".summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("\nSummary")
    print_summary(summary)

    if args.baseline:
        baseline = [json.loads(line) for line in args.baseline.read_text().splitlines() if line]
        flips = diff(baseline, records)
        print(f"\nAgainst {args.baseline.name}:")
        for k, ids in flips.items():
            print(f"  {k}: {', '.join(ids) or '-'}")

    if args.save_baseline:
        BASELINES.mkdir(parents=True, exist_ok=True)
        name = f"{args.suite}-{slug(label)}"
        shutil.copy(out, BASELINES / f"{name}.jsonl")
        shutil.copy(out.with_suffix(".summary.json"), BASELINES / f"{name}.summary.json")
        print(f"Saved baseline {BASELINES / name}.jsonl")

    if args.fail_under is not None and (summary["passed_pct"] or 0) < args.fail_under:
        print(f"FAILED: passed {summary['passed_pct']}% < {args.fail_under}%")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
