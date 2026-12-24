# Catalog Todo

Status of the Catalog domain. Public reads and admin writes are in place; the remaining items are follow-ups.

## Current state

- Models: `Catalog`, `Product`, `ProductVariant`, `ProductStatus` (draft / active / archived). `Product.brand` is a required `String(255) NOT NULL` column; create/update trim it, blank values return `422`, and public/admin product responses include it.
- A catalog owns exactly one ISO 4217 `currency`; products belong to a catalog and variants inherit its currency. Variants do not store a currency.
- Public routes: `GET /api/v1/catalog/products` lists active products with `limit`/`offset`; optional `key_word`, `brand`, `catalog_id`, `min_price`, `max_price`, `available`, and `sort` filter or order the page and its filtered `total`. `GET /api/v1/catalog/product/{slug}` and `GET /api/v1/catalog/variant/{sku}` return active rows; inactive rows return `404`.
- Public query surface: `key_word` is a case-insensitive substring match over product name, slug, description, brand, and variant SKU/name; `brand` is an exact case-insensitive match; price bounds compare inclusive `min_price`/`max_price` against `MIN(variant.price)`; `available` requires at least one sellable variant (untracked counts as sellable); `sort` accepts `name` (default), `newest`, `price_asc`, and `price_desc`, with `Product.id` as the final tiebreak.
- There is no `currency` query param: each catalog owns one currency, `catalog_id` scopes the list, and `min_price`/`max_price` cover price filtering.
- Admin routes live under `/api/v1/admin/catalog` with router-level `Depends(require_admin)`.
- Creating a product always produces a `draft`; publishing and archiving are separate `PATCH` actions.
- Admin create accepts no nested variants; each variant is added through its own route.
- Admin list supports `limit`/`offset` and repeated `status` filters.

## Admin endpoints

### Catalogs

- [x] `POST /catalogs` - create a catalog with a validated ISO 4217 `currency`. `201`.
- [x] `GET /catalogs` - list catalogs with `limit`/`offset`.
- [x] `GET /catalogs/{catalog_id}` - fetch a catalog by id.
- [ ] `PATCH /catalogs/{catalog_id}` - rename only; `currency` stays immutable because changing it re-denominates every price.

### Products

- [x] `POST /products` - create a draft product under an existing `catalog_id`. Requires `brand` (trimmed, 1–255 characters); missing or blank values return `422`. `201`; unknown catalog returns `404`.
- [x] `GET /products` - list products in any status with `limit`/`offset` and optional repeated `status` filters.
- [x] `GET /products/{product_id}` - fetch a product by id in any status, including variants.
- [x] `PATCH /products/{product_id}` - partial update of `slug`, `name`, `brand`, and `description`. Explicit `brand: null` returns `422`.
- [x] `PATCH /products/{product_id}/publish` - requires at least one variant; returns `409` otherwise.
- [x] `PATCH /products/{product_id}/archive` - move a product to `archived`.
- [x] `DELETE /products/{product_id}` - `204`; cascades variants.

### Variants

- [x] `POST /products/{product_id}/variants` - add a variant to an existing product. `201`.
- [x] `PATCH /products/{product_id}/variants/{variant_id}` - partial update of `sku`, `name`, `price`, and `attributes`. A `currency` field is rejected with `422`.
- [x] `DELETE /products/{product_id}/variants/{variant_id}` - `204`.
- [ ] Reject deleting the last variant of an active product.

## Supporting work

- [x] Admin repository lookups by id that ignore status; public lookups stay active-only.
- [x] Duplicate `slug` and `sku` return `409`.
- [x] Reuse the public response schemas with `status` populated.
- [x] Router-level `require_admin` (`401` without a token, `403` for customers).
- [x] Admin happy-path suite in `tests/test_catalog_admin.py`.
- [ ] Negative admin tests: `401`, `403`, `404`, `409`, `422`.
- [ ] Status transition matrix; publish and archive currently accept most transitions.
- [ ] Reject explicit `null` for non-nullable update fields; it currently reaches the validators or database and returns `500`.
- [ ] Admin variant listing route if a future UI needs to fetch variants without the product.

## Public follow-ups

- [ ] Add product context to `VariantResponse` (`product_id`, `product_name`, `product_slug`) if Cart needs it to render a line.
- [ ] Decide whether the public `ProductResponse` should keep `status`, since it is always `"active"`.
- [x] Search, filters, and sorting for the public product list; implemented and documented in [`catalog-search-todo.md`](catalog-search-todo.md), with manual examples in [`manual-test-data.md`](manual-test-data.md).
- [x] "Filter by currency or price range" follow-up: closed. There is no separate `currency` param because each catalog owns one currency and `catalog_id` scopes the list; price range filtering uses `min_price`/`max_price` against `MIN(variant.price)`.
- [x] Public per-SKU availability read; implemented and documented in [`public-availability-todo.md`](public-availability-todo.md).

## Future changes

- [ ] Change product creation to add a default variant on create (`POST /products`) and add a constraint that every product must have at least one variant. Once enforced, catalog search no longer needs "does a variant exist?" edge cases for price and availability behavior.

## Known gaps

- [ ] No inventory linkage; stock and reservations belong to the Inventory domain.
- [ ] No image or media fields on products.
- [ ] No cart integration yet; Cart will reference variants and read live pricing.
