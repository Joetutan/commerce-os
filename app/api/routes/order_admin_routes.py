from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.configs.db_connection import get_db
from app.models.order_model import OrderPaymentStatus, OrderStatus
from app.payments.dependencies import get_optional_payment_provider
from app.payments.protocol import PaymentProvider
from app.repository.inventory_repository import InventoryRepository
from app.repository.order_admin_repository import OrderAdminRepository
from app.repository.order_repository import OrderRepository
from app.repository.payment_repository import PaymentRepository
from app.schemas.order_admin_schema import OrderTransition
from app.schemas.order_schema import OrderPageResponse, OrderResponse
from app.service.order_admin_service import OrderAdminService
from app.service.order_cancellation_service import OrderCancellationService
from app.utils.auth_dependencies import require_admin

router = APIRouter(
    prefix="/api/v1/admin/orders",
    tags=["orders-admin"],
    dependencies=[Depends(require_admin)],
)


def get_order_admin_service(
    db: Annotated[Session, Depends(get_db)],
    provider: Annotated[PaymentProvider | None, Depends(get_optional_payment_provider)],
) -> OrderAdminService:
    order_repository = OrderRepository(db)
    inventory_repository = InventoryRepository(db)
    return OrderAdminService(
        repository=OrderAdminRepository(db),
        inventory_repository=inventory_repository,
        cancellation_service=OrderCancellationService(
            order_repository=order_repository,
            inventory_repository=inventory_repository,
            payment_repository=PaymentRepository(db),
            provider=provider,
        ),
    )


# list all orders, optional status filter, limit/ offset pagination.
@router.get("", response_model=OrderPageResponse)
def list_all_orders(
    service: Annotated[OrderAdminService, Depends(get_order_admin_service)],
    status: Annotated[OrderStatus | None, Query(alias="status")] = None,
    payment_status: Annotated[
        OrderPaymentStatus | None, Query(alias="payment_status")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OrderPageResponse:
    return service.list_orders(
        status=status,
        payment_status=payment_status,
        limit=limit,
        offset=offset,
    )


# single order specific order
@router.get("/{order_id}", response_model=OrderResponse)
def get_order(
    order_id: UUID,
    service: Annotated[OrderAdminService, Depends(get_order_admin_service)],
) -> OrderResponse:
    return service.get_order(order_id=order_id)


# transition order status
@router.post("/{order_id}/transition", response_model=OrderResponse)
def transition_order(
    order_id: UUID,
    data: OrderTransition,
    service: Annotated[OrderAdminService, Depends(get_order_admin_service)],
) -> OrderResponse:
    return service.transition_order(order_id=order_id, target=data.status)
