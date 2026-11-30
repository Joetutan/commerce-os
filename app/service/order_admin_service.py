from uuid import UUID

from fastapi import HTTPException, status

from app.models.order_model import OrderStatus
from app.repository.order_admin_repository import OrderAdminRepository
from app.schemas.order_schema import OrderPageResponse, OrderResponse

ALLOWED = {
    OrderStatus.PENDING: frozenset({OrderStatus.CONFIRMED, OrderStatus.CANCELLED}),
    OrderStatus.CONFIRMED: frozenset({OrderStatus.FULFILLED, OrderStatus.CANCELLED}),
    OrderStatus.FULFILLED: frozenset(),
    OrderStatus.CANCELLED: frozenset(),
}


class OrderAdminService:
    def __init__(self, repository: OrderAdminRepository) -> None:
        self.repository = repository

    def list_orders(
        self, status: OrderStatus | None, limit: int, offset: int
    ) -> OrderPageResponse:
        items, total = self.repository.get_orders(
            status=status, limit=limit, offset=offset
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

        if not self.repository.transition_order(
            order_id=order_id, expected=order.status, target=target
        ):
            self.repository.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Order changed; retry",
            )

        self.repository.commit()
        return OrderResponse.model_validate(
            self.repository.get_order_by_id(order_id=order_id)
        )
