# Catalog Search Phase 1 Todo

Detailed breakdown of Phase 1 from [`catalog-search-todo.md`](catalog-search-todo.md).

Phase 1 adds the **required `brand` field** to products: DB column, migration,
schemas, admin create/update, public/admin responses, and test updates. It does
not add any search or filter query param; the `brand` filter is Phase 4.

All four minor phases are implemented; the checklists below are complete.

## Goal

After Phase 1:

- `products.brand` is `String(255) NOT NULL`, with existing rows backfilled to
  `'Unbranded'` during the migration. No server default.
- `ProductCreate` requires `brand` (trimmed, `1..255` chars); blank or overlong
  values return `422`.
- `ProductUpdate` accepts `brand` to change it; an explicit `brand: null` returns
  `422`.
- `ProductResponse` exposes `brand: str` on every public and admin product
  response.
- Admin create persists `brand`; admin update works through the existing
  `model_dump(exclude_unset=True)` + `setattr` path.
- All 16 existing catalog and 10 admin tests are updated for the required field,
  plus 8 new brand tests.

## Non-goals

- `brand` as a query param or `search_term` field (Phases 3–4).
- A separate `Brand` table or admin CRUD.
- Brand on cart or order snapshots.
- Rejecting explicit `null` for other non-nullable update fields (existing
  catalog gap; only `brand` is handled here).

## Status

| Minor phase | Scope | State |
| --- | --- | --- |
| 1.1 | Model column and migration | Done |
| 1.2 | Schemas, admin write path, and existing test updates | Done |
| 1.3 | New brand tests | Done |
| 1.4 | Docs sync and full verification | Done |

1.1 changes the schema to `NOT NULL` and leaves the existing suite red until 1.2
updates the schemas and test data. Treat **1.1 + 1.2 as one green checkpoint**;
the full suite must be green at the end of 1.2, before starting 1.3.

---

## Phase 1.1: model column and migration

### Model

**File:** `app/models/catalog_model.py`

Add `brand` to `Product` right after `name`:

```python
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    brand: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
```

### Migration

Generate the revision (current head is `239d52a7c059`):

```bash
uv run alembic revision -m "add required brand to products"
```

Fill it in with add-nullable → backfill → `NOT NULL`:

```python
"""add required brand to products

Revision ID: <generated>
Revises: 239d52a7c059
Create Date: <generated>
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "<generated>"
down_revision: str | Sequence[str] | None = "239d52a7c059"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add brand, backfill existing products, and require a value."""
    op.add_column("products", sa.Column("brand", sa.String(length=255), nullable=True))
    op.execute("UPDATE products SET brand = 'Unbranded' WHERE brand IS NULL")
    op.alter_column(
        "products",
        "brand",
        existing_type=sa.String(length=255),
        nullable=False,
    )


def downgrade() -> None:
    """Drop the brand column."""
    op.drop_column("products", "brand")
```

Tasks:

- [x] Add `Product.brand` as non-nullable `String(255)`.
- [x] Add the migration with `down_revision = "239d52a7c059"`.
- [x] Include the backfill (`'Unbranded'`) before `alter_column(nullable=False)`.
- [x] Do not add a server default; the API must supply the value.
- [x] Run `uv run alembic upgrade head` against the dev database and
      `uv run alembic check`; both must succeed with no new operations.

Done when: the migration applies on a populated database (existing rows get
`'Unbranded'`), `alembic check` is clean, and the model matches the migration.
The test suite is expected to be red until 1.2 completes.

## Phase 1.2: schemas, admin write path, and existing test updates

### Schemas

**File:** `app/schemas/catalog_schema.py`

`ProductCreate` — required, trimmed before length validation:

```python
class ProductCreate(BaseModel):
    catalog_id: UUID
    slug: str = Field(min_length=1, max_length=255)
    name: str = Field(min_length=1, max_length=255)
    brand: str = Field(min_length=1, max_length=255)
    description: str | None = None

    @field_validator("slug")
    @classmethod
    def normalize_slug(cls, value: str) -> str:
        return _normalize_slug(value)

    @field_validator("brand", mode="before")
    @classmethod
    def normalize_brand(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value
```

