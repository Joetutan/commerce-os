"""Provider webhook endpoint."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.configs.db_connection import get_db
from app.payments.dependencies import get_payment_provider
from app.payments.protocol import InvalidWebhookSignature, PaymentProvider
from app.repository.inventory_repository import InventoryRepository
from app.repository.order_repository import OrderRepository
from app.repository.payment_repository import PaymentRepository
from app.service.payment_webhook_service import PaymentWebhookService

router = APIRouter(prefix="/api/v1/webhooks/payments", tags=["payments-webhook"])


def get_payment_webhook_service(
    db: Annotated[Session, Depends(get_db)],
    provider: Annotated[PaymentProvider, Depends(get_payment_provider)],
) -> PaymentWebhookService:
    return PaymentWebhookService(
        payment_repository=PaymentRepository(db),
        order_repository=OrderRepository(db),
        inventory_repository=InventoryRepository(db),
        provider=provider,
    )


@router.post("/{provider_name}", status_code=status.HTTP_200_OK)
async def receive_payment_webhook(
    provider_name: str,
    request: Request,
    service: Annotated[PaymentWebhookService, Depends(get_payment_webhook_service)],
) -> dict[str, str]:
    if provider_name != service.provider.name:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Unknown payment provider",
        )

    payload = await request.body()

    signature = request.headers.get("stripe-signature") or request.headers.get(
        "x-webhook-signature"
    )
    if not signature:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Missing webhook signature"
        )

    try:
        await run_in_threadpool(
            service.handle,
            payload=payload,
            signature=signature,
        )
    except InvalidWebhookSignature as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid webhook signature",
        ) from exc
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return {"status": "ok"}
