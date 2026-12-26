"""LLM-as-judge: is the written answer faithful to the query result, and does it answer?

Execution accuracy checks the *data*; the user reads the *answer*. A model can run the right
query and then misreport it ("all 16 categories" next to a 15-row table). A judge model
reads question + rows + answer and grades two narrow yes/no questions - narrow binary
criteria are far more reliable than "rate this answer 1-10".

Known judge biases, and what we do about them:
  * self-preference: models rate their own family's text higher -> use a different model
    from the agent's (--judge).
  * verbosity: longer answers look better -> grade facts against rows, not style.
  * no ground truth: the judge only sees the agent's rows, so it can't catch a wrong query.
    That is EX's job; the two metrics complement each other.
Spot-check judge verdicts by hand before trusting them.
"""

import json
import re

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

PROMPT = """You grade a data analyst's answer. Be strict and literal.

Question: {question}

Query result ({n} rows, showing up to {shown}):
{rows}

Answer:
{answer}

The user sees the full result table and any chart next to the answer, so the answer need not
repeat the table or draw the chart.

Grade two things:
- faithful: every number, name and claim in the answer is supported by the query result
  (rounding is fine; counting rows you can't see is not).
- answers_question: the answer actually answers the question that was asked.

Reply with JSON only: {{"faithful": true|false, "answers_question": true|false, "reason": "..."}}"""

MAX_ROWS = 30


class Verdict(BaseModel):
    faithful: bool
    answers_question: bool
    reason: str = Field(default="", description="One sentence")


def _parse(text: str) -> Verdict | None:
    match = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not match:
        return None
    try:
        return Verdict(**json.loads(match.group(0)))
    except (ValueError, TypeError):
        return None


async def judge_answer(
    model: BaseChatModel, question: str, rows: list[dict], answer: str
) -> dict | None:
    """The verdict as a dict, or None if the judge gave no usable output."""
    prompt = PROMPT.format(
        question=question,
        n=len(rows),
        shown=min(len(rows), MAX_ROWS),
        rows=json.dumps(rows[:MAX_ROWS], default=str, ensure_ascii=False),
        answer=answer,
    )
    try:
        out = await model.with_structured_output(Verdict, include_raw=True).ainvoke(prompt)
        verdict = out["parsed"] or _parse(out["raw"].text)
    except Exception:  # noqa: BLE001 - a judge failure is a missing grade, not a failed case
        return None
    return verdict.model_dump() if verdict else None
