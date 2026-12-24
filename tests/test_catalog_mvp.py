"""Catalog tests covering the public product and variant workflow."""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.catalog_model import (
    Catalog,
    Product,
    ProductStatus,
    ProductVariant,
)
from app.models.inventory_model import Inventory
from app.schemas.catalog_schema import ProductCreate, VariantCreate

PRODUCTS_URL = "/api/v1/catalog/products"
PRODUCT_URL = "/api/v1/catalog/product"
VARIANT_URL = "/api/v1/catalog/variant"


def _make_catalog(
    db_session: Session,
    *,
    currency: str = "USD",
    slug: str | None = None,
) -> Catalog:
    """Insert a catalog and return it."""
    catalog = Catalog(
        slug=slug or f"store-{uuid4()}",
        name="Test Store",
        currency=currency,
    )
    db_session.add(catalog)
    db_session.commit()
    return catalog


def _create_product(
    db_session: Session,
    *,
    slug: str,
    name: str | None = None,
    brand: str = "Acme",
    status: ProductStatus = ProductStatus.ACTIVE,
    sku: str | None = None,
    price: Decimal = Decimal("9.99"),
    catalog: Catalog | None = None,
    description: str | None = None,
    with_variant: bool = True,
    created_at: datetime | None = None,
) -> Product:
    """Insert a product with one variant and return it."""
    catalog = catalog or _make_catalog(db_session)
    product = Product(
        catalog_id=catalog.id,
        slug=slug,
        name=name or slug.replace("-", " ").title(),
        brand=brand,
        status=status,
        description=description,
        created_at=created_at,
    )
    if with_variant:
        product.variants.append(
            ProductVariant(
                sku=sku or f"{slug.upper()}-1",
                name="Default",
                price=price,
            )
        )
    db_session.add(product)
    db_session.commit()
    return product


