# Catalog Search Phase 3 Todo

Detailed breakdown of Phase 3 from [`catalog-search-todo.md`](catalog-search-todo.md).

Phase 3 adds `key_word` substring search to the public product list end-to-end:
route → service → repository + tests. No other query param, response field,
migration, or database change is included.

All minor phases are implemented; the checklists below are complete.

## Goal

After Phase 3:

- `GET /api/v1/catalog/products` accepts an optional `key_word` query param
  (`str`, max 200 characters at the route).
- `key_word` is trimmed; whitespace-only or empty means no search filter.
- A product matches when the term appears case-insensitively anywhere in any of:
  product `name`, `slug`, `brand`, `description`, or a variant's `sku` or
  `name`.
- Matching is `ILIKE '%term%'` with `\`, `%`, and `_` escaped via
  `ESCAPE '\'`, so literal `%` and `_` do not act as wildcards.
- Search is a filter only: matches keep the default `Product.name,
  Product.id` order, and there is no ranking.
- Inactive products stay hidden, no match returns `200` with an empty page, and
  `total` reflects the search filter. Existing `catalog_id` scoping combines
  with it naturally.
- A `key_word` longer than 200 characters returns `422`; no other validation
  error is added.
- Catalog suite grows from **26** to **39** tests; full suite from **205** to
  **218**.

## Non-goals

- `brand`, `min_price`, `max_price`, `available`, or `sort` query params
  (Phases 4–7).
- Search ranking, stemming, tokenization, typo tolerance, or full-text search.
- `pg_trgm`, GIN, or any index/migration; current head stays `1f6bd5e8f91d`.
- Searching admin product lists or changing detail/variant endpoints.
- Searching variant JSONB attributes (optional Phase 9).
- Response schema changes.
- Manual `curl` walkthrough examples; Phase 8 owns those.

## Status

| Minor phase | Scope | State |
| --- | --- | --- |
| 3.1 | Route, service, and repository `key_word` search | Done |
| 3.2 | Search filter tests | Done |
| 3.3 | Docs sync and full verification | Done |

---

## Phase 3.1: route → service → repository search wiring

### Route

**File:** `app/api/routes/catalog_routes.py`

Add the optional `key_word` param with `max_length=200` and pass it through.
FastAPI returns `422` for a longer value before the handler runs.

```python
@router.get("/products", response_model=PaginatedProducts)
def list_products(
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    catalog_id: Annotated[UUID | None, Query()] = None,
    key_word: Annotated[str | None, Query(max_length=200)] = None,
    service: Annotated[CatalogService, Depends(get_catalog_service)] = ...,
) -> PaginatedProducts:
    return service.list_products(
        limit=limit,
        offset=offset,
        catalog_id=catalog_id,
        key_word=key_word,
    )
```

### Service

**File:** `app/service/catalog_service.py`

Accept `key_word`, trim it, treat the empty result as no filter, then forward it
to the repository alongside `catalog_id`.

```python
    def list_products(
        self,
        limit: int,
        offset: int,
        catalog_id: UUID | None = None,
        key_word: str | None = None,
    ) -> PaginatedProducts:
        if key_word is not None:
            key_word = key_word.strip() or None
        items, total = self.repository.get_active_products(
            limit=limit,
            offset=offset,
            catalog_id=catalog_id,
            key_word=key_word,
        )
```

### Repository

**File:** `app/repository/catalog_repository.py`

Add the `_escape_like` helper and append the product/variant predicate to
`criteria` when `key_word` is present. The same `criteria` list is already used
by both the page query and the count query.

```python
from sqlalchemy import exists, func, or_, select

# ...


def _escape_like(value: str) -> str:
    """Escape characters that are special in a SQL LIKE pattern."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
```

In `get_active_products`:

