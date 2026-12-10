"""Discovery runs (2J): ask a provider, de-duplicate, and insert what is new.

A run calls its provider exactly once (the provider pages and enforces the cost cap itself), then
looks at every result:

* **duplicate**: same provider id as an earlier discovery, a domain the workspace already owns
  (also through a merge alias), or any 2F duplicate signal; nothing is inserted;
* **invalid**: no usable name;
* **created**: inserted with ``source="discovery"`` and ``source_ref="<provider>:<id>"``.

Results that are new to each other are also compared, so one run cannot insert the same
organization twice. Every outcome is recorded on the run.
"""

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import ORGANIZATION_CREATED, dispatcher
from app.integrations.discovery.base import DiscoveryProvider
from app.models.discovery_run import DiscoveryRun, DiscoveryRunStatus, StopReason
from app.models.organization import Organization
from app.schemas.discovery import DiscoveredOrganization, DiscoveryCriteria, DiscoveryResult
from app.services.duplicates import DuplicateConfig, DuplicateIndex, Probe
from app.services.merge import domain_alias_owner
from app.services.normalization import normalize_name, normalize_phone, normalize_website

DISCOVERY_SOURCE = "discovery"
BATCH_SIZE = 25

Progress = Callable[[int], Awaitable[None]]


def source_ref(org: DiscoveredOrganization) -> str:
    return f"{org.source}:{org.source_ref}"[:255]


def organization_columns(org: DiscoveredOrganization, region: str) -> dict[str, Any]:
    """Columns for a new organization. A website or phone that does not normalize is dropped
    rather than rejecting the whole result; a name that does not normalize raises ValueError."""
    columns: dict[str, Any] = {
        "name": org.name,
        "normalized_name": normalize_name(org.name),
        "industry": org.industry,
        "address": org.address,
        "city": org.city,
        "state": org.state,
        "country": org.country,
        "source": DISCOVERY_SOURCE,
        "source_ref": source_ref(org),
        "notes": org.attribution,
    }
    if org.website:
        try:
            columns["website"], columns["normalized_domain"] = normalize_website(org.website)
        except ValueError:
            pass
    if org.phone:
        try:
            columns["phone_e164"] = normalize_phone(org.phone, region)
        except ValueError:
            pass
    return columns


def stop_reason(result: DiscoveryResult, quantity: int) -> StopReason:
    if result.truncated:
        return StopReason.COST_CAP
    if len(result.organizations) >= quantity:
        return StopReason.QUANTITY_REACHED
    return StopReason.NO_MORE_RESULTS


def _duplicate(
    outcome: dict[str, Any], org_id: uuid.UUID | None, name: str | None, reason: str
) -> None:
    outcome.update(
        status="duplicate",
        duplicate_of_id=str(org_id) if org_id else None,
        duplicate_of_name=name,
        reason=reason,
    )


async def _known_refs(
    session: AsyncSession, workspace_id: uuid.UUID, refs: list[str]
) -> dict[str, tuple[uuid.UUID, str]]:
    if not refs:
        return {}
    rows = await session.execute(
        select(Organization.source_ref, Organization.id, Organization.name).where(
            Organization.workspace_id == workspace_id,
            Organization.source == DISCOVERY_SOURCE,
            Organization.source_ref.in_(refs),
        )
    )
    return {row.source_ref: (row.id, row.name) for row in rows}


async def execute_run(
    session: AsyncSession,
    run: DiscoveryRun,
    provider: DiscoveryProvider,
    region: str,
    duplicate_config: DuplicateConfig | None = None,
    progress: Progress | None = None,
) -> DiscoveryRun:
    """Run discovery for ``run`` and record the outcome. Commits as it goes."""
    run.status = DiscoveryRunStatus.RUNNING.value
    run.started_at = datetime.now(UTC)
    await session.commit()

    criteria = DiscoveryCriteria.model_validate(run.criteria)
    result = await provider.discover(criteria)
    run.results_count = len(result.organizations)
    run.calls_made = result.calls_made
    run.estimated_cost_usd = Decimal(str(result.estimated_cost_usd))
    run.truncated = result.truncated
    run.stop_reason = stop_reason(result, criteria.quantity).value
    await session.commit()
    if progress:
        await progress(30)

    workspace_id = run.workspace_id
    known = await _known_refs(session, workspace_id, [source_ref(o) for o in result.organizations])
    index = await DuplicateIndex.load(session, workspace_id, duplicate_config)
    outcomes: list[dict[str, Any]] = []
    created_ids: list[uuid.UUID] = []
    total = len(result.organizations)

    for number, found in enumerate(result.organizations, start=1):
        outcome: dict[str, Any] = {
            "name": found.name,
            "source_ref": source_ref(found),
            "city": found.city,
            "website": found.website,
            "status": "created",
            "organization_id": None,
            "duplicate_of_id": None,
            "duplicate_of_name": None,
            "reason": None,
        }
        outcomes.append(outcome)

        if outcome["source_ref"] in known:
            org_id, name = known[outcome["source_ref"]]
            _duplicate(outcome, org_id, name, "Found by an earlier discovery run.")
            continue
        try:
            columns = organization_columns(found, region)
        except ValueError as exc:
            outcome.update(status="invalid", reason=str(exc))
            continue

        domain = columns.get("normalized_domain")
        if domain and (owner := await domain_alias_owner(session, workspace_id, domain)):
            _duplicate(outcome, owner, None, f"Website {domain} belongs to an organization here.")
            continue
        matches = index.find(Probe.from_columns(columns))
        if matches:
            best = matches[0]
            _duplicate(
                outcome, best.organization_id, best.organization_name, best.reasons[0].message
            )
            continue

        org = Organization(workspace_id=workspace_id, **columns)
        try:
            async with session.begin_nested():
                session.add(org)
                await session.flush()
        except IntegrityError:
            _duplicate(outcome, None, None, "An organization with this website already exists.")
            continue
        index.add(org)
        known[outcome["source_ref"]] = (org.id, org.name)
        outcome["organization_id"] = str(org.id)
        created_ids.append(org.id)

        if number % BATCH_SIZE == 0:
            await _save_progress(session, run, outcomes)
            if progress:
                await progress(30 + int(65 * number / total))

    await _save_progress(session, run, outcomes)
    run.status = DiscoveryRunStatus.SUCCEEDED.value
    run.finished_at = datetime.now(UTC)
    await session.commit()
    for org_id in created_ids:
        await dispatcher.publish(
            ORGANIZATION_CREATED,
            {"organization_id": str(org_id), "workspace_id": str(workspace_id)},
        )
    return run


async def _save_progress(
    session: AsyncSession, run: DiscoveryRun, outcomes: list[dict[str, Any]]
) -> None:
    run.results = [dict(o) for o in outcomes]
    run.created_count = sum(o["status"] == "created" for o in outcomes)
    run.duplicate_count = sum(o["status"] == "duplicate" for o in outcomes)
    run.invalid_count = sum(o["status"] == "invalid" for o in outcomes)
    await session.commit()
