"""Audit logging (15B).

``record`` appends one entry for a sensitive action to the workspace's hash chain. Call it in the
same transaction as the action, before the commit, so the action and its entry land together.

Logged actions (``ACTIONS``): approvals, overrides, suppression removal, exports, role changes
and privacy requests. Entries are kept ``AUDIT_RETENTION_DAYS`` (default 730); ``purge_expired``
removes older ones and the chain stays verifiable from the oldest remaining entry.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.request_context import current_request_id
from app.models.audit_log import AuditLog
from app.models.user import User

ACTIONS = {
    "draft.approve": "Approved a draft",
    "campaign.status": "Changed a campaign's status",
    "proposal.status": "Changed a proposal's status",
    "proposal.override": "Overrode a proposal guardrail",
    "impact.override": "Overrode impact estimate inputs",
    "agent.update": "Changed an agent's settings",
    "policy.update": "Changed the send policy",
    "suppression.remove": "Removed a suppression entry",
    "proposal.export": "Exported a proposal",
    "contact.export": "Exported a contact's personal data",
    "contact.erase": "Erased a contact's personal data",
    "retention.purge": "Removed data past its retention period",
    "member.add": "Added a workspace member",
    "member.role_change": "Changed a member's role",
    "member.remove": "Removed a workspace member",
}


def _canonical(entry: AuditLog) -> bytes:
    payload = {
        "workspace_id": str(entry.workspace_id),
        "actor_user_id": str(entry.actor_user_id) if entry.actor_user_id else None,
        "actor_email": entry.actor_email,
        "actor_role": entry.actor_role,
        "action": entry.action,
        "target_type": entry.target_type,
        "target_id": entry.target_id,
        "summary": entry.summary,
        "details": entry.details,
        "request_id": entry.request_id,
        "occurred_at": entry.occurred_at.astimezone(UTC).isoformat(),
        "prev_hash": entry.prev_hash,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()


def compute_hash(entry: AuditLog) -> str:
    return hashlib.sha256(_canonical(entry)).hexdigest()


def _lock_key(workspace_id: uuid.UUID) -> int:
    # A stable signed 64-bit key per workspace for pg_advisory_xact_lock.
    return int.from_bytes(
        hashlib.sha256(b"audit:" + workspace_id.bytes).digest()[:8], "big", signed=True
    )


async def record(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    action: str,
    *,
    actor: User | None = None,
    actor_role: str | None = None,
    target_type: str | None = None,
    target_id: uuid.UUID | str | None = None,
    summary: str | None = None,
    details: dict[str, Any] | None = None,
    request_id: str | None = None,
) -> AuditLog:
    if action not in ACTIONS:
        raise ValueError(f"unknown audit action: {action}")
    if request_id is None:
        request_id = current_request_id()
    # One writer per workspace at a time, so two entries never share a previous hash.
    await session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _lock_key(workspace_id)})
    prev_hash = await session.scalar(
        select(AuditLog.hash)
        .where(AuditLog.workspace_id == workspace_id)
        .order_by(AuditLog.seq.desc())
        .limit(1)
    )
    entry = AuditLog(
        workspace_id=workspace_id,
        actor_user_id=actor.id if actor else None,
        actor_email=actor.email if actor else None,
        actor_role=actor_role,
        action=action,
        target_type=target_type,
        target_id=str(target_id) if target_id is not None else None,
        summary=(summary or ACTIONS[action])[:500],
        details=json.loads(json.dumps(details or {}, default=str)),
        request_id=request_id,
        occurred_at=datetime.now(UTC),
        prev_hash=prev_hash,
    )
    entry.hash = compute_hash(entry)
    session.add(entry)
    await session.flush()
    return entry


@dataclass
class ChainReport:
    ok: bool
    checked: int
    first_bad_seq: int | None = None
    problem: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "checked": self.checked,
            "first_bad_seq": self.first_bad_seq,
            "problem": self.problem,
        }


async def verify_chain(session: AsyncSession, workspace_id: uuid.UUID) -> ChainReport:
    """Recompute every entry's hash and check each links to the one before it."""
    previous: str | None = None
    first = True
    checked = 0
    after = 0
    while True:
        batch = (
            await session.scalars(
                select(AuditLog)
                .where(AuditLog.workspace_id == workspace_id, AuditLog.seq > after)
                .order_by(AuditLog.seq)
                .limit(500)
            )
        ).all()
        if not batch:
            break
        for entry in batch:
            checked += 1
            if compute_hash(entry) != entry.hash:
                return ChainReport(False, checked, entry.seq, "content does not match its hash")
            # The oldest remaining entry may point at a purged one; after it, links must hold.
            if not first and entry.prev_hash != previous:
                return ChainReport(False, checked, entry.seq, "previous entry missing or changed")
            previous = entry.hash
            first = False
        after = batch[-1].seq
    return ChainReport(True, checked)


async def purge_expired(
    session: AsyncSession, retention_days: int, now: datetime | None = None
) -> int:
    """Delete entries older than the retention period (all workspaces). Returns the count."""
    cutoff = (now or datetime.now(UTC)) - timedelta(days=retention_days)
    await session.execute(text("SET LOCAL clientos.audit_purge = 'on'"))
    result = await session.execute(delete(AuditLog).where(AuditLog.occurred_at < cutoff))
    await session.execute(text("SET LOCAL clientos.audit_purge = 'off'"))
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


async def count(session: AsyncSession, workspace_id: uuid.UUID) -> int:
    return int(
        await session.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.workspace_id == workspace_id)
        )
        or 0
    )
