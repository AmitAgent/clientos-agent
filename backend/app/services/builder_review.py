"""Owner decisions on builder artifacts (6C, 6F, 6M, 6O) and the per-stage overview.

Only a person confirms, rejects, accepts or approves; agents never do. Every change keeps history:

* Workflows: a review (confirm, reject, reopen) changes the current row's status and records who,
  when and a note; confirming needs a note saying how it was confirmed. An edit of the content
  inserts a new version of the lineage. Owner-added workflows are ``source=owner``.
* Opportunities: accept, reject or back to suggested; a manual order overrides the score order.
* Proposals: an edit inserts a new version (draft only) and lints it again; status changes follow
  ``TRANSITIONS``; approval is refused while a lint violation is not overridden with a reason.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.builder import (
    BuilderRun,
    OpportunityStatus,
    OrganizationWorkflow,
    ProposalStatus,
    RunStatus,
    SoftwareOpportunity,
    SolutionProposal,
    WorkflowStatus,
)
from app.models.organization import Organization
from app.models.user import User
from app.schemas.builder import (
    OpportunityReview,
    ProposalEdit,
    ProposalOverride,
    StageState,
    WorkflowCreate,
    WorkflowStep,
    WorkflowUpdate,
)
from app.services.builder import (
    ACTIVE,
    STAGE_LABELS,
    STAGES,
    blocked_reason,
    current_one,
    lint_proposal,
    scoped,
    unconfirmed_names,
)
from app.services.guardrails import (
    LintResult,
    apply_overrides,
    overrides_for,
    record_override,
    result_from_dict,
)

PROPOSAL = "proposal"
# Allowed proposal status changes (6O). Sending itself is out of scope here; "sent" records that
# the owner sent it.
TRANSITIONS: dict[str, set[str]] = {
    ProposalStatus.DRAFT.value: {ProposalStatus.APPROVED.value, ProposalStatus.ARCHIVED.value},
    ProposalStatus.APPROVED.value: {
        ProposalStatus.SENT.value,
        ProposalStatus.DRAFT.value,
        ProposalStatus.ARCHIVED.value,
    },
    ProposalStatus.SENT.value: {ProposalStatus.ARCHIVED.value},
    ProposalStatus.ARCHIVED.value: {ProposalStatus.DRAFT.value},
}


def now() -> datetime:
    return datetime.now(UTC)


def keyed_steps(steps: list[WorkflowStep]) -> list[dict[str, Any]]:
    return [{**s.model_dump(), "key": f"s{n}"} for n, s in enumerate(steps, start=1)]


def collect(steps: list[dict[str, Any]], field: str) -> list[str]:
    values = (str(s.get(field, "")).strip() for s in steps)
    return list(dict.fromkeys(v for v in values if v))


# --- Workflows (6C) ------------------------------------------------------------------------------


async def get_workflow(
    session: AsyncSession, org: Organization, workflow_id: uuid.UUID
) -> OrganizationWorkflow:
    row = await session.scalar(
        scoped(OrganizationWorkflow, org).where(OrganizationWorkflow.id == workflow_id)
    )
    if row is None:
        raise AppError("not_found", "Workflow not found.", 404)
    return row


async def add_workflow(
    session: AsyncSession, org: Organization, body: WorkflowCreate, user: User
) -> OrganizationWorkflow:
    """An owner-added workflow. The owner knows it, so it starts confirmed when a note says how;
    without a note it is a hypothesis like any other."""
    steps = keyed_steps(body.steps)
    note = (body.note or "").strip()
    row = OrganizationWorkflow(
        workspace_id=org.workspace_id,
        organization_id=org.id,
        status=WorkflowStatus.CONFIRMED.value if note else WorkflowStatus.HYPOTHESIZED.value,
        source="owner",
        basis="hypothesis",
        department=body.department.strip(),
        name=body.name.strip(),
        description=body.description.strip(),
        steps=steps,
        actors=collect(steps, "actor"),
        tools=collect(steps, "tool"),
        review_note=note or None,
        reviewed_by_id=user.id if note else None,
        reviewed_at=now() if note else None,
    )
    session.add(row)
    await session.flush()
    return row


async def update_workflow(
    session: AsyncSession, row: OrganizationWorkflow, body: WorkflowUpdate, user: User
) -> OrganizationWorkflow:
    if not row.is_current:
        raise AppError("not_current", "Only the current version of a workflow can change.", 409)
    edits = body.model_dump(
        exclude_unset=True, include={"department", "name", "description", "steps"}
    )
    if edits:
        row = await _new_workflow_version(session, row, body)
    if body.status is None:
        return row
    note = (body.note or "").strip()
    if body.status == "confirmed":
        if not note:
            raise AppError(
                "note_required",
                "Confirming a workflow needs a note: who confirmed it and how.",
                422,
            )
        row.status = WorkflowStatus.CONFIRMED.value
    elif body.status == "rejected":
        row.status = WorkflowStatus.REJECTED.value
    else:  # reopen
        row.status = WorkflowStatus.HYPOTHESIZED.value
    row.review_note = note or None
    row.reviewed_by_id = user.id if body.status != "reopen" else None
    row.reviewed_at = now() if body.status != "reopen" else None
    await session.flush()
    return row


async def _new_workflow_version(
    session: AsyncSession, row: OrganizationWorkflow, body: WorkflowUpdate
) -> OrganizationWorkflow:
    steps = keyed_steps(body.steps) if body.steps is not None else list(row.steps or [])
    row.is_current = False
    await session.flush()
    new = OrganizationWorkflow(
        workspace_id=row.workspace_id,
        organization_id=row.organization_id,
        lineage_id=row.lineage_id,
        version=row.version + 1,
        run_id=row.run_id,
        execution_id=row.execution_id,
        status=row.status,
        source=row.source,
        basis=row.basis,
        department=(body.department or row.department).strip(),
        name=(body.name or row.name).strip(),
        description=(body.description if body.description is not None else row.description).strip(),
        steps=steps,
        actors=collect(steps, "actor"),
        tools=collect(steps, "tool"),
        evidence=list(row.evidence or []),
        pack_workflow=row.pack_workflow,
        review_note=row.review_note,
        reviewed_by_id=row.reviewed_by_id,
        reviewed_at=row.reviewed_at,
    )
    session.add(new)
    await session.flush()
    return new


async def workflow_history(
    session: AsyncSession, org: Organization, row: OrganizationWorkflow
) -> list[OrganizationWorkflow]:
    rows = await session.scalars(
        scoped(OrganizationWorkflow, org)
        .where(OrganizationWorkflow.lineage_id == row.lineage_id)
        .order_by(OrganizationWorkflow.version.desc())
    )
    return list(rows)


# --- Opportunities (6F) --------------------------------------------------------------------------


async def get_opportunity(
    session: AsyncSession, org: Organization, opportunity_id: uuid.UUID
) -> SoftwareOpportunity:
    row = await session.scalar(
        scoped(SoftwareOpportunity, org).where(SoftwareOpportunity.id == opportunity_id)
    )
    if row is None:
        raise AppError("not_found", "Opportunity not found.", 404)
    if not row.is_current:
        raise AppError("not_current", "This opportunity was replaced by a newer run.", 409)
    return row


def review_opportunity(row: SoftwareOpportunity, body: OpportunityReview, user: User) -> None:
    row.status = OpportunityStatus(body.status).value
    row.review_note = (body.note or "").strip() or None
    suggested = body.status == OpportunityStatus.SUGGESTED.value
    row.reviewed_by_id = None if suggested else user.id
    row.reviewed_at = None if suggested else now()


async def set_order(session: AsyncSession, org: Organization, ids: list[uuid.UUID]) -> None:
    """The given ids get manual ranks 1..n in that order; the others drop their manual rank."""
    rows = {
        r.id: r
        for r in await session.scalars(
            scoped(SoftwareOpportunity, org).where(SoftwareOpportunity.is_current.is_(True))
        )
    }
    unknown = [str(i) for i in ids if i not in rows]
    if unknown:
        raise AppError("not_found", f"Not current opportunities: {', '.join(unknown)}.", 404)
    if len(set(ids)) != len(ids):
        raise AppError("duplicate_ids", "Each opportunity may appear once.", 422)
    for row in rows.values():
        row.manual_rank = None
    for n, opportunity_id in enumerate(ids, start=1):
        rows[opportunity_id].manual_rank = n
    await session.flush()


# --- Proposals (6K, 6O) --------------------------------------------------------------------------


async def get_proposal(
    session: AsyncSession, workspace_id: uuid.UUID, proposal_id: uuid.UUID
) -> SolutionProposal:
    from app.services.tenancy import get_scoped

    row = await get_scoped(session, SolutionProposal, proposal_id, workspace_id)
    if row is None:
        raise AppError("not_found", "Proposal not found.", 404)
    return row


async def org_proposal_ids(session: AsyncSession, proposal: SolutionProposal) -> list[uuid.UUID]:
    rows = await session.scalars(
        select(SolutionProposal.id).where(
            SolutionProposal.workspace_id == proposal.workspace_id,
            SolutionProposal.organization_id == proposal.organization_id,
        )
    )
    return list(rows)


async def proposal_lint(session: AsyncSession, proposal: SolutionProposal) -> LintResult:
    """The stored lint with the owner's overrides applied. An override recorded on any version of
    the organization's proposals applies to the same rule, section and excerpt in later versions."""
    overrides = await overrides_for(
        session, proposal.workspace_id, PROPOSAL, await org_proposal_ids(session, proposal)
    )
    return apply_overrides(result_from_dict(proposal.lint or {}), overrides)


