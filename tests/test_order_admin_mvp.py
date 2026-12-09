"""Admin order tests covering list, detail, and lifecycle transitions."""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.configs.auth_security import security
from app.models.order_model import (
    Order,
    OrderItem,
    OrderPaymentStatus,
    OrderStatus,
)
from app.models.user_model import User, UserRole

ADMIN_ORDERS_URL = "/api/v1/admin/orders"


def _make_user(
    db_session: Session, *, email: str, role: UserRole = UserRole.CUSTOMER
) -> User:
    """Create an account and return it."""
    user = User(
        username=email.split("@")[0],
        email=email,
        password_hash="unused",
        role=role,
    )
    db_session.add(user)
    db_session.commit()
    return user


def _headers(user: User) -> dict[str, str]:
    """Return a bearer header for `user`."""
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
    created_at: datetime | None = None,
) -> Order:
    """Create an order with one snapshotted line and return it."""
    order = Order(
        user_id=user.id,
        customer_email=user.email,
        status=status,
        payment_status=payment_status,
        subtotal=Decimal(total),
        total=Decimal(total),
        currency=currency,
        created_at=created_at,
    )
    db_session.add(order)
    db_session.flush()
    db_session.add(
        OrderItem(
            order_id=order.id,
            product_slug="classic-tee",
            product_name="Classic Tee",
            variant_sku="TEE-BLK-S",
            variant_name="Black / Small",
            attributes={"color": "black"},
            unit_price=Decimal(total),
            quantity=1,
        )
    )
    db_session.commit()
    return order


def _transition(client, headers, order_id, status: str):
    """POST a transition request."""
    return client.post(
        f"{ADMIN_ORDERS_URL}/{order_id}/transition",
        json={"status": status},
        headers=headers,
    )


@pytest.fixture
def admin(db_session: Session) -> User:
    return _make_user(db_session, email="admin@example.com", role=UserRole.ADMIN)


@pytest.fixture
def admin_headers(admin: User) -> dict[str, str]:
    return _headers(admin)


@pytest.fixture
def customer(db_session: Session) -> User:
    return _make_user(db_session, email="alice@example.com")


@pytest.fixture
def other_customer(db_session: Session) -> User:
    return _make_user(db_session, email="bob@example.com")


def test_admin_order_routes_require_admin(client, customer: User) -> None:
    order_id = uuid4()

    assert client.get(ADMIN_ORDERS_URL).status_code == 401
    assert client.get(f"{ADMIN_ORDERS_URL}/{order_id}").status_code == 401
    assert (
        client.post(
            f"{ADMIN_ORDERS_URL}/{order_id}/transition",
            json={"status": "confirmed"},
        ).status_code
        == 401
    )

    headers = _headers(customer)
    assert client.get(ADMIN_ORDERS_URL, headers=headers).status_code == 403
    assert (
        client.get(f"{ADMIN_ORDERS_URL}/{order_id}", headers=headers).status_code == 403
    )
    assert _transition(client, headers, order_id, "confirmed").status_code == 403


