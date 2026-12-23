"""Admin inventory tests covering list, detail, set, and adjust."""

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.configs.auth_security import security
from app.models.catalog_model import Catalog, Product, ProductStatus, ProductVariant
from app.models.inventory_model import Inventory
from app.models.user_model import User, UserRole

ADMIN_INVENTORY_URL = "/api/v1/admin/inventory"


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


def _make_product(db_session: Session) -> Product:
    """Create a catalog and active product and return the product."""
    catalog = Catalog(slug="us", name="US", currency="USD")
    db_session.add(catalog)
    db_session.flush()

    product = Product(
        catalog_id=catalog.id,
        slug="classic-tee",
        name="Classic Tee",
        brand="Acme",
        status=ProductStatus.ACTIVE,
    )
    db_session.add(product)
    db_session.commit()
    return product


def _make_variant(
    db_session: Session,
    product: Product,
    *,
    sku: str = "TEE-BLK-S",
    name: str = "Black / Small",
) -> ProductVariant:
    """Create a variant for `product` and return it."""
    variant = ProductVariant(
        product_id=product.id,
        sku=sku,
        name=name,
        price=Decimal("19.99"),
        attributes={"color": "black"},
    )
    db_session.add(variant)
    db_session.commit()
    return variant


def _track(
    db_session: Session,
    variant: ProductVariant,
    *,
    on_hand: int = 10,
    reserved: int = 0,
) -> Inventory:
    """Create the inventory row for `variant` and return it."""
    inventory = Inventory(
        variant_id=variant.id,
        on_hand=on_hand,
        reserved=reserved,
    )
    db_session.add(inventory)
    db_session.commit()
    return inventory


def _adjust(client, headers, variant_id, delta: int):
    """POST an adjustment for `variant_id`."""
    return client.post(
        f"{ADMIN_INVENTORY_URL}/{variant_id}",
        json={"delta": delta},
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
def product(db_session: Session) -> Product:
    return _make_product(db_session)


def test_inventory_routes_require_admin(client, customer: User) -> None:
    variant_id = uuid4()

    assert client.get(ADMIN_INVENTORY_URL).status_code == 401
    assert client.get(f"{ADMIN_INVENTORY_URL}/{variant_id}").status_code == 401
    assert (
        client.patch(
            f"{ADMIN_INVENTORY_URL}/{variant_id}",
            json={"on_hand": 1},
        ).status_code
        == 401
    )
    assert (
        client.post(
            f"{ADMIN_INVENTORY_URL}/{variant_id}",
            json={"delta": 1},
        ).status_code
        == 401
    )

    headers = _headers(customer)
    assert client.get(ADMIN_INVENTORY_URL, headers=headers).status_code == 403
    assert (
        client.get(f"{ADMIN_INVENTORY_URL}/{variant_id}", headers=headers).status_code
        == 403
    )
    assert (
        client.patch(
            f"{ADMIN_INVENTORY_URL}/{variant_id}",
            json={"on_hand": 1},
            headers=headers,
        ).status_code
        == 403
    )
    assert _adjust(client, headers, variant_id, 1).status_code == 403


def test_list_inventory_returns_an_empty_page(client, admin_headers) -> None:
    response = client.get(ADMIN_INVENTORY_URL, headers=admin_headers)

    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0, "limit": 20, "offset": 0}


def test_list_inventory_returns_tracked_rows_only(
    client, admin_headers, db_session, product
) -> None:
    tracked = _make_variant(db_session, product, sku="TEE-BLK-S")
    _make_variant(db_session, product, sku="TEE-WHT-M", name="White / Medium")
    _track(db_session, tracked, on_hand=10, reserved=2)

    response = client.get(ADMIN_INVENTORY_URL, headers=admin_headers)

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"] == [
        {
            "variant_id": str(tracked.id),
            "sku": "TEE-BLK-S",
            "product_slug": "classic-tee",
            "product_name": "Classic Tee",
            "on_hand": 10,
            "reserved": 2,
            "available": 8,
        }
    ]


