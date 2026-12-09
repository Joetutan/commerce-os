# Sessions and Concurrency

How Commerce-OS uses SQLAlchemy sessions, where transaction boundaries live, and which concurrency problems the current design does and does not handle.

Scope: current code (`app/configs/db_connection.py`, repositories, services, cart phase one, inventory, orders, and payments). Payment-specific boundaries are also mapped in [`payments-overview.md`](payments-overview.md). The goal is a mental model, not an exhaustive SQLAlchemy manual.

---

## 1. The pieces

```text
process
├── get_engine()            cached, one Engine + connection pool
├── get_session_factory()   cached, one sessionmaker bound to that engine
└── request
    ├── get_db()            new Session, closed at teardown
    ├── repository          takes the Session
    └── service             owns business rules and commit/rollback
```

`app/configs/db_connection.py`:

```python
@cache
def get_engine() -> Engine:
    return create_engine(get_settings().database_url, pool_pre_ping=True)


@cache
def get_session_factory() -> sessionmaker[Session]:
    return sessionmaker(
        bind=get_engine(),
        autoflush=False,
        expire_on_commit=False,
    )


def get_db() -> Generator[Session]:
    db = get_session_factory()()
    try:
        yield db
    finally:
        db.close()
```

| Setting | Why |
| --- | --- |
| `@cache` on engine/factory | One pool per process. Creating an engine per request leaks connections. |
| `pool_pre_ping=True` | Discard a pooled connection that died (DB restart, idle timeout) instead of failing the request. |
| `autoflush=False` | Queries never push half-built writes to the database. Writes happen only at an explicit `flush()` or `commit()`. |
| `expire_on_commit=False` | After a service commits, it can still read the object to build the response. No surprise `SELECT` and no detached-instance errors. |
| `get_db()` closes in `finally` | The connection returns to the pool even when the route raises. |

`get_db` is a FastAPI dependency. Within one request, the result is cached, so `get_current_user` and the route's service receive **the same** `Session` even though both declare `Depends(get_db)`.

A session is request-scoped. Never pass it to a background task, another thread, or a websocket that outlives the request.

The pool is **per process**. With multiple uvicorn workers or pods, each process has its own pool. Nothing in the code sets pool size, so SQLAlchemy defaults apply.

---

## 2. A request end to end

```text
GET /api/v1/cart
  │
  ├─ Depends(get_db)             Session created
  ├─ Depends(get_current_user)   reuses that Session, SELECT users
  ├─ CartService.get_cart()
  │    ├─ SELECT cart + items + variant + product
  │    └─ maybe INSERT cart, then COMMIT
  └─ response built from ORM objects
  │
  └─ teardown: Session.close() → connection back to pool
```

Two things worth noticing:

- The auth lookup and the cart lookup share one session and one transaction (unless something commits in between).
- `GET /cart` creates a cart on first call. `GET` is idempotent in effect (repeat calls converge on the same cart) but not **safe**, because it writes.

---

## 3. Transaction boundaries

SQLAlchemy starts a transaction implicitly on the first SQL statement. `commit()` flushes pending changes and ends the transaction; `rollback()` discards and ends it.

The project rule:

- **Repository**: `add`, `flush`, `delete`. `flush()` sends SQL and surfaces constraint errors, but does not end the transaction.
- **Service**: decide, then `commit()`; on error, `rollback()` and translate the exception.
- **Route**: thin. No commits.

```python
# repository: make the write visible, do not commit
def create_cart(self, user_id: UUID) -> Cart:
    cart = Cart(user_id=user_id)
    self.db.add(cart)
    self.db.flush()
    return cart


# service: business check, then the transaction boundary
def create_cart(self, user_id: UUID) -> Cart:
    try:
        cart = self.repository.create_cart(user_id=user_id)
        self.repository.commit()
        return cart
    except IntegrityError:
        self.repository.rollback()
        ...
```

A single request can contain **more than one** transaction. The cart get-or-create commits first; the add-item commit comes after. Another request can interleave between them. The design tolerates that because the database constraints hold the invariants (one cart per user, one line per variant).

Payment session creation is the deliberate multi-transaction case. It locks the order and commits a `creating` intent, calls the provider with **no transaction open**, then persists the session in a second transaction. The provider's latency never holds the order lock or a database connection; the trade-off is a stale `creating` row if the process dies between the two commits (manual recovery in the current scope).

