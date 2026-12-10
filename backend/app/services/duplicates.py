"""Duplicate detection (2F). Suggests likely duplicate organizations and never merges anything.

Three signals, strongest first:

* same website domain (score 100)
* same phone number in E.164 form (score 95)
* similar normalized name in the same city (score = name similarity, at or above the threshold)

A name match without a city on either side is only trusted when the names are practically
identical, and is capped at ``UNKNOWN_CITY_MAX_SCORE``. Different cities never match on name alone.
Matching is pure Python over a lightweight snapshot of the workspace, so one query serves a whole
CSV file. Merged organizations (2G) are left out; the domains they handed to the surviving
organization as aliases count as its own.
"""

import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from rapidfuzz import fuzz
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models.organization import Organization
from app.models.organization_merge import OrganizationDomainAlias

DOMAIN_SCORE = 100
PHONE_SCORE = 95
UNKNOWN_CITY_MAX_SCORE = 75
UNKNOWN_CITY_MIN_SIMILARITY = 98

SAME_DOMAIN = "same_domain"
SAME_PHONE = "same_phone"
SIMILAR_NAME_SAME_CITY = "similar_name_same_city"
SAME_NAME_CITY_UNKNOWN = "same_name_city_unknown"


@dataclass(frozen=True)
class DuplicateConfig:
    name_threshold: int = 90
    max_results: int = 10

    @classmethod
    def from_settings(cls, settings: Settings) -> "DuplicateConfig":
        return cls(settings.duplicate_name_threshold, settings.duplicate_max_results)


@dataclass(frozen=True)
class Reason:
    code: str
    message: str


@dataclass
class Match:
    organization_id: uuid.UUID
    organization_name: str
    score: int
    reasons: list[Reason] = field(default_factory=list)


@dataclass(frozen=True)
class Probe:
    """What is known about the organization being checked. All values are already normalized."""

    normalized_name: str
    city: str | None = None
    domain: str | None = None
    phone_e164: str | None = None
    exclude_id: uuid.UUID | None = None

    @classmethod
    def from_columns(cls, columns: dict[str, Any], exclude_id: uuid.UUID | None = None) -> "Probe":
        return cls(
            normalized_name=str(columns["normalized_name"]),
            city=columns.get("city"),
            domain=columns.get("normalized_domain"),
            phone_e164=columns.get("phone_e164"),
            exclude_id=exclude_id,
        )

    @classmethod
    def from_organization(cls, org: Organization) -> "Probe":
        return cls(
            normalized_name=org.normalized_name,
            city=org.city,
            domain=org.normalized_domain,
            phone_e164=org.phone_e164,
            exclude_id=org.id,
        )


@dataclass(frozen=True)
class OrgSnapshot:
    id: uuid.UUID
    name: str
    comparable: str
    city_key: str | None
    city: str | None
    domain: str | None
    phone: str | None
    aliases: tuple[str, ...] = ()

    @property
    def domains(self) -> tuple[str, ...]:
        return ((self.domain,) if self.domain else ()) + self.aliases


def comparable_name(normalized_name: str) -> str:
    """Join runs of single letters so "a b c" (from "A.B.C.") equals "abc"."""
    tokens: list[str] = []
    run: list[str] = []
    for token in normalized_name.split():
        if len(token) == 1 and token.isalpha():
            run.append(token)
            continue
        if run:
            tokens.append("".join(run))
            run = []
        tokens.append(token)
    if run:
        tokens.append("".join(run))
    return " ".join(tokens)


def city_key(city: str | None) -> str | None:
    if city is None:
        return None
    key = " ".join(re.sub(r"[^\w]+", " ", city.casefold()).split())
    return key or None


def name_similarity(a: str, b: str) -> float:
    """0-100. The better of plain and word-order-insensitive similarity on comparable names."""
    left, right = comparable_name(a), comparable_name(b)
    return float(max(fuzz.ratio(left, right), fuzz.token_sort_ratio(left, right)))


