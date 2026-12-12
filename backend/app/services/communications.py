"""Communication store (8B): sessions, message logs and the organization's timeline.

Dispatch (8G) and, later, inbound webhooks (9, 10, 11) write here through ``record_message``;
nothing else inserts communication logs. A provider message id is unique per channel kind, so a
webhook delivered twice cannot create two rows (``DuplicateMessage``).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.campaign import CampaignTarget
from app.models.communication import (
    CommunicationLog,
    ConversationSession,
    Direction,
    MessageStatus,
    SessionStatus,
)
from app.models.conversation import MessageClassification
from app.models.lead import Lead
from app.models.message_draft import MessageDraft, SendDecision
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.services.merge import MergeContext, MoveRowsMergeHandler, register_merge_handler
from app.services.tenancy import get_scoped, scoped_select


class DuplicateMessage(AppError):
    def __init__(self, channel: str, provider_message_id: str) -> None:
        super().__init__(
            "duplicate_message",
            f"A {channel} message with provider id {provider_message_id} is already recorded.",
            409,
        )


def now() -> datetime:
    return datetime.now(UTC)


async def open_session(
    session: AsyncSession, org: Organization, contact: OrganizationContact | None
) -> ConversationSession:
    """The open conversation with this organization and contact, created when missing."""
    statement = scoped_select(ConversationSession, org.workspace_id).where(
        ConversationSession.organization_id == org.id,
        ConversationSession.status == SessionStatus.OPEN.value,
    )
    statement = statement.where(
        ConversationSession.contact_id == contact.id
        if contact
        else ConversationSession.contact_id.is_(None)
    )
    found = await session.scalar(statement.order_by(ConversationSession.created_at.desc()))
    if found is not None:
        return found
    lead = await session.scalar(
        scoped_select(Lead, org.workspace_id).where(
            Lead.organization_id == org.id, Lead.archived_at.is_(None)
        )
    )
    conversation = ConversationSession(
        workspace_id=org.workspace_id,
        organization_id=org.id,
        contact_id=contact.id if contact else None,
        lead_id=lead.id if lead else None,
    )
    session.add(conversation)
    await session.flush()
    return conversation


async def record_message(
    session: AsyncSession,
    org: Organization,
    *,
    channel: str,
    direction: str,
    body: str,
    contact: OrganizationContact | None = None,
    status: str | None = None,
    subject: str | None = None,
    address: str | None = None,
    sender_address: str | None = None,
    provider: str | None = None,
    provider_message_id: str | None = None,
    channel_id: uuid.UUID | None = None,
    draft_id: uuid.UUID | None = None,
    campaign_id: uuid.UUID | None = None,
    occurred_at: datetime | None = None,
    data: dict[str, Any] | None = None,
) -> CommunicationLog:
    """Insert one message into the organization's conversation. Flushes, no commit."""
    Direction(direction)
    conversation = await open_session(session, org, contact)
    when = occurred_at or now()
    inbound = direction == Direction.INBOUND.value
    log = CommunicationLog(
        workspace_id=org.workspace_id,
        organization_id=org.id,
        contact_id=contact.id if contact else None,
        session_id=conversation.id,
        channel_id=channel_id,
        channel=channel,
        direction=direction,
        status=status or (MessageStatus.RECEIVED.value if inbound else MessageStatus.QUEUED.value),
        provider=provider,
        provider_message_id=provider_message_id,
        address=address,
        sender_address=sender_address,
        subject=subject,
        body=body,
        draft_id=draft_id,
        campaign_id=campaign_id,
        occurred_at=when,
        received_at=when if inbound else None,
        data=data or {},
    )
    try:
        # Add inside the savepoint: begin_nested() flushes pending rows first, and a duplicate
        # must only undo this insert, not the caller's transaction.
        async with session.begin_nested():
            session.add(log)
            await session.flush()
    except IntegrityError:
        if provider_message_id is not None:
            raise DuplicateMessage(channel, provider_message_id) from None
        raise
    conversation.last_message_at = when
    if inbound and (conversation.last_inbound_at is None or when > conversation.last_inbound_at):
        conversation.last_inbound_at = when
    await session.flush()
    return log


async def timeline(
    session: AsyncSession,
    org: Organization,
    *,
    channel: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[CommunicationLog], int]:
    """Every message with the organization, all channels merged, newest first."""
    statement = scoped_select(CommunicationLog, org.workspace_id).where(
        CommunicationLog.organization_id == org.id
    )
    if channel:
        statement = statement.where(CommunicationLog.channel == channel)
    total = await session.scalar(statement.with_only_columns(func.count()).order_by(None)) or 0
    rows = await session.scalars(
        statement.order_by(CommunicationLog.occurred_at.desc(), CommunicationLog.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(rows), total


async def get_log(
    session: AsyncSession, workspace_id: uuid.UUID, log_id: uuid.UUID
) -> CommunicationLog:
    log = await get_scoped(session, CommunicationLog, log_id, workspace_id)
    if log is None:
        raise AppError("message_not_found", "Message not found.", 404)
    return log


# --- Organization merges (2G) -------------------------------------------------------------------


class CampaignTargetsMergeHandler:
    """Targets move to the winner unless the winner is already in that campaign (each campaign
    has an organization once); those stay on the loser, which is merged and never contacted."""

    table = "campaign_targets"

    async def merge(self, ctx: MergeContext) -> dict[str, Any]:
        winner_campaigns = set(
            await ctx.session.scalars(
                scoped_select(CampaignTarget, ctx.workspace_id)
                .where(CampaignTarget.organization_id == ctx.winner.id)
                .with_only_columns(CampaignTarget.campaign_id)
            )
        )
        moved = []
        for target in await ctx.session.scalars(
            scoped_select(CampaignTarget, ctx.workspace_id).where(
                CampaignTarget.organization_id == ctx.loser.id
            )
        ):
            if target.campaign_id in winner_campaigns:
                continue
            target.organization_id = ctx.winner.id
            moved.append(str(target.id))
        await ctx.session.flush()
        return {"moved": moved}

    async def revert(self, ctx: MergeContext, data: dict[str, Any]) -> None:
        for target_id in data.get("moved", []):
            target = await get_scoped(
                ctx.session, CampaignTarget, uuid.UUID(target_id), ctx.workspace_id
            )
            if target is not None and target.organization_id == ctx.winner.id:
                target.organization_id = ctx.loser.id
        await ctx.session.flush()


for _model in (
    ConversationSession,
    CommunicationLog,
    MessageDraft,
    SendDecision,
    MessageClassification,
):
    register_merge_handler(MoveRowsMergeHandler(_model))
register_merge_handler(CampaignTargetsMergeHandler())
