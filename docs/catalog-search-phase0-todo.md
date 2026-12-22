# Catalog Search Phase 0 Todo

Detailed breakdown of Phase 0 from [`catalog-search-todo.md`](catalog-search-todo.md).

Phase 0 is **scaffolding only**: add the sort enum and turn the repository's
single active filter into a `criteria` list. There is no route or service change,
no query param, and no behavior change. Each query param is added end-to-end
(route → service → repository + tests) in its own later phase, so the API never
accepts a filter it does not apply. There is no `501` guard.

Nothing here is implemented yet. Every checkbox starts open.

## Goal

After Phase 0:

- `ProductSort` exists in `app/models/catalog_model.py` for Phase 7 to use.
- `CatalogRepository.get_active_products` builds its `WHERE` from a `criteria`
  list; the SQL and the signature are unchanged.
- No route, service, schema, migration, or response change.
- Catalog suite stays at 16 tests; full suite stays at 191.

## Non-goals

- Adding any query param to the route, service, or repository signature.
- Applying search, brand, catalog scoping, price, or availability filters.
- Implementing `newest`, `price_asc`, or `price_desc` ordering.
- The required `brand` field (Phase 1), response changes, or any migration.

## Status

| Minor phase | Scope | State |
| --- | --- | --- |
| 0.1 | `ProductSort` enum | Open |
| 0.2 | Repository `criteria` list | Open |
| 0.3 | Verification and handoff | Open |

---

## Phase 0.1: `ProductSort` enum

**File:** `app/models/catalog_model.py`

Add the enum next to `ProductStatus`. It lives in models because every enum in
this repo does (`ProductStatus`, `OrderStatus`, `PaymentStatus`, `UserRole`),
and schemas and routes already import model enums. Nothing imports it until
Phase 7.

```python
class ProductSort(StrEnum):
    """Ordering for the public product list."""

    NAME = "name"
    NEWEST = "newest"
    PRICE_ASC = "price_asc"
    PRICE_DESC = "price_desc"
```

Tasks:

- [ ] Add `ProductSort` with the four values in the exact order above.
- [ ] No other changes; do not import it anywhere yet.

Done when: `uv run python -c "from app.models.catalog_model import ProductSort; print([m.value for m in ProductSort])"`
prints `['name', 'newest', 'price_asc', 'price_desc']`, and the existing suite
still passes (191).

## Phase 0.2: repository `criteria` list

**File:** `app/repository/catalog_repository.py`

Replace the single `active_filter` variable with a `criteria` list shared by the
page and count queries. This is the hook later phases append to. The method
signature and the SQL are unchanged.

```python
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models.catalog_model import Product, ProductStatus, ProductVariant


class CatalogRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get_active_products(self, limit: int, offset: int) -> tuple[list[Product], int]:
        criteria = [Product.status == ProductStatus.ACTIVE]

        statement = (
            select(Product)
            .where(*criteria)
            .order_by(Product.name, Product.id)
            .limit(limit)
            .offset(offset)
        )
        items = list(self.db.scalars(statement).all())
        total = (
            self.db.scalar(select(func.count()).select_from(Product).where(*criteria))
            or 0
        )
        return items, total
```

Tasks:

- [x] Replace `active_filter` with the `criteria` list in both the page and
      count queries.
- [x] Keep the signature `get_active_products(self, limit: int, offset: int)`.
- [x] Do not import `ProductSort` yet; ruff would flag it as unused.
- [x] Leave `get_product` and `get_variant` untouched.

Done when: existing catalog tests pass unchanged; no new tests in this minor
phase.

## Phase 0.3: verification and handoff

Tasks:

- [x] Run the commands below and confirm the expected counts.
- [x] Do not edit `docs/testing.md`: no tests were added, so counts stay
      catalog 16 / full 191.

```bash
uv run pytest tests/test_catalog_mvp.py -q
uv run pytest -q
uv run ruff check app tests migrations
uv run ruff format --check app tests migrations
uv run alembic check
```

Done when:

- catalog suite: 16 passed
- full suite: 191 passed
- `ruff check` and `ruff format --check` clean
- `alembic check` reports no new upgrade operations

## Roll-up checklist

- [x] 0.1 `ProductSort` enum in models
- [x] 0.2 repository `criteria` list, signature unchanged
- [x] 0.3 verification commands clean; counts unchanged

## Handoff to Phase 1 and Phase 2

Phase 1 (brand field) adds the required `brand` column and API field on
products; it does not add a query param. See Phase 1 in
[`catalog-search-todo.md`](catalog-search-todo.md).

Phase 2 (catalog scoping) is the first phase that touches the API surface: it
appends `Product.catalog_id == catalog_id` to `criteria` and adds the
`catalog_id` param to the route and service in the same change. Every later
query phase follows the same pattern: add one param end-to-end with its tests.
