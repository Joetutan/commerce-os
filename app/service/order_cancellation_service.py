"""shared cancellation policy for customer and admin order endpoints"""

from fastapi import HTTPException, status

from app.models.order_model import Order, OrderPaymentStatus
from app.models.payment_model import PaymentStatus
from app.payments.protocol import PaymentProvider
from app.repository.inventory_repository import InventoryRepository
from app.repository.order_repository import OrderRepository
from app.repository.payment_repository import PaymentRepository

CLOSED_PAYMENT_STATUSES = frozenset(
    {
        PaymentStatus.SUCCEEDED,
        PaymentStatus.EXPIRED,
        PaymentStatus.REFUNDED,
    }
)


class OrderCancellationService:
    def __init__(
        self,
        order_repository: OrderRepository,
        inventory_repository: InventoryRepository,
        payment_repository: PaymentRepository,
        provider: PaymentProvider | None,
    ) -> None:
        self.order_repository = order_repository
        self.inventory_repository = inventory_repository
        self.payment_repository = payment_repository
        self.provider = provider

    def cancel(self, order: Order) -> None:
        if order.payment_status == OrderPaymentStatus.PAID:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="Refund required"
            )

        if order.payment_status == OrderPaymentStatus.PENDING:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="Payment in progress"
            )

        self._expire_open_session(order)

        if not self.order_repository.cancel_pending(order.id):
            self.order_repository.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Order is no longer cancellable",
            )

        for item in sorted(order.items, key=lambda item: str(item.variant_id)):
            if not self.inventory_repository.release(
                variant_id=item.variant_id, quantity=item.quantity
            ):
                self.order_repository.rollback()
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    f"Could not release stock for {item.variant_sku}",
                )

    def _expire_open_session(self, order: Order) -> None:
        payment = self.payment_repository.get_latest_payment_for_order(order.id)

        if payment is None or not payment.provider_session_id:
            return

        if payment.status in CLOSED_PAYMENT_STATUSES:
            return

        if self.provider is None:
            return

        try:
            self.provider.expire_checkout_session(
                provider_session_id=payment.provider_session_id
            )
        except Exception as exc:
            self.order_repository.rollback()
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Could not expire the payment session",
            ) from exc

        # The provider session is closed; mirror that on the local attempt so
        # `get_open_payment` no longer reports it as usable.
        self.payment_repository.expire_attempt(payment.id)
