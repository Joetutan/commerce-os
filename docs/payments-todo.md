# Payments Todo

Payments is **implemented** through Phase 4: `payments` / `payment_events`, hosted checkout sessions, signed webhooks, and the order and inventory effects. Payment state is separate from `OrderStatus`. Phase 5 documentation is complete.

Currency is **catalog-based**: the order snapshots the catalog currency at checkout, the provider charges that currency, and no conversion happens. Multi-currency is deferred.

For the current flow, status ledgers, and code map, see [`payments-overview.md`](payments-overview.md).

## Scope

In: Stripe behind an adapter plus a fake for tests; hosted checkout; payment lifecycle; `payments` and `payment_events`; `orders.payment_status` and `paid_at`; session and webhook routes; order/inventory effects; tests and docs.

Out: refunds, saved methods, subscriptions, multi-currency, tax/shipping/discounts, checkout idempotency, queues/outbox, automatic reconciliation, notifications, observability.

## Architecture

```
text
┌──────────────────────────────────────────────────────────────────────────────┐
│ Clients                                                                      │
│   Customer (JWT)                        Provider (signed webhook)            │
└───────────────┬──────────────────────────────────────────┬───────────────────┘
                │                                          │
┌───────────────▼──────────────────────────────────────────▼───────────────────┐
│ Routers                                                                      │
│   POST /api/v1/orders/{order_id}/payment-session                             │
│   POST /api/v1/webhooks/payments/{provider}                                  │
└───────────────┬──────────────────────────────────────────┬───────────────────┘
                │                                          │
┌───────────────▼──────────────────────────────────────────▼───────────────────┐
│ Services                                                                     │
│   PaymentService                          PaymentWebhookService              │
│     ├─ create or reuse session              ├─ verify signature              │
│     └─ persist provider ids                 ├─ record event idempotently     │
│                                             └─ update payment/order/stock    │
└───────────────┬──────────────────────────────────────────┬───────────────────┘
                │                                          │
┌───────────────▼──────────────────────────────────────────▼───────────────────┐
│ Repositories and adapter                                                     │
│   PaymentRepository   PaymentEventRepository   OrderRepository               │
│   InventoryRepository   PaymentProvider ──► Stripe SDK / fake                │
└───────────────┬──────────────────────────────────────────────────────────────┘
                │
┌───────────────▼──────────────────────────────────────────────────────────────┐
│ PostgreSQL                                                                   │
│   orders / order_items / inventory / payments / payment_events               │
└──────────────────────────────────────────────────────────────────────────────┘

```

### Session creation

```
text
Customer ──► POST /orders/{id}/payment-session
                │
                ├─ 1. owner + order payable check
                ├─ 2. reuse open payment, else create a row
                ├─ 3. provider.create_session()   (outside the DB transaction)
                ├─ 4. persist provider_session_id and checkout URL
                └─ 5. return checkout_url
```

### Webhook handling

```
text
Provider ──► POST /webhooks/payments/{provider}
                │
                ├─ 1. verify signature over the raw body
                ├─ 2. insert payment_events (provider, event_id)
                │       duplicate ──► 200, no side effects
                ├─ 3. resolve payment + order
                ├─ 4. compare amount and currency
                ├─ 5. conditional update payment + order
                │       success ──► paid, confirm
                │       failure ──► failed, stays pending
                │       expiry  ──► cancelled, release stock
                └─ 6. COMMIT ──► 200

```

The payment and event writes share one transaction; the provider call never runs inside it.

Stripe events: `checkout.session.completed` -> success; `payment_intent.payment_failed` -> failure; `checkout.session.expired` -> expiry.

## Data model

```sql
payments (
  id                  uuid pk,
  order_id            uuid not null references orders(id) on delete cascade,
  provider            varchar(32) not null,
  provider_session_id varchar(255) unique,
  provider_payment_id varchar(255) unique,
  status              varchar(20) not null,  -- creating | requires_payment | processing | succeeded | failed | expired | refunded
  amount              numeric(12, 2) not null,
  currency            varchar(3) not null,
  created_at          timestamptz not null,
  updated_at          timestamptz not null,
  check (amount >= 0)
)

-- At most one open payment per order.
create unique index uq_payments_one_open_per_order
  on payments (order_id)
  where status in ('creating', 'requires_payment', 'processing');

payment_events (
  id                uuid pk,
  provider          varchar(32) not null,
  provider_event_id varchar(255) not null,
  event_type        varchar(100) not null,
  payment_id        uuid references payments(id) on delete set null,
  order_id          uuid references orders(id) on delete set null,
  payload           jsonb not null,
  processed_at      timestamptz,
  processing_error  text,
  created_at        timestamptz not null,
  unique (provider, provider_event_id)
)

orders (
  ...,
  payment_status varchar(20) not null default 'unpaid',  -- unpaid | pending | paid | failed | refunded
  paid_at        timestamptz
)
```

