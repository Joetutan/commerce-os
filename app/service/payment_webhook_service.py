"""Apply provider webhook events to payments and orders."""

from uuid import UUID

from app.models.order_model import Order, OrderPaymentStatus, OrderStatus
from app.models.payment_model import Payment, PaymentStatus
from app.payments.protocol import PaymentProvider, ProviderEvent
from app.repository.inventory_repository import InventoryRepository
from app.repository.order_repository import OrderRepository
from app.repository.payment_repository import PaymentRepository

SUCCESS_EVENTS = frozenset({"checkout.session.completed"})
FAILURE_EVENTS = frozenset({"payment_intent.payment_failed"})
EXPIRY_EVENTS = frozenset({"checkout.session.expired"})
HANDLED_EVENTS = SUCCESS_EVENTS | FAILURE_EVENTS | EXPIRY_EVENTS


class PaymentWebhookService:
    def __init__(
        self,
        payment_repository: PaymentRepository,
        order_repository: OrderRepository,
        inventory_repository: InventoryRepository,
        provider: PaymentProvider,
    ) -> None:
        self.payment_repository = payment_repository
        self.order_repository = order_repository
        self.inventory_repository = inventory_repository
        self.provider = provider

    def handle(self, *, payload: bytes, signature: str) -> None:
        """Verify and apply one event in a single transaction."""
        event = self.provider.parse_webhook(payload=payload, signature=signature)

        try:
            self._handle(event)
            self.payment_repository.commit()
        except Exception:
            self.payment_repository.rollback()
            raise

    def _handle(self, event: ProviderEvent) -> None:
        event_id = self.payment_repository.insert_event(
            provider=self.provider.name,
            provider_event_id=event.event_id,
            event_type=event.event_type,
            payload=event.raw,
        )

        if event_id is None:
            return  # duplicate delivery

        if event.event_type not in HANDLED_EVENTS:
            self._finish(event_id, None, None, "Unsupported event type")
            return

        payment, order = self._resolve(event)
        if payment is None:
            self._finish(
                event_id,
                None,
                order.id if order else None,
                "Payment not found",
            )
            return

        if order is None:
            self._finish(event_id, payment.id, None, "Order not found")
            return

        error = self._validate(event, payment)
        if error is not None:
            self._finish(event_id, payment.id, order.id, error)
            return

        error = self._apply(event, payment, order)
        self._finish(event_id, payment.id, order.id, error)

    def _resolve(self, event: ProviderEvent) -> tuple[Payment | None, Order | None]:
        payment: Payment | None = None

        if event.payment_id is not None:
            payment = self.payment_repository.get_payment(event.payment_id)
            if payment is None:
                return None, self._get_order(event.order_id)

        elif event.provider_session_id is not None:
            payment = self.payment_repository.get_payment_by_provider_session_id(
                event.provider_session_id
            )
            if payment is None:
                return None, self._get_order(event.order_id)

        elif event.order_id is not None:
            payment = self.payment_repository.get_open_payment(event.order_id)

        if payment is None:
            return None, self._get_order(event.order_id)

        return payment, self.order_repository.get_order(payment.order_id)

    def _get_order(self, order_id: UUID | None) -> Order | None:
        if order_id is None:
            return None
        return self.order_repository.get_order(order_id)

    def _validate(self, event: ProviderEvent, payment: Payment) -> str | None:
        if event.payment_id is not None and event.payment_id != payment.id:
            return "Webhook payment does not match the resolved payment"

        if event.order_id is not None and event.order_id != payment.order_id:
            return "Webhook order does not match the resolved payment"

        if event.amount is None or event.currency is None:
            return "Webhook is missing amount or currency"

        if event.amount != payment.amount:
            return "Webhook amount does not match the payment"

        if event.currency.upper() != payment.currency.upper():
            return "Webhook currency does not match the payment"

        return None

    def _apply(
        self, event: ProviderEvent, payment: Payment, order: Order
    ) -> str | None:
        if event.event_type in SUCCESS_EVENTS:
            if not self.payment_repository.mark_succeeded(
                payment.id,
                provider_session_id=event.provider_session_id,
                provider_payment_id=event.provider_payment_id,
            ):
                current = self.payment_repository.get_payment(payment.id)
                if current is None or current.status != PaymentStatus.SUCCEEDED:
                    return f"Payment is {current.status if current else 'missing'}; success not applied "

            if not self.order_repository.apply_success(order.id):
                current_order = self.order_repository.get_order(order.id)
                if current_order is None:
                    return "Order not found"
                if not (
                    current_order.status == OrderStatus.CONFIRMED
                    and current_order.payment_status == OrderPaymentStatus.PAID
                ):
                    return f"Order is {current_order.status}; success not applied (refund may be required)"

            return None

        if event.event_type in FAILURE_EVENTS:
            if not self.payment_repository.mark_webhook_failed(
                payment.id,
                provider_payment_id=event.provider_payment_id,
            ):
                current = self.payment_repository.get_payment(payment.id)
                if current is None or current.status != PaymentStatus.FAILED:
                    return f"Payment is {current.status if current else 'missing'}; failure not applied"

            if not self.order_repository.mark_payment_failed(order.id):
                current_order = self.order_repository.get_order(order.id)
                if current_order is None:
                    return "Order not found"
                if current_order.payment_status != OrderPaymentStatus.FAILED:
                    return f"Order is {current_order.status}; failure not applied"

            return None

        if event.event_type in EXPIRY_EVENTS:
            if not self.payment_repository.mark_expired(payment.id):
                current = self.payment_repository.get_payment(payment.id)
                if current is None or current.status != PaymentStatus.EXPIRED:
                    return f"Payment is {current.status if current else 'missing'}; expiry not applied"

            open_payment = self.payment_repository.get_open_payment(order.id)

            if open_payment is not None and open_payment.id != payment.id:
                return "Newer payment session is open"

            # Expiry is a payment failure plus a cancellation; keep the two
            # axes consistent before the conditional cancel below.
            if not self.order_repository.mark_payment_failed(order.id):
                current_order = self.order_repository.get_order(order.id)
                if current_order is None:
                    return "Order not found"
                if current_order.payment_status != OrderPaymentStatus.FAILED:
                    return f"Order is {current_order.status}; expiry not applied"

            if not self.order_repository.cancel_pending(
                order.id, allow_payment_pending=True
            ):
                current_order = self.order_repository.get_order(order.id)

                if current_order is None:
                    return "Order not found"

                if current_order.status == OrderStatus.CANCELLED:
                    return None

                return f"Order is {current_order.status}; expiry not applied"

            for item in sorted(order.items, key=lambda item: str(item.variant_id)):
                if not self.inventory_repository.release(
                    variant_id=item.variant_id, quantity=item.quantity
                ):
                    raise RuntimeError(
                        f"Could not release stock for {item.variant_sku}"
                    )

            return None

        return "Unsupported event type"

    def _finish(
        self,
        event_id: UUID,
        payment_id: UUID | None,
        order_id: UUID | None,
        error: str | None,
    ) -> None:
        self.payment_repository.mark_event_processed(
            event_id,
            payment_id=payment_id,
            order_id=order_id,
            error=error,
        )
