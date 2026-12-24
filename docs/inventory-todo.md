# Inventory Todo

Phase one is **in progress**. Inventory is the authority for sellable quantity: the catalog says what can be sold, the cart says what a shopper intends to buy, orders are the financial record, and inventory says how many units are available right now.

This design uses **Option B**: one row per variant with `on_hand` and `reserved`. It covers both roadmap items, "Inventory stock levels" and "Inventory reservations", by using the existing order statuses as the reservation lifecycle. It does not add a per-order reservation ledger, background expiry, or multi-warehouse support.

The model, migration, schemas, repository, service, admin routes, admin tests, cart availability check, checkout reservation, order cancel/fulfill integration, and public availability read are in place. The public read is documented in [`public-availability-todo.md`](public-availability-todo.md).

## Status

| Piece | State |
| --- | --- |
| `Inventory` model | Done |
| Alembic migration and backfill (`cd61064ba456`) | Done |
| Request/response schemas | Done |
| `InventoryRepository` | Done |
| `InventoryService` | Done |
| Admin routes (`/api/v1/admin/inventory`) | Done |
| Admin route tests | Done |
| Cart availability check | Done |
| Checkout reservation | Done |
| Order cancel/fulfill integration | Done |
| Cart/checkout/order integration tests | Done |
| Public availability read | Done — [`public-availability-todo.md`](public-availability-todo.md) |
| Docs | This file, [`public-availability-todo.md`](public-availability-todo.md), [`testing.md`](testing.md), [`database-concepts.md`](database-concepts.md) |

See [`sessions-and-concurrency.md`](sessions-and-concurrency.md) for the session and locking rules this design builds on. See [`orders-todo.md`](orders-todo.md) and [`cart-todo.md`](cart-todo.md) for the adjacent domains.

## Why inventory

Without inventory:

- A cart can hold `99` units of a SKU that does not exist.
- Checkout always succeeds for an active product, so two shoppers can buy the last unit.
- Admin has no restock or stock-level view.
- Fulfillment has no pick quantity.

Stock belongs in its own domain because it changes for reasons unrelated to catalog edits or order creation: restock, damage, returns, manual correction, and order reserve/release/consume. Folding it into `products` or `orders` would duplicate that logic and couple unrelated writes.

## Who uses inventory

The codebase has `customer` and `admin` roles; "fulfillment" and "support" are admin responsibilities today.

| User | What they need | Where they touch it |
| --- | --- | --- |
| Shopper | Truthful availability; a clear rejection when stock is gone | Cart `409`; public availability read |
| Catalog / ops admin | See stock per SKU, set on-hand, restock, find low stock | Admin inventory endpoints |
| Fulfillment admin | See reserved vs on-hand; fulfilling consumes stock | Order admin transitions |
| Support admin | Release stock by cancelling stale pending orders | Order cancel |
| System | Reserve at checkout, release on cancel, consume on fulfill | Services/repositories |

## Scope

In scope:

- `inventory` table, one row per variant.
- `on_hand` and `reserved` counters with `available = on_hand - reserved`.
- Admin list/read and absolute/delta stock writes.
- Advisory availability check when adding to or updating a cart line.
- Public per-SKU availability read for active variants.
- Atomic stock reservation during checkout.
- Release on order cancel and consumption on order fulfill.
- Access, happy-path, rollback, and lifecycle tests.
- Documentation.

Out of scope:

- Per-order reservation rows and an append-only inventory ledger.
- Background jobs that expire abandoned reservations.
- Multi-warehouse stock, transfers, and allocations.
- Returns, damage, or shrinkage workflows beyond a stock adjustment.
- Fractional units.
- Multi-currency stock valuation.
- Low-stock alerting and notifications.

## Architecture at a glance

`*` marks the pieces this design adds or changes.