async def edit_proposal(
    session: AsyncSession, proposal: SolutionProposal, body: ProposalEdit, user: User
) -> SolutionProposal:
    """A new draft version with the edited text, linted again with the rules (no model call)."""
    if not proposal.is_current:
        raise AppError("not_current", "Only the current version of a proposal can be edited.", 409)
    if proposal.status != ProposalStatus.DRAFT.value:
        raise AppError(
            "not_draft", "Only a draft can be edited. Move the proposal back to draft first.", 409
        )
    sections = [s.model_dump() for s in body.sections] if body.sections is not None else None
    one_page = [s.model_dump() for s in body.one_page] if body.one_page is not None else None
    sections = sections if sections is not None else list(proposal.sections or [])
    one_page = one_page if one_page is not None else list(proposal.one_page or [])
    org = await session.get(Organization, proposal.organization_id)
    assert org is not None
    checked = await lint_proposal(sections + one_page, await unconfirmed_names(session, org))
    proposal.is_current = False
    await session.flush()
    new = SolutionProposal(
        workspace_id=proposal.workspace_id,
        organization_id=proposal.organization_id,
        blueprint_id=proposal.blueprint_id,
        estimate_id=proposal.estimate_id,
        version=await _next_proposal_version(session, proposal),
        previous_id=proposal.id,
        status=ProposalStatus.DRAFT.value,
        run_id=proposal.run_id,
        execution_id=proposal.execution_id,
        title=(body.title or proposal.title).strip(),
        language=proposal.language,
        sections=sections,
        one_page=one_page,
        lint=checked.as_dict(),
        edited=True,
        created_by_id=user.id,
    )
    session.add(new)
    await session.flush()
    return new


