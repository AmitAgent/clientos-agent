"""Shared inputs and checks for the builder agents (6B-6K).

Builder agents are pure functions of a ``BuilderContext`` (the organization, its profile, its usable
research claims and its industry pack) plus the previous stages' artifacts. They never read or
write the database: ``services.builder`` loads the context, calls them and stores the results.

Claims are shown numbered; agents cite claims by number and the post-checks map numbers back to
claims, dropping numbers that do not exist. A citation of a ``sourced`` or ``confirmed`` claim makes
an item ``sourced``; anything else is a ``hypothesis``.

Numbers: every figure in builder output must come with a labelled ``Assumption`` (low, base and high
value, a unit and a basis). ``label_numbers`` adds an explicit "unsourced figure" assumption for any
number the model wrote in free text without one, so no number is ever presented unlabelled.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.agents.org_research.extract import OrgBrief, where
from app.services.industry_packs import IndustryPack

SOURCED_STATUSES = frozenset({"sourced", "confirmed"})
USABLE_STATUSES = frozenset({"sourced", "inferred", "confirmed"})
MAX_CLAIMS = 60
Basis = Literal["sourced", "hypothesis"]


@dataclass(frozen=True)
class ContextClaim:
    text: str
    category: str
    status: str
    id: uuid.UUID | None = None


@dataclass
class BuilderContext:
    org: OrgBrief
    pack: IndustryPack
    industry: str | None = None
    sub_industry: str | None = None
    claims: list[ContextClaim] = field(default_factory=list)
    known: list[str] = field(default_factory=list)  # profile summary_known statements
    size: str | None = None  # "1100-1300 students"
    digital_maturity: str | None = None

    def usable_claims(self) -> list[ContextClaim]:
        return [c for c in self.claims if c.status in USABLE_STATUSES][:MAX_CLAIMS]

    def prompt_vars(self) -> dict[str, Any]:
        claims = self.usable_claims()
        return {
            "organization": {
                "name": self.org.name,
                "where": where(self.org),
                "industry": self.industry or "unknown",
                "sub_industry": self.sub_industry or "",
                "size": self.size or "",
                "digital_maturity": self.digital_maturity or "unknown",
                "known": self.known,
            },
            "claims": [
                {"n": n, "category": c.category, "status": c.status, "text": c.text}
                for n, c in enumerate(claims, start=1)
            ],
            "pack": {
                "name": self.pack.name,
                "generic": self.pack.is_generic,
                "summary": self.pack.summary,
                "departments": [d.model_dump() for d in self.pack.departments],
                "workflows": [w.model_dump() for w in self.pack.workflows],
                "pain_points": [p.model_dump() for p in self.pack.pain_points],
                "terminology": [t.model_dump() for t in self.pack.terminology],
            },
        }


def cited(numbers: Sequence[int], claims: Sequence[ContextClaim]) -> list[ContextClaim]:
    seen: set[int] = set()
    found = []
    for n in numbers:
        if 1 <= n <= len(claims) and n not in seen:
            seen.add(n)
            found.append(claims[n - 1])
    return found


def basis_of(claims: Sequence[ContextClaim]) -> Basis:
    return "sourced" if any(c.status in SOURCED_STATUSES for c in claims) else "hypothesis"


def claim_ids(claims: Sequence[ContextClaim]) -> list[str]:
    return [str(c.id) for c in claims if c.id is not None]


# --- Assumptions and numbers --------------------------------------------------------------------


class Assumption(BaseModel):
    """A labelled figure. ``low <= base <= high``; ``basis`` says where it comes from."""

    name: str = Field(min_length=1, max_length=120)
    low: float = Field(ge=0)
    base: float = Field(ge=0)
    high: float = Field(ge=0)
    unit: str = Field(default="", max_length=40)
    basis: Literal["assumption", "sourced", "confirmed"] = "assumption"
    note: str = Field(default="", max_length=300)

    @model_validator(mode="after")
    def _ordered(self) -> Assumption:
        low, base, high = sorted((self.low, self.base, self.high))
        object.__setattr__(self, "low", low)
        object.__setattr__(self, "base", base)
        object.__setattr__(self, "high", high)
        return self

    def as_dict(self) -> dict[str, Any]:
        return {
            **self.model_dump(),
            "label": "assumption" if self.basis == "assumption" else self.basis,
        }


NUMBER = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)*)(\s?%|x\b)?")


def numbers_in(text: str) -> list[str]:
    return [m.group(1).replace(",", "") for m in NUMBER.finditer(text or "")]


def _covered(number: str, assumptions: Sequence[Assumption], sources: Sequence[str]) -> bool:
    try:
        value = float(number)
    except ValueError:
        return True
    for a in assumptions:
        if value in (a.low, a.base, a.high):
            return True
    return any(number in numbers_in(text) for text in sources)


def label_numbers(
    texts: Sequence[str], assumptions: list[Assumption], sources: Sequence[str] = ()
) -> list[str]:
    """Add an assumption for every number in ``texts`` that neither an assumption nor a cited
    source contains. Returns the numbers that were labelled this way."""
    added: list[str] = []
    for text in texts:
        for number in numbers_in(text):
            if number in added or _covered(number, assumptions, sources):
                continue
            value = float(number)
            assumptions.append(
                Assumption(
                    name=f"Figure {number} used in the text",
                    low=value,
                    base=value,
                    high=value,
                    basis="assumption",
                    note="Stated without a source. Treat as an assumption until confirmed.",
                )
            )
            added.append(number)
    return added


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


__all__ = [
    "Assumption",
    "Basis",
    "BuilderContext",
    "ContextClaim",
    "OrgBrief",
    "basis_of",
    "cited",
    "claim_ids",
    "label_numbers",
    "norm",
    "numbers_in",
]