```text
┌──────────────────────────────────────────────────────────────────────────────┐
│                                  HTTP clients                                │
│                       customer (JWT)            admin (JWT)                  │
└───────────────────────────────────┬──────────────────────────────────────────┘
                                    │
┌───────────────────────────────────▼──────────────────────────────────────────┐
│                                    Routers                                   │
│                                                                              │
│  /api/v1/auth   /api/v1/catalog   /api/v1/cart   /api/v1/orders              │
│                 /api/v1/admin/catalog             /api/v1/admin/orders       │
│                 /api/v1/admin/inventory *                                    │
│                                                                              │
│  Dependencies: get_current_user (any role), require_admin (admin only)       │
└───────────────────────────────────┬──────────────────────────────────────────┘
                                    │
┌───────────────────────────────────▼──────────────────────────────────────────┐
│                                   Services                                   │
│                                                                              │
│  AuthService      CatalogService        CartService                          │
│                   CatalogAdminService   └─ availability check *              │
│                   InventoryService *                                         │
│                                                                              │
│  OrderService        ── checkout: reserve *                                  │
│                      └─ cancel: release *                                    │
│  OrderAdminService   ── transition: release / consume *                      │
└───────────────────────────────────┬──────────────────────────────────────────┘
                                    │
┌───────────────────────────────────▼──────────────────────────────────────────┐
│                                 Repositories                                 │
│                                                                              │
│  UserRepository   CatalogRepository  CartRepository    OrderRepository       │
│                   CatalogAdminRepo   OrderAdminRepo                          │
│                                                                              │
│  InventoryRepository *                                                       │
│    ├─ get / list / get_available                                             │
│    ├─ reserve / release / consume                                            │
│    └─ set_on_hand / adjust                                                   │
└───────────────────────────────────┬──────────────────────────────────────────┘
                                    │
┌───────────────────────────────────▼──────────────────────────────────────────┐
│                      SQLAlchemy Session (one per request)                    │
│                    repositories flush · services commit                      │
└───────────────────────────────────┬──────────────────────────────────────────┘
                                    │
┌───────────────────────────────────▼──────────────────────────────────────────┐
│                                  PostgreSQL                                  │
│                                                                              │
│  users       catalogs / products / product_variants / inventory *            │
│  carts / cart_items                    orders / order_items                  │
└──────────────────────────────────────────────────────────────────────────────┘
```

## Data model

```sql
inventory (
  variant_id uuid pk references product_variants(id) on delete cascade,
  on_hand    int not null default 0,
  reserved   int not null default 0,
  created_at timestamptz not null,
  updated_at timestamptz not null,
  check (on_hand >= 0),
  check (reserved >= 0),
  check (reserved <= on_hand)
)
```

Rules:

- One row per variant; the primary key is `variant_id`.
- `on_hand` is physical stock. `reserved` is stock held by `pending` and `confirmed` orders.
- `available = on_hand - reserved` is computed, never stored.
- `reserved <= on_hand` is a database invariant, not only a service check.
- Deleting a variant cascades to its inventory row. Open order items keep their snapshots through the existing `SET NULL` columns.
- Integer units only; no fractional quantities in phase one.

### Relationships

```text
catalogs 1 ─── * products 1 ─── * product_variants 1 ─── 1 inventory
                                        │
                                        │ 1
                        ┌───────────────┴───────────────┐
                        │                               │
                        *                               *
                   cart_items                      order_items
                        │                               │
                        *                               *
                     carts                          orders
```

`order_items.variant_id` is nullable and `ON DELETE SET NULL` because the order is a snapshot. `inventory.variant_id` is a hard `ON DELETE CASCADE` because stock without a variant has no meaning.

Why not store `available` directly:

- It duplicates `on_hand - reserved` and can drift.
- Two counters make the reason for a change explicit: restock changes `on_hand`; order lifecycle changes `reserved`.
- The same pattern as cart totals and order line totals: derive at read time.

## Availability model

```text
on_hand   10   physical units in stock
reserved   2   held by one pending order for 2 units
available  8   sellable right now
```

Counter changes:

| Event | `on_hand` | `reserved` | `available` |
| --- | --- | --- | --- |
| Restock `+5` | `+5` | unchanged | `+5` |
| Checkout `3` | unchanged | `+3` | `-3` |
| Cancel `2` | unchanged | `-2` | `+2` |
| Fulfill `2` | `-2` | `-2` | unchanged |
| Admin sets `on_hand = 12` | set to `12` | unchanged | changes |

```text
                 restock (+)
                     │
                     ▼
              ┌─────────────┐
              │   on_hand   │◄──────────── fulfill (−qty)
              └──────┬──────┘
                     │
                     │ available = on_hand − reserved
                     ▼
              ┌─────────────┐
              │  reserved   │
              └──────┬──────┘
                     │
        checkout (+) │ cancel (−)
                     ▼
             pending / confirmed
```

## Order lifecycle integration

The order state machine already has the right shape. A `pending` or `confirmed` order holds stock; `fulfilled` consumes it; `cancelled` releases it.

