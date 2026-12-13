"""Client Success Agent (18G, prompt ``client_success_summary`` v1): a summary of the client
relationship and up to three suggestions, from retrieved history items only.

The model must cite the ids of the items it used. ``post_check`` drops any citation that is not
one of the items it was given; a summary left with no valid citation is rejected
(``SummaryUngrounded``), so a summary that cannot point at real history is never shown.
Suggestions are always hypotheses and never sent anywhere.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from app.core.prompts import get_prompt
from app.integrations.llm.base import LLMClient, LLMError, Tier, Usage
from app.integrations.llm.structured import run_structured

AGENT = "client_success.summary"
PROMPT = ("client_success_summary", 1)


class Suggestion(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    rationale: str = Field(min_length=1, max_length=600)
    cites: list[str] = Field(default_factory=list, max_length=10)


class SummaryOutput(BaseModel):
    summary: str = Field(min_length=1, max_length=2000)
    citations: list[str] = Field(default_factory=list, max_length=30)
    suggestions: list[Suggestion] = Field(default_factory=list, max_length=3)


class SummaryUngrounded(LLMError):
    """The summary cited none of the history items it was given."""


@dataclass(frozen=True)
class HistoryItem:
    id: str
    kind: str
    when: str
    text: str


@dataclass
class SummaryResult:
    output: SummaryOutput
    dropped: list[str] = field(default_factory=list)
    attempts: int = 0
    usage: Usage = field(default_factory=Usage)


def render_items(items: Sequence[HistoryItem]) -> str:
    return "\n".join(f"[{i.id}] {i.when} ({i.kind}): {i.text}" for i in items) or "(none)"


def post_check(output: SummaryOutput, known: set[str]) -> tuple[SummaryOutput, list[str]]:
    dropped = [c for c in output.citations if c not in known]
    citations = list(dict.fromkeys(c for c in output.citations if c in known))
    if not citations:
        raise SummaryUngrounded("The summary cited none of the client's history items.")
    suggestions = [
        s.model_copy(update={"cites": [c for c in s.cites if c in known]})
        for s in output.suggestions
    ]
    dropped += [c for s in output.suggestions for c in s.cites if c not in known]
    return (
        output.model_copy(update={"citations": citations, "suggestions": suggestions}),
        dropped,
    )


async def summarize(
    llm: LLMClient,
    *,
    client: str,
    question: str,
    items: Sequence[HistoryItem],
    tier: Tier = "fast",
) -> SummaryResult:
    rendered = get_prompt(*PROMPT).render(
        client=client, question=question, items=render_items(items)
    )
    structured = await run_structured(
        llm, SummaryOutput, rendered.messages(), tier=tier, max_tokens=900
    )
    output, dropped = post_check(structured.value, {i.id for i in items})
    return SummaryResult(output, dropped, structured.attempts, structured.usage)
