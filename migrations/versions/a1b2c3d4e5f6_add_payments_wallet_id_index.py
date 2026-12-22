"""add index on payments.wallet_id for wallet lookup performance

Revision ID: a1b2c3d4e5f6
Revises: 336ab06d4ab0
Create Date: 2026-12-22 10:30:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "a1b2c3d4e5f6"
down_revision: str | None = "336ab06d4ab0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create B-tree index on payments.wallet_id foreign key."""
    op.create_index(op.f("ix_payments_wallet_id"), "payments", ["wallet_id"], unique=False)


def downgrade() -> None:
    """Drop index on payments.wallet_id."""
    op.drop_index(op.f("ix_payments_wallet_id"), table_name="payments")