```text
                 checkout            confirm             fulfill
  (no stock) ──────────────► pending ────────► confirmed ────────► fulfilled
                              │                  │
                              │ cancel           │ cancel
                              ▼                  ▼
                           cancelled          cancelled

  checkout:  reserved += qty
  confirm:   no change
  fulfill:   on_hand -= qty, reserved -= qty
  cancel:    reserved -= qty
```

| Transition | Inventory effect | Guard |
| --- | --- | --- |
| checkout -> `pending` | `reserved += qty` per line | `on_hand - reserved >= qty` |
| `pending` -> `confirmed` | none | conditional status update |
| `confirmed` -> `fulfilled` | `on_hand -= qty`, `reserved -= qty` | `reserved >= qty` |
| `pending` / `confirmed` -> `cancelled` | `reserved -= qty` | `reserved >= qty` |

The status change and the stock change happen in the same transaction. The conditional status update is the single-winner guard, so a double cancel or double fulfill cannot release or consume twice.

## Checkout flow

Checkout is the only place stock is reserved. The route does not change; `OrderService.checkout` gains one step.

```text
POST /api/v1/orders
  │
  ▼
OrderService.checkout(user)
  │
  ├─ 1. CartRepository.get_cart_for_update()      SELECT ... FOR UPDATE on carts
  ├─ 2. validate: non-empty, active, one catalog and currency
  ├─ 3. for each line, sorted by variant_id:
  │       InventoryRepository.reserve(variant_id, qty)
  │
  │         UPDATE inventory
  │         SET reserved = reserved + qty
  │         WHERE variant_id = :variant_id
  │           AND on_hand - reserved >= qty
  │
  │       rowcount = 0 -> 409 "Insufficient stock for <sku>"
  ├─ 4. OrderRepository.create_order() + items
  ├─ 5. CartRepository.clear_items()
  └─ 6. COMMIT
```

Failure path:

```text
any reserve fails
      │
      ▼
  raise 409
      │
      ▼
  transaction rolls back
      │
      ├─ no order row
      ├─ cart lines intact
      └─ earlier reservations undone
```

Why sort by `variant_id`:

- Two carts that share multiple SKUs can otherwise take row locks in opposite orders and deadlock.
- A stable order makes the lock acquisition deterministic.

Why reserve before inserting the order:

- Fail fast before writing the order rows.
- The whole thing is one transaction, so either order still rolls back cleanly; failing early is simply cheaper and easier to read.

## Cart interaction

The cart checks availability, but does not reserve. A cart is long-lived intent; reserving there would hold stock for abandoned carts.

```text
POST /api/v1/cart/items
  │
  ├─ variant active?
  ├─ inventory row exists?
  │    no  -> allow (untracked)
  │    yes -> available >= requested?
  │             yes -> insert / increment
  │             no  -> 409 "Insufficient stock for <sku>"
  │
  └─ checkout still revalidates and reserves
```

Rules:

- `add_item` checks the resulting line quantity: `existing quantity + request`, or `request` for a new line.
- `update_item` checks the absolute target quantity before the update.
- The check is advisory. Two shoppers can both pass it and race for the last unit; checkout arbitrates.
- The check is skipped when the variant has no inventory row.
- The cart response shape does not change in this slice.

## Admin API

All routes require an admin token and live under `/api/v1/admin/inventory`.

| Method | Path | Purpose | Success |
| --- | --- | --- | --- |
| `GET` | `/api/v1/admin/inventory` | List tracked variants, `limit`/`offset` | `200` |
| `GET` | `/api/v1/admin/inventory/{variant_id}` | One tracked variant | `200` |
| `PATCH` | `/api/v1/admin/inventory/{variant_id}` | Set absolute `on_hand`, upserts | `200` |
| `POST` | `/api/v1/admin/inventory/{variant_id}` | Apply a signed `delta` | `200` |

Request bodies:

```json
{"on_hand": 10}
```

```json
{"delta": 5}
```

Response:

```json
{
  "variant_id": "9a8b7c6d-5e4f-4321-9876-543210fedcba",
  "sku": "TEE-BLK-S",
  "product_slug": "classic-tee",
  "product_name": "Classic Tee",
  "on_hand": 10,
  "reserved": 2,
  "available": 8
}
```

List responses use the existing envelope:

```json
{
  "items": ["..."],
  "total": 3,
  "limit": 20,
  "offset": 0
}
```

Status codes:

| Status | When |
| --- | --- |
| `401` | Missing or invalid token |
| `403` | Non-admin calls an admin route |
| `404` | Unknown variant, or the variant is not tracked |
| `409` | `on_hand < reserved`, or an adjustment would go below zero or below `reserved` |
| `422` | Invalid payload, for example a negative `on_hand` |

`PATCH` is an absolute set and is idempotent. `POST` applies a signed delta and is intentionally not idempotent.

## Public availability

Implemented as `GET /api/v1/catalog/variant/{sku}/availability`; see [`public-availability-todo.md`](public-availability-todo.md) for the contract, query, tests, and verification steps. It is a separate, unauthenticated read, active products only, and keeps the catalog product/variant response schemas unchanged.

The response is `{"sku": "...", "available": 8, "in_stock": true}` for a tracked variant. Untracked variants return `available: null` with `in_stock: true`. Unknown SKUs and variants of draft or archived products return `404 "Variant not found"`. It exposes no `on_hand`, `reserved`, variant id, or product metadata.

`GET /api/v1/catalog/products?available=true|false` remains a public product-list filter, not this per-SKU read. It keeps products with (or without) at least one sellable variant, counts untracked variants as sellable, and exposes no stock counts or per-variant availability.

## Business rules

- `available = on_hand - reserved`; it is never stored.
- A variant with no inventory row is **untracked** and treated as unlimited in phase one.
- All tracked quantities are integers.
- The cart checks availability but never reserves.
- Checkout reserves every line atomically; one failure rolls back all reservations and the order.
- A `pending` or `confirmed` order holds its stock. `fulfilled` consumes it. `cancelled` releases it.
- Confirm does not change stock.
- `on_hand` cannot be set below `reserved`.
- `on_hand` and `reserved` cannot go negative; both the service and the database enforce it.
- Deleting a variant deletes its inventory row; open order snapshots survive.
- Customers cannot read or write inventory directly.
- Admin routes require `require_admin`.

## Concurrency and transactions

- Every stock write is a conditional `UPDATE ... WHERE ...`; `rowcount` is the result. No Python read-modify-write.
- The reserve check is inside the statement: `on_hand - reserved >= qty`.
- The release and consume checks are inside the statement: `reserved >= qty`.
- Checkout already locks the cart row with `SELECT ... FOR UPDATE`, which serializes one user's double-submit. Inventory handles cross-user contention.
- Sort variant ids before reserve, release, or consume to avoid deadlocks.
- The order status update and the stock change share one transaction and one commit.
- If the conditional status update returns `rowcount == 0`, roll back and return `409`; do not apply inventory.
- If a release or consume returns `rowcount == 0`, roll back and return `409`; the status change is undone too.
- Retries are naturally safe: a repeated checkout finds an empty cart, and a repeated transition finds a status that no longer matches the expected value.

## Tracking policy

- **Missing row = untracked = unlimited.** Existing variants keep selling exactly as they do today; an admin opts a variant in by setting stock.
- This preserves current catalog, cart, and order behavior and the existing test suite.
- Admin list only shows tracked variants.
- `GET /inventory/{variant_id}` returns `404` for an untracked variant; use `PATCH` to create the row.
- A future phase should create an inventory row at `0` for every new variant and make tracking mandatory. That is a deliberate follow-up, not part of this slice.

## Migration and backfill

Implemented in `cd61064ba456_create_inventory_table.py`, after `1eaef2e0039f`:

1. Create `inventory` with the three check constraints.
2. Backfill open orders so their units count as reserved:
   - Group `order_items.quantity` by `variant_id` for orders in `pending` and `confirmed`.
   - Insert rows with `on_hand = reserved`.
   - Skip `variant_id IS NULL` lines from deleted variants.
3. Import the model in `migrations/env.py` so `alembic check` stays clean.
4. Downgrade drops the table.

The conservative `on_hand = reserved` means availability starts at zero for variants that had open orders at cutover; an admin restocks to the physical count. The dev database had three pending orders, which produced four reserved rows at `available = 0`. The test database round-trip (`upgrade`, `downgrade`, `upgrade`) and `alembic check` both pass.

## Tests

Admin route tests are implemented in `tests/test_inventory_admin.py`. Cart, checkout, lifecycle, and the sequential race case are implemented in `tests/test_inventory_integration.py`. The backfill is verified by the migration round-trip rather than an automated test.

