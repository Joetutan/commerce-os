# Catalog Search Phase 6 Todo

Detailed breakdown of Phase 6 from [`catalog-search-todo.md`](catalog-search-todo.md).

Phase 6 adds the `available` filter to the public product list end-to-end:
route → service → repository + tests. No other query param, response field,
migration, or database change is included.

All minor phases are implemented; the checklists below are complete.

## Goal

After Phase 6:

- `GET /api/v1/catalog/products` accepts an optional `available` boolean query
  param.
- A variant is sellable when it has no `inventory` row (untracked = unlimited),
  or when `inventory.on_hand - inventory.reserved > 0`.
- A product is available when at least one variant is sellable.
- `available=true` keeps only products with a sellable variant.
- `available=false` negates the condition: it returns products with no sellable
  variant, including fully reserved products and variant-less products.
- The filter applies to both the page and the count; no match returns `200`
  with an empty page, `total` reflects the filter, and inactive products stay
  hidden.
- `available` combines with `key_word`, `brand`, `catalog_id`, `min_price`, and
  `max_price` as independent AND conditions.
- An invalid boolean value returns `422` through normal FastAPI validation.
- The public query exposes no stock counts and no per-variant availability.
- Catalog suite grows from **55** to **62** tests; full suite from **234** to
  **241**.

## Non-goals

- `sort` query param (Phase 7).
- Changing the Phase 3 search, Phase 4 brand, or Phase 5 price behavior.
- Replacing the public availability read documented in
  [`public-availability-todo.md`](public-availability-todo.md).
- Exposing `on_hand`, `reserved`, `available` counts, or `in_stock` in the
  response schema.
- Changing cart checkout, order, inventory admin, or inventory model behavior.
- Changing the admin product list, public detail/variant routes, model, or
  database; current head stays `1f6bd5e8f91d`.
- Manual `curl` walkthrough examples; Phase 8 owns those.

## Status

| Minor phase | Scope | State |
| --- | --- | --- |
| 6.1 | Route, service, and repository availability filter | Done |
| 6.2 | Availability filter tests | Done |
| 6.3 | Docs sync and full verification | Done |

---

## Phase 6.1: route → service → repository availability wiring

### Route

**File:** `app/api/routes/catalog_routes.py`

Add the optional `available` boolean param and pass it through. No new imports
are needed; FastAPI parses booleans and returns `422` for invalid values before
the handler runs.

```python
@router.get("/products", response_model=PaginatedProducts)
def list_products(
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    catalog_id: Annotated[UUID | None, Query()] = None,
    key_word: Annotated[str | None, Query(max_length=200)] = None,
    brand: Annotated[str | None, Query(max_length=255)] = None,
    min_price: Annotated[Decimal | None, Query(ge=0)] = None,
    max_price: Annotated[Decimal | None, Query(ge=0)] = None,
    available: Annotated[bool | None, Query()] = None,
    service: Annotated[CatalogService, Depends(get_catalog_service)] = ...,
) -> PaginatedProducts:
    return service.list_products(
        limit=limit,
        offset=offset,
        catalog_id=catalog_id,
        key_word=key_word,
        brand=brand,
        min_price=min_price,
        max_price=max_price,
        available=available,
    )
```

### Service

**File:** `app/service/catalog_service.py`

Accept `available` and pass it through unchanged to the repository.

```python
    def list_products(
        self,
        limit: int,
        offset: int,
        catalog_id: UUID | None = None,
        key_word: str | None = None,
        brand: str | None = None,
        min_price: Decimal | None = None,
        max_price: Decimal | None = None,
        available: bool | None = None,
    ) -> PaginatedProducts:
        if key_word is not None:
            key_word = key_word.strip() or None

        if brand is not None:
            brand = brand.strip() or None

        items, total = self.repository.get_active_products(
            limit=limit,
            offset=offset,
            catalog_id=catalog_id,
            key_word=key_word,
            brand=brand,
            min_price=min_price,
            max_price=max_price,
            available=available,
        )
```

### Repository

**File:** `app/repository/catalog_repository.py`

Import `Inventory`, add `available` to the signature, add a reusable
sellable-variant `EXISTS` helper, and append either the predicate or its
negation to the shared `criteria` list.

```python
from sqlalchemy.sql.selectable import Exists, ScalarSelect

from app.models.catalog_model import (
    Product,
    ProductStatus,
    ProductVariant,
)
from app.models.inventory_model import Inventory

# ...

    def get_active_products(
        self,
        limit: int,
        offset: int,
        catalog_id: UUID | None = None,
        key_word: str | None = None,
        brand: str | None = None,
        min_price: Decimal | None = None,
        max_price: Decimal | None = None,
        available: bool | None = None,
    ) -> tuple[list[Product], int]:
        criteria = [Product.status == ProductStatus.ACTIVE]

        if catalog_id is not None:
            criteria.append(Product.catalog_id == catalog_id)

        if key_word:
            pattern = f"%{self._escape_like(key_word)}%"
            criteria.append(
                or_(
                    Product.name.ilike(pattern, escape="\\"),
                    Product.slug.ilike(pattern, escape="\\"),
                    Product.brand.ilike(pattern, escape="\\"),
                    func.coalesce(Product.description, "").ilike(pattern, escape="\\"),
                    exists(
                        select(ProductVariant.id).where(
                            ProductVariant.product_id == Product.id,
                            or_(
                                ProductVariant.sku.ilike(pattern, escape="\\"),
                                ProductVariant.name.ilike(pattern, escape="\\"),
                            ),
                        )
                    ),
                )
            )

        if brand:
            criteria.append(func.lower(Product.brand) == brand.lower())

        if min_price is not None or max_price is not None:
            lowest_price = self._min_price_subquery()
            if min_price is not None:
                criteria.append(lowest_price >= min_price)
            if max_price is not None:
                criteria.append(lowest_price <= max_price)

        if available is not None:
            sellable_variant = self._available_variant_exists()
            criteria.append(sellable_variant if available else ~sellable_variant)

        statement = (
            select(Product)
            .where(*criteria)
            .order_by(Product.name, Product.id)
            .limit(limit)
            .offset(offset)
        )
        items = list(self.db.scalars(statement).all())
        total = (
            self.db.scalar(select(func.count()).select_from(Product).where(*criteria))
            or 0
        )
        return items, total

    def _available_variant_exists(self) -> Exists:
        return exists(
            select(ProductVariant.id)
            .outerjoin(Inventory, Inventory.variant_id == ProductVariant.id)
            .where(
                ProductVariant.product_id == Product.id,
                or_(
                    Inventory.variant_id.is_(None),
                    Inventory.on_hand - Inventory.reserved > 0,
                ),
            )
        )
```

