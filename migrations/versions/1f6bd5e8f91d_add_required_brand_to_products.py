"""add required brand to products

Revision ID: 1f6bd5e8f91d
Revises: 239d52a7c059
Create Date: 2026-12-22 22:10:51.798366

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "1f6bd5e8f91d"
down_revision: str | Sequence[str] | None = "239d52a7c059"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add brand, backfill existing products, and require a value."""

    op.add_column("products", sa.Column("brand", sa.String(length=255), nullable=True))
    op.execute("UPDATE products SET brand = 'unbranded' WHERE brand IS NULL")
    op.alter_column(
        "products",
        "brand",
        existing_type=sa.String(length=255),
        nullable=False,
    )


def downgrade() -> None:
    """Drop the brand column"""
    op.drop_column("products", "brand")