def test_list_orders_returns_every_users_orders_newest_first(
    client, admin_headers, customer, other_customer, db_session
) -> None:
    first = _make_order(
        db_session, customer, created_at=datetime(2026, 1, 1, tzinfo=UTC)
    )
    second = _make_order(
        db_session, other_customer, created_at=datetime(2026, 1, 2, tzinfo=UTC)
    )

    response = client.get(ADMIN_ORDERS_URL, headers=admin_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert [order["id"] for order in body["items"]] == [
        str(second.id),
        str(first.id),
    ]


def test_list_orders_returns_an_empty_page(client, admin_headers) -> None:
    body = client.get(ADMIN_ORDERS_URL, headers=admin_headers).json()

    assert body == {"items": [], "total": 0, "limit": 20, "offset": 0}


def test_list_orders_filters_by_status(
    client, admin_headers, customer, db_session
) -> None:
    _make_order(db_session, customer, status=OrderStatus.PENDING)
    confirmed = _make_order(db_session, customer, status=OrderStatus.CONFIRMED)

    body = client.get(
        f"{ADMIN_ORDERS_URL}?status=confirmed", headers=admin_headers
    ).json()

    assert body["total"] == 1
    assert [order["id"] for order in body["items"]] == [str(confirmed.id)]

    assert (
        client.get(
            f"{ADMIN_ORDERS_URL}?status=shipped", headers=admin_headers
        ).status_code
        == 422
    )


def test_list_orders_filters_by_payment_status(
    client, admin_headers, customer, db_session
) -> None:
    _make_order(db_session, customer, payment_status=OrderPaymentStatus.UNPAID)
    paid = _make_order(db_session, customer, payment_status=OrderPaymentStatus.PAID)

    body = client.get(
        f"{ADMIN_ORDERS_URL}?payment_status=paid", headers=admin_headers
    ).json()

    assert body["total"] == 1
    assert [order["id"] for order in body["items"]] == [str(paid.id)]

    assert (
        client.get(
            f"{ADMIN_ORDERS_URL}?payment_status=unknown",
            headers=admin_headers,
        ).status_code
        == 422
    )


def test_list_orders_combines_status_and_payment_status(
    client, admin_headers, customer, db_session
) -> None:
    _make_order(
        db_session,
        customer,
        status=OrderStatus.CONFIRMED,
        payment_status=OrderPaymentStatus.UNPAID,
    )
    matching = _make_order(
        db_session,
        customer,
        status=OrderStatus.CONFIRMED,
        payment_status=OrderPaymentStatus.PAID,
    )

    body = client.get(
        f"{ADMIN_ORDERS_URL}?status=confirmed&payment_status=paid",
        headers=admin_headers,
    ).json()

    assert body["total"] == 1
    assert [order["id"] for order in body["items"]] == [str(matching.id)]


def test_list_orders_paginates(client, admin_headers, customer, db_session) -> None:
    oldest = _make_order(
        db_session, customer, created_at=datetime(2026, 1, 1, tzinfo=UTC)
    )
    _make_order(db_session, customer, created_at=datetime(2026, 1, 2, tzinfo=UTC))

    body = client.get(
        f"{ADMIN_ORDERS_URL}?limit=1&offset=1", headers=admin_headers
    ).json()

    assert body["total"] == 2
    assert body["limit"] == 1
    assert body["offset"] == 1
    assert [order["id"] for order in body["items"]] == [str(oldest.id)]


def test_get_order_returns_any_users_order(
    client, admin_headers, customer, db_session
) -> None:
    order = _make_order(db_session, customer)

    response = client.get(f"{ADMIN_ORDERS_URL}/{order.id}", headers=admin_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(order.id)
    assert body["status"] == "pending"
    assert body["total_quantity"] == 1
    assert body["items"][0]["variant_sku"] == "TEE-BLK-S"


def test_get_unknown_order_returns_404(client, admin_headers) -> None:
    response = client.get(f"{ADMIN_ORDERS_URL}/{uuid4()}", headers=admin_headers)

    assert response.status_code == 404
    assert response.json()["detail"] == "Order not found"


def test_transition_pending_to_confirmed(
    client, admin_headers, customer, db_session
) -> None:
    order = _make_order(db_session, customer)

    response = _transition(client, admin_headers, order.id, "confirmed")

    assert response.status_code == 200
    assert response.json()["status"] == "confirmed"

    db_session.expire_all()
    assert db_session.get(Order, order.id).status == OrderStatus.CONFIRMED


def test_transition_confirmed_to_fulfilled(
    client, admin_headers, customer, db_session
) -> None:
    order = _make_order(
        db_session,
        customer,
        status=OrderStatus.CONFIRMED,
        payment_status=OrderPaymentStatus.PAID,
    )

    response = _transition(client, admin_headers, order.id, "fulfilled")

    assert response.status_code == 200
    assert response.json()["status"] == "fulfilled"

    db_session.expire_all()
    assert db_session.get(Order, order.id).status == OrderStatus.FULFILLED


def test_transition_to_fulfilled_requires_paid(
    client, admin_headers, customer, db_session
) -> None:
    order = _make_order(db_session, customer, status=OrderStatus.CONFIRMED)

    response = _transition(client, admin_headers, order.id, "fulfilled")

    assert response.status_code == 409
    assert response.json()["detail"] == "Payment required"

    db_session.expire_all()
    assert db_session.get(Order, order.id).status == OrderStatus.CONFIRMED


def test_transition_cancel_paid_order_returns_409(
    client, admin_headers, customer, db_session
) -> None:
    order = _make_order(
        db_session,
        customer,
        status=OrderStatus.CONFIRMED,
        payment_status=OrderPaymentStatus.PAID,
    )

    response = _transition(client, admin_headers, order.id, "cancelled")

    assert response.status_code == 409
    assert response.json()["detail"] == "Refund required"

    db_session.expire_all()
    assert db_session.get(Order, order.id).status == OrderStatus.CONFIRMED


def test_transition_cancel_while_payment_pending_returns_409(
    client, admin_headers, customer, db_session
) -> None:
    order = _make_order(
        db_session,
        customer,
        payment_status=OrderPaymentStatus.PENDING,
    )

    response = _transition(client, admin_headers, order.id, "cancelled")

    assert response.status_code == 409
    assert response.json()["detail"] == "Payment in progress"

    db_session.expire_all()
    assert db_session.get(Order, order.id).status == OrderStatus.PENDING


def test_transition_pending_to_cancelled_sets_timestamp(
    client, admin_headers, customer, db_session
) -> None:
    order = _make_order(db_session, customer)

    response = _transition(client, admin_headers, order.id, "cancelled")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "cancelled"
    assert body["cancelled_at"] is not None

    db_session.expire_all()
    stored = db_session.get(Order, order.id)
    assert stored.status == OrderStatus.CANCELLED
    assert stored.cancelled_at is not None


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (OrderStatus.FULFILLED, "pending"),
        (OrderStatus.CANCELLED, "confirmed"),
        (OrderStatus.PENDING, "fulfilled"),
        (OrderStatus.PENDING, "pending"),
    ],
)
def test_transition_rejects_invalid_moves(
    client, admin_headers, customer, db_session, current, target
) -> None:
    order = _make_order(db_session, customer, status=current)

    response = _transition(client, admin_headers, order.id, target)

    assert response.status_code == 409
    assert response.json()["detail"] == f"Cannot move {current} to {target}"

    db_session.expire_all()
    assert db_session.get(Order, order.id).status == current


def test_transition_unknown_order_returns_404(client, admin_headers) -> None:
    response = _transition(client, admin_headers, uuid4(), "confirmed")

    assert response.status_code == 404
    assert response.json()["detail"] == "Order not found"


def test_transition_rejects_unknown_status(
    client, admin_headers, customer, db_session
) -> None:
    order = _make_order(db_session, customer)

    response = _transition(client, admin_headers, order.id, "shipped")

    assert response.status_code == 422
