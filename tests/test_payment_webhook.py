"""Payment webhook handling: signature, idempotency, and transitions."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.catalog_model import Catalog, Product, ProductStatus, ProductVariant
from app.models.inventory_model import Inventory
from app.models.order_model import Order, OrderItem, OrderPaymentStatus, OrderStatus
from app.models.payment_model import Payment, PaymentEvent, PaymentStatus
from app.models.user_model import User
from app.payments.dependencies import get_payment_provider
from app.payments.fake import FakePaymentProvider
from app.repository.payment_repository import PaymentRepository

WEBHOOK_URL = "/api/v1/webhooks/payments/{provider}"


def _make_user(db_session: Session, *, email: str) -> User:
    user = User(
        username=email.split("@")[0],
        email=email,
        password_hash="unused",
    )
    db_session.add(user)
    db_session.commit()
    return user


def _make_order(
    db_session: Session,
    user: User,
    *,
    payment_status: OrderPaymentStatus = OrderPaymentStatus.PENDING,
) -> Order:
    order = Order(
        user_id=user.id,
        customer_email=user.email,
        status=OrderStatus.PENDING,
        payment_status=payment_status,
        subtotal=Decimal("10.00"),
        total=Decimal("10.00"),
        currency="USD",
    )
    db_session.add(order)
    db_session.commit()
    return order


def _make_payment(
    db_session: Session,
    order: Order,
    *,
    status: PaymentStatus = PaymentStatus.REQUIRES_PAYMENT,
    provider_session_id: str | None = "cs_test_existing",
) -> Payment:
    payment = Payment(
        order_id=order.id,
        provider="fake",
        provider_session_id=provider_session_id,
        amount=order.total,
        currency=order.currency,
        status=status,
        checkout_url="https://fake.local/checkout/existing",
        expires_at=datetime.now(UTC) + timedelta(minutes=30),
    )
    db_session.add(payment)
    db_session.commit()
    return payment


def _make_tracked_order(
    db_session: Session,
    user: User,
    *,
    on_hand: int = 5,
    quantity: int = 2,
) -> tuple[Order, ProductVariant]:
    """Order with a real variant and inventory, reserved like checkout does."""
    catalog = Catalog(slug=f"store-{uuid4().hex[:8]}", name="Store", currency="USD")
    db_session.add(catalog)
    db_session.flush()

    product = Product(
        catalog_id=catalog.id,
        slug=f"tee-{uuid4().hex[:8]}",
        name="Tee",
        brand="Acme",
        status=ProductStatus.ACTIVE,
    )
    db_session.add(product)
    db_session.flush()

    variant = ProductVariant(
        product_id=product.id,
        sku=f"SKU-{uuid4().hex[:8]}",
        name="Black",
        price=Decimal("5.00"),
    )
    db_session.add(variant)
    db_session.flush()

    db_session.add(Inventory(variant_id=variant.id, on_hand=on_hand, reserved=0))

    order = Order(
        user_id=user.id,
        customer_email=user.email,
        status=OrderStatus.PENDING,
        payment_status=OrderPaymentStatus.PENDING,
        subtotal=Decimal("10.00"),
        total=Decimal("10.00"),
        currency="USD",
    )
    db_session.add(order)
    db_session.flush()
    db_session.add(
        OrderItem(
            order_id=order.id,
            product_id=product.id,
            variant_id=variant.id,
            product_slug=product.slug,
            product_name=product.name,
            variant_sku=variant.sku,
            variant_name=variant.name,
            attributes={},
            unit_price=Decimal("5.00"),
            quantity=quantity,
        )
    )
    db_session.execute(
        update(Inventory)
        .where(Inventory.variant_id == variant.id)
        .values(reserved=quantity)
    )
    db_session.commit()
    return order, variant


def _event(
    event_id: str,
    event_type: str,
    *,
    order_id: UUID | None = None,
    payment_id: UUID | None = None,
    amount: str | None = "10.00",
    currency: str | None = "usd",
    provider_session_id: str | None = None,
    provider_payment_id: str | None = None,
) -> dict:
    data: dict[str, object] = {}
    if order_id is not None:
        data["order_id"] = str(order_id)
    if payment_id is not None:
        data["payment_id"] = str(payment_id)
    if amount is not None:
        data["amount"] = amount
    if currency is not None:
        data["currency"] = currency
    if provider_session_id is not None:
        data["provider_session_id"] = provider_session_id
    if provider_payment_id is not None:
        data["provider_payment_id"] = provider_payment_id
    return {"id": event_id, "type": event_type, "data": data}


def _post(
    client,
    event: dict,
    *,
    provider_name: str = "fake",
    signature: str | None = None,
):
    provider = get_payment_provider()
    assert isinstance(provider, FakePaymentProvider)
    payload, valid_signature = provider.sign_event(event)
    return client.post(
        WEBHOOK_URL.format(provider=provider_name),
        content=payload,
        headers={
            "stripe-signature": (
                signature if signature is not None else valid_signature
            ),
            "content-type": "application/json",
        },
    )


def _event_count(db_session: Session) -> int:
    return db_session.scalar(select(func.count()).select_from(PaymentEvent)) or 0


@pytest.fixture
def customer(db_session: Session) -> User:
    return _make_user(db_session, email="alice@example.com")


# --- transport and security ------------------------------------------------


def test_webhook_requires_a_signature(client, db_session) -> None:
    response = client.post(
        WEBHOOK_URL.format(provider="fake"),
        content=b'{"id": "evt_1", "type": "x", "data": {}}',
    )

    assert response.status_code == 400
    assert _event_count(db_session) == 0


def test_webhook_rejects_a_bad_signature(client, db_session) -> None:
    response = _post(
        client,
        _event("evt_bad_signature", "checkout.session.completed"),
        signature="not-a-signature",
    )

    assert response.status_code == 400
    assert _event_count(db_session) == 0


def test_webhook_rejects_an_unknown_provider(client, db_session) -> None:
    response = _post(
        client,
        _event("evt_unknown_provider", "checkout.session.completed"),
        provider_name="stripe",
    )

    assert response.status_code == 404
    assert _event_count(db_session) == 0


def test_webhook_rejects_malformed_json(client, db_session) -> None:
    provider = get_payment_provider()
    assert isinstance(provider, FakePaymentProvider)
    payload = b"not-json"

    response = client.post(
        WEBHOOK_URL.format(provider="fake"),
        content=payload,
        headers={"stripe-signature": provider.sign(payload)},
    )

    assert response.status_code == 400
    assert _event_count(db_session) == 0


# --- success ---------------------------------------------------------------


def test_success_marks_payment_and_order_paid(client, db_session, customer) -> None:
    order = _make_order(db_session, customer)
    payment = _make_payment(db_session, order)

    response = _post(
        client,
        _event(
            "evt_success",
            "checkout.session.completed",
            order_id=order.id,
            payment_id=payment.id,
            provider_payment_id="pi_test_1",
        ),
    )

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}

    db_session.expire_all()
    payment = db_session.get(Payment, payment.id)
    order = db_session.get(Order, order.id)
    assert payment.status == PaymentStatus.SUCCEEDED
    assert payment.provider_payment_id == "pi_test_1"
    assert order.payment_status == OrderPaymentStatus.PAID
    assert order.paid_at is not None
    assert order.status == OrderStatus.CONFIRMED


def test_duplicate_event_is_idempotent(client, db_session, customer) -> None:
    order = _make_order(db_session, customer)
    payment = _make_payment(db_session, order)
    event = _event(
        "evt_duplicate",
        "checkout.session.completed",
        order_id=order.id,
        payment_id=payment.id,
        provider_payment_id="pi_duplicate",
    )

    first = _post(client, event)
    second = _post(client, event)

    assert first.status_code == 200
    assert second.status_code == 200
    assert _event_count(db_session) == 1

    db_session.expire_all()
    payment = db_session.get(Payment, payment.id)
    order = db_session.get(Order, order.id)
    assert payment.status == PaymentStatus.SUCCEEDED
    assert order.payment_status == OrderPaymentStatus.PAID
    assert order.status == OrderStatus.CONFIRMED


def test_success_resolves_by_provider_session_id(client, db_session, customer) -> None:
    order = _make_order(db_session, customer)
    payment = _make_payment(
        db_session,
        order,
        provider_session_id="cs_test_lookup",
    )

    response = _post(
        client,
        _event(
            "evt_by_session",
            "checkout.session.completed",
            order_id=order.id,
            provider_session_id="cs_test_lookup",
            provider_payment_id="pi_by_session",
        ),
    )

    assert response.status_code == 200
    db_session.expire_all()
    payment = db_session.get(Payment, payment.id)
    assert payment.status == PaymentStatus.SUCCEEDED
    assert payment.provider_payment_id == "pi_by_session"


def test_success_resolves_by_order_open_payment(client, db_session, customer) -> None:
    order = _make_order(db_session, customer)
    payment = _make_payment(db_session, order)

    response = _post(
        client,
        _event(
            "evt_by_order",
            "checkout.session.completed",
            order_id=order.id,
            provider_payment_id="pi_by_order",
        ),
    )

    assert response.status_code == 200
    db_session.expire_all()
    payment = db_session.get(Payment, payment.id)
    assert payment.status == PaymentStatus.SUCCEEDED


def test_success_does_not_resurrect_an_expired_payment(
    client, db_session, customer
) -> None:
    order = _make_order(
        db_session,
        customer,
        payment_status=OrderPaymentStatus.FAILED,
    )
    payment = _make_payment(
        db_session,
        order,
        status=PaymentStatus.EXPIRED,
    )

    response = _post(
        client,
        _event(
            "evt_late_success",
            "checkout.session.completed",
            order_id=order.id,
            payment_id=payment.id,
            provider_payment_id="pi_late",
        ),
    )

    assert response.status_code == 200
    event = db_session.scalar(select(PaymentEvent))
    assert event is not None
    assert "success not applied" in event.processing_error

    db_session.expire_all()
    payment = db_session.get(Payment, payment.id)
    order = db_session.get(Order, order.id)
    assert payment.status == PaymentStatus.EXPIRED
    assert order.payment_status == OrderPaymentStatus.FAILED
    assert order.paid_at is None


# --- failure and expiry ----------------------------------------------------


def test_failure_marks_payment_and_order_failed(client, db_session, customer) -> None:
    order = _make_order(db_session, customer)
    payment = _make_payment(db_session, order)

    response = _post(
        client,
        _event(
            "evt_failure",
            "payment_intent.payment_failed",
            order_id=order.id,
            payment_id=payment.id,
            provider_payment_id="pi_failed",
        ),
    )

    assert response.status_code == 200
    db_session.expire_all()
    payment = db_session.get(Payment, payment.id)
    order = db_session.get(Order, order.id)
    assert payment.status == PaymentStatus.FAILED
    assert payment.provider_payment_id == "pi_failed"
    assert order.payment_status == OrderPaymentStatus.FAILED
    assert order.status == OrderStatus.PENDING


def test_expiry_marks_payment_expired_and_order_cancelled(
    client, db_session, customer
) -> None:
    order = _make_order(db_session, customer)
    payment = _make_payment(db_session, order)

    response = _post(
        client,
        _event(
            "evt_expired",
            "checkout.session.expired",
            order_id=order.id,
            payment_id=payment.id,
            provider_session_id="cs_test_existing",
        ),
    )

    assert response.status_code == 200
    db_session.expire_all()
    payment = db_session.get(Payment, payment.id)
    order = db_session.get(Order, order.id)
    assert payment.status == PaymentStatus.EXPIRED
    assert order.payment_status == OrderPaymentStatus.FAILED
    assert order.status == OrderStatus.CANCELLED
    assert order.cancelled_at is not None


def test_success_keeps_stock_reserved(client, db_session, customer) -> None:
    order, variant = _make_tracked_order(db_session, customer)
    payment = _make_payment(db_session, order)

    response = _post(
        client,
        _event(
            "evt_success_stock",
            "checkout.session.completed",
            order_id=order.id,
            payment_id=payment.id,
            provider_payment_id="pi_success_stock",
        ),
    )

    assert response.status_code == 200
    db_session.expire_all()
    order = db_session.get(Order, order.id)
    inventory = db_session.get(Inventory, variant.id)
    assert order.status == OrderStatus.CONFIRMED
    assert inventory.reserved == 2
    assert inventory.on_hand == 5


def test_expiry_cancels_order_and_releases_stock(client, db_session, customer) -> None:
    order, variant = _make_tracked_order(db_session, customer)
    payment = _make_payment(db_session, order)

    response = _post(
        client,
        _event(
            "evt_expired_stock",
            "checkout.session.expired",
            order_id=order.id,
            payment_id=payment.id,
        ),
    )

    assert response.status_code == 200
    db_session.expire_all()
    order = db_session.get(Order, order.id)
    inventory = db_session.get(Inventory, variant.id)
    assert order.status == OrderStatus.CANCELLED
    assert order.payment_status == OrderPaymentStatus.FAILED
    assert inventory.reserved == 0
    assert inventory.on_hand == 5


def test_failure_keeps_order_pending_and_stock_reserved(
    client, db_session, customer
) -> None:
    order, variant = _make_tracked_order(db_session, customer)
    payment = _make_payment(db_session, order)

    response = _post(
        client,
        _event(
            "evt_failure_stock",
            "payment_intent.payment_failed",
            order_id=order.id,
            payment_id=payment.id,
            provider_payment_id="pi_failure_stock",
        ),
    )

    assert response.status_code == 200
    db_session.expire_all()
    order = db_session.get(Order, order.id)
    inventory = db_session.get(Inventory, variant.id)
    assert order.status == OrderStatus.PENDING
    assert order.payment_status == OrderPaymentStatus.FAILED
    assert inventory.reserved == 2


def test_success_after_cancel_does_not_resurrect_order(
    client, db_session, customer
) -> None:
    order = _make_order(db_session, customer)
    payment = _make_payment(db_session, order)
    order.status = OrderStatus.CANCELLED
    db_session.commit()

    response = _post(
        client,
        _event(
            "evt_success_cancelled",
            "checkout.session.completed",
            order_id=order.id,
            payment_id=payment.id,
            provider_payment_id="pi_race",
        ),
    )

    assert response.status_code == 200
    event = db_session.scalar(select(PaymentEvent))
    assert event is not None
    assert event.processing_error is not None
    assert "success not applied" in event.processing_error

    db_session.expire_all()
    assert db_session.get(Order, order.id).status == OrderStatus.CANCELLED
    assert db_session.get(Payment, payment.id).status == PaymentStatus.SUCCEEDED


def test_success_does_not_override_a_failed_payment(
    client, db_session, customer
) -> None:
    order = _make_order(
        db_session,
        customer,
        payment_status=OrderPaymentStatus.FAILED,
    )
    payment = _make_payment(
        db_session,
        order,
        status=PaymentStatus.FAILED,
    )

    response = _post(
        client,
        _event(
            "evt_late_success_failed_payment",
            "checkout.session.completed",
            order_id=order.id,
            payment_id=payment.id,
            provider_payment_id="pi_late_failed",
        ),
    )

    assert response.status_code == 200
    event = db_session.scalar(select(PaymentEvent))
    assert event is not None
    assert "success not applied" in event.processing_error

    db_session.expire_all()
    payment = db_session.get(Payment, payment.id)
    order = db_session.get(Order, order.id)
    assert payment.status == PaymentStatus.FAILED
    assert order.payment_status == OrderPaymentStatus.FAILED


# --- validation and ignored events ----------------------------------------


def test_unknown_payment_is_stored_and_ignored(client, db_session) -> None:
    response = _post(
        client,
        _event(
            "evt_unknown_payment",
            "checkout.session.completed",
            order_id=uuid4(),
            payment_id=uuid4(),
        ),
    )

    assert response.status_code == 200
    event = db_session.scalar(select(PaymentEvent))
    assert event is not None
    assert event.processed_at is not None
    assert event.processing_error == "Payment not found"
    assert event.payment_id is None
    assert event.order_id is None


def test_amount_mismatch_is_stored_and_ignored(client, db_session, customer) -> None:
    order = _make_order(db_session, customer)
    payment = _make_payment(db_session, order)

    response = _post(
        client,
        _event(
            "evt_amount_mismatch",
            "checkout.session.completed",
            order_id=order.id,
            payment_id=payment.id,
            amount="99.99",
        ),
    )

    assert response.status_code == 200
    event = db_session.scalar(select(PaymentEvent))
    assert event is not None
    assert event.processing_error == "Webhook amount does not match the payment"

    db_session.expire_all()
    payment = db_session.get(Payment, payment.id)
    order = db_session.get(Order, order.id)
    assert payment.status == PaymentStatus.REQUIRES_PAYMENT
    assert order.payment_status == OrderPaymentStatus.PENDING


def test_currency_mismatch_is_stored_and_ignored(client, db_session, customer) -> None:
    order = _make_order(db_session, customer)
    payment = _make_payment(db_session, order)

    response = _post(
        client,
        _event(
            "evt_currency_mismatch",
            "checkout.session.completed",
            order_id=order.id,
            payment_id=payment.id,
            currency="eur",
        ),
    )

    assert response.status_code == 200
    event = db_session.scalar(select(PaymentEvent))
    assert event is not None
    assert event.processing_error == "Webhook currency does not match the payment"

    db_session.expire_all()
    payment = db_session.get(Payment, payment.id)
    assert payment.status == PaymentStatus.REQUIRES_PAYMENT


def test_missing_amount_is_stored_and_ignored(client, db_session, customer) -> None:
    order = _make_order(db_session, customer)
    payment = _make_payment(db_session, order)

    response = _post(
        client,
        _event(
            "evt_missing_amount",
            "checkout.session.completed",
            order_id=order.id,
            payment_id=payment.id,
            amount=None,
        ),
    )

    assert response.status_code == 200
    event = db_session.scalar(select(PaymentEvent))
    assert event is not None
    assert event.processing_error == "Webhook is missing amount or currency"

    db_session.expire_all()
    payment = db_session.get(Payment, payment.id)
    assert payment.status == PaymentStatus.REQUIRES_PAYMENT


def test_unknown_event_type_is_stored_and_ignored(client, db_session, customer) -> None:
    order = _make_order(db_session, customer)
    payment = _make_payment(db_session, order)

    response = _post(
        client,
        _event(
            "evt_unknown_type",
            "customer.created",
            order_id=order.id,
            payment_id=payment.id,
        ),
    )

    assert response.status_code == 200
    event = db_session.scalar(select(PaymentEvent))
    assert event is not None
    assert event.processing_error == "Unsupported event type"

    db_session.expire_all()
    payment = db_session.get(Payment, payment.id)
    assert payment.status == PaymentStatus.REQUIRES_PAYMENT


# --- repository-level idempotency -----------------------------------------


def test_insert_event_is_idempotent(db_session) -> None:
    repository = PaymentRepository(db_session)
    kwargs: dict[str, Any] = {
        "provider": "fake",
        "provider_event_id": "evt_repo",
        "event_type": "checkout.session.completed",
        "payload": {"id": "evt_repo"},
    }

    assert repository.insert_event(**kwargs) is not None
    assert repository.insert_event(**kwargs) is None

    db_session.commit()
    assert _event_count(db_session) == 1
