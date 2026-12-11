"""Industry packs (5E): data-driven knowledge about how organizations in one industry work.

A pack is ``knowledge/packs/<industry>/pack.yaml`` where ``<industry>`` is a taxonomy id
(``knowledge/taxonomy.yaml``) or ``generic``, the fallback for every industry without its own pack.
Adding an industry needs only a new folder: no code names an industry.

A pack lists the industry's usual **departments**, **workflows** (which departments run them),
**pain points** and **terminology**. Pain points are *hypotheses*: common problems to ask about,
never facts about a particular organization, and the API labels them so. Each pain point says which
research signals would make it more likely and which discovery questions confirm it.

``load_packs`` validates everything (unknown keys, duplicate or malformed ids, references between
sections, the folder name, the taxonomy id, a required generic pack) and raises ``PackError`` naming
the file and the problem. ``pack_for(industry)`` returns the industry's pack or the generic one.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.core.config import BACKEND_DIR
from app.services.taxonomy import Taxonomy, get_taxonomy

PACKS_DIR = BACKEND_DIR.parent / "knowledge" / "packs"
GENERIC = "generic"
SLUG = re.compile(r"^[a-z][a-z0-9_]{1,59}$")
HYPOTHESIS_NOTE = (
    "Pain points are hypotheses about organizations in this industry, not findings about any one "
    "organization. Confirm each with the client before relying on it."
)


class PackError(ValueError):
    """A pack file is missing or malformed; the message names the file."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, frozen=True)


def _slug(value: str) -> str:
    if not SLUG.match(value):
        raise ValueError(f"'{value}' must be lowercase letters, digits and underscores")
    return value


class Department(_Strict):
    id: str
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=500)

    _id = field_validator("id")(_slug)


class Workflow(_Strict):
    id: str
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=600)
    departments: tuple[str, ...] = Field(min_length=1)
    steps: tuple[str, ...] = ()

    _id = field_validator("id")(_slug)


class PainPoint(_Strict):
    id: str
    statement: str = Field(min_length=1, max_length=400)
    workflows: tuple[str, ...] = ()
    # What in research makes this more likely (e.g. "fees paid only at the office").
    signals: tuple[str, ...] = ()
    # Questions that confirm or rule it out in a conversation.
    questions: tuple[str, ...] = Field(min_length=1)

    _id = field_validator("id")(_slug)


class Term(_Strict):
    term: str = Field(min_length=1, max_length=60)
    meaning: str = Field(min_length=1, max_length=300)


class IndustryPack(_Strict):
    version: Literal[1]
    industry: str
    name: str = Field(min_length=1, max_length=80)
    summary: str = Field(min_length=1, max_length=800)
    sub_industries: tuple[str, ...] = ()
    departments: tuple[Department, ...] = Field(min_length=1)
    workflows: tuple[Workflow, ...] = Field(min_length=1)
    pain_points: tuple[PainPoint, ...] = Field(min_length=1)
    terminology: tuple[Term, ...] = ()

    @property
    def is_generic(self) -> bool:
        return self.industry == GENERIC


def _check_references(pack: IndustryPack, taxonomy: Taxonomy) -> None:
    for section, items in (
        ("departments", pack.departments),
        ("workflows", pack.workflows),
        ("pain_points", pack.pain_points),
    ):
        ids = [item.id for item in items]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ValueError(f"duplicate {section} ids: {', '.join(duplicates)}")
    terms = [t.term.lower() for t in pack.terminology]
    if len(terms) != len(set(terms)):
        raise ValueError("duplicate terminology entries")

    departments = {d.id for d in pack.departments}
    for workflow in pack.workflows:
        missing = [d for d in workflow.departments if d not in departments]
        if missing:
            raise ValueError(f"workflow '{workflow.id}' names unknown departments: {missing}")
    workflows = {w.id for w in pack.workflows}
    for point in pack.pain_points:
        missing = [w for w in point.workflows if w not in workflows]
        if missing:
            raise ValueError(f"pain point '{point.id}' names unknown workflows: {missing}")

    if pack.is_generic:
        if pack.sub_industries:
            raise ValueError("the generic pack cannot list sub_industries")
        return
    industry = taxonomy.get(pack.industry)
    if industry is None or industry.id == "unknown":
        raise ValueError(f"industry '{pack.industry}' is not in knowledge/taxonomy.yaml")
    for sub in pack.sub_industries:
        if industry.sub(sub) is None:
            raise ValueError(f"sub-industry '{sub}' is not under '{pack.industry}' in the taxonomy")


def parse_pack(raw: Any, folder: str, taxonomy: Taxonomy) -> IndustryPack:
    if not isinstance(raw, dict):
        raise ValueError("the file must be a YAML mapping")
    try:
        pack = IndustryPack.model_validate(raw)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"]) or "pack"
        raise ValueError(f"{where}: {first['msg']}") from exc
    if pack.industry != folder:
        raise ValueError(f"industry '{pack.industry}' does not match its folder '{folder}'")
    _check_references(pack, taxonomy)
    return pack


def load_packs(root: Path = PACKS_DIR, taxonomy: Taxonomy | None = None) -> dict[str, IndustryPack]:
    taxonomy = taxonomy or get_taxonomy()
    if not root.is_dir():
        raise PackError(f"{root} does not exist")
    packs: dict[str, IndustryPack] = {}
    for folder in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")):
        path = folder / "pack.yaml"
        if not path.is_file():
            raise PackError(f"{folder}: missing pack.yaml")
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
            packs[folder.name] = parse_pack(raw, folder.name, taxonomy)
        except (yaml.YAMLError, ValueError) as exc:
            raise PackError(f"{path}: {exc}") from exc
    if GENERIC not in packs:
        raise PackError(f"{root}: a '{GENERIC}' pack is required as the fallback")
    return packs


@lru_cache(maxsize=1)
def get_packs() -> dict[str, IndustryPack]:
    return load_packs()


def pack_for(industry: str | None, packs: dict[str, IndustryPack] | None = None) -> IndustryPack:
    """The industry's own pack, or the generic one (also for ``unknown`` and ``None``)."""
    packs = packs if packs is not None else get_packs()
    return packs.get(industry or "", packs[GENERIC])
