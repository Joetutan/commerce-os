# Catalog Search Phase 5 Todo

Detailed breakdown of Phase 5 from [`catalog-search-todo.md`](catalog-search-todo.md).

Phase 5 adds `min_price` and `max_price` filtering to the public product list
end-to-end: route → service → repository + tests. No other query param, response
field, migration, or database change is included.

All minor phases are implemented; the checklists below are complete.

## Goal

After Phase 5:

- `GET /api/v1/catalog/products` accepts optional `min_price` and `max_price`
  query params (`Decimal >= 0` at the route).
- Each bound compares against the product's price, defined as
  `MIN(variant.price)`.
- Bounds are inclusive: `min_price` keeps products with a minimum variant price
  `>= min_price`; `max_price` keeps products with a minimum variant price
  `<= max_price`.
- Products with no variants have no price and are excluded whenever either bound
  is present. They remain in the list when both bounds are omitted.
- A multi-variant product is evaluated by its cheapest variant, not by any
  variant in range and not by its most expensive variant.
- `min_price > max_price` returns `200` with an empty page and `total: 0`; it is
  not a `422` validation error.
- Price bounds apply to both the page and the count; `total` reflects the
  filter, and inactive products stay hidden.
- Price bounds combine with `key_word`, `brand`, and `catalog_id` as independent
  AND conditions.
- A negative or non-numeric price bound returns `422` through normal FastAPI
  validation; no other validation error is added.
- Catalog suite grows from **46** to **55** tests; full suite from **225** to
  **234**.

## Non-goals

- `available` or `sort` query params (Phases 6–7).
- Changing the Phase 3 `key_word` search or Phase 4 `brand` filter behavior.
- An "exists a variant in range" alternative; the product's price is
  `MIN(variant.price)`.
- Adding `min_price` or stock fields to the response schema.
- A `currency` query param; `catalog_id` already scopes to one currency.
- Changing the admin product list, public detail/variant routes, model, or
  database; current head stays `1f6bd5e8f91d`.
- Manual `curl` walkthrough examples; Phase 8 owns those.

## Status

| Minor phase | Scope | State |
| --- | --- | --- |
| 5.1 | Route, service, and repository price bound filter | Done |
| 5.2 | Price filter tests | Done |
| 5.3 | Docs sync and full verification | Done |

---

## Phase 5.1: route → service → repository price wiring

### Route

**File:** `app/api/routes/catalog_routes.py`

Import `Decimal` and add the optional `min_price` and `max_price` params with
`Query(ge=0)`. FastAPI parses them as decimals and returns `422` for negative or
non-numeric values before the handler runs.

```python
from decimal import Decimal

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
    )
```

### Service

**File:** `app/service/catalog_service.py`

Import `Decimal` and pass the bounds through unchanged. There is no string
trimming or normalization for price values, and the service must not reject
`min_price > max_price` with `422`.

```python
from decimal import Decimal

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
        )
```

### Repository

**File:** `app/repository/catalog_repository.py`

Add `min_price` and `max_price` to the signature, add a reusable correlated
`MIN(ProductVariant.price)` scalar subquery helper, and append bounded criteria
to the existing shared `criteria` list. `func` is already imported.

```python
from decimal import Decimal

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.sql.selectable import ScalarSelect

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

    def _min_price_subquery(self) -> ScalarSelect[Decimal]:
        return (
            select(func.min(ProductVariant.price))
            .where(ProductVariant.product_id == Product.id)
            .correlate(Product)
            .scalar_subquery()
        )
```

Notes:

- The correlated `MIN` subquery is required for correct semantics. A plain join
  or `EXISTS` on `price BETWEEN` answers "has a variant in range", not
  "`MIN(variant.price)` is in range": variants `10` and `100` must not match
  `min_price=50`. An `EXISTS` / `NOT EXISTS` rewrite is possible for bounds
  alone but needs multiple predicates (including a non-empty-variant guard) and
  does not remove subqueries; a join plus `GROUP BY`/`HAVING` complicates the
  shared page/count criteria. The scalar `MIN` subquery encodes the rule once
  and is reused by Phase 7 price sorting. A fully subquery-free option would
  require denormalizing a price column, which is out of scope.
- The scalar subquery returns `NULL` for a product with no variants. In SQL,
  `NULL >= :min_price` and `NULL <= :max_price` are both unknown, so variant-less
  products are filtered out automatically whenever a bound is present. Do not
  add a separate `EXISTS` or join.
