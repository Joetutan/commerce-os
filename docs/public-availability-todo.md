# Public Availability Read Todo

Implemented plan for the public availability read from
[`inventory-todo.md`](inventory-todo.md). All phases and checklists below are
complete.

The endpoint gives a storefront one cheap, unauthenticated way to ask whether
a single active SKU is currently sellable. It is a separate read, not a field
on the catalog product/variant responses and not the existing public
`available` product-list filter.

For the stock model and rules, see [`inventory-todo.md`](inventory-todo.md).
For the public product list filter, see Phase 6 and Phase 8 of
[`catalog-search-todo.md`](catalog-search-todo.md) and the walkthrough in
[`manual-test-data.md`](manual-test-data.md).

## Goal

After this work:

- `GET /api/v1/catalog/variant/{sku}/availability` is a public,
  unauthenticated read.
- It resolves the SKU only through an **active** product. Unknown SKUs and
  variants of draft or archived products return `404` with the same detail.
- A tracked variant returns `available = on_hand - reserved` and
  `in_stock = available > 0`.
- An untracked variant (no `inventory` row) returns `available: null` and
  `in_stock: true`. The read does not create an inventory row.
- The response is exactly `sku`, `available`, and `in_stock`. It exposes no
  `on_hand`, `reserved`, `variant_id`, product metadata, or admin state.
- Every response is computed from current committed stock and never reserves,
  releases, or consumes stock.
- Existing catalog product/variant responses, the public product-list
  `available` filter, the admin inventory API, carts, checkout, orders,
  models, and migrations remain unchanged.
- Catalog suite grows from **69** to **77** tests; full suite from **248** to
  **256**.

## Non-goals

- Changing `GET /api/v1/catalog/products?available=true|false`.
- Adding stock fields to `ProductResponse`, `VariantResponse`, or any existing
  catalog response.
- Changing `InventoryResponse` or any admin inventory route, schema, service,
  or repository behavior.
- Exposing a public inventory list, per-product variant availability list, or
  batch lookup.
- Public stock writes, reservations, backorders, restock notifications, stock
  ledgers, or multi-warehouse allocation.
- Changing cart availability checks, checkout reservation, order cancel
  release, or fulfill consumption.
- Changing the inventory model or database constraints.
- Adding a migration or index; current Alembic head stays
  `1f6bd5e8f91d`.
- Changing public SKU lookup normalization; use the same exact SKU lookup as
  `GET /api/v1/catalog/variant/{sku}`.
- Caching, ETags, rate limiting, or conditional requests.
- Manual walkthrough updates before implementation; Phase 1.3 owns those.

## Endpoint contract

### Path

```http
GET /api/v1/catalog/variant/{sku}/availability
```

Chosen over the sketch's `GET /api/v1/catalog/variants/{sku}/availability`
and `GET /api/v1/inventory/{sku}` options:

- It stays in the public catalog namespace beside the existing singular
  `/api/v1/catalog/variant/{sku}` route.
- It keeps availability serving in `CatalogService`/`CatalogRepository` without
  adding a second public inventory router or touching admin inventory routes.
- It keeps the catalog product and variant response schemas unchanged.

No authentication is required. There is no request body and no query parameter.

### Response

Response model: `VariantAvailabilityResponse` (new response-only schema).

```json
{
  "sku": "TEE-BLK-S",
  "available": 8,
  "in_stock": true
}
```

| Field | Type | Meaning |
| --- | --- | --- |
| `sku` | `str` | Stored variant SKU matching the exact path value |
| `available` | `int \| null` | `on_hand - reserved` for a tracked variant; `null` when untracked |
| `in_stock` | `bool` | `true` when untracked or `available > 0`; `false` when tracked with `available == 0` |

Examples:

- Tracked, `on_hand = 10`, `reserved = 2`:
  `{"sku": "TEE-BLK-S", "available": 8, "in_stock": true}`
- Tracked, `on_hand = 5`, `reserved = 5`:
  `{"sku": "TEE-BLK-S", "available": 0, "in_stock": false}`
- Untracked, no `inventory` row:
  `{"sku": "TEE-BLK-S", "available": null, "in_stock": true}`

No other fields are returned. In particular, `on_hand`, `reserved`,
`variant_id`, `product_slug`, and `product_name` stay admin-only.