`autoflush=False` means `commit()` is still a flush point, and `flush()` is explicit. It does **not** mean writes are deferred until commit if you call `flush()` yourself.

---

## 4. The identity map and "no expiry"

Within one session, a row maps to exactly one Python object:

```python
a = session.scalar(select(Cart).where(Cart.id == cart_id))
b = session.scalar(select(Cart).where(Cart.id == cart_id))
assert a is b  # identity map
```

Because `expire_on_commit=False`, after `commit()` the object keeps its loaded attributes:

```python
cart = service.get_cart(user_id)
service.repository.commit()
cart.id  # still available, no reload
cart.items  # still the collection loaded before the commit
```

That is convenient for building responses, but it has a sharp edge:

```python
cart = repository.get_cart_by_user(user_id)  # cart.items loaded: []
repository.add_item(cart_id=cart.id, variant_id=variant.id, quantity=1)
repository.commit()
len(cart.items)  # 0 — the collection was loaded before the insert
```

Inserting a row by foreign key does not patch an already-loaded collection. Options:

1. Insert through the relationship: `cart.items.append(item)`.
2. Re-query with `.execution_options(populate_existing=True)`.
3. `session.expire_all()` before reading again.

`rollback()` is different: it always expires objects in the session. After a rollback, the next attribute access reloads from the database.

Core statements do not go through the ORM's attribute tracking:

```python
update(CartItem).where(...).values(quantity=CartItem.quantity + 1)
```

The row changes, but a `CartItem` already loaded in the session may still hold the old value. SQLAlchemy's `synchronize_session` (enabled by default for `Session.execute`) tries to keep loaded objects in sync; a `populate_existing` re-query makes it deterministic.

---

## 5. Concurrency fundamentals

Two requests use two sessions, two connections, and two transactions. They can run in parallel:

- FastAPI runs `def` endpoints in a threadpool, so one process still serves routes concurrently.
- Multiple workers or pods add more parallelism.
- A single cart per user does **not** serialize requests. It only guarantees one cart row.

The three properties that get confused:

| Property | Question | Example |
| --- | --- | --- |
| Atomicity | Is the change all-or-nothing? | `UPDATE ... SET quantity = quantity + 1` is one indivisible statement |
| Isolation | Can concurrent transactions see each other's half-done work? | Postgres default `READ COMMITTED`: each statement sees the latest committed data |
| Idempotency | Does replaying the same request change the outcome? | `SET quantity = 3` is idempotent; `quantity = quantity + 3` is not |

### Postgres behaviors to rely on

- **Unique index**: an insert that conflicts with an uncommitted row **blocks** until that transaction ends. If it commits, the insert raises a unique violation. If it rolls back, the insert succeeds.
- **`UPDATE` row lock**: the first update locks the row until commit. A second update waits, then applies its expression to the committed value.
- **`READ COMMITTED`**: a `SELECT` does not lock. A later `UPDATE` in the same transaction can still overwrite a value another transaction committed in between.

---

## 6. Where cart operations overlap

### 6.1 First cart request for a user

Two requests both find no cart and both insert.

```text
unique (user_id) protects the row

A: SELECT cart → none
B: SELECT cart → none
A: INSERT cart, COMMIT
B: INSERT cart → IntegrityError
B: rollback, SELECT cart → A's cart
```

Handled by `unique(user_id)` plus the retry in `create_cart`. The result is one cart, no error.

### 6.2 Two adds for a variant that is not in the cart

```text
unique (cart_id, variant_id) protects the row

A: SELECT item → none
B: SELECT item → none
A: INSERT item(quantity=1), COMMIT
B: INSERT item → IntegrityError
B: rollback, SELECT item → A's row
B: quantity = quantity + 1  → 2
```

Handled by `unique(cart_id, variant_id)` plus the `IntegrityError` retry. Without the retry, the loser gets a `500` or a misleading `409`.

### 6.3 Two adds for a variant that is already in the cart

There is no unique violation here, because no insert happens.

```text
start quantity = 2

A: SELECT → 2
B: SELECT → 2
A: UPDATE SET quantity = 3   (Python computed 2 + 1)
B: UPDATE SET quantity = 3   (Python computed 2 + 1)
final = 3                    should be 4
```

This is a **lost update**. Silent, no error, no log. The unique constraint cannot help.

The fix is an atomic delta, not a lock:

```python
# ORM assignment: value computed in Python → lost update
item.quantity += data.quantity

# SQL expression: value computed by the database → atomic
update(CartItem).where(...).values(quantity=CartItem.quantity + data.quantity)
```

With the SQL expression, the second `UPDATE` waits for the row lock and recomputes against the committed value:

```text
A: UPDATE quantity = quantity + 1 → 3, lock held
B: UPDATE quantity = quantity + 1 → waits
   A commits
   B recomputes on 3 → 4
```

`CartRepository.increment_item` uses the SQL-expression form, so the cart no longer has this lost-update window.

### 6.4 Quantity cap

Checking the cap in Python has the same race:

```python
if item.quantity + add > 99:  # both requests pass at 98
    raise ...
item.quantity += add
```

Put the limit in the statement that writes:

```sql
UPDATE cart_items
SET quantity = quantity + 2
WHERE cart_id = ... AND variant_id = ... AND quantity + 2 <= 99;
```

`rowcount == 0` then means either "no such line" or "cap exceeded", which the caller distinguishes.

### 6.5 Idempotency of retries

| Operation | SQL | Replay |
| --- | --- | --- |
| Add to cart (delta) | `quantity = quantity + q` | adds again |
| Set quantity (absolute) | `quantity = q` | same result |

`POST /cart/items` is a delta by design ("add 2 more"), so a retried request double-adds. That is acceptable for phase one; idempotency keys belong with Orders, where a duplicate means a duplicate charge. `PATCH /cart/items/{item_id}` uses an absolute quantity and is naturally idempotent.

### 6.6 Catalog binding

A cart may hold lines from only one catalog. A Python `if cart.catalog_id is None` followed by a write has the same two-writer race as the quantity cap, so the bind is a compare-and-set:

```sql
UPDATE carts
SET catalog_id = :catalog_id
WHERE id = :cart_id
  AND (catalog_id IS NULL OR catalog_id = :catalog_id);
```

`rowcount == 0` means the cart already belongs to another catalog; return `409`. The first add wins, and a repeat add from the same catalog still matches. The binding is compared by catalog id, not currency, and is reset when the cart empties (`no items <=> catalog_id IS NULL`).

### 6.7 Inventory reserve, release, and consume

Checkout and the order lifecycle apply the same conditional-update pattern outside the cart. Each stock write carries its guard in the `WHERE`, so two transactions cannot both pass a read-then-write check:

```sql
-- reserve: hold stock for a pending/confirmed order
UPDATE inventory
SET reserved = reserved + :qty
WHERE variant_id = :variant_id AND on_hand - reserved >= :qty;

-- release: cancel returns the hold
UPDATE inventory
SET reserved = reserved - :qty
WHERE variant_id = :variant_id AND reserved >= :qty;

-- consume: fulfillment removes physical stock and its hold
UPDATE inventory
SET on_hand = on_hand - :qty, reserved = reserved - :qty
WHERE variant_id = :variant_id AND reserved >= :qty;
```

- A returned row means the guard held; no row means insufficient stock or an untracked variant, which callers translate to `409` or a no-op.
- Multi-line checkout, cancel, and fulfill sort by `variant_id` before updating, so overlapping orders acquire row locks in the same order and cannot deadlock.
- The status change and the stock change share one transaction and one commit. A failed release or consume rolls back the status change too.
- The conditional status update is the single-winner guard, so a double cancel or double fulfill cannot apply stock twice.

### 6.8 Payment sessions and webhooks

Payment session creation uses two transactions around a network call:

```text
TX1  lock order row; INSERT payments(creating);
     orders.payment_status=pending; COMMIT
     provider.create_checkout_session(...)      no DB transaction
TX2  UPDATE payments SET session/url/status
     WHERE id=... AND status='creating'; COMMIT
```

- The order row lock serializes two "start payment" requests. The partial unique index `uq_payments_one_open_per_order` is the backstop if both get past the lookup.
- TX2 is conditional on `status='creating'`. A late or duplicate caller gets `rowcount == 0` and rejects instead of overwriting a newer attempt.
- A provider failure between TX1 and TX2 marks the attempt `failed`; the order stays `pending` with stock reserved, so a new attempt can be created.

Webhooks invert the pattern: one transaction, because the idempotency guard and the state changes must commit together.

```text
BEGIN
  INSERT payment_events ... ON CONFLICT DO NOTHING
  if no row: duplicate -> COMMIT, no side effects
  resolve payment/order; validate amount and currency
  UPDATE payments ... WHERE status IN (open statuses)
  UPDATE orders   ... WHERE status = expected
  release stock on expiry
COMMIT
```

