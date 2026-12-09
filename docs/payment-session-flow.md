# Payment session flow

Reference for the session-creation endpoint:

```text
POST /api/v1/orders/{order_id}/payment-session
```

This is the moment an order stops being "waiting to be paid" and becomes "here is a hosted payment page the customer can open."

The customer never sends card data to this API. The server asks the provider to create a checkout session, stores the provider identifiers, and returns the hosted URL. The browser redirects to that URL.

In one sentence:

> Convert a pending, stock-reserved order into a provider checkout URL, safely and exactly once per open payment attempt.

## Why this flow exists

### Hosted checkout requires a server-created session

Stripe Checkout does not accept a raw amount from the browser. The server must create a Checkout Session with the amount, currency, order reference, and redirect URLs. The customer pays on Stripe's page.

### The server must control the amount

The browser must never decide what to charge. The service reads `order.total` and `order.currency` from the database and passes those to the provider. This prevents client-side price tampering.

### The payment must be tied to an order

The provider session carries `order_id` in metadata and `client_reference_id`. The webhook later uses that to find the right payment and order. Without this step, a successful payment would arrive with nothing to attach it to.

### Payment initiation must be safe under retries and concurrency

Customers double-click. Networks retry. Two tabs can be open. The flow must:

- reject orders that are not payable,
- reuse an existing open session instead of creating duplicates,
- serialize concurrent attempts,
- survive a provider failure without losing the order or releasing stock.

### The provider call must not hold a database lock

Creating a Stripe session is a network call. Holding a Postgres row lock while waiting on Stripe blocks other requests and ties up a connection. The flow splits into:

```text
DB transaction 1  →  provider call  →  DB transaction 2
```

### The order and stock are already reserved

Checkout already created the order and reserved inventory. This endpoint must not reserve stock again. It only starts payment. The lifecycle records inventory as unchanged.

## The components and their roles

```text
Customer
   │ JWT + order id
   ▼
Route / controller
   │ auth, path/response shape
   ▼
PaymentService
   │ business rules + transaction orchestration
   ├──────────────► OrderRepository
   │                  lock and read the order
   ├──────────────► PaymentRepository
   │                  open payment lookup, insert, update
   ├──────────────► PaymentProvider
   │                  Stripe or fake adapter
   └──────────────► Settings
                      success/cancel URLs, expiry, provider
   ▼
PostgreSQL
   orders + payments
```

| Component | Role | Function |
| --- | --- | --- |
| Client | Customer's browser | Sends the authenticated request, then redirects to the returned URL |
| Route | HTTP boundary | Requires auth, extracts `order_id`, calls the service, returns the response model |
| PaymentService | Orchestrator | Owns payable rules, transaction boundaries, reuse logic, and provider failure handling |
| OrderRepository | Order persistence | Reads and locks the order for the owner |
| PaymentRepository | Payment persistence | Finds the open payment, inserts a new one, updates provider ids/URL/status |
| PaymentProvider | Provider adapter | Creates the hosted session; Stripe in production, fake in tests |
| Settings | Configuration | Provider selection, API keys, success/cancel URLs, session lifetime |
| PostgreSQL | Source of truth | Stores order payment state and payment attempts |

The service depends on repositories and the provider protocol, not on Stripe directly.

## Step 1 — Owner and payable check

```text
Customer ──► Route ──► PaymentService
                          │
                          ├─ SELECT order FOR UPDATE
                          │    WHERE id = :order_id AND user_id = :current_user
                          │
                          ├─ not found ──► 404
                          ├─ status != pending ──► 409
                          ├─ payment_status paid/refunded ──► 409
                          └─ total <= 0 ──► 409
```

The service:

- confirms the authenticated user owns the order,
- locks the order row with `SELECT ... FOR UPDATE` (D8),
- confirms the order is in a payable state.

### Why lock

The lock serializes two simultaneous "start payment" requests for the same order. Without it, both could read "no open payment" and both try to create one. The partial unique index is the backstop, but the lock gives a clean, predictable path.

### Payable rules

| Condition | Result |
| --- | --- |
| Order missing or owned by someone else | `404 Order not found` |
| `status` is not `pending` | `409 Order is {status} and cannot be paid` |
| `payment_status = paid` | `409 Order is already paid` |
| `payment_status = refunded` | `409 Order was refunded` |
| `total <= 0` | `409 Order total must be positive` |
| `payment_status = pending` but no open payment | `409 Payment state is inconsistent` |

Owner scoping is folded into the query, so another user's order is indistinguishable from a missing order. This matches the existing order routes.

## Step 2 — Reuse an open payment, otherwise create a row

