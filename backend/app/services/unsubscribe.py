"""Unsubscribe (9D): signed links, and what an unsubscribe does.

A token is ``<payload>.<signature>``: base64url JSON (workspace, organization, contact, address,
message) and an HMAC-SHA256 with a key derived from ``JWT_SECRET``. Tokens do not expire: an
unsubscribe link must keep working. A changed byte fails the signature.

``unsubscribe()``:

1. suppresses the address on every channel (source ``unsubscribe``);
2. moves the organization's lead to Do not contact, which blocks the whole organization (8A);
3. cancels queued messages and drafts to that organization, and marks its open campaign targets
   ``declined``.

The public page (``api/public_unsubscribe.py``) needs no login.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.models.assisted_task import AssistedTask, TaskStatus
from app.models.campaign import CampaignTarget, TargetStatus
from app.models.communication import CommunicationLog, Direction, MessageStatus
from app.models.message_draft import DraftStatus, MessageDraft
from app.models.organization import Organization
from app.models.suppression_record import SuppressionSource
from app.services import consent, leads
from app.services.lead_stages import EXITS, LeadStage, parse
from app.services.tenancy import get_scoped

logger = logging.getLogger(__name__)

OPEN_TARGETS = (
    TargetStatus.PENDING.value,
    TargetStatus.DRAFTED.value,
    TargetStatus.APPROVED.value,
)


@dataclass(frozen=True)
class UnsubscribeToken:
    workspace_id: uuid.UUID
    organization_id: uuid.UUID
    address: str
    contact_id: uuid.UUID | None = None
    log_id: uuid.UUID | None = None


def _key(settings: Settings) -> bytes:
    return hmac.new(settings.jwt_secret.encode(), b"clientos-unsubscribe-v1", "sha256").digest()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def make_token(token: UnsubscribeToken, settings: Settings) -> str:
    payload: dict[str, Any] = {
        "w": str(token.workspace_id),
        "o": str(token.organization_id),
        "e": token.address.lower(),
    }
    if token.contact_id:
        payload["c"] = str(token.contact_id)
    if token.log_id:
        payload["l"] = str(token.log_id)
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    signature = _b64(hmac.new(_key(settings), body.encode(), hashlib.sha256).digest())
    return f"{body}.{signature}"


def read_token(text: str, settings: Settings) -> UnsubscribeToken:
    """The token's contents, or AppError ``invalid_token`` when it was changed or is malformed."""
    invalid = AppError("invalid_token", "This unsubscribe link is not valid.", 400)
    body, _, signature = text.partition(".")
    if not body or not signature:
        raise invalid
    expected = _b64(hmac.new(_key(settings), body.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(expected, signature):
        raise invalid
    try:
        data = json.loads(_unb64(body))
        return UnsubscribeToken(
            workspace_id=uuid.UUID(data["w"]),
            organization_id=uuid.UUID(data["o"]),
            address=str(data["e"]),
            contact_id=uuid.UUID(data["c"]) if data.get("c") else None,
            log_id=uuid.UUID(data["l"]) if data.get("l") else None,
        )
    except (ValueError, KeyError, TypeError):
        raise invalid from None


def link(token: str, settings: Settings) -> str:
    return f"{settings.public_base_url.rstrip('/')}/u/{token}"


async def cancel_queued(session: AsyncSession, org: Organization, reason: str) -> int:
    """Withdraw every outbound message to the organization that has not left yet. Flushes."""
    cancelled = 0
    logs = await session.scalars(
        select(CommunicationLog).where(
            CommunicationLog.workspace_id == org.workspace_id,
            CommunicationLog.organization_id == org.id,
            CommunicationLog.direction == Direction.OUTBOUND.value,
            CommunicationLog.status == MessageStatus.QUEUED.value,
        )
    )
    for log in logs:
        log.status = MessageStatus.CANCELLED.value
        log.error = reason
        cancelled += 1
    drafts = await session.scalars(
        select(MessageDraft).where(
            MessageDraft.workspace_id == org.workspace_id,
            MessageDraft.organization_id == org.id,
            MessageDraft.is_current.is_(True),
            MessageDraft.status.in_(
                [
                    DraftStatus.QUEUED.value,
                    DraftStatus.APPROVED.value,
                    DraftStatus.PENDING_APPROVAL.value,
                    DraftStatus.DRAFT.value,
                ]
            ),
        )
    )
    for draft in drafts:
        draft.status = DraftStatus.CANCELLED.value
        draft.queued_at = None
    targets = await session.scalars(
        select(CampaignTarget).where(
            CampaignTarget.workspace_id == org.workspace_id,
            CampaignTarget.organization_id == org.id,
            CampaignTarget.status.in_(OPEN_TARGETS),
        )
    )
    for target in targets:
        target.status = TargetStatus.DECLINED.value
        target.skip_reason = reason
    tasks = await session.scalars(
        select(AssistedTask).where(
            AssistedTask.workspace_id == org.workspace_id,
            AssistedTask.organization_id == org.id,
            AssistedTask.status == TaskStatus.OPEN.value,
        )
    )
    for task in tasks:
        task.status = TaskStatus.DISMISSED.value
        task.reason = f"{task.reason} Dismissed: {reason}"
    await session.flush()
    return cancelled


async def unsubscribe(session: AsyncSession, token: UnsubscribeToken) -> dict[str, Any]:
    """Apply an unsubscribe. Idempotent. Flushes, no commit."""
    org = await get_scoped(session, Organization, token.organization_id, token.workspace_id)
    _, created = await consent.add_suppression(
        session,
        token.workspace_id,
        identifier_type="email",
        value=token.address,
        reason="Unsubscribed from an email link",
        source=SuppressionSource.UNSUBSCRIBE.value,
        organization_id=org.id if org else None,
    )
    cancelled = 0
    if org is not None:
        lead = await leads.ensure_lead(session, org)
        if lead is not None and parse(lead.stage) not in EXITS:
            await leads.move_stage(
                session,
                lead,
                LeadStage.DO_NOT_CONTACT.value,
                "Unsubscribed from an email link",
                actor=leads.SYSTEM,
                data={"address": token.address},
            )
        cancelled = await cancel_queued(session, org, "Unsubscribed")
    logger.info(
        "unsubscribe",
        extra={"workspace_id": str(token.workspace_id), "new_suppression": created},
    )
    return {"suppressed": created, "cancelled": cancelled}