- Payment `amount` and `currency` are snapshotted from the order; no conversion.
- The webhook amount and currency must match the stored payment before any state change.
- The unique event id is the idempotency guard; the partial unique index is the one-open-payment guard.
- `orders.payment_status` is denormalized for listing and updated in the same transaction as the payment.

## Lifecycle

| Event | `payments.status` | `orders.payment_status` | `orders.status` | Inventory |
| --- | --- | --- | --- | --- |
| Session created | `requires_payment` | `pending` | unchanged | unchanged (reserved at checkout) |
| Success | `succeeded` | `paid` | `pending -> confirmed` | unchanged |
| Failure | `failed` | `failed` | unchanged, retryable | unchanged |
| Expiry | `expired` | `failed` | `pending -> cancelled` | release |
| Refund | `refunded` | `refunded` | unchanged | deferred |

- Only the owner can start a session for a `pending` order with `payment_status in ('unpaid', 'failed')`.
- A verified webhook is the source of truth; the browser redirect is not.
- Success sets `payment_status = paid` and moves `pending -> confirmed`.
- Failure keeps the order pending and reserved; a new session may be created.
- Expiry comes from Stripe's `checkout.session.expired` event and cancels the order, releasing stock.
- Cancel is blocked while `payment_status = pending` with `409 "Payment in progress"`.
- A paid order cannot be cancelled until refunds exist (`409 "Refund required"`).
- Fulfillment requires `payment_status = paid`.
- The app never stores card data.

## API

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| `POST` | `/api/v1/orders/{order_id}/payment-session` | Customer, owner | Create or reuse a session |
| `POST` | `/api/v1/webhooks/payments/{provider}` | Signature | Receive provider events |
| `GET` | `/api/v1/orders/{order_id}` | Customer, owner | Add payment fields |
| `GET` | `/api/v1/admin/orders` | Admin | Add `payment_status` filter |

Session response: `{payment_id, status, checkout_url, expires_at}`.

## Config

Add optional `PAYMENT_PROVIDER=stripe`, `PAYMENT_PROVIDER_API_KEY`, `PAYMENT_PROVIDER_WEBHOOK_SECRET`, `PAYMENT_SUCCESS_URL`, and `PAYMENT_CANCEL_URL` to `Settings`; validate only when the Stripe adapter is constructed.

## Decisions

| ID | Decision | Choice |
| --- | --- | --- |
| D1 | Provider | Stripe |
| D2 | Success semantics | Auto-confirm: paid plus `pending -> confirmed` in one transaction |
| D3 | Failed payment | Retryable: keep pending and reserved, allow a new session |
| D4 | Expiry source | Stripe `checkout.session.expired` |
| D5 | Cancel while paying | Block with `409 "Payment in progress"` |
| D6 | Paid cancel | Block with `409 "Refund required"` |
| D7 | Fulfillment gate | Require `payment_status = paid` for `confirmed -> fulfilled` |
| D8 | Session concurrency | Lock the order row; partial unique index as backstop |
| D9 | Checkout idempotency | Defer to phase 2 |

## Phase 2 options

Unselected alternatives kept for later review:

- **D1** — Paystack or Flutterwave for regional rails and local methods.
- **D2** — Payment-only with manual confirm; risk-gated confirm.
- **D3** — Cancel immediately on failure; grace-window sweep.
- **D4** — Scheduled sweep as a backstop; lazy expiry on read.
- **D5** — Allow cancel with compensation; synchronous provider close.
- **D6** — Manual refund flag; full refund flow.
- **D7** — No fulfillment gate; admin override with a reason.
- **D8** — Unique index only; provider idempotency only.
- **D9** — Add `Idempotency-Key` support; time-window heuristic.

## Settled

- Catalog-based currency; no conversion. Multi-currency is deferred.
- Payment is a separate axis from `OrderStatus`.
- Stripe behind an adapter; fake provider for tests.
- Hosted checkout only; no card data.
- Webhooks are the source of truth.
- Reserve at checkout; payment does not reserve.
- Refunds are deferred; paid orders cannot be cancelled.

## Tasks

### Phase 0: decisions and scaffolding

- [x] Settle D1-D9 and record them in this file.
- [x] Add optional payment settings.
- [x] Add `PaymentProvider` protocol, fake provider, and DI.
- [x] Add the Stripe SDK or HTTP client.
- [x] Add the minor-unit money helper.
- [x] Add Phase 0 settings, adapter, and money tests.

### Phase 1: schema

- [x] Add `Payment` and `PaymentEvent` models.
- [x] Add `orders.payment_status` and `paid_at`.
- [x] Add the migration, partial unique index, and `migrations/env.py` imports.
- [x] Backfill existing orders to `unpaid`.
- [x] Add payment fields to `OrderResponse`; add the admin filter.
- [x] Add `payment_events` and `payments` to the conftest truncate list.

### Phase 2: session

Work in vertical slices. Each slice adds only the route, service, and repository pieces it needs.

**Slice 0: prerequisites**

