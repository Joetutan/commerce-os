from uuid import UUID

from fastapi import HTTPException, status

from app.models.order_model import Order, OrderPaymentStatus, OrderStatus
from app.repository.inventory_repository import InventoryRepository
from app.repository.order_admin_repository import OrderAdminRepository
from app.schemas.order_schema import OrderPageResponse, OrderResponse
from app.service.order_cancellation_service import OrderCancellationService

ALLOWED = {
    OrderStatus.PENDING: frozenset({OrderStatus.CONFIRMED, OrderStatus.CANCELLED}),
    OrderStatus.CONFIRMED: frozenset({OrderStatus.FULFILLED, OrderStatus.CANCELLED}),
    OrderStatus.FULFILLED: frozenset(),
    OrderStatus.CANCELLED: frozenset(),
}


class OrderAdminService:
    def __init__(
        self,
        repository: OrderAdminRepository,
        inventory_repository: InventoryRepository,
        cancellation_service: OrderCancellationService,
    ) -> None:
        self.repository = repository
        self.inventory_repository = inventory_repository
        self.cancellation_service = cancellation_service

    def list_orders(
        self,
        status: OrderStatus | None,
        payment_status: OrderPaymentStatus | None,
        limit: int,
        offset: int,
    ) -> OrderPageResponse:
        items, total = self.repository.get_orders(
            status=status,
            payment_status=payment_status,
            limit=limit,
            offset=offset,
        )
        orders = [OrderResponse.model_validate(item) for item in items]
        return OrderPageResponse(
            items=orders,
            total=total,
            limit=limit,
            offset=offset,
        )

    def get_order(self, order_id: UUID) -> OrderResponse:
        order = self.repository.get_order_by_id(order_id=order_id)
        if order is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Order not found"
            )
        return OrderResponse.model_validate(order)

    def transition_order(self, order_id: UUID, target: OrderStatus) -> OrderResponse:

        order = self.repository.get_order_by_id(order_id=order_id)

        if order is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Order not found"
            )

        if target not in ALLOWED[order.status]:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot move {order.status} to {target}",
            )

        if target == OrderStatus.CANCELLED:
            self.cancellation_service.cancel(order)
            self.repository.commit()
            return OrderResponse.model_validate(
                self.repository.get_order_by_id(order_id=order_id)
            )

        if (
            target == OrderStatus.FULFILLED
            and order.payment_status != OrderPaymentStatus.PAID
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="Payment required"
            )

        if not self.repository.transition_order(
            order_id=order_id, expected=order.status, target=target
        ):
            self.repository.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Order changed; retry",
            )
        """self.apply_inventory_effect(order, target)"""

        if target == OrderStatus.FULFILLED:
            self.consume_stock(order)

        self.repository.commit()
        return OrderResponse.model_validate(
            self.repository.get_order_by_id(order_id=order_id)
        )

    def apply_inventory_effect(self, order: Order, target: OrderStatus) -> None:
        if target == OrderStatus.CANCELLED:
            self.release_stock(order)
        elif target == OrderStatus.FULFILLED:
            self.consume_stock(order)

    def release_stock(self, order: Order) -> None:
        for item in sorted(order.items, key=lambda x: str(x.variant_id)):
            if not self.inventory_repository.release(
                variant_id=item.variant_id, quantity=item.quantity
            ):
                self.repository.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Could not release stock for {item.variant_sku}",
                )

    def consume_stock(self, order: Order) -> None:
        for item in sorted(order.items, key=lambda x: str(x.variant_id)):
            if not self.inventory_repository.consume(
                variant_id=item.variant_id, quantity=item.quantity
            ):
                self.repository.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Could not consume stock for {item.variant_sku}",
                )