def _set_stock(
    db_session: Session,
    variant: ProductVariant,
    *,
    on_hand: int,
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


def test_list_products_returns_only_active(client, db_session) -> None:
    _create_product(db_session, slug="active-product")
    _create_product(db_session, slug="draft-product", status=ProductStatus.DRAFT)
    _create_product(db_session, slug="archived-product", status=ProductStatus.ARCHIVED)

    response = client.get(PRODUCTS_URL)

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["active-product"]
    assert body["items"][0]["brand"] == "Acme"
    assert body["total"] == 1
    assert body["limit"] == 20
    assert body["offset"] == 0


def test_list_products_paginates(client, db_session) -> None:
    for slug in ["alpha", "bravo", "charlie"]:
        _create_product(db_session, slug=slug)

    response = client.get(PRODUCTS_URL, params={"limit": 1, "offset": 1})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["bravo"]
    assert body["total"] == 3
    assert body["limit"] == 1
    assert body["offset"] == 1


def test_list_products_returns_empty_page(client) -> None:
    response = client.get(PRODUCTS_URL)

    assert response.status_code == 200
    assert response.json() == {
        "items": [],
        "total": 0,
        "limit": 20,
        "offset": 0,
    }


def test_get_product_returns_active_product(client, db_session) -> None:
    product = _create_product(
        db_session,
        slug="classic-tshirt",
        name="Classic T-Shirt",
        sku="TS-1",
        price=Decimal("21.99"),
    )

    response = client.get(f"{PRODUCT_URL}/classic-tshirt")

    assert response.status_code == 200
    assert response.json() == {
        "id": str(product.id),
        "catalog_id": str(product.catalog_id),
        "slug": "classic-tshirt",
        "name": "Classic T-Shirt",
        "brand": "Acme",
        "description": None,
        "status": "active",
        "variants": [
            {
                "id": str(product.variants[0].id),
                "sku": "TS-1",
                "name": "Default",
                "price": "21.99",
                "currency": "USD",
                "attributes": {},
            }
        ],
    }


@pytest.mark.parametrize(
    "product_status", [ProductStatus.DRAFT, ProductStatus.ARCHIVED]
)
def test_get_product_hides_inactive_products(
    client, db_session, product_status: ProductStatus
) -> None:
    _create_product(db_session, slug="hidden-product", status=product_status)

    response = client.get(f"{PRODUCT_URL}/hidden-product")

    assert response.status_code == 404
    assert response.json() == {"detail": "Product not found"}


def test_get_product_unknown_slug_returns_404(client) -> None:
    response = client.get(f"{PRODUCT_URL}/unknown")

    assert response.status_code == 404
    assert response.json() == {"detail": "Product not found"}


def test_get_variant_returns_active_variant(client, db_session) -> None:
    product = _create_product(
        db_session,
        slug="classic-tshirt",
        sku="TS-1",
        price=Decimal("21.99"),
    )

    response = client.get(f"{VARIANT_URL}/TS-1")

    assert response.status_code == 200
    assert response.json() == {
        "id": str(product.variants[0].id),
        "sku": "TS-1",
        "name": "Default",
        "price": "21.99",
        "currency": "USD",
        "attributes": {},
    }


@pytest.mark.parametrize(
    "product_status", [ProductStatus.DRAFT, ProductStatus.ARCHIVED]
)
def test_get_variant_hides_inactive_products(
    client, db_session, product_status: ProductStatus
) -> None:
    _create_product(
        db_session,
        slug="hidden-product",
        status=product_status,
        sku="HIDDEN-1",
    )

    response = client.get(f"{VARIANT_URL}/HIDDEN-1")

    assert response.status_code == 404
    assert response.json() == {"detail": "Variant not found"}


def test_get_variant_unknown_sku_returns_404(client) -> None:
    response = client.get(f"{VARIANT_URL}/UNKNOWN")

    assert response.status_code == 404
    assert response.json() == {"detail": "Variant not found"}


def test_get_variant_availability_returns_tracked_stock(client, db_session) -> None:
    product = _create_product(db_session, slug="classic-tshirt", sku="TS-1")
    _set_stock(db_session, product.variants[0], on_hand=10, reserved=2)

    response = client.get(f"{VARIANT_URL}/TS-1/availability")

    assert response.status_code == 200
    assert response.json() == {
        "sku": "TS-1",
        "available": 8,
        "in_stock": True,
    }


def test_get_variant_availability_returns_out_of_stock_at_zero(
    client, db_session
) -> None:
    product = _create_product(db_session, slug="zero-stock", sku="TS-ZERO")
    _set_stock(db_session, product.variants[0], on_hand=0, reserved=0)

    response = client.get(f"{VARIANT_URL}/TS-ZERO/availability")

    assert response.status_code == 200
    assert response.json() == {
        "sku": "TS-ZERO",
        "available": 0,
        "in_stock": False,
    }


def test_get_variant_availability_counts_reserved_units(client, db_session) -> None:
    product = _create_product(db_session, slug="fully-reserved", sku="TS-RESERVED")
    _set_stock(db_session, product.variants[0], on_hand=5, reserved=5)

    response = client.get(f"{VARIANT_URL}/TS-RESERVED/availability")

    assert response.status_code == 200
    assert response.json() == {
        "sku": "TS-RESERVED",
        "available": 0,
        "in_stock": False,
    }


def test_get_variant_availability_returns_null_for_untracked(
    client, db_session
) -> None:
    product = _create_product(db_session, slug="untracked", sku="TS-UNTRACKED")
    variant = product.variants[0]

    response = client.get(f"{VARIANT_URL}/TS-UNTRACKED/availability")

    assert response.status_code == 200
    assert response.json() == {
        "sku": "TS-UNTRACKED",
        "available": None,
        "in_stock": True,
    }
    assert db_session.get(Inventory, variant.id) is None


def test_get_variant_availability_requires_no_auth(client, db_session) -> None:
    _create_product(db_session, slug="public-variant", sku="TS-PUBLIC")

    response = client.get(f"{VARIANT_URL}/TS-PUBLIC/availability")

    assert response.status_code == 200
    assert response.json()["sku"] == "TS-PUBLIC"


def test_get_variant_availability_unknown_sku_returns_404(client) -> None:
    response = client.get(f"{VARIANT_URL}/UNKNOWN/availability")

    assert response.status_code == 404
    assert response.json() == {"detail": "Variant not found"}


@pytest.mark.parametrize(
    "product_status", [ProductStatus.DRAFT, ProductStatus.ARCHIVED]
)
def test_get_variant_availability_hides_inactive_products(
    client, db_session, product_status: ProductStatus
) -> None:
    _create_product(
        db_session,
        slug="hidden-availability",
        status=product_status,
        sku="HIDDEN-AVAIL",
    )

    response = client.get(f"{VARIANT_URL}/HIDDEN-AVAIL/availability")

    assert response.status_code == 404
    assert response.json() == {"detail": "Variant not found"}


def test_product_create_normalizes_slug() -> None:
    product = ProductCreate(
        catalog_id=uuid4(),
        slug="  Classic-TShirt  ",
        name="Classic T-Shirt",
        brand="Acme",
    )

    assert product.slug == "classic-tshirt"


def test_product_create_allows_empty_variants() -> None:
    product = ProductCreate(
        catalog_id=uuid4(),
        slug="classic-tshirt",
        name="Classic T-Shirt",
        brand="Acme",
    )

    assert product.slug == "classic-tshirt"


def test_product_create_requires_brand() -> None:
    with pytest.raises(ValidationError):
        ProductCreate(catalog_id=uuid4(), slug="classic-tshirt", name="Classic T-Shirt")


def test_product_create_rejects_blank_brand() -> None:
    with pytest.raises(ValidationError):
        ProductCreate(
            catalog_id=uuid4(),
            slug="classic-tshirt",
            name="Classic T-Shirt",
            brand="   ",
        )


def test_product_create_rejects_overlong_brand() -> None:
    with pytest.raises(ValidationError):
        ProductCreate(
            catalog_id=uuid4(),
            slug="classic-tshirt",
            name="Classic T-Shirt",
            brand="x" * 256,
        )


def test_product_create_trims_brand() -> None:
    product = ProductCreate(
        catalog_id=uuid4(),
        slug="classic-tshirt",
        name="Classic T-Shirt",
        brand="  Acme  ",
    )

    assert product.brand == "Acme"


def test_variant_create_rejects_negative_price() -> None:
    with pytest.raises(ValidationError):
        VariantCreate(
            sku="TS-1",
            name="Default",
            price=Decimal("-1.00"),
        )


def test_variant_create_rejects_a_currency_field() -> None:
    with pytest.raises(ValidationError):
        VariantCreate(
            sku="TS-1",
            name="Default",
            price=Decimal("1.00"),
            currency="USD",
        )


def test_negative_price_violates_db_constraint(db_session) -> None:
    catalog = _make_catalog(db_session)
    product = Product(
        catalog_id=catalog.id, slug="bad-price", name="Bad Price", brand="Acme"
    )
    db_session.add(product)
    db_session.flush()

    db_session.add(
        ProductVariant(
            product_id=product.id,
            sku="BAD-1",
            name="Bad",
            price=Decimal("-1.00"),
        )
    )

    with pytest.raises(IntegrityError):
        db_session.commit()

    db_session.rollback()


def test_list_products_filters_by_catalog(client, db_session) -> None:
    us_catalog = _make_catalog(db_session, slug="us-store")
    eu_catalog = _make_catalog(db_session, slug="eu-store")
    _create_product(db_session, slug="us-tee", catalog=us_catalog)
    _create_product(db_session, slug="eu-tee", catalog=eu_catalog)

    response = client.get(PRODUCTS_URL, params={"catalog_id": str(us_catalog.id)})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["us-tee"]
    assert body["total"] == 1


def test_list_products_catalog_filter_applies_to_total(client, db_session) -> None:
    us_catalog = _make_catalog(db_session, slug="us-store")
    eu_catalog = _make_catalog(db_session, slug="eu-store")
    for slug in ["us-alpha", "us-bravo"]:
        _create_product(db_session, slug=slug, catalog=us_catalog)
    _create_product(db_session, slug="eu-charlie", catalog=eu_catalog)

    response = client.get(PRODUCTS_URL, params={"catalog_id": str(us_catalog.id)})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["us-alpha", "us-bravo"]
    assert body["total"] == 2


def test_list_products_catalog_filter_paginates(client, db_session) -> None:
    catalog = _make_catalog(db_session, slug="us-store")
    other_catalog = _make_catalog(db_session, slug="eu-store")
    for slug in ["alpha", "bravo", "charlie"]:
        _create_product(db_session, slug=slug, catalog=catalog)
    _create_product(db_session, slug="delta", catalog=other_catalog)

    response = client.get(
        PRODUCTS_URL,
        params={"catalog_id": str(catalog.id), "limit": 1, "offset": 1},
    )

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["bravo"]
    assert body["total"] == 3
    assert body["limit"] == 1
    assert body["offset"] == 1


def test_list_products_catalog_filter_keeps_inactive_hidden(client, db_session) -> None:
    catalog = _make_catalog(db_session, slug="us-store")
    _create_product(db_session, slug="active-tee", catalog=catalog)
    _create_product(
        db_session,
        slug="draft-tee",
        status=ProductStatus.DRAFT,
        catalog=catalog,
    )

    response = client.get(PRODUCTS_URL, params={"catalog_id": str(catalog.id)})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["active-tee"]
    assert body["total"] == 1


def test_list_products_unknown_catalog_returns_empty_page(client, db_session) -> None:
    catalog = _make_catalog(db_session, slug="us-store")
    _create_product(db_session, slug="active-tee", catalog=catalog)

    response = client.get(PRODUCTS_URL, params={"catalog_id": str(uuid4())})

    assert response.status_code == 200
    assert response.json() == {
        "items": [],
        "total": 0,
        "limit": 20,
        "offset": 0,
    }


def test_list_products_rejects_invalid_catalog_id(client) -> None:
    response = client.get(PRODUCTS_URL, params={"catalog_id": "not-a-uuid"})

    assert response.status_code == 422


def test_search_matches_product_name(client, db_session) -> None:
    _create_product(
        db_session,
        slug="mystery-item",
        name="Classic Tee",
        sku="SKU-1",
    )

    response = client.get(PRODUCTS_URL, params={"key_word": "classic"})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["mystery-item"]


def test_search_matches_product_slug(client, db_session) -> None:
    _create_product(
        db_session,
        slug="classic-tee",
        name="Mystery Item",
        sku="SKU-1",
    )

    response = client.get(PRODUCTS_URL, params={"key_word": "classic"})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["classic-tee"]


def test_search_matches_brand(client, db_session) -> None:
    _create_product(
        db_session,
        slug="plain-item",
        name="Plain Item",
        brand="Northwind",
        sku="SKU-1",
    )

    response = client.get(PRODUCTS_URL, params={"key_word": "north"})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["plain-item"]


def test_search_matches_description(client, db_session) -> None:
    _create_product(
        db_session,
        slug="plain-item",
        name="Plain Item",
        description="Soft cotton crew neck",
        sku="SKU-1",
    )

    response = client.get(PRODUCTS_URL, params={"key_word": "cotton"})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["plain-item"]


def test_search_matches_variant_sku(client, db_session) -> None:
    _create_product(
        db_session,
        slug="plain-item",
        name="Plain Item",
        sku="UNIQUE-SKU-9",
    )

    response = client.get(PRODUCTS_URL, params={"key_word": "sku-9"})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["plain-item"]


def test_search_matches_variant_name(client, db_session) -> None:
    _create_product(
        db_session,
        slug="plain-item",
        name="Plain Item",
        sku="SKU-1",
    )

    response = client.get(PRODUCTS_URL, params={"key_word": "default"})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["plain-item"]


def test_search_is_case_insensitive(client, db_session) -> None:
    _create_product(
        db_session,
        slug="mystery-item",
        name="Classic Tee",
        sku="SKU-1",
    )

    response = client.get(PRODUCTS_URL, params={"key_word": "cLaSsIc"})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["mystery-item"]


def test_search_treats_like_wildcards_literally(client, db_session) -> None:
    _create_product(db_session, slug="pct-cotton", name="100% Cotton", sku="SKU-1")
    _create_product(db_session, slug="underscore-shirt", name="Blue_Shirt", sku="SKU-2")
    _create_product(db_session, slug="plain-tee", name="Plain Tee", sku="SKU-3")

    percent_response = client.get(PRODUCTS_URL, params={"key_word": "%"})
    assert percent_response.status_code == 200
    assert [item["slug"] for item in percent_response.json()["items"]] == ["pct-cotton"]

    underscore_response = client.get(PRODUCTS_URL, params={"key_word": "_"})
    assert underscore_response.status_code == 200
    assert [item["slug"] for item in underscore_response.json()["items"]] == [
        "underscore-shirt"
    ]


def test_search_trims_and_ignores_empty_key_word(client, db_session) -> None:
    _create_product(db_session, slug="classic-tee", name="Classic Tee", sku="SKU-1")
    _create_product(db_session, slug="plain-cap", name="Plain Cap", sku="SKU-2")

    trimmed = client.get(PRODUCTS_URL, params={"key_word": "  classic  "})
    assert trimmed.status_code == 200
    assert [item["slug"] for item in trimmed.json()["items"]] == ["classic-tee"]

    empty = client.get(PRODUCTS_URL, params={"key_word": "   "})
    assert empty.status_code == 200
    assert [item["slug"] for item in empty.json()["items"]] == [
        "classic-tee",
        "plain-cap",
    ]
    assert empty.json()["total"] == 2


def test_search_keeps_inactive_products_hidden(client, db_session) -> None:
    _create_product(db_session, slug="visible-tee", name="Visible Tee", sku="SKU-1")
    _create_product(
        db_session,
        slug="hidden-tee",
        name="Hidden Tee",
        status=ProductStatus.DRAFT,
        sku="SKU-2",
    )

    hidden = client.get(PRODUCTS_URL, params={"key_word": "hidden"})
    assert hidden.status_code == 200
    assert hidden.json()["items"] == []
    assert hidden.json()["total"] == 0

    tee = client.get(PRODUCTS_URL, params={"key_word": "tee"})
    assert tee.status_code == 200
    assert [item["slug"] for item in tee.json()["items"]] == ["visible-tee"]
    assert tee.json()["total"] == 1


def test_search_no_match_returns_empty_page(client, db_session) -> None:
    _create_product(db_session, slug="classic-tee", name="Classic Tee", sku="SKU-1")

    response = client.get(PRODUCTS_URL, params={"key_word": "zzz"})

    assert response.status_code == 200
    assert response.json() == {
        "items": [],
        "total": 0,
        "limit": 20,
        "offset": 0,
    }


def test_search_total_reflects_filter(client, db_session) -> None:
    _create_product(db_session, slug="classic-tee", name="Classic Tee", sku="SKU-1")
    _create_product(db_session, slug="plain-cap", name="Plain Cap", sku="SKU-2")
    _create_product(db_session, slug="classic-cap", name="Classic Cap", sku="SKU-3")

    response = client.get(PRODUCTS_URL, params={"key_word": "classic"})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == [
        "classic-cap",
        "classic-tee",
    ]
    assert body["total"] == 2


def test_search_rejects_overlong_key_word(client) -> None:
    response = client.get(PRODUCTS_URL, params={"key_word": "x" * 201})

    assert response.status_code == 422


def test_list_products_filters_by_brand(client, db_session) -> None:
    _create_product(db_session, slug="acme-tee", brand="Acme")
    _create_product(db_session, slug="globex-cap", brand="Globex")

    response = client.get(PRODUCTS_URL, params={"brand": "Acme"})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["acme-tee"]
    assert body["total"] == 1


def test_list_products_brand_filter_is_case_insensitive(client, db_session) -> None:
    _create_product(db_session, slug="acme-tee", brand="Acme")
    _create_product(db_session, slug="globex-cap", brand="Globex")

    response = client.get(PRODUCTS_URL, params={"brand": "aCmE"})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["acme-tee"]
    assert body["total"] == 1


def test_list_products_brand_filter_requires_exact_match(client, db_session) -> None:
    _create_product(db_session, slug="acme-tee", brand="Acme")
    _create_product(db_session, slug="acme-labs-tee", brand="Acme Labs")

    superstring = client.get(PRODUCTS_URL, params={"brand": "Acme"})

    assert superstring.status_code == 200
    assert [item["slug"] for item in superstring.json()["items"]] == ["acme-tee"]
    assert superstring.json()["total"] == 1

    partial = client.get(PRODUCTS_URL, params={"brand": "Acm"})

    assert partial.status_code == 200
    assert partial.json() == {
        "items": [],
        "total": 0,
        "limit": 20,
        "offset": 0,
    }


def test_list_products_brand_filter_trims_and_ignores_empty(client, db_session) -> None:
    _create_product(db_session, slug="acme-tee", brand="Acme")
    _create_product(db_session, slug="globex-cap", brand="Globex")

    trimmed = client.get(PRODUCTS_URL, params={"brand": "  Acme  "})

    assert trimmed.status_code == 200
    assert [item["slug"] for item in trimmed.json()["items"]] == ["acme-tee"]
    assert trimmed.json()["total"] == 1

    empty = client.get(PRODUCTS_URL, params={"brand": ""})

    assert empty.status_code == 200
    assert [item["slug"] for item in empty.json()["items"]] == [
        "acme-tee",
        "globex-cap",
    ]
    assert empty.json()["total"] == 2

    whitespace = client.get(PRODUCTS_URL, params={"brand": "   "})

    assert whitespace.status_code == 200
    assert [item["slug"] for item in whitespace.json()["items"]] == [
        "acme-tee",
        "globex-cap",
    ]
    assert whitespace.json()["total"] == 2


def test_list_products_brand_filter_combines_with_key_word_and_catalog(
    client, db_session
) -> None:
    us_catalog = _make_catalog(db_session, slug="us-store")
    eu_catalog = _make_catalog(db_session, slug="eu-store")
    _create_product(
        db_session,
        slug="acme-classic-tee",
        brand="Acme",
        catalog=us_catalog,
    )
    _create_product(
        db_session,
        slug="acme-plain-cap",
        brand="Acme",
        catalog=us_catalog,
    )
    _create_product(
        db_session,
        slug="globex-classic-tee",
        brand="Globex",
        catalog=us_catalog,
    )
    _create_product(
        db_session,
        slug="acme-classic-box",
        brand="Acme",
        catalog=eu_catalog,
    )

    response = client.get(
        PRODUCTS_URL,
        params={
            "catalog_id": str(us_catalog.id),
            "brand": "acme",
            "key_word": "classic",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["acme-classic-tee"]
    assert body["total"] == 1


def test_list_products_brand_filter_applies_to_total(client, db_session) -> None:
    _create_product(db_session, slug="acme-alpha", name="Acme Alpha", brand="Acme")
    _create_product(db_session, slug="acme-bravo", name="Acme Bravo", brand="Acme")
    _create_product(
        db_session, slug="globex-charlie", name="Globex Charlie", brand="Globex"
    )

    response = client.get(PRODUCTS_URL, params={"brand": "Acme", "limit": 1})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["acme-alpha"]
    assert body["total"] == 2


def test_list_products_rejects_overlong_brand(client) -> None:
    response = client.get(PRODUCTS_URL, params={"brand": "x" * 256})

    assert response.status_code == 422


def test_list_products_filters_by_min_price(client, db_session) -> None:
    _create_product(db_session, slug="alpha", price=Decimal("5.00"))
    _create_product(db_session, slug="bravo", price=Decimal("10.00"))
    _create_product(db_session, slug="charlie", price=Decimal("20.00"))

    response = client.get(PRODUCTS_URL, params={"min_price": "10.00"})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["bravo", "charlie"]
    assert body["total"] == 2


def test_list_products_filters_by_max_price(client, db_session) -> None:
    _create_product(db_session, slug="alpha", price=Decimal("5.00"))
    _create_product(db_session, slug="bravo", price=Decimal("10.00"))
    _create_product(db_session, slug="charlie", price=Decimal("20.00"))

    response = client.get(PRODUCTS_URL, params={"max_price": "10.00"})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["alpha", "bravo"]
    assert body["total"] == 2


def test_list_products_filters_by_price_range(client, db_session) -> None:
    _create_product(db_session, slug="alpha", price=Decimal("5.00"))
    _create_product(db_session, slug="bravo", price=Decimal("10.00"))
    _create_product(db_session, slug="charlie", price=Decimal("20.00"))
    _create_product(db_session, slug="delta", price=Decimal("30.00"))

    response = client.get(
        PRODUCTS_URL,
        params={"min_price": "10.00", "max_price": "20.00"},
    )

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["bravo", "charlie"]
    assert body["total"] == 2


def test_list_products_price_filter_uses_cheapest_variant(client, db_session) -> None:
    multi = _create_product(
        db_session,
        slug="multi",
        name="Multi",
        price=Decimal("10.00"),
    )
    multi.variants.append(
        ProductVariant(
            sku="MULTI-2",
            name="Deluxe",
            price=Decimal("100.00"),
        )
    )
    db_session.add(multi)
    db_session.commit()
    _create_product(
        db_session,
        slug="other",
        name="Other",
        price=Decimal("20.00"),
    )

    min_response = client.get(PRODUCTS_URL, params={"min_price": "15.00"})

    assert min_response.status_code == 200
    assert [item["slug"] for item in min_response.json()["items"]] == ["other"]
    assert min_response.json()["total"] == 1

    max_response = client.get(PRODUCTS_URL, params={"max_price": "15.00"})

    assert max_response.status_code == 200
    assert [item["slug"] for item in max_response.json()["items"]] == ["multi"]
    assert max_response.json()["total"] == 1


def test_list_products_price_filter_excludes_variantless_products(
    client, db_session
) -> None:
    _create_product(
        db_session,
        slug="variantless",
        name="Variantless",
        with_variant=False,
    )
    _create_product(
        db_session,
        slug="priced",
        name="Priced",
        price=Decimal("10.00"),
    )

    unfiltered = client.get(PRODUCTS_URL)

    assert unfiltered.status_code == 200
    assert [item["slug"] for item in unfiltered.json()["items"]] == [
        "priced",
        "variantless",
    ]

    lower = client.get(PRODUCTS_URL, params={"min_price": "0"})

    assert lower.status_code == 200
    assert [item["slug"] for item in lower.json()["items"]] == ["priced"]
    assert lower.json()["total"] == 1

    upper = client.get(PRODUCTS_URL, params={"max_price": "100.00"})

    assert upper.status_code == 200
    assert [item["slug"] for item in upper.json()["items"]] == ["priced"]
    assert upper.json()["total"] == 1


def test_list_products_min_price_above_max_price_returns_empty_page(
    client, db_session
) -> None:
    _create_product(db_session, slug="alpha", price=Decimal("10.00"))

    response = client.get(
        PRODUCTS_URL,
        params={"min_price": "20.00", "max_price": "10.00"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "items": [],
        "total": 0,
        "limit": 20,
        "offset": 0,
    }


def test_list_products_price_filter_applies_to_total(client, db_session) -> None:
    _create_product(db_session, slug="alpha", name="Alpha", price=Decimal("5.00"))
    _create_product(db_session, slug="bravo", name="Bravo", price=Decimal("10.00"))
    _create_product(db_session, slug="charlie", name="Charlie", price=Decimal("20.00"))
    _create_product(db_session, slug="delta", name="Delta", price=Decimal("30.00"))

    response = client.get(
        PRODUCTS_URL,
        params={
            "min_price": "10.00",
            "max_price": "20.00",
            "limit": 1,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["bravo"]
    assert body["total"] == 2
    assert body["limit"] == 1
    assert body["offset"] == 0


def test_list_products_rejects_negative_min_price(client) -> None:
    response = client.get(PRODUCTS_URL, params={"min_price": "-0.01"})

    assert response.status_code == 422


def test_list_products_rejects_negative_max_price(client) -> None:
    response = client.get(PRODUCTS_URL, params={"max_price": "-1"})

    assert response.status_code == 422


def test_list_products_available_true_includes_untracked_variant(
    client, db_session
) -> None:
    _create_product(db_session, slug="untracked", name="Untracked")

    response = client.get(PRODUCTS_URL, params={"available": "true"})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["untracked"]
    assert body["total"] == 1


def test_list_products_available_true_includes_in_stock_variant(
    client, db_session
) -> None:
    tracked = _create_product(db_session, slug="tracked", name="Tracked")
    _set_stock(db_session, tracked.variants[0], on_hand=5, reserved=2)

    response = client.get(PRODUCTS_URL, params={"available": "true"})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["tracked"]
    assert body["total"] == 1


def test_list_products_available_true_excludes_fully_reserved_variant(
    client, db_session
) -> None:
    sold_out = _create_product(db_session, slug="sold-out", name="Sold Out")
    _set_stock(db_session, sold_out.variants[0], on_hand=3, reserved=3)

    response = client.get(PRODUCTS_URL, params={"available": "true"})

    assert response.status_code == 200
    assert response.json() == {
        "items": [],
        "total": 0,
        "limit": 20,
        "offset": 0,
    }


def test_list_products_available_false_returns_only_sold_out_products(
    client, db_session
) -> None:
    _create_product(db_session, slug="untracked", name="Untracked")
    tracked = _create_product(db_session, slug="tracked", name="Tracked")
    _set_stock(db_session, tracked.variants[0], on_hand=5, reserved=2)
    sold_out = _create_product(db_session, slug="sold-out", name="Sold Out")
    _set_stock(db_session, sold_out.variants[0], on_hand=3, reserved=3)

    response = client.get(PRODUCTS_URL, params={"available": "false"})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["sold-out"]
    assert body["total"] == 1


def test_list_products_available_false_includes_variantless_products(
    client, db_session
) -> None:
    _create_product(
        db_session,
        slug="variantless",
        name="Variantless",
        with_variant=False,
    )
    _create_product(db_session, slug="untracked", name="Untracked")

    available = client.get(PRODUCTS_URL, params={"available": "true"})

    assert available.status_code == 200
    assert [item["slug"] for item in available.json()["items"]] == ["untracked"]
    assert available.json()["total"] == 1

    unavailable = client.get(PRODUCTS_URL, params={"available": "false"})

    assert unavailable.status_code == 200
    assert [item["slug"] for item in unavailable.json()["items"]] == ["variantless"]
    assert unavailable.json()["total"] == 1


def test_list_products_available_filter_applies_to_total(client, db_session) -> None:
    _create_product(db_session, slug="alpha", name="Alpha")
    _create_product(db_session, slug="bravo", name="Bravo")
    sold_out = _create_product(db_session, slug="charlie", name="Charlie")
    _set_stock(db_session, sold_out.variants[0], on_hand=3, reserved=3)

    response = client.get(
        PRODUCTS_URL,
        params={"available": "true", "limit": 1},
    )

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["alpha"]
    assert body["total"] == 2
    assert body["limit"] == 1
    assert body["offset"] == 0


def test_list_products_rejects_invalid_available(client) -> None:
    response = client.get(PRODUCTS_URL, params={"available": "maybe"})

    assert response.status_code == 422


def test_list_products_sorts_by_newest(client, db_session) -> None:
    _create_product(
        db_session,
        slug="oldest",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    _create_product(
        db_session,
        slug="newest",
        created_at=datetime(2026, 1, 3, tzinfo=UTC),
    )
    _create_product(
        db_session,
        slug="middle",
        created_at=datetime(2026, 1, 2, tzinfo=UTC),
    )

    response = client.get(PRODUCTS_URL, params={"sort": "newest"})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == [
        "newest",
        "middle",
        "oldest",
    ]
    assert body["total"] == 3


def test_list_products_sorts_price_asc(client, db_session) -> None:
    wide = _create_product(
        db_session,
        slug="wide",
        name="Wide",
        price=Decimal("50.00"),
    )
    wide.variants.append(
        ProductVariant(
            sku="WIDE-2",
            name="Budget",
            price=Decimal("10.00"),
        )
    )
    db_session.add(wide)
    db_session.commit()
    _create_product(
        db_session,
        slug="middle",
        name="Middle",
        price=Decimal("20.00"),
    )
    _create_product(
        db_session,
        slug="expensive",
        name="Expensive",
        price=Decimal("30.00"),
    )

    response = client.get(PRODUCTS_URL, params={"sort": "price_asc"})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == [
        "wide",
        "middle",
        "expensive",
    ]
    assert body["total"] == 3


def test_list_products_sorts_price_desc(client, db_session) -> None:
    wide = _create_product(
        db_session,
        slug="wide",
        name="Wide",
        price=Decimal("100.00"),
    )
    wide.variants.append(
        ProductVariant(
            sku="WIDE-2",
            name="Budget",
            price=Decimal("5.00"),
        )
    )
    db_session.add(wide)
    db_session.commit()
    _create_product(
        db_session,
        slug="low",
        name="Low",
        price=Decimal("10.00"),
    )
    _create_product(
        db_session,
        slug="middle",
        name="Middle",
        price=Decimal("20.00"),
    )

    response = client.get(PRODUCTS_URL, params={"sort": "price_desc"})

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == [
        "middle",
        "low",
        "wide",
    ]
    assert body["total"] == 3


def test_list_products_price_sorts_place_variantless_last(client, db_session) -> None:
    _create_product(
        db_session,
        slug="cheap",
        name="Cheap",
        price=Decimal("10.00"),
    )
    _create_product(
        db_session,
        slug="variantless",
        name="Variantless",
        with_variant=False,
    )
    _create_product(
        db_session,
        slug="expensive",
        name="Expensive",
        price=Decimal("20.00"),
    )

    asc = client.get(PRODUCTS_URL, params={"sort": "price_asc"})
    desc = client.get(PRODUCTS_URL, params={"sort": "price_desc"})

    assert asc.status_code == 200
    asc_body = asc.json()
    assert [item["slug"] for item in asc_body["items"]] == [
        "cheap",
        "expensive",
        "variantless",
    ]
    assert asc_body["total"] == 3

    assert desc.status_code == 200
    desc_body = desc.json()
    assert [item["slug"] for item in desc_body["items"]] == [
        "expensive",
        "cheap",
        "variantless",
    ]
    assert desc_body["total"] == 3


def test_list_products_defaults_to_name_sort(client, db_session) -> None:
    _create_product(db_session, slug="zulu", name="Zulu")
    _create_product(db_session, slug="alpha", name="Alpha")
    _create_product(db_session, slug="mike", name="Mike")

    response = client.get(PRODUCTS_URL)

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == [
        "alpha",
        "mike",
        "zulu",
    ]
    assert body["total"] == 3


def test_list_products_sort_combines_with_filters(client, db_session) -> None:
    _create_product(
        db_session,
        slug="acme-cheap",
        name="Acme Cheap",
        brand="Acme",
        price=Decimal("5.00"),
    )
    _create_product(
        db_session,
        slug="acme-expensive",
        name="Acme Expensive",
        brand="Acme",
        price=Decimal("25.00"),
    )
    _create_product(
        db_session,
        slug="other-brand",
        name="Other Brand",
        brand="Other",
        price=Decimal("1.00"),
    )

    response = client.get(
        PRODUCTS_URL,
        params={"brand": "acme", "sort": "price_desc", "limit": 1},
    )

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["acme-expensive"]
    assert body["total"] == 2


def test_list_products_rejects_invalid_sort(client) -> None:
    response = client.get(PRODUCTS_URL, params={"sort": "cheapest"})

    assert response.status_code == 422