class DuplicateIndex:
    def __init__(self, snapshots: list[OrgSnapshot], config: DuplicateConfig) -> None:
        self._config = config
        self._all = snapshots
        self._by_domain: dict[str, list[OrgSnapshot]] = {}
        self._by_phone: dict[str, list[OrgSnapshot]] = {}
        self._by_city: dict[str, list[OrgSnapshot]] = {}
        self._no_city: list[OrgSnapshot] = []
        for snap in snapshots:
            for domain in snap.domains:
                self._by_domain.setdefault(domain, []).append(snap)
            if snap.phone:
                self._by_phone.setdefault(snap.phone, []).append(snap)
            if snap.city_key:
                self._by_city.setdefault(snap.city_key, []).append(snap)
            else:
                self._no_city.append(snap)

    @classmethod
    async def load(
        cls, session: AsyncSession, workspace_id: uuid.UUID, config: DuplicateConfig | None = None
    ) -> "DuplicateIndex":
        rows = await session.execute(
            select(
                Organization.id,
                Organization.name,
                Organization.normalized_name,
                Organization.city,
                Organization.normalized_domain,
                Organization.phone_e164,
            ).where(
                Organization.workspace_id == workspace_id, Organization.merged_into_id.is_(None)
            )
        )
        alias_rows = await session.execute(
            select(OrganizationDomainAlias.organization_id, OrganizationDomainAlias.domain).where(
                OrganizationDomainAlias.workspace_id == workspace_id
            )
        )
        aliases: dict[uuid.UUID, list[str]] = {}
        for alias in alias_rows:
            aliases.setdefault(alias.organization_id, []).append(alias.domain)
        snapshots = [
            OrgSnapshot(
                id=row.id,
                name=row.name,
                comparable=comparable_name(row.normalized_name),
                city_key=city_key(row.city),
                city=row.city,
                domain=row.normalized_domain,
                phone=row.phone_e164,
                aliases=tuple(sorted(aliases.get(row.id, []))),
            )
            for row in rows
        ]
        return cls(snapshots, config or DuplicateConfig())

    def add(self, org: Organization) -> None:
        """Include an organization created after the index was loaded, e.g. earlier in a batch."""
        snap = OrgSnapshot(
            id=org.id,
            name=org.name,
            comparable=comparable_name(org.normalized_name),
            city_key=city_key(org.city),
            city=org.city,
            domain=org.normalized_domain,
            phone=org.phone_e164,
        )
        self._all.append(snap)
        for domain in snap.domains:
            self._by_domain.setdefault(domain, []).append(snap)
        if snap.phone:
            self._by_phone.setdefault(snap.phone, []).append(snap)
        if snap.city_key:
            self._by_city.setdefault(snap.city_key, []).append(snap)
        else:
            self._no_city.append(snap)

    def _candidates(self, probe: Probe, probe_city: str | None) -> list[OrgSnapshot]:
        if probe_city is None:
            return self._all
        pool: dict[uuid.UUID, OrgSnapshot] = {}
        buckets = (
            self._by_domain.get(probe.domain or "", []),
            self._by_phone.get(probe.phone_e164 or "", []),
            self._by_city.get(probe_city, []),
            self._no_city,
        )
        for bucket in buckets:
            for snap in bucket:
                pool[snap.id] = snap
        return list(pool.values())

    def find(self, probe: Probe) -> list[Match]:
        """Likely duplicates of ``probe``, best first, at most ``max_results``."""
        probe_city = city_key(probe.city)
        probe_name = comparable_name(probe.normalized_name)
        matches: list[Match] = []
        for snap in self._candidates(probe, probe_city):
            if snap.id == probe.exclude_id:
                continue
            reasons: list[tuple[int, Reason]] = []
            if probe.domain and probe.domain in snap.domains:
                reasons.append(
                    (DOMAIN_SCORE, Reason(SAME_DOMAIN, f"Same website ({probe.domain})."))
                )
            if probe.phone_e164 and snap.phone == probe.phone_e164:
                reasons.append((PHONE_SCORE, Reason(SAME_PHONE, "Same phone number.")))
            reasons.extend(self._name_reasons(probe_name, probe_city, snap))
            if reasons:
                reasons.sort(key=lambda item: -item[0])
                matches.append(
                    Match(
                        organization_id=snap.id,
                        organization_name=snap.name,
                        score=reasons[0][0],
                        reasons=[reason for _, reason in reasons],
                    )
                )
        matches.sort(
            key=lambda m: (-m.score, m.organization_name.casefold(), str(m.organization_id))
        )
        return matches[: self._config.max_results]

    def _name_reasons(
        self, probe_name: str, probe_city: str | None, snap: OrgSnapshot
    ) -> list[tuple[int, Reason]]:
        similarity = float(
            max(
                fuzz.ratio(probe_name, snap.comparable),
                fuzz.token_sort_ratio(probe_name, snap.comparable),
            )
        )
        if probe_city is not None and snap.city_key is not None:
            if probe_city != snap.city_key or similarity < self._config.name_threshold:
                return []
            score = round(similarity)
            return [
                (
                    score,
                    Reason(
                        SIMILAR_NAME_SAME_CITY,
                        f"Name is {score}% similar and both are in {snap.city}.",
                    ),
                )
            ]
        if similarity < max(self._config.name_threshold, UNKNOWN_CITY_MIN_SIMILARITY):
            return []
        score = min(round(similarity), UNKNOWN_CITY_MAX_SCORE)
        return [
            (
                score,
                Reason(
                    SAME_NAME_CITY_UNKNOWN,
                    f"Name is {round(similarity)}% similar; the city is missing on one of them.",
                ),
            )
        ]


async def find_duplicates(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    probe: Probe,
    config: DuplicateConfig | None = None,
) -> list[Match]:
    index = await DuplicateIndex.load(session, workspace_id, config)
    return index.find(probe)
