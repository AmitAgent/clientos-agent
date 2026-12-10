"""Research claims (3E): recording agent claims, user review, and following organization merges."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.research_claim import ClaimStatus, ResearchClaim
from app.models.user import User
from app.schemas.claims import Claim, ClaimUpdate
from app.services.merge import MergeContext, register_merge_handler
from app.services.tenancy import get_scoped, scoped_select

ORGANIZATION = "organization"


async def record_claims(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    subject: tuple[str, uuid.UUID],
    claims: Sequence[Claim],
    *,
    execution_id: uuid.UUID | None = None,
) -> list[ResearchClaim]:
    """Store agent claims. Each one is re-validated, so a hand-built ``Claim`` cannot skip the
    source rule. Flushes; the caller commits."""
    subject_type, subject_id = subject
    rows = []
    for claim in claims:
        checked = Claim.model_validate(claim.model_dump())
        rows.append(
            ResearchClaim(
                workspace_id=workspace_id,
                subject_type=subject_type,
                subject_id=subject_id,
                claim_text=checked.claim_text,
                category=checked.category,
                status=checked.status,
                machine_status=checked.status,
                confidence=checked.confidence,
                source_url=checked.source_url,
                source_excerpt=checked.source_excerpt,
                execution_id=execution_id,
            )
        )
    session.add_all(rows)
    await session.flush()
    return rows


def apply_review(claim: ResearchClaim, update: ClaimUpdate, user: User) -> None:
    """The only way a claim becomes confirmed or rejected: a user's action."""
    if update.claim_text is not None and update.claim_text.strip() != claim.claim_text:
        claim.claim_text = update.claim_text.strip()
        claim.edited = True
    if update.category is not None and update.category != claim.category:
        claim.category = update.category
        claim.edited = True
    if update.status == "reopen":
        claim.status = claim.machine_status
        claim.reviewed_by_id = None
        claim.reviewed_at = None
    elif update.status is not None:
        claim.status = ClaimStatus(update.status).value
        claim.reviewed_by_id = user.id
        claim.reviewed_at = datetime.now(UTC)


class ClaimsMergeHandler:
    """Claims about the losing organization move to the winner, and back on revert."""

    table = "research_claims"

    async def merge(self, ctx: MergeContext) -> dict[str, Any]:
        rows = await ctx.session.scalars(
            scoped_select(ResearchClaim, ctx.workspace_id).where(
                ResearchClaim.subject_type == ORGANIZATION,
                ResearchClaim.subject_id == ctx.loser.id,
            )
        )
        moved = []
        for claim in rows:
            claim.subject_id = ctx.winner.id
            moved.append(str(claim.id))
        await ctx.session.flush()
        return {"moved": moved}

    async def revert(self, ctx: MergeContext, data: dict[str, Any]) -> None:
        for claim_id in data.get("moved", []):
            claim = await get_scoped(
                ctx.session, ResearchClaim, uuid.UUID(claim_id), ctx.workspace_id
            )
            if claim is not None and claim.subject_id == ctx.winner.id:
                claim.subject_id = ctx.loser.id
        await ctx.session.flush()


register_merge_handler(ClaimsMergeHandler())
