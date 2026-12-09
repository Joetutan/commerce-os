"""In-memory payment provider used by tests.

The fake implements the same protocol as the Stripe adapter but never
performs network I/O. Webhook signatures are a plain HMAC-SHA256 digest;
this is deliberately simpler than Stripe's `t=...,v1=...` scheme and is
only a test double, not a production security implementation.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from app.payments.protocol import (
    CheckoutSession,
    InvalidWebhookSignature,
    ProviderEvent,
)


class FakePaymentProvider:
    """Deterministic provider double with HMAC-signed webhooks."""

    name = "fake"

    def __init__(self, webhook_secret: str) -> None:
        """Store the secret used to sign and verify test webhooks."""
        if not webhook_secret:
            raise ValueError("webhook_secret must not be empty")
        self._webhook_secret = webhook_secret.encode()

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
        """Return a fake session URL without contacting a provider."""
        if amount <= 0:
            raise ValueError("amount must be positive")

        session_id = f"cs_test_{uuid4().hex}"
        return CheckoutSession(
            provider_session_id=session_id,
            checkout_url=f"https://fake.local/checkout/{session_id}",
            expires_at=expires_at or datetime.now(UTC) + timedelta(minutes=30),
        )

    def expire_checkout_session(self, *, provider_session_id: str) -> None:
        """No-op: the fake has no provider-side session state."""

    def parse_webhook(self, *, payload: bytes, signature: str) -> ProviderEvent:
        """Verify the HMAC signature and normalize the JSON payload."""
        expected = self.sign(payload)
        if not hmac.compare_digest(expected, signature):
            raise InvalidWebhookSignature("Invalid fake webhook signature")

        try:
            body = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise ValueError("Webhook payload is not valid JSON") from exc

        if not isinstance(body, dict):
            raise TypeError("Webhook payload must be a JSON object")

        try:
            event_id = str(body["id"])
            event_type = str(body["type"])
        except (KeyError, TypeError) as exc:
            missing = exc.args[0] if exc.args else "id/type"
            raise ValueError(f"Webhook payload is missing {missing}") from exc

        data = body.get("data") or {}
        if not isinstance(data, dict):
            raise TypeError("Webhook data must be a JSON object")

        raw_amount = data.get("amount")
        raw_currency = data.get("currency")
        provider_session_id = data.get("provider_session_id") or data.get("session_id")
        provider_payment_id = data.get("provider_payment_id") or data.get(
            "payment_intent"
        )

        try:
            amount = Decimal(str(raw_amount)) if raw_amount is not None else None
        except Exception as exc:
            raise ValueError(f"Invalid amount: {raw_amount!r}") from exc

        return ProviderEvent(
            event_id=event_id,
            event_type=event_type,
            order_id=self._uuid_or_none(data.get("order_id")),
            payment_id=self._uuid_or_none(data.get("payment_id")),
            amount=amount,
            currency=str(raw_currency).upper() if raw_currency is not None else None,
            raw=body,
            provider_session_id=(
                str(provider_session_id) if provider_session_id is not None else None
            ),
            provider_payment_id=(
                str(provider_payment_id) if provider_payment_id is not None else None
            ),
        )

    def sign(self, payload: bytes) -> str:
        """Return the HMAC-SHA256 hex digest used by the fake provider."""
        return hmac.new(
            self._webhook_secret,
            payload,
            hashlib.sha256,
        ).hexdigest()

    def sign_event(self, event: dict) -> tuple[bytes, str]:
        """Serialize and sign an event payload for tests."""
        payload = json.dumps(event, separators=(",", ":")).encode()
        return payload, self.sign(payload)

    @staticmethod
    def _uuid_or_none(value: object) -> UUID | None:
        if value is None:
            return None
        try:
            return UUID(str(value))
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Invalid UUID: {value!r}") from exc
