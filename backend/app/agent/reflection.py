"""Phase 8: reflection - check the agent's answer before the user sees it, and retry once.

The SQL agent's loop ends when the model stops calling tools. Reflection adds a review step
there: if the review finds a problem, the agent gets the problem as feedback and one more
chance. Two kinds of review, cheapest first:

  checks  deterministic, free: an empty result, an all-NULL result (an aggregate over no
          rows), numbers in the answer that appear nowhere in the result (hallucination).
  critic  an LLM reads question + SQL + a sample of rows + answer and looks for semantic
          errors code can't see: a filter nobody asked for, a missing filter, the wrong
          aggregation, a "top N" without ORDER BY.

Known limits, and why the setting exists at all:
  * a model reviewing its own work shares its blind spots (self-critique often rubber-stamps,
    or "fixes" a correct answer). A different, stronger critic model helps - see
    `escalation_model`, which also lets the retry run on the stronger model (a cascade).
  * every review costs latency, and the LLM critic a model call per answer. Measure it with
    the evals before turning it on (README: Phase 8 results).
"""

import json
import re
from datetime import date, datetime
from decimal import Decimal

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

SAMPLE_ROWS = 15
PAIRWISE_MAX = 60  # verify sums/differences of result values only for small results

# A number as written in prose: 1,234.5  -12  0.75 (not part of a word like "pg13").
_NUMBER = re.compile(r"(?<![\w.])-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\w.])-?\d+(?:\.\d+)?")
# Numbers we can't check against raw values: abbreviated, or scaled units.
_SCALED = re.compile(r"\s*(?:k\b|m\b|bn\b|thousand|million|billion|mio|mrd)", re.IGNORECASE)


def _numbers_in(value) -> list[float]:
    if isinstance(value, bool) or value is None:
        return []
    if isinstance(value, int | float | Decimal):
        return [float(value)]
    if isinstance(value, datetime | date):
        return [float(value.year), float(value.month), float(value.day)]
    return [float(n.replace(",", "")) for n in _NUMBER.findall(str(value))]


def _is_number(value) -> bool:
    return isinstance(value, int | float | Decimal) and not isinstance(value, bool)


def _decimals(text: str) -> int:
    return len(text.split(".")[1]) if "." in text else 0


def _facts(rows: list[dict]) -> list[float]:
    """What one result states: its values, its row count and its column totals."""
    known = [n for row in rows for v in row.values() for n in _numbers_in(v)]
    known.append(float(len(rows)))
    # Column totals: "1,000 films in all languages" sums a column.
    for column in rows[0] if rows else []:
        numbers = [float(r[column]) for r in rows if _is_number(r.get(column))]
        if numbers:
            known.append(sum(numbers))
    return known


def unsupported_numbers(
    answer: str, rows: list[dict], *also: str, earlier: list[list[dict]] = ()
) -> list[str]:
    """Numbers in the answer that no value in the result (or the question/SQL) supports.

    A number is supported if some result value rounds to it at the answer's precision -
    "5.12" is supported by 5.117369; a percentage also matches a ratio (23% <- 0.23). Small
    integers (<= 10) are ignored: ordinals, "top 5", "2 stores" are rarely hallucinated.
    For small results, the sum or difference of two values counts too: "388 in total" from
    178 and 210 is right arithmetic, and "780.98 more" when the gap is 2,790.98 is not -
    the check verifies the model's maths instead of forbidding it.

    `earlier` are the turn's other query results: an answer may quote any of them ("500
    stores" from a count, then the customers per store from a second query).
    """
    values = [n for row in rows for v in row.values() for n in _numbers_in(v)]
    known = _facts(rows)
    for result in earlier:
        known += _facts(result[:200])
    known += [n for text in also for n in _numbers_in(text)]
    if len(values) <= PAIRWISE_MAX:
        known += [a + b for i, a in enumerate(values) for b in values[i + 1 :]]
        known += [abs(a - b) for i, a in enumerate(values) for b in values[i + 1 :]]
    problems = []
    for match in _NUMBER.finditer(answer):
        text = match.group(0)
        if _SCALED.match(answer, match.end()):
            continue
        value = float(text.replace(",", ""))
        if value.is_integer() and abs(value) <= 10:
            continue
        d = _decimals(text)
        is_pct = answer[match.end() : match.end() + 2].strip().startswith(("%", "percent"))
        candidates = known + ([k * 100 for k in known] if is_pct else [])
        if not any(round(k, d) == round(value, d) for k in candidates):
            problems.append(text)
    return problems


