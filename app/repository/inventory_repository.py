from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models.catalog_model import ProductVariant
from app.models.inventory_model import Inventory


class InventoryRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_inventory(self, limit: int, offset: int) -> tuple[list[Inventory], int]:
        statement = (
            select(Inventory)
            .options(
                selectinload(Inventory.variant).selectinload(ProductVariant.product)
            )
            .join(Inventory.variant)
            .order_by(ProductVariant.sku, Inventory.variant_id)
            .limit(limit)
            .offset(offset)
        )
        items = list(self.db.scalars(statement).all())
        total = self.db.scalar(select(func.count()).select_from(Inventory)) or 0
        return items, total
