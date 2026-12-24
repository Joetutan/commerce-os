# Commerce-OS

A modular e-commerce platform for **inventory management** and **order orchestration**. Transactions are handled by a third-party provider.

> Early development — core commerce domains and provider-hosted payments are implemented; see the roadmap for what comes next.

## Domains

- **Orders** - lifecycle, line items, pricing snapshots, state transitions.
- **Cart** - pre-checkout intent: mutable line items, live pricing, conversion to an order.
- **Inventory** - stock levels, reservations, releases, availability.
- **Transactions** - payment sessions and webhooks via a third-party provider.
- **Catalog** - products, variants, pricing. Public read-only routes plus admin CRUD.
- **Identity** - accounts, authentication, and roles.

## Stack

Python 3.13+ · FastAPI · Pydantic v2 · SQLAlchemy 2.x · Alembic · PyJWT · uv · Ruff · pytest

## Quick start

```bash
uv sync
touch .env   # DATABASE_URL, REDIS_URL, JWT_SECRET
uv run fastapi dev app/main.py
```

Docs at `http://127.0.0.1:8000/docs`.

## Layout

```
app/api/          routers
app/configs/      settings, database, security
app/models/       SQLAlchemy models
app/repository/   persistence
app/schemas/      request/response models
app/service/      business rules and orchestration
app/utils/        shared helpers
migrations/       Alembic migrations
tests/            test suite
docs/             developer cheatsheet
```

## Commands

```bash
uv run pytest -q                    # tests
uv run ruff check .                 # lint
uv run ruff format .                # format
uv run alembic upgrade head         # migrations
uv run alembic revision --autogenerate -m "change"
```

CI runs lint, format checks, and tests on Python 3.13 and 3.14.

See [`docs/dev-cheatsheet.md`](docs/dev-cheatsheet.md) for the full daily toolbox: settings, Docker, SQLAlchemy, Alembic, testing, auth checks, and troubleshooting.

Testing: [`docs/testing.md`](docs/testing.md) covers the auth, catalog, catalog admin, cart, order, order admin, inventory, and payment suites, including hosted sessions and signed webhooks; [`docs/testing-waitlist.md`](docs/testing-waitlist.md) tracks future coverage.

Catalog: [`docs/catalog-todo.md`](docs/catalog-todo.md) tracks the remaining catalog follow-ups; public search, filters, and sorting are implemented and documented in [`docs/catalog-search-todo.md`](docs/catalog-search-todo.md), with manual walkthrough examples in [`docs/manual-test-data.md`](docs/manual-test-data.md).

Cart: [`docs/cart-todo.md`](docs/cart-todo.md) documents phase one.

Orders: [`docs/orders-todo.md`](docs/orders-todo.md) documents checkout, lifecycle, and the admin transitions.

Payments: [`docs/payments-overview.md`](docs/payments-overview.md) maps the checkout → payment → confirmation/expiry flow; [`docs/payments-todo.md`](docs/payments-todo.md) records the decisions and deferred work.

Inventory: [`docs/inventory-todo.md`](docs/inventory-todo.md) documents stock levels, reservations, and the admin inventory API; the public availability read is implemented and documented in [`docs/public-availability-todo.md`](docs/public-availability-todo.md).

Sessions: [`docs/sessions-and-concurrency.md`](docs/sessions-and-concurrency.md) maps request-scoped sessions, transaction boundaries, and the concurrency trade-offs behind the cart and inventory.

Database concepts: [`docs/database-concepts.md`](docs/database-concepts.md) summarizes the schema invariants, conditional updates, upserts, transactions, and locking used in this phase.

## Configuration

Set in `.env` (git-ignored):

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | SQLAlchemy connection string. |
| `REDIS_URL` | Redis connection string (required by settings). |
| `JWT_SECRET` | Token signing key. |
| `PAYMENT_PROVIDER` | `stripe` or `fake`; empty disables payments. |
| `PAYMENT_PROVIDER_API_KEY` | Stripe secret key (required for `stripe`). |
| `PAYMENT_PROVIDER_WEBHOOK_SECRET` | Webhook signature verification (required for `stripe`). |
| `PAYMENT_SUCCESS_URL` | Redirect target after a completed checkout. |
| `PAYMENT_CANCEL_URL` | Redirect target after a cancelled checkout. |

Payment settings are optional so the app boots without provider credentials. The Stripe adapter validates its keys when it is constructed, and tests use `PAYMENT_PROVIDER=fake` with no network calls.

## Roadmap

- [x] Scaffold and CI
- [x] Database session and Alembic baseline
- [x] JWT authentication
- [x] Catalog models and public routes
- [x] Catalog admin endpoints
- [x] Cart phase one
  - [x] `carts` and `cart_items` models + migration
  - [x] Cart routes: read, add, update, remove
  - [x] Live pricing and totals
  - [x] Single-catalog binding
  - [x] Cart happy-path tests
- [x] Orders and checkout (convert cart to order)
- [x] Order state machine, ordering, and cancel
- [x] Admin order list, detail, and transition
- [x] Inventory stock levels
- [x] Inventory reservations
  - [x] `inventory` model + migration with open-order backfill
  - [x] Admin list, detail, set, and adjust routes
  - [x] Advisory cart availability check
  - [x] Checkout reservation; cancel release; fulfill consume
  - [x] Admin inventory and integration tests
  - [x] [Public availability read](docs/public-availability-todo.md) (phase 2)
- [x] Provider integration and webhooks
  - [x] Payment provider abstraction (Stripe + fake)
  - [x] Hosted checkout sessions
  - [x] Signed webhook handling
  - [x] Payment lifecycle (confirm, fail, expire)
  - [x] Paid-to-fulfil gate and cancel guards
- [ ] Refunds and automatic payment reconciliation
- [ ] Multi-currency pricing and conversion

## License

TBD.
