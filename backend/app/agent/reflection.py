"""Phase 8: reflection - check the agent's answer before the user sees it, and retry once.

The SQL agent's loop ends when the model stops calling tools. Reflection adds a review step
there: if the review finds a problem, the agent gets the problem as feedback and one more
chance. Two kinds of review, cheapest first:

  checks  deterministic, free: an empty result, an all-NULL result (an aggregate over no
          rows), numbers in the answer that appear nowhere in the result (hallucination).
          The feedback contains the right totals, computed in code. If the second answer
          is still wrong, it goes out with a visible note (`with_note`).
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
from langchain_core.messages import HumanMessage
from pydantic import BaseModel, Field

from app.config import get_settings

NOTE = "Please check:"  # starts the note under an answer whose numbers stayed wrong
SAMPLE_ROWS = 15
MAX_ROWS = 200  # rows whose single values are compared (cost); totals always use every row
MAX_NAMED = 10
ROUGH = 0.075  # how far "about 100" may be from the real value (105.56)
PAIRWISE_MAX = 60  # verify sums/differences of result values only for small results

# A number as written in prose: 1,234.5  -12  0.75 (not part of a word like "pg13").
_NUMBER = re.compile(r"(?<![\w.])-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\w.])-?\d+(?:\.\d+)?")
# Numbers we can't check against raw values: abbreviated, or scaled units.
_SCALED = re.compile(r"\s*(?:k\b|m\b|bn\b|thousand|million|billion|mio|mrd)", re.IGNORECASE)

_PERCENT = re.compile(r"[*_\s]*(?:%|percent)")
# "about $25,000", "between 70-90", "from around 1,000 to 2,000": a rounded number follows.
_HEDGE = re.compile(
    r"(?:~|\b(?:about|around|roughly|approximately|nearly|almost|over|under|more than|less than|"
    r"between|some))[\s*$~]*(?:[\d.,]+[\s*%]*(?:-|\u2013|to|and)[\s*$]*)?$",
    re.IGNORECASE,
)
_AVERAGE = re.compile(
    r"\b(?:average|averages|averaging|avg|mean|typical|typically)\b", re.IGNORECASE
)
# Columns whose sum means nothing.
_NOT_ADDITIVE = re.compile(
    r"(?:^|_)(?:id|year|month|day|avg|average|mean|min|max|rate|share|pct|percent|rank|"
    r"diff|price|length|duration)(?:_|$)",
    re.IGNORECASE,
)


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


def _columns(rows: list[dict]) -> dict[str, list[float]]:
    """The numeric columns of a result with their values."""
    columns = {}
    for name in rows[0] if rows else []:
        numbers = [float(r[name]) for r in rows if _is_number(r.get(name))]
        if numbers:
            columns[name] = numbers
    return columns


def _facts(rows: list[dict]) -> list[float]:
    """What one result states: its values, row count, column totals and range."""
    known = [n for row in rows[:MAX_ROWS] for v in row.values() for n in _numbers_in(v)]
    known.append(float(len(rows)))
    # Column totals: "1,000 films in all languages" sums a column. Totals use every row.
    for numbers in _columns(rows).values():
        known += [sum(numbers), max(numbers) - min(numbers)]
    return known


def _averages(rows: list[dict]) -> list[float]:
    return [sum(numbers) / len(numbers) for numbers in _columns(rows).values()]


def _shares(rows: list[dict]) -> list[float]:
    """Each value as a percentage of its column's total ("English is 58.5 % of all films")."""
    return [
        100 * n / sum(numbers)
        for numbers in _columns(rows).values()
        if sum(numbers)
        for n in numbers[:MAX_ROWS]
    ]


def _headline_gaps(rows: list[dict]) -> list[float]:
    """The gaps between the top three values, per column."""
    tops = [sorted(numbers, reverse=True)[:3] for numbers in _columns(rows).values()]
    return [a - b for top in tops for i, a in enumerate(top) for b in top[i + 1 :]]