```text
                 ┌─ open payment exists?
                 │
                 ├─ yes: requires_payment + URL + not expired
                 │        └─► return it
                 │
                 ├─ yes: status = creating
                 │        └─► 409 "Payment session is being created"
                 │
                 └─ no:
                      INSERT payment(status=creating,
                                     amount=order.total,
                                     currency=order.currency)
                      UPDATE order SET payment_status=pending
                      COMMIT
```

### What counts as "open"

The database defines the open statuses:

```text
creating | requires_payment | processing
```

These are the same values in the partial unique index:

```sql
CREATE UNIQUE INDEX uq_payments_one_open_per_order
  ON payments (order_id)
  WHERE status IN ('creating', 'requires_payment', 'processing');
```

At most one open payment exists per order.

### Why create a row before calling the provider

The row is the intent record. It provides:

- a stable payment id,
- a place to store the provider session id,
- an idempotency key for the provider call,
- a concurrency guard for other requests.

The status starts as `creating`. It becomes `requires_payment` only after the provider responds.

### Why set `orders.payment_status = pending`

This is the payment-in-progress state. It enables the later cancel rule:

```text
cancel while payment_status = pending → 409 "Payment in progress"
```

Without this, a customer could cancel the order while a Stripe session is being created, and the payment could still succeed.

### Why commit here

The provider call must happen outside the transaction. Committing:

- releases the order lock,
- makes the `creating` row visible to concurrent requests,
- ensures the intent survives if the provider call is slow.

The trade-off: another request during the provider call sees `creating` and gets a `409`. That is safer than creating two sessions.

### Failure at this point

If the insert fails because of the partial unique index, another request won the race. Re-read the open payment and reuse it, or return `409`. With the order lock, this should be rare.

## Step 3 — `provider.create_session()` outside the DB transaction

```text
PaymentService ──► PaymentProvider.create_checkout_session(
                       order_id=...,
                       amount=order.total,
                       currency=order.currency,
                       success_url=...,
                       cancel_url=...,
                       idempotency_key=str(payment.id),
                       expires_at=...,
                   )
```

The adapter asks the provider to create a hosted checkout page and returns:

```python
CheckoutSession(
    provider_session_id="cs_test_...",
    checkout_url="https://checkout.stripe.com/...",
    expires_at=datetime(...),
)
```

For Stripe, the adapter sets:

- `mode="payment"`,
- one line item for the order total,
- `client_reference_id` and `metadata.order_id`,
- success and cancel URLs,
- the idempotency key,
- the session expiry.

### Why outside the transaction

The provider is a third party. It can be slow, time out, or fail. Holding a Postgres transaction open during a network call:

- blocks the order row,
- consumes a database connection,
- risks long-running transactions.

The service commits the intent first, calls the provider, then opens a second short transaction to persist the result.

### Idempotency key

D9 defers HTTP-level checkout idempotency, but the provider still needs a key:

```python
idempotency_key = str(payment.id)
```

If the same provider call is retried after a timeout, Stripe returns the same session instead of creating a second one.

### Failure here

If the provider raises:

```text
mark payment failed
set order.payment_status = failed
COMMIT
raise 502 Bad Gateway
```

The order remains `pending`, stock remains reserved, and the customer can start a new session. That is D3: retryable failure.

### What is not stored yet

Nothing from the provider is persisted until Step 4. The `creating` row acts as the placeholder.

## Step 4 — Persist `provider_session_id` and checkout URL

```text
Provider response
   │
   ▼
UPDATE payments
   SET provider_session_id = :session_id,
       checkout_url       = :url,
       expires_at         = :expires_at,
       status             = 'requires_payment'
   WHERE id = :payment_id
     AND status = 'creating'
COMMIT
```

Storing the provider identifiers and hosted URL lets the app:

- return the URL now,
- reuse the same session on a later request,
- match a future webhook to the payment,
- show the expiry,
- avoid a provider `retrieve` call on reuse.

### Why the conditional update

The update only applies while the payment is still `creating`. That prevents a late or duplicate caller from overwriting a session that has already advanced.

### Why this is a separate transaction

It is the second transaction in the two-phase flow:

```text
Transaction 1: lock + create intent + commit
Provider call: network, no DB transaction
Transaction 2: persist result + commit
```

This keeps the lock short and the network call outside the database.

### Failure here

If the provider succeeded but the conditional update matches no row, the payment advanced elsewhere: return `409 "Payment session changed while being created"` and do not overwrite the newer state. If the database write itself fails, there is an orphan provider session; the idempotency key helps on retry. There is no automatic reconciliation in this scope: a stale `creating` row is resolved manually by an operator — mark the payment and order `failed`, or rerun the provider call with the same idempotency key (see `payments-todo.md`, Phase 2 Slice 4).