### Status codes

| Status | When |
| --- | --- |
| `200` | Active variant's product exists and is `active`; tracked or untracked |
| `404` | Unknown SKU, or the variant belongs to a draft or archived product (`{"detail": "Variant not found"}`) |

There is no `401` or `403`: the route has no auth dependency. There is no
`409`: the endpoint is read-only. Unknown path values are not a validation
error; they miss the lookup and return `404`.

## Semantics

- **Active products only.** The lookup joins `ProductVariant` to `Product` and
  filters `Product.status == "active"`. Inactive and unknown SKUs are
  indistinguishable to public callers.
- **Tracked stock is live.** `available = on_hand - reserved` is computed in
  the query, not stored. Existing database constraints keep both counters
  non-negative and `reserved <= on_hand`.
- **Untracked means unlimited.** A missing `inventory` row yields
  `available: null`, and `in_stock` is `true` because the variant is sellable,
  matching cart and checkout behavior.
- **Read-only and advisory.** The read takes no row lock and makes no stock
  change. It is a point-in-time signal; cart checks and checkout reservation
  remain authoritative.
- **Separate from the list filter.** `GET /api/v1/catalog/products` with
  `available=true|false` filters products by whether they have at least one
  sellable variant and returns no stock counts. This endpoint reads one
  specific active variant and returns its availability state.

## Query and data flow

```text
GET /api/v1/catalog/variant/{sku}/availability
  └─ CatalogService.get_variant_availability(sku)
       └─ CatalogRepository.get_variant_availability(sku)
            └─ one SELECT joining variants -> products, left joining inventory
```

Planned SQL shape:

```sql
SELECT v.sku, i.on_hand - i.reserved AS available
  FROM product_variants v
  JOIN products p ON p.id = v.product_id
  LEFT JOIN inventory i ON i.variant_id = v.id
 WHERE v.sku = :sku
   AND p.status = 'active'
```

- One query, no N+1, using the existing unique SKU lookup.
- The left join returns `NULL` for an untracked variant, which maps to
  `available: null`.
- A `None` row from the repository becomes `404 "Variant not found"` in the
  service.
- `in_stock` is derived in the service:
  `available is None or available > 0`.

## Planned file changes

| File | Planned change |
| --- | --- |
| `app/schemas/catalog_schema.py` | Add `VariantAvailabilityResponse`; leave existing schemas untouched |
| `app/repository/catalog_repository.py` | Add `get_variant_availability(sku)` with the active-only outer-join query |
| `app/service/catalog_service.py` | Add `get_variant_availability(sku)` with `404` handling and `in_stock` derivation |
| `app/api/routes/catalog_routes.py` | Add the public `/variant/{sku}/availability` route |
| `tests/test_catalog_mvp.py` | Add 8 collected tests using existing helpers |
| `docs/testing.md` | After implementation: catalog heading to 77, total to 256, add test rows |
| `docs/inventory-todo.md` | Link this plan from the deferred item; update status when implemented |
| `docs/manual-test-data.md` | After implementation: add tracked, sold-out, untracked, and inactive examples |
| `docs/catalog-todo.md` | Link this plan from public follow-ups; check it when implemented |
| `README.md` | Link this plan from the inventory roadmap item; check it when implemented |

Unchanged: `app/models/*`, `migrations/*`, `app/schemas/inventory_schema.py`,
`app/repository/inventory_repository.py`, `app/service/inventory_service.py`,
`app/api/routes/inventory_admin_routes.py`, cart/order services, and every
existing catalog schema or route behavior.

## Status

| Minor phase | Scope | State |
| --- | --- | --- |
| 1.1 | Response schema, query, service, and public route | Done |
| 1.2 | Public availability tests | Done |
| 1.3 | Docs sync and full verification | Done |

---

## Phase 1.1: schema, query, service, and public route

### Schema

**File:** `app/schemas/catalog_schema.py`

Add a new response-only model and leave `VariantResponse`, `ProductResponse`,
and the admin inventory schema untouched.

```python
class VariantAvailabilityResponse(BaseModel):
    sku: str
    available: int | None
    in_stock: bool
```

### Repository

**File:** `app/repository/catalog_repository.py`

