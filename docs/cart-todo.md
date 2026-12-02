# Cart Todo

Phase one is implemented: one persistent cart per user, backed by Postgres, priced live from the catalog, and bound to at most one catalog.

Cart is pre-checkout intent. It does not reserve stock; checkout lives in [`orders-todo.md`](orders-todo.md).

## Status

| Piece | State |
| --- | --- |
| `Cart` / `CartItem` models | Done |
| Alembic migrations `ebc621a337d9`, `1eaef2e0039f` | Done |
| Request/response schemas | Done |
| `CartRepository` / `CartService` | Done |
| Single-catalog binding | Done |
| Routes mounted in `app/main.py` | Done |
| Happy-path tests (`tests/test_cart_mvp.py`, 22) | Done |
| Advisory inventory availability check | Done |
| Docs | Done |

See [`sessions-and-concurrency.md`](sessions-and-concurrency.md) for the session, transaction, and race reasoning behind the implementation.

## Scope

In scope:

- `carts` and `cart_items` tables.
- One active cart per user.
- Read cart, add item, change quantity, remove item.
- Live pricing and totals from `product_variants`.
- An advisory inventory availability check on add and update.
- Authenticated routes using `get_current_user`.
- Happy-path and access tests.

Out of scope:

- Guest carts and merge-on-login.
- Multiple carts, saved carts, and wishlists.
- Price snapshots and price-change notices.
- Cart-side reservations; checkout reserves instead.
- Multiple carts per user or per catalog.
- Redis or client-side cart storage.
- Idempotency keys for retried `POST` requests.
- Multi-currency carts and currency conversion.

## Data model

```sql
carts (
  id uuid pk,
  user_id uuid not null unique references users(id) on delete cascade,
  catalog_id uuid null references catalogs(id) on delete restrict,
  created_at timestamptz not null,
  updated_at timestamptz not null
)

cart_items (
  id uuid pk,
  cart_id uuid not null references carts(id) on delete cascade,
  variant_id uuid not null references product_variants(id) on delete cascade,
  quantity int not null check (quantity > 0),
  created_at timestamptz not null,
  updated_at timestamptz not null,
  unique (cart_id, variant_id)
)
```

Rules:

- One cart per user; `unique(user_id)`.
- `catalog_id` is `NULL` while the cart is empty. The first add binds it to `variant.product.catalog_id`; the invariant is `no items <=> catalog_id IS NULL`.
- The same variant added twice increments quantity instead of creating a second row; `unique(cart_id, variant_id)` is the conflict target.
- The cart is created lazily on the first `GET`, `POST`, or `PATCH`; `DELETE` never creates one.
- Do not store unit price, line total, or cart total; compute them from the catalog.
- Store `variant_id`, never `product_id`; the product is reached through the variant.
- `cart_id` and `variant_id` cascade on delete.

## API surface

All routes require a bearer token and live under `/api/v1/cart`.

| Method | Path | Purpose | Success |
| --- | --- | --- | --- |
| `GET` | `/api/v1/cart` | Current cart with items, live prices, and totals | `200` |
| `POST` | `/api/v1/cart/items` | Add a variant, or increment its quantity | `200` |
| `PATCH` | `/api/v1/cart/items/{item_id}` | Set an absolute quantity | `200` |
| `DELETE` | `/api/v1/cart/items/{item_id}` | Remove a line | `204` |

Status codes:

| Status | When |
| --- | --- |
| `401` | Missing or invalid token |
| `404` | Variant not found, cart not found, or item not found |
| `409` | Line quantity would exceed `99`, or the variant belongs to another catalog |
| `422` | Invalid `quantity` or payload |

`PATCH` sets an absolute quantity in `1..99` and is idempotent. Use `DELETE` to remove a line; `quantity: 0` is rejected with `422`.

`DELETE` returns `404` when the item does not exist, so a repeated delete is not silently accepted.

## Response shape

Mutations return the full cart, so the client never needs a follow-up `GET`.

