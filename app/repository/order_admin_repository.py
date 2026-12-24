from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from app.models.order_model import Order, OrderPaymentStatus, OrderStatus


class OrderAdminRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_orders(
        self,
        status: OrderStatus | None,
        payment_status: OrderPaymentStatus | None,
        limit: int,
        offset: int,
    ) -> tuple[list[Order], int]:
        criteria = []
        if status is not None:
            criteria.append(Order.status == status)
        if payment_status is not None:
            criteria.append(Order.payment_status == payment_status)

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

    def get_order_by_id(self, order_id: UUID) -> Order | None:
        statement = select(Order).where(Order.id == order_id)
        return self.db.scalar(statement)

    def transition_order(
        self, order_id: UUID, expected: OrderStatus, target: OrderStatus
    ) -> bool:
        values: dict[str, Any] = {"status": target}
        if target == OrderStatus.CANCELLED:
            values["cancelled_at"] = datetime.now(UTC)
        statement = (
            update(Order)
            .where(Order.id == order_id, Order.status == expected)
            .values(**values)
        )
        return cast(CursorResult[Any], self.db.execute(statement)).rowcount > 0

    def commit(self) -> None:
        self.db.commit()

    def rollback(self) -> None:
        self.db.rollback()
