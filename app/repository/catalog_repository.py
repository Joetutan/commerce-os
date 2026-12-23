from uuid import UUID

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models.catalog_model import (
    Product,
    ProductStatus,
    ProductVariant,
)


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
