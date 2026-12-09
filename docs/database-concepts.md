# Database Concepts Applied

A short reference for the database ideas used by the inventory, checkout, order, and payment phases. It is a summary, not a tutorial; the full inventory design is in [`inventory-todo.md`](inventory-todo.md), the payment flow is in [`payments-overview.md`](payments-overview.md), and the session rules are in [`sessions-and-concurrency.md`](sessions-and-concurrency.md).

---

## 1. Schema and invariants

Inventory is one row per variant:

```sql
inventory (
  variant_id uuid primary key references product_variants(id) on delete cascade,
  on_hand    int not null default 0,
  reserved   int not null default 0,
  created_at timestamptz not null,
  updated_at timestamptz not null,
  check (on_hand >= 0),
  check (reserved >= 0),
  check (reserved <= on_hand)
)
```

Concepts:

- **Natural primary key.** `variant_id` is the key because there is exactly one stock row per variant; no surrogate id is needed.
- **Check constraints as invariants.** `reserved <= on_hand` is enforced by the database, not only by service code. Application bugs cannot commit an impossible stock state.
- **Derived values are not stored.** `available = on_hand - reserved` is computed at read time. Storing it would duplicate state and drift.
- **Two counters, one meaning each.** Restock changes `on_hand`; the order lifecycle changes `reserved`; fulfillment changes both. The counter names make the reason for a change explicit.
- **`ON DELETE CASCADE` vs `ON DELETE SET NULL`.** Inventory is meaningless without its variant, so it cascades. Order items are snapshots, so their `variant_id` is nullable and set to null when a variant is deleted.
- **A missing row is domain state.** No inventory row means *untracked/unlimited*, not zero. The schema encodes this by absence rather than a nullable counter.

---

## 2. Conditional updates (atomic compare-and-set)

Every stock write is a single `UPDATE ... WHERE ...` that carries its own guard. The database decides whether the change is legal; Python never reads a value and writes it back.

Reserve:

```sql
UPDATE inventory
SET reserved = reserved + :qty, updated_at = now()
WHERE variant_id = :variant_id
  AND on_hand - reserved >= :qty
RETURNING variant_id;
```

Release:

```sql
UPDATE inventory
SET reserved = reserved - :qty, updated_at = now()
WHERE variant_id = :variant_id
  AND reserved >= :qty
RETURNING variant_id;
```

Consume (fulfill):

```sql
UPDATE inventory
SET on_hand = on_hand - :qty,
    reserved = reserved - :qty,
    updated_at = now()
WHERE variant_id = :variant_id
  AND reserved >= :qty
RETURNING variant_id;
```

Concepts:

- **Read-modify-write is a lost-update bug.** `SELECT available; if enough: UPDATE` lets two transactions both pass the check. The guard must live in the `WHERE`.
- **`RETURNING` / `rowcount` is the result signal.** A returned row means the update applied; no row means the guard failed. There is no separate "did it work" read.
- **The guard is the concurrency control.** Under `READ COMMITTED`, the first `UPDATE` locks the row; the second waits, re-evaluates the `WHERE` against the committed value, and fails if stock is gone.
- **Fulfillment is safe because of the check constraint.** `reserved >= :qty` also implies `on_hand >= :qty`, since `reserved <= on_hand`.

---

## 3. Upsert and delta writes

Admin stock writes use two different shapes:

```sql
-- PATCH: absolute set, creates the row on first use.
INSERT INTO inventory (variant_id, on_hand, reserved)
VALUES (:variant_id, :on_hand, 0)
ON CONFLICT (variant_id) DO UPDATE
SET on_hand = :on_hand, updated_at = now()
WHERE inventory.reserved <= :on_hand;

-- POST: signed delta, only when the result stays legal.
UPDATE inventory
SET on_hand = on_hand + :delta, updated_at = now()
WHERE variant_id = :variant_id
  AND on_hand + :delta >= 0
  AND on_hand + :delta >= reserved;
```

Concepts:

- **`ON CONFLICT DO UPDATE`** makes "set stock" idempotent and race-free without a separate existence check.
- **The `WHERE` on the upsert's `DO UPDATE`** rejects `on_hand < reserved` without a second query.
- **Delta writes are intentionally not idempotent.** Replaying `POST {"delta": 5}` adds five again; `PATCH` converges.

---

## 4. Transactions and atomicity

The request-scoped session is the transaction boundary:

```text
get_db() -> one Session per request
repository -> flush, no commit
service -> business rules + one commit at the end
```

Checkout and order transitions put the status change and the stock change in one transaction:

```text
BEGIN
  SELECT cart ... FOR UPDATE
  validate catalog, currency, product status
  INSERT orders / order_items
  reserve each line, sorted by variant_id
  DELETE cart_items
COMMIT
```

Concepts:

- **All-or-nothing.** If any reservation fails, the order insert and the cart clear roll back together; the cart stays intact and no order exists.
- **One commit per operation.** Committing between reservations would leave partial stock held by an order that does not exist.
- **The conditional status update is the idempotency guard.** A double cancel or double fulfill matches no row on the second attempt and returns `409`, so stock is not released or consumed twice.
- **`SELECT ... FOR UPDATE` serializes one user's checkouts.** It protects the cart row; inventory contention is handled by the conditional updates.

---

## 5. Locking and deadlock avoidance

- **`UPDATE` takes a row lock** until the transaction commits. Concurrent updates to the same variant queue up.
- **Multi-line operations sort by `variant_id`.** Checkout, cancel, and fulfill all process lines in a stable order so two orders touching the same variants cannot take locks in opposite orders and deadlock.
- **The cart row is locked first at checkout** with `SELECT ... FOR UPDATE`, so a double-submitted checkout sees an empty cart on the second attempt.

---

## 6. Isolation level

The app uses Postgres' default `READ COMMITTED`:

- Each statement sees the latest committed data.
- A conditional `UPDATE` re-evaluates its `WHERE` after waiting on a row lock, which is exactly what the stock guards need.
- `SERIALIZABLE` is not required for the inventory invariants; the check constraints plus conditional updates express them directly. It remains an option for future multi-row invariants that constraints cannot express.

---

## 7. ORM and session details

- **`populate_existing=True`** on re-reads prevents a stale identity-map object after a Core `UPDATE`.
- **`synchronize_session=False`** on bulk `UPDATE`/`DELETE` avoids ORM-side bookkeeping for rows the service re-reads anyway.
- **`expire_on_commit=False`** lets a service commit and then build a response without extra queries.
- **`flush()` in repositories, `commit()` in services.** Constraint errors surface inside the service's error handling, not in the route.
- **Rollback before raising** on a failed multi-step write so locks are released promptly and the session is reusable.

---

## 8. Migration and backfill

The inventory migration creates the table, then seeds reservations from open orders:

```sql
INSERT INTO inventory (variant_id, on_hand, reserved)
SELECT oi.variant_id, SUM(oi.quantity), SUM(oi.quantity)
FROM order_items AS oi
JOIN orders AS o ON o.id = oi.order_id
WHERE o.status IN ('pending', 'confirmed')
  AND oi.variant_id IS NOT NULL
GROUP BY oi.variant_id;
```

`created_at` and `updated_at` come from the column server defaults.

Concepts:

- **`INSERT ... SELECT` with `GROUP BY`** derives one row per variant from the order ledger.
- **`on_hand = reserved`** is a conservative cutover: availability starts at zero for variants with open orders until an admin sets a physical count.
- **`IS NOT NULL`** skips snapshot lines whose variant was deleted.
- **Downgrade drops the table**, and `alembic check` confirms the model and migrations agree.
- **Model import in `migrations/env.py`** keeps autogenerate aware of the table.

---

## 9. Testing the database behavior

- **Truncate with `CASCADE`** in the test fixture, listing `inventory` before `product_variants`, gives each test a clean schema state.
- **Repository-level checks** cover the conditional guards; HTTP integration tests cover the service transactions.
- **Sequential race test:** stock `1`, two checkouts; the first wins, the second gets `409`. A true two-session race with a barrier is tracked in [`testing-waitlist.md`](testing-waitlist.md).
- **Assert stored counters**, not only response bodies, so the test verifies what the database actually committed.