- The unique `(provider, provider_event_id)` makes duplicate delivery a no-op. Without it, two identical deliveries could both update and both release stock.
- Conditional payment and order updates resolve success-vs-expiry races. The loser records `processing_error`; it does not overwrite the winner.
- A failed application still commits the event row and returns `200`, so the provider does not retry. `processing_error` is the audit/reconciliation hook.

---

## 7. Decisions and why

| Decision | Why |
| --- | --- |
| Session per request, closed in `finally` | No cross-request state, no leaked connections. |
| `autoflush=False` | Explicit writes; a read endpoint cannot accidentally flush a partial object graph. |
| `expire_on_commit=False` | Services can commit and then build a response without extra queries. |
| Repository flushes, service commits | Constraint errors surface inside the service's `try`, where they can be translated to HTTP errors. |
| Lazy cart creation | Registration stays an auth concern; existing users get carts; guests remain possible later. |
| `unique(user_id)` + retry | The database guarantees one cart even when two first requests race. |
| `unique(cart_id, variant_id)` | One line per variant per cart; also provides the conflict target for a future upsert. |
| Insert-first, retry as increment | Readable happy path; the rare race is explicit in the `except`. |
| Totals computed at read time | No denormalized price or total columns to go stale; catalog is the source of truth. |
| Catalog binding at first add | The variant supplies the catalog; comparing ids (not currencies) rejects two same-currency catalogs that price differently. |
| Single-currency assumption | Phase one is single-currency: currency is snapshotted from the catalog, never converted, and mixed carts are rejected at checkout. Multi-currency is deferred. |
| `GET /cart` may create | Simpler than a nullable cart id; idempotent in effect, but not a "safe" HTTP method. |
| `POST` is a delta, `PATCH` is absolute | Matches user intent: "add two more" versus "make it two". `PATCH` is replay-safe; `POST` is not. |
| Bulk `DELETE` + `rowcount` | One statement, no fetch, and `rowcount == 0` maps cleanly to `404`. |
| Mutations return the full cart | The client never needs a follow-up `GET`, and the response is computed from committed state. |
| Conditional `UPDATE ... WHERE` for stock | The guard and the write are one statement, so there is no read-modify-write lost update. |
| Sort `variant_id` before stock writes | Deterministic lock order avoids deadlocks across overlapping orders. |
| One transaction for status + stock | A failed release or consume rolls back the transition; status and stock cannot diverge. |
| Split transaction around the provider call | Keeps network latency out of the order lock and DB connection; a crash can leave a stale `creating` row. |
| Webhook event id + conditional writes | Duplicate and racing deliveries are resolved by the database, not application checks. |

---

## 8. Deliberately deferred

| Not doing yet | When it matters |
| --- | --- |
| Cart-row lock for increments | Checkout already locks the cart row; per-line increments stay atomic instead. |
| Cart-line upsert | Cart still uses insert/retry; admin inventory `PATCH` already uses `ON CONFLICT DO UPDATE`. |
| `Idempotency-Key` storage | Orders/checkout, where retries must not duplicate side effects. |
| `SERIALIZABLE` isolation | Only for multi-row invariants that constraints cannot express. |
| Multi-currency carts | When catalog and checkout support more than one currency. |
| Per-order reservation ledger | Phase 2; phase one keeps one `reserved` counter per variant. |
| Reservation expiry job | Phase 2; abandoned `pending` orders hold stock until cancelled. |
| Automatic payment reconciliation | A stale `creating` row or failed webhook application currently needs manual recovery. |
| Payment outbox/replay | Provider webhooks are trusted to retry; failed applications are only recorded. |

---

## 9. Practical checklist

When adding a route or a repository method:

1. Do not create or share sessions inside services. Take the one `get_db` provides.
2. Commit in the service, not the route.
3. Call `flush()` in the repository when you need the generated id or want a constraint error before commit.
4. On `IntegrityError`, `rollback()` first; the session is unusable until you do.
5. If you insert a child by foreign key, either append through the relationship or re-query with `populate_existing=True`.
6. For counters and balances, write SQL expressions (`quantity = quantity + q`), not Python `+=`.
7. Put limit and status conditions in the same `WHERE` as the write.
8. Return the full cart from mutations so the client never needs a follow-up read.
9. For every mutation, ask: if the client retries this, is the outcome still correct?
10. For stock counters, put the availability guard in the `WHERE` and treat `rowcount`/`RETURNING` as the result.
11. Sort ids before a multi-row stock update so concurrent orders take locks in the same order.
12. Never commit between a status change and its stock effect; one transaction, one commit.

