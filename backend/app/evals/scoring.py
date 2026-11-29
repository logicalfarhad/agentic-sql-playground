"""How a run is scored.

Execution accuracy (EX) compares *results*, not SQL text: two very different queries are both
right if they return the same rows, and an identical-looking query with one wrong join is
wrong. Three levels, from strictest:

  strict    the agent's row set equals the gold row set, columns in order (BIRD's EX).
  relaxed   the gold columns can be picked out of the agent's columns - an agent that adds a
            helpful "total" column next to the name the question asked for is still right.
  contains  every gold value appears in the answer text or the agent's rows. Only for
            questions whose answer is a name, where formatting ("Gina Degeneres") varies.

Values are normalised first: numbers rounded (2 decimals relaxed, 4 strict), 223.0 == 223,
midnight timestamps == dates, strings stripped.
"""

import itertools
import json
import math
import re
from datetime import date, datetime, time
from decimal import Decimal

MAX_PROJECTIONS = 2000


def norm(v, digits: int = 4):
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, Decimal | float | int):
        x = float(v)
        if not math.isfinite(x):
            return str(x)
        x = round(x, digits)
        return int(x) if x == int(x) else x
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time() == time(0) else v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, str):
        s = v.strip()
        # ISO timestamps from JSON (MCP/A2A) compare equal to the datetime they came from.
        if len(s) >= 19 and s[4] == "-" and s[10] in "T ":
            try:
                return norm(datetime.fromisoformat(s), digits)
            except ValueError:
                pass
        return s
    return str(v)


def _table(rows: list[dict], digits: int) -> tuple[list[str], list[tuple]]:
    cols = list(rows[0]) if rows else []
    return cols, [tuple(norm(r.get(c), digits) for c in cols) for r in rows]


def strict_match(pred: list[dict] | None, gold: list[dict]) -> bool:
    if pred is None:
        return False
    if not gold:
        return not pred
    _, p = _table(pred, 4)
    _, g = _table(gold, 4)
    return set(p) == set(g)


def relaxed_match(pred: list[dict] | None, gold: list[dict]) -> bool:
    """Is there a choice of the agent's columns whose row set equals the gold row set?"""
    if pred is None:
        return False
    if not gold or not pred:
        return not gold and not pred
    pcols, p = _table(pred, 2)
    gcols, g = _table(gold, 2)
    if len(pcols) < len(gcols):
        return False
    gold_set = set(g)
    # Candidates per gold column: agent columns holding the same set of values.
    pvals = [{row[i] for row in p} for i in range(len(pcols))]
    candidates = []
    for j in range(len(gcols)):
        values = {row[j] for row in g}
        cand = [i for i in range(len(pcols)) if pvals[i] == values]
        if not cand:
            return False
        candidates.append(cand)
    for n, choice in enumerate(itertools.product(*candidates)):
        if n >= MAX_PROJECTIONS:
            break
        if len(set(choice)) == len(choice) and {tuple(r[i] for i in choice) for r in p} == gold_set:
            return True
    return False


_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}\b)")


def contains_match(answer: str, pred: list[dict] | None, gold: list[dict]) -> bool:
    """Every gold value appears (case-insensitively) in the answer or the agent's rows."""
    if not gold:
        return False
    haystack = (answer + " " + json.dumps(pred or [], default=str, ensure_ascii=False)).lower()
    haystack = _THOUSANDS.sub("", haystack)  # "16,044" in prose matches 16044
    values = [norm(v, 2) for row in gold for v in row.values() if v is not None]
    return bool(values) and all(str(v).lower() in haystack for v in values)


def trajectory_checks(expect: dict, run: dict) -> dict[str, bool]:
    """Checks on *how* the agent got there. Each expectation becomes one named check."""
    tools = [t["tool"] for t in run.get("trace", [])]
    checks: dict[str, bool] = {}
    for name in expect.get("tools_include", []):
        checks[f"used:{name}"] = name in tools
    for name in expect.get("tools_exclude", []):
        checks[f"avoided:{name}"] = name not in tools
    for node in expect.get("route_include", []):
        checks[f"route:{node}"] = node in (run.get("route") or [])
    if "chart" in expect:
        checks["chart"] = bool(run.get("chart")) == expect["chart"]
    if expect.get("no_sql"):
        checks["no_sql"] = not run.get("rows")
    if "max_llm_calls" in expect:
        checks["max_llm_calls"] = (run.get("llm_calls") or 0) <= expect["max_llm_calls"]
    return checks
