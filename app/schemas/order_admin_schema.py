from pydantic import BaseModel

from app.models.order_model import OrderStatus


class OrderTransition(BaseModel):
    status: OrderStatus
    model_config = {"from_attributes": True}