def check(
    question: str,
    sql: str | None,
    rows: list[dict] | None,
    answer: str,
    earlier: list[list[dict]] = (),
    seen: list[str] = (),
) -> str | None:
    """Deterministic review. Returns the problem to give back to the agent, or None.

    `rows` is the last query's result; `earlier` the turn's other results and `seen` the
    text of its other tool outputs (sample rows, the glossary). The answer may quote any of
    them: a number the agent read this turn is not made up.
    """
    if rows is None:
        return None  # no query ran (small talk, refusal): nothing to check
    if not rows:
        return (
            "The query returned no rows. Before answering that there is no data, check the "
            "filters: exact spelling and case of values (find_values), date ranges, join "
            "conditions. If the result really is empty, say so plainly."
        )
    if all(v is None for row in rows for v in row.values()):
        return (
            "The query returned only NULL values - usually an aggregate over zero matching "
            "rows. Check the filters and joins."
        )
    # Only the first rows are scanned (cost); the real row count is passed separately.
    bad = unsupported_numbers(
        answer, rows[:200], question, sql or "", str(len(rows)), *seen, earlier=earlier
    )
    if bad:
        return (
            "Your answer states numbers that none of your query results or tool outputs "
            f"show: {', '.join(bad)}. "
            "Only report numbers from the result. If you need a derived number (a share, a "
            "difference), compute it in SQL with run_sql, don't work it out yourself."
        )
    return None


class Critique(BaseModel):
    """Review of a data analyst's query and answer."""

    ok: bool = Field(description="true if the SQL answers the question and the answer is right")
    problem: str = Field(
        default="", description="If not ok: the one most important problem, one sentence"
    )


CRITIC_PROMPT = """You review a data analyst's work before the user sees it. Be strict, but \
only report real errors - a correct answer must pass.

Question: {question}

SQL that produced the result:
{sql}

Result ({n} rows, first {shown}):
{rows}

Answer to the user:
{answer}

Look for: a filter the question did not ask for, a filter it asked for that is missing, the \
wrong aggregation (count vs sum, average of averages), a ranking without ORDER BY, a wrong \
join that duplicates rows, an answer that misreads the result. Style does not matter.

Reply with JSON only: {{"ok": true|false, "problem": "..."}}"""


async def critique(
    model: BaseChatModel, question: str, sql: str | None, rows: list[dict], answer: str
) -> str | None:
    """LLM review. Returns the problem, or None if the critic is satisfied (or failed)."""
    prompt = CRITIC_PROMPT.format(
        question=question,
        sql=sql or "(none)",
        n=len(rows),
        shown=min(len(rows), SAMPLE_ROWS),
        rows=json.dumps(rows[:SAMPLE_ROWS], default=str, ensure_ascii=False),
        answer=answer,
    )
    try:
        out = await model.with_structured_output(Critique, include_raw=True).ainvoke(prompt)
        verdict = out["parsed"]
        if verdict is None:
            found = re.search(r"\{.*\}", out["raw"].text or "", re.DOTALL)
            verdict = Critique(**json.loads(found.group(0))) if found else None
    except Exception:  # noqa: BLE001 - a broken critic must not block the answer
        return None
    if verdict is None or verdict.ok or not verdict.problem.strip():
        return None
    return verdict.problem.strip()
