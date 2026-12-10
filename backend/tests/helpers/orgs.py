"""Sample organization fixtures (3F). See tests/fixtures/orgs/README.md."""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

ORGS_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "orgs"


@dataclass(frozen=True)
class ExpectedFact:
    category: str
    contains: str
    page: str


@dataclass(frozen=True)
class SampleOrg:
    slug: str
    organization: dict[str, Any]
    pages: dict[str, str]  # page name ("index", "about") -> saved text
    expected: tuple[ExpectedFact, ...]
    absent: tuple[str, ...]

    @property
    def name(self) -> str:
        return str(self.organization["name"])

    @property
    def website(self) -> str:
        return str(self.organization["website"])

    def page_url(self, page: str) -> str:
        return self.website if page == "index" else f"{self.website}/{page}"


def org_slugs() -> list[str]:
    return sorted(p.name for p in ORGS_DIR.iterdir() if (p / "org.json").is_file())


@cache
def load_org(slug: str) -> SampleOrg:
    folder = ORGS_DIR / slug
    data = json.loads((folder / "org.json").read_text(encoding="utf-8"))
    pages = {
        p.stem: p.read_text(encoding="utf-8").strip()
        for p in sorted((folder / "pages").glob("*.txt"))
    }
    return SampleOrg(
        slug=slug,
        organization=data["organization"],
        pages=pages,
        expected=tuple(ExpectedFact(**fact) for fact in data["expected"]),
        absent=tuple(data.get("absent", [])),
    )


def all_orgs() -> list[SampleOrg]:
    return [load_org(slug) for slug in org_slugs()]