- Use the same `_min_price_subquery()` helper later for Phase 7 price sorting;
  both bounds in the current phase also reuse its result.
- The `criteria` list is shared by page and count, so appending price predicates
  applies them to both.
- `min_price > max_price` is not rejected; both criteria are appended and naturally
  match no products, yielding `200` with an empty page.
- `min_price` and `max_price` are inclusive (`>=`, `<=`).
- Do not change ordering, pagination, response shape, or existing filters.

Tasks:

- [x] Add `min_price` and `max_price` (`Decimal >= 0`) to the public list route
      and pass them through `CatalogService.list_products`.
- [x] Pass both bounds unchanged through the service to the repository.
- [x] Add the correlated `_min_price_subquery()` helper returning
      `MIN(ProductVariant.price)`.
- [x] Append `>=` / `<=` criteria to `criteria` only for non-`None` bounds.
- [x] Keep variant-less products included when both bounds are omitted and
      excluded when either bound is set.
- [x] Let `min_price > max_price` return an empty page instead of raising `422`.
- [x] Leave `key_word`, `brand`, `catalog_id`, pagination, ordering, and response
      shape unchanged.
- [x] Do not add any other query param, model field, or migration.

Done when: `GET /api/v1/catalog/products?min_price=10&max_price=20` filters the
page and `total`; omitting both params leaves all existing tests passing
unchanged.

## Phase 5.2: price filter tests

**File:** `tests/test_catalog_mvp.py`

First extend the existing `_create_product` helper with
`with_variant: bool = True` and only append the default `ProductVariant` when it
is true. This lets tests seed a variant-less product without direct `Product(...)`
boilerplate. Then add these 9 tests (keeping the existing 46 untouched):

```python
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


def test_list_products_price_filter_uses_cheapest_variant(
    client, db_session
) -> None:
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
    _create_product(
        db_session, slug="charlie", name="Charlie", price=Decimal("20.00")
    )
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
```

Tasks:

- [x] Add `with_variant: bool = True` to `_create_product` and guard the variant
      append.
- [x] Add all 9 tests to `tests/test_catalog_mvp.py`.
- [x] Confirm both bounds are inclusive at the boundary values.
- [x] Confirm the multi-variant test would fail if the filter used `MAX` or
      "exists any variant in range" instead of `MIN`.
- [x] Confirm variant-less products are present without bounds and excluded with
      either bound.
- [x] Confirm `min_price > max_price` returns `200` with an empty page.
- [x] Confirm `total` reflects the filter when `limit` truncates the page.
- [x] Confirm negative bounds return `422`.
- [x] Keep existing tests untouched.

Done when: catalog suite collects **55** tests and the full suite is **234
passed** (225 + 9).

## Phase 5.3: docs sync and full verification

Files:

- [x] `docs/testing.md`: set suite total to **234**, catalog heading to **55**
      tests with the 9 new rows, and update the expected pytest output to
      `234 passed` (including the progress line from the actual run).
- [x] `docs/payments-todo.md` / `docs/payments-overview.md`: update current
      suite counts from 225 to 234.
- [x] `docs/catalog-search-phase5-todo.md`: tick the checkboxes/status/roll-up
      after the rest of the phase is done.
- [x] `docs/catalog-search-todo.md`: tick the Phase 5 checklist after the other
      tasks are done.
- [x] Do not add manual `curl` examples yet; Phase 8 owns the full manual
      walkthrough for `min_price` / `max_price` and the other query params.

Commands:

```bash
uv run pytest tests/test_catalog_mvp.py -q
uv run pytest -q
uv run ruff check app tests migrations
uv run ruff format --check app tests migrations
uv run alembic check
```

Done when:

- catalog suite: **55 passed**
- full suite: **234 passed**
- `ruff check` and `ruff format --check` clean
- `alembic check` reports no new upgrade operations
- no migration or model change was added

## Roll-up checklist

- [x] 5.1 `min_price` / `max_price` wired end-to-end with inclusive bounds
      against a shared `MIN(variant.price)` subquery on page and count
- [x] 5.2 9 price filter tests added
- [x] 5.3 docs counts updated, Phase 5 checkboxes ticked, verification clean

## Handoff to Phase 6

Phase 6 adds the `available` filter using a sellable-variant `EXISTS`. It
appends to the same shared `criteria` list and composes with the price bounds
by AND; the Phase 5 price helper and its variant-less behavior need no changes.
