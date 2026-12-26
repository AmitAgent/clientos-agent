"""campaign product key

Revision ID: a1f4c7d92e10
Revises: 95d7d767095f
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1f4c7d92e10"
down_revision: str | Sequence[str] | None = "95d7d767095f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("campaigns", sa.Column("product_key", sa.String(length=50), nullable=True))


def downgrade() -> None:
    op.drop_column("campaigns", "product_key")