Notes:

- The `LEFT JOIN inventory` is inside the correlated `EXISTS`, keeping the
  outer product query join-free so `LIMIT`/`OFFSET` and `COUNT` stay one row per
  product.
- A missing inventory row produces `inventory.variant_id IS NULL`, so untracked
  variants count as sellable.
- Tracked variants are sellable only when `on_hand - reserved > 0`; a fully
  reserved variant (difference `0`) is sold out.
- `available=false` uses `NOT EXISTS`, so it includes both sold-out tracked
  products and variant-less products. A variant-less product has no sellable
  variant and is therefore also excluded by `available=true`.
- The shared `criteria` list applies the filter to both the page and the count.
- Inactive products remain hidden through the existing status criterion.

Tasks:

- [x] Add `available` (`bool | None`) to the public list route and pass it
      through `CatalogService.list_products`.
- [x] Pass `available` unchanged through the service to the repository.
- [x] Add `_available_variant_exists()` with a left join to `Inventory` and the
      untracked-or-positive-available condition.
- [x] Append the `EXISTS` predicate for `available=true` and its negation for
      `available=false` to `criteria`.
- [x] Keep `key_word`, `brand`, `catalog_id`, price bounds, pagination,
      ordering, response shape, and inactive-product hiding unchanged.
- [x] Do not add any response field, model change, inventory mutation, or
      migration.

Done when: `GET /api/v1/catalog/products?available=true` filters the page and
`total`; `available=false` returns unavailable products; omitting the param
leaves all existing tests passing unchanged.

## Phase 6.2: availability filter tests

**File:** `tests/test_catalog_mvp.py`

Import `Inventory` and add a `_set_stock` helper after `_create_product`; the
existing `_create_product` does not create inventory rows. Existing
`with_variant=False` support covers variant-less products. Add these 7 tests
(keeping the existing 55 untouched):

```python
from app.models.inventory_model import Inventory

# ...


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
```

Tasks:

- [x] Import `Inventory` and add `_set_stock(db_session, variant, on_hand,
      reserved)` in `tests/test_catalog_mvp.py`.
- [x] Add all 7 tests to `tests/test_catalog_mvp.py`.
- [x] Confirm an untracked variant counts as available.
- [x] Confirm a tracked variant with `on_hand > reserved` is available and a
      fully reserved variant (`reserved == on_hand`) is not.
- [x] Confirm `available=false` returns only sold-out products and includes
      variant-less products, while `available=true` excludes variant-less ones.
- [x] Confirm `total` reflects the filter when `limit` truncates the page.
- [x] Confirm an invalid boolean value returns `422`.
- [x] Keep existing tests untouched.

Done when: catalog suite collects **62** tests and the full suite is **241
passed** (234 + 7).

## Phase 6.3: docs sync and full verification

Files:

- [x] `docs/testing.md`: set suite total to **241**, catalog heading to **62**
      tests with the 7 new rows, and update the expected pytest output to
      `241 passed` (including the progress line from the actual run).
- [x] `docs/payments-todo.md` / `docs/payments-overview.md`: update current
      suite counts from 234 to 241.
- [x] `docs/catalog-search-phase6-todo.md`: tick the checkboxes/status/roll-up
      after the rest of the phase is done.
- [x] `docs/catalog-search-todo.md`: tick the Phase 6 checklist after the other
      tasks are done.
- [x] Do not add manual `curl` examples yet; Phase 8 owns the full manual
      walkthrough for `available` and the other query params.

Commands:

```bash
uv run pytest tests/test_catalog_mvp.py -q
uv run pytest -q
uv run ruff check app tests migrations
uv run ruff format --check app tests migrations
uv run alembic check
```

Done when:

- catalog suite: **62 passed**
- full suite: **241 passed**
- `ruff check` and `ruff format --check` clean
- `alembic check` reports no new upgrade operations
- no migration or model change was added

## Roll-up checklist

- [x] 6.1 `available` wired end-to-end with sellable-variant `EXISTS` / negation
      on page and count
- [x] 6.2 7 availability filter tests added
- [x] 6.3 docs counts updated, Phase 6 checkboxes ticked, verification clean

## Handoff to Phase 7

Phase 7 adds sorting, including `price_asc` / `price_desc` using the existing
`_min_price_subquery()` helper. Sorting appends order terms rather than criteria
and does not change the Phase 6 sellable-variant predicate.
