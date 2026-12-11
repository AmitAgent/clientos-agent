"""Industry packs API schemas (5E)."""

from typing import Literal

from pydantic import BaseModel


class IndustryPackSummary(BaseModel):
    industry: str
    name: str
    summary: str
    generic: bool
    sub_industries: list[str]
    departments: int
    workflows: int
    pain_points: int


class PackList(BaseModel):
    kind: Literal["hypotheses"]
    note: str
    items: list[IndustryPackSummary]


class DepartmentRead(BaseModel):
    id: str
    name: str
    description: str


class WorkflowRead(BaseModel):
    id: str
    name: str
    description: str
    departments: list[str]
    steps: list[str]


class PainPointRead(BaseModel):
    id: str
    status: Literal["hypothesis"]
    statement: str
    workflows: list[str]
    signals: list[str]
    questions: list[str]


class TermRead(BaseModel):
    term: str
    meaning: str


class IndustryPackRead(BaseModel):
    kind: Literal["hypotheses"]
    note: str
    version: int
    industry: str
    name: str
    summary: str
    generic: bool
    # The industry asked for, and whether the generic pack stood in for it.
    requested_industry: str | None
    fallback: bool
    sub_industries: list[str]
    departments: list[DepartmentRead]
    workflows: list[WorkflowRead]
    pain_points: list[PainPointRead]
    terminology: list[TermRead]
