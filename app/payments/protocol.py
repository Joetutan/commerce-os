"""Provider-neutral types for hosted checkout and webhook events."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID


@dataclass(frozen=True)
class CheckoutSession:
    """A hosted checkout session returned by a provider."""

    provider_session_id: str
    checkout_url: str
    expires_at: datetime | None = None


@dataclass(frozen=True)
class ProviderEvent:
    """
    A normalized webhook event.
    Only the fields the payment service needs are promoted; `raw` keeps the
    provider payload for diagnostics.
    """

    event_id: str
    event_type: str
    order_id: UUID | None
    payment_id: UUID | None
    amount: Decimal | None
    currency: str | None
    raw: dict[str, Any]
    provider_session_id: str | None = None
    provider_payment_id: str | None = None


class InvalidWebhookSignature(Exception):
    """Raised when a webhook signature does not verify."""


class PaymentProvider(Protocol):
    """The adapter boundary between the app and a payment provider."""

    name: str

    def create_checkout_session(
        self,
        *,
        order_id: UUID,
        payment_id: UUID,
        amount: Decimal,
        currency: str,
        success_url: str,
        cancel_url: str,
        idempotency_key: str,
        expires_at: datetime | None = None,
    ) -> CheckoutSession:
        """Create a hosted checkout session for an order."""
        ...

    def expire_checkout_session(self, *, provider_session_id: str) -> None:
        """Expire an open session, if the provider supports it."""
        ...

    def parse_webhook(self, *, payload: bytes, signature: str) -> ProviderEvent:
        """Verify and normalize a provider webhook."""
        ...
