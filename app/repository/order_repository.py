from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.models.order_model import Order, OrderPaymentStatus, OrderStatus


class OrderRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_orders(
        self, user_id: UUID, status: OrderStatus | None, limit: int, offset: int
    ) -> tuple[list[Order], int]:
        criteria = [Order.user_id == user_id]
        if status:
            criteria.append(Order.status == status)
        statement = (
            select(Order)
            .where(*criteria)
            .order_by(Order.created_at.desc(), Order.id.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list(self.db.scalars(statement).all())
        total = (
            self.db.scalar(select(func.count()).select_from(Order).where(*criteria))
            or 0
        )
        return items, total

    def get_order_by_id(self, user_id: UUID, order_id: UUID) -> Order | None:
        statement = select(Order).where(Order.user_id == user_id, Order.id == order_id)
        return self.db.scalar(statement)

    def get_order_for_update(self, user_id: UUID, order_id: UUID) -> Order | None:
        statement = (
            select(Order)
            .where(Order.user_id == user_id, Order.id == order_id)
            .with_for_update()
        )
        return self.db.scalar(statement)

    """def cancel_order(self, order_id: UUID, user_id: UUID, expected: OrderStatus) -> bool:
        statement = (
            update(Order)
            .where(
                Order.user_id == user_id, Order.id == order_id, Order.status == expected
            )
            .values(status=OrderStatus.CANCELLED, cancelled_at=datetime.now(UTC))
        )
        return self.db.execute(statement).rowcount > 0"""

    def cancel_pending(
        self,
        order_id: UUID,
        *,
        user_id: UUID | None = None,
        allow_payment_pending: bool = False,
    ) -> bool:
        payment_states = [OrderPaymentStatus.UNPAID, OrderPaymentStatus.FAILED]

        if allow_payment_pending:
            payment_states.append(OrderPaymentStatus.PENDING)

        criteria = [
            Order.id == order_id,
            Order.status == OrderStatus.PENDING,
            Order.payment_status.in_(payment_states),
        ]

        if user_id is not None:
            criteria.append(Order.user_id == user_id)

        statement = (
            update(Order)
            .where(*criteria)
            .values(status=OrderStatus.CANCELLED, cancelled_at=datetime.now(UTC))
        )

        return cast(CursorResult[Any], self.db.execute(statement)).rowcount > 0

    def create_order(self, order: Order) -> Order:
        self.db.add(order)
        self.db.flush()
        return order

    def get_order(self, order_id: UUID) -> Order | None:
        """Webhook lookup: no user scoping"""
        statement = select(Order).where(Order.id == order_id)
        return self.db.scalar(statement)

    """def mark_paid(self, order_id: UUID) -> bool:
        statement = (
            update(Order)
            .where(
                Order.id == order_id,
                Order.payment_status.in_(
                    [
                        OrderPaymentStatus.UNPAID,
                        OrderPaymentStatus.PENDING,
                        OrderPaymentStatus.FAILED,
                    ]
                ),
            )
            .values(payment_status=OrderPaymentStatus.PAID, paid_at=datetime.now(UTC))
        )
        return self.db.execute(statement).rowcount > 0"""

    def apply_success(self, order_id: UUID) -> bool:
        statement = (
            update(Order)
            .where(
                Order.id == order_id,
                Order.status == OrderStatus.PENDING,
                Order.payment_status.in_(
                    (
                        OrderPaymentStatus.UNPAID,
                        OrderPaymentStatus.PENDING,
                        OrderPaymentStatus.FAILED,
                    )
                ),
            )
            .values(
                status=OrderStatus.CONFIRMED,
                payment_status=OrderPaymentStatus.PAID,
                paid_at=datetime.now(UTC),
            )
        )
        return (
            cast(
                CursorResult[Any],
                self.db.execute(statement.execution_options(synchronize_session=False)),
            ).rowcount
            > 0
        )

    def mark_payment_failed(self, order_id: UUID) -> bool:
        statement = (
            update(Order)
            .where(
                Order.id == order_id,
                Order.status == OrderStatus.PENDING,
                Order.payment_status.in_(
                    (
                        OrderPaymentStatus.UNPAID,
                        OrderPaymentStatus.PENDING,
                        OrderPaymentStatus.FAILED,
                    )
                ),
            )
            .values(payment_status=OrderPaymentStatus.FAILED)
        )
        return cast(CursorResult[Any], self.db.execute(statement)).rowcount > 0

    def commit(self) -> None:
        self.db.commit()

    def rollback(self) -> None:
        self.db.rollback()
