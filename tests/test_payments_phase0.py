"""Phase 0 payment scaffolding: settings, adapters, DI, and money helpers."""

from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest

from app.configs.env_settings import Settings, get_settings
from app.payments.dependencies import get_payment_provider
from app.payments.fake import FakePaymentProvider
from app.payments.protocol import InvalidWebhookSignature
from app.payments.stripe import StripePaymentProvider
from app.utils.money import from_minor_units, to_minor_units


def _settings(**overrides: object) -> Settings:
    """Build settings without reading `.env`, so tests stay hermetic."""
    values: dict[str, Any] = {
        "database_url": "postgresql+psycopg://user:pass@localhost/db",
        "redis_url": "redis://localhost:6379/0",
        "jwt_secret": "test-secret",
        "_env_file": None,
    }
    values.update(overrides)
    return Settings(**values)


def test_payment_settings_are_optional() -> None:
    settings = _settings(
        payment_provider=None,
        payment_provider_api_key=None,
        payment_provider_webhook_secret=None,
    )

    assert settings.payment_provider is None
    assert settings.payment_provider_api_key is None
    assert settings.payment_provider_webhook_secret is None
    assert settings.payment_provider_timeout_seconds == 10.0


def test_payment_settings_tolerate_comment_values() -> None:
    settings = _settings(
        payment_provider="fake",
        payment_provider_api_key="#Stripe secret key",
        payment_provider_timeout_seconds="#Timeout for provider calls",
        payment_session_expires_minutes="#Checkout session lifetime",
    )

    assert settings.payment_provider_api_key is None
    assert settings.payment_provider_timeout_seconds == 10.0
    assert settings.payment_session_expires_minutes == 30


def test_dependency_returns_fake_provider() -> None:
    get_settings.cache_clear()
    try:
        provider = get_payment_provider()
    finally:
        get_settings.cache_clear()

    assert isinstance(provider, FakePaymentProvider)


def test_stripe_provider_requires_an_api_key() -> None:
    settings = _settings(
        payment_provider="stripe",
        payment_provider_api_key=None,
        payment_provider_webhook_secret="whsec_test",
    )

    with pytest.raises(RuntimeError, match="PAYMENT_PROVIDER_API_KEY"):
        StripePaymentProvider(settings)


def test_stripe_provider_requires_a_webhook_secret() -> None:
    settings = _settings(
        payment_provider="stripe",
        payment_provider_api_key="sk_test_123",
        payment_provider_webhook_secret=None,
    )

    with pytest.raises(RuntimeError, match="PAYMENT_PROVIDER_WEBHOOK_SECRET"):
        StripePaymentProvider(settings)


def test_fake_provider_creates_a_session() -> None:
    provider = FakePaymentProvider("test-secret")

    session = provider.create_checkout_session(
        order_id=uuid4(),
        payment_id=uuid4(),
        amount=Decimal("25.00"),
        currency="USD",
        success_url="http://localhost/success",
        cancel_url="http://localhost/cancel",
        idempotency_key="order-1",
    )

    assert session.provider_session_id.startswith("cs_test_")
    assert session.checkout_url.endswith(session.provider_session_id)
    assert session.expires_at is not None


def test_fake_provider_rejects_a_non_positive_amount() -> None:
    provider = FakePaymentProvider("test-secret")

    with pytest.raises(ValueError, match="positive"):
        provider.create_checkout_session(
            order_id=uuid4(),
            payment_id=uuid4(),
            amount=Decimal(0),
            currency="USD",
            success_url="http://localhost/success",
            cancel_url="http://localhost/cancel",
            idempotency_key="order-1",
        )


def test_fake_provider_parses_a_signed_event() -> None:
    provider = FakePaymentProvider("test-secret")
    order_id = uuid4()
    payment_id = uuid4()

    payload, signature = provider.sign_event(
        {
            "id": "evt_1",
            "type": "checkout.session.completed",
            "data": {
                "order_id": str(order_id),
                "payment_id": str(payment_id),
                "amount": "25.00",
                "currency": "usd",
            },
        }
    )

    event = provider.parse_webhook(payload=payload, signature=signature)

    assert event.event_id == "evt_1"
    assert event.event_type == "checkout.session.completed"
    assert event.order_id == order_id
    assert event.payment_id == payment_id
    assert event.amount == Decimal("25.00")
    assert event.currency == "USD"


def test_fake_provider_rejects_an_invalid_signature() -> None:
    provider = FakePaymentProvider("test-secret")
    payload, _ = provider.sign_event(
        {"id": "evt_1", "type": "checkout.session.completed", "data": {}}
    )

    with pytest.raises(InvalidWebhookSignature):
        provider.parse_webhook(payload=payload, signature="not-a-signature")


@pytest.mark.parametrize(
    ("amount", "currency", "minor"),
    [
        (Decimal("25.00"), "USD", 2500),
        (Decimal(1000), "JPY", 1000),
        (Decimal("1.234"), "KWD", 1234),
    ],
)
def test_to_minor_units(amount: Decimal, currency: str, minor: int) -> None:
    assert to_minor_units(amount, currency) == minor
    assert from_minor_units(minor, currency) == amount


def test_to_minor_units_rounds_half_up() -> None:
    assert to_minor_units(Decimal("25.005"), "USD") == 2501


def test_to_minor_units_rejects_a_negative_amount() -> None:
    with pytest.raises(ValueError, match="negative"):
        to_minor_units(Decimal("-1.00"), "USD")
