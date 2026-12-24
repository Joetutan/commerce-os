"""Inventory integration tests for cart, checkout, cancel, and fulfillment."""

from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from app.configs.auth_security import security
from app.models.catalog_model import Catalog, Product, ProductStatus, ProductVariant
from app.models.inventory_model import Inventory
from app.models.order_model import Order, OrderPaymentStatus
from app.models.user_model import User, UserRole

ORDERS_URL = "/api/v1/orders"
CHECKOUT_URL = f"{ORDERS_URL}/checkout"
CART_URL = "/api/v1/cart"
CART_ITEMS_URL = f"{CART_URL}/items"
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


def _variant(sku: str, name: str, price: str, **attributes: str) -> ProductVariant:
    """Build a product variant; currency comes from its catalog."""
    return ProductVariant(
        sku=sku,
        name=name,
        price=Decimal(price),
        attributes=attributes,
    )


def _make_catalog(db_session: Session) -> dict:
    """Create a USD catalog with an active product and two variants."""
    catalog = Catalog(slug="us-store", name="US Store", currency="USD")
    db_session.add(catalog)
    db_session.commit()

    product = Product(
        catalog_id=catalog.id,
        slug="classic-tee",
        name="Classic Tee",
        brand="Acme",
        status=ProductStatus.ACTIVE,
    )
    product.variants.extend(
        [
            _variant("TEE-BLK-S", "Black / Small", "19.99", color="black", size="S"),
            _variant("CAP-NVY-OS", "Navy / One Size", "15.75", color="navy", size="OS"),
        ]
    )
    db_session.add(product)
    db_session.commit()
    tee, cap = product.variants
    return {"catalog": catalog, "product": product, "tee": tee, "cap": cap}


def _track(
    db_session: Session,
    variant: ProductVariant,
    *,
    on_hand: int,
    reserved: int = 0,
) -> None:
    """Create the inventory row for `variant`."""
    db_session.add(Inventory(variant_id=variant.id, on_hand=on_hand, reserved=reserved))
    db_session.commit()


def _stock(db_session: Session, variant_id: UUID) -> tuple[int, int] | None:
    """Return `(on_hand, reserved)`, or `None` when the variant is untracked."""
    db_session.expire_all()
    inventory = db_session.get(Inventory, variant_id)
    if inventory is None:
        return None
    return inventory.on_hand, inventory.reserved


def _add(client, headers, variant_id, quantity: int = 1):
    """POST an add-item request."""
    return client.post(
        CART_ITEMS_URL,
        json={"variant_id": str(variant_id), "quantity": quantity},
        headers=headers,
    )


def _update(client, headers, item_id, quantity: int):
    """PATCH a cart item to an absolute quantity."""
    return client.patch(
        f"{CART_ITEMS_URL}/{item_id}",
        json={"quantity": quantity},
        headers=headers,
    )


def _checkout(client, headers):
    """POST a checkout request."""
    return client.post(CHECKOUT_URL, headers=headers)


def _cancel(client, headers, order_id):
    """POST a customer cancel request."""
    return client.post(f"{ORDERS_URL}/{order_id}/cancel", headers=headers)


def _transition(client, headers, order_id, target: str):
    """POST an admin transition request."""
    return client.post(
        f"{ADMIN_ORDERS_URL}/{order_id}/transition",
        json={"status": target},
        headers=headers,
    )


def _checkout_ok(client, headers, variant_id, quantity: int = 1) -> dict:
    """Add a line, check out, and return the order body."""
    assert _add(client, headers, variant_id, quantity).status_code == 200
    response = _checkout(client, headers)
    assert response.status_code == 201
    return response.json()


def _mark_paid(db_session: Session, order_id: str) -> None:
    """Mark an order paid so the fulfillment gate passes."""
    order = db_session.get(Order, UUID(order_id))
    assert order is not None
    order.payment_status = OrderPaymentStatus.PAID
    db_session.commit()


@pytest.fixture
def customer(db_session: Session) -> User:
    return _make_user(db_session, email="alice@example.com")


@pytest.fixture
def headers(customer: User) -> dict[str, str]:
    return _headers(customer)


@pytest.fixture
def other_headers(db_session: Session) -> dict[str, str]:
    return _headers(_make_user(db_session, email="bob@example.com"))