## Step 5 — Return `checkout_url`

```text
HTTP 200/201
{
  "payment_id": "...",
  "status": "requires_payment",
  "checkout_url": "https://checkout.stripe.com/...",
  "expires_at": "2026-12-03T23:30:00Z"
}
```

The frontend redirects the browser to `checkout_url`. The customer pays on the provider's page.

### What the URL is not

It is not proof of payment. The customer might:

- abandon the page,
- close the tab,
- lose connection,
- return without paying.

The source of truth is the signed webhook. The redirect is only UX.

### Why return the payment id and status

It lets the client:

- correlate the order with the payment attempt,
- show "payment pending",
- retry later if needed.

## Full sequence with transaction boundaries

```text
Customer          Route           PaymentService        DB              Provider
   │                │                  │                 │                  │
   │ POST session   │                  │                 │                  │
   ├───────────────►│                  │                 │                  │
   │                ├─────────────────►│                 │                  │
   │                │                  ├─ lock order ───►│                  │
   │                │                  │◄─ order ────────┤                  │
   │                │                  ├─ open payment? ►│                  │
   │                │                  │◄─ none ─────────┤                  │
   │                │                  ├─ insert payment►│                  │
   │                │                  ├─ set pending ──►│                  │
   │                │                  ├─ COMMIT ───────►│                  │
   │                │                  │                 │                  │
   │                │                  ├─ create session ─────────────────►│
   │                │                  │◄─ session id + URL ────────────────┤
   │                │                  │                 │                  │
   │                │                  ├─ save session ►│                  │
   │                │                  ├─ COMMIT ───────►│                  │
   │                │◄─ response ──────┤                 │                  │
   │◄─ checkout_url ┤                  │                 │                  │
   │                                                      │                  │
   ├──────────────────── redirect to provider ───────────────────────────────►│
```

## State changes caused by this flow

| Moment | `payments.status` | `orders.payment_status` | `orders.status` | Inventory |
| --- | --- | --- | --- | --- |
| Before | none | `unpaid` or `failed` | `pending` | reserved |
| Intent created | `creating` | `pending` | `pending` | reserved |
| Provider succeeded | `requires_payment` | `pending` | `pending` | reserved |
| Provider failed | `failed` | `failed` | `pending` | reserved |
| Reuse | unchanged | `pending` | `pending` | reserved |

Success and expiry transitions belong to the webhook phase, not this endpoint.

## What this flow is not

- It does not confirm payment. The webhook does that.
- It does not capture card data. Hosted checkout does that.
- It does not reserve stock. Checkout already did.
- It does not create the order. Checkout already did.
- It does not handle refunds. Those are deferred.
- It does not provide HTTP-level idempotency. D9 defers that; open-payment reuse and the provider idempotency key are the current guards.

## Why the design is split this way

| Design choice | Reason |
| --- | --- |
| Server creates the session | The browser cannot be trusted with the amount |
| Amount from the order | No client-side price tampering |
| Lock the order row | Prevents duplicate concurrent sessions (D8) |
| Partial unique index | Database backstop for the same rule |
| `creating` row before provider call | Stable id, idempotency key, concurrency guard |
| Commit before provider call | No network I/O under a row lock |
| Second transaction after provider | Persist the result atomically |
| Reuse open payment | Double-clicks and retries return the same session |
| Return only the URL | Hosted checkout; no card data touches the app |

The flow is a safe state machine around an external side effect: validate, record intent, call the provider, record the result, and hand the customer a URL.

## Implementation map

| Concern | File |
| --- | --- |
| Route | `app/api/routes/payment_routes.py` (planned) |
| Service | `app/service/payment_service.py` (planned) |
| Repositories | `app/repository/payment_repository.py`, `app/repository/order_repository.py` |
| Models | `app/models/payment_model.py`, `app/models/order_model.py` |
| Provider protocol | `app/payments/protocol.py` |
| Provider selection | `app/payments/dependencies.py` |
| Response schema | `app/schemas/payment_schema.py` (planned) |
| Settings | `app/configs/env_settings.py` |

## Schema prerequisite

The `payments` table currently stores `provider_session_id` but not the checkout URL or expiry. Reuse and the session response need them. Before implementing this flow, add:

```text
checkout_url   text          nullable
expires_at     timestamptz   nullable
```

with a migration on top of `1d7df775cfc4`. Without these columns, a reused session cannot return its URL and the response cannot include `expires_at`; every reuse would require a provider `retrieve` call.
