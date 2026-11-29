"""Eval cases: the hand-written Pagila golden set and BIRD Mini-Dev, as one `Case` type."""

import json
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import yaml

BACKEND = Path(__file__).resolve().parents[2]
GOLDEN_DIR = BACKEND / "evals" / "golden"
BIRD_FILE = BACKEND.parent / "data" / "bird" / "minidev" / "MINIDEV" / "mini_dev_postgresql.json"


@dataclass(frozen=True)
class Case:
    id: str
    question: str
    gold_sql: str | None = None
    # Which design runs it. `--design` reruns the "sql" cases through planner or deep.
    target: Literal["sql", "supervisor", "planner", "deep"] = "sql"
    match: Literal["rows", "contains"] = "rows"
    expect: dict = field(default_factory=dict)
    tags: tuple[str, ...] = ()


def load_golden(name: str = "pagila") -> list[Case]:
    raw = yaml.safe_load((GOLDEN_DIR / f"{name}.yaml").read_text(encoding="utf-8"))
    cases = [Case(**{**c, "tags": tuple(c.get("tags", []))}) for c in raw]
    ids = [c.id for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError(f"duplicate case ids in {name}.yaml")
    return cases


def load_bird(
    path: Path = BIRD_FILE,
    *,
    limit: int | None = None,
    seed: int = 7,
    db: str | None = None,
    difficulty: str | None = None,
) -> list[Case]:
    """BIRD questions with their "evidence" (BIRD's hint) appended, as in BIRD's own setup.

    A fixed seed makes the sample reproducible, so two runs compare the same questions.
    """
    items = json.loads(path.read_text(encoding="utf-8"))
    items = [
        q
        for q in items
        if (db is None or q["db_id"] == db)
        and (difficulty is None or q["difficulty"] == difficulty)
    ]
    if limit and limit < len(items):
        items = random.Random(seed).sample(items, limit)
        items.sort(key=lambda q: q["question_id"])
    return [
        Case(
            id=f"bird-{q['question_id']}",
            question=q["question"] + (f"\nHint: {q['evidence']}" if q.get("evidence") else ""),
            gold_sql=q["SQL"],
            tags=(q["db_id"], q["difficulty"]),
        )
        for q in items
    ]
