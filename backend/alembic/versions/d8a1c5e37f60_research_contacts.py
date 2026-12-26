"""where a contact came from and whether it was verified

Revision ID: d8a1c5e37f60
Revises: c3f8a6b20d47
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d8a1c5e37f60"
down_revision: str | Sequence[str] | None = "c3f8a6b20d47"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CONTACTS = "organization_contacts"


def upgrade() -> None:
    op.add_column(CONTACTS, sa.Column("source_url", sa.String(length=2000), nullable=True))
    op.add_column(
        CONTACTS,
        sa.Column(
            "verification_status",
            sa.String(length=20),
            server_default="not_checked",
            nullable=False,
        ),
    )
    op.add_column(CONTACTS, sa.Column("verification_note", sa.String(length=300), nullable=True))
    op.add_column(CONTACTS, sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "organization_profiles",
        sa.Column(
            "dismissed_contacts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("organization_profiles", "dismissed_contacts")
    for name in ("verified_at", "verification_note", "verification_status", "source_url"):
        op.drop_column(CONTACTS, name)