async def _next_proposal_version(session: AsyncSession, proposal: SolutionProposal) -> int:
    value = await session.scalar(
        select(func.max(SolutionProposal.version)).where(
            SolutionProposal.workspace_id == proposal.workspace_id,
            SolutionProposal.organization_id == proposal.organization_id,
        )
    )
    return int(value or 0) + 1


async def override_violation(
    session: AsyncSession, proposal: SolutionProposal, body: ProposalOverride, user: User
) -> None:
    lint = await proposal_lint(session, proposal)
    match = [
        v
        for v in lint.violations
        if v.rule == body.rule
        and v.excerpt == body.excerpt
        and (body.section is None or v.section == body.section)
    ]
    if not match:
        raise AppError("not_found", "No such violation on this proposal.", 404)
    try:
        await record_override(
            session,
            proposal.workspace_id,
            target_type=PROPOSAL,
            target_id=proposal.id,
            target_version=proposal.version,
            rule=body.rule,
            excerpt=body.excerpt,
            section=body.section if body.section is not None else match[0].section,
            reason=body.reason,
            user_id=user.id,
        )
    except ValueError as exc:
        raise AppError("invalid_override", str(exc), 422) from exc


async def transition_proposal(
    session: AsyncSession, proposal: SolutionProposal, status: str, user: User
) -> SolutionProposal:
    if status == proposal.status:
        return proposal
    if not proposal.is_current:
        raise AppError("not_current", "Only the current version of a proposal can change.", 409)
    if status not in TRANSITIONS.get(proposal.status, set()):
        raise AppError(
            "invalid_transition", f"A {proposal.status} proposal cannot become {status}.", 409
        )
    if status == ProposalStatus.APPROVED.value:
        lint = await proposal_lint(session, proposal)
        if lint.blocking:
            raise AppError(
                "lint_violations",
                f"{lint.blocking} guardrail violation(s) must be fixed or overridden with a "
                "reason before approval.",
                409,
            )
        proposal.approved_by_id = user.id
        proposal.approved_at = now()
    elif status == ProposalStatus.SENT.value:
        proposal.sent_at = now()
    elif status == ProposalStatus.DRAFT.value:
        proposal.approved_by_id = None
        proposal.approved_at = None
    proposal.status = status
    await session.flush()
    return proposal