```python
    def get_active_products(
        self,
        limit: int,
        offset: int,
        catalog_id: UUID | None = None,
        key_word: str | None = None,
    ) -> tuple[list[Product], int]:
        criteria = [Product.status == ProductStatus.ACTIVE]
        if catalog_id is not None:
            criteria.append(Product.catalog_id == catalog_id)
        if key_word:
            pattern = f"%{_escape_like(key_word)}%"
            criteria.append(
                or_(
                    Product.name.ilike(pattern, escape="\\"),
                    Product.slug.ilike(pattern, escape="\\"),
                    Product.brand.ilike(pattern, escape="\\"),
                    func.coalesce(Product.description, "").ilike(
                        pattern, escape="\\"
                    ),
                    exists(
                        select(ProductVariant.id).where(
                            ProductVariant.product_id == Product.id,
                            or_(
                                ProductVariant.sku.ilike(
                                    pattern, escape="\\"
                                ),
                                ProductVariant.name.ilike(
                                    pattern, escape="\\"
                                ),
                            ),
                        )
                    ),
                )
            )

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

Notes:

- `Product.description` is nullable; `coalesce(description, '')` keeps the
  string comparison null-safe.
- The variant check is an `EXISTS` subquery, not a join, so `LIMIT`/`OFFSET`
  and `COUNT` remain one row per product.
- The existing `Product.status == ProductStatus.ACTIVE` criterion is untouched,
  so inactive products cannot match.
- Do not add ordering/ranking for search matches.

Tasks:

- [x] Add `key_word` (`max_length=200`) to the public list route and pass it
      through `CatalogService.list_products`.
- [x] Strip `key_word` in the service; `None`/empty after stripping means no
      filter.
- [x] Add `_escape_like` and append the product/variant `ILIKE` predicate to
      `criteria`.
- [x] Use `escape="\\"` on every `ILIKE` and `coalesce` for description.
- [x] Keep `catalog_id`, pagination, ordering, and response shape unchanged.
- [x] Do not add any other query param or a migration.

Done when: `GET /api/v1/catalog/products?key_word=tee` filters the page and
`total`; omitting the param leaves all existing tests passing unchanged.

## Phase 3.2: search tests

**File:** `tests/test_catalog_mvp.py`

First extend the existing `_create_product` helper with a
`description: str | None = None` parameter and pass it into `Product(...)`, so
description search can be seeded. Then add these 13 tests (keeping the existing
26 untouched):

```python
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
    _create_product(
        db_session, slug="pct-cotton", name="100% Cotton", sku="SKU-1"
    )
    _create_product(
        db_session, slug="underscore-shirt", name="Blue_Shirt", sku="SKU-2"
    )
    _create_product(
        db_session, slug="plain-tee", name="Plain Tee", sku="SKU-3"
    )

    percent_response = client.get(PRODUCTS_URL, params={"key_word": "%"})
    assert percent_response.status_code == 200
    assert [item["slug"] for item in percent_response.json()["items"]] == [
        "pct-cotton"
    ]

    underscore_response = client.get(PRODUCTS_URL, params={"key_word": "_"})
    assert underscore_response.status_code == 200
    assert [item["slug"] for item in underscore_response.json()["items"]] == [
        "underscore-shirt"
    ]


def test_search_trims_and_ignores_empty_key_word(client, db_session) -> None:
    _create_product(
        db_session, slug="classic-tee", name="Classic Tee", sku="SKU-1"
    )
    _create_product(
        db_session, slug="plain-cap", name="Plain Cap", sku="SKU-2"
    )

    trimmed = client.get(PRODUCTS_URL, params={"key_word": "  classic  "})
    assert trimmed.status_code == 200
    assert [item["slug"] for item in trimmed.json()["items"]] == [
        "classic-tee"
    ]

    empty = client.get(PRODUCTS_URL, params={"key_word": "   "})
    assert empty.status_code == 200
    assert [item["slug"] for item in empty.json()["items"]] == [
        "classic-tee",
        "plain-cap",
    ]
    assert empty.json()["total"] == 2


def test_search_keeps_inactive_products_hidden(client, db_session) -> None:
    _create_product(
        db_session, slug="visible-tee", name="Visible Tee", sku="SKU-1"
    )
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
    _create_product(
        db_session, slug="classic-tee", name="Classic Tee", sku="SKU-1"
    )

    response = client.get(PRODUCTS_URL, params={"key_word": "zzz"})

    assert response.status_code == 200
    assert response.json() == {
        "items": [],
        "total": 0,
        "limit": 20,
        "offset": 0,
    }


def test_search_total_reflects_filter(client, db_session) -> None:
    _create_product(
        db_session, slug="classic-tee", name="Classic Tee", sku="SKU-1"
    )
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
```

Tasks:

- [x] Add `description` to `_create_product` and pass it to `Product`.
- [x] Add all 13 tests to `tests/test_catalog_mvp.py`.
- [x] Confirm the wildcard test fails if escaping is removed (literal `%`/`_`
      would otherwise match every product).
- [x] Confirm the empty/trim test proves whitespace-only search applies no
      filter and padded terms still match.
- [x] Confirm inactive products stay hidden for both a matching inactive term
      and a shared active/inactive term.
- [x] Keep existing tests untouched apart from the helper extension.

Done when: catalog suite collects **39** tests and the full suite is **218
passed** (205 + 13).

## Phase 3.3: docs sync and full verification

Files:

- [x] `docs/testing.md`: set suite total to **218**, catalog heading to **39**
      tests with the 13 new rows, and update the expected pytest output to
      `218 passed`.
- [x] `docs/payments-todo.md` / `docs/payments-overview.md`: update current
      suite counts from 205 to 218.
- [x] `docs/catalog-search-phase3-todo.md`: tick the checkboxes/status/roll-up
      after the rest of the phase is done.
- [x] `docs/catalog-search-todo.md`: tick the Phase 3 checklist after the other
      tasks are done.
- [x] Do not add manual `curl` examples yet; Phase 8 owns the full manual
      walkthrough for `key_word` and the other query params.

Commands:

```bash
uv run pytest tests/test_catalog_mvp.py -q
uv run pytest -q
uv run ruff check app tests migrations
uv run ruff format --check app tests migrations
uv run alembic check
```

Done when:

- catalog suite: **39 passed**
- full suite: **218 passed**
- `ruff check` and `ruff format --check` clean
- `alembic check` reports no new upgrade operations
- no migration or model change was added

## Roll-up checklist

- [x] 3.1 `key_word` param wired end-to-end with escaped product/variant search
- [x] 3.2 13 search tests added
- [x] 3.3 docs counts updated, Phase 3 checkboxes ticked, verification clean

## Handoff to Phase 4

Phase 4 adds the exact case-insensitive `brand` query param. `key_word` already
matches `brand` as a substring, while `?brand=` will be an independent exact
filter appended to the same `criteria` list; it does not need to change the
Phase 3 search predicate.
