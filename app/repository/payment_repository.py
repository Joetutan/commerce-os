from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.payment_model import (
    OPEN_PAYMENT_STATUSES,
    Payment,
    PaymentStatus,
)


class PaymentRepository:
    """Persistence for payment attempts.

    The open statuses match the partial unique index, so the database allows at
    most one open attempt per order.
    """

    def __init__(self, db: Session) -> None:
        self.db = db

    def get_open_payment(self, order_id: UUID) -> Payment | None:
        """Return the order's open attempt, if one exists."""
        statement = select(Payment).where(
            Payment.order_id == order_id,
            Payment.status.in_(OPEN_PAYMENT_STATUSES),
        )
        return self.db.scalar(statement)

    def create_payment(self, payment: Payment) -> Payment:
        """
        Insert the intent row and flush.
        Flushing assigns `payment.id`, which the service uses as the provider
        idempotency key before the network call.
        """
        self.db.add(payment)
        self.db.flush()
        return payment

    def set_session(
        self,
        payment_id: UUID,
        *,
        provider_session_id: str,
        checkout_url: str,
        expires_at: datetime | None,
    ) -> bool:
        """
        Store the provider session on a `creating` payment.
        The status guard makes the transition conditional: a late or duplicate
        caller cannot overwrite a payment that already advanced. Returns whether
        a row was updated.
        """
        statement = (
            update(Payment)
            .where(
                Payment.id == payment_id,
                Payment.status == PaymentStatus.CREATING,
            )
            .values(
                provider_session_id=provider_session_id,
                checkout_url=checkout_url,
                expires_at=expires_at,
                status=PaymentStatus.REQUIRES_PAYMENT,
            )
        )
        return (
            self.db.execute(
                statement.execution_options(synchronize_session=False)
            ).rowcount
            > 0
        )

    def mark_failed(self, payment_id: UUID) -> bool:
        """Fail a `creating` payment, leaving a retry possible.

        Only an in-flight `creating` row can fail. Returns False when another
        path already advanced the payment, so the caller does not clobber it.
        """
        statement = (
            update(Payment)
            .where(
                Payment.id == payment_id,
                Payment.status == PaymentStatus.CREATING,
            )
            .values(status=PaymentStatus.FAILED)
        )
        return (
            self.db.execute(
                statement.execution_options(synchronize_session=False)
            ).rowcount
            > 0
        )

    def commit(self) -> None:
        """Commit the current transaction and release any row locks."""
        self.db.commit()

    def rollback(self) -> None:
        """Roll back the current transaction and release any row locks."""
        self.db.rollback()
