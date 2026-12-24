from typing import Any, cast
from uuid import UUID

from sqlalchemy import delete, or_, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session, selectinload

from app.models.cart_model import Cart, CartItem
from app.models.catalog_model import Product, ProductStatus, ProductVariant


class CartRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_cart_by_user(self, user_id: UUID) -> Cart | None:
        statement = (
            select(Cart)
            .where(Cart.user_id == user_id)
            .options(
                selectinload(Cart.items)
                .selectinload(CartItem.variant)
                .selectinload(ProductVariant.product)
            )
            .execution_options(populate_existing=True)
        )
        return self.db.scalar(statement)

    def bind_catalog(self, cart_id: UUID, catalog_id: UUID) -> bool:
        """Bind an unbound cart, or confirm it already belongs to `catalog_id`.

        The `IS NULL` branch makes the first add a compare-and-set; the
        equality branch allows repeat adds from the same catalog. A cart
        bound to another catalog matches no row.
        """
        statement = (
            update(Cart)
            .where(
                Cart.id == cart_id,
                or_(Cart.catalog_id.is_(None), Cart.catalog_id == catalog_id),
            )
            .values(catalog_id=catalog_id)
        )
        return cast(CursorResult[Any], self.db.execute(statement)).rowcount > 0

    def create_cart(self, user_id: UUID) -> Cart:
        cart = Cart(user_id=user_id)
        self.db.add(cart)
        self.db.flush()
        return cart

    def get_active_variant(self, variant_id: UUID) -> ProductVariant | None:
        statement = (
            select(ProductVariant)
            .join(ProductVariant.product)
            .where(
                ProductVariant.id == variant_id,
                Product.status == ProductStatus.ACTIVE,
            )
            .options(selectinload(ProductVariant.product))
        )
        return self.db.scalar(statement)

    def get_item(self, cart_id: UUID, variant_id: UUID) -> CartItem | None:
        statement = select(CartItem).where(
            CartItem.cart_id == cart_id, CartItem.variant_id == variant_id
        )
        return self.db.scalar(statement)

    def get_item_by_id(self, cart_id: UUID, item_id: UUID) -> CartItem | None:
        statement = select(CartItem).where(
            CartItem.cart_id == cart_id, CartItem.id == item_id
        )
        return self.db.scalar(statement)

    def increment_item(
        self, cart_id: UUID, variant_id: UUID, quantity: int, max_quantity: int
    ) -> bool:
        statement = (
            update(CartItem)
            .where(
                CartItem.cart_id == cart_id,
                CartItem.variant_id == variant_id,
                CartItem.quantity + quantity <= max_quantity,
            )
            .values(quantity=CartItem.quantity + quantity)
        )
        return cast(CursorResult[Any], self.db.execute(statement)).rowcount > 0

    def set_item_quantity(self, cart_id: UUID, item_id: UUID, quantity: int) -> bool:
        statement = (
            update(CartItem)
            .where(CartItem.cart_id == cart_id, CartItem.id == item_id)
            .values(quantity=quantity)
        )
        return cast(CursorResult[Any], self.db.execute(statement)).rowcount > 0

    def get_cart_for_update(self, user_id: UUID) -> Cart | None:
        statement = (
            select(Cart)
            .where(Cart.user_id == user_id)
            .options(
                selectinload(Cart.items)
                .selectinload(CartItem.variant)
                .selectinload(ProductVariant.product)
            )
            .with_for_update()
        )
        return self.db.scalar(statement)

    def clear_items(self, cart_id: UUID) -> None:
        self.db.execute(delete(CartItem).where(CartItem.cart_id == cart_id))
        self.db.execute(update(Cart).where(Cart.id == cart_id).values(catalog_id=None))

    def delete_item(self, cart_id: UUID, item_id: UUID) -> bool:
        statement = delete(CartItem).where(
            CartItem.cart_id == cart_id, CartItem.id == item_id
        )
        return cast(CursorResult[Any], self.db.execute(statement)).rowcount > 0

    def reset_catalog_if_empty(self, cart_id: UUID) -> None:
        has_items = select(CartItem.id).where(CartItem.cart_id == cart_id).exists()
        self.db.execute(
            update(Cart).where(Cart.id == cart_id, ~has_items).values(catalog_id=None)
        )

    def insert_item(self, cart_id: UUID, variant_id: UUID, quantity: int) -> CartItem:
        item = CartItem(cart_id=cart_id, variant_id=variant_id, quantity=quantity)
        self.db.add(item)
        self.db.flush()
        return item

    def commit(self) -> None:
        self.db.commit()

    def rollback(self) -> None:
        self.db.rollback()
