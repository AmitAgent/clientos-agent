"""Suppression and consent (8A): the one authority on whether someone may be contacted.

``can_contact(session, org, contact, channel)`` is the only gate. Campaign eligibility (8C) and
the send policy (8G) call it; nothing else decides consent. It returns every reason that blocks,
not only the first, so the owner sees the whole picture.

Blocks, in order:

1. The organization is merged, or its lead is at Do not contact (7A).
2. An active suppression on the organization (any channel or this one): blocks every contact.
3. An active suppression on the contact's address for this channel or ``any``: the email
   address, the email's domain, or the phone number.
4. The contact has no address for the channel, or the email is known to be invalid.
5. Consent: an opt-out (``<channel>_opt_in = False``) always blocks. Email also needs an opt-in,
   a consent basis other than unknown, or a publicly listed business address (B2B legitimate
   interest). WhatsApp, SMS and voice need an explicit opt-in or a basis of consent or existing
   relationship.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import case, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.models.lead import Lead
from app.models.organization import Organization
from app.models.organization_contact import (
    ConsentBasis,
    ContactVerification,
    EmailValidity,
    OrganizationContact,
)
from app.models.suppression_record import (
    MANUAL_CHANNELS,
    SOCIAL_CHANNELS,
    Channel,
    IdentifierType,
    SuppressionChannel,
    SuppressionRecord,
    SuppressionSource,
)
from app.models.user import User
from app.services.merge import MergeContext, register_merge_handler
from app.services.normalization import normalize_email, normalize_phone
from app.services.tenancy import get_scoped, scoped_select

logger = logging.getLogger(__name__)

PHONE_CHANNELS = {Channel.WHATSAPP, Channel.SMS, Channel.VOICE}
STRONG_BASIS = {ConsentBasis.CONSENT.value, ConsentBasis.EXISTING_RELATIONSHIP.value}


@dataclass(frozen=True)
class Block:
    code: str
    message: str
    suppression_id: uuid.UUID | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "suppression_id": str(self.suppression_id) if self.suppression_id else None,
        }


@dataclass
class ContactDecision:
    channel: str
    allowed: bool = True
    # The address the message would go to (normalized), when the contact has one.
    address: str | None = None
    blocks: list[Block] = field(default_factory=list)

    def block(self, code: str, message: str, suppression_id: uuid.UUID | None = None) -> None:
        self.allowed = False
        self.blocks.append(Block(code, message, suppression_id))

    @property
    def reason(self) -> str | None:
        return "; ".join(b.message for b in self.blocks) or None

    def as_dict(self) -> dict[str, Any]:
        return {
            "channel": self.channel,
            "allowed": self.allowed,
            "address": self.address,
            "blocks": [b.as_dict() for b in self.blocks],
        }


# --- Normalization ------------------------------------------------------------------------------


def normalize_identifier(identifier_type: str, raw: str) -> str:
    """One stored form per identifier, so "+91 98765 43210" and "098765 43210" match."""
    kind = IdentifierType(identifier_type)
    value = raw.strip()
    if kind is IdentifierType.EMAIL:
        return normalize_email(value)
    if kind is IdentifierType.PHONE:
        return normalize_phone(value, get_settings().default_phone_region)
    if kind is IdentifierType.DOMAIN:
        domain = value.lower().removeprefix("@").rstrip(".")
        if domain.startswith("www."):
            domain = domain[4:]
        if "." not in domain or any(c.isspace() or c in "/@" for c in domain):
            raise ValueError("Domain is not valid.")
        return domain
    return str(uuid.UUID(value))


def email_domain(email: str) -> str:
    return email.rsplit("@", 1)[-1].lower()


# --- Suppressions -------------------------------------------------------------------------------


async def active_suppressions(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    channel: str,
    identifiers: list[tuple[str, str]],
) -> list[SuppressionRecord]:
    if not identifiers:
        return []
    pairs = [
        (SuppressionRecord.identifier_type == kind) & (SuppressionRecord.value == value)
        for kind, value in identifiers
    ]
    rows = await session.scalars(
        scoped_select(SuppressionRecord, workspace_id).where(
            SuppressionRecord.removed_at.is_(None),
            SuppressionRecord.channel.in_([SuppressionChannel.ANY.value, channel]),
            or_(*pairs),
        )
    )
    return list(rows)


async def add_suppression(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    identifier_type: str,
    value: str,
    reason: str,
    channel: str = SuppressionChannel.ANY.value,
    source: str = SuppressionSource.OWNER.value,
    organization_id: uuid.UUID | None = None,
    user: User | None = None,
) -> tuple[SuppressionRecord, bool]:
    """Add an active suppression, or return the one already there. Returns (record, created).
    Flushes, no commit."""
    try:
        kind = IdentifierType(identifier_type)
        SuppressionChannel(channel)
        SuppressionSource(source)
        normalized = normalize_identifier(kind.value, value)
    except ValueError as exc:
        raise AppError("invalid_suppression", str(exc) or "Invalid suppression.", 422) from None
    cleaned = reason.strip()
    if not cleaned:
        raise AppError("reason_required", "A suppression needs a reason.", 422)
    if kind is IdentifierType.ORGANIZATION:
        org = await get_scoped(session, Organization, uuid.UUID(normalized), workspace_id)
        if org is None:
            raise AppError("organization_not_found", "Organization not found.", 404)
        organization_id = org.id
    existing = await session.scalar(
        scoped_select(SuppressionRecord, workspace_id).where(
            SuppressionRecord.removed_at.is_(None),
            SuppressionRecord.channel == channel,
            SuppressionRecord.identifier_type == kind.value,
            SuppressionRecord.value == normalized,
        )
    )
    if existing is not None:
        return existing, False
    record = SuppressionRecord(
        workspace_id=workspace_id,
        channel=channel,
        identifier_type=kind.value,
        value=normalized,
        organization_id=organization_id,
        reason=cleaned,
        source=source,
        created_by_id=user.id if user else None,
    )
    try:
        async with session.begin_nested():
            session.add(record)
            await session.flush()
    except IntegrityError:
        raise AppError("suppression_exists", "This suppression already exists.", 409) from None
    logger.info(
        "suppression added",
        extra={"suppression_id": str(record.id), "type": kind.value, "channel": channel},
    )
    return record, True


async def remove_suppression(
    session: AsyncSession, record: SuppressionRecord, *, user: User, reason: str
) -> SuppressionRecord:
    """Only the owner (a signed-in member) removes a suppression, with a reason; the record stays
    as history and the removal is logged. Flushes, no commit."""
    if record.removed_at is not None:
        raise AppError("already_removed", "This suppression was already removed.", 409)
    cleaned = reason.strip()
    if len(cleaned) < 5:
        raise AppError(
            "reason_required", "Removing a suppression needs a reason (5+ characters).", 422
        )
    record.removed_at = datetime.now(UTC)
    record.removed_by_id = user.id
    record.removal_reason = cleaned
    await session.flush()
    logger.warning(
        "suppression removed",
        extra={
            "suppression_id": str(record.id),
            "type": record.identifier_type,
            "channel": record.channel,
            "removed_by": str(user.id),
        },
    )
    return record


# --- The gate -----------------------------------------------------------------------------------


async def _manual_or_social(
    session: AsyncSession,
    org: Organization,
    contact: OrganizationContact | None,
    kind: Channel,
    decision: ContactDecision,
) -> ContactDecision:
    """17B-17D. A website form goes to the organization (a contact is optional); LinkedIn,
    Messenger and Instagram go to a contact. No opt-in is asked for: forms and LinkedIn are sent
    one at a time by a person, and Messenger and Instagram only answer someone who wrote first
    (the send policy's ``social_window`` rule). But anyone who asked to stop anywhere, by email
    address or phone number, is never contacted on these channels either."""
    if contact is not None and contact.organization_id != org.id:
        decision.block("contact_mismatch", "The contact belongs to another organization.")
        return decision
    if kind is Channel.FORM:
        decision.address = org.contact_form_url or org.website
        if not decision.address:
            decision.block("no_address", "The organization has no website or contact form URL.")
    elif contact is None:
        decision.block("no_contact", "No contact was chosen.")
        return decision
    else:
        decision.address = {
            Channel.LINKEDIN: contact.linkedin_url,
            Channel.MESSENGER: contact.messenger_id,
            Channel.INSTAGRAM: contact.instagram_id,
        }[kind]
        if not decision.address:
            where = "LinkedIn profile" if kind is Channel.LINKEDIN else f"{kind.value} id"
            decision.block("no_address", f"The contact has no {where}.")
    if contact is not None:
        identifiers = []
        if contact.email:
            identifiers += [
                (IdentifierType.EMAIL.value, contact.email),
                (IdentifierType.DOMAIN.value, email_domain(contact.email)),
            ]
        if contact.phone:
            identifiers.append((IdentifierType.PHONE.value, contact.phone))
        if identifiers:
            for record in await active_suppressions(
                session, org.workspace_id, kind.value, identifiers
            ):
                decision.block(
                    f"{record.identifier_type}_suppressed",
                    f"{record.value} is suppressed ({record.channel}): {record.reason}",
                    record.id,
                )
    return decision


def address_for(contact: OrganizationContact | None, channel: Channel) -> str | None:
    if contact is None:
        return None
    return contact.email if channel is Channel.EMAIL else contact.phone


async def organization_blocks(
    session: AsyncSession, org: Organization, channel: Channel, decision: ContactDecision
) -> None:
    if org.merged_into_id is not None:
        decision.block("organization_merged", "The organization was merged into another.")
    lead = await session.scalar(
        scoped_select(Lead, org.workspace_id).where(
            Lead.organization_id == org.id, Lead.archived_at.is_(None)
        )
    )
    if lead is not None and lead.stage == "do_not_contact":
        decision.block(
            "lead_do_not_contact",
            f"The lead is at Do not contact: {lead.stage_reason or 'no reason given'}.",
        )
    for record in await active_suppressions(
        session,
        org.workspace_id,
        channel.value,
        [(IdentifierType.ORGANIZATION.value, str(org.id))],
    ):
        decision.block(
            "organization_suppressed",
            f"The organization is on the do-not-contact list ({record.channel}): {record.reason}",
            record.id,
        )


async def can_contact(
    session: AsyncSession,
    org: Organization,
    contact: OrganizationContact | None,
    channel: str,
) -> ContactDecision:
    """Whether ``contact`` of ``org`` may be contacted on ``channel`` now. Never raises for a
    blocked contact: the decision says why."""
    kind = Channel(channel)
    decision = ContactDecision(channel=kind.value)
    await organization_blocks(session, org, kind, decision)
    if kind in MANUAL_CHANNELS or kind in SOCIAL_CHANNELS:
        return await _manual_or_social(session, org, contact, kind, decision)
    if contact is not None and contact.organization_id != org.id:
        decision.block("contact_mismatch", "The contact belongs to another organization.")
        return decision

    address = address_for(contact, kind)
    decision.address = address
    if contact is None:
        decision.block("no_contact", "No contact was chosen.")
        return decision
    if address is None:
        decision.block(
            "no_address",
            "The contact has no email address."
            if kind is Channel.EMAIL
            else "The contact has no phone number.",
        )
    else:
        identifiers = (
            [
                (IdentifierType.EMAIL.value, address),
                (IdentifierType.DOMAIN.value, email_domain(address)),
            ]
            if kind is Channel.EMAIL
            else [(IdentifierType.PHONE.value, address)]
        )
        for record in await active_suppressions(session, org.workspace_id, kind.value, identifiers):
            decision.block(
                f"{record.identifier_type}_suppressed",
                f"{record.value} is suppressed ({record.channel}): {record.reason}",
                record.id,
            )
        if kind is Channel.EMAIL and contact.email_validity == EmailValidity.INVALID.value:
            decision.block("invalid_email", "The email address is known to be invalid.")

    opt_in: bool | None = getattr(contact, f"{kind.value}_opt_in")
    if opt_in is False:
        decision.block("opted_out", f"The contact opted out of {kind.value}.")
    elif opt_in is not True:
        if kind is Channel.EMAIL:
            if contact.consent_basis == ConsentBasis.UNKNOWN.value and not (
                contact.is_publicly_listed
            ):
                decision.block(
                    "no_consent_basis",
                    "No consent basis: record one, or mark the address as publicly listed.",
                )
        elif contact.consent_basis not in STRONG_BASIS:
            decision.block(
                "opt_in_required",
                f"{kind.value.capitalize()} needs the contact's opt-in or an existing "
                "relationship.",
            )
    return decision


async def contacts_of(session: AsyncSession, org: Organization) -> list[OrganizationContact]:
    """Decision makers first, then contacts a person entered or verified, then those research
    found, then doubtful ones; oldest first within each."""
    trust = case(
        (OrganizationContact.verification_status == ContactVerification.NEEDS_CHECK.value, 2),
        (OrganizationContact.verification_status == ContactVerification.FOUND.value, 1),
        else_=0,
    )
    return list(
        await session.scalars(
            scoped_select(OrganizationContact, org.workspace_id)
            .where(OrganizationContact.organization_id == org.id)
            .order_by(
                OrganizationContact.is_decision_maker.desc(),
                trust,
                OrganizationContact.created_at,
                OrganizationContact.id,
            )
        )
    )


async def best_contact(
    session: AsyncSession, org: Organization, channel: str
) -> tuple[OrganizationContact | None, ContactDecision]:
    """The first contact of the organization that may be contacted on ``channel``; else none,
    with the decision for the first contact (or for no contact) explaining why."""
    first: ContactDecision | None = None
    for contact in await contacts_of(session, org):
        decision = await can_contact(session, org, contact, channel)
        if decision.allowed:
            return contact, decision
        first = first or decision
    if first is None:
        first = await can_contact(session, org, None, channel)
        first.blocks = [b for b in first.blocks if b.code != "no_contact"]
        first.block("no_contact", "The organization has no contacts.")
    return None, first


# --- Organization merges (2G) -------------------------------------------------------------------


class SuppressionsMergeHandler:
    """The loser's suppressions follow it to the winner: an organization-level do-not-contact on
    the loser then blocks the winner too (they are the same organization). Revert undoes it."""

    table = "suppression_records"

    async def merge(self, ctx: MergeContext) -> dict[str, Any]:
        rows = list(
            await ctx.session.scalars(
                scoped_select(SuppressionRecord, ctx.workspace_id).where(
                    SuppressionRecord.organization_id == ctx.loser.id
                )
            )
        )
        moved, retargeted = [], []
        for record in rows:
            if record.identifier_type == IdentifierType.ORGANIZATION.value:
                if record.removed_at is None and await active_suppressions(
                    ctx.session,
                    ctx.workspace_id,
                    record.channel,
                    [(IdentifierType.ORGANIZATION.value, str(ctx.winner.id))],
                ):
                    continue  # the winner is already blocked the same way
                record.value = str(ctx.winner.id)
                retargeted.append(str(record.id))
            record.organization_id = ctx.winner.id
            moved.append(str(record.id))
        await ctx.session.flush()
        return {"moved": moved, "retargeted": retargeted}

    async def revert(self, ctx: MergeContext, data: dict[str, Any]) -> None:
        retargeted = set(data.get("retargeted", []))
        for record_id in data.get("moved", []):
            record = await get_scoped(
                ctx.session, SuppressionRecord, uuid.UUID(record_id), ctx.workspace_id
            )
            if record is None or record.organization_id != ctx.winner.id:
                continue
            record.organization_id = ctx.loser.id
            if record_id in retargeted:
                record.value = str(ctx.loser.id)
        await ctx.session.flush()


register_merge_handler(SuppressionsMergeHandler())