---

## 10. Testing notes

- API tests use `TestClient`, which runs the real `get_db`; `tests/conftest.py` truncates tables before each test.
- `db_session` creates a separate `Session` for direct assertions. It uses its own connection, so it only sees committed state.
- The truncate list is explicit: `order_items, orders, cart_items, carts, inventory, product_variants, products, catalogs, users`, with `RESTART IDENTITY CASCADE`.
- Cart coverage lives in `tests/test_cart_mvp.py` (22 tests); order coverage is in `tests/test_order_mvp.py` (19) and `tests/test_order_admin_mvp.py` (21). Inventory coverage is in `tests/test_inventory_admin.py` (19) and `tests/test_inventory_integration.py` (16). Payment coverage is in `tests/test_payment_session.py` (22) and `tests/test_payment_webhook.py` (22). The cart suite exercises the delta/absolute split at the API level:

```python
# delta: two calls add twice
client.post("/api/v1/cart/items", json={"variant_id": v, "quantity": 1})
client.post("/api/v1/cart/items", json={"variant_id": v, "quantity": 1})
assert get_quantity() == 2

# absolute: two calls converge
client.patch(f"/api/v1/cart/items/{item_id}", json={"quantity": 3})
client.patch(f"/api/v1/cart/items/{item_id}", json={"quantity": 3})
assert get_quantity() == 3
```

Reproducing the true interleaved race needs two sessions/threads and a barrier between `SELECT` and `INSERT`. That is worth doing once, not on every test.

---

## 11. Known gaps

- No test drives two concurrent requests through both branches. The insert/retry and increment paths are covered individually through the API, but not the interleaved race.
- The `IntegrityError` catch in `add_item` is broad. A foreign-key failure (for example, the variant disappearing between the active check and the insert) would fall through to `increment_item` and surface as `409 "Quantity limit exceeded"`.
- `Cart.updated_at` does not move when only `cart_items` change; item mutations do not touch the parent row.
- `cart_id` carries an index that duplicates the leading column of `unique(cart_id, variant_id)`. Harmless, but a future migration could drop it.
- Multi-currency is unsupported by decision: the order snapshots the catalog currency, no conversion is performed, and checkout rejects a mixed cart. Deferred.
- Inventory keeps one `reserved` counter per variant, not a per-order ledger, and has no expiry job. Abandoned `pending` orders hold stock until cancelled. Deferred.
- The inventory race is covered sequentially (first checkout wins, second gets `409`); a true two-session interleaved race remains on the waitlist.
- A payment left in `creating` after a crash has no automatic sweep. It blocks new sessions for that order until an operator marks it failed manually or reruns the provider call with the same idempotency key.
- A webhook that cannot be applied is stored with `processing_error` and returns `200`; there is no local retry, dead-letter queue, or replay job.
- The cart has no whole-cart clear endpoint (`DELETE /api/v1/cart`); clients remove lines one at a time.
- Cart migrations are `ebc621a337d9` (tables) and `1eaef2e0039f` (catalog binding + backfill); `alembic check` is clean because `migrations/env.py` imports the cart model.

---

## 12. One-paragraph summary

Each request gets its own session and transaction; services commit, repositories flush. `expire_on_commit=False` keeps objects readable after commit but means loaded collections can go stale, so either mutate through relationships or re-query with `populate_existing`. Concurrent requests are independent transactions, so the database constraints (`unique(user_id)`, `unique(cart_id, variant_id)`, `quantity > 0`, `reserved <= on_hand`, the partial payment index, and the unique event id) are the only real guarantees; application-level `if` checks can race. Use retries for insert races, SQL expressions for counter updates, conditions in the same `WHERE` for caps, and keep delta semantics (non-idempotent) separate from absolute set semantics (idempotent). Inventory follows the same rules: conditional `UPDATE ... WHERE` for reserve/release/consume, sorted ids for multi-line writes, and one transaction covering both the status change and its stock effect. Payments add one deliberate split: the provider call runs between two commits so it never holds the order lock, and the webhook compensates by applying the event id and all state changes in one transaction.