`ProductResponse` — `brand: str` after `name`.

`ProductUpdate` — optional, trimmed, and explicit `null` rejected:

```python
class ProductUpdate(BaseModel):
    slug: str | None = Field(default=None, min_length=1, max_length=255)
    name: str | None = Field(default=None, min_length=1, max_length=255)
    brand: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None

    @field_validator("slug")
    @classmethod
    def normalize_slug(cls, value: str | None) -> str:
        return _normalize_slug(value)

    @field_validator("brand", mode="before")
    @classmethod
    def normalize_brand(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("brand")
    @classmethod
    def reject_null_brand(cls, value: str | None) -> str | None:
        if value is None:
            raise ValueError("brand cannot be null")
        return value
```

Notes:

- `mode="before"` trimming makes `Field(min_length=1)` reject whitespace-only
  brands (`"   "` becomes `""`).
- Omitting `brand` in a `PATCH` leaves it unset, so `exclude_unset=True` skips
  it; sending `{"brand": null}` triggers `reject_null_brand` and returns `422`.

### Admin write path

`app/repository/catalog_admin_repository.py`:

```python
    def create_product(
        self,
        *,
        catalog_id: UUID,
        slug: str,
        name: str,
        brand: str,
        description: str,
    ) -> Product:
        product = Product(
            catalog_id=catalog_id,
            slug=slug,
            name=name,
            brand=brand,
            description=description,
            status=ProductStatus.DRAFT,
        )
```

`app/service/catalog_admin_service.py` — pass `brand=data.brand` in
`create_product`. `update_product` needs no change: it already loops over
`data.model_dump(exclude_unset=True)` and calls `setattr`.

### Existing test updates

All direct `Product(...)` constructors need `brand="Acme"` (or any non-empty
string); all admin create payloads need `"brand": "Acme"`.

- [x] `tests/test_catalog_mvp.py`:
  - add `brand: str = "Acme"` to `_create_product` and pass it to `Product`;
  - add `"brand": "Acme"` to the exact JSON in
    `test_get_product_returns_active_product`;
  - add `brand="Acme"` to the `Product(...)` in `test_negative_price_violates_db_constraint`;
  - add `brand="Acme"` to both `ProductCreate(...)` calls
    (`test_product_create_normalizes_slug`, `test_product_create_allows_empty_variants`);
  - assert `body["items"][0]["brand"] == "Acme"` in
    `test_list_products_returns_only_active`.
- [x] `tests/test_catalog_admin.py`:
  - add `"brand": "Acme"` to the `_create_product` payload;
  - add `"brand": "Acme"` to the inline payload in
    `test_create_product_requires_an_existing_catalog` (otherwise it returns
    `422` instead of `404`);
  - assert `product["brand"] == "Acme"` in `test_create_list_and_get_product`.
- [x] `tests/test_cart_mvp.py`: add `brand="Acme"` to the `Product(...)` in
      `_make_product`.
- [x] `tests/test_order_mvp.py`: add `brand="Acme"` to both `Product(...)`
      constructors.
- [x] `tests/test_inventory_admin.py`: add `brand="Acme"` to the `Product(...)`.
- [x] `tests/test_inventory_integration.py`: add `brand="Acme"` to the
      `Product(...)`.
- [x] `tests/test_payment_webhook.py`: add `brand="Acme"` to the `Product(...)`.

Done when: `uv run pytest -q` is green again with **191 passed** (no new tests
yet), `ruff check`/`format` clean, and every product response includes `brand`.

## Phase 1.3: new brand tests

### `tests/test_catalog_mvp.py` (schema level, +4)

```python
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
```

### `tests/test_catalog_admin.py` (API level, +4)

