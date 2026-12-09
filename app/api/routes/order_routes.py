from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.configs.db_connection import get_db
from app.models.order_model import OrderStatus
from app.models.user_model import User
from app.payments.dependencies import get_optional_payment_provider
from app.payments.protocol import PaymentProvider
from app.repository.cart_repository import CartRepository
from app.repository.inventory_repository import InventoryRepository
from app.repository.order_repository import OrderRepository
from app.repository.payment_repository import PaymentRepository
from app.schemas.order_schema import OrderPageResponse, OrderResponse
from app.service.order_cancellation_service import OrderCancellationService
from app.service.order_service import OrderService
from app.utils.auth_dependencies import get_current_user


def get_order_service(
    db: Annotated[Session, Depends(get_db)],
    provider: Annotated[PaymentProvider | None, Depends(get_optional_payment_provider)],
) -> OrderService:
    order_repository = OrderRepository(db)
    inventory_repository = InventoryRepository(db)
    return OrderService(
        order_repository=order_repository,
        cart_repository=CartRepository(db),
        inventory_repository=inventory_repository,
        cancellation_service=OrderCancellationService(
            order_repository=order_repository,
            inventory_repository=inventory_repository,
            payment_repository=PaymentRepository(db),
            provider=provider,
        ),
    )


router = APIRouter(prefix="/api/v1/orders", tags=["orders"])


# check-out, convert current user cart to order.
@router.post(
    "/checkout", response_model=OrderResponse, status_code=status.HTTP_201_CREATED
)
def check_out(
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[OrderService, Depends(get_order_service)],
) -> OrderResponse:
    return service.check_out(user)


# List current user orders, newest first
@router.get("", response_model=OrderPageResponse)
def list_orders(
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[OrderService, Depends(get_order_service)],
    status: Annotated[OrderStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OrderPageResponse:
    return service.list_orders(user=user, status=status, limit=limit, offset=offset)


# list specified-id order with snapshot items
@router.get("/{order_id}", response_model=OrderResponse)
def get_order(
    order_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[OrderService, Depends(get_order_service)],
) -> OrderResponse:
    return service.get_order(order_id=order_id, user_id=user.id)


# cancel specified-id order change status from pending to cancelled
@router.post("/{order_id}/cancel", response_model=OrderResponse)
def cancel_order(
    order_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[OrderService, Depends(get_order_service)],
) -> OrderResponse:
    return service.cancel_order(order_id=order_id, user_id=user.id)
