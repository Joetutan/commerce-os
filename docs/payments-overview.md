# Payments Overview

A one-page map of how an order moves from checkout to a terminal state.

Use it like this:

- **Diagrams** are for orientation: "what happens next, and who does it?"
- **The transition table is the source of truth**: guards, status writes, and stock effects.
- **The code map** turns any table row into the file that implements it.

This page reflects the implemented Phase 4 code. Phases 0–5 are complete and
the suite is green; see [`payments-todo.md`](payments-todo.md) for the task list
and the recorded decisions (D1–D9).

---

## 1. The mental model: 3 ledgers, 2 writers, 1 counter

One order is tracked by three independent ledgers plus a stock counter. Most
confusion disappears once you stop treating them as one status.

| Ledger | Field | Answers | Values |
| --- | --- | --- | --- |
| Order lifecycle | `orders.status` | What stage is the purchase in? | `pending → confirmed → fulfilled`, or `cancelled` |
| Payment state | `orders.payment_status` | Where is the money? | `unpaid → pending → paid / failed` (`refunded` reserved) |
| Payment attempt | `payments.status` | What happened to *this* checkout session? | `creating → requires_payment → succeeded / failed / expired` |
| Stock | `inventory.reserved`, `inventory.on_hand` | Is the physical stock held? | `reserved` at checkout; released or consumed later |

The two writers:

- **Customer / API** creates orders and payment sessions, and cancels.
- **Provider webhook** is the only source of truth for `succeeded / failed / expired`.

> **Invariant:** stock is reserved exactly once at checkout. Payment success or
> failure never touch stock. Only two flows move it afterwards: **release**
> (cancel or expiry) and **consume** (fulfillment).

`payments.status` also contains `processing` and `refunded`, but no current
event drives them. Treat them as reserved values.

---

## 2. Order status

```text
                 admin confirm
   pending ───────────────────────► confirmed
      │                                 │
      │ user/admin cancel               │ admin fulfill  (requires paid)
      │ expiry webhook                  ▼
      └──────────────► cancelled      fulfilled
```

- `pending` is the only payable state.
- `confirmed` means the order was accepted, not that it shipped.
- `fulfilled` and `cancelled` are terminal.

---

## 3. Payment attempt status

```text
 create session        provider returns URL      success webhook
 creating ───────────► requires_payment ───────► succeeded
    │                        │
    │ provider error         ├── failure webhook ──► failed
    ▼                        └── expiry webhook  ──► expired
  failed
```

- At most one **open** attempt per order: `creating`, `requires_payment`,
  `processing` (enforced by a partial unique index).
- A failed attempt can be replaced by a new one; `orders.payment_status`
  returns to `pending`.

---

## 4. Happy path, end to end

```text
Customer   API                         DB                         Provider
   │  POST /orders/checkout            │
   │─────────────────────────────────► │ orders.status=pending
   │                                   │ orders.payment_status=unpaid
   │                                   │ inventory.reserved += qty
   │  POST /orders/{id}/payment-session│
   │─────────────────────────────────► │ payments.status=creating
   │                                   │ orders.payment_status=pending
   │                                   │── create_checkout_session ──►
   │ ◄──────────── checkout_url ───────│ payments.status=requires_payment
   │                                   │
   │  pays on hosted page (not via API)│
   │                                   │ ◄── checkout.session.completed ──
   │                                   │      (signed webhook)
   │                                   │ payments.status=succeeded
   │                                   │ orders.payment_status=paid, paid_at
   │                                   │ orders.status=pending→confirmed
   │                                   │ stock still reserved
   │            admin fulfills         │
   │                                   │ orders.status=confirmed→fulfilled
   │                                   │ inventory: on_hand-=qty, reserved-=qty
```

---

## 5. Failure, retry, expiry, cancel

