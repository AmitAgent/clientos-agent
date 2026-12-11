"""Industry taxonomy (4E): ``knowledge/taxonomy.yaml``, loaded and checked once per process."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.core.config import BACKEND_DIR

TAXONOMY_PATH = BACKEND_DIR.parent / "knowledge" / "taxonomy.yaml"
UNKNOWN = "unknown"
ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")


class TaxonomyError(Exception):
    """The taxonomy file is missing or malformed."""


@dataclass(frozen=True)
class SubIndustry:
    id: str
    label: str
    description: str


@dataclass(frozen=True)
class Industry:
    id: str
    label: str
    description: str
    sub_industries: tuple[SubIndustry, ...]

    def sub(self, sub_id: str | None) -> SubIndustry | None:
        return next((s for s in self.sub_industries if s.id == sub_id), None)


@dataclass(frozen=True)
class Taxonomy:
    version: int
    industries: tuple[Industry, ...]

    def get(self, industry_id: str | None) -> Industry | None:
        return next((i for i in self.industries if i.id == industry_id), None)

    def prompt_items(self) -> list[dict[str, Any]]:
        """Plain data for a prompt template."""
        return [
            {
                "id": i.id,
                "label": i.label,
                "description": i.description,
                "subs": [
                    {"id": s.id, "label": s.label, "description": s.description}
                    for s in i.sub_industries
                ],
            }
            for i in self.industries
        ]


def _text(item: dict[str, Any], key: str, where: str) -> str:
    value = item.get(key)
    if not isinstance(value, str) or not value.strip():
        raise TaxonomyError(f"{where}: '{key}' must be a non-empty string.")
    return value.strip()


def _id(item: dict[str, Any], where: str, seen: set[str]) -> str:
    value = _text(item, "id", where)
    if not ID_PATTERN.match(value):
        raise TaxonomyError(f"{where}: id '{value}' must be lowercase letters, digits and _.")
    if value in seen:
        raise TaxonomyError(f"{where}: id '{value}' is used twice.")
    seen.add(value)
    return value


def parse_taxonomy(data: Any, source: str = "taxonomy") -> Taxonomy:
    if not isinstance(data, dict) or not isinstance(data.get("industries"), list):
        raise TaxonomyError(f"{source}: needs a list under 'industries'.")
    seen: set[str] = set()
    industries = []
    for n, raw in enumerate(data["industries"], start=1):
        if not isinstance(raw, dict):
            raise TaxonomyError(f"{source}: industry {n} must be a mapping.")
        where = f"{source}: industry {n}"
        industry_id = _id(raw, where, seen)
        subs_raw = raw.get("sub_industries") or []
        if not isinstance(subs_raw, list):
            raise TaxonomyError(f"{where}: 'sub_industries' must be a list.")
        subs = []
        for m, sub in enumerate(subs_raw, start=1):
            if not isinstance(sub, dict):
                raise TaxonomyError(f"{where}, sub-industry {m} must be a mapping.")
            sub_where = f"{where}, sub-industry {m}"
            subs.append(
                SubIndustry(
                    _id(sub, sub_where, seen),
                    _text(sub, "label", sub_where),
                    _text(sub, "description", sub_where),
                )
            )
        industries.append(
            Industry(
                industry_id,
                _text(raw, "label", where),
                _text(raw, "description", where),
                tuple(subs),
            )
        )
    unknown = next((i for i in industries if i.id == UNKNOWN), None)
    if unknown is None:
        raise TaxonomyError(f"{source}: the industry '{UNKNOWN}' is required.")
    if unknown.sub_industries:
        raise TaxonomyError(f"{source}: '{UNKNOWN}' must not have sub-industries.")
    version = data.get("version", 1)
    if not isinstance(version, int):
        raise TaxonomyError(f"{source}: 'version' must be an integer.")
    return Taxonomy(version, tuple(industries))


def load_taxonomy(path: Path = TAXONOMY_PATH) -> Taxonomy:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise TaxonomyError(f"The taxonomy file {path} does not exist.") from exc
    except yaml.YAMLError as exc:
        raise TaxonomyError(f"{path} is not valid YAML: {exc}") from exc
    return parse_taxonomy(data, str(path))


@lru_cache(maxsize=1)
def get_taxonomy() -> Taxonomy:
    return load_taxonomy()