```python
def test_create_product_requires_brand(client, admin_headers) -> None:
    catalog = _create_catalog(client, admin_headers)

    response = client.post(
        ADMIN_PRODUCTS_URL,
        json={
            "catalog_id": catalog["id"],
            "slug": "classic-tshirt",
            "name": "Classic T-Shirt",
        },
        headers=admin_headers,
    )

    assert response.status_code == 422


def test_create_product_rejects_blank_brand(client, admin_headers) -> None:
    catalog = _create_catalog(client, admin_headers)

    response = client.post(
        ADMIN_PRODUCTS_URL,
        json={
            "catalog_id": catalog["id"],
            "slug": "classic-tshirt",
            "name": "Classic T-Shirt",
            "brand": "   ",
        },
        headers=admin_headers,
    )

    assert response.status_code == 422


def test_update_product_brand(client, admin_headers) -> None:
    catalog = _create_catalog(client, admin_headers)
    product = _create_product(client, admin_headers, catalog["id"])

    response = client.patch(
        f"{ADMIN_PRODUCTS_URL}/{product['id']}",
        json={"brand": "New Brand"},
        headers=admin_headers,
    )

    assert response.status_code == 200
    assert response.json()["brand"] == "New Brand"
    assert response.json()["name"] == "Classic T-Shirt"


def test_update_product_rejects_null_brand(client, admin_headers) -> None:
    catalog = _create_catalog(client, admin_headers)
    product = _create_product(client, admin_headers, catalog["id"])

    response = client.patch(
        f"{ADMIN_PRODUCTS_URL}/{product['id']}",
        json={"brand": None},
        headers=admin_headers,
    )

    assert response.status_code == 422
```

Tasks:

- [x] Add the 4 schema tests to `tests/test_catalog_mvp.py`.
- [x] Add the 4 API tests to `tests/test_catalog_admin.py`.
- [x] Keep the existing `test_update_product` unchanged.

Done when: catalog suite collects **20** tests, catalog admin collects **14**
tests, and the full suite is **199 passed** (191 + 8).

## Phase 1.4: docs sync and full verification

Files:

- [x] `docs/catalog-todo.md`: mention the required `brand` field on `Product`
      and that admin product create requires it.
- [x] `docs/manual-test-data.md`:
  - add a Brand column to the products table (`Acme`, `Northwind`, etc.);
  - add a `$5` brand argument to the `product()` shell helper and its payload;
  - pass a brand in all 6 `product "$..."` calls;
  - add `"brand"` to the duplicate-product payload in the edge-case section;
  - add an edge-case row: missing brand → `422`.
- [x] `docs/testing.md`: set suite total to **199**, catalog heading to **20**
      tests with 4 new rows, catalog admin heading to **14** tests with 4 new
      rows, and update the expected pytest output to `199 passed`.
- [x] `docs/payments-todo.md`: change "The suite is 191 tests." to 199.
- [x] `docs/payments-overview.md`: change "(191 passed)" to "(199 passed)".
- [x] `docs/catalog-search-todo.md`: tick the Phase 1 checklist after the other
      tasks are done.

Commands:

```bash
uv run pytest tests/test_catalog_mvp.py tests/test_catalog_admin.py -q
uv run pytest -q
uv run ruff check app tests migrations
uv run ruff format --check app tests migrations
uv run alembic check
```

Done when:

- catalog suite: 20 passed
- catalog admin suite: 14 passed
- full suite: 199 passed
- `ruff check` and `ruff format --check` clean
- `alembic check` reports no new upgrade operations
- no direct `Product(...)` constructor in `tests/` omits `brand`

## Roll-up checklist

- [x] 1.1 model `brand` + migration (backfill then `NOT NULL`)
- [x] 1.2 schemas, admin create wiring, existing 7-file test update
- [x] 1.3 8 new brand tests (4 schema + 4 API)
- [x] 1.4 docs, counts, and verification clean

## Handoff to Phase 2

Phase 2 (catalog scoping) adds the first query param, `catalog_id`, end-to-end
(route → service → repository + tests) and removes nothing from Phase 1. Brand
becomes searchable in Phase 3 and gets its own exact filter in Phase 4.
