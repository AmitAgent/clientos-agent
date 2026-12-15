"""Duplicate merge API (2G). Merging is always an explicit request; nothing merges automatically."""

import uuid

from fastapi import APIRouter
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace
from app.api.organizations import DOMAIN_INDEX, Session, _get_organization
from app.core.errors import AppError
from app.core.events import ORGANIZATION_MERGE_REVERTED, ORGANIZATION_MERGED, dispatcher
from app.core.permissions import Authorized
from app.models.organization import Organization
from app.models.organization_merge import OrganizationMerge
from app.schemas.merge import MergeRead, MergeRequest, MergeResult
from app.schemas.organization import OrganizationRead
from app.services.merge import merge_organizations, revert_merge
from app.services.tenancy import scoped_select

router = APIRouter(prefix="/organizations", tags=["organizations"], dependencies=Authorized)


def _to_read(merge: OrganizationMerge, names: dict[uuid.UUID, str]) -> MergeRead:
    contacts = merge.handler_data.get("organization_contacts", {})
    aliases = merge.handler_data.get("organization_domain_aliases", {})
    return MergeRead(
        id=merge.id,
        winner_id=merge.winner_id,
        loser_id=merge.loser_id,
        winner_name=names.get(merge.winner_id, ""),
        loser_name=names.get(merge.loser_id, ""),
        merged_by_id=merge.merged_by_id,
        field_choices=merge.field_choices,
        contacts_moved=len(contacts.get("moved", [])),
        contacts_combined=len(contacts.get("combined", [])),
        aliases_added=list(aliases.get("added", [])),
        created_at=merge.created_at,
        reverted_at=merge.reverted_at,
        reverted_by_id=merge.reverted_by_id,
    )


async def _commit(session: AsyncSession) -> None:
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise _domain_conflict(exc) from exc


def _domain_conflict(exc: IntegrityError) -> Exception:
    if DOMAIN_INDEX in str(exc.orig):
        return AppError(
            "duplicate_domain",
            "Another active organization now uses this website domain. Change it and try again.",
            409,
        )
    return exc


async def _result(
    session: AsyncSession, workspace_id: uuid.UUID, merge: OrganizationMerge, conflicts: list[str]
) -> MergeResult:
    winner = await _get_organization(session, merge.winner_id, workspace_id)
    loser = await _get_organization(session, merge.loser_id, workspace_id)
    await session.refresh(winner)
    await session.refresh(loser)
    await session.refresh(merge)
    names = {winner.id: winner.name, loser.id: loser.name}
    return MergeResult(
        merge=_to_read(merge, names),
        winner=OrganizationRead.model_validate(winner),
        loser=OrganizationRead.model_validate(loser),
        conflicts=conflicts,
    )


@router.post("/merges/{merge_id}/revert", response_model=MergeResult)
async def undo_merge(
    merge_id: uuid.UUID, workspace: CurrentWorkspace, user: CurrentUser, session: Session
) -> MergeResult:
    """Undo a merge. The loser becomes an active organization again with its contacts back."""
    try:
        merge, conflicts = await revert_merge(session, workspace.id, merge_id, user.id)
    except IntegrityError as exc:
        await session.rollback()
        raise _domain_conflict(exc) from exc
    await _commit(session)
    await dispatcher.publish(
        ORGANIZATION_MERGE_REVERTED,
        {
            "merge_id": str(merge.id),
            "winner_id": str(merge.winner_id),
            "loser_id": str(merge.loser_id),
            "workspace_id": str(workspace.id),
        },
    )
    return await _result(session, workspace.id, merge, conflicts)


@router.post("/{org_id}/merge", response_model=MergeResult)
async def merge_into(
    org_id: uuid.UUID,
    body: MergeRequest,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
) -> MergeResult:
    """Merge ``body.loser_id`` into the organization in the path, which survives."""
    try:
        merge = await merge_organizations(
            session,
            workspace.id,
            org_id,
            body.loser_id,
            {str(k): v for k, v in body.fields.items()},
            user.id,
        )
    except IntegrityError as exc:
        await session.rollback()
        raise _domain_conflict(exc) from exc
    await _commit(session)
    await dispatcher.publish(
        ORGANIZATION_MERGED,
        {
            "merge_id": str(merge.id),
            "winner_id": str(merge.winner_id),
            "loser_id": str(merge.loser_id),
            "workspace_id": str(workspace.id),
        },
    )
    return await _result(session, workspace.id, merge, [])


@router.get("/{org_id}/merges", response_model=list[MergeRead])
async def list_merges(
    org_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> list[MergeRead]:
    """Merge history of an organization, as the survivor or as the merged one. Newest first."""
    org = await _get_organization(session, org_id, workspace.id)
    merges = list(
        await session.scalars(
            scoped_select(OrganizationMerge, workspace.id)
            .where(or_(OrganizationMerge.winner_id == org.id, OrganizationMerge.loser_id == org.id))
            .order_by(OrganizationMerge.created_at.desc(), OrganizationMerge.id)
        )
    )
    ids = {m.winner_id for m in merges} | {m.loser_id for m in merges}
    names: dict[uuid.UUID, str] = {}
    if ids:
        rows = await session.execute(
            scoped_select(Organization, workspace.id)
            .with_only_columns(Organization.id, Organization.name)
            .where(Organization.id.in_(ids))
        )
        names = {row.id: row.name for row in rows}
    return [_to_read(m, names) for m in merges]
