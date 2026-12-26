"""client onboarding

Revision ID: c3f8a6b20d47
Revises: b7e2d5a91c34
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c3f8a6b20d47"
down_revision: str | Sequence[str] | None = "b7e2d5a91c34"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "client_onboardings",
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("product_key", sa.String(length=50), nullable=False),
        sa.Column("owner_contact_id", sa.Uuid(), nullable=True),
        sa.Column("package", sa.String(length=200), nullable=True),
        sa.Column("setup_fee", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("recurring_fee", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("fee_period", sa.String(length=20), nullable=True),
        sa.Column("currency", sa.String(length=3), server_default="INR", nullable=False),
        sa.Column(
            "checklist",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by_id", sa.Uuid(), nullable=True),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("id", sa.UUID(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["client_id"],
            ["clients.id"],
            name=op.f("fk_client_onboardings_client_id_clients"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_contact_id"],
            ["organization_contacts.id"],
            name=op.f("fk_client_onboardings_owner_contact_id_organization_contacts"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["users.id"],
            name=op.f("fk_client_onboardings_created_by_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name=op.f("fk_client_onboardings_workspace_id_workspaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_client_onboardings")),
        sa.UniqueConstraint("client_id", name=op.f("uq_client_onboardings_client_id")),
    )
    op.create_index(
        op.f("ix_client_onboardings_workspace_id"),
        "client_onboardings",
        ["workspace_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_client_onboardings_workspace_id"), table_name="client_onboardings")
    op.drop_table("client_onboardings")