# --- Stage overview (6M) -------------------------------------------------------------------------


async def latest_runs(session: AsyncSession, org: Organization) -> dict[str, BuilderRun]:
    rows = await session.scalars(
        scoped(BuilderRun, org).order_by(BuilderRun.created_at.desc(), BuilderRun.id)
    )
    latest: dict[str, BuilderRun] = {}
    for row in rows:
        latest.setdefault(row.stage, row)
    return latest


async def latest_success(session: AsyncSession, org: Organization) -> dict[str, BuilderRun]:
    rows = await session.scalars(
        scoped(BuilderRun, org)
        .where(BuilderRun.status == RunStatus.SUCCEEDED.value)
        .order_by(BuilderRun.finished_at.desc(), BuilderRun.id)
    )
    latest: dict[str, BuilderRun] = {}
    for row in rows:
        latest.setdefault(row.stage, row)
    return latest


async def review_times(session: AsyncSession, org: Organization) -> dict[str, datetime | None]:
    """When the owner last reviewed each stage's items: a review changes what later stages use."""
    workflows = await session.scalar(
        select(func.max(OrganizationWorkflow.reviewed_at)).where(
            OrganizationWorkflow.workspace_id == org.workspace_id,
            OrganizationWorkflow.organization_id == org.id,
        )
    )
    edited = await session.scalar(
        select(func.max(OrganizationWorkflow.created_at)).where(
            OrganizationWorkflow.workspace_id == org.workspace_id,
            OrganizationWorkflow.organization_id == org.id,
            OrganizationWorkflow.version > 1,
        )
    )
    opportunities = await session.scalar(
        select(func.max(SoftwareOpportunity.reviewed_at)).where(
            SoftwareOpportunity.workspace_id == org.workspace_id,
            SoftwareOpportunity.organization_id == org.id,
            SoftwareOpportunity.is_current.is_(True),
        )
    )
    return {
        "workflows": max((t for t in (workflows, edited) if t is not None), default=None),
        "opportunities": opportunities,
    }


async def stage_states(session: AsyncSession, org: Organization, read_run: Any) -> list[StageState]:
    """Each stage's status, whether it can run, and whether it is stale: an earlier stage ran or
    was reviewed after it last succeeded."""
    latest = await latest_runs(session, org)
    succeeded = await latest_success(session, org)
    reviews = await review_times(session, org)
    states: list[StageState] = []
    changed: datetime | None = None  # the latest change in any earlier stage
    for stage in STAGES:
        run = latest.get(stage)
        run_read = await read_run(session, run) if run is not None else None
        done = succeeded.get(stage)
        done_at = done.finished_at if done else None
        stale = bool(done_at and changed and changed > done_at)
        reason = await blocked_reason(session, org, stage)
        states.append(
            StageState(
                stage=stage,  # type: ignore[arg-type]
                label=STAGE_LABELS[stage],
                status=run_read.status if run_read else "not_started",
                ready=reason is None,
                blocked_reason=reason,
                stale=stale,
                artifact_version=done.artifact_version if done else None,
                latest_run=run_read,
            )
        )
        for moment in (done_at, reviews.get(stage)):
            if moment is not None and (changed is None or moment > changed):
                changed = moment
    return states


async def active_run(session: AsyncSession, org: Organization) -> BuilderRun | None:
    return await session.scalar(
        scoped(BuilderRun, org).where(BuilderRun.status.in_(ACTIVE)).limit(1)
    )


__all__ = [
    "TRANSITIONS",
    "add_workflow",
    "current_one",
    "edit_proposal",
    "get_opportunity",
    "get_proposal",
    "get_workflow",
    "override_violation",
    "proposal_lint",
    "review_opportunity",
    "set_order",
    "stage_states",
    "transition_proposal",
    "update_workflow",
    "workflow_history",
]
