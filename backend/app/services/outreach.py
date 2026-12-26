"""Outreach drafts (8E, 8F): generate first touches for campaign targets, then edit, approve,
reject and queue them.

Generation (a job, ``outreach_drafts``) builds an ``OutreachContext`` for each pending target:
sourced or confirmed research claims as facts; workflows not confirmed by the owner (6C) as topics
to ask about; accepted opportunities (6E), or else approved capability knowledge (5C), as the
offer; the sender from the channel and the approved company profile. Every draft is linted (6J
rules, plus the model judge when enabled) and lands in ``pending_approval``.

Review: an edit makes a new version at ``pending_approval`` (also when the old one was approved)
and is linted again; approval records who and when and is refused while lint findings remain;
rejection needs a reason. Only ``approved`` drafts can be queued (``REQUIRE_APPROVAL``), and
queueing goes through dispatch (8G).
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.builder.common import ContextClaim
from app.agents.org_research.extract import OrgBrief
from app.agents.outreach.first_touch import (
    AGENT,
    TEXT,
    OutreachContext,
    Sender,
    limits,
    write_first_touch,
)
from app.core.config import Settings
from app.core.errors import AppError
from app.core.prompts import get_prompt
from app.integrations.llm.base import LLMClient
from app.models.builder import OpportunityStatus, WorkflowStatus
from app.models.campaign import Campaign, CampaignTarget, TargetStatus
from app.models.communication import ChannelStatus, CommunicationChannel
from app.models.message_draft import DraftStatus, MessageDraft, MessageKind
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.user import User
from app.models.workspace import WorkspaceMember
from app.services import whatsapp_templates
from app.services.agent_tracking import track_execution
from app.services.builder import current_opportunities, current_workflows, load_context
from app.services.claims import ORGANIZATION
from app.services.guardrails import LintContext, LintResult, Violation, judge, lint
from app.services.knowledge import KnowledgeDeps
from app.services.products import get_product
from app.services.proposal_export import company_branding
from app.services.retrieval import retrieve
from app.services.tenancy import get_scoped, scoped_select

logger = logging.getLogger(__name__)

OFFER_DOC_TYPES = ["capabilities", "services"]
OPT_OUT_WORD = re.compile(r"\bSTOP\b")
READER_WORDS = ("you", "your", "yours", "you're", "आप", "आपके", "आपका", "आपकी", "आपको")
REVIEWABLE = {DraftStatus.DRAFT.value, DraftStatus.PENDING_APPROVAL.value}
EDITABLE = REVIEWABLE | {DraftStatus.APPROVED.value, DraftStatus.REJECTED.value}


def now() -> datetime:
    return datetime.now(UTC)


@dataclass
class OutreachDeps:
    settings: Settings
    llm: LLMClient | None
    knowledge: KnowledgeDeps | None = None
    session_factory: Callable[[], AsyncSession] | None = None


# --- Context ------------------------------------------------------------------------------------


async def sender_for(session: AsyncSession, campaign: Campaign, settings: Settings) -> Sender:
    branding = await company_branding(session, campaign.workspace_id)
    company = branding.company or settings.outreach_company_name
    if not company:
        raise AppError(
            "sender_unknown",
            'Add a "Company name: ..." line to the approved company profile, or set '
            "OUTREACH_COMPANY_NAME, so messages say who they are from.",
            409,
        )
    channel = await session.scalar(
        scoped_select(CommunicationChannel, campaign.workspace_id)
        .where(
            CommunicationChannel.kind == campaign.channel,
            CommunicationChannel.status == ChannelStatus.ACTIVE.value,
        )
        .order_by(CommunicationChannel.created_at)
    )
    name = channel.sender_name if channel and channel.sender_name else None
    if name is None and campaign.created_by_id:
        user = await session.get(User, campaign.created_by_id)
        name = (user.full_name or None) if user else None
    if name is None:
        member = await session.scalar(
            select(User)
            .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
            .where(WorkspaceMember.workspace_id == campaign.workspace_id)
            .order_by(User.created_at)
        )
        name = (member.full_name or None) if member else None
    contact = branding.contact[0] if branding.contact else None
    if contact is None and channel is not None:
        contact = channel.sender_address
    return Sender(name=name or company, company=company, contact=contact)


async def offer_for(
    session: AsyncSession, org: Organization, industry: str | None, deps: OutreachDeps
) -> list[str]:
    accepted = [
        f"{o.title}: {o.automation}" if o.automation else o.title
        for o in await current_opportunities(session, org)
        if o.status == OpportunityStatus.ACCEPTED.value
    ]
    if accepted or deps.knowledge is None:
        return accepted[:4]
    result = await retrieve(
        session,
        org.workspace_id,
        f"Software for {industry or 'small organizations'} like {org.name}",
        deps.knowledge,
        doc_type=OFFER_DOC_TYPES,
        k=2,
    )
    return [" ".join(c.text.split())[:300] for c in result.chunks]


async def context_for(
    session: AsyncSession,
    campaign: Campaign,
    org: Organization,
    contact: OrganizationContact | None,
    deps: OutreachDeps,
) -> OutreachContext:
    builder = await load_context(session, org)
    base = OutreachContext(
        org=OrgBrief.from_organization(org),
        sender=await sender_for(session, campaign, deps.settings),
        channel=campaign.channel,  # type: ignore[arg-type]
        language=campaign.language,  # type: ignore[arg-type]
        recipient_name=contact.name if contact else None,
        recipient_role=contact.role if contact else None,
        industry=builder.industry,
        claims=[ContextClaim(c.text, c.category, c.status, c.id) for c in builder.claims],
    )
    if campaign.product_key:
        # An existing product: no custom-software workflows or opportunities.
        product = get_product(campaign.product_key)
        base.product = product.name
        base.status_line = product.status_line[campaign.language]
        base.offer = list(product.offer)
        base.hypotheses = list(product.ask_about)
        return base
    hypotheses = [
        w.name
        for w in await current_workflows(session, org)
        if w.status == WorkflowStatus.HYPOTHESIZED.value
    ]
    if not hypotheses:
        hypotheses = [w.name for w in builder.pack.workflows][:8]
    base.hypotheses = hypotheses
    base.offer = await offer_for(session, org, builder.industry, deps)
    return base


# --- Lint ---------------------------------------------------------------------------------------


def opt_out_lines(language: str) -> list[str]:
    t = TEXT.get(language, TEXT["en"])
    return [t["opt_out_email"], t["opt_out_short"]]


def lint_draft(
    subject: str | None,
    body: str,
    *,
    unconfirmed: list[str],
    company: str | None,
    language: str,
    organization: str | None = None,
    outreach: bool = True,
    required_line: str | None = None,
) -> LintResult:
    """The 6J rules on the subject and body, plus two outreach rules: the opt-out line and the
    sender's company must be in the body (first touches only; ``outreach=False`` for replies). A
    hypothesis only counts as stated when the sentence is
    about the reader (it says "you", "your" or their name), so "we build fee tools" is fine."""
    about = [*READER_WORDS, *([organization] if organization else [])]
    result = lint(
        [("subject", subject or ""), ("body", body)],
        LintContext(unconfirmed=unconfirmed, about=about),
    )
    if not outreach:  # a reply in a conversation (11E): no opt-out or sender line needed
        return result
    lowered = body.lower()
    if required_line and required_line.lower() not in lowered:
        result.violations.append(
            Violation(
                "missing_product_status",
                f"Keep this line in the message: {required_line}",
                "body",
                "",
                0,
                0,
            )
        )
    says_how = any(line.lower() in lowered for line in opt_out_lines(language))
    if not (says_how or "unsubscribe" in lowered or OPT_OUT_WORD.search(body)):
        result.violations.append(
            Violation("missing_opt_out", "The message must say how to opt out.", "body", "", 0, 0)
        )
    if company and company.lower() not in lowered:
        result.violations.append(
            Violation(
                "missing_sender",
                f"The message must say who it is from ({company}).",
                "body",
                "",
                0,
                0,
            )
        )
    return result


def max_chars(channel: str, settings: Settings) -> int:
    return limits(channel, settings.outreach_email_max_chars, settings.outreach_short_max_chars)


# --- Generation (job) ---------------------------------------------------------------------------


async def current_draft(session: AsyncSession, target: CampaignTarget) -> MessageDraft | None:
    return await session.scalar(
        select(MessageDraft).where(
            MessageDraft.target_id == target.id, MessageDraft.is_current.is_(True)
        )
    )


async def draft_target(
    session: AsyncSession,
    campaign: Campaign,
    target: CampaignTarget,
    deps: OutreachDeps,
    *,
    user_id: uuid.UUID | None = None,
) -> MessageDraft:
    """Write, lint and store a first touch for one pending target. Flushes, no commit."""
    if deps.llm is None:
        raise AppError("llm_unavailable", "No LLM provider is configured.", 400)
    org = await session.get(Organization, target.organization_id)
    contact = (
        await session.get(OrganizationContact, target.contact_id) if target.contact_id else None
    )
    assert org is not None
    ctx = await context_for(session, campaign, org, contact, deps)
    limit = max_chars(campaign.channel, deps.settings)
    async with track_execution(
        campaign.workspace_id,
        AGENT,
        prompt=get_prompt(*ctx.prompt()),
        entity=(ORGANIZATION, org.id),
        settings=deps.settings,
        session_factory=deps.session_factory,
    ) as execution:
        llm = execution.llm(deps.llm)
        written = await write_first_touch(llm, ctx, max_chars=limit)
        result = lint_draft(
            written.subject,
            written.body,
            unconfirmed=written.unconfirmed,
            company=ctx.sender.company,
            language=ctx.language,
            organization=ctx.org.name,
            required_line=ctx.status_line,
        )
        if deps.settings.guardrail_llm_judge:
            found, _ = await judge(
                llm,
                [("subject", written.subject or ""), ("body", written.body)],
                facts=[c.text for c in ctx.facts()],
            )
            result.violations.extend(found)
            result.judge = True
    previous = await current_draft(session, target)
    lineage = previous.lineage_id if previous else uuid.uuid4()
    version = previous.version + 1 if previous else 1
    if previous is not None:
        previous.is_current = False
    draft = MessageDraft(
        workspace_id=campaign.workspace_id,
        organization_id=org.id,
        contact_id=contact.id if contact else None,
        campaign_id=campaign.id,
        target_id=target.id,
        channel=campaign.channel,
        language=campaign.language,
        kind=MessageKind.FIRST_TOUCH.value,
        lineage_id=lineage,
        version=version,
        status=DraftStatus.PENDING_APPROVAL.value,
        subject=written.subject,
        body=written.body,
        question=written.question,
        facts=[{"id": str(c.id) if c.id else None, "text": c.text} for c in written.facts],
        lint={
            **result.as_dict(),
            "unconfirmed": written.unconfirmed,
            "company": ctx.sender.company,
            "organization": ctx.org.name,
            "trimmed": written.trimmed,
            **({"required_line": ctx.status_line} if ctx.status_line else {}),
        },
        execution_id=execution.id,
        created_by_id=user_id,
    )
    session.add(draft)
    target.status = TargetStatus.DRAFTED.value
    await session.flush()
    return draft


async def generate_for_campaign(
    session: AsyncSession,
    campaign: Campaign,
    deps: OutreachDeps,
    *,
    target_ids: list[uuid.UUID] | None = None,
    user_id: uuid.UUID | None = None,
    progress: Callable[[int], Any] | None = None,
) -> dict[str, Any]:
    """Draft every pending target without a current draft (or the given targets). Commits after
    each target, so one failure does not lose the others."""
    statement = select(CampaignTarget).where(
        CampaignTarget.campaign_id == campaign.id,
        CampaignTarget.status == TargetStatus.PENDING.value,
    )
    if target_ids:
        statement = statement.where(CampaignTarget.id.in_(target_ids))
    targets = list(await session.scalars(statement.order_by(CampaignTarget.created_at)))
    drafted, failed = 0, []
    for n, target in enumerate(targets, start=1):
        target_id = target.id
        try:
            await draft_target(session, campaign, target, deps, user_id=user_id)
            await session.commit()
            drafted += 1
        except Exception as exc:  # one organization's failure must not stop the rest
            await session.rollback()
            logger.warning("outreach draft failed", extra={"target_id": str(target_id)})
            failed.append({"target_id": str(target_id), "error": str(exc)[:500]})
            if isinstance(exc, AppError) and exc.code in {"sender_unknown", "llm_unavailable"}:
                break  # the same for every target
        if progress:
            await progress(int(100 * n / max(len(targets), 1)))
    return {"targets": len(targets), "drafted": drafted, "failed": failed}


# --- Review (8F) --------------------------------------------------------------------------------


async def get_draft(
    session: AsyncSession, workspace_id: uuid.UUID, draft_id: uuid.UUID
) -> MessageDraft:
    draft = await get_scoped(session, MessageDraft, draft_id, workspace_id)
    if draft is None:
        raise AppError("draft_not_found", "Draft not found.", 404)
    return draft


def require_current(draft: MessageDraft) -> None:
    if not draft.is_current:
        raise AppError("not_current", "A newer version of this draft exists.", 409)


async def edit_draft(
    session: AsyncSession,
    draft: MessageDraft,
    *,
    subject: str | None,
    body: str,
    user: User,
    settings: Settings,
) -> MessageDraft:
    """A new version at pending_approval, linted with the rules. Flushes, no commit."""
    require_current(draft)
    if draft.status not in EDITABLE:
        raise AppError("draft_locked", f"A {draft.status} draft cannot be edited.", 409)
    text = body.strip()
    limit = max_chars(draft.channel, settings)
    if len(text) > limit:
        raise AppError(
            "too_long", f"The message is {len(text)} characters; the limit is {limit}.", 422
        )
    if draft.channel != "email":
        subject = None
    unconfirmed = list((draft.lint or {}).get("unconfirmed", []))
    company = (draft.lint or {}).get("company")
    organization = (draft.lint or {}).get("organization")
    required_line = (draft.lint or {}).get("required_line")
    result = lint_draft(
        subject,
        text,
        unconfirmed=unconfirmed,
        company=company,
        language=draft.language,
        organization=organization,
        outreach=not (draft.lint or {}).get("reply"),
        required_line=required_line,
    )
    draft.is_current = False
    new = MessageDraft(
        workspace_id=draft.workspace_id,
        organization_id=draft.organization_id,
        contact_id=draft.contact_id,
        campaign_id=draft.campaign_id,
        target_id=draft.target_id,
        channel=draft.channel,
        language=draft.language,
        kind=draft.kind,
        lineage_id=draft.lineage_id,
        version=draft.version + 1,
        status=DraftStatus.PENDING_APPROVAL.value,
        subject=(subject or "").strip() or None,
        body=text,
        question=draft.question,
        facts=draft.facts,
        lint={
            **result.as_dict(),
            "unconfirmed": unconfirmed,
            "company": company,
            "organization": organization,
            **({"required_line": required_line} if required_line else {}),
            **({"reply": True} if (draft.lint or {}).get("reply") else {}),
        },
        edited=True,
        created_by_id=user.id,
        whatsapp_template_id=draft.whatsapp_template_id,
        template_params=list(draft.template_params or []),
        session_id=draft.session_id,
        reply_to_log_id=draft.reply_to_log_id,
        origin=draft.origin,
    )
    session.add(new)
    if draft.target_id:
        await session.execute(
            update(CampaignTarget)
            .where(CampaignTarget.id == draft.target_id)
            .values(status=TargetStatus.DRAFTED.value)
        )
    await session.flush()
    await whatsapp_templates.refill(session, new)
    return new


async def approve(session: AsyncSession, draft: MessageDraft, user: User) -> MessageDraft:
    require_current(draft)
    if draft.status not in REVIEWABLE:
        raise AppError("not_reviewable", f"A {draft.status} draft cannot be approved.", 409)
    blocking = int((draft.lint or {}).get("blocking", 0))
    if blocking:
        raise AppError(
            "lint_violations",
            f"Fix the {blocking} guardrail finding(s) by editing the message first.",
            409,
        )
    draft.status = DraftStatus.APPROVED.value
    draft.approved_by_id = user.id
    draft.approved_at = now()
    if draft.target_id:
        target = await session.get(CampaignTarget, draft.target_id)
        if target is not None:
            target.status = TargetStatus.APPROVED.value
    await session.flush()
    return draft


async def reject(
    session: AsyncSession, draft: MessageDraft, user: User, reason: str
) -> MessageDraft:
    require_current(draft)
    if draft.status not in REVIEWABLE | {DraftStatus.APPROVED.value}:
        raise AppError("not_reviewable", f"A {draft.status} draft cannot be rejected.", 409)
    cleaned = reason.strip()
    if not cleaned:
        raise AppError("reason_required", "Say why the draft is rejected.", 422)
    draft.status = DraftStatus.REJECTED.value
    draft.rejected_by_id = user.id
    draft.rejected_at = now()
    draft.rejection_reason = cleaned
    if draft.target_id:
        target = await session.get(CampaignTarget, draft.target_id)
        if target is not None and target.status == TargetStatus.APPROVED.value:
            target.status = TargetStatus.DRAFTED.value
    await session.flush()
    return draft


def require_queueable(
    draft: MessageDraft, settings: Settings, campaign: Campaign | None = None
) -> None:
    """Product campaigns always need approval, whatever ``REQUIRE_APPROVAL`` says."""
    require_current(draft)
    allowed = {DraftStatus.APPROVED.value}
    if not settings.require_approval and not (campaign and campaign.product_key):
        allowed.add(DraftStatus.PENDING_APPROVAL.value)
    if draft.status not in allowed:
        raise AppError(
            "not_approved",
            "Only approved drafts can be queued."
            if draft.status != DraftStatus.APPROVED.value
            else f"A {draft.status} draft cannot be queued.",
            409,
        )