def unsupported_numbers(
    answer: str, rows: list[dict], *also: str, earlier: list[list[dict]] = ()
) -> list[str]:
    """Numbers in the answer that no value in the result (or the question/SQL) supports.

    A number is supported if some result value rounds to it at the answer's precision -
    "5.12" is supported by 5.117369; a percentage also matches a ratio (23% <- 0.23) or a
    share of a column's total. Small integers (<= 10) are ignored: ordinals, "top 5",
    "2 stores" are rarely hallucinated.
    For small results, the sum or difference of two values counts too: "388 in total" from
    178 and 210 is right arithmetic, and "780.98 more" when the gap is 2,790.98 is not -
    the check verifies the model's maths instead of forbidding it.
    A round number behind a word like "about" or "over" may be off by a few percent ("over
    9,000" for 9,020). It is compared with fewer candidates: a loose match against every
    possible difference would accept almost anything.

    `earlier` are the turn's other query results: an answer may quote any of them ("500
    stores" from a count, then the customers per store from a second query).
    """
    results = [rows, *earlier]
    values = [n for row in rows[:MAX_ROWS] for v in row.values() for n in _numbers_in(v)]
    known = [n for result in results for n in _facts(result)]
    known += [n for text in also for n in _numbers_in(text)]
    if _AVERAGE.search(answer):  # otherwise 499.5 would confirm a made-up 500
        known += [n for result in results for n in _averages(result)]
    shares = [n for result in results for n in _shares(result)]
    rough = known + _headline_gaps(rows)
    # "The other 498 stores" of 500: the rows left after the few the answer names.
    known += [float(len(rows) - k) for k in range(1, 4) if len(rows) > MAX_NAMED]
    # Single-row results are often added up: "how many G and how many NC-17 films, together?"
    values += [n for r in earlier if len(r) == 1 for v in r[0].values() for n in _numbers_in(v)]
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
        is_pct = _PERCENT.match(answer, match.end())
        extra = [k * 100 for k in known] + shares if is_pct else []
        if any(round(k, d) == round(value, d) for k in known + extra):
            continue
        # "about $25,241" for 25,241.89: cut off instead of rounded. Not worth a review.
        if d == 0 and abs(value) >= 100 and any(int(k) == value for k in known):
            continue
        is_rough = value.is_integer() and value % 10 == 0 and _HEDGE.search(answer[: match.start()])
        if is_rough and any(abs(k - value) <= ROUGH * value for k in rough + extra):
            continue
        problems.append(text)
    return list(dict.fromkeys(problems))


def _show(n: float) -> str:
    return f"{n:,.0f}" if float(n).is_integer() else f"{n:,.2f}"


def computed(results: list[list[dict]], *, short: bool = False) -> str:
    """The totals the model tends to get wrong, computed here: one line per numeric column.

    `short` is the version for the user: totals only.
    """
    lines = []
    for rows in results:
        for name, numbers in _columns(rows).items():
            if len(numbers) < 2 or _NOT_ADDITIVE.search(name):
                continue
            line = f"{name} adds up to {_show(sum(numbers))}"
            if not short:
                low, high = min(numbers), max(numbers)
                line += (
                    f" (average {_show(sum(numbers) / len(numbers))}, highest {_show(high)}, "
                    f"lowest {_show(low)}, highest minus lowest {_show(high - low)})"
                )
            lines.append(line)
    return "; ".join(list(dict.fromkeys(lines))[: 2 if short else 4])


def number_problem(
    answer: str, results: list[list[dict]], *also: str, source: str = "your query results"
) -> str | None:
    """Feedback for the agent about numbers its results don't support, or None.

    `results` are the turn's query results, the latest last. The feedback includes the right
    totals: told only that "800" is wrong, a model at temperature 0 repeats it.
    """
    rows = results[-1] if results else []
    bad = unsupported_numbers(answer, rows, *also, earlier=results[:-1])
    if not bad:
        return None
    facts = computed(results[::-1])
    return (
        f"Your answer states numbers that none of {source} or tool outputs show: "
        f"{', '.join(bad)}. "
        + (
            f"Computed in code from the results: {facts}. Use these values; they need no new query. "
            if facts
            else ""
        )
        + "Correct these numbers, or leave them out. Don't do arithmetic yourself."
    )


def with_note(answer: str, results: list[list[dict]], *also: str) -> str:
    """The last line of defence: an answer that is still wrong after the review says so."""
    rows = results[-1] if results else []
    bad = unsupported_numbers(answer, rows, *also, earlier=results[:-1])
    if not bad:
        return answer
    facts = computed([rows], short=True)
    note = f"{NOTE} {', '.join(bad)} could not be confirmed from the query results."
    return f"{answer}\n\n{note}" + (f" In the last result, {facts}." if facts else "")


async def checked_reply(
    model: BaseChatModel, messages: list, results: list[list[dict]], *also: str
) -> tuple[str, list[dict]]:
    """One LLM call whose numbers are checked: one retry on a problem, then a note.

    For workers that write prose from given results (the analyst, the planner's synthesis).
    Returns the text and the trace entries for "How I got this".
    """
    settings = get_settings()
    response = await model.ainvoke(messages)
    if settings.reflection == "off":
        return response.text, []
    trace = []
    for _ in range(settings.max_reflections):
        problem = number_problem(response.text, results, *also, source="the results you were given")
        if problem is None:
            return response.text, trace
        trace.append({"tool": "reflect:checks", "args": {"problem": problem}, "ok": True})
        response = await model.ainvoke(
            [
                *messages,
                response,
                HumanMessage(f"{problem} Rewrite the text without mentioning this review."),
            ]
        )
    return with_note(response.text, results, *also), trace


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
    return number_problem(answer, [*earlier, rows], question, sql or "", *seen)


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
