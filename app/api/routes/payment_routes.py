from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.configs.db_connection import get_db
from app.configs.env_settings import get_settings
from app.models.user_model import User
from app.payments.dependencies import get_payment_provider
from app.payments.protocol import PaymentProvider
from app.repository.order_repository import OrderRepository
from app.repository.payment_repository import PaymentRepository
from app.schemas.payment_schema import PaymentSessionResponse
from app.service.payment_service import PaymentService
from app.utils.auth_dependencies import get_current_user

router = APIRouter(prefix="/api/v1/orders", tags=["payments"])


def get_payment_service(
    db: Annotated[Session, Depends(get_db)],
    provider: Annotated[PaymentProvider, Depends(get_payment_provider)],
) -> PaymentService:
    """
    Build a request-scoped service.
    Both repositories share the same `Session`, so the order lock and the
    payment writes participate in one transaction.
    """
    return PaymentService(
        payment_repository=PaymentRepository(db),
        order_repository=OrderRepository(db),
        provider=provider,
        settings=get_settings(),
    )


@router.post("/{order_id}/payment-session", response_model=PaymentSessionResponse)
def create_payment_session(
    order_id: UUID,
    user: Annotated[User, Depends(get_current_user)],
    service: Annotated[PaymentService, Depends(get_payment_service)],
) -> PaymentSessionResponse:
    """
    Start or reuse a hosted checkout session for an order.
    The response is a URL to redirect the customer to; card data never touches
    this API. Payment confirmation arrives later through the provider webhook.
    """
    return service.create_session(order_id=order_id, user=user)
