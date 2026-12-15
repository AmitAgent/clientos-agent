"""Audit log viewer (15B): owner only, read only. There is deliberately no route that changes or
removes an entry; the database refuses it too."""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentWorkspace
from app.core.permissions import Authorized
from app.db.session import get_session
from app.models.audit_log import AuditLog
from app.services import audit
from app.services.tenancy import scoped_select

router = APIRouter(prefix="/audit-logs", tags=["audit"], dependencies=Authorized)
Session = Annotated[AsyncSession, Depends(get_session)]


def _view(entry: AuditLog) -> dict[str, Any]:
    return {
        "id": str(entry.id),
        "seq": entry.seq,
        "occurred_at": entry.occurred_at.isoformat(),
        "actor_email": entry.actor_email,
        "actor_role": entry.actor_role,
        "action": entry.action,
        "action_label": audit.ACTIONS.get(entry.action, entry.action),
        "target_type": entry.target_type,
        "target_id": entry.target_id,
        "summary": entry.summary,
        "details": entry.details,
        "request_id": entry.request_id,
        "hash": entry.hash,
    }


@router.get("")
async def list_entries(
    workspace: CurrentWorkspace,
    session: Session,
    action: Annotated[str | None, Query(max_length=60)] = None,
    actor: Annotated[str | None, Query(max_length=320)] = None,
    since: datetime | None = None,
    before_seq: int | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> dict[str, Any]:
    """Newest first. Page with ``before_seq`` (the last entry's ``seq``)."""
    statement = scoped_select(AuditLog, workspace.id)
    if action:
        statement = statement.where(AuditLog.action == action)
    if actor:
        statement = statement.where(AuditLog.actor_email == actor.strip().lower())
    if since:
        statement = statement.where(AuditLog.occurred_at >= since)
    if before_seq:
        statement = statement.where(AuditLog.seq < before_seq)
    rows = (await session.scalars(statement.order_by(AuditLog.seq.desc()).limit(limit))).all()
    return {
        "items": [_view(e) for e in rows],
        "next_before_seq": rows[-1].seq if len(rows) == limit else None,
        "actions": audit.ACTIONS,
    }


@router.get("/verify")
async def verify(workspace: CurrentWorkspace, session: Session) -> dict[str, Any]:
    """Recompute the hash chain: ``ok`` is false if any entry was changed or removed."""
    report = await audit.verify_chain(session, workspace.id)
    return report.as_dict()
