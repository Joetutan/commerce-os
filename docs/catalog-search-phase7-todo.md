# Catalog Search Phase 7 Todo

Detailed breakdown of Phase 7 from [`catalog-search-todo.md`](catalog-search-todo.md).

Phase 7 adds sorting to the public product list end-to-end:
route → service → repository + tests. No other query param, response field,
migration, or database change is included.

All minor phases are implemented; the checklists below are complete.

## Goal

After Phase 7:

- `GET /api/v1/catalog/products` accepts an optional `sort` query param of
  type `ProductSort`, defaulting to `name`.
- Accepted values are exactly the existing `ProductSort` members: `name`,
  `newest`, `price_asc`, and `price_desc`.
- `name` keeps the current `Product.name, Product.id` ordering.
- `newest` orders by `Product.created_at DESC, Product.id DESC`.
- `price_asc` and `price_desc` order by the product's minimum variant price
  via the existing `_min_price_subquery()`, with explicit `ASC NULLS LAST` and
  `DESC NULLS LAST`, then `Product.name, Product.id`.
- A variant-less product has a `NULL` minimum price and sorts last in both
  price modes.
- `Product.id` is the final tiebreak in every mode so paging is deterministic.
- Sorting applies to the page query only; `total` remains the filtered count
  and is unaffected by `sort`.
- `sort` combines with `catalog_id`, `key_word`, `brand`, price bounds, and
  `available` as an independent ordering choice.
- Omitting `sort` preserves today's name ordering.
- An invalid `sort` value returns `422` through normal FastAPI enum
  validation before the handler runs.
- Catalog suite grows from **62** to **69** tests; full suite from **241** to
  **248**.

## Non-goals

- Changing the `ProductSort` enum values or adding new sort modes.
- Changing search, brand, price, availability, or catalog filtering behavior.
- Sorting product detail/variant routes or the admin product list.
- Full-text ranking or relevance sorting.
- Exposing the computed minimum price or adding response fields.
- Changing models, indexes, or migrations; current head stays
  `1f6bd5e8f91d`.
- Changing page/count criteria, pagination defaults, or limit bounds.
- Manual `curl` walkthrough examples; Phase 8 owns those.

## Status

| Minor phase | Scope | State |
| --- | --- | --- |
| 7.1 | Route, service, and repository sorting wiring | Done |
| 7.2 | Sorting tests | Done |
| 7.3 | Docs sync and full verification | Done |

---

## Phase 7.1: route → service → repository sorting wiring

### Route

**File:** `app/api/routes/catalog_routes.py`

Import the existing `ProductSort` enum and add the `sort` query param with a
`ProductSort.NAME` default. No custom validation is needed; FastAPI returns
`422` for values outside the enum.

```python
from app.models.catalog_model import ProductSort

# ...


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
    sort: Annotated[ProductSort, Query()] = ProductSort.NAME,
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
        sort=sort,
    )
```

### Service

**File:** `app/service/catalog_service.py`

Accept `ProductSort` with the same `NAME` default and forward it unchanged to
the repository. Sorting needs no string trimming or other normalization.

```python
from app.models.catalog_model import ProductSort

# ...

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
        sort: ProductSort = ProductSort.NAME,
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
            sort=sort,
        )
        products = [ProductResponse.model_validate(item) for item in items]
        return PaginatedProducts(
            items=products,
            total=total,
            limit=limit,
            offset=offset,
        )
```

### Repository

**File:** `app/repository/catalog_repository.py`

Import `ColumnElement` and `ProductSort`, accept `sort`, and replace the fixed
`order_by(Product.name, Product.id)` with a reusable mapping helper. The
criteria used by the page and count queries stay unchanged.

```python
from sqlalchemy import ColumnElement, exists, func, or_, select

from app.models.catalog_model import (
    Product,
    ProductSort,
    ProductStatus,
    ProductVariant,
)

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
        sort: ProductSort = ProductSort.NAME,
    ) -> tuple[list[Product], int]:
        # Criteria construction is unchanged from Phases 2–6.
        criteria = [Product.status == ProductStatus.ACTIVE]
        # ... existing filter criteria ...

        statement = (
            select(Product)
            .where(*criteria)
            .order_by(*self._sort_order_by(sort))
            .limit(limit)
            .offset(offset)
        )
        items = list(self.db.scalars(statement).all())
        total = (
            self.db.scalar(select(func.count()).select_from(Product).where(*criteria))
            or 0
        )
        return items, total

    # ... existing get_product, get_variant, _escape_like, and helpers ...

    def _sort_order_by(
        self, sort: ProductSort
    ) -> tuple[ColumnElement[object], ...]:
        if sort == ProductSort.NEWEST:
            return (Product.created_at.desc(), Product.id.desc())
        if sort == ProductSort.PRICE_ASC:
            return (
                self._min_price_subquery().asc().nulls_last(),
                Product.name,
                Product.id,
            )
        if sort == ProductSort.PRICE_DESC:
            return (
                self._min_price_subquery().desc().nulls_last(),
                Product.name,
                Product.id,
            )
        return (Product.name, Product.id)
```

Expected compiled ordering:

```sql
-- name (default)
ORDER BY products.name, products.id

-- newest
ORDER BY products.created_at DESC, products.id DESC

-- price_asc
ORDER BY (
    SELECT min(product_variants.price) AS min_1
    FROM product_variants
    WHERE product_variants.product_id = products.id
) ASC NULLS LAST, products.name, products.id

-- price_desc
ORDER BY (
    SELECT min(product_variants.price) AS min_1
    FROM product_variants
    WHERE product_variants.product_id = products.id
) DESC NULLS LAST, products.name, products.id
```

Notes:

- `_sort_order_by` returns only order terms; it never adds criteria. Filters
  still apply identically to both the page and the count.
- The price modes reuse `_min_price_subquery()`, so the page query stays
  join-free and `LIMIT`/`OFFSET` still return one row per product.
- `.nulls_last()` is explicit on both price directions. Postgres defaults to
  `NULLS FIRST` for `DESC`, which would put variant-less products first without
  it.
- A variant-less product returns `NULL` from the minimum-price subquery and
  sorts last in either price direction. Phase 5 price bounds still exclude it
  when a bound is set.
- `newest` uses descending `Product.id` as its tiebreak; `name` and the price
  modes use ascending `Product.id` as the final tiebreak.
- The count query is unchanged and has no `ORDER BY`; sorting never changes
  `total`.
- `ProductSort` already exists with these four values, so no model, enum,
  migration, or response-schema change is needed.

Tasks:

- [x] Import `ProductSort` in the route and add the `sort` query param with
      `ProductSort.NAME` as the default.
- [x] Accept `sort` in `CatalogService.list_products` and forward it unchanged
      to the repository.
- [x] Accept `sort` in `CatalogRepository.get_active_products` and use
      `_sort_order_by(sort)` as the page query's ordering.
- [x] Implement the four sort mappings with `Product.id` as the final tiebreak.
- [x] Reuse `_min_price_subquery()` for `price_asc` and `price_desc` and apply
      explicit `.nulls_last()` in both directions.
- [x] Keep filters, shared `criteria`, count query, pagination, availability,
      response shape, and inactive-product hiding unchanged.
- [x] Do not add model changes, migrations, indexes, response fields, or sort
      modes.

Done when: `?sort=newest`, `?sort=price_asc`, `?sort=price_desc`, and
`?sort=name` reorder the page deterministically; omitting `sort` keeps name
order; invalid values return `422`; and `total` remains the filtered count.

## Phase 7.2: sorting tests

**File:** `tests/test_catalog_mvp.py`

Import `datetime` and extend `_create_product` with an optional `created_at`
parameter. `func.now()` is the transaction timestamp, so the `newest` test must
set explicit UTC timestamps or same-transaction rows tie.

```python
from datetime import UTC, datetime

# ...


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
    # ... rest of helper unchanged ...
```

When `created_at` is `None`, the model's `server_default=func.now()` still
fills the column; explicit values make `newest` deterministic. Add these 7
tests (keeping the existing 62 untouched):

```python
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
```

Tasks:

- [x] Import `datetime` and add optional `created_at` to `_create_product`.
- [x] Add all 7 tests to `tests/test_catalog_mvp.py`.
- [x] Confirm `newest` orders by explicitly set `created_at` descending.
- [x] Confirm both price modes use the minimum variant price, including
      multi-variant products.
- [x] Confirm variant-less products sort last in both price directions.
- [x] Confirm omitting `sort` keeps name ordering.
- [x] Confirm `sort` combines with filters, `limit`, and filtered `total`.
- [x] Confirm an invalid `sort` value returns `422`.
- [x] Keep existing tests untouched.

Done when: catalog suite collects **69** tests and the full suite is **248
passed** (241 + 7).

## Phase 7.3: docs sync and full verification

Files:

- [x] `docs/testing.md`: set suite total to **248**, catalog heading to **69**
      tests with the 7 new rows, and update the expected pytest output to
      `248 passed` (including the progress line from the actual run).
- [x] `docs/payments-todo.md` / `docs/payments-overview.md`: update current
      suite counts from 241 to 248.
- [x] `docs/catalog-search-phase7-todo.md`: tick the checkboxes/status/roll-up
      after the rest of the phase is done.
- [x] `docs/catalog-search-todo.md`: tick the Phase 7 checklist after the other
      tasks are done.
- [x] Do not add manual `curl` examples yet; Phase 8 owns the full manual
      walkthrough for `sort` and the other query params.

Commands:

```bash
uv run pytest tests/test_catalog_mvp.py -q
uv run pytest -q
uv run ruff check app tests migrations
uv run ruff format --check app tests migrations
uv run alembic check
```

Done when:

- catalog suite: **69 passed**
- full suite: **248 passed**
- `ruff check` and `ruff format --check` clean
- `alembic check` reports no new upgrade operations
- no migration or model change was added

## Roll-up checklist

- [x] 7.1 `sort` wired end-to-end with deterministic mappings for all four
      modes
- [x] 7.2 7 sorting tests added
- [x] 7.3 docs counts updated, Phase 7 checkboxes ticked, verification clean

## Handoff to Phase 8

Phase 8 documents the full public query surface and adds manual `curl`
walkthrough examples for search, filters, availability, and sorting. Sorting
is complete within the public list route; no admin, inventory, model, or
migration work carries forward.
