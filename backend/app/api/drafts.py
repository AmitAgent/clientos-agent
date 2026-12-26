"""Outreach drafts API (8E, 8F, 8G).

* ``POST /campaigns/{id}/drafts/generate`` starts a job that drafts first touches for pending
  targets (all, or the given ones).
* ``/drafts``: list, read, history, edit (a new version at pending_approval), approve (refused
  while guardrail findings remain; records the approver), reject (with a reason), bulk approve.
* ``POST /drafts/{id}/queue`` sends one approved draft through dispatch and the send policy;
  ``POST /campaigns/{id}/send`` does it for every approved draft of a campaign. Unapproved drafts
  cannot be queued (409 ``not_approved``). Every decision is kept (``GET /drafts/{id}/decisions``).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace, audit_action
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.db.session import get_session
from app.integrations.llm.base import LLMError, get_llm_client
from app.jobs.outreach_drafts import OUTREACH_DRAFTS_JOB
from app.models.campaign import CampaignTarget, TargetStatus
from app.models.message_draft import DraftStatus, MessageDraft, SendDecision
from app.models.organization import Organization
from app.models.user import User
from app.schemas.draft import (
    BulkApprove,
    BulkResult,
    CampaignSendResult,
    DraftEdit,
    DraftPage,
    DraftRead,
    DraftReject,
    GenerateDrafts,
    GenerateStarted,
    QueueResult,
    SendDecisionRead,
)
from app.schemas.whatsapp import AssistedTaskRead
from app.services import campaigns, outreach
from app.services.dispatch import dispatch_message
from app.services.jobs import enqueue_job
from app.services.tenancy import scoped_select

router = APIRouter(tags=["drafts"], dependencies=Authorized)

Session = Annotated[AsyncSession, Depends(get_session)]


async def read_drafts(session: AsyncSession, rows: list[MessageDraft]) -> list[DraftRead]:
    names = dict(
        (
            await session.execute(
                select(Organization.id, Organization.name).where(
                    Organization.id.in_({r.organization_id for r in rows})
                )
            )
        ).all()
    )
    settings = get_settings()
    return [
        DraftRead(
            **{
                f: getattr(r, f)
                for f in DraftRead.model_fields
                if f not in ("organization_name", "max_chars")
            },
            organization_name=names.get(r.organization_id, ""),
            max_chars=outreach.max_chars(r.channel, settings),
        )
        for r in rows
    ]


async def read_draft(session: AsyncSession, row: MessageDraft) -> DraftRead:
    await session.refresh(row)
    return (await read_drafts(session, [row]))[0]


@router.post(
    "/campaigns/{campaign_id}/drafts/generate", response_model=GenerateStarted, status_code=202
)
async def generate(
    campaign_id: uuid.UUID,
    body: GenerateDrafts,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> GenerateStarted:
    campaign = await campaigns.get_campaign(session, workspace.id, campaign_id)
    campaigns.require_editable(campaign)
    settings = get_settings()
    try:
        get_llm_client(settings)
    except LLMError as exc:
        raise AppError("llm_unavailable", str(exc), 400) from exc
    await outreach.sender_for(session, campaign, settings)  # fails early without a sender
    statement = select(func.count()).where(
        CampaignTarget.campaign_id == campaign.id,
        CampaignTarget.status == TargetStatus.PENDING.value,
    )
    if body.target_ids:
        statement = statement.where(CampaignTarget.id.in_(body.target_ids))
    targets = await session.scalar(statement) or 0
    if targets == 0:
        raise AppError("nothing_to_draft", "No pending targets to draft.", 409)
    job = await enqueue_job(
        session,
        workspace.id,
        OUTREACH_DRAFTS_JOB,
        {
            "campaign_id": str(campaign.id),
            "target_ids": [str(t) for t in body.target_ids or []],
            "user_id": str(user.id),
        },
        max_tries=1,
    )
    return GenerateStarted(job_id=job.id, targets=targets)


@router.get("/drafts", response_model=DraftPage)
async def list_drafts(
    workspace: CurrentWorkspace,
    session: Session,
    campaign_id: uuid.UUID | None = None,
    organization_id: uuid.UUID | None = None,
    session_id: uuid.UUID | None = None,
    status: Annotated[str | None, Query(max_length=20)] = None,
    include_history: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DraftPage:
    statement = scoped_select(MessageDraft, workspace.id)
    if not include_history:
        statement = statement.where(MessageDraft.is_current.is_(True))
    if campaign_id:
        statement = statement.where(MessageDraft.campaign_id == campaign_id)
    if organization_id:
        statement = statement.where(MessageDraft.organization_id == organization_id)
    if session_id:
        statement = statement.where(MessageDraft.session_id == session_id)
    if status:
        DraftStatus(status)
        statement = statement.where(MessageDraft.status == status)
    total = await session.scalar(statement.with_only_columns(func.count()).order_by(None)) or 0
    rows = list(
        await session.scalars(
            statement.order_by(MessageDraft.created_at.desc(), MessageDraft.id)
            .limit(limit)
            .offset(offset)
        )
    )
    return DraftPage(
        items=await read_drafts(session, rows), total=total, limit=limit, offset=offset
    )


@router.post("/drafts/approve", response_model=list[BulkResult])
async def bulk_approve(
    body: BulkApprove,
    request: Request,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> list[BulkResult]:
    """Approve several drafts; each one succeeds or fails on its own."""
    results = []
    for draft_id in dict.fromkeys(body.draft_ids):
        try:
            draft = await outreach.get_draft(session, workspace.id, draft_id)
            await outreach.approve(session, draft, user)
            await audit_action(
                request,
                session,
                "draft.approve",
                target_type="message_draft",
                target_id=draft.id,
                details={"bulk": True},
            )
            await session.commit()
            results.append(BulkResult(draft_id=draft_id, ok=True))
        except AppError as exc:
            await session.rollback()
            results.append(
                BulkResult(draft_id=draft_id, ok=False, code=exc.code, message=exc.message)
            )
    return results


@router.get("/drafts/{draft_id}", response_model=DraftRead)
async def get_draft(
    draft_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> DraftRead:
    return await read_draft(session, await outreach.get_draft(session, workspace.id, draft_id))


@router.get("/drafts/{draft_id}/history", response_model=list[DraftRead])
async def history(
    draft_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> list[DraftRead]:
    draft = await outreach.get_draft(session, workspace.id, draft_id)
    rows = list(
        await session.scalars(
            scoped_select(MessageDraft, workspace.id)
            .where(MessageDraft.lineage_id == draft.lineage_id)
            .order_by(MessageDraft.version.desc())
        )
    )
    return await read_drafts(session, rows)


@router.patch("/drafts/{draft_id}", response_model=DraftRead)
async def edit_draft(
    draft_id: uuid.UUID,
    body: DraftEdit,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> DraftRead:
    """Save the owner's text as a new version, pending approval again."""
    draft = await outreach.get_draft(session, workspace.id, draft_id)
    new = await outreach.edit_draft(
        session, draft, subject=body.subject, body=body.body, user=user, settings=get_settings()
    )
    await session.commit()
    return await read_draft(session, new)


