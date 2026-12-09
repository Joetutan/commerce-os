from datetime import datetime
from uuid import UUID

from pydantic import BaseModel

from app.models.payment_model import PaymentStatus


class PaymentSessionResponse(BaseModel):
    """What the client needs to redirect to the provider's hosted page."""

    payment_id: UUID
    status: PaymentStatus
    checkout_url: str
    expires_at: datetime | None