```text
FAILURE (retryable)
  webhook payment_intent.payment_failed
    payments.status = failed
    orders.payment_status = failed
    orders.status = pending        ← stays; stock stays reserved
    → customer may create a NEW session (new payment row)

EXPIRY
  webhook checkout.session.expired
    payments.status = expired
    orders.payment_status = failed
    orders.status = pending→cancelled
    inventory.reserved -= qty

CANCEL (no payment in progress)
  POST /orders/{id}/cancel
    guard: payment_status != pending and != paid
    expire any still-open provider session (failure returns 502, see below)
    orders.status = pending→cancelled
    inventory.reserved -= qty
```

Cancel guards:

| Order state | Result |
| --- | --- |
| `payment_status = pending` | `409 "Payment in progress"` |
| `payment_status = paid` | `409 "Refund required"` |
| `unpaid` / `failed` | cancel and release |

`_expire_open_session` closes the provider's Checkout Session and expires the
local attempt (`creating`, `requires_payment`, `processing`, or `failed`).
Terminal attempts (`succeeded`, `expired`, `refunded`) are left alone.

---

## 6. Canonical transition table

This is the reference to keep open while debugging.

| # | Trigger | Entry point | Guard | `payments.status` | `orders.payment_status` | `orders.status` | Stock |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | Checkout | `POST /orders/checkout` | cart ok, stock available | — | `unpaid` | `pending` | reserve +qty |
| 2 | Start payment | `POST /orders/{id}/payment-session` | owner, order pending, payable | `creating → requires_payment` | `pending` | `pending` | — |
| 2b | Provider error | same request | — | `failed` | `failed` | `pending` | — (retry ok) |
| 3 | Reuse session | same endpoint | open attempt, not expired | `requires_payment` | `pending` | `pending` | — |
| 4 | Success webhook | `POST /webhooks/payments/{p}` | signature, amount/currency, open attempt | `succeeded` | `paid` + `paid_at` | `pending → confirmed` | — |
| 5 | Failure webhook | same | signature, amount/currency, open attempt | `failed` | `failed` | `pending` | — |
| 6 | Expiry webhook | same | signature, amount/currency, open attempt | `expired` | `failed` | `pending → cancelled` | release −qty |
| 7 | Duplicate webhook | same | event id already stored | — | — | — | — |
| 8 | User cancel | `POST /orders/{id}/cancel` | order pending, payment not pending/paid | may expire attempt | — | `pending → cancelled` | release −qty |
| 8b | Cancel while paying | same | `payment_status=pending` | — | — | **409 "Payment in progress"** | — |
| 8c | Cancel paid | same | `payment_status=paid` | — | — | **409 "Refund required"** | — |
| 9 | Admin confirm | `POST /admin/orders/{id}/transition` | order pending | — | — | `pending → confirmed` | — |
| 10 | Admin fulfill | same | order confirmed and `paid` | — | — | `confirmed → fulfilled` | consume −qty |
| 11 | Admin cancel | same | order pending/confirmed, payment not pending/paid | may expire attempt | — | `→ cancelled` | release −qty |
| 12 | Retry after failure | `POST .../payment-session` | `payment_status=failed` | new `creating → requires_payment` | `pending` | `pending` | — |

---

## 7. Who writes which ledger

| Flow | `payments.status` | `orders.payment_status` | `orders.status` | Stock |
| --- | --- | --- | --- | --- |
| checkout | — | sets `unpaid` | sets `pending` | reserve |
| payment session | `creating` / `requires_payment` | `pending` | — | — |
| success webhook | `succeeded` | `paid` | `confirmed` | — |
| failure webhook | `failed` | `failed` | — | — |
| expiry webhook | `expired` | `failed` | `cancelled` | release |
| user cancel | (may expire attempt) | — | `cancelled` | release |
| admin confirm | — | — | `confirmed` | — |
| admin fulfill | — | — | `fulfilled` | consume |

---

## 8. The stock ledger

```text
on_hand - reserved = available

checkout         reserved += qty
cancel / expiry  reserved -= qty        (stock returns to available)
fulfill          on_hand -= qty
                 reserved -= qty        (stock leaves the building)
success/failure  no change
```

- `reserve` only succeeds while `on_hand - reserved >= qty`.
- Untracked variants (no `inventory` row) are unlimited; reserve/release are
  no-ops that still succeed.
- `consume` requires enough `reserved`, so it cannot go negative.