- [x] Add `payments.checkout_url` and `payments.expires_at` with a migration.
- [x] Add `PaymentSessionResponse` (`payment_id`, `status`, `checkout_url`, `expires_at`).

**Slice 1: create a session**

- [x] Add `POST /api/v1/orders/{order_id}/payment-session` and its dependency wiring.
- [x] Lock the order row; enforce ownership and payable state.
- [x] Create a `creating` payment, set `orders.payment_status = pending`, and commit before the provider call.
- [x] Call the provider outside the transaction; persist `provider_session_id`, `checkout_url`, and `expires_at`.
- [x] Add `PaymentRepository.get_open_payment`, `create_payment`, `set_session`, and `mark_failed`.
- [x] Return a temporary `409` when an open payment already exists. Superseded by Slice 2: an existing `requires_payment` session is reused; `creating` and `processing` still return `409`.
- [x] On provider failure, mark the payment and order failed and return `502`; retry stays possible.
- [x] Tests: success, non-owner `404`, non-payable `409`, missing config `503`, provider failure.

**Slice 2: reuse an open session**

- [x] Return the existing session when `requires_payment`, the URL exists, and it is not expired.
- [x] Return `409 "Payment session is being created"` while the status is `creating`.
- [x] Return `409 "Payment session expired"` when `expires_at` has passed.
- [x] Tests: same payment id and URL, no duplicate row, creating and expired cases.

**Slice 3: concurrency**

- [x] Make `set_session` and `mark_failed` conditional on the expected status.
- [x] Handle an `IntegrityError` or an open payment appearing mid-flight.
- [x] Tests: simultaneous requests create one session and do not overwrite each other.

**Slice 4: expiry (optional; may move to Phase 4)**

- [x] Decide whether expired `requires_payment` rows return `409` or are swept: **return `409`; the provider expiry webhook remains the source of truth (D4)**.
- [x] Decide how stale `creating` rows are recovered: **no automatic sweep in this scope (accepted risk).** Phase 2 returns `409 "Payment session is being created"` and never takes over an in-flight session. A row left in `creating` after the provider timeout is treated as abandoned and resolved manually by an operator: mark the payment `failed` (and the order payment `failed`) so a new session can be created, or rerun the provider call with the same idempotency key (`payment.id`) to recover the session. No reconciliation job, queue, or worker is added.

### Phase 3: webhook

- [x] Add `PaymentWebhookService.handle`.
- [x] Verify the signature over the raw body.
- [x] Insert the event idempotently; duplicates return `200`.
- [x] Resolve the payment/order; unknown ids are stored and ignored.
- [x] Verify amount and currency.
- [x] Apply success, failure, and expiry transitions.
- [x] Add the route and tests.

### Phase 4: integration

- [x] Auto-confirm on success.
- [x] Cancel and release on `checkout.session.expired`.
- [x] Keep pending on retryable failure.
- [x] Block cancel while paying.
- [x] Expire the open provider session on unpaid cancel.
- [x] Block paid cancel.
- [x] Require paid to fulfill.
- [x] Update existing order tests.

### Phase 5: docs

- [x] Update `orders-todo.md`, `testing.md`, `manual-test-data.md`, `README.md`, `database-concepts.md`, and `sessions-and-concurrency.md`.

## Tests

The suite is 191 tests. Payments coverage:

- `tests/test_payments_phase0.py` (14) — settings, DI, fake and Stripe adapters, minor units.
- `tests/test_payment_session.py` (22) — auth, owner scoping, create/reuse, non-payable orders, provider failure and retry, stale/incomplete/processing attempts, concurrency.
- `tests/test_payment_webhook.py` (22) — signature, duplicate delivery, unknown ids, amount/currency validation, success/failure/expiry transitions, stock effects, races.
- `tests/test_order_mvp.py` (19) and `tests/test_order_admin_mvp.py` (21) — cancel guards and the paid-to-fulfil gate.
- `tests/test_inventory_integration.py` (16) — reserve/release/consume through the order lifecycle.

Covered behavior:

- Session: auth, owner scoping, create/reuse, non-payable order, provider failure, retry after failure, expired/incomplete/processing attempts, concurrent creation.
- Webhook: bad signature, duplicate, unknown ids, amount/currency mismatch, success, retryable failure, expiry release.
- Lifecycle: success auto-confirms, failure keeps pending and reserved, expiry cancels and releases, paid-cancel block, pending-cancel block, fulfill gate.
- Races: duplicate webhooks apply once; success vs cancel resolves by conditional update.
- Regression: auth, catalog, cart, order, and inventory suites pass.

## Deferred

Refunds, saved methods, subscriptions, multi-currency, checkout idempotency, queues/outbox, automatic reconciliation (including stale `creating` recovery, which is manual — see Phase 2, Slice 4), notifications, tax/shipping/discounts, observability.

## Dependencies

Orders, inventory release/consume, auth dependencies, `Settings`, and one Stripe test account.
