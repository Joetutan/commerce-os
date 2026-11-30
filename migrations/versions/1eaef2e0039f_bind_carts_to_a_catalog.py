"""bind carts to a catalog

Revision ID: 1eaef2e0039f
Revises: 465ccbf76c54
Create Date: 2026-11-30 13:37:26.331243

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "1eaef2e0039f"
down_revision: str | Sequence[str] | None = "465ccbf76c54"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_LINES = (
    "FROM cart_items ci "
    "JOIN product_variants v ON v.id = ci.variant_id "
    "JOIN products p ON p.id = v.product_id "
    "WHERE ci.cart_id = c.id"
)


def upgrade() -> None:
    """Add the nullable catalog binding and backfill unambiguous carts."""
    op.add_column("carts", sa.Column("catalog_id", sa.Uuid(), nullable=True))

    # Bind only carts whose lines all resolve to one catalog. Empty carts and
    # legacy mixed carts stay NULL, so the next add can bind or reject them.
    op.execute(
        sa.text(
            "UPDATE carts c SET catalog_id = ("
            f"  SELECT p.catalog_id {_LINES} LIMIT 1"
            ") WHERE c.catalog_id IS NULL AND ("
            f"  SELECT COUNT(DISTINCT p.catalog_id) {_LINES}"
            ") = 1"
        )
    )

    op.create_index(op.f("ix_carts_catalog_id"), "carts", ["catalog_id"], unique=False)
    op.create_foreign_key(
        "fk_carts_catalog_id_catalogs",
        "carts",
        "catalogs",
        ["catalog_id"],
        ["id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    """Drop the catalog binding."""
    op.drop_constraint("fk_carts_catalog_id_catalogs", "carts", type_="foreignkey")
    op.drop_index(op.f("ix_carts_catalog_id"), table_name="carts")
    op.drop_column("carts", "catalog_id")
