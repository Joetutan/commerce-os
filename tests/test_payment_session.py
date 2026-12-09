"""Payment session creation: Slice 1 creation, Slice 2 reuse, Slice 3 races."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated
from uuid import UUID

import pytest
from fastapi import Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.routes.payment_routes import get_payment_service
from app.configs.auth_security import security
from app.configs.db_connection import get_db
from app.configs.env_settings import Settings, get_settings
from app.main import app
from app.models.order_model import Order, OrderPaymentStatus, OrderStatus
from app.models.payment_model import Payment, PaymentStatus
from app.models.user_model import User
from app.payments.dependencies import get_payment_provider
from app.payments.protocol import PaymentProvider
from app.repository.order_repository import OrderRepository
from app.repository.payment_repository import PaymentRepository
from app.service.payment_service import PaymentService

PAYMENT_SESSION_URL = "/api/v1/orders/{order_id}/payment-session"


def _make_user(db_session: Session, *, email: str) -> User:
    user = User(
        username=email.split("@")[0],
        email=email,
        password_hash="unused",
    )
    db_session.add(user)
    db_session.commit()
    return user


def _headers(user: User) -> dict[str, str]:
    token = security().create_access_token(user.id)
    return {"Authorization": f"Bearer {token}"}


def _make_order(
    db_session: Session,
    user: User,
    *,
    status: OrderStatus = OrderStatus.PENDING,
    payment_status: OrderPaymentStatus = OrderPaymentStatus.UNPAID,
    total: str = "10.00",
    currency: str = "USD",
) -> Order:
    order = Order(
        user_id=user.id,
        customer_email=user.email,
        status=status,
        payment_status=payment_status,
        subtotal=Decimal(total),
        total=Decimal(total),
        currency=currency,
    )
    db_session.add(order)
    db_session.commit()
    return order


def _make_payment(
    db_session: Session,
    order: Order,
    *,
    status: PaymentStatus = PaymentStatus.REQUIRES_PAYMENT,
    checkout_url: str | None = "https://fake.local/checkout/existing",
    expires_at: datetime | None = None,
) -> Payment:
    payment = Payment(
        order_id=order.id,
        provider="fake",
        amount=order.total,
        currency=order.currency,
        status=status,
        checkout_url=checkout_url,
        expires_at=expires_at,
    )
    db_session.add(payment)
    db_session.commit()
    return payment


def _payment_count(db_session: Session) -> int:
    return db_session.scalar(select(func.count()).select_from(Payment)) or 0


def _post(client, order_id: UUID, user: User | None = None):
    headers = _headers(user) if user is not None else None
    return client.post(
        PAYMENT_SESSION_URL.format(order_id=order_id),
        headers=headers,
    )


class FailingProvider:
    """Provider double that fails session creation."""

    name = "fake"

    def create_checkout_session(self, **kwargs: object) -> object:
        raise RuntimeError("provider down")

    def expire_checkout_session(self, *, provider_session_id: str) -> None:
        raise AssertionError("not expected")

    def parse_webhook(self, *, payload: bytes, signature: str) -> object:
        raise AssertionError("not expected")


def _override_payment_service(settings: Settings):
    def override(
        db: Annotated[Session, Depends(get_db)],
        provider: Annotated[PaymentProvider, Depends(get_payment_provider)],
    ) -> PaymentService:
        return PaymentService(
            payment_repository=PaymentRepository(db),
            order_repository=OrderRepository(db),
            provider=provider,
            settings=settings,
        )

    return override


@pytest.fixture
def customer(db_session: Session) -> User:
    return _make_user(db_session, email="alice@example.com")


@pytest.fixture
def other_customer(db_session: Session) -> User:
    return _make_user(db_session, email="bob@example.com")


# --- Slice 1: create a session -------------------------------------------


def test_create_session_success(client, db_session, customer: User) -> None:
    order = _make_order(db_session, customer)

    response = _post(client, order.id, customer)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "requires_payment"
    assert body["checkout_url"].startswith("https://fake.local/checkout/")
    assert body["expires_at"] is not None

    payment = db_session.get(Payment, UUID(body["payment_id"]))
    assert payment is not None
    assert payment.status == PaymentStatus.REQUIRES_PAYMENT
    assert payment.provider == "fake"
    assert payment.amount == Decimal("10.00")
    assert payment.currency == "USD"
    assert payment.checkout_url == body["checkout_url"]
    assert payment.expires_at is not None

    db_session.refresh(order)
    assert order.status == OrderStatus.PENDING
    assert order.payment_status == OrderPaymentStatus.PENDING


def test_create_session_requires_auth(client, db_session, customer: User) -> None:
    order = _make_order(db_session, customer)

    response = _post(client, order.id)

    assert response.status_code == 401
    assert _payment_count(db_session) == 0


def test_create_session_rejects_non_owner(
    client, db_session, customer: User, other_customer: User
) -> None:
    order = _make_order(db_session, customer)

    response = _post(client, order.id, other_customer)

    assert response.status_code == 404
    assert _payment_count(db_session) == 0


@pytest.mark.parametrize(
    "order_status",
    [OrderStatus.CONFIRMED, OrderStatus.FULFILLED, OrderStatus.CANCELLED],
)
def test_create_session_rejects_non_pending_order(
    client, db_session, customer: User, order_status: OrderStatus
) -> None:
    order = _make_order(db_session, customer, status=order_status)

    response = _post(client, order.id, customer)

    assert response.status_code == 409
    assert _payment_count(db_session) == 0


@pytest.mark.parametrize(
    "payment_status",
    [OrderPaymentStatus.PAID, OrderPaymentStatus.REFUNDED],
)
def test_create_session_rejects_paid_or_refunded_order(
    client, db_session, customer: User, payment_status: OrderPaymentStatus
) -> None:
    order = _make_order(db_session, customer, payment_status=payment_status)

    response = _post(client, order.id, customer)

    assert response.status_code == 409
    assert _payment_count(db_session) == 0


def test_create_session_rejects_zero_total(client, db_session, customer: User) -> None:
    order = _make_order(db_session, customer, total="0.00")

    response = _post(client, order.id, customer)

    assert response.status_code == 409
    assert _payment_count(db_session) == 0


def test_create_session_requires_config(client, db_session, customer: User) -> None:
    settings = get_settings().model_copy(
        update={"payment_success_url": None, "payment_cancel_url": None}
    )
    app.dependency_overrides[get_payment_service] = _override_payment_service(settings)
    try:
        order = _make_order(db_session, customer)
        response = _post(client, order.id, customer)
    finally:
        app.dependency_overrides.pop(get_payment_service, None)

    assert response.status_code == 503
    assert _payment_count(db_session) == 0


def test_create_session_provider_failure(client, db_session, customer: User) -> None:
    order = _make_order(db_session, customer)
    app.dependency_overrides[get_payment_provider] = lambda: FailingProvider()
    try:
        response = _post(client, order.id, customer)
    finally:
        app.dependency_overrides.pop(get_payment_provider, None)

    assert response.status_code == 502

    payments = db_session.scalars(select(Payment)).all()
    assert len(payments) == 1
    assert payments[0].status == PaymentStatus.FAILED

    db_session.refresh(order)
    assert order.status == OrderStatus.PENDING
    assert order.payment_status == OrderPaymentStatus.FAILED


def test_create_session_retry_after_failure(client, db_session, customer: User) -> None:
    order = _make_order(db_session, customer)
    app.dependency_overrides[get_payment_provider] = lambda: FailingProvider()
    try:
        first = _post(client, order.id, customer)
    finally:
        app.dependency_overrides.pop(get_payment_provider, None)
    assert first.status_code == 502

    second = _post(client, order.id, customer)

    assert second.status_code == 200
    assert second.json()["status"] == "requires_payment"

    payments = db_session.scalars(select(Payment)).all()
    assert len(payments) == 2
    assert {payment.status for payment in payments} == {
        PaymentStatus.FAILED,
        PaymentStatus.REQUIRES_PAYMENT,
    }


# --- Slice 2: reuse an open session --------------------------------------


def test_create_session_reuses_open_payment(client, db_session, customer: User) -> None:
    order = _make_order(db_session, customer)

    first = _post(client, order.id, customer)
    second = _post(client, order.id, customer)

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["payment_id"] == second.json()["payment_id"]
    assert first.json()["checkout_url"] == second.json()["checkout_url"]
    assert _payment_count(db_session) == 1


def test_create_session_rejects_payment_still_creating(
    client, db_session, customer: User
) -> None:
    order = _make_order(db_session, customer)
    _make_payment(
        db_session,
        order,
        status=PaymentStatus.CREATING,
        checkout_url=None,
    )

    response = _post(client, order.id, customer)

    assert response.status_code == 409
    assert response.json()["detail"] == "Payment session is being created"


def test_create_session_rejects_expired_payment(
    client, db_session, customer: User
) -> None:
    order = _make_order(db_session, customer)
    _make_payment(
        db_session,
        order,
        status=PaymentStatus.REQUIRES_PAYMENT,
        expires_at=datetime.now(UTC) - timedelta(minutes=1),
    )

    response = _post(client, order.id, customer)

    assert response.status_code == 409
    assert response.json()["detail"] == "Payment session expired"


def test_create_session_rejects_incomplete_payment(
    client, db_session, customer: User
) -> None:
    order = _make_order(db_session, customer)
    _make_payment(
        db_session,
        order,
        status=PaymentStatus.REQUIRES_PAYMENT,
        checkout_url=None,
    )

    response = _post(client, order.id, customer)

    assert response.status_code == 409
    assert response.json()["detail"] == "Payment session is incomplete"


def test_create_session_rejects_processing_payment(
    client, db_session, customer: User
) -> None:
    order = _make_order(db_session, customer)
    _make_payment(
        db_session,
        order,
        status=PaymentStatus.PROCESSING,
        checkout_url=None,
    )

    response = _post(client, order.id, customer)

    assert response.status_code == 409
    assert response.json()["detail"] == "Payment is processing"


# --- Slice 3: concurrency -------------------------------------------------


def test_create_session_recovers_when_open_payment_appears_mid_flight(
    client, db_session, customer: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    order = _make_order(db_session, customer)
    existing = _make_payment(
        db_session,
        order,
        status=PaymentStatus.REQUIRES_PAYMENT,
        checkout_url="https://fake.local/checkout/existing",
        expires_at=datetime.now(UTC) + timedelta(minutes=30),
    )

    original = PaymentRepository.get_open_payment
    calls = {"count": 0}

    # First lookup misses (simulating the race), so the service tries to insert.
    # The partial unique index then raises IntegrityError; the second lookup
    # finds the winner and the service reuses it.
    def race(self: PaymentRepository, order_id: UUID) -> Payment | None:
        calls["count"] += 1
        if calls["count"] == 1:
            return None
        return original(self, order_id)

    monkeypatch.setattr(PaymentRepository, "get_open_payment", race)

    response = _post(client, order.id, customer)

    assert response.status_code == 200
    assert response.json()["payment_id"] == str(existing.id)
    assert _payment_count(db_session) == 1


def test_create_session_returns_409_when_session_advanced(
    client, db_session, customer: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    order = _make_order(db_session, customer)
    # Simulate another request advancing the payment between the provider call
    # and the conditional persist.
    monkeypatch.setattr(PaymentRepository, "set_session", lambda *args, **kwargs: False)

    response = _post(client, order.id, customer)

    assert response.status_code == 409
    assert response.json()["detail"] == "Payment session changed while being created"


def test_set_session_is_conditional(db_session, customer: User) -> None:
    order = _make_order(db_session, customer)
    payment = _make_payment(
        db_session,
        order,
        status=PaymentStatus.CREATING,
        checkout_url=None,
    )
    repository = PaymentRepository(db_session)

    assert repository.set_session(
        payment.id,
        provider_session_id="cs_1",
        checkout_url="https://fake.local/checkout/one",
        expires_at=None,
    )
    db_session.commit()

    assert not repository.set_session(
        payment.id,
        provider_session_id="cs_2",
        checkout_url="https://fake.local/checkout/two",
        expires_at=None,
    )
    db_session.commit()

    db_session.refresh(payment)
    assert payment.status == PaymentStatus.REQUIRES_PAYMENT
    assert payment.provider_session_id == "cs_1"
    assert payment.checkout_url == "https://fake.local/checkout/one"


def test_mark_failed_transitions_creating_payment(db_session, customer: User) -> None:
    order = _make_order(db_session, customer)
    payment = _make_payment(
        db_session,
        order,
        status=PaymentStatus.CREATING,
        checkout_url=None,
    )
    repository = PaymentRepository(db_session)

    assert repository.mark_failed(payment.id)
    db_session.commit()

    db_session.refresh(payment)
    assert payment.status == PaymentStatus.FAILED


def test_mark_failed_is_noop_for_closed_payment(db_session, customer: User) -> None:
    order = _make_order(db_session, customer)
    payment = _make_payment(
        db_session,
        order,
        status=PaymentStatus.SUCCEEDED,
        checkout_url=None,
    )
    repository = PaymentRepository(db_session)

    assert not repository.mark_failed(payment.id)
    db_session.commit()

    db_session.refresh(payment)
    assert payment.status == PaymentStatus.SUCCEEDED