Add one read method using `ProductVariant`, `Product`, `ProductStatus`, and the
existing `Inventory` model already imported for the list availability filter.
Return `None` when no active-product variant matches.

```python
def get_variant_availability(self, sku: str) -> tuple[str, int | None] | None:
    statement = (
        select(
            ProductVariant.sku,
            (Inventory.on_hand - Inventory.reserved).label("available"),
        )
        .join(Product, Product.id == ProductVariant.product_id)
        .outerjoin(Inventory, Inventory.variant_id == ProductVariant.id)
        .where(
            ProductVariant.sku == sku,
            Product.status == ProductStatus.ACTIVE,
        )
    )
    row = self.db.execute(statement).one_or_none()
    if row is None:
        return None
    return row.sku, row.available
```

### Service

**File:** `app/service/catalog_service.py`

Add `get_variant_availability`, raise the same `404` detail used by the
existing public variant lookup, and derive `in_stock` from the stock state.

```python
def get_variant_availability(self, sku: str) -> VariantAvailabilityResponse:
    row = self.repository.get_variant_availability(sku)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Variant not found",
        )

    stored_sku, available = row
    return VariantAvailabilityResponse(
        sku=stored_sku,
        available=available,
        in_stock=available is None or available > 0,
    )
```

### Route

**File:** `app/api/routes/catalog_routes.py`

Add the public route with no auth dependency and no extra query parameters.

```python
@router.get(
    "/variant/{sku}/availability",
    response_model=VariantAvailabilityResponse,
)
def get_variant_availability(
    sku: str,
    service: Annotated[CatalogService, Depends(get_catalog_service)],
) -> VariantAvailabilityResponse:
    return service.get_variant_availability(sku=sku)
```

Tasks:

- [x] Add `VariantAvailabilityResponse` to `app/schemas/catalog_schema.py`.
- [x] Add `get_variant_availability(sku)` to `CatalogRepository` with the
      active-product filter and inventory outer join.
- [x] Add `CatalogService.get_variant_availability(sku)` with the `404` and
      `in_stock` mapping.
- [x] Add the route to `catalog_routes.py` without `require_admin`.
- [x] Confirm the read creates no `inventory` row and performs no stock write.
- [x] Leave all existing schemas, admin inventory behavior, and list filter
      code unchanged.
- [x] Do not add a model, index, or migration; Alembic head stays
      `1f6bd5e8f91d`.

Done when: the endpoint returns the exact response contract above for active
tracked and untracked variants and returns `404` for unknown or inactive
variants.

## Phase 1.2: tests

**File:** `tests/test_catalog_mvp.py`

Reuse `_create_product` and `_set_stock`; no new models or fixtures are
required. Add one URL helper or build paths from `VARIANT_URL`. Keep all
existing tests untouched.

Test cases (8 collected tests):

1. `test_get_variant_availability_returns_tracked_stock` — tracked variant
   with `on_hand = 10`, `reserved = 2` returns `200` and the exact body
   `{"sku": ..., "available": 8, "in_stock": true}`; assert no admin fields
   are present.
2. `test_get_variant_availability_returns_out_of_stock_at_zero` — tracked
   variant with `on_hand = 0`, `reserved = 0` returns `available: 0` and
   `in_stock: false`.
3. `test_get_variant_availability_counts_reserved_units` — tracked variant
   with `on_hand = 5`, `reserved = 5` returns `available: 0` and
   `in_stock: false`.
4. `test_get_variant_availability_returns_null_for_untracked` — active variant
   without an `inventory` row returns `available: null` and `in_stock: true`;
   confirm the read did not create an inventory row.
5. `test_get_variant_availability_requires_no_auth` — request without an
   `Authorization` header returns `200` (the public route does not return
   `401`).
6. `test_get_variant_availability_unknown_sku_returns_404` — unknown SKU
   returns `404` with `{"detail": "Variant not found"}`.
7. `test_get_variant_availability_hides_inactive_products` — parametrized over
   `ProductStatus.DRAFT` and `ProductStatus.ARCHIVED`; both return the same
   `404` body as an unknown SKU (2 collected cases).

Tasks:

- [x] Add all 8 collected test cases to `tests/test_catalog_mvp.py`.
- [x] Verify tracked `available` is `on_hand - reserved`, including fully
      reserved stock.
