"""Stripe adapter for hosted Checkout and webhook verification."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import stripe

from app.configs.env_settings import Settings
from app.payments.protocol import (
    CheckoutSession,
    InvalidWebhookSignature,
    ProviderEvent,
)
from app.utils.money import to_minor_units


class StripePaymentProvider:
    """Stripe implementation of the `PaymentProvider` protocol."""

    name = "stripe"

    def __init__(self, settings: Settings) -> None:
        """Validate Stripe credentials and configure the SDK."""
        api_key = settings.payment_provider_api_key
        webhook_secret = settings.payment_provider_webhook_secret

        if api_key is None or not api_key.get_secret_value().strip():
            raise RuntimeError(
                "PAYMENT_PROVIDER_API_KEY is required when PAYMENT_PROVIDER=stripe"
            )
        if webhook_secret is None or not webhook_secret.get_secret_value().strip():
            raise RuntimeError(
                "PAYMENT_PROVIDER_WEBHOOK_SECRET is required when "
                "PAYMENT_PROVIDER=stripe"
            )

        self._webhook_secret = webhook_secret.get_secret_value()
        self._tolerance = settings.payment_webhook_tolerance_seconds

        stripe.api_key = api_key.get_secret_value()
        if settings.payment_provider_api_version:
            stripe.api_version = settings.payment_provider_api_version
        stripe.max_network_retries = settings.payment_provider_max_retries
        stripe.default_http_client = stripe.RequestsClient(
            timeout=settings.payment_provider_timeout_seconds
        )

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
        """Create a Stripe Checkout Session in payment mode."""
        if amount <= 0:
            raise ValueError("amount must be positive")

        currency_code = currency.upper()
        metadata = {"order_id": str(order_id), "payment_id": str(payment_id)}
        params: dict[str, Any] = {
            "mode": "payment",
            "client_reference_id": str(order_id),
            "metadata": metadata,
            "payment_intent_data": {"metadata": metadata},
            "line_items": [
                {
                    "quantity": 1,
                    "price_data": {
                        "currency": currency_code.lower(),
                        "unit_amount": to_minor_units(amount, currency_code),
                        "product_data": {"name": f"Order {order_id}"},
                    },
                }
            ],
            "success_url": success_url,
            "cancel_url": cancel_url,
        }
        if expires_at is not None:
            # Stripe requires the expiry to be at least 30 minutes after
            # session creation. The value is computed just before this call,
            # so enforce a small buffer to avoid a boundary rejection.
            minimum = datetime.now(UTC) + timedelta(minutes=31)
            params["expires_at"] = int(max(expires_at, minimum).timestamp())

        session = stripe.checkout.Session.create(
            **params,
            idempotency_key=idempotency_key,
        )

        session_expires_at = getattr(session, "expires_at", None)
        checkout_url = session.url
        if checkout_url is None:
            raise RuntimeError("Stripe Checkout Session did not return a URL")
        return CheckoutSession(
            provider_session_id=session.id,
            checkout_url=checkout_url,
            expires_at=(
                datetime.fromtimestamp(session_expires_at, tz=UTC)
                if session_expires_at
                else None
            ),
        )

    def expire_checkout_session(self, *, provider_session_id: str) -> None:
        """Expire an open Checkout Session."""
        stripe.checkout.Session.expire(provider_session_id)

    def parse_webhook(self, *, payload: bytes, signature: str) -> ProviderEvent:
        """Verify the Stripe signature and normalize the event."""
        try:
            event = stripe.Webhook.construct_event(
                payload=payload,
                sig_header=signature,
                secret=self._webhook_secret,
                tolerance=self._tolerance,
            )
        except (ValueError, stripe.SignatureVerificationError) as exc:
            raise InvalidWebhookSignature("Invalid Stripe webhook signature") from exc

        event_type = event["type"]
        obj = event["data"]["object"]
        metadata = obj.get("metadata") or {}
        order_id = self._uuid_or_none(metadata.get("order_id"))
        payment_id = self._uuid_or_none(metadata.get("payment_id"))
        provider_session_id: str | None = None
        provider_payment_id: str | None = None

        if event_type == "checkout.session.completed":
            order_id = order_id or self._uuid_or_none(obj.get("client_reference_id"))
            provider_session_id = self._str_or_none(obj.get("id"))
            provider_payment_id = self._str_or_none(obj.get("payment_intent"))
            amount = self._minor_to_decimal(obj.get("amount_total"))
            currency = obj.get("currency")
        elif event_type == "payment_intent.payment_failed":
            provider_payment_id = self._str_or_none(obj.get("id"))
            amount = self._minor_to_decimal(obj.get("amount"))
            currency = obj.get("currency")
        elif event_type == "checkout.session.expired":
            provider_session_id = self._str_or_none(obj.get("id"))
            amount = self._minor_to_decimal(obj.get("amount_total"))
            currency = obj.get("currency")
        else:
            amount = None
            currency = None

        return ProviderEvent(
            event_id=event["id"],
            event_type=event_type,
            order_id=order_id,
            payment_id=payment_id,
            amount=amount,
            currency=str(currency).upper() if currency else None,
            raw=dict(event),
            provider_session_id=provider_session_id,
            provider_payment_id=provider_payment_id,
        )

    @staticmethod
    def _minor_to_decimal(value: Any) -> Decimal | None:
        if value is None:
            return None
        return (Decimal(int(value)) / Decimal(100)).quantize(Decimal("0.01"))

    @staticmethod
    def _uuid_or_none(value: object) -> UUID | None:
        if value is None:
            return None
        try:
            return UUID(str(value))
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Invalid UUID: {value!r}") from exc

    @staticmethod
    def _str_or_none(value: Any) -> str | None:
        return str(value) if value is not None else None
