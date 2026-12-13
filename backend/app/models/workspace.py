import uuid

from sqlalchemy import CheckConstraint, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Model

MEMBER_ROLES = ("owner", "admin", "sales", "viewer")


class Workspace(Model):
    __tablename__ = "workspaces"

    name: Mapped[str] = mapped_column(String(200))


class WorkspaceMember(Model):
    __tablename__ = "workspace_members"
    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id"),
        CheckConstraint(f"role IN {MEMBER_ROLES}", name="role"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # 15A: owner, admin, sales or viewer. See app/core/permissions.py for what each may do.
    role: Mapped[str] = mapped_column(String(20), default="owner", server_default="owner")

    workspace: Mapped[Workspace] = relationship(lazy="raise_on_sql")
