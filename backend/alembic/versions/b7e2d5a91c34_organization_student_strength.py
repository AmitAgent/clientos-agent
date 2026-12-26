"""organization student strength

Revision ID: b7e2d5a91c34
Revises: a1f4c7d92e10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7e2d5a91c34"
down_revision: str | Sequence[str] | None = "a1f4c7d92e10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("organizations", sa.Column("student_strength", sa.Integer(), nullable=True))
    op.add_column(
        "organizations", sa.Column("student_strength_source", sa.String(length=500), nullable=True)
    )
    op.add_column(
        "organizations", sa.Column("student_strength_verified_at", sa.Date(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("organizations", "student_strength_verified_at")
    op.drop_column("organizations", "student_strength_source")
    op.drop_column("organizations", "student_strength")