---

## 9. How races are resolved

Every transition that matters is a **conditional `UPDATE`**, not a
read-then-write. The database decides the winner.

| Race | Resolver | Loser's outcome |
| --- | --- | --- |
| Two "start payment" requests | order row lock + partial unique index | reuse winner, or `409` |
| Success vs expiry/cancel | `apply_success` / `cancel_pending` status guards | `processing_error`, no resurrect |
| Duplicate webhook delivery | unique `(provider, provider_event_id)` | `200`, no side effects |
| Two stock releases | conditional cancel happens once | only the winner releases |
| Late success on a cancelled order | `apply_success` needs `status=pending` | payment still `succeeded`; flagged for refund |

A webhook that cannot be applied is still stored and returns `200`; the reason
lands in `payment_events.processing_error` for reconciliation.

> **Known limitation:** a payment left in `creating` after a crash is not swept
> automatically. It is resolved manually: mark the payment and order `failed` so
> a new session can start, or rerun the provider call with the same idempotency
> key. See `payments-todo.md` (Phase 2, Slice 4).

---

## 10. Code map

| Concept | File |
| --- | --- |
| Checkout + reserve | `app/service/order_service.py` → `check_out` |
| Create / reuse session | `app/service/payment_service.py` |
| Webhook transitions | `app/service/payment_webhook_service.py` |
| Cancel policy (shared) | `app/service/order_cancellation_service.py` |
| Cancel (customer) | `app/service/order_service.py` → `cancel_order` |
| Cancel / fulfill (admin) | `app/service/order_admin_service.py` |
| Stock operations | `app/repository/inventory_repository.py` (`reserve`, `release`, `consume`) |
| Conditional status updates | `app/repository/order_repository.py`, `app/repository/payment_repository.py` |
| Status vocabulary | `app/models/order_model.py`, `app/models/payment_model.py` |
| Webhook route | `app/api/routes/payment_webhook_routes.py` |
| Session route | `app/api/routes/payment_routes.py` |
| Provider adapters | `app/payments/stripe.py`, `app/payments/fake.py`, `app/payments/protocol.py` |
| Optional provider DI | `app/payments/dependencies.py` (`get_optional_payment_provider`) |

---

## 11. Endpoint index

| Method | Path | Auth | Purpose |
| --- | --- | --- | --- |
| `POST` | `/api/v1/orders/checkout` | Customer | Cart → order, reserve stock |
| `POST` | `/api/v1/orders/{order_id}/payment-session` | Customer (owner) | Create or reuse a hosted checkout session |
| `POST` | `/api/v1/webhooks/payments/{provider}` | Signature | Receive provider events |
| `GET` | `/api/v1/orders/{order_id}` | Customer (owner) | Order, including payment fields |
| `POST` | `/api/v1/orders/{order_id}/cancel` | Customer (owner) | Cancel a pending order (subject to payment guards) |
| `GET` | `/api/v1/admin/orders` | Admin | List all orders, filter by status/payment |
| `POST` | `/api/v1/admin/orders/{order_id}/transition` | Admin | confirm / fulfill / cancel |

---

## 12. Implementation status

Implemented and covered by tests:

- success auto-confirms (`apply_success`);
- expiry cancels and releases stock;
- failure keeps the order pending and reserved;
- cancel is blocked while payment is pending or paid;
- an open provider session is expired on cancel;
- fulfillment requires `paid`.

Verification: `pytest` (191 passed), `ruff check`, `ruff format --check`, and
`alembic check` are clean. Phase 5 documentation is complete; see
[`payments-todo.md`](payments-todo.md) and the other domain docs.

---

## Glossary

- **Open attempt** — a `payments` row in `creating`, `requires_payment`, or `processing`. At most one per order.
- **Payable order** — `status=pending` and `payment_status` in `unpaid`/`failed` (or an open attempt to reuse).
- **Retryable failure** — a failed attempt that leaves the order `pending` with stock still `reserved`.
- **Release** — return reserved stock to available without shipping it.
- **Consume** — ship stock: reduce both `on_hand` and `reserved`.
