# Orders Todo

The orders slice is **implemented**. Orders are the financial record of a purchase; the cart is only intent. Unlike the cart, an order snapshots product and pricing data at checkout time and keeps it immutable.

Checkout and the order lifecycle are synchronous and database-only, and inventory reservation is part of checkout. Payments are an optional, separate layer: after checkout the customer creates a hosted session, and a signed webhook updates `payment_status` and, on success or expiry, `status`. See [`payments-overview.md`](payments-overview.md).

## Status

| Piece | State |
| --- | --- |
| `Order` / `OrderItem` models | Done |
| Alembic migration `2eb92c140db2` | Done |
| Request/response schemas | Done |
| `OrderRepository` / `OrderAdminRepository` | Done |
| `OrderService` / `OrderAdminService` | Done |
| Customer routes (`/api/v1/orders`) | Done |
| Admin routes (`/api/v1/admin/orders`) | Done |
| Integration tests `tests/test_order_mvp.py` (19) and `tests/test_order_admin_mvp.py` (21) | Done |
| Inventory integration (reserve, release, consume) | Done |
| Payment sessions, webhooks, and lifecycle guards | Done |
| Docs | This file, [`payments-overview.md`](payments-overview.md), and [`testing.md`](testing.md) |

See [`sessions-and-concurrency.md`](sessions-and-concurrency.md) for the session, transaction, and locking reasoning that the checkout step builds on.

## Architecture at a glance

The order slice is wired end to end. `*` marks the order-specific pieces.

```text
┌──────────────────────────────────────────────────────────────────────────────┐
│                                  HTTP clients                                │
│                        customer (JWT)            admin (JWT)                 │
└───────────────────────────────────┬──────────────────────────────────────────┘
                                    │
┌───────────────────────────────────▼──────────────────────────────────────────┐
│                                    Routers                                   │
│                                                                              │
│  /api/v1/auth   /api/v1/catalog      /api/v1/cart      /api/v1/orders *      │
│                 /api/v1/admin/catalog                 /api/v1/admin/orders * │
│                                                                              │
│  Dependencies: get_current_user (any role), require_admin (admin only)       │
└───────────────────────────────────┬──────────────────────────────────────────┘
                                    │
┌───────────────────────────────────▼──────────────────────────────────────────┐
│                                   Services                                   │
│                                                                              │
│  AuthService      CatalogService     CartService      OrderService *         │
│                   CatalogAdminService                  ├─ checkout + reserve │
│                   OrderAdminService *                  └─ cancel + release   │
└───────────────────────────────────┬──────────────────────────────────────────┘
                                    │
┌───────────────────────────────────▼──────────────────────────────────────────┐
│                                 Repositories                                 │
│                                                                              │
│  UserRepository   CatalogRepository  CartRepository   OrderRepository *      │
│  InventoryRepository *                ├─ get_cart_for_update *               │
│                   CatalogAdminRepo    └─ clear_items *                       │
│                   OrderAdminRepo *                                           │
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
│  users          catalogs / products / product_variants                      │
│  carts / cart_items   orders / order_items *   inventory *                   │
└──────────────────────────────────────────────────────────────────────────────┘

Wired:
  Inventory     ──►  advisory cart check, reserve at checkout,
                     release on cancel, consume on fulfill
  Payments      ──►  hosted checkout session; signed webhook;
                     paid-to-fulfil gate and cancel guards
```

### Checkout: one transaction

`OrderService` is the only place where cart and order repositories meet. The route calls one method; everything below happens inside a single transaction and one final commit.

```text
POST /api/v1/orders
  │
  └─ OrderService.checkout(user_id)
       1. CartRepository.get_cart_for_update()      SELECT ... FOR UPDATE (locks the cart row)
       2. validate: cart not empty, products active, one catalog and currency
       3. OrderRepository.create_order() + items     snapshot names, SKU, attributes, price
       4. CartRepository.clear_items()               DELETE cart_items, reset carts.catalog_id
       5. repository.commit()                        order exists, cart empty, or nothing changed
```

### Order lifecycle

```text
              confirm                fulfill
  pending ──────────────► confirmed ────────────► fulfilled
     │                        │
     │ cancel                 │ cancel
     ▼                        ▼
  cancelled                cancelled

  customer:  pending → cancelled
  admin:     pending → confirmed → fulfilled
             pending | confirmed → cancelled
```