def test_list_inventory_orders_by_sku_and_paginates(
    client, admin_headers, db_session, product
) -> None:
    for sku in ("TEE-C", "TEE-A", "TEE-B"):
        variant = _make_variant(db_session, product, sku=sku)
        _track(db_session, variant)

    response = client.get(
        f"{ADMIN_INVENTORY_URL}?limit=2&offset=1",
        headers=admin_headers,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert body["limit"] == 2
    assert body["offset"] == 1
    assert [item["sku"] for item in body["items"]] == ["TEE-B", "TEE-C"]


def test_get_inventory_returns_the_tracked_variant(
    client, admin_headers, db_session, product
) -> None:
    variant = _make_variant(db_session, product)
    _track(db_session, variant, on_hand=10, reserved=2)

    response = client.get(
        f"{ADMIN_INVENTORY_URL}/{variant.id}",
        headers=admin_headers,
    )

    assert response.status_code == 200
    assert response.json() == {
        "variant_id": str(variant.id),
        "sku": "TEE-BLK-S",
        "product_slug": "classic-tee",
        "product_name": "Classic Tee",
        "on_hand": 10,
        "reserved": 2,
        "available": 8,
    }


def test_get_inventory_unknown_variant_returns_404(client, admin_headers) -> None:
    response = client.get(
        f"{ADMIN_INVENTORY_URL}/{uuid4()}",
        headers=admin_headers,
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Inventory not found"


def test_get_inventory_untracked_variant_returns_404(
    client, admin_headers, db_session, product
) -> None:
    variant = _make_variant(db_session, product)

    response = client.get(
        f"{ADMIN_INVENTORY_URL}/{variant.id}",
        headers=admin_headers,
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Inventory not found"


def test_set_inventory_creates_a_row_for_an_untracked_variant(
    client, admin_headers, db_session, product
) -> None:
    variant = _make_variant(db_session, product)

    response = client.patch(
        f"{ADMIN_INVENTORY_URL}/{variant.id}",
        json={"on_hand": 7},
        headers=admin_headers,
    )

    assert response.status_code == 200
    assert response.json() == {
        "variant_id": str(variant.id),
        "sku": "TEE-BLK-S",
        "product_slug": "classic-tee",
        "product_name": "Classic Tee",
        "on_hand": 7,
        "reserved": 0,
        "available": 7,
    }

    db_session.expire_all()
    stored = db_session.get(Inventory, variant.id)
    assert stored is not None
    assert stored.on_hand == 7
    assert stored.reserved == 0


def test_set_inventory_updates_on_hand_and_leaves_reserved(
    client, admin_headers, db_session, product
) -> None:
    variant = _make_variant(db_session, product)
    _track(db_session, variant, on_hand=10, reserved=2)

    response = client.patch(
        f"{ADMIN_INVENTORY_URL}/{variant.id}",
        json={"on_hand": 15},
        headers=admin_headers,
    )

    assert response.status_code == 200
    assert response.json()["on_hand"] == 15
    assert response.json()["reserved"] == 2
    assert response.json()["available"] == 13

    db_session.expire_all()
    stored = db_session.get(Inventory, variant.id)
    assert stored.on_hand == 15
    assert stored.reserved == 2


def test_set_inventory_rejects_on_hand_below_reserved(
    client, admin_headers, db_session, product
) -> None:
    variant = _make_variant(db_session, product)
    _track(db_session, variant, on_hand=10, reserved=2)

    response = client.patch(
        f"{ADMIN_INVENTORY_URL}/{variant.id}",
        json={"on_hand": 1},
        headers=admin_headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "on_hand cannot be less than reserved"

    db_session.expire_all()
    assert db_session.get(Inventory, variant.id).on_hand == 10


def test_set_inventory_unknown_variant_returns_404(client, admin_headers) -> None:
    response = client.patch(
        f"{ADMIN_INVENTORY_URL}/{uuid4()}",
        json={"on_hand": 1},
        headers=admin_headers,
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Variant not found"


def test_set_inventory_rejects_negative_on_hand(
    client, admin_headers, db_session, product
) -> None:
    variant = _make_variant(db_session, product)

    response = client.patch(
        f"{ADMIN_INVENTORY_URL}/{variant.id}",
        json={"on_hand": -1},
        headers=admin_headers,
    )

    assert response.status_code == 422


def test_set_inventory_is_idempotent(
    client, admin_headers, db_session, product
) -> None:
    variant = _make_variant(db_session, product)
    _track(db_session, variant, on_hand=10, reserved=2)

    first = client.patch(
        f"{ADMIN_INVENTORY_URL}/{variant.id}",
        json={"on_hand": 12},
        headers=admin_headers,
    )
    second = client.patch(
        f"{ADMIN_INVENTORY_URL}/{variant.id}",
        json={"on_hand": 12},
        headers=admin_headers,
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["on_hand"] == 12
    assert second.json()["reserved"] == 2


def test_adjust_inventory_adds_and_subtracts(
    client, admin_headers, db_session, product
) -> None:
    variant = _make_variant(db_session, product)
    _track(db_session, variant, on_hand=10, reserved=2)

    added = _adjust(client, admin_headers, variant.id, 5)
    subtracted = _adjust(client, admin_headers, variant.id, -3)

    assert added.status_code == 200
    assert added.json()["on_hand"] == 15
    assert added.json()["reserved"] == 2
    assert subtracted.status_code == 200
    assert subtracted.json()["on_hand"] == 12
    assert subtracted.json()["reserved"] == 2


def test_adjust_inventory_rejects_a_negative_result(
    client, admin_headers, db_session, product
) -> None:
    variant = _make_variant(db_session, product)
    _track(db_session, variant, on_hand=10, reserved=0)

    response = _adjust(client, admin_headers, variant.id, -11)

    assert response.status_code == 409
    assert (
        response.json()["detail"]
        == "Adjustment would leave on_hand below zero or reserved"
    )

    db_session.expire_all()
    assert db_session.get(Inventory, variant.id).on_hand == 10


def test_adjust_inventory_rejects_a_result_below_reserved(
    client, admin_headers, db_session, product
) -> None:
    variant = _make_variant(db_session, product)
    _track(db_session, variant, on_hand=10, reserved=2)

    response = _adjust(client, admin_headers, variant.id, -9)

    assert response.status_code == 409
    assert (
        response.json()["detail"]
        == "Adjustment would leave on_hand below zero or reserved"
    )

    db_session.expire_all()
    assert db_session.get(Inventory, variant.id).on_hand == 10


def test_adjust_inventory_unknown_variant_returns_404(client, admin_headers) -> None:
    response = _adjust(client, admin_headers, uuid4(), 1)

    assert response.status_code == 404
    assert response.json()["detail"] == "Variant not found"


def test_adjust_inventory_untracked_variant_returns_404(
    client, admin_headers, db_session, product
) -> None:
    variant = _make_variant(db_session, product)

    response = _adjust(client, admin_headers, variant.id, 1)

    assert response.status_code == 404
    assert response.json()["detail"] == "Inventory not found"


def test_inventory_routes_reject_a_malformed_variant_id(client, admin_headers) -> None:
    assert (
        client.get(
            f"{ADMIN_INVENTORY_URL}/not-a-uuid",
            headers=admin_headers,
        ).status_code
        == 422
    )
    assert (
        client.patch(
            f"{ADMIN_INVENTORY_URL}/not-a-uuid",
            json={"on_hand": 1},
            headers=admin_headers,
        ).status_code
        == 422
    )
    assert _adjust(client, admin_headers, "not-a-uuid", 1).status_code == 422