@pytest.fixture
def admin_headers(db_session: Session) -> dict[str, str]:
    admin = _make_user(db_session, email="admin@example.com", role=UserRole.ADMIN)
    return _headers(admin)


@pytest.fixture
def catalog(db_session: Session) -> dict:
    return _make_catalog(db_session)


# Cart availability (advisory).


def test_cart_add_untracked_variant_is_allowed(
    client, headers, catalog, db_session
) -> None:
    response = _add(client, headers, catalog["tee"].id, quantity=5)

    assert response.status_code == 200
    assert response.json()["items"][0]["quantity"] == 5
    assert _stock(db_session, catalog["tee"].id) is None


def test_cart_add_over_stock_returns_409(client, headers, catalog, db_session) -> None:
    _track(db_session, catalog["tee"], on_hand=2)

    response = _add(client, headers, catalog["tee"].id, quantity=3)

    assert response.status_code == 409
    assert response.json()["detail"] == "Insufficient stock for TEE-BLK-S"
    assert client.get(CART_URL, headers=headers).json()["items"] == []


def test_cart_add_counts_existing_line_quantity(
    client, headers, catalog, db_session
) -> None:
    _track(db_session, catalog["tee"], on_hand=3)
    assert _add(client, headers, catalog["tee"].id, quantity=2).status_code == 200

    response = _add(client, headers, catalog["tee"].id, quantity=2)

    assert response.status_code == 409
    assert response.json()["detail"] == "Insufficient stock for TEE-BLK-S"
    assert client.get(CART_URL, headers=headers).json()["items"][0]["quantity"] == 2


def test_cart_update_over_stock_returns_409(
    client, headers, catalog, db_session
) -> None:
    _track(db_session, catalog["tee"], on_hand=3)
    item_id = _add(client, headers, catalog["tee"].id, quantity=1).json()["items"][0][
        "id"
    ]

    response = _update(client, headers, item_id, quantity=4)

    assert response.status_code == 409
    assert response.json()["detail"] == "Insufficient stock for TEE-BLK-S"
    assert client.get(CART_URL, headers=headers).json()["items"][0]["quantity"] == 1


def test_cart_update_untracked_variant_is_allowed(client, headers, catalog) -> None:
    item_id = _add(client, headers, catalog["tee"].id, quantity=1).json()["items"][0][
        "id"
    ]

    response = _update(client, headers, item_id, quantity=5)

    assert response.status_code == 200
    assert response.json()["items"][0]["quantity"] == 5


# Checkout reservation.


def test_checkout_reserves_stock(client, headers, catalog, db_session) -> None:
    _track(db_session, catalog["tee"], on_hand=5)

    _checkout_ok(client, headers, catalog["tee"].id, quantity=2)

    assert _stock(db_session, catalog["tee"].id) == (5, 2)


def test_checkout_insufficient_stock_rolls_back_and_keeps_cart(
    client, headers, catalog, db_session
) -> None:
    # Add while untracked, then track with too little stock.
    assert _add(client, headers, catalog["tee"].id, quantity=2).status_code == 200
    _track(db_session, catalog["tee"], on_hand=1)

    response = _checkout(client, headers)

    assert response.status_code == 409
    assert response.json()["detail"] == "Insufficient stock for TEE-BLK-S"
    assert client.get(ORDERS_URL, headers=headers).json()["total"] == 0
    assert client.get(CART_URL, headers=headers).json()["items"][0]["quantity"] == 2
    assert _stock(db_session, catalog["tee"].id) == (1, 0)


def test_checkout_failure_rolls_back_earlier_reservations(
    client, headers, catalog, db_session
) -> None:
    # Both lines are added while untracked, then one is short on stock.
    assert _add(client, headers, catalog["tee"].id, quantity=2).status_code == 200
    assert _add(client, headers, catalog["cap"].id, quantity=2).status_code == 200
    _track(db_session, catalog["tee"], on_hand=5)
    _track(db_session, catalog["cap"], on_hand=1)

    response = _checkout(client, headers)

    assert response.status_code == 409
    assert client.get(ORDERS_URL, headers=headers).json()["total"] == 0
    assert len(client.get(CART_URL, headers=headers).json()["items"]) == 2
    # Whichever line reserved first was undone.
    assert _stock(db_session, catalog["tee"].id) == (5, 0)
    assert _stock(db_session, catalog["cap"].id) == (1, 0)


