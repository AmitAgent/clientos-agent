"""Deterministic fake discovery provider (2H) for tests and local development.

The same criteria always return the same organizations, with no network and no cost. Websites use
the reserved ``.example`` top-level domain, so nothing generated can point at a real site.
"""

from __future__ import annotations

import hashlib
import re

from app.core.config import Settings
from app.integrations.discovery.base import register_provider
from app.schemas.discovery import DiscoveredOrganization, DiscoveryCriteria, DiscoveryResult

NAME = "fake"
PREFIXES = (
    "Sunrise", "Green Valley", "Lotus", "Silver Oak", "Riverside", "Harmony", "Bluebell",
    "Crescent", "Evergreen", "Northstar", "Maple", "Summit", "Heritage", "Pioneer", "Lakeside",
    "Golden Gate", "Orchid", "Banyan", "Starlight", "Meadow",
)  # fmt: skip
STREETS = ("Station Road", "Main Road", "Gandhi Marg", "Park Street", "Market Lane", "Ring Road")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")


def _title(text: str) -> str:
    return " ".join(word[:1].upper() + word[1:] for word in text.split())


def criteria_key(criteria: DiscoveryCriteria) -> str:
    """A short stable digest of the criteria, ignoring case, spacing and quantity."""
    parts = [
        criteria.industry,
        criteria.location,
        criteria.target_type or "",
        *sorted(k.casefold() for k in criteria.keywords),
    ]
    if criteria.area:
        parts.append(criteria.area.model_dump_json())
    text = "|".join(" ".join(p.casefold().split()) for p in parts)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


class FakeDiscoveryProvider:
    name = NAME

    async def discover(self, criteria: DiscoveryCriteria) -> DiscoveryResult:
        key = criteria_key(criteria)
        city = criteria.location.split(",")[0].strip()
        kind = _title(criteria.target_type or criteria.industry)
        keyword = f"{_title(criteria.keywords[0])} " if criteria.keywords else ""
        offset = int(key, 16) % len(PREFIXES)

        found = []
        for i in range(criteria.quantity):
            prefix = PREFIXES[(offset + i) % len(PREFIXES)]
            round_ = i // len(PREFIXES)
            suffix = f" {round_ + 1}" if round_ else ""
            name = f"{prefix} {keyword}{kind}{suffix}"
            found.append(
                DiscoveredOrganization(
                    name=name,
                    source=NAME,
                    source_ref=f"{key}:{i}",
                    industry=criteria.industry,
                    website=f"https://{_slug(name)}-{_slug(city)}.example",
                    address=f"{(i * 7) % 90 + 1} {STREETS[i % len(STREETS)]}, {city}",
                    city=city,
                    provider_category=criteria.target_type,
                )
            )
        return DiscoveryResult(organizations=found)


def _factory(settings: Settings) -> FakeDiscoveryProvider:
    return FakeDiscoveryProvider()


register_provider(NAME, _factory)
