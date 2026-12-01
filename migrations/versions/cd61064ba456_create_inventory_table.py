"""create inventory table

Revision ID: cd61064ba456
Revises: 1eaef2e0039f
Create Date: 2026-11-30 22:26:25.749721

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "cd61064ba456"
down_revision: str | Sequence[str] | None = "1eaef2e0039f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the inventory table and reserve stock for open orders."""
    op.create_table(
        "inventory",
        sa.Column("variant_id", sa.Uuid(), nullable=False),
        sa.Column("on_hand", sa.Integer(), server_default="0", nullable=False),
        sa.Column("reserved", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("on_hand >= 0", name="ck_inventory_on_hand_non_negative"),
        sa.CheckConstraint("reserved >= 0", name="ck_inventory_reserved_non_negative"),
        sa.CheckConstraint(
            "reserved <= on_hand", name="ck_inventory_reserved_le_on_hand"
        ),
        sa.ForeignKeyConstraint(
            ["variant_id"], ["product_variants.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("variant_id"),
    )

    # Existing pending and confirmed orders already hold stock. Start every
    # affected variant at on_hand == reserved so availability is zero until an
    # admin restocks to the physical count. Fulfilled and cancelled orders are
    # historical and do not reserve anything at cutover.
    op.execute(
        sa.text(
            "INSERT INTO inventory (variant_id, on_hand, reserved) "
            "SELECT oi.variant_id, SUM(oi.quantity), SUM(oi.quantity) "
            "FROM order_items AS oi "
            "JOIN orders AS o ON o.id = oi.order_id "
            "WHERE o.status IN ('pending', 'confirmed') "
            "AND oi.variant_id IS NOT NULL "
            "GROUP BY oi.variant_id"
        )
    )


def downgrade() -> None:
    """Drop the inventory table."""
    op.drop_table("inventory")