- [x] Verify untracked returns `available: null`, `in_stock: true`, and
      creates no inventory row.
- [x] Verify draft and archived product variants return the same `404` as an
      unknown SKU.
- [x] Verify the response contains only `sku`, `available`, and `in_stock`.
- [x] Verify the endpoint works without authentication.
- [x] Keep existing tests untouched and do not add tests to the inventory
      admin/integration suites.

Done when: catalog suite collects **77** tests and the full suite collects
**256** tests (69 + 8 and 248 + 8).

## Phase 1.3: docs sync and full verification

Files:

- [x] `docs/testing.md`: set suite total to **256**, catalog heading to **77**
      tests, add the new table rows for the 8 collected cases, and update the
      expected pytest output after the actual run.
- [x] `docs/payments-todo.md` and `docs/payments-overview.md`: update current
      suite count references from 248 to 256.
- [x] `docs/inventory-todo.md`: mark the public availability read done, update
      its status row, tick its Phase 2 task, and remove it from Deferred only
      after implementation and tests pass.
- [x] `docs/manual-test-data.md`: add `curl` examples for tracked available,
      tracked sold out/fully reserved, untracked, unknown SKU, and inactive
      product variants.
- [x] `docs/catalog-search-todo.md`: keep the `available` filter documented as
      a list filter and update the public read link/wording after
      implementation.
- [x] `docs/catalog-todo.md`: check the public per-SKU availability follow-up
      after implementation.
- [x] `docs/public-availability-todo.md`: tick phases and the roll-up checklist
      after the rest of the work is complete.
- [x] `README.md`: tick/link the roadmap item after implementation.

Commands:

```bash
uv run pytest tests/test_catalog_mvp.py -q
uv run pytest -q
uv run ruff check app tests migrations
uv run ruff format --check app tests migrations
uv run alembic check
```

Done when:

- catalog suite: **77 passed**
- full suite: **256 passed**
- `ruff check` and `ruff format --check` clean
- `alembic check` reports no new upgrade operations
- no model or migration change was added
- `git diff --check` is clean

## Decisions

| ID | Decision | Choice |
| --- | --- | --- |
| D1 | Endpoint path | `GET /api/v1/catalog/variant/{sku}/availability` |
| D2 | Authentication | Public, no auth dependency |
| D3 | Response shape | Exactly `sku`, `available`, `in_stock` |
| D4 | Tracked availability | `available = on_hand - reserved`; never stored |
| D5 | Tracked stock state | `in_stock = available > 0` |
| D6 | Untracked representation | `available: null`, `in_stock: true`; read creates no row |
| D7 | Visibility | Active products only; unknown and inactive both `404` |
| D8 | Relationship to list filter | Separate read; list `available` filter stays unchanged |
| D9 | Query placement | New `CatalogRepository` method with one active-only outer-join query |
| D10 | Schema placement | New `VariantAvailabilityResponse`; existing schemas unchanged |
| D11 | Database changes | None; no model, index, or migration |
| D12 | Tests | 8 collected cases in `test_catalog_mvp.py`; 77 catalog / 256 total |
| D13 | Stock side effects | Read-only advisory snapshot; no reservation or stock write |

## Dependencies

- Catalog: `ProductVariant.sku`, `ProductVariant.product_id`, `Product.status`,
  and `ProductStatus.ACTIVE`.
- Inventory: existing `Inventory` model and `on_hand`/`reserved` columns.
- Public catalog router, service, repository, and schema modules.
- FastAPI response validation and existing test fixtures/helpers.
- No external service, provider, worker, queue, or cache.

## Roll-up checklist

- [x] 1.1 response schema, active-only query, service mapping, and public route
      added
- [x] 1.2 8 public availability tests added
- [x] 1.3 docs counts and links updated, full verification clean
- [x] Existing catalog, cart, order, and admin inventory behavior unchanged
- [x] Public availability read documented as implemented and inventory-todo
      deferred item closed

## Handoff

After this slice, the public catalog exposes both a product-list availability
filter and a per-SKU availability read. Any future mandatory-tracking or
inventory-ledger work remains separate and continues to follow the broader
inventory roadmap in [`inventory-todo.md`](inventory-todo.md); this endpoint
should keep returning `available: null`, `in_stock: true` for untracked
variants until that policy changes.
