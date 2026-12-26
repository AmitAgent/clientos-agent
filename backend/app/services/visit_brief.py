"""One page to read before visiting an institute (Institute OS, phase 4).

Built from what is already stored; nothing is generated, saved or sent. Facts are only claims with
a source or a person's confirmation. Other claims are listed as things to check.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.communication import CommunicationLog
from app.models.demo import Demo, DemoStatus
from app.models.lead import Lead
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.research_claim import ClaimStatus, ResearchClaim
from app.models.suppression_record import Channel
from app.schemas.visit_brief import (
    BriefClaim,
    BriefContact,
    BriefDemo,
    BriefMessage,
    VisitBrief,
)
from app.services import consent
from app.services.builder import get_profile
from app.services.products import Product
from app.services.research import current_claims
from app.services.tenancy import scoped_select

CHANNELS = (Channel.EMAIL, Channel.WHATSAPP, Channel.SMS, Channel.VOICE)
FACT_STATUSES = (ClaimStatus.SOURCED.value, ClaimStatus.CONFIRMED.value)
MAX_MESSAGES = 5
MAX_TEXT = 300


async def organization_warnings(session: AsyncSession, org: Organization) -> list[str]:
    found: dict[str, None] = {}
    for channel in CHANNELS:
        decision = consent.ContactDecision(channel=channel.value)
        await consent.organization_blocks(session, org, channel, decision)
        found.update(dict.fromkeys(b.message for b in decision.blocks))
    return list(found)


async def contact_warnings(
    session: AsyncSession, org: Organization, contact: OrganizationContact
) -> list[str]:
    """Only a person's own opt-outs and suppressions: a missing opt-in is not a refusal."""
    found: dict[str, None] = {}
    for channel in CHANNELS:
        decision = await consent.can_contact(session, org, contact, channel.value)
        for block in decision.blocks:
            if block.code == "opted_out" or (
                block.code.endswith("_suppressed") and block.code != "organization_suppressed"
            ):
                found[block.message] = None
    return list(found)


def _claim(row: ResearchClaim) -> BriefClaim:
    return BriefClaim(
        text=row.claim_text, category=row.category, status=row.status, source_url=row.source_url
    )


async def build(session: AsyncSession, org: Organization, product: Product) -> VisitBrief:
    profile = await get_profile(session, org.workspace_id, org.id)
    claims = [
        c
        for c in await current_claims(
            session, org.workspace_id, org.id, profile.latest_research_id if profile else None
        )
        if c.status != ClaimStatus.REJECTED.value
    ]
    facts = [c for c in claims if c.status in FACT_STATUSES and not c.flags]
    contacts = [c for c in await consent.contacts_of(session, org) if c.erased_at is None]
    lead = await session.scalar(
        scoped_select(Lead, org.workspace_id).where(
            Lead.organization_id == org.id, Lead.archived_at.is_(None)
        )
    )
    demo = await session.scalar(
        scoped_select(Demo, org.workspace_id)
        .where(
            Demo.organization_id == org.id,
            Demo.status == DemoStatus.SCHEDULED.value,
            Demo.scheduled_at >= datetime.now(UTC),
        )
        .order_by(Demo.scheduled_at)
        .limit(1)
    )
    logs = await session.scalars(
        scoped_select(CommunicationLog, org.workspace_id)
        .where(CommunicationLog.organization_id == org.id)
        .order_by(CommunicationLog.occurred_at.desc(), CommunicationLog.id)
        .limit(MAX_MESSAGES)
    )
    return VisitBrief(
        organization_id=org.id,
        name=org.name,
        address=org.address,
        city=org.city,
        state=org.state,
        phone=org.phone_e164,
        website=org.website,
        student_strength=org.student_strength,
        student_strength_source=org.student_strength_source,
        student_strength_verified_at=org.student_strength_verified_at,
        notes=org.notes,
        lead_stage=lead.stage if lead else None,
        do_not_contact=await organization_warnings(session, org),
        contacts=[
            BriefContact(
                id=c.id,
                name=c.name,
                role=c.role,
                email=c.email,
                phone=c.phone,
                is_decision_maker=c.is_decision_maker,
                source_url=c.source_url,
                verification_status=c.verification_status,
                whatsapp_opt_in=c.whatsapp_opt_in,
                do_not_contact=await contact_warnings(session, org, c),
            )
            for c in contacts
        ],
        last_researched_at=profile.last_researched_at if profile else None,
        facts=[_claim(c) for c in facts],
        to_check=[_claim(c) for c in claims if c not in facts],
        messages=[
            BriefMessage(
                channel=m.channel,
                direction=m.direction,
                occurred_at=m.occurred_at,
                text=" ".join((m.body or m.subject or "").split())[:MAX_TEXT],
            )
            for m in logs
        ],
        next_demo=BriefDemo(scheduled_at=demo.scheduled_at, mode=demo.mode, location=demo.location)
        if demo
        else None,
        product=product.name,
        product_status=product.status_line["en"],
        offer=list(product.offer),
        do_not_offer=list(product.do_not_offer),
        questions=list(product.visit_questions),
        demo_steps=list(product.demo_steps),
    )
