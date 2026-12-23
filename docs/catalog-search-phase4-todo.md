# Catalog Search Phase 4 Todo

Detailed breakdown of Phase 4 from [`catalog-search-todo.md`](catalog-search-todo.md).

Phase 4 adds the exact `brand` filter to the public product list end-to-end:
route → service → repository + tests. No other query param, response field,
migration, or database change is included.

All minor phases are implemented; the checklists below are complete.

## Goal

After Phase 4:

- `GET /api/v1/catalog/products` accepts an optional `brand` query param
  (`str`, max 255 characters at the route).
- `brand` is trimmed; whitespace-only or empty means no filter.
- `brand` matches the whole product brand case-insensitively via
  `func.lower(Product.brand) == brand.lower()`. Partial values do not match.
- The filter applies to the page and the count; no match returns `200` with an
  empty page, and `total` reflects the filter. Inactive products stay hidden.
- `brand` combines with `key_word` and `catalog_id` as an independent AND
  condition. The Phase 3 `key_word` search still matches brand substrings.
- A `brand` longer than 255 characters returns `422`; no other validation
  error is added.
- Catalog suite grows from **39** to **46** tests; full suite from **218** to
  **225**.

## Non-goals

- `min_price`, `max_price`, `available`, or `sort` query params (Phases 5–7).
- Changing the Phase 3 `key_word` search predicate or its brand substring
  matching.
- A brand table, stored-case normalization, backfill, migration, or index;
  current head stays `1f6bd5e8f91d`.
- Changing the admin product list, public detail/variant routes, response
  schemas, or model.
- Manual `curl` walkthrough examples; Phase 8 owns those.

## Status

| Minor phase | Scope | State |
| --- | --- | --- |
| 4.1 | Route, service, and repository `brand` filter | Done |
| 4.2 | Brand filter tests | Done |
| 4.3 | Docs sync and full verification | Done |

---

## Phase 4.1: route → service → repository brand wiring

### Route

**File:** `app/api/routes/catalog_routes.py`

Add the optional `brand` param with `max_length=255` and pass it through.
FastAPI returns `422` for a longer value before the handler runs.

```python
@router.get("/products", response_model=PaginatedProducts)
def list_products(
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    catalog_id: Annotated[UUID | None, Query()] = None,
    key_word: Annotated[str | None, Query(max_length=200)] = None,
    brand: Annotated[str | None, Query(max_length=255)] = None,
    service: Annotated[CatalogService, Depends(get_catalog_service)] = ...,
) -> PaginatedProducts:
    return service.list_products(
        limit=limit,
        offset=offset,
        catalog_id=catalog_id,
        key_word=key_word,
        brand=brand,
    )
```

### Service

**File:** `app/service/catalog_service.py`

Accept `brand`, trim it, treat the empty result as no filter, then forward it
to the repository alongside `catalog_id` and `key_word`.

```python
    def list_products(
        self,
        limit: int,
        offset: int,
        catalog_id: UUID | None = None,
        key_word: str | None = None,
        brand: str | None = None,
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

Add `brand` to the signature and append the lowered equality predicate to
`criteria` when `brand` is present. The same `criteria` list is already used by
both the page query and the count query. `func` is already imported, so no new
imports are needed.

```python
def get_active_products(
    self,
    limit: int,
    offset: int,
    catalog_id: UUID | None = None,
    key_word: str | None = None,
    brand: str | None = None,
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

    statement = (
        select(Product)
        .where(*criteria)
        .order_by(Product.name, Product.id)
        .limit(limit)
        .offset(offset)
    )
    items = list(self.db.scalars(statement).all())
    total = (
        self.db.scalar(select(func.count()).select_from(Product).where(*criteria)) or 0
    )
    return items, total
```

Notes:

- This is equality, not `ILIKE`, so there are no wildcard characters to escape.
- Postgres `lower` on both sides makes the comparison case-insensitive without
  changing stored brand casing.
- The `criteria` list is shared by page and count, so appending one predicate
  applies the filter to both.
- Do not change the ordering, pagination, response shape, or query params other
  than `brand`.

Tasks:

- [x] Add `brand` (`max_length=255`) to the public list route and pass it
      through `CatalogService.list_products`.
- [x] Strip `brand` in the service; `None`/empty after stripping means no
      filter.
- [x] Append `func.lower(Product.brand) == brand.lower()` to `criteria` when
      `brand` is present.
- [x] Leave the `key_word`, `catalog_id`, pagination, and ordering logic
      unchanged.
- [x] Do not add any other query param, model field, or migration.

Done when: `GET /api/v1/catalog/products?brand=Acme` filters the page and
`total` without changing existing behavior when the param is omitted.

## Phase 4.2: brand filter tests

**File:** `tests/test_catalog_mvp.py`

The existing `_create_product` helper already accepts `brand` (default
`"Acme"`) and `_make_catalog` already supports catalog scoping, so no helper
changes are needed. Add these 7 tests (keeping the existing 39 untouched):

```python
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
```

Tasks:

- [x] Add all 7 tests to `tests/test_catalog_mvp.py`.
- [x] Confirm exact and case-insensitive matching work through the database
      query.
- [x] Confirm "Acme Labs" is excluded by `brand=Acme` and `brand=Acm` matches
      nothing.
- [x] Confirm trimmed, empty, and whitespace-only brand values behave as
      specified.
- [x] Confirm `brand` combines with `key_word` and `catalog_id`.
- [x] Confirm `total` reflects the filter even when `limit` truncates the page.
- [x] Confirm a 256-character `brand` returns `422`.
- [x] Keep existing tests untouched.

Done when: catalog suite collects **46** tests and the full suite is **225
passed** (218 + 7).

## Phase 4.3: docs sync and full verification

Files:

- [x] `docs/testing.md`: set suite total to **225**, catalog heading to **46**
      tests with the 7 new rows, and update the expected pytest output to
      `225 passed`.
- [x] `docs/payments-todo.md` / `docs/payments-overview.md`: update current
      suite counts from 218 to 225.
- [x] `docs/catalog-search-phase4-todo.md`: tick the checkboxes/status/roll-up
      after the rest of the phase is done.
- [x] `docs/catalog-search-todo.md`: tick the Phase 4 checklist after the other
      tasks are done.
- [x] Do not add manual `curl` examples yet; Phase 8 owns the full manual
      walkthrough for `brand` and the other query params.

Commands:

```bash
uv run pytest tests/test_catalog_mvp.py -q
uv run pytest -q
uv run ruff check app tests migrations
uv run ruff format --check app tests migrations
uv run alembic check
```

Done when:

- catalog suite: **46 passed**
- full suite: **225 passed**
- `ruff check` and `ruff format --check` clean
- `alembic check` reports no new upgrade operations
- no migration or model change was added

## Roll-up checklist

- [x] 4.1 `brand` param wired end-to-end with trimmed case-insensitive equality
      filter on page and count
- [x] 4.2 7 brand filter tests added
- [x] 4.3 docs counts updated, Phase 4 checkboxes ticked, verification clean

## Handoff to Phase 5

Phase 5 adds `min_price` and `max_price` using the minimum variant price.
Those price predicates append to the same shared `criteria` list and therefore
compose with the Phase 4 `brand` equality filter by AND with no changes to the
brand code.
