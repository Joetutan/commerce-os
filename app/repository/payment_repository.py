from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.models.payment_model import (
    OPEN_PAYMENT_STATUSES,
    Payment,
    PaymentEvent,
    PaymentStatus,
)

WEBHOOK_SOURCE_STATUSES = frozenset(
    {
        PaymentStatus.CREATING,
        PaymentStatus.REQUIRES_PAYMENT,
        PaymentStatus.PROCESSING,
    }
)

CANCEL_EXPIRABLE_STATUSES = frozenset(
    {
        PaymentStatus.CREATING,
        PaymentStatus.REQUIRES_PAYMENT,
        PaymentStatus.PROCESSING,
        PaymentStatus.FAILED,
    }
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

    def get_payment(self, payment_id: UUID) -> Payment | None:
        return self.db.get(Payment, payment_id)

    def get_payment_by_provider_session_id(
        self, provider_session_id: str
    ) -> Payment | None:
        statement = select(Payment).where(
            Payment.provider_session_id == provider_session_id
        )
        return self.db.scalar(statement)

    def get_latest_payment_for_order(self, order_id: UUID) -> Payment | None:
        """Return the most recent attempt, closed or open for cancellation"""
        statement = (
            select(Payment)
            .where(Payment.order_id == order_id)
            .order_by(Payment.created_at.desc(), Payment.id.desc())
            .limit(1)
        )

        return self.db.scalar(statement)

    def expire_attempt(self, payment_id: UUID) -> bool:
        """
        Expire any attempt that is not already terminal
        Unlike 'mark_expired', this also covers a 'failed' attempt whose
        provider session may still be open
        (a Stripe payment intent can fail while its Checkout Session stays open for a retry)
        """
        return self._transition_payment(
            payment_id, expected=CANCEL_EXPIRABLE_STATUSES, target=PaymentStatus.EXPIRED
        )

    def insert_event(
        self,
        *,
        provider: str,
        provider_event_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> UUID | None:
        """Insert once; return None when the event was already stored"""
        statement = (
            insert(PaymentEvent)
            .values(
                id=uuid4(),
                provider=provider,
                provider_event_id=provider_event_id,
                event_type=event_type,
                payload=payload,
            )
            .on_conflict_do_nothing(constraint="uq_payment_events_provider_event")
            .returning(PaymentEvent.id)
        )
        return self.db.scalar(statement)

    def mark_event_processed(
        self,
        event_id: UUID,
        *,
        payment_id: UUID | None,
        order_id: UUID | None,
        error: str | None,
    ) -> None:
        statement = (
            update(PaymentEvent)
            .where(PaymentEvent.id == event_id)
            .values(
                payment_id=payment_id,
                order_id=order_id,
                processed_at=datetime.now(UTC),
                processing_error=error,
            )
        )
        self.db.execute(statement.execution_options(synchronize_session=False))

    def _transition_payment(
        self,
        payment_id: UUID,
        *,
        expected: frozenset[PaymentStatus],
        target: PaymentStatus,
        provider_session_id: str | None = None,
        provider_payment_id: str | None = None,
    ) -> bool:
        values: dict[str, Any] = {"status": target}
        if provider_session_id is not None:
            values["provider_session_id"] = provider_session_id
        if provider_payment_id is not None:
            values["provider_payment_id"] = provider_payment_id

        statement = (
            update(Payment)
            .where(
                Payment.id == payment_id,
                Payment.status.in_(expected),
            )
            .values(**values)
        )
        return (
            cast(
                CursorResult[Any],
                self.db.execute(statement.execution_options(synchronize_session=False)),
            ).rowcount
            > 0
        )

    def mark_succeeded(
        self,
        payment_id: UUID,
        *,
        provider_session_id: str | None,
        provider_payment_id: str | None,
    ) -> bool:
        return self._transition_payment(
            payment_id,
            expected=WEBHOOK_SOURCE_STATUSES,
            target=PaymentStatus.SUCCEEDED,
            provider_session_id=provider_session_id,
            provider_payment_id=provider_payment_id,
        )

    def mark_webhook_failed(
        self,
        payment_id: UUID,
        *,
        provider_payment_id: str | None,
    ) -> bool:
        return self._transition_payment(
            payment_id,
            expected=WEBHOOK_SOURCE_STATUSES,
            target=PaymentStatus.FAILED,
            provider_payment_id=provider_payment_id,
        )

    def mark_expired(self, payment_id: UUID) -> bool:
        return self._transition_payment(
            payment_id,
            expected=WEBHOOK_SOURCE_STATUSES,
            target=PaymentStatus.EXPIRED,
        )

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
            cast(
                CursorResult[Any],
                self.db.execute(statement.execution_options(synchronize_session=False)),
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
            cast(
                CursorResult[Any],
                self.db.execute(statement.execution_options(synchronize_session=False)),
            ).rowcount
            > 0
        )

    def commit(self) -> None:
        """Commit the current transaction and release any row locks."""
        self.db.commit()

    def rollback(self) -> None:
        """Roll back the current transaction and release any row locks."""
        self.db.rollback()