```json
{
  "id": "0f2c1d5e-2a3b-4c5d-8e9f-1a2b3c4d5e6f",
  "catalog_id": "e842711a-3614-42de-87db-d3bde1dac959",
  "items": [
    {
      "id": "7f6e5d4c-3b2a-4190-8877-665544332211",
      "quantity": 2,
      "line_total": "39.98",
      "variant": {
        "id": "9a8b7c6d-5e4f-4321-9876-543210fedcba",
        "sku": "TEE-BLK-S",
        "name": "Black / Small",
        "price": "19.99",
        "currency": "USD",
        "attributes": {"color": "black", "size": "S"},
        "product": {
          "id": "1b2c3d4e-5f60-4718-9a2b-3c4d5e6f7081",
          "slug": "classic-tee",
          "name": "Classic Tee"
        }
      }
    }
  ],
  "total_quantity": 2,
  "subtotal": "39.98",
  "currency": "USD"
}
```

Empty cart:

```json
{
  "id": "0f2c1d5e-2a3b-4c5d-8e9f-1a2b3c4d5e6f",
  "catalog_id": null,
  "items": [],
  "total_quantity": 0,
  "subtotal": "0.00",
  "currency": null
}
```

Notes:

- `price`, `line_total`, and `subtotal` are computed at read time from `product_variants`.
- `variant.attributes` is variant data; `variant.product` supplies only `id`, `slug`, and `name`.
- `total_quantity` is the sum of quantities, not the number of lines.
- `catalog_id` is `null` while the cart is empty; every line shares the bound catalog.
- `currency` is `null` on an empty cart and the bound catalog's currency otherwise.

## Business rules

- The client sends only `variant_id` and `quantity`; never prices or totals.
- `POST` adds to an existing line (`quantity += request`) and is therefore not idempotent. `PATCH` is an absolute set and is idempotent.
- A line cannot exceed `99` units; the cap is enforced inside the atomic `UPDATE ... WHERE quantity + n <= 99`.
- Only variants whose product is `active` can be added. Draft and archived products return `404`.
- Existing lines remain visible if a product is later archived; they can still be updated or removed.
- A cart is single-catalog. The first add binds `catalog_id` to `variant.product.catalog_id`; a later add from another catalog returns `409`.
- Binding compares catalog ids, not currencies: two catalogs that share a currency still conflict.
- Removing the last line or checking out resets `catalog_id` to `NULL`, so an empty cart can start in another catalog.
- Phase one is single-currency. The cart reports the catalog's currency and performs no conversion; checkout rejects a cart that mixes catalogs or currencies. Multi-currency is deferred.
- Availability is advisory. A tracked line cannot exceed `available = on_hand - reserved`; a variant with no inventory row is untracked and unlimited. Checkout revalidates and is authoritative.
- `add_item` checks the resulting line quantity (`existing + request`); `update_item` checks the absolute target quantity.
- The cart never reserves stock.
- Totals are calculated in `CartService`/the response schema, not on the ORM models.

## Implementation notes

- `CartRepository.get_cart_by_user` eager-loads items → variant → product and uses `populate_existing=True`, so a response built after a Core update is not stale.
- `CartRepository.increment_item` is an atomic SQL delta: `SET quantity = quantity + n WHERE ... AND quantity + n <= 99`.
- `CartRepository.set_item_quantity` is an absolute `SET quantity = n`, scoped by `cart_id` and `item_id`.
- `CartRepository.delete_item` is a bulk `DELETE` and reports matching rows via `rowcount`.
- `CartRepository.bind_catalog` is a compare-and-set: `UPDATE carts SET catalog_id = :cid WHERE id = :id AND (catalog_id IS NULL OR catalog_id = :cid)`. `rowcount == 0` means the cart belongs to another catalog.
- `CartRepository.reset_catalog_if_empty` clears the binding when the last line is deleted; `clear_items` does the same during checkout.
- `CartService.add_item` binds first, then inserts; on the unique-pair race it rolls back, re-binds, and retries as an atomic increment.
- `CartService.add_item` and `update_item` call `InventoryRepository.get_available`; `None` means untracked and is allowed, while a tracked `available` below the target returns `409`.
- `CartService.create_cart` handles the `unique(user_id)` race by re-reading the winning cart.

## Tests

`tests/test_cart_mvp.py` covers:

- `401` on all routes without a token.
- Empty cart creation, stable cart id, and one row per user.
- Add, increment, multiple lines, live prices, totals, and single currency.
- Unknown variant, draft-product variant, and schema/cap bounds.
- Absolute `PATCH`, idempotent repeat, missing item, and missing cart.
- `DELETE`, totals after removal, repeated delete, and missing cart.
- Cross-user isolation for update and delete.
- Catalog binding: first-add bind, cross-catalog `409`, same-currency/different-catalog `409`, reset on last delete, keep on partial delete, and re-bind after the cart empties.

`tests/test_inventory_integration.py` (16) covers the advisory stock checks: untracked add, over-stock add and update, and existing-line-plus-delta, alongside checkout and lifecycle coverage.

See [`testing.md`](testing.md) for the suite details.

## Tasks

- [x] Add `Cart` and `CartItem` models.
- [x] Add the Alembic migration.
- [x] Add request/response schemas, including computed totals.
- [x] Add `CartRepository` with cart lookup, item lookup, increment, set, delete, and insert.
- [x] Add `CartService` with ownership, quantity, and currency rules.
- [x] Add the routes and mount the router in `app/main.py`.
- [x] Add nullable `carts.catalog_id` with FK, index, and a migration that backfills single-catalog carts.
- [x] Bind the cart on first add, reject cross-catalog adds, and reset when the cart empties.
- [x] Add happy-path tests: read empty cart, add item, increment, set quantity, delete, `401` without a token.
- [x] Add catalog-binding tests: bind, conflict, same-currency conflict, and reset.
- [x] Add the advisory inventory availability check to add and update.
- [x] Add inventory availability integration tests.
- [x] Document the routes in `docs/testing.md` and this file.

## Decisions settled

- Single currency in phase one; currency comes from the catalog, is never converted, and multi-currency is deferred.
- Bind the cart to a catalog at first add, by catalog id rather than currency, and reject cross-catalog adds with `409`.
- Reset the binding whenever the cart becomes empty so an empty cart is not locked to a store.
- Create the cart lazily on the first request.
- Maximum quantity per line is `99`.
- Only active-product variants are addable; existing archived lines stay visible.
- `PATCH` uses an absolute quantity and does not remove lines; `DELETE` removes.
- Items are addressed by `item_id` in the URL.

## Outstanding features

### Clear cart (`DELETE /api/v1/cart`)

Phase one has no whole-cart clear; clients remove lines one at a time with `DELETE /api/v1/cart/items/{item_id}`.

Proposed contract:

| Item | Value |
| --- | --- |
| Method and path | `DELETE /api/v1/cart` |
| Auth | Bearer token; same `get_current_user` dependency |
| Effect | Delete every `cart_items` row for the user's cart; keep the `carts` row |
| Success | `204 No Content` |
| No cart | Decide between `204` (idempotent no-op) and `404 "Cart not found"` (matches per-item `DELETE`) |
| Side effects | Never creates a cart; totals become empty on the next `GET` |

`CartRepository.clear_items(cart_id)` already exists for checkout, is a bulk delete, and resets `carts.catalog_id`; the route and service method are still missing.

Implementation sketch:

- Expose `CartRepository.clear_items(cart_id)` through a `CartService.clear_cart(user_id)` that reads the cart without creating it, returns `False`/`404` per the chosen no-cart rule, and commits.
- Add the route returning `status.HTTP_204_NO_CONTENT`.
- Tests: `401` without a token; `204` with lines and an empty cart afterwards; repeat call behavior; another user's cart untouched.

## Deferred

- Guest carts and merge-on-login.
- Multiple or saved carts.
- Price snapshots and price-change notices.
- Cart-side reservations and reservation expiry; checkout reserves instead.
- Cart-to-order conversion.
- `Idempotency-Key` support for retried `POST` requests.
- Multi-currency and conversion.
- Atomic upsert (`ON CONFLICT DO UPDATE`) replacing the insert/retry branch.

## Dependencies

- Catalog: `ProductVariant` for price and attributes; `Product` for status and name/slug; `Catalog` for the single pricing currency.
- Auth: `get_current_user` for ownership.
- Inventory: `InventoryRepository.get_available` for the advisory availability check; checkout reserves.
- Orders: checkout consumes the cart; see [`orders-todo.md`](orders-todo.md).
