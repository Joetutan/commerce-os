from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, computed_field

from app.models.order_model import OrderPaymentStatus, OrderStatus


class OrderItemResponse(BaseModel):
    id: UUID
    product_slug: str
    product_name: str
    variant_sku: str
    attributes: dict[str, str]
    unit_price: Decimal
    quantity: int
    model_config = {"from_attributes": True}

    @computed_field
    @property
    def line_total(self) -> Decimal:
        return self.unit_price * self.quantity


class OrderResponse(BaseModel):
    id: UUID
    status: OrderStatus
    currency: str
    subtotal: Decimal
    total: Decimal
    created_at: datetime
    cancelled_at: datetime | None
    items: list[OrderItemResponse]
    payment_status: OrderPaymentStatus
    paid_at: datetime | None
    model_config = {"from_attributes": True}

    @computed_field
    @property
    def total_quantity(self) -> int:
        return sum(item.quantity for item in self.items)


class OrderPageResponse(BaseModel):
    items: list[OrderResponse]
    total: int
    limit: int
    offset: int