All transitions go through the same conditional write (`UPDATE ... WHERE status = expected`), so a stale or invalid transition cannot win a race.

## Scope

In scope (phase one, happy path):

- `orders` and `order_items` tables.
- Checkout: convert the authenticated user's current cart into an order.
- Snapshot product slug/name, variant SKU/name/attributes, unit price, currency, and quantity.
- Clear the cart in the same transaction as order creation.
- Reserve stock at checkout; release on cancel; consume on fulfill.
- List and read the caller's orders.
- Cancel a pending order.
- Admin list/read and a guarded status transition endpoint.
- Access tests and happy-path tests.

Out of scope (phase two and later):

- Refunds, saved payment methods, and subscriptions.
- Automatic payment reconciliation (stale `creating` recovery is manual).
- Tax, shipping, discounts, and multi-currency.
- Emails, notifications, and background jobs.
- Idempotency keys for checkout.
- Status history / audit trail and event publishing.
- Observability (structured logs, metrics, tracing).
- Order numbers beyond the UUID.
- Soft delete and retention policy.

## Lifecycle

```
              confirm                fulfill
  pending ──────────────► confirmed ────────────► fulfilled
     │                        │
     │ cancel                 │ cancel
     ▼                        ▼
  cancelled                cancelled
```

Transition table:

| From | To | Who |
| --- | --- | --- |
| `pending` | `cancelled` | Customer (own order) or admin |
| `pending` | `confirmed` | Admin |
| `confirmed` | `fulfilled` | Admin |
| `confirmed` | `cancelled` | Admin |

`fulfilled` and `cancelled` are terminal.

Rules:

- Transitions are validated in the service against a single `ALLOWED_TRANSITIONS` mapping.
- The write is conditional: `UPDATE orders SET status = :to WHERE id = :id AND status = :expected`. `rowcount == 0` means the order is missing or the current status no longer allows the change; return `404` for a missing/foreign order and `409` for a stale or invalid transition.
- Payment is **not** part of `status`. A separate `orders.payment_status` axis tracks the money so the lifecycle does not need to be redesigned.
- `cancelled_at` is set when moving to `cancelled`; other transitions only move `updated_at`.

Payment guards:

- `confirmed -> fulfilled` requires `payment_status = paid`; otherwise `409 "Payment required"`.
- Cancel is blocked while `payment_status = pending` (`409 "Payment in progress"`) or `paid` (`409 "Refund required"`).
- Success webhooks move `pending -> confirmed` and set `paid` / `paid_at`.
- Expiry webhooks cancel the order, set `payment_status = failed`, and release stock.
- A retryable failure leaves the order `pending` with stock reserved, so another session can be started.

## Data model

```sql
orders (
  id             uuid pk,
  user_id        uuid null references users(id) on delete set null,
  customer_email varchar(255) not null,
  status         varchar(20) not null,   -- ck_orders_status
  currency       varchar(3) not null,
  subtotal       numeric(12,2) not null,
  total          numeric(12,2) not null,
  created_at     timestamptz not null,
  updated_at     timestamptz not null,
  cancelled_at   timestamptz null,
  check (subtotal >= 0),
  check (total >= 0)
)

order_items (
  id            uuid pk,
  order_id      uuid not null references orders(id) on delete cascade,
  product_id    uuid null references products(id) on delete set null,
  variant_id    uuid null references product_variants(id) on delete set null,
  product_slug  varchar(255) not null,
  product_name  varchar(255) not null,
  variant_sku   varchar(64) not null,
  variant_name  varchar(255) not null,
  attributes    jsonb not null default '{}',
  unit_price    numeric(12,2) not null,
  quantity      int not null,
  created_at    timestamptz not null,
  check (unit_price >= 0),
  check (quantity > 0)
)

index ix_orders_user_id_created_at on orders (user_id, created_at)
```

Why this differs from `cart_items`:

- **Snapshots are mandatory.** The catalog admin hard-deletes products; a foreign key with `CASCADE` would erase order history and `RESTRICT` would block catalog maintenance. `SET NULL` plus snapshot columns keeps the order readable after the catalog row is gone.
- **`user_id` is nullable with `SET NULL`** and `customer_email` is snapshotted, so deleting an account does not destroy financial records.
- **No live joins in responses.** Order responses read only snapshot columns.
- **No unique `(order_id, variant_id)`.** The cart already guarantees one line per variant, and nullable variant FKs make the constraint awkward after deletes. The order copy is the place where duplicates would be caught if that invariant ever changed.
- **`total` equals `subtotal` in phase one.** Both columns exist so tax, shipping, and discounts can be added without changing the API shape.

`OrderStatus` uses the same non-native enum pattern as `ProductStatus` / `UserRole`, with `values_callable` so the database stores `pending`, not `PENDING`.

## Checkout flow

`POST /api/v1/orders` is the only entry point. The client sends no body; prices are never accepted from the client.

```
BEGIN
  1. SELECT cart ... FOR UPDATE          -- serializes checkouts per user
  2. load items -> variant -> product
  3. validate: non-empty, active products, single catalog and currency
  4. INSERT orders    (status=pending, snapshots, totals)
  5. INSERT order_items (product/variant/price snapshots)
  6. DELETE cart_items WHERE cart_id = ...
  7. reserve each line (sorted by variant_id)
COMMIT
```

Rules:

- **One transaction, one commit, at the end.** Do not call `CartService.get_cart`; it may create a cart and commit mid-flow. Read through `CartRepository`.
- **Lock the cart row first.** Two concurrent checkouts for one user: the second waits on `FOR UPDATE`, then sees the cart already cleared and gets `409 "Cart is empty"`. This is the phase-one answer to a double-submitted checkout.
- **Failure rolls back the whole thing.** No order row and no lost cart lines.
- **Empty or missing cart -> `409`**, not `404`; there is nothing to check out.
- **Revalidate at checkout.** A line added earlier may now point at an archived product or a changed price. Any inactive product -> `409`. A cart whose lines do not share one catalog or one currency -> `409`. The order snapshots the current price and the catalog currency.
- **The cart row stays.** Only `cart_items` are deleted, so the next `GET /cart` returns the same empty cart.
- **Reserve stock in the same transaction.** Lines are reserved in `variant_id` order; any insufficient line rolls back the order and the cart clear. A missing inventory row means untracked and unlimited.

Payment session creation is a separate route after checkout (`POST /orders/{id}/payment-session`); it does not change checkout. Inventory reservation is wired into checkout and does not change the route.

## API surface

All customer routes require a bearer token and live under `/api/v1/orders`.

| Method | Path | Purpose | Success |
| --- | --- | --- | --- |
| `POST` | `/api/v1/orders` | Check out the current cart | `201` |
| `POST` | `/api/v1/orders/{order_id}/payment-session` | Create or reuse a hosted checkout session | `200` |
| `GET` | `/api/v1/orders` | List own orders, newest first, `limit`/`offset` | `200` |
| `GET` | `/api/v1/orders/{order_id}` | Own order detail with snapshot items | `200` |
| `POST` | `/api/v1/orders/{order_id}/cancel` | `pending -> cancelled` | `200` |

