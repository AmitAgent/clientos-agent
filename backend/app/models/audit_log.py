"""Audit log (15B): an append-only, hash-chained record of sensitive actions.

Each entry stores the hash of the workspace's previous entry and its own hash over its content,
so an edited or removed entry breaks the chain (``GET /audit-logs/verify``). A database trigger
refuses UPDATE always and DELETE unless the retention purge sets ``clientos.audit_purge``; the API
has no route that changes an entry.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DDL, BigInteger, DateTime, ForeignKey, Identity, Index, String, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin

GUARD_FUNCTION = """
CREATE OR REPLACE FUNCTION audit_logs_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'DELETE' AND current_setting('clientos.audit_purge', true) = 'on' THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'audit_logs is append-only (% refused)', TG_OP;
END;
$$ LANGUAGE plpgsql
"""
GUARD_TRIGGER = """
CREATE TRIGGER audit_logs_append_only BEFORE UPDATE OR DELETE ON audit_logs
FOR EACH ROW EXECUTE FUNCTION audit_logs_guard()
"""


class AuditLog(TenantScopedMixin, Model):
    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_logs_workspace_seq", "workspace_id", "seq"),)

    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), unique=True)
    # The person who acted; null for the system (retention jobs, webhooks).
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    actor_email: Mapped[str | None] = mapped_column(String(320), default=None)
    actor_role: Mapped[str | None] = mapped_column(String(20), default=None)
    action: Mapped[str] = mapped_column(String(60), index=True)
    target_type: Mapped[str | None] = mapped_column(String(60), default=None)
    target_id: Mapped[str | None] = mapped_column(String(64), default=None)
    summary: Mapped[str] = mapped_column(String(500), default="")
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    request_id: Mapped[str | None] = mapped_column(String(64), default=None)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    prev_hash: Mapped[str | None] = mapped_column(String(64), default=None)
    hash: Mapped[str] = mapped_column(String(64))


# Tests build tables with create_all; the migration creates the same function and trigger.
# DDL() applies %-formatting, so the literal % in the function body is doubled.
event.listen(AuditLog.__table__, "after_create", DDL(GUARD_FUNCTION.replace("%", "%%")))
event.listen(AuditLog.__table__, "after_create", DDL(GUARD_TRIGGER))