@router.post("/drafts/{draft_id}/approve", response_model=DraftRead)
async def approve(
    draft_id: uuid.UUID,
    request: Request,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> DraftRead:
    draft = await outreach.get_draft(session, workspace.id, draft_id)
    await outreach.approve(session, draft, user)
    await audit_action(
        request, session, "draft.approve", target_type="message_draft", target_id=draft.id
    )
    await session.commit()
    return await read_draft(session, draft)


@router.post("/drafts/{draft_id}/reject", response_model=DraftRead)
async def reject(
    draft_id: uuid.UUID,
    body: DraftReject,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> DraftRead:
    draft = await outreach.get_draft(session, workspace.id, draft_id)
    await outreach.reject(session, draft, user, body.reason)
    await session.commit()
    return await read_draft(session, draft)


async def _queue(session: AsyncSession, draft: MessageDraft, user: User) -> QueueResult:
    result = await dispatch_message(session, draft, get_settings(), actor=user)
    await session.commit()
    await session.refresh(result.decision)
    if result.task is not None:
        await session.refresh(result.task)
    return QueueResult(
        draft=await read_draft(session, draft),
        outcome=result.outcome,
        decision=SendDecisionRead.model_validate(result.decision),
        task=AssistedTaskRead.model_validate(result.task) if result.task else None,
    )


@router.post("/drafts/{draft_id}/queue", response_model=QueueResult)
async def queue(
    draft_id: uuid.UUID, user: CurrentUser, workspace: CurrentWorkspace, session: Session
) -> QueueResult:
    """Send one approved draft now if the send policy allows; the decision says why not."""
    draft = await outreach.get_draft(session, workspace.id, draft_id)
    campaign = (
        await campaigns.get_campaign(session, workspace.id, draft.campaign_id)
        if draft.campaign_id
        else None
    )
    outreach.require_queueable(draft, get_settings(), campaign)
    return await _queue(session, draft, user)


@router.post("/campaigns/{campaign_id}/send", response_model=CampaignSendResult)
async def send_campaign(
    campaign_id: uuid.UUID, user: CurrentUser, workspace: CurrentWorkspace, session: Session
) -> CampaignSendResult:
    """Dispatch the campaign's approved drafts, oldest approval first, stopping at a cap."""
    campaign = await campaigns.get_campaign(session, workspace.id, campaign_id)
    drafts = list(
        await session.scalars(
            scoped_select(MessageDraft, workspace.id)
            .where(
                MessageDraft.campaign_id == campaign.id,
                MessageDraft.is_current.is_(True),
                MessageDraft.status == DraftStatus.APPROVED.value,
            )
            .order_by(MessageDraft.approved_at, MessageDraft.id)
        )
    )
    results: list[QueueResult] = []
    for draft in drafts:
        outcome = await _queue(session, draft, user)
        results.append(outcome)
        capped = {
            r["rule"]
            for r in outcome.decision.rules
            if not r["ok"]
            and r["rule"]
            in {
                "campaign_daily_cap",
                "daily_cap",
                "quiet_hours",
                "campaign_active",
                "sender_health",
            }
        }
        if capped and outcome.outcome != "task":
            break  # the same answer for every remaining draft today
    counts = {
        k: sum(1 for r in results if r.outcome == k)
        for k in ("sent", "queued", "denied", "failed", "task")
    }
    return CampaignSendResult(attempted=len(results), results=results, **counts)


@router.get("/drafts/{draft_id}/decisions", response_model=list[SendDecisionRead])
async def decisions(
    draft_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> list[SendDecisionRead]:
    draft = await outreach.get_draft(session, workspace.id, draft_id)
    rows = await session.scalars(
        scoped_select(SendDecision, workspace.id)
        .where(
            SendDecision.draft_id.in_(
                select(MessageDraft.id).where(MessageDraft.lineage_id == draft.lineage_id)
            )
        )
        .order_by(SendDecision.created_at.desc())
    )
    return [SendDecisionRead.model_validate(r) for r in rows]