| Area | Cases |
| --- | --- |
| Admin auth | `401` without a token; `403` for a customer; all four routes |
| Admin writes | `PATCH` creates and updates; `adjust` adds and subtracts; list pagination; single-row `404` |
| Admin validation | negative `on_hand` -> `422`; `on_hand < reserved` -> `409`; adjust below zero or below `reserved` -> `409`; unknown variant -> `404` |
| Cart | add within stock; add over stock -> `409`; update over stock -> `409`; untracked variant still allowed |
| Checkout | reserves stock; insufficient stock -> `409` with cart intact and no order; one failing line rolls back earlier reservations |
| Lifecycle | cancel releases; fulfill consumes; confirm does not change stock; double transition does not double-apply |
| Public availability | tracked, sold out, fully reserved, untracked, unknown/inactive `404`, and unauthenticated read |
| Race | stock `1`, two users checkout sequentially: one `201`, one `409` |
| Backfill | open `pending`/`confirmed` orders become `reserved`; fulfilled and cancelled orders do not |
| Regression | all existing catalog, cart, and order tests still pass |

The true two-session race (two connections, barrier between read and write) belongs in [`testing-waitlist.md`](testing-waitlist.md).

## Tasks

- [x] Add the `Inventory` model with the three check constraints and the variant relationship.
- [x] Add the Alembic migration, the open-order backfill, and the `migrations/env.py` import.
- [x] Add `InventoryResponse`, `InventoryPageResponse`, `InventorySet`, and `InventoryAdjust` schemas.
- [x] Add `InventoryRepository` list, detail, set, and adjust methods.
- [x] Add `get_available`, `reserve`, `release`, and `consume` to `InventoryRepository`.
- [x] Add `InventoryService` and mount the admin routes behind `require_admin`.
- [x] Add the advisory availability check to `CartService.add_item` and `update_item`.
- [x] Add reservation to `OrderService.checkout` with sorted variant ids and rollback on failure.
- [x] Add release to `OrderService.cancel_order` and `OrderAdminService.transition_order`; add consume on fulfill.
- [x] Add `inventory` to the conftest truncate list, before `product_variants`.
- [x] Add `tests/test_inventory_admin.py`.
- [x] Add cart/checkout/lifecycle coverage.
- [x] **Phase 2:** Add the separate public availability read; implemented and documented in [`public-availability-todo.md`](public-availability-todo.md).
- [x] Update `docs/testing.md`, `docs/orders-todo.md`, `docs/cart-todo.md`, `docs/sessions-and-concurrency.md`, `docs/manual-test-data.md`, and `README.md`.
- [x] Add `docs/database-concepts.md` summarizing the database patterns used in this phase.

## Decisions settled

- Option B: `on_hand` plus `reserved`, one row per variant.
- `available` is computed, never stored.
- Reserve at checkout, release on cancel, consume on fulfill; confirm is a no-op.
- The cart checks availability but never reserves.
- A missing inventory row means untracked and unlimited in phase one.
- Integer units only.
- `PATCH` sets absolute `on_hand`; `POST /{variant_id}` applies a signed delta.
- No ledger, per-order reservation rows, expiry job, or multi-warehouse support in this slice.
- The admin surface is behind `require_admin`.
- The public availability read is implemented in [`public-availability-todo.md`](public-availability-todo.md).

## Open questions

- Cart check on both add and update, or checkout only. Recommendation: both.
- Negative adjustment: `422` from the schema or `409` from the conditional update. Recommendation: `422` for a non-integer payload, `409` when the result would violate a stock invariant.
- Backfill `on_hand = reserved` at cutover, or require an explicit physical count before enabling tracking.
- Whether admin list needs a low-stock filter in this slice or a follow-up.

## Deferred

- Per-order reservation rows and an append-only inventory movement ledger.
- Background jobs that expire abandoned `pending` reservations.
- Multi-warehouse stock, transfers, and allocations.
- Returns, damage, and shrinkage as first-class workflows.
- Fractional units and unit conversions.
- Stock valuation and COGS.
- Low-stock alerts and notifications.
- Structured logging, metrics, and tracing for stock changes.

## Dependencies

- Catalog: `ProductVariant` for the SKU and the variant relationship; `Product.status` for active-only checks.
- Cart: `CartService.add_item`/`update_item` for the advisory check; `CartRepository.get_cart_for_update` and `clear_items` for checkout.
- Orders: `OrderService.checkout`/`cancel_order`, `OrderAdminService.transition_order`, and `Order.items` for quantities.
- Auth: `require_admin` for the admin routes.
- No external services, payment provider, or background worker.
