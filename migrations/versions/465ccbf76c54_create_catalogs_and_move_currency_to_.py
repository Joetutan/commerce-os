"""create catalogs and move currency to catalog

Revision ID: 465ccbf76c54
Revises: 2eb92c140db2
Create Date: 2026-11-28 23:15:15.360216

"""

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "465ccbf76c54"
down_revision: str | Sequence[str] | None = "2eb92c140db2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create catalogs, attach products, and move currency off variants."""
    op.create_table(
        "catalogs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.String(length=255), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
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
        sa.CheckConstraint(
            "char_length(currency) = 3", name="ck_catalogs_currency_length"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_catalogs_slug"), "catalogs", ["slug"], unique=True)

    op.add_column("products", sa.Column("catalog_id", sa.Uuid(), nullable=True))

    bind = op.get_bind()

    # One catalog per product is only possible when the product's variants
    # already share a currency. Fail loudly instead of silently re-denominating.
    mixed = (
        bind.execute(
            sa.text(
                "SELECT product_id FROM product_variants "
                "GROUP BY product_id HAVING COUNT(DISTINCT currency) > 1"
            )
        )
        .scalars()
        .all()
    )
    if mixed:
        raise RuntimeError(
            "Cannot assign one catalog per product; these products mix "
            f"currencies: {', '.join(str(product_id) for product_id in mixed)}. "
            "Split or reprice them before upgrading."
        )

    currencies = (
        bind.execute(
            sa.text("SELECT DISTINCT currency FROM product_variants ORDER BY currency")
        )
        .scalars()
        .all()
    )

    catalog_ids: dict[str, uuid.UUID] = {}
    for currency in currencies:
        catalog_id = uuid.uuid4()
        catalog_ids[currency] = catalog_id
        bind.execute(
            sa.text(
                "INSERT INTO catalogs "
                "(id, slug, name, currency, created_at, updated_at) "
                "VALUES (:id, :slug, :name, :currency, now(), now())"
            ),
            {
                "id": catalog_id,
                "slug": f"default-{currency.lower()}",
                "name": f"Default ({currency})",
                "currency": currency,
            },
        )

    # Products with variants inherit the currency of their first variant.
    bind.execute(
        sa.text(
            "UPDATE products p SET catalog_id = c.id FROM catalogs c "
            "WHERE c.currency = ("
            "  SELECT v.currency FROM product_variants v "
            "  WHERE v.product_id = p.id ORDER BY v.sku LIMIT 1"
            ")"
        )
    )

    # Draft products without variants still need a catalog.
    if catalog_ids:
        fallback_id = catalog_ids[min(catalog_ids)]
        bind.execute(
            sa.text("UPDATE products SET catalog_id = :id WHERE catalog_id IS NULL"),
            {"id": fallback_id},
        )
    elif bind.execute(sa.text("SELECT 1 FROM products LIMIT 1")).first():
        raise RuntimeError(
            "Products exist but have no variants, so no catalog currency can be "
            "inferred. Add a variant or assign a catalog before upgrading."
        )

    op.alter_column("products", "catalog_id", existing_type=sa.Uuid(), nullable=False)
    op.create_foreign_key(
        "fk_products_catalog_id_catalogs",
        "products",
        "catalogs",
        ["catalog_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(
        op.f("ix_products_catalog_id"), "products", ["catalog_id"], unique=False
    )

    op.drop_column("product_variants", "currency")


def downgrade() -> None:
    """Restore per-variant currency from the catalog."""
    op.add_column(
        "product_variants", sa.Column("currency", sa.String(length=3), nullable=True)
    )
    op.execute(
        sa.text(
            "UPDATE product_variants v SET currency = c.currency "
            "FROM products p JOIN catalogs c ON c.id = p.catalog_id "
            "WHERE v.product_id = p.id"
        )
    )
    op.alter_column(
        "product_variants",
        "currency",
        existing_type=sa.String(length=3),
        nullable=False,
    )

    op.drop_index(op.f("ix_products_catalog_id"), table_name="products")
    op.drop_constraint(
        "fk_products_catalog_id_catalogs", "products", type_="foreignkey"
    )
    op.drop_column("products", "catalog_id")
    op.drop_index(op.f("ix_catalogs_slug"), table_name="catalogs")
    op.drop_table("catalogs")
