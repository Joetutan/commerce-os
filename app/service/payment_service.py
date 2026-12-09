from datetime import UTC, datetime, timedelta
from typing import NoReturn
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError

from app.configs.env_settings import Settings
from app.models.order_model import OrderPaymentStatus, OrderStatus
from app.models.payment_model import Payment, PaymentStatus
from app.models.user_model import User
from app.payments.protocol import PaymentProvider
from app.repository.order_repository import OrderRepository
from app.repository.payment_repository import PaymentRepository
from app.schemas.payment_schema import PaymentSessionResponse


class PaymentService:
    """Create and reuse hosted-checkout sessions for payable orders."""

    def __init__(
        self,
        payment_repository: PaymentRepository,
        order_repository: OrderRepository,
        provider: PaymentProvider,
        settings: Settings,
    ) -> None:
        self.payment_repository = payment_repository
        self.order_repository = order_repository
        self.provider = provider
        self.settings = settings

    def create_session(self, *, user: User, order_id: UUID) -> PaymentSessionResponse:
        """
        Return a hosted checkout URL for one of the user's orders.

        The flow has two transaction boundaries:

        1. Lock the order row and validate that it is payable.
        2. Reuse an open session, or persist a `creating` intent and commit.
        3. Call the provider with no database transaction or row lock held.
        4. Persist the provider session, commit, and return the URL.

        Step 3 is outside the transaction on purpose: a slow provider must not
        hold the order lock or tie up a database connection.
        """
        # Step 1: lock the order row. This serializes two concurrent "start
        # payment" requests; the partial unique index is the database backstop.
        order = self.order_repository.get_order_for_update(
            user_id=user.id, order_id=order_id
        )

        if order is None:
            self._reject(status.HTTP_404_NOT_FOUND, "Order not found")

        if order.total <= 0:
            self._reject(
                status.HTTP_409_CONFLICT,
                "Order total must be positive",
            )

        # Reject orders that cannot be paid. `_reject` rolls back first so the
        # row lock is released before the error reaches the client.
        if order.status != OrderStatus.PENDING:
            self._reject(
                status.HTTP_409_CONFLICT,
                f"Order is {order.status} and cannot be paid",
            )

        if order.payment_status == OrderPaymentStatus.PAID:
            self._reject(status.HTTP_409_CONFLICT, "Order is already paid")

        if order.payment_status == OrderPaymentStatus.REFUNDED:
            self._reject(status.HTTP_409_CONFLICT, "Order was refunded")

        if order.payment_status not in (
            OrderPaymentStatus.UNPAID,
            OrderPaymentStatus.PENDING,
            OrderPaymentStatus.FAILED,
        ):
            self._reject(
                status.HTTP_409_CONFLICT,
                f"Order payment state is {order.payment_status}",
            )

        # Step 2: an open attempt already exists. Reuse it instead of creating
        # a duplicate. Commit to release the lock before building the response.
        open_payment = self.payment_repository.get_open_payment(order.id)
        if open_payment is not None:
            self.payment_repository.commit()
            return self._reuse_open_payment(open_payment)

        # `pending` with no open payment means a previous attempt was lost
        # (for example, a crash between intent commit and provider call).
        if order.payment_status == OrderPaymentStatus.PENDING:
            self._reject(
                status.HTTP_409_CONFLICT,
                "Payment state is inconsistent",
            )

        # Config is checked after reuse: an existing session can still be
        # returned even if the success/cancel URLs were removed.
        success_url = self.settings.payment_success_url
        cancel_url = self.settings.payment_cancel_url
        if not success_url or not cancel_url:
            self._reject(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "Payments are not configured",
            )

        # Step 3: persist the intent before calling the provider. The row gives
        # us a stable id for the provider idempotency key and blocks concurrent
        # requests while the provider is working.
        payment = Payment(
            order_id=order.id,
            provider=self.provider.name,
            amount=order.total,
            currency=order.currency,
            status=PaymentStatus.CREATING,
        )

        # Commit before the provider call: this releases the order lock and
        # makes the `creating` row visible to concurrent requests.
        try:
            self.payment_repository.create_payment(payment)
            order.payment_status = OrderPaymentStatus.PENDING
            self.payment_repository.commit()
        except IntegrityError as exc:
            # Another request created an open payment between the lookup and
            # the insert. The partial unique index is the backstop; re-read and
            # reuse the winner instead of failing the customer.
            self.payment_repository.rollback()
            open_payment = self.payment_repository.get_open_payment(order_id)
            if open_payment is not None:
                return self._reuse_open_payment(open_payment)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Payment session already exists",
            ) from exc

        # Step 4: call the provider outside the DB transaction. `expires_at` is
        # a request; the provider may adjust it, so persist its value below.
        expires_at = datetime.now(UTC) + timedelta(
            minutes=self.settings.payment_session_expires_minutes
        )

        try:
            session = self.provider.create_checkout_session(
                order_id=order.id,
                payment_id=payment.id,
                amount=payment.amount,
                currency=payment.currency,
                success_url=success_url,
                cancel_url=cancel_url,
                idempotency_key=str(payment.id),
                expires_at=expires_at,
            )
        except Exception as exc:
            # Provider failed. Mark this attempt failed so a retry can create a
            # new one; the order stays pending and stock stays reserved (D3).
            if self.payment_repository.mark_failed(payment.id):
                order.payment_status = OrderPaymentStatus.FAILED
            self.payment_repository.commit()
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Payment provider failed",
            ) from exc

        # Step 5: persist the provider identifiers and hosted URL. The update
        # only applies while the row is still `creating`.
        if not self.payment_repository.set_session(
            payment.id,
            provider_session_id=session.provider_session_id,
            checkout_url=session.checkout_url,
            expires_at=session.expires_at,
        ):
            self.payment_repository.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Payment session changed while being created",
            )

        self.payment_repository.commit()

        # Commit the session details, then hand the client the hosted URL. The
        # redirect is UX only; the signed webhook is the source of truth.
        return PaymentSessionResponse(
            payment_id=payment.id,
            status=PaymentStatus.REQUIRES_PAYMENT,
            checkout_url=session.checkout_url,
            expires_at=session.expires_at,
        )

    def _reuse_open_payment(self, payment: Payment) -> PaymentSessionResponse:
        """Return an existing open session, or explain why it cannot be reused."""
        # Another request is still talking to the provider; it will persist the
        # URL when it finishes. Creating a second session here would duplicate.
        if payment.status == PaymentStatus.CREATING:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Payment session is being created",
            )

        # Only `requires_payment` rows have a usable URL; `processing` is
        # already being paid and must not start a second checkout.
        if payment.status != PaymentStatus.REQUIRES_PAYMENT:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Payment is {payment.status}",
            )

        # A row without a URL is mid-write or corrupt; do not send the client
        # to an empty location.
        if not payment.checkout_url:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Payment session is incomplete",
            )

        # D4: the provider expiry webhook owns the terminal transition. Here we
        # only refuse to hand back a session that is already past its expiry.
        if payment.expires_at is not None and payment.expires_at <= datetime.now(UTC):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Payment session expired",
            )

        return PaymentSessionResponse(
            payment_id=payment.id,
            status=PaymentStatus.REQUIRES_PAYMENT,
            checkout_url=payment.checkout_url,
            expires_at=payment.expires_at,
        )

    def _reject(self, status_code: int, detail: str) -> NoReturn:
        """Roll back so the order lock is released, then raise the HTTP error."""
        self.payment_repository.rollback()
        raise HTTPException(status_code=status_code, detail=detail)
