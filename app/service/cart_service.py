from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError

from app.models.cart_model import Cart
from app.repository.cart_repository import CartRepository
from app.repository.inventory_repository import InventoryRepository
from app.schemas.cart_schema import CartItemCreate, CartItemUpdate, CartResponse

MAX_LINE_QUANTITY = 99


class CartService:
    def __init__(
        self, repository: CartRepository, inventory: InventoryRepository
    ) -> None:
        self.repository = repository
        self.inventory = inventory

    def get_cart(self, user_id: UUID) -> Cart:
        cart = self.repository.get_cart_by_user(user_id=user_id)
        if cart is None:
            cart = self.create_cart(user_id=user_id)
        return cart

    def create_cart(self, user_id: UUID) -> Cart:
        try:
            cart = self.repository.create_cart(user_id=user_id)
            self.repository.commit()
            return cart
        except IntegrityError:
            self.repository.rollback()
            existing = self.repository.get_cart_by_user(user_id=user_id)
            if existing is None:
                raise
            return existing

    def add_item(self, user_id: UUID, data: CartItemCreate) -> CartResponse:
        variant = self.repository.get_active_variant(variant_id=data.variant_id)
        if variant is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Variant not found"
            )

        cart = self.get_cart(user_id)
        cart_id = cart.id
        catalog_id = variant.product.catalog_id

        if not self.repository.bind_catalog(cart_id=cart_id, catalog_id=catalog_id):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Cart belongs to another catalog",
            )

        item = self.repository.get_item(cart_id=cart.id, variant_id=variant.id)

        target = data.quantity + (item.quantity if item else 0)
        available = self.inventory.get_available(variant.id)

        if available is not None and target > available:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Insufficient stock for {variant.sku}",
            )

        if item is None:
            try:
                self.repository.insert_item(
                    cart_id=cart.id,
                    variant_id=variant.id,
                    quantity=data.quantity,
                )
                self.repository.commit()
            except IntegrityError:
                self.repository.rollback()
                if not self.repository.bind_catalog(
                    cart_id=cart_id, catalog_id=catalog_id
                ):
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Cart belongs to another catalog",
                    )

                if not self.repository.increment_item(
                    cart_id=cart.id,
                    variant_id=variant.id,
                    quantity=data.quantity,
                    max_quantity=MAX_LINE_QUANTITY,
                ):
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Quantity limit exceeded",
                    )
                self.repository.commit()
        else:
            if not self.repository.increment_item(
                cart_id=cart.id,
                variant_id=variant.id,
                quantity=data.quantity,
                max_quantity=MAX_LINE_QUANTITY,
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Quantity limit exceeded",
                )
            self.repository.commit()

        return CartResponse.model_validate(
            self.repository.get_cart_by_user(user_id=user_id)
        )

    def update_item(
        self, user_id: UUID, item_id: UUID, data: CartItemUpdate
    ) -> CartResponse:

        cart = self.repository.get_cart_by_user(user_id=user_id)
        if cart is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Cart not found"
            )

        item = self.repository.get_item_by_id(cart_id=cart.id, item_id=item_id)
        if item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Cart item not found"
            )

        available = self.inventory.get_available(item.variant_id)

        if available is not None and data.quantity > available:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Insufficient stock for {item.variant.sku}",
            )

        if not self.repository.set_item_quantity(
            cart_id=cart.id, item_id=item_id, quantity=data.quantity
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Cart item not found"
            )

        self.repository.commit()
        return CartResponse.model_validate(
            self.repository.get_cart_by_user(user_id=user_id)
        )

    def delete_item(self, user_id: UUID, item_id: UUID) -> None:
        cart = self.repository.get_cart_by_user(user_id=user_id)
        if cart is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Cart not found"
            )

        if not self.repository.delete_item(cart_id=cart.id, item_id=item_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Cart item not found"
            )
        self.repository.reset_catalog_if_empty(cart_id=cart.id)
        self.repository.commit()
