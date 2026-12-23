# Catalog Search Phase 2 Todo

Detailed breakdown of Phase 2 from [`catalog-search-todo.md`](catalog-search-todo.md).

Phase 2 adds `catalog_id` scoping to the public product list end-to-end:
route → service → repository + tests. It is the first phase that touches the
public API surface. No other query param, response field, migration, or
behavior change is included.

Nothing here is implemented yet. Every checkbox starts open.

## Goal

After Phase 2:

- `GET /api/v1/catalog/products` accepts an optional `catalog_id` UUID query
  param.
- When `catalog_id` is present, the page and the count only include active
  products whose `Product.catalog_id` matches it.
- When `catalog_id` is omitted, behavior is unchanged.
- An unknown `catalog_id` returns `200` with an empty page (`items: []`,
  `total: 0`), not `404` (open question 2; current plan).
- A non-UUID `catalog_id` returns `422` through normal FastAPI validation.
- No `currency` query param is added; catalogs are single-currency and scoping
  by `catalog_id` is what makes later price filtering unambiguous.
- Catalog suite grows from **20** to **26** tests; full suite from **199** to
  **205**.

## Non-goals

- `search_term`, `brand`, `min_price`, `max_price`, `available`, or `sort`
  query params (Phases 3–7).
- A `currency` query param.
- A `404` response for an unknown `catalog_id`; this is a list filter, not a
  resource path.
- Changing the admin product list, public detail/variant routes, response
  schemas, model, or database.
- Any migration; current head stays `1f6bd5e8f91d`.

## Status

| Minor phase | Scope | State |
| --- | --- | --- |
| 2.1 | Route, service, and repository `catalog_id` wiring | Open |
| 2.2 | Catalog scoping tests | Done |
| 2.3 | Docs sync and full verification | Done |

---

## Phase 2.1: route → service → repository wiring

### Route

**File:** `app/api/routes/catalog_routes.py`

Import `UUID` and add the optional query param. FastAPI parses it as a UUID and
returns `422` for malformed values before the handler runs.

```python
from typing import Annotated
from uuid import UUID

# ...

@router.get("/products", response_model=PaginatedProducts)
def list_products(
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    catalog_id: Annotated[UUID | None, Query()] = None,
    service: Annotated[CatalogService, Depends(get_catalog_service)] = ...,
) -> PaginatedProducts:
    return service.list_products(
        limit=limit, offset=offset, catalog_id=catalog_id
    )
```

### Service

**File:** `app/service/catalog_service.py`

Import `UUID` and pass the option through unchanged. Do not resolve the catalog
or raise `404`; an unknown UUID is simply a filter that matches no products.

```python
from uuid import UUID

# ...

    def list_products(
        self,
        limit: int,
        offset: int,
        catalog_id: UUID | None = None,
    ) -> PaginatedProducts:
        items, total = self.repository.get_active_products(
            limit=limit, offset=offset, catalog_id=catalog_id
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

Import `UUID` and append the catalog predicate to the existing `criteria` list.
The same list is already passed to both the page and count queries, so both
respect the filter.

```python
from uuid import UUID

# ...

    def get_active_products(
        self,
        limit: int,
        offset: int,
        catalog_id: UUID | None = None,
    ) -> tuple[list[Product], int]:
        criteria = [Product.status == ProductStatus.ACTIVE]
        if catalog_id is not None:
            criteria.append(Product.catalog_id == catalog_id)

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
```

Tasks:

- [x] Add the `catalog_id` query param (`UUID | None`) to `list_products`.
- [x] Thread it through `CatalogService.list_products` to
      `CatalogRepository.get_active_products`.
- [x] Append `Product.catalog_id == catalog_id` to `criteria` only when
      `catalog_id is not None`.
- [x] Keep ordering, pagination, response shape, and `get_product`/`get_variant`
      unchanged.
- [x] Do not add a catalog existence check or a `404` path.
- [x] Do not add any other query parameter.

Done when: `GET /api/v1/catalog/products?catalog_id=<uuid>` filters the page and
`total`; omitting the param leaves all existing tests passing unchanged.

## Phase 2.2: catalog scoping tests

**File:** `tests/test_catalog_mvp.py`

Use the existing `_make_catalog` and `_create_product(..., catalog=...)` helpers.
Add these 6 tests (keeping the existing 20 untouched):

```python
def test_list_products_filters_by_catalog(client, db_session) -> None:
    us_catalog = _make_catalog(db_session, slug="us-store")
    eu_catalog = _make_catalog(db_session, slug="eu-store")
    _create_product(db_session, slug="us-tee", catalog=us_catalog)
    _create_product(db_session, slug="eu-tee", catalog=eu_catalog)

    response = client.get(
        PRODUCTS_URL, params={"catalog_id": str(us_catalog.id)}
    )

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

    response = client.get(
        PRODUCTS_URL, params={"catalog_id": str(us_catalog.id)}
    )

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


def test_list_products_catalog_filter_keeps_inactive_hidden(
    client, db_session
) -> None:
    catalog = _make_catalog(db_session, slug="us-store")
    _create_product(db_session, slug="active-tee", catalog=catalog)
    _create_product(
        db_session,
        slug="draft-tee",
        status=ProductStatus.DRAFT,
        catalog=catalog,
    )

    response = client.get(
        PRODUCTS_URL, params={"catalog_id": str(catalog.id)}
    )

    assert response.status_code == 200
    body = response.json()
    assert [item["slug"] for item in body["items"]] == ["active-tee"]
    assert body["total"] == 1


def test_list_products_unknown_catalog_returns_empty_page(
    client, db_session
) -> None:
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
```

Tasks:

- [x] Add all 6 tests to `tests/test_catalog_mvp.py`.
- [x] Confirm the unknown-catalog test returns `200`, not `404`, even when a
      product exists in another catalog.
- [x] Confirm the pagination test proves `total` is the filtered count, not the
      unfiltered table count.
- [x] Keep existing tests untouched.

Done when: catalog suite collects **26** tests and the full suite is **205
passed** (199 + 6).

## Phase 2.3: docs sync and full verification

Files:

- [x] `docs/testing.md`: set suite total to **205**, catalog heading to **26**
      tests with the 6 new rows, and update the expected pytest output to
      `205 passed`.
- [x] `docs/catalog-search-phase2-todo.md`: tick the checkboxes/status/roll-up
      after the rest of the phase is done.
- [x] `docs/catalog-search-todo.md`: tick the Phase 2 checklist after the other
      tasks are done.
- [x] Do not add manual `curl` examples yet; Phase 8 owns the full manual
      walkthrough for catalog scoping and the other query params.

Commands:

```bash
uv run pytest tests/test_catalog_mvp.py -q
uv run pytest -q
uv run ruff check app tests migrations
uv run ruff format --check app tests migrations
uv run alembic check
```

Done when:

- catalog suite: **26 passed**
- full suite: **205 passed**
- `ruff check` and `ruff format --check` clean
- `alembic check` reports no new upgrade operations
- no migration or model change was added

## Roll-up checklist

- [x] 2.1 `catalog_id` param added end-to-end and applied to page + count
- [x] 2.2 6 catalog scoping tests added
- [x] 2.3 docs counts updated, Phase 2 checkboxes ticked, verification clean

## Handoff to Phase 3

Phase 3 adds `search_term` end-to-end. It appends product-field and variant
`EXISTS` predicates to the existing `criteria` list and query param thread; it
does not need to change the Phase 2 `catalog_id` path or the pagination/count
shape.
