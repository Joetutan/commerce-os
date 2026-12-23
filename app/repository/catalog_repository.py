from decimal import Decimal
from uuid import UUID

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.sql.selectable import Exists, ScalarSelect

from app.models.catalog_model import (
    Product,
    ProductStatus,
    ProductVariant,
)
from app.models.inventory_model import Inventory


class CatalogRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_active_products(
        self,
        limit: int,
        offset: int,
        catalog_id: UUID | None = None,
        key_word: str | None = None,
        brand: str | None = None,
        min_price: Decimal | None = None,
        max_price: Decimal | None = None,
        available: bool | None = None,
    ) -> tuple[list[Product], int]:

        criteria = [Product.status == ProductStatus.ACTIVE]

        if catalog_id is not None:
            criteria.append(Product.catalog_id == catalog_id)

        if key_word:
            pattern = f"%{self._escape_like(key_word)}%"
            criteria.append(
                or_(
                    Product.name.ilike(pattern, escape="\\"),
                    Product.slug.ilike(pattern, escape="\\"),
                    Product.brand.ilike(pattern, escape="\\"),
                    func.coalesce(Product.description, "").ilike(pattern, escape="\\"),
                    exists(
                        select(ProductVariant.id).where(
                            ProductVariant.product_id == Product.id,
                            or_(
                                ProductVariant.sku.ilike(pattern, escape="\\"),
                                ProductVariant.name.ilike(pattern, escape="\\"),
                            ),
                        )
                    ),
                )
            )

        if brand:
            criteria.append(func.lower(Product.brand) == brand.lower())

        if min_price is not None or max_price is not None:
            lowest_price = self._min_price_subquery()
            if min_price is not None:
                criteria.append(lowest_price >= min_price)
            if max_price is not None:
                criteria.append(lowest_price <= max_price)

        if available is not None:
            sellable_variant = self._available_variant_exists()
            criteria.append(sellable_variant if available else ~sellable_variant)

        statement = (
            select(Product)
            .where(*criteria)
            .order_by(Product.name, Product.id)
            .limit(limit)
            .offset(offset)
        )
        items = list(self.db.scalars(statement).all())
        total = (
            self.db.scalar(select(func.count()).select_from(Product).where(*criteria))
            or 0
        )
        return items, total

    def get_product(self, slug: str) -> Product | None:
        statement = select(Product).where(
            Product.slug == slug, Product.status == ProductStatus.ACTIVE
        )
        return self.db.scalar(statement)

    def get_variant(self, sku: str) -> ProductVariant | None:
        statement = (
            select(ProductVariant)
            .join(ProductVariant.product)
            .where(ProductVariant.sku == sku, Product.status == ProductStatus.ACTIVE)
            .options(selectinload(ProductVariant.product))
        )
        return self.db.scalar(statement)

    def _escape_like(self, value: str) -> str:
        return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    def _min_price_subquery(self) -> ScalarSelect[Decimal]:
        return (
            select(func.min(ProductVariant.price))
            .where(ProductVariant.product_id == Product.id)
            .correlate(Product)
            .scalar_subquery()
        )

    def _available_variant_exists(self) -> Exists:
        return exists(
            select(ProductVariant.id)
            .outerjoin(Inventory, Inventory.variant_id == ProductVariant.id)
            .where(
                ProductVariant.product_id == Product.id,
                or_(
                    Inventory.variant_id.is_(None),
                    Inventory.on_hand - Inventory.reserved > 0,
                ),
            )
        )
