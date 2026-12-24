from enum import Enum
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, selectinload

from app.models.catalog_model import ProductVariant
from app.models.inventory_model import Inventory


class StockOutcome(Enum):
    RESERVED = "reserved"
    UNTRACKED = "untracked"
    INSUFFICIENT = "insufficient"
    NOT_FOUND = "not_found"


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

    def variant_exists(self, variant_id: UUID) -> bool:
        return (
            self.db.scalar(
                select(ProductVariant.id).where(ProductVariant.id == variant_id)
            )
            is not None
        )

    def get_by_variant_id(self, variant_id: UUID) -> Inventory | None:
        statement = (
            select(Inventory)
            .options(
                selectinload(Inventory.variant).selectinload(ProductVariant.product)
            )
            .where(Inventory.variant_id == variant_id)
            .execution_options(populate_existing=True)
        )
        return self.db.scalar(statement)

    def set_inventory_by_id(self, variant_id: UUID, on_hand: int) -> Inventory | None:
        statement = (
            insert(Inventory)
            .values(variant_id=variant_id, on_hand=on_hand, reserved=0)
            .on_conflict_do_update(
                index_elements=[Inventory.variant_id],
                set_={"on_hand": on_hand, "updated_at": func.now()},
                where=Inventory.reserved <= on_hand,
            )
            .returning(Inventory.variant_id)
        )

        updated = self.db.scalar(statement)
        if updated is None:
            # The row exists but reserved > on_hand.
            return None

        return self.get_by_variant_id(variant_id)

    def adjust_inventory_by_id(self, variant_id: UUID, delta: int) -> Inventory | None:
        statement = (
            update(Inventory)
            .where(
                Inventory.variant_id == variant_id,
                Inventory.on_hand + delta >= 0,
                Inventory.on_hand + delta >= Inventory.reserved,
            )
            .values(
                on_hand=Inventory.on_hand + delta,
                updated_at=func.now(),
            )
            .returning(Inventory.variant_id)
        )

        updated = self.db.scalar(statement.execution_options(synchronize_session=False))
        if updated is None:
            return None

        return self.get_by_variant_id(variant_id)

    def get_available(self, variant_id: UUID) -> int | None:
        return self.db.scalar(
            select(Inventory.on_hand - Inventory.reserved).where(
                Inventory.variant_id == variant_id
            )
        )

    def reserve(self, variant_id: UUID | None, quantity: int) -> StockOutcome:

        if quantity <= 0:
            raise ValueError("quantity must be positive")

        if variant_id is None:
            return StockOutcome.NOT_FOUND

        statement = (
            update(Inventory)
            .where(
                Inventory.variant_id == variant_id,
                Inventory.on_hand - Inventory.reserved >= quantity,
            )
            .values(reserved=Inventory.reserved + quantity, updated_at=func.now())
            .returning(Inventory.variant_id)
        )

        updated = self.db.scalar(statement.execution_options(synchronize_session=False))

        if updated is not None:
            return StockOutcome.RESERVED

        row_exists = self.db.scalar(
            select(Inventory.variant_id).where(Inventory.variant_id == variant_id)
        )

        if row_exists is not None:
            return StockOutcome.INSUFFICIENT

        if not self.variant_exists(variant_id=variant_id):
            return StockOutcome.NOT_FOUND

        return StockOutcome.UNTRACKED

    def release(self, variant_id: UUID | None, quantity: int) -> bool:

        if quantity <= 0:
            raise ValueError("quantity must be positive")

        if variant_id is None:
            return True

        statement = (
            update(Inventory)
            .where(
                Inventory.variant_id == variant_id,
                Inventory.reserved >= quantity,
            )
            .values(reserved=Inventory.reserved - quantity, updated_at=func.now())
            .returning(Inventory.variant_id)
        )

        updated = self.db.scalar(statement.execution_options(synchronize_session=False))

        if updated is not None:
            return True

        row_exists = self.db.scalar(
            select(Inventory.variant_id).where(Inventory.variant_id == variant_id)
        )

        return row_exists is None

    def consume(self, variant_id: UUID | None, quantity: int) -> bool:
        if quantity <= 0:
            raise ValueError("quantity must be positive")

        if variant_id is None:
            return True

        statement = (
            update(Inventory)
            .where(
                Inventory.variant_id == variant_id,
                Inventory.reserved >= quantity,
            )
            .values(
                on_hand=Inventory.on_hand - quantity,
                reserved=Inventory.reserved - quantity,
                updated_at=func.now(),
            )
            .returning(Inventory.variant_id)
        )

        updated = self.db.scalar(statement.execution_options(synchronize_session=False))

        if updated is not None:
            return True

        row_exists = self.db.scalar(
            select(Inventory.variant_id).where(Inventory.variant_id == variant_id)
        )

        return row_exists is None

    def commit(self) -> None:
        self.db.commit()

    def rollback(self) -> None:
        self.db.rollback()