def test_checkout_untracked_variant_does_not_create_inventory_row(
    client, headers, catalog, db_session
) -> None:
    _checkout_ok(client, headers, catalog["tee"].id, quantity=2)

    assert _stock(db_session, catalog["tee"].id) is None


# Customer cancel.


def test_customer_cancel_releases_reservation(
    client, headers, catalog, db_session
) -> None:
    _track(db_session, catalog["tee"], on_hand=5)
    order = _checkout_ok(client, headers, catalog["tee"].id, quantity=2)

    response = _cancel(client, headers, order["id"])

    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    assert _stock(db_session, catalog["tee"].id) == (5, 0)


def test_customer_cancel_untracked_order_is_noop(
    client, headers, catalog, db_session
) -> None:
    order = _checkout_ok(client, headers, catalog["tee"].id, quantity=2)

    response = _cancel(client, headers, order["id"])

    assert response.status_code == 200
    assert _stock(db_session, catalog["tee"].id) is None


# Admin lifecycle.


def test_admin_confirm_does_not_change_stock(
    client, headers, admin_headers, catalog, db_session
) -> None:
    _track(db_session, catalog["tee"], on_hand=5)
    order = _checkout_ok(client, headers, catalog["tee"].id, quantity=2)

    response = _transition(client, admin_headers, order["id"], "confirmed")

    assert response.status_code == 200
    assert response.json()["status"] == "confirmed"
    assert _stock(db_session, catalog["tee"].id) == (5, 2)


def test_admin_fulfill_consumes_stock(
    client, headers, admin_headers, catalog, db_session
) -> None:
    _track(db_session, catalog["tee"], on_hand=5)
    order = _checkout_ok(client, headers, catalog["tee"].id, quantity=2)
    _mark_paid(db_session, order["id"])
    assert (
        _transition(client, admin_headers, order["id"], "confirmed").status_code == 200
    )

    response = _transition(client, admin_headers, order["id"], "fulfilled")

    assert response.status_code == 200
    assert response.json()["status"] == "fulfilled"
    assert _stock(db_session, catalog["tee"].id) == (3, 0)


def test_admin_cancel_releases_stock(
    client, headers, admin_headers, catalog, db_session
) -> None:
    _track(db_session, catalog["tee"], on_hand=5)
    order = _checkout_ok(client, headers, catalog["tee"].id, quantity=2)

    response = _transition(client, admin_headers, order["id"], "cancelled")

    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    assert _stock(db_session, catalog["tee"].id) == (5, 0)


def test_admin_double_fulfill_does_not_double_consume(
    client, headers, admin_headers, catalog, db_session
) -> None:
    _track(db_session, catalog["tee"], on_hand=5)
    order = _checkout_ok(client, headers, catalog["tee"].id, quantity=2)
    _mark_paid(db_session, order["id"])
    assert (
        _transition(client, admin_headers, order["id"], "confirmed").status_code == 200
    )
    assert (
        _transition(client, admin_headers, order["id"], "fulfilled").status_code == 200
    )

    response = _transition(client, admin_headers, order["id"], "fulfilled")

    assert response.status_code == 409
    assert _stock(db_session, catalog["tee"].id) == (3, 0)


# Cross-user contention.


def test_second_checkout_for_last_unit_returns_409(
    client, headers, other_headers, catalog, db_session
) -> None:
    _track(db_session, catalog["tee"], on_hand=1)
    assert _add(client, headers, catalog["tee"].id, quantity=1).status_code == 200
    assert _add(client, other_headers, catalog["tee"].id, quantity=1).status_code == 200

    first = _checkout(client, headers)
    second = _checkout(client, other_headers)

    assert first.status_code == 201
    assert second.status_code == 409
    assert second.json()["detail"] == "Insufficient stock for TEE-BLK-S"
    assert _stock(db_session, catalog["tee"].id) == (1, 1)
    assert client.get(ORDERS_URL, headers=other_headers).json()["total"] == 0
    assert len(client.get(CART_URL, headers=other_headers).json()["items"]) == 1