---

## 10. Payments: state machines, a partial index, and event idempotency

Payments add a second state machine next to order status:

- `orders.payment_status` tracks the money (`unpaid`, `pending`, `paid`, `failed`, `refunded`).
- `payments.status` tracks one hosted attempt (`creating`, `requires_payment`, `processing`, `succeeded`, `failed`, `expired`, `refunded`).

At most one attempt per order may be open:

```sql
CREATE UNIQUE INDEX uq_payments_one_open_per_order
ON payments (order_id)
WHERE status IN ('creating', 'requires_payment', 'processing');
```

A partial index makes "open" a database rule, not a service convention. A second insert while an attempt is open fails, and the service re-reads and reuses the winner.

Event idempotency uses the same idea:

```sql
UNIQUE (provider, provider_event_id)
```

`insert_event` uses `ON CONFLICT DO NOTHING ... RETURNING id`; no returned id means this delivery was already processed.

Payment and order transitions are conditional writes:

```sql
UPDATE payments
SET status = 'succeeded', ...
WHERE id = :payment_id
  AND status IN ('creating', 'requires_payment', 'processing');

UPDATE orders
SET status = 'confirmed', payment_status = 'paid', paid_at = now()
WHERE id = :order_id
  AND status = 'pending'
  AND payment_status IN ('unpaid', 'pending', 'failed');
```

`rowcount == 0` means another path already advanced the row; the webhook stores `processing_error` instead of overwriting it.

Webhook handling is one transaction: insert the event, resolve and validate amount/currency, apply the conditional payment and order updates, release stock on expiry, and commit. A failed application is still stored and returns `200`; the provider will not retry it, so `processing_error` is the audit trail.

Session creation is deliberately split around a network call:

```text
TX1: lock order, INSERT payments(creating), orders.payment_status=pending, COMMIT
network: provider.create_checkout_session(...)
TX2: UPDATE payments SET ... WHERE status='creating', COMMIT
```

This keeps the order row lock and a database connection out of the provider's latency window. The trade-off is a stale `creating` row if the process dies between TX1 and TX2; recovery is manual in the current scope (see `payments-todo.md`, Phase 2 Slice 4).

---

## 11. Where each concept appears

| Concept | Applied in |
| --- | --- |
| Check constraints | `inventory` table (`on_hand`, `reserved`, `reserved <= on_hand`) |
| Derived value | `available = on_hand - reserved` in `InventoryResponse` |
| Conditional `UPDATE` | `reserve`, `release`, `consume`, `adjust_inventory_by_id` |
| `RETURNING` / `rowcount` | Stock writes, cart item updates, conditional order transitions |
| `ON CONFLICT DO UPDATE` | Admin `PATCH /inventory/{variant_id}` |
| Row locks | `SELECT ... FOR UPDATE` on carts; `UPDATE` locks on inventory |
| Deterministic lock order | Sorted `variant_id` in checkout, cancel, and fulfill |
| Transaction boundary | One session per request; one commit per service operation |
| Rollback on failure | Checkout reservation, cancel release, fulfill consume |
| `ON DELETE CASCADE` / `SET NULL` | Inventory cascades; order item snapshots survive variant deletion |
| Backfill migration | `INSERT ... SELECT` grouped from open orders |
| Partial unique index | `uq_payments_one_open_per_order` (one open payment attempt) |
| Event idempotency | `payment_events` unique `(provider, provider_event_id)` + `ON CONFLICT DO NOTHING` |
| Two-phase transaction | Payment session intent → provider call → session persist |
| Conditional state transitions | `PaymentRepository` and `OrderRepository` webhook writes |
| Identity-map hygiene | `populate_existing=True`, `synchronize_session=False` |
| Test isolation | `TRUNCATE ... RESTART IDENTITY CASCADE` |
