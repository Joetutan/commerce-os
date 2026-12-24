# Catalog Search Todo

Search, filtering, and sorting for the **public product list**, including the
required `brand` product field it depends on. Phases 0–7 are implemented; Phase 8
completes the documentation and manual walkthrough.

The list endpoint is `GET /api/v1/catalog/products`, which returns active
products with `limit`/`offset` and the query parameters below, ordered by
`Product.name, Product.id` unless `sort` requests another order. Phase 1 added
the required `brand` field across the model, migration, admin create/update, and
product response.

For the domain overview, see [`catalog-todo.md`](catalog-todo.md). For the stock
rules reused here, see [`inventory-todo.md`](inventory-todo.md).

## Scope

In: a required `brand` field on products, `key_word` search, `brand` filter,
`min_price` / `max_price`, `available`, `catalog_id` scoping, and `sort`
(`name`, `newest`, `price_asc`, `price_desc`).

Out: full-text ranking, faceting, media, multi-currency, `pg_trgm`/GIN indexes,
brand as a separate table, brand on cart/order snapshots, and variant JSONB
attribute filters (deferred to [Future improvements](#future-improvements)).

One migration was added (`products.brand`). No index changes.

## Query surface

`GET /api/v1/catalog/products`

| Param | Type | Default | Meaning |
| --- | --- | --- | --- |
| `key_word` | `str`, max 200 | none | Case-insensitive substring search |
| `brand` | `str`, max 255 | none | Case-insensitive exact brand match |
| `catalog_id` | `UUID` | none | Restrict to one catalog |
| `min_price` | `Decimal >= 0` | none | Lower bound on the product's price |
| `max_price` | `Decimal >= 0` | none | Upper bound on the product's price |
| `available` | `bool` | none | `true` = buyable now, `false` = nothing buyable |
| `sort` | `ProductSort` | `name` | `name`, `newest`, `price_asc`, `price_desc` |
| `limit` / `offset` | `int` | `20` / `0` | Unchanged |

Invalid `sort`, a non-UUID `catalog_id`, a negative price, or an overlong
`key_word`/`brand` returns `422` through normal FastAPI validation. An
invalid `sort` matches the existing `?status=foo` behavior.

Each param was added end-to-end in its own phase (see [Phases](#phases)); the
full table is the implemented surface.

## Semantics

### Brand field

`brand` is a required string on every product:

- `products.brand`: `String(255)`, `NOT NULL`.
- `ProductCreate.brand`: required, `Field(min_length=1, max_length=255)`, trimmed.
- `ProductUpdate.brand`: optional; an explicit `null` is rejected with `422`
  instead of reaching the database (the general null-update gap is documented in
  [`catalog-todo.md`](catalog-todo.md)).
- `ProductResponse.brand: str`, exposed on both public and admin responses.
- Admin create forwards `brand` explicitly. Admin update needs no service change:
  it uses `model_dump(exclude_unset=True)` + `setattr`.

Migration: add the column nullable, backfill existing rows with `'Unbranded'`,
then set `NOT NULL` with no server default. Downgrade drops the column. The
backfill placeholder is open question 1.

### Catalog scoping

`catalog_id` filters `Product.catalog_id`. A catalog owns exactly one currency
and variants inherit it, so scoping to a catalog is also what makes price
filtering unambiguous. There is deliberately **no `currency` param**: catalogs
are locked to their location currency, and multi-currency catalogs are not a
supported direction.

### Search

`key_word` is trimmed; an empty value means no filter. A product matches
when the term appears in any of:

- `products.name`
- `products.slug`
- `products.description`
- `products.brand`
- a variant's `sku` or `name`

Matching is `ILIKE '%term%'`, so it is case-insensitive and not word-boundary
aware. `\`, `%`, and `_` in the input are escaped so a literal `%` searches for
`%` instead of matching everything. There is no ranking: matches keep the
requested sort order.

### Brand filter

`brand` is trimmed; an empty value means no filter. It matches the whole brand
exactly but case-insensitively:

```sql
lower(products.brand) = lower(:brand)
```

No wildcard escaping is needed because this is equality, not `ILIKE`. `brand` is
independent of `key_word`: `?key_word=tee&brand=Acme` requires both.

### Price

A product has no price column, so its price is `MIN(variant.price)` — the "from"
price a storefront shows. `min_price` / `max_price` compare against that
aggregate.

- Products with zero variants have no price and are excluded when a bound is set.
- `min_price > max_price` returns an empty page rather than `422`.
- This can exclude a product that does have an in-range variant. The alternative
  ("exists a variant in range") is more buyable-accurate but makes the displayed
  from-price fall outside the filter. Chosen: `MIN`.

### Availability

Reuse the cart's rule. A variant is sellable when:

- it has **no** `inventory` row (untracked = unlimited), or
- `on_hand - reserved > 0`.

A product is available when **at least one** variant is sellable.
`available=false` is the negation, which also catches variant-less products.

This is a list filter only. It is separate from the public per-SKU
availability read implemented in
[`public-availability-todo.md`](public-availability-todo.md) (also referenced
from [`inventory-todo.md`](inventory-todo.md)); it exposes no counts and no
per-variant state.

### Sorting

| `sort` | Order |
| --- | --- |
| `name` | `products.name, products.id` (today's order) |
| `newest` | `products.created_at DESC, products.id DESC` |
| `price_asc` | min price `ASC NULLS LAST, products.name, products.id` |
| `price_desc` | min price `DESC NULLS LAST, products.name, products.id` |

`products.id` is always the final tiebreak so paging is deterministic.
`NULLS LAST` must be explicit on `price_desc`; Postgres defaults to
`NULLS FIRST` for `DESC`.

### Pagination

Filters apply to both the page query and the count, so `total` is the filtered
count.

## SQL shape

Keep the page query join-free so `LIMIT` and `COUNT` stay correct. Use
correlated subqueries:

```sql
-- product price
(SELECT min(v.price)
   FROM product_variants v
  WHERE v.product_id = products.id)

-- any sellable variant
EXISTS (SELECT 1
          FROM product_variants v
          LEFT JOIN inventory i ON i.variant_id = v.id
         WHERE v.product_id = products.id
           AND (i.variant_id IS NULL OR i.on_hand - i.reserved > 0))

-- search over variants
EXISTS (SELECT 1
          FROM product_variants v
         WHERE v.product_id = products.id
           AND (v.sku ILIKE :pattern ESCAPE '\'
             OR v.name ILIKE :pattern ESCAPE '\'))
```

Then:

```sql
SELECT products.*
  FROM products
 WHERE products.status = 'active'
   AND <filters>
 ORDER BY <sort>
 LIMIT :limit OFFSET :offset;
```

The count is `SELECT count(*) FROM products WHERE <same filters>`. Search and
brand filtering are plain predicates on `products` (no join), for example
`lower(products.brand) = lower(:brand)`.

## Files

| File | Change |
| --- | --- |
| `app/models/catalog_model.py` | `ProductSort` enum next to `ProductStatus`; `Product.brand` column |
| new `migrations/versions/*.py` | Add `products.brand`, backfill, set `NOT NULL`; downgrade drops it |
| `app/schemas/catalog_schema.py` | `brand` on `ProductCreate`, `ProductUpdate`, `ProductResponse` |
| `app/repository/catalog_admin_repository.py` | `create_product` accepts and persists `brand` |
| `app/service/catalog_admin_service.py` | `create_product` forwards `brand` |
| `app/repository/catalog_repository.py` | Optional filter/sort params on `get_active_products`; shared `criteria` for page and count; `_min_price_subquery`, `_available_variant_exists`, and `_sort_order_by` |
| `app/service/catalog_service.py` | Pass the options through |
| `app/api/routes/catalog_routes.py` | Query parameters |
| `tests/test_catalog_mvp.py` | Brand in helpers/expected JSON; inventory helper; per-phase tests |
| `tests/test_catalog_admin.py` | Brand in the create payload and round-trip coverage |
| `tests/test_cart_mvp.py`, `tests/test_order_mvp.py`, `tests/test_inventory_admin.py`, `tests/test_inventory_integration.py`, `tests/test_payment_webhook.py` | Direct `Product(...)` constructors gain `brand` |
| `docs/catalog-todo.md`, `docs/testing.md`, `docs/manual-test-data.md`, `docs/inventory-todo.md`, `README.md` | Behavior, counts, examples, cross-links |

Apart from `brand` in Phase 1 (which updates the exact-JSON assertion in
`tests/test_catalog_mvp.py` once), `ProductResponse` and `PaginatedProducts` stay
unchanged.

## Phases

Each phase ships green on its own: code, tests, and any doc touch-ups in that
phase. Phases are ordered by dependency and priority: the brand field is
foundational, catalog scoping makes price meaningful, then search/filter/sort.

### Phase 0: scaffolding

Detailed breakdown in [`catalog-search-phase0-todo.md`](catalog-search-phase0-todo.md)
(minor phases 0.1–0.3, with code and acceptance per step).

Summary: add `ProductSort` in `app/models/catalog_model.py` and replace the
repository's single active filter with a `criteria` list. No route or service
change, no query params, and no behavior change. Each query param is added
end-to-end (route → service → repository + tests) in its own phase, so the API
never accepts a filter it does not apply.

Acceptance: the full existing catalog suite passes untouched; catalog suite
stays at 16 tests.

### Phase 1: brand field (required)

Detailed breakdown in [`catalog-search-phase1-todo.md`](catalog-search-phase1-todo.md)
(minor phases 1.1–1.4, with code, tests, and acceptance per step).

- [x] Add `Product.brand` (`String(255)`, `NOT NULL`) to the model.
- [x] Add the migration: nullable column, backfill `'Unbranded'`, alter `NOT NULL`,
      no server default; downgrade drops the column.
- [x] Add `brand` to `ProductCreate` (`min_length=1`, `max_length=255`, trimmed),
      `ProductUpdate` (optional, explicit `null` → `422`), and `ProductResponse`
      (`str`).
- [x] Forward `brand` through `CatalogAdminService.create_product` and
      `CatalogAdminRepository.create_product`.
- [x] Update every direct `Product(...)` constructor in tests and the admin
      create payload helper to pass a brand.
- [x] Tests: create without brand → `422`; blank brand → `422`; overlong brand →
      `422`; create echoes brand; update changes brand; explicit `null` on update
      → `422`; public product detail/list includes brand.
- [x] Update `docs/catalog-todo.md`, `docs/manual-test-data.md` sample payloads,
      and `docs/testing.md` counts.

Acceptance: full suite green, `alembic check` clean, every public and admin
product response includes `brand`.

### Phase 2: catalog scoping

Detailed breakdown in [`catalog-search-phase2-todo.md`](catalog-search-phase2-todo.md)
(minor phases 2.1–2.3, with code, tests, and acceptance per step).

- [x] Add the `catalog_id` query param (`UUID`) to the route and thread it
      through the service and repository.
- [x] Filter `Product.catalog_id == catalog_id` when the param is present.
- [x] Apply the filter to both the page and the count.
- [x] Tests: only the requested catalog's products are returned; a second
      catalog's products are excluded; `total` reflects the filter; combining
      with `limit`/`offset` pages the filtered set; an unknown catalog id
      returns an empty page (see open question 2).

Acceptance: price filters in later phases can be reasoned about per currency.

### Phase 3: search

Detailed breakdown in [`catalog-search-phase3-todo.md`](catalog-search-phase3-todo.md)
(minor phases 3.1–3.3, with code, tests, and acceptance per step).

- [x] Add the `key_word` query param (`max_length=200`) to the route and
      thread it through the service and repository.
- [x] Add an `_escape_like(term)` helper for `\`, `%`, `_`.
- [x] Build the product-field predicate: name, slug, brand,
      `coalesce(description, '')`.
- [x] Build the variant `EXISTS` predicate for `sku` and `name`.
- [x] Trim `key_word`; treat empty as no filter; cap at 200 chars at the route.
- [x] Tests: match by name; match by slug; match by brand; match by description;
      match by variant SKU; match by variant name; case-insensitivity; a literal
      `%` and `_` do not act as wildcards; trimming and empty input; inactive
      products stay hidden; no match returns an empty page; `total` reflects
      the search; overlong `key_word` returns `422`.

### Phase 4: brand filter

Detailed breakdown in [`catalog-search-phase4-todo.md`](catalog-search-phase4-todo.md)
(minor phases 4.1–4.3, with code, tests, and acceptance per step).

- [x] Add the `brand` query param (`max_length=255`) to the route and thread it
      through the service and repository.
- [x] Trim `brand`; treat empty as no filter.
- [x] Filter `func.lower(Product.brand) == brand.lower()` on both page and count.
- [x] Tests: exact match; case-insensitive match; partial brand does not match;
      empty `brand` is ignored; combined with `key_word` and `catalog_id`; `total`
      reflects the filter; overlong `brand` returns `422`.

### Phase 5: price filter

Detailed breakdown in [`catalog-search-phase5-todo.md`](catalog-search-phase5-todo.md)
(minor phases 5.1–5.3, with code, tests, and acceptance per step).

- [x] Add the `min_price` and `max_price` query params (`Decimal >= 0`) to the
      route and thread them through the service and repository.
- [x] Add a reusable `MIN(variant.price)` scalar subquery.
- [x] Apply `min_price` and `max_price` bounds against it.
- [x] Exclude variant-less products when either bound is set.
- [x] Tests: `min_price` alone; `max_price` alone; a range; a multi-variant
      product filters on its cheapest variant; a variant-less product is
      excluded; `min_price > max_price` returns empty; `total` reflects the
      filter; negative price returns `422`.

### Phase 6: availability filter

Detailed breakdown in [`catalog-search-phase6-todo.md`](catalog-search-phase6-todo.md)
(minor phases 6.1–6.3, with code, tests, and acceptance per step).

- [x] Add the `available` query param (`bool`) to the route and thread it
      through the service and repository.
- [x] Add the sellable-variant `EXISTS` (left join `inventory`, untracked counts
      as sellable).
- [x] `available=true` requires the `EXISTS`; `available=false` negates it.
- [x] Tests: `true` includes an untracked variant; `true` includes an in-stock
      tracked variant; `true` excludes a fully reserved variant; `false` returns
      only the sold-out product; a variant-less product is unavailable; `total`
      reflects the filter; invalid `available` returns `422`.

### Phase 7: sorting

Detailed breakdown in [`catalog-search-phase7-todo.md`](catalog-search-phase7-todo.md)
(minor phases 7.1–7.3, with code, tests, and acceptance per step).

- [x] Add the `sort` query param (`ProductSort`, default `name`) to the route and
      thread it through the service and repository.
- [x] Add the sort mapping, including the min-price subquery for the price modes.
- [x] Use explicit `NULLS LAST` on both price directions.
- [x] Append `products.id` as the final tiebreak in every mode.
- [x] Tests: `newest` ordering (set `created_at` explicitly); `price_asc`;
      `price_desc`; a variant-less product sorts last in both price modes;
      `name` remains the default; `sort` combines with filters; invalid `sort`
      returns `422`.

`func.now()` is the transaction timestamp, so `newest` tests must set
`created_at` explicitly or same-transaction rows will tie.

### Phase 8: docs and manual walkthrough

- [x] Update [`catalog-todo.md`](catalog-todo.md): describe the query surface and
      brand field; close the "filter by currency or price range" follow-up.
- [x] Update [`testing.md`](testing.md): catalog table and suite totals.
- [x] Update [`manual-test-data.md`](manual-test-data.md): `curl` examples for
      search, brand, price, availability, catalog scoping, and each sort.
- [x] Note in [`inventory-todo.md`](inventory-todo.md) that `available` is a list
      filter, not the public availability read.
- [x] Update the `README.md` catalog pointer.

## Future improvements

### Variant attribute filters

Deferred from the optional phase 9 sketch; not committed. Sketch only, so the
shape can be decided later.

- `?attr=color:black` (repeatable) or `?attr[color]=black`.
- JSONB containment: `product_variants.attributes @> '{"color": "black"}'`,
  combined with a variant `EXISTS`.
- Open: whether multiple `attr` params are AND or OR, and whether the filter
  requires the same variant to match all pairs or just any variant per pair.
- Needs a GIN index on `attributes` if it grows.

## Decisions

| ID | Decision | Choice |
| --- | --- | --- |
| D1 | Searchable fields | Product name/slug/description/brand; variant SKU/name |
| D2 | Search matching | `ILIKE` substring, wildcards escaped, no ranking |
| D3 | Price basis | `MIN(variant.price)` |
| D4 | Availability | At least one sellable variant; untracked counts as sellable |
| D5 | Default sort | `name`, with `id` as the final tiebreak everywhere |
| D6 | Response | No `min_price` / `in_stock`; `brand` is added in Phase 1 |
| D7 | Currency | No `currency` param; catalogs are single-currency; `catalog_id` scopes |
| D8 | Indexing | None now; `pg_trgm` deferred |
| D9 | Migration | One migration: `products.brand` (add, backfill, `NOT NULL`) |
| D10 | Brand storage | Required `String(255) NOT NULL` on `Product`; not a separate table |
| D11 | Brand filter | `?brand=` exact, case-insensitive, trimmed; `key_word` also matches brand substring |
| D12 | Brand backfill | Existing rows get `'Unbranded'` (see open question 1) |

## Open questions

1. **Brand backfill** — `'Unbranded'` (current plan), another placeholder, or
   manual cleanup of existing dev rows before setting `NOT NULL`.
2. **Unknown `catalog_id`** — `200` with an empty page (filter-style, consistent
   with `key_word`) or `404` (resource-style). Current plan: empty page.
3. **`min_price > max_price`** — empty page (current plan) or `422` as a
   contradictory request.
4. **JSONB attribute filters** — deferred to
   [Future improvements](#future-improvements); revisit parameter shape and
   AND/OR semantics before committing.
5. **Search ranking** — out of scope now; revisit if substring search proves too
   blunt.

## Tests

Search/filter/sort coverage lives in `tests/test_catalog_mvp.py`. Add a
`_set_stock(db_session, variant, on_hand, reserved)` helper; the existing
`_create_product` does not create inventory rows.

Phase 1 touches seven test files: `test_catalog_mvp.py` and
`test_catalog_admin.py` helpers/payloads, plus direct `Product(...)`
constructors in `test_cart_mvp.py`, `test_order_mvp.py`,
`test_inventory_admin.py`, `test_inventory_integration.py`, and
`test_payment_webhook.py`.

Roughly 40–45 new tests across the phases. The suite count in
[`testing.md`](testing.md) must be updated in each phase that adds tests.

## Verification

```bash
uv run pytest -q
uv run ruff check app tests migrations
uv run ruff format --check app tests migrations
uv run alembic check
```

## Deferred

- Response fields for price and stock (`min_price`, `in_stock`).
- Brand as a normalized table with its own admin CRUD and FK.
- Brand in cart and order snapshots.
- Full-text search (`tsvector`) and relevance ranking.
- `pg_trgm` + GIN index for substring search at scale.
- Faceted counts and filter metadata.
- Variant JSONB attribute filtering (see [Future improvements](#future-improvements)).
- Search analytics and zero-result logging.
