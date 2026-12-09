"""FastAPI dependency that selects the configured payment provider."""

from app.configs.env_settings import get_settings
from app.payments.fake import FakePaymentProvider
from app.payments.protocol import PaymentProvider
from app.payments.stripe import StripePaymentProvider


def get_payment_provider() -> PaymentProvider:
    """Return the adapter selected by `PAYMENT_PROVIDER`."""
    settings = get_settings()

    if settings.payment_provider == "fake":
        secret = settings.payment_provider_webhook_secret
        return FakePaymentProvider(
            secret.get_secret_value() if secret is not None else "test-webhook-secret"
        )

    if settings.payment_provider == "stripe":
        return StripePaymentProvider(settings)

    raise RuntimeError("PAYMENT_PROVIDER must be 'stripe' or 'fake'")


def get_optional_payment_provider() -> PaymentProvider | None:
    """Return the configured provider, or None when payments are disabled."""
    settings = get_settings()
    if settings.payment_provider is None:
        return None
    return get_payment_provider()