Admin routes require an admin token and live under `/api/v1/admin/orders`.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/v1/admin/orders` | All orders, optional `status` and `payment_status` filters, `limit`/`offset` |
| `GET` | `/api/v1/admin/orders/{order_id}` | Any order detail |
| `POST` | `/api/v1/admin/orders/{order_id}/transition` | Body `{"status": "confirmed"}`; guarded by the state machine |

A provider webhook (no bearer token, but a valid signature) lives at `POST /api/v1/webhooks/payments/{provider}`.

Status codes:

| Status | When |
| --- | --- |
| `401` | Missing or invalid token |
| `403` | Non-admin calls an admin route |
| `404` | Unknown order, or another user's order on a customer route |
| `409` | Empty cart, inactive product at checkout, mixed catalog/currency, invalid/stale transition, payment guard, or stock guard |
| `422` | Invalid payload, for example an unknown target status |
| `502` | A provider call failed (session creation or session expiry) |
| `503` | Payments are not configured |

Returning `404` for another user's order avoids leaking its existence.

## Response shape

```json
{
  "id": "0f2c1d5e-2a3b-4c5d-8e9f-1a2b3c4d5e6f",
  "status": "pending",
  "payment_status": "unpaid",
  "paid_at": null,
  "currency": "USD",
  "subtotal": "39.98",
  "total": "39.98",
  "created_at": "2026-11-25T12:00:00Z",
  "cancelled_at": null,
  "items": [
    {
      "id": "7f6e5d4c-3b2a-4190-8877-665544332211",
      "product_slug": "classic-tee",
      "product_name": "Classic Tee",
      "variant_sku": "TEE-BLK-S",
      "variant_name": "Black / Small",
      "attributes": {"color": "black", "size": "S"},
      "unit_price": "19.99",
      "quantity": 2,
      "line_total": "39.98"
    }
  ]
}
```

List responses use the catalog-style envelope:

```json
{
  "items": ["..."],
  "total": 3,
  "limit": 20,
  "offset": 0
}
```

Notes:

- `unit_price` and `attributes` come from the order item snapshot, not from the live catalog.
- `line_total` is computed as `unit_price * quantity`.
- `subtotal` is the sum of line totals; `total` equals `subtotal` in phase one.
- Orders are ordered newest first for both list endpoints.

## Business rules

- Checkout is cart-based only; there is no direct "create order with arbitrary lines" route.
- The client never sends prices, totals, or currency.
- A cart binds to one catalog on its first add; checkout revalidates every line against `carts.catalog_id`. Adding from another catalog returns `409`.
- Phase one is single-currency: the order snapshots `currency` from the catalog and performs no conversion. A cart that mixes catalogs or currencies is rejected with `409`. Multi-currency is deferred.
- An order starts as `pending` with `payment_status = unpaid`.
- Payment is a separate axis. Session creation moves `payment_status` to `pending`; a success webhook sets `paid` and `paid_at`; failure and expiry set `failed`.
- Success auto-confirms (`pending -> confirmed`) in the same transaction. Failure leaves the order `pending` with stock reserved so the customer can retry.
- Expiry cancels the order and releases stock.
- Cancelling is blocked while payment is `pending` or `paid`; fulfilling requires `paid`.
- Only the owning customer can read or cancel their order.
- Customers can cancel only while `pending`; admins can cancel `pending` or `confirmed`.
- Prices and names are immutable after checkout, even if the catalog changes.
- Deleting a product, variant, or user does not delete the order or lose its snapshots.
- Deleting an order is not exposed; `DELETE` is deferred.
- Totals and state transitions are calculated/validated in `OrderService`, not on ORM models.

## Implementation notes

- `OrderRepository` mirrors `CartRepository`: it flushes, the service commits, and bulk writes report success through `rowcount`.
- `CartRepository.get_cart_for_update` is a new read used only by checkout; it applies `with_for_update()` to the `carts` row.
- `CartRepository.clear_items` deletes the lines and resets `carts.catalog_id` inside the checkout transaction.
- `OrderService.checkout` loads the cart, validates the catalog and currency, inserts the order and items, clears the cart, then commits once.
- `OrderService.cancel_order` and `OrderAdminService.transition_order` use the conditional `UPDATE ... WHERE status = expected` pattern.
- `OrderCancellationService` is the shared cancel policy for both customer and admin routes: it enforces the payment guards, closes an open provider session, expires the local attempt, cancels the order, and releases stock.
- `PaymentService.create_session` locks the order, commits a `creating` intent, calls the provider outside the transaction, then persists the session under a `WHERE status = 'creating'` guard.
- `PaymentWebhookService.handle` applies a signed event in one transaction and records the outcome in `payment_events`.
- `OrderResponse.model_validate(order)` maps the snapshots via `from_attributes`; `line_total` and `total_quantity` are computed fields, so it never reads the live catalog.
- Existing clients of the cart see no change; checkout is additive.

## Tests

`tests/test_order_mvp.py` (19) covers the customer flow: auth, checkout totals and snapshots, empty/double checkout, archived product, mixed catalog/currency, cart reset, list/pagination/filtering, detail scoping, and cancel rules including the pending-payment and paid guards.

`tests/test_order_admin_mvp.py` (21) covers admin list/detail/transition: `401`/`403`, all-user listing, status and payment filters, pagination, valid transitions, `cancelled_at`, the paid-to-fulfil gate, payment-blocked cancels, invalid moves, and unknown orders/statuses.

`tests/test_inventory_integration.py` (16) covers the stock side of checkout and the lifecycle: cart availability, reservation and rollback, customer cancel release, admin confirm/fulfill/cancel effects, and the sequential last-unit race. Fulfillment cases mark the order paid first so they exercise the gate.

`tests/test_payment_session.py` (22) covers session creation, reuse, provider failure/retry, stale and in-flight attempts, and concurrent creation.

`tests/test_payment_webhook.py` (22) covers signatures, duplicate delivery, amount/currency validation, success/failure/expiry transitions, stock effects, and races.

Race coverage (two sessions plus a barrier) is tracked in [`testing-waitlist.md`](testing-waitlist.md).

## Tasks

- [x] Add `Order` and `OrderItem` models with status enum, constraints, and index.
- [x] Add the Alembic migration and import the model in `migrations/env.py`.
- [x] Add `OrderResponse`, `OrderItemResponse`, `OrderPageResponse`, and `OrderTransition` schemas.
- [x] Add `OrderRepository` and `OrderAdminRepository` with create, read, list, and conditional transition.
- [x] Add `CartRepository.get_cart_for_update` and `clear_items`.
- [x] Add `OrderService` and `OrderAdminService` with checkout, read/list, cancel, and transition.
- [x] Add customer routes and mount them in `app/main.py`.
- [x] Add admin routes behind `require_admin`.
- [x] Add `tests/test_order_mvp.py`, `tests/test_order_admin_mvp.py`, and update the conftest truncate list.
- [x] Integrate inventory reservation, release, and consume into checkout, cancel, and admin transitions.
- [x] Integrate payment sessions and signed webhooks: auto-confirm on success, fail on retryable failure, cancel and release on expiry.
- [x] Add the paid-to-fulfil gate and the pending/paid cancel guards.
- [x] Update `docs/testing.md`, `docs/sessions-and-concurrency.md`, `README.md`, and `docs/manual-test-data.md`.

## Decisions settled

- Snapshot catalog and pricing data at checkout; never read live prices for an order.
- `SET NULL` FKs plus snapshots for product, variant, and user.
- Order lifecycle: `pending -> confirmed -> fulfilled`, with `cancelled` reachable from `pending` and `confirmed`.
- Payment is a separate axis, implemented in the payments phase; `payment_status` is not part of `OrderStatus`.
- Success auto-confirms; retryable failure keeps the order `pending` and reserved; expiry cancels and releases.
- Fulfillment requires `paid`; cancel is blocked while payment is `pending` or `paid`.
- A cart binds to one catalog on first add and resets to `NULL` when empty; checkout revalidates every line against it.
- Phase one is single-currency; currency is snapshotted from the catalog, never converted, and mixed carts are rejected.
- Checkout takes no body and always starts from the current cart.
- Customer cancel is limited to `pending`.
- `SELECT ... FOR UPDATE` on the cart row is part of phase one.
- Checkout reserves stock; cancel releases; fulfill consumes; confirm is a no-op.
- A missing inventory row means untracked and unlimited.
- Order addressed by UUID; a human-readable order number is deferred.
- Admin lifecycle endpoints are part of phase one so the state machine has a driver.

## Deferred

- Refunds and automatic payment reconciliation.
- Tax, shipping, discounts, and multi-currency.
- `Idempotency-Key` support for checkout.
- Status history / audit trail and an outbox for order events.
- Order number generation.
- Order deletion, soft delete, and retention policy.
- Notifications and background jobs.
- Structured logging, metrics, and tracing.
- Pagination meta beyond `total`/`limit`/`offset`.

## Dependencies

- Auth: `get_current_user` for ownership and `require_admin` for admin routes.
- Cart: `Cart`, `CartItem`, and `CartRepository` for reading and clearing at checkout.
- Catalog: `Product`/`ProductVariant` for snapshots and active-status validation.
- Inventory: `InventoryRepository` for `reserve`, `release`, and `consume`; `Order.items` supplies line quantities.
- Payments (optional): `PaymentProvider`, `PaymentService`, the signed webhook, and `payment_status`; see [`payments-overview.md`](payments-overview.md). Payment moves `payment_status`, not `OrderStatus`.
