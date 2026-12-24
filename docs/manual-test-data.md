# Manual Test Data

Sample users, products, variants, carts, inventory, orders, and payments for exercising the auth, catalog, cart, inventory, order, and payment routes by hand.

Assumes the API is running at `http://127.0.0.1:8000` and the database is migrated:

```bash
docker compose up -d
uv run alembic upgrade head
uv run fastapi dev app/main.py
```

Set a base URL for the commands below:

```bash
BASE=http://127.0.0.1:8000
```

`jq` is used to pull IDs out of responses. If you do not have it, copy the `id` values manually.

---

## 1. User profiles

| Alias | Username | Email | Password | Role |
| --- | --- | --- | --- | --- |
| admin | `admin` | `admin@example.com` | `AdminPass123!` | `admin` |
| alice | `alice` | `alice@example.com` | `CustomerPass123!` | `customer` |
| bob | `bob` | `bob@example.com` | `CustomerPass123!` | `customer` |

Public registration always creates a `customer`. Promote the admin afterwards.

### Register

```bash
curl -sS -X POST "$BASE/api/v1/auth/register" \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","email":"admin@example.com","password":"AdminPass123!"}'

curl -sS -X POST "$BASE/api/v1/auth/register" \
  -H 'Content-Type: application/json' \
  -d '{"username":"alice","email":"alice@example.com","password":"CustomerPass123!"}'

curl -sS -X POST "$BASE/api/v1/auth/register" \
  -H 'Content-Type: application/json' \
  -d '{"username":"bob","email":"bob@example.com","password":"CustomerPass123!"}'
```

### Promote the admin

```bash
uv run python -c "
from app.configs.db_connection import get_session_factory
from app.models.user_model import User, UserRole

session = get_session_factory()()
user = session.query(User).filter_by(email='admin@example.com').one()
user.role = UserRole.ADMIN
session.commit()
print(user.email, user.role)
"
```

SQL alternative (inside the Postgres container):

```bash
set -a && . ./.env && set +a

docker compose exec -T postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c \
  "update users set role = 'admin' where email = 'admin@example.com';"
```

The role is read from the database on each request, so the existing token still works after promotion.

### Get tokens

Login uses form data, with the email in the `username` field:

```bash
ADMIN_TOKEN=$(curl -sS -X POST "$BASE/api/v1/auth/login" \
  -d 'username=admin@example.com' -d 'password=AdminPass123!' | jq -r .access_token)

ALICE_TOKEN=$(curl -sS -X POST "$BASE/api/v1/auth/login" \
  -d 'username=alice@example.com' -d 'password=CustomerPass123!' | jq -r .access_token)
```

Check both profiles:

```bash
curl -sS "$BASE/api/v1/auth/me" -H "Authorization: Bearer $ADMIN_TOKEN"
curl -sS "$BASE/api/v1/auth/me" -H "Authorization: Bearer $ALICE_TOKEN"
```

---

## 2. Dataset

Every product is created as `draft`; variants are added afterwards, then published or archived.
`POST /products` does not accept nested variants — each one is added through its own route.

### Catalogs

A catalog owns exactly one currency; every product inherits it. Create one per currency.

| Slug | Name | Currency |
| --- | --- | --- |
| `us-store` | US Store | USD |
| `eu-store` | EU Store | EUR |

### Products

| Slug | Catalog | Name | Brand | Description | Final status |
| --- | --- | --- | --- | --- | --- |
| `classic-tee` | `us-store` | Classic Tee | Acme | Soft cotton crew neck | `active` |
| `everyday-hoodie` | `us-store` | Everyday Hoodie | Northwind | Fleece pullover hoodie | `draft` |
| `vintage-cap` | `us-store` | Vintage Cap | Acme | Washed cotton cap | `active` |
| `winter-scarf` | `eu-store` | Winter Scarf | Northwind | Wool blend scarf | `archived` |
| `sample-mug` | `us-store` | Sample Mug | Acme | 350 ml ceramic mug | `active` |
| `trail-sneaker` | `eu-store` | Trail Sneaker | Northwind | Lightweight trail sneaker | `active` |

`sample-mug` intentionally starts with no variants, so publishing it first returns `409`, then a variant is added and it is published.

### Variants

| SKU | Product | Name | Price | Catalog currency | Attributes |
| --- | --- | --- | --- | --- | --- |
| `TEE-BLK-S` | classic-tee | Black / Small | 19.99 | USD | `{"color":"black","size":"S"}` |
| `TEE-BLK-M` | classic-tee | Black / Medium | 19.99 | USD | `{"color":"black","size":"M"}` |
| `TEE-WHT-M` | classic-tee | White / Medium | 21.50 | USD | `{"color":"white","size":"M"}` |
| `HOODIE-GRY-M` | everyday-hoodie | Grey / Medium | 49.00 | USD | `{"color":"grey","size":"M"}` |
| `HOODIE-NVY-L` | everyday-hoodie | Navy / Large | 52.00 | USD | `{"color":"navy","size":"L"}` |
| `CAP-NVY-OS` | vintage-cap | Navy / One Size | 15.75 | USD | `{"color":"navy","size":"OS"}` |
| `SCARF-CML-OS` | winter-scarf | Camel / One Size | 24.00 | EUR | `{"color":"camel","size":"OS"}` |
| `MUG-CREAM-350` | sample-mug | Cream / 350 ml | 12.50 | USD | `{"color":"cream","capacity":"350ml"}` |
| `SNKR-WHT-42` | trail-sneaker | White / 42 | 89.00 | EUR | `{"color":"white","size":"42"}` |
| `SNKR-BLK-42` | trail-sneaker | Black / 42 | 95.00 | EUR | `{"color":"black","size":"42"}` |

Variants inherit their currency from the product's catalog. Do not send `currency` when creating or updating a variant; it is rejected with `422`.

---

## 3. Seed via the API

Run the whole block in one shell session so the ID variables survive.

```bash
BASE=http://127.0.0.1:8000
ADMIN_TOKEN="${ADMIN_TOKEN:?run the login step in section 1 first}"

catalog() {
  curl -sS -X POST "$BASE/api/v1/admin/catalog/catalogs" \
    -H "Authorization: Bearer $ADMIN_TOKEN" \
    -H 'Content-Type: application/json' \
    -d "$1" | jq -r .id
}

product() {
  # $1 catalog id, $2 slug, $3 name, $4 brand, $5 description
  curl -sS -X POST "$BASE/api/v1/admin/catalog/products" \
    -H "Authorization: Bearer $ADMIN_TOKEN" \
    -H 'Content-Type: application/json' \
    -d "$(jq -n --arg cid "$1" --arg slug "$2" --arg name "$3" \
      --arg brand "$4" --arg description "$5" \
      '{catalog_id: $cid, slug: $slug, name: $name, brand: $brand, description: $description}')" \
    | jq -r .id
}

variant() {
  curl -sS -X POST "$BASE/api/v1/admin/catalog/products/$1/variants" \
    -H "Authorization: Bearer $ADMIN_TOKEN" \
    -H 'Content-Type: application/json' \
    -d "$2" | jq -r .id
}
```

### Create catalogs and products

```bash
USD_CATALOG=$(catalog '{"slug":"us-store","name":"US Store","currency":"USD"}')
EUR_CATALOG=$(catalog '{"slug":"eu-store","name":"EU Store","currency":"EUR"}')

TEE=$(product "$USD_CATALOG" classic-tee "Classic Tee" "Acme" "Soft cotton crew neck")
HOODIE=$(product "$USD_CATALOG" everyday-hoodie "Everyday Hoodie" "Northwind" "Fleece pullover hoodie")
CAP=$(product "$USD_CATALOG" vintage-cap "Vintage Cap" "Acme" "Washed cotton cap")
MUG=$(product "$USD_CATALOG" sample-mug "Sample Mug" "Acme" "350 ml ceramic mug")
SCARF=$(product "$EUR_CATALOG" winter-scarf "Winter Scarf" "Northwind" "Wool blend scarf")
SNEAKER=$(product "$EUR_CATALOG" trail-sneaker "Trail Sneaker" "Northwind" "Lightweight trail sneaker")
```

### Add variants

Variants inherit the catalog currency and reject a `currency` field.

```bash
variant "$TEE" '{"sku":"TEE-BLK-S","name":"Black / Small","price":"19.99","attributes":{"color":"black","size":"S"}}'
variant "$TEE" '{"sku":"TEE-BLK-M","name":"Black / Medium","price":"19.99","attributes":{"color":"black","size":"M"}}'
variant "$TEE" '{"sku":"TEE-WHT-M","name":"White / Medium","price":"21.50","attributes":{"color":"white","size":"M"}}'

variant "$HOODIE" '{"sku":"HOODIE-GRY-M","name":"Grey / Medium","price":"49.00","attributes":{"color":"grey","size":"M"}}'
variant "$HOODIE" '{"sku":"HOODIE-NVY-L","name":"Navy / Large","price":"52.00","attributes":{"color":"navy","size":"L"}}'

variant "$CAP" '{"sku":"CAP-NVY-OS","name":"Navy / One Size","price":"15.75","attributes":{"color":"navy","size":"OS"}}'

variant "$SCARF" '{"sku":"SCARF-CML-OS","name":"Camel / One Size","price":"24.00","attributes":{"color":"camel","size":"OS"}}'

variant "$SNEAKER" '{"sku":"SNKR-WHT-42","name":"White / 42","price":"89.00","attributes":{"color":"white","size":"42"}}'
variant "$SNEAKER" '{"sku":"SNKR-BLK-42","name":"Black / 42","price":"95.00","attributes":{"color":"black","size":"42"}}'
```

### Publish and archive

```bash
# Expected: 409, because sample-mug has no variants yet.
curl -sS -X PATCH "$BASE/api/v1/admin/catalog/products/$MUG/publish" \
  -H "Authorization: Bearer $ADMIN_TOKEN"

# Add its variant, then publish.
variant "$MUG" '{"sku":"MUG-CREAM-350","name":"Cream / 350 ml","price":"12.50","attributes":{"color":"cream","capacity":"350ml"}}'

for id in "$TEE" "$MUG" "$CAP" "$SNEAKER"; do
  curl -sS -X PATCH "$BASE/api/v1/admin/catalog/products/$id/publish" \
    -H "Authorization: Bearer $ADMIN_TOKEN" | jq '{slug, status}'
done

# Exercise both transitions, then leave it archived.
curl -sS -X PATCH "$BASE/api/v1/admin/catalog/products/$SCARF/publish" \
  -H "Authorization: Bearer $ADMIN_TOKEN" | jq '{slug, status}'

curl -sS -X PATCH "$BASE/api/v1/admin/catalog/products/$SCARF/archive" \
  -H "Authorization: Bearer $ADMIN_TOKEN" | jq '{slug, status}'
```

`everyday-hoodie` stays a draft.

---

## 4. Verification

### Public catalog

| Request | Expected |
| --- | --- |
| `GET /api/v1/catalog/products` | `200`, `total: 4` |
| `GET /api/v1/catalog/products?limit=2&offset=1` | `200`, 2 items |
| `GET /api/v1/catalog/product/classic-tee` | `200`, 3 variants |
| `GET /api/v1/catalog/product/everyday-hoodie` | `404` (draft) |
| `GET /api/v1/catalog/product/winter-scarf` | `404` (archived) |
| `GET /api/v1/catalog/variant/TEE-BLK-S` | `200` |
| `GET /api/v1/catalog/variant/SCARF-CML-OS` | `404` (archived product) |

```bash
curl -sS "$BASE/api/v1/catalog/products" | jq '{total, slugs: [.items[].slug]}'
curl -sS "$BASE/api/v1/catalog/product/classic-tee" | jq '{slug, status, variants: [.variants[].sku]}'
curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/api/v1/catalog/product/winter-scarf"
```

The four active products are `classic-tee` (min price 19.99, Acme, `us-store`), `sample-mug` (12.50, Acme, `us-store`), `trail-sneaker` (89.00, Northwind, `eu-store`), and `vintage-cap` (15.75, Acme, `us-store`). `everyday-hoodie` is a draft and `winter-scarf` is archived, so both stay hidden.

#### Search (`key_word`)

`key_word` is a case-insensitive substring match over product name, slug, description, brand, and variant SKU/name.

| Request | Expected |
| --- | --- |
| `GET /api/v1/catalog/products?key_word=tee` | `total: 1`, `["classic-tee"]` |
| `GET /api/v1/catalog/products?key_word=ACME` | `total: 3`, `["classic-tee", "sample-mug", "vintage-cap"]` |
| `GET /api/v1/catalog/products?key_word=TEE-BLK-S` | `total: 1`, `["classic-tee"]` |
| `GET /api/v1/catalog/products?key_word=ceramic` | `total: 1`, `["sample-mug"]` |
| `GET /api/v1/catalog/products?key_word=hoodie` | `total: 0`, `[]` (draft hidden) |

```bash
for TERM in tee ACME TEE-BLK-S ceramic hoodie; do
  curl -sS --get "$BASE/api/v1/catalog/products" \
    --data-urlencode "key_word=$TERM" \
    | jq -c --arg term "$TERM" \
      '{key_word: $term, total, slugs: [.items[].slug]}'
done
```

#### Brand (`brand`)

`brand` is an exact, case-insensitive match. It is trimmed, and a partial brand does not match.

| Request | Expected |
| --- | --- |
| `GET /api/v1/catalog/products?brand=acme` | `total: 3`, `["classic-tee", "sample-mug", "vintage-cap"]` |
| `GET /api/v1/catalog/products?brand=Northwind` | `total: 1`, `["trail-sneaker"]` |
| `GET /api/v1/catalog/products?brand=north` | `total: 0`, `[]` |

```bash
for BRAND in acme Northwind north; do
  curl -sS --get "$BASE/api/v1/catalog/products" \
    --data-urlencode "brand=$BRAND" \
    | jq -c --arg brand "$BRAND" \
      '{brand: $brand, total, slugs: [.items[].slug]}'
done
```

#### Price (`min_price`, `max_price`)

Price bounds are inclusive and compare against the product's cheapest variant price, `MIN(variant.price)`. There is no `currency` param; use `catalog_id` to scope to one currency.

| Request | Expected |
| --- | --- |
| `GET /api/v1/catalog/products?max_price=15.75` | `total: 2`, `["sample-mug", "vintage-cap"]` |
| `GET /api/v1/catalog/products?min_price=20` | `total: 1`, `["trail-sneaker"]` |
| `GET /api/v1/catalog/products?min_price=15&max_price=20` | `total: 2`, `["classic-tee", "vintage-cap"]` |
| `GET /api/v1/catalog/products?min_price=90` | `total: 0`, `[]` (`trail-sneaker` cheapest is 89.00, not 95.00) |

```bash
curl -sS --get "$BASE/api/v1/catalog/products" \
  --data-urlencode "max_price=15.75" | jq '{total, slugs: [.items[].slug]}'

curl -sS --get "$BASE/api/v1/catalog/products" \
  --data-urlencode "min_price=20" | jq '{total, slugs: [.items[].slug]}'

curl -sS --get "$BASE/api/v1/catalog/products" \
  --data-urlencode "min_price=15" \
  --data-urlencode "max_price=20" | jq '{total, slugs: [.items[].slug]}'

curl -sS --get "$BASE/api/v1/catalog/products" \
  --data-urlencode "min_price=90" | jq '{total, slugs: [.items[].slug]}'
```

#### Catalog scoping (`catalog_id`)

| Request | Expected |
| --- | --- |
| `GET /api/v1/catalog/products?catalog_id=$USD_CATALOG` | `total: 3`, `["classic-tee", "sample-mug", "vintage-cap"]` |
| `GET /api/v1/catalog/products?catalog_id=$EUR_CATALOG` | `total: 1`, `["trail-sneaker"]` |
| `GET /api/v1/catalog/products?catalog_id=00000000-0000-0000-0000-000000000000` | `total: 0`, `[]` |

```bash
curl -sS --get "$BASE/api/v1/catalog/products" \
  --data-urlencode "catalog_id=$USD_CATALOG" | jq '{total, slugs: [.items[].slug]}'

curl -sS --get "$BASE/api/v1/catalog/products" \
  --data-urlencode "catalog_id=$EUR_CATALOG" | jq '{total, slugs: [.items[].slug]}'
```

#### Availability (`available`)

Track `sample-mug` at zero so one active product is sold out while the others remain untracked and sellable. `sample-mug` is not used by the later cart or inventory examples.

```bash
MUG_VARIANT=$(curl -sS "$BASE/api/v1/catalog/variant/MUG-CREAM-350" | jq -r .id)

curl -sS -X PATCH "$BASE/api/v1/admin/inventory/$MUG_VARIANT" \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"on_hand":0}' | jq '{sku, on_hand, reserved, available}'
# {"sku":"MUG-CREAM-350","on_hand":0,"reserved":0,"available":0}
```

| Request | Expected |
| --- | --- |
| `GET /api/v1/catalog/products?available=true` | `total: 3`, `["classic-tee", "trail-sneaker", "vintage-cap"]` |
| `GET /api/v1/catalog/products?available=false` | `total: 1`, `["sample-mug"]` |

```bash
curl -sS --get "$BASE/api/v1/catalog/products" \
  --data-urlencode "available=true" | jq '{total, slugs: [.items[].slug]}'

curl -sS --get "$BASE/api/v1/catalog/products" \
  --data-urlencode "available=false" | jq '{total, slugs: [.items[].slug]}'
```

Availability is a list filter only: untracked variants count as sellable, a tracked variant is sellable when `on_hand - reserved > 0`, and a fully reserved product is unavailable. It exposes no stock counts or per-variant availability. For one SKU, use the separate public availability read below.

#### Public availability read

`GET /api/v1/catalog/variant/{sku}/availability` returns one active variant's public availability state: only `sku`, `available`, and `in_stock`. Untracked variants return `available: null` with `in_stock: true`; tracked variants return `on_hand - reserved`, with `in_stock` true only when positive. Unknown SKUs and variants of inactive products return the same `404`.

At this point `MUG-CREAM-350` is tracked at zero and the other active variants are untracked.

| Setup / Request | Expected |
| --- | --- |
| `GET /api/v1/catalog/variant/TEE-BLK-S/availability` | `200`, `available: null`, `in_stock: true` (untracked) |
| `GET /api/v1/catalog/variant/MUG-CREAM-350/availability` after the zero-stock setup above | `200`, `available: 0`, `in_stock: false` (tracked, sold out) |
| `PATCH` mug `on_hand: 5`, then `GET .../MUG-CREAM-350/availability` | `200`, `available: 5`, `in_stock: true` |
| Checkout all 5 mugs into a pending order, then `GET .../MUG-CREAM-350/availability` | `200`, `available: 0`, `in_stock: false` (fully reserved); cancelling restores `available: 5` |
| `GET /api/v1/catalog/variant/UNKNOWN-SKU/availability` | `404`, `{"detail":"Variant not found"}` |
| `GET /api/v1/catalog/variant/HOODIE-GRY-M/availability` | `404` (draft product) |
| `GET /api/v1/catalog/variant/SCARF-CML-OS/availability` | `404` (archived product) |

```bash
# Untracked: no inventory row means available is null, but the variant is sellable.
curl -sS "$BASE/api/v1/catalog/variant/TEE-BLK-S/availability" | jq .
# {"sku":"TEE-BLK-S","available":null,"in_stock":true}

# Tracked and sold out: sample-mug was set to on_hand 0 above.
curl -sS "$BASE/api/v1/catalog/variant/MUG-CREAM-350/availability" | jq .
# {"sku":"MUG-CREAM-350","available":0,"in_stock":false}

# Tracked and in stock.
MUG_VARIANT=$(curl -sS "$BASE/api/v1/catalog/variant/MUG-CREAM-350" | jq -r .id)
curl -sS -X PATCH "$BASE/api/v1/admin/inventory/$MUG_VARIANT" \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"on_hand":5}' | jq '{sku, on_hand, reserved, available}'
curl -sS "$BASE/api/v1/catalog/variant/MUG-CREAM-350/availability" | jq .
# {"sku":"MUG-CREAM-350","available":5,"in_stock":true}

# Fully reserved: Bob holds all 5 units in a pending order.
BOB_TOKEN=$(curl -sS -X POST "$BASE/api/v1/auth/login" \
  -d 'username=bob@example.com' -d 'password=CustomerPass123!' | jq -r .access_token)
curl -sS -o /dev/null -X POST "$BASE/api/v1/cart/items" \
  -H "Authorization: Bearer $BOB_TOKEN" \
  -H 'Content-Type: application/json' \
  -d "{\"variant_id\":\"$MUG_VARIANT\",\"quantity\":5}"
MUG_ORDER=$(curl -sS -X POST "$BASE/api/v1/orders/checkout" \
  -H "Authorization: Bearer $BOB_TOKEN")
MUG_ORDER_ID=$(echo "$MUG_ORDER" | jq -r .id)
curl -sS "$BASE/api/v1/catalog/variant/MUG-CREAM-350/availability" | jq .
# {"sku":"MUG-CREAM-350","available":0,"in_stock":false}

# Cancel Bob's order to release the reservation and restore availability.
curl -sS -X POST "$BASE/api/v1/orders/$MUG_ORDER_ID/cancel" \
  -H "Authorization: Bearer $BOB_TOKEN" | jq '{status}'
curl -sS "$BASE/api/v1/catalog/variant/MUG-CREAM-350/availability" | jq .
# {"sku":"MUG-CREAM-350","available":5,"in_stock":true}

# Unknown SKU and inactive products all return the same 404.
for SKU in UNKNOWN-SKU HOODIE-GRY-M SCARF-CML-OS; do
  curl -sS -w ' %{http_code}\n' "$BASE/api/v1/catalog/variant/$SKU/availability"
done
# {"detail":"Variant not found"} 404 (each)
```

#### Sorting (`sort`)

Omitting `sort` defaults to `name`. `newest` uses `created_at DESC, id DESC`; price modes use `MIN(variant.price)` with `NULLS LAST`, then name and id. Since the seed calls are separate requests, `newest` is the reverse active creation order.

| Request | Expected |
| --- | --- |
| `GET /api/v1/catalog/products` or `?sort=name` | `total: 4`, `["classic-tee", "sample-mug", "trail-sneaker", "vintage-cap"]` |
| `GET /api/v1/catalog/products?sort=newest` | `total: 4`, `["trail-sneaker", "sample-mug", "vintage-cap", "classic-tee"]` |
| `GET /api/v1/catalog/products?sort=price_asc` | `total: 4`, `["sample-mug", "vintage-cap", "classic-tee", "trail-sneaker"]` |
| `GET /api/v1/catalog/products?sort=price_desc` | `total: 4`, `["trail-sneaker", "classic-tee", "vintage-cap", "sample-mug"]` |

```bash
for SORT in name newest price_asc price_desc; do
  curl -sS --get "$BASE/api/v1/catalog/products" \
    --data-urlencode "sort=$SORT" \
    | jq -c --arg sort "$SORT" \
      '{sort: $sort, total, slugs: [.items[].slug]}'
done
```

`sort` combines with filters. Pagination applies after filtering and sorting, while `total` remains the full filtered count:

```bash
curl -sS --get "$BASE/api/v1/catalog/products" \
  --data-urlencode "brand=acme" \
  --data-urlencode "sort=price_desc" \
  --data-urlencode "limit=2" | jq '{total, slugs: [.items[].slug]}'
# {"total":3,"slugs":["classic-tee","vintage-cap"]}
```

### Admin catalog

| Request | Expected |
| --- | --- |
| `GET /admin/catalog/products` | all 6, any status |
| `GET /admin/catalog/products?status=draft` | only `everyday-hoodie` |
| `GET /admin/catalog/products?status=active` | 4 products |
| `GET /admin/catalog/products?status=archived` | only `winter-scarf` |
| `GET /admin/catalog/products?status=draft&status=active` | 5 products |
| `GET /admin/catalog/products/{id}` | any status, including variants |
| `GET /admin/catalog/products?status=foo` | `422` |

```bash
curl -sS "$BASE/api/v1/admin/catalog/products" \
  -H "Authorization: Bearer $ADMIN_TOKEN" | jq '{total, items: [.items[] | {slug, status}]}'

curl -sS --get "$BASE/api/v1/admin/catalog/products" \
  --data-urlencode "status=draft" \
  -H "Authorization: Bearer $ADMIN_TOKEN" | jq '{total, slugs: [.items[].slug]}'
```

### Auth guards

| Request | Expected |
| --- | --- |
| admin route without a token | `401` |
| admin route with Alice's customer token | `403` |

```bash
curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/api/v1/admin/catalog/products"
curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/api/v1/admin/catalog/products" \
  -H "Authorization: Bearer $ALICE_TOKEN"
```

### Cart

The cart is per customer and is created on the first cart request. Pick `ALICE_TOKEN` and US-dollar variants for the walkthrough. A cart is bound to one catalog on its first add; adding a variant from another catalog returns `409`. The binding resets when the cart empties, so an empty cart can switch catalogs. Checkout revalidates the catalog and currency.

```bash
TEE_VARIANT=$(curl -sS "$BASE/api/v1/catalog/variant/TEE-BLK-S" | jq -r .id)
CAP_VARIANT=$(curl -sS "$BASE/api/v1/catalog/variant/CAP-NVY-OS" | jq -r .id)

# First GET creates an empty cart; catalog_id is null until the first add.
curl -sS "$BASE/api/v1/cart" -H "Authorization: Bearer $ALICE_TOKEN" \
  | jq '{id, catalog_id, total_quantity, subtotal, currency, items}'

# Add two tees; POST is a delta and binds catalog_id to the tee's catalog.
curl -sS -X POST "$BASE/api/v1/cart/items" \
  -H "Authorization: Bearer $ALICE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d "{\"variant_id\":\"$TEE_VARIANT\",\"quantity\":2}" \
  | jq '{catalog_id, total_quantity, subtotal, currency, items: [.items[] | {sku: .variant.sku, quantity, line_total}]}'

# Add one cap; a second line appears.
CART=$(curl -sS -X POST "$BASE/api/v1/cart/items" \
  -H "Authorization: Bearer $ALICE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d "{\"variant_id\":\"$CAP_VARIANT\",\"quantity\":1}")
echo "$CART" | jq '{total_quantity, subtotal, currency, items: [.items[] | {sku: .variant.sku, quantity, line_total}]}'

# PATCH sets an absolute quantity and is idempotent.
TEE_ITEM=$(echo "$CART" | jq -r '.items[] | select(.variant.sku=="TEE-BLK-S") | .id')
curl -sS -X PATCH "$BASE/api/v1/cart/items/$TEE_ITEM" \
  -H "Authorization: Bearer $ALICE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"quantity":5}' \
  | jq '{total_quantity, subtotal, items: [.items[] | {sku: .variant.sku, quantity, line_total}]}'

# DELETE removes the line; a repeat delete returns 404.
curl -sS -o /dev/null -w '%{http_code}\n' \
  -X DELETE "$BASE/api/v1/cart/items/$TEE_ITEM" \
  -H "Authorization: Bearer $ALICE_TOKEN"
# 204

# A variant from another catalog is rejected while the cart is bound.
EUR_VARIANT=$(curl -sS "$BASE/api/v1/catalog/variant/SNKR-WHT-42" | jq -r .id)
curl -sS -o /dev/null -w '%{http_code}\n' \
  -X POST "$BASE/api/v1/cart/items" \
  -H "Authorization: Bearer $ALICE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d "{\"variant_id\":\"$EUR_VARIANT\",\"quantity\":1}"
# 409

# Empty the cart, then the next add rebinds it to the EUR catalog.
CAP_ITEM=$(echo "$CART" | jq -r '.items[] | select(.variant.sku=="CAP-NVY-OS") | .id')
curl -sS -o /dev/null -w '%{http_code}\n' \
  -X DELETE "$BASE/api/v1/cart/items/$CAP_ITEM" \
  -H "Authorization: Bearer $ALICE_TOKEN"
curl -sS -X POST "$BASE/api/v1/cart/items" \
  -H "Authorization: Bearer $ALICE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d "{\"variant_id\":\"$EUR_VARIANT\",\"quantity\":1}" \
  | jq '{catalog_id, currency, items: [.items[] | .variant.sku]}'
```

Expected checks:

| Request | Expected |
| --- | --- |
| First `GET /cart` | `200`, `items: []`, `catalog_id: null`, `total_quantity: 0`, `subtotal: "0.00"`, `currency: null` |
| Add `TEE-BLK-S` x2 | one line, `catalog_id` set, `total_quantity: 2`, `subtotal: "39.98"`, `currency: "USD"` |
| Add `CAP-NVY-OS` x1 | two lines, `total_quantity: 3`, `subtotal: "55.73"` |
| `PATCH` tee to `5` | `total_quantity: 6`, `subtotal: "115.70"` |
| `DELETE` tee line | `204`; fetching returns only the cap |
| Add `SNKR-WHT-42` (EUR) | `409` while the cart is bound to `us-store` |
| `DELETE` the cap, then add `SNKR-WHT-42` | `200`; the empty cart rebinds and `currency` becomes `"EUR"` |
| Add `quantity: 100` | `422` |
| `GET /api/v1/catalog/variant/HOODIE-GRY-M` | `404` (draft product, so not addable to a cart) |
| `GET /cart` with Bob's token | separate, empty cart |

### Inventory

Inventory is opt-in: a variant with no `inventory` row is untracked and unlimited. `PATCH` sets an absolute `on_hand` and upserts; `POST` applies a signed delta. The cart check is advisory; checkout reserves.

Start from an empty cart so catalog binding and stock numbers are deterministic:

```bash
for ITEM in $(curl -sS "$BASE/api/v1/cart" -H "Authorization: Bearer $ALICE_TOKEN" | jq -r '.items[].id'); do
  curl -sS -o /dev/null -X DELETE "$BASE/api/v1/cart/items/$ITEM" \
    -H "Authorization: Bearer $ALICE_TOKEN"
done
```

```bash
# Track the tee at 5 units. PATCH is an absolute set and creates the row.
curl -sS -X PATCH "$BASE/api/v1/admin/inventory/$TEE_VARIANT" \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"on_hand":5}' \
  | jq '{sku, on_hand, reserved, available}'

# POST is a signed delta and is intentionally not idempotent.
curl -sS -X POST "$BASE/api/v1/admin/inventory/$TEE_VARIANT" \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"delta":2}' \
  | jq '{on_hand, reserved, available}'

# The cap has no inventory row, so it is untracked.
curl -sS -o /dev/null -w '%{http_code}\n' \
  "$BASE/api/v1/admin/inventory/$CAP_VARIANT" \
  -H "Authorization: Bearer $ADMIN_TOKEN"
# 404

# A tracked cart line cannot exceed available.
curl -sS -o /dev/null -w '%{http_code}\n' \
  -X POST "$BASE/api/v1/cart/items" \
  -H "Authorization: Bearer $ALICE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d "{\"variant_id\":\"$TEE_VARIANT\",\"quantity\":8}"
# 409

# Checkout reserves: available drops, reserved rises.
curl -sS -o /dev/null -X POST "$BASE/api/v1/cart/items" \
  -H "Authorization: Bearer $ALICE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d "{\"variant_id\":\"$TEE_VARIANT\",\"quantity\":2}"

ORDER=$(curl -sS -X POST "$BASE/api/v1/orders/checkout" \
  -H "Authorization: Bearer $ALICE_TOKEN")
echo "$ORDER" | jq '{id, status, total_quantity}'
ORDER_ID=$(echo "$ORDER" | jq -r .id)

curl -sS "$BASE/api/v1/admin/inventory/$TEE_VARIANT" \
  -H "Authorization: Bearer $ADMIN_TOKEN" | jq '{on_hand, reserved, available}'
# on_hand 7, reserved 2, available 5

# Customer cancel releases the reservation.
curl -sS -X POST "$BASE/api/v1/orders/$ORDER_ID/cancel" \
  -H "Authorization: Bearer $ALICE_TOKEN" | jq '{status}'

curl -sS "$BASE/api/v1/admin/inventory/$TEE_VARIANT" \
  -H "Authorization: Bearer $ADMIN_TOKEN" | jq '{on_hand, reserved, available}'
# on_hand 7, reserved 0, available 7

# Confirm then fulfill consumes physical stock and its reservation.
curl -sS -o /dev/null -X POST "$BASE/api/v1/cart/items" \
  -H "Authorization: Bearer $ALICE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d "{\"variant_id\":\"$TEE_VARIANT\",\"quantity\":1}"

ORDER2=$(curl -sS -X POST "$BASE/api/v1/orders/checkout" \
  -H "Authorization: Bearer $ALICE_TOKEN")
ORDER2_ID=$(echo "$ORDER2" | jq -r .id)

curl -sS -X POST "$BASE/api/v1/admin/orders/$ORDER2_ID/transition" \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"status":"confirmed"}' | jq '{status}'

curl -sS -X POST "$BASE/api/v1/admin/orders/$ORDER2_ID/transition" \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"status":"fulfilled"}' | jq '{status}'

curl -sS "$BASE/api/v1/admin/inventory/$TEE_VARIANT" \
  -H "Authorization: Bearer $ADMIN_TOKEN" | jq '{on_hand, reserved, available}'
# on_hand 6, reserved 0, available 6
```

Expected checks:

| Request | Expected |
| --- | --- |
| `PATCH` tee `on_hand: 5` | `200`; `reserved: 0`, `available: 5` |
| `POST` tee `delta: 2` | `on_hand: 7`, `available: 7` |
| `GET` inventory for the cap | `404` (untracked) |
| Add `8` tracked tees (available `7`) | `409 "Insufficient stock for TEE-BLK-S"` |
| Checkout `2` tees | `201`; `reserved: 2`, `available: 5` |
| Cancel the order | `200`; `reserved: 0`, `available: 7` |
| Confirm, then fulfill `1` tee | `on_hand: 6`, `reserved: 0` |
| Repeat the fulfill transition | `409`; counters unchanged |

---

## 5. Payments (fake provider)

The fake provider is offline and signs webhooks with HMAC-SHA256, so it exercises the full lifecycle without a Stripe account. For the transition table and code map, see [`payments-overview.md`](payments-overview.md). Set these in `.env` and restart the API:

```bash
PAYMENT_PROVIDER=fake
PAYMENT_PROVIDER_WEBHOOK_SECRET=whsec_manual
PAYMENT_SUCCESS_URL=http://127.0.0.1:8000/payment/success
PAYMENT_CANCEL_URL=http://127.0.0.1:8000/payment/cancel
```

`PAYMENT_PROVIDER=stripe` requires a real API key and webhook secret. The app still boots without them, but payment-session calls fail when the Stripe adapter is constructed.

### Start a session

Use a fresh order. Clear the cart, add two tees, and check out:

```bash
for ITEM in $(curl -sS "$BASE/api/v1/cart" -H "Authorization: Bearer $ALICE_TOKEN" | jq -r '.items[].id'); do
  curl -sS -o /dev/null -X DELETE "$BASE/api/v1/cart/items/$ITEM" \
    -H "Authorization: Bearer $ALICE_TOKEN"
done

curl -sS -o /dev/null -X POST "$BASE/api/v1/cart/items" \
  -H "Authorization: Bearer $ALICE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d "{\"variant_id\":\"$TEE_VARIANT\",\"quantity\":2}"

ORDER=$(curl -sS -X POST "$BASE/api/v1/orders/checkout" \
  -H "Authorization: Bearer $ALICE_TOKEN")
ORDER_ID=$(echo "$ORDER" | jq -r .id)
ORDER_TOTAL=$(echo "$ORDER" | jq -r .total)
ORDER_CURRENCY=$(echo "$ORDER" | jq -r .currency)
echo "$ORDER" | jq '{status, payment_status, total, currency}'
# pending, unpaid, "39.98", "USD"

SESSION=$(curl -sS -X POST "$BASE/api/v1/orders/$ORDER_ID/payment-session" \
  -H "Authorization: Bearer $ALICE_TOKEN")
echo "$SESSION" | jq '{payment_id, status, checkout_url, expires_at}'
PAYMENT_ID=$(echo "$SESSION" | jq -r .payment_id)
# 200, requires_payment, https://fake.local/checkout/cs_test_...
```

Calling the endpoint again while the attempt is open returns the same `payment_id` and URL.

### Sign and post an event

The fake provider signs the exact request body:

```bash
sign() {
  python -c "import hashlib,hmac,sys; print(hmac.new(b'whsec_manual', sys.stdin.buffer.read(), hashlib.sha256).hexdigest())"
}

post_event() {
  curl -sS -X POST "$BASE/api/v1/webhooks/payments/fake" \
    -H 'Content-Type: application/json' \
    -H "x-webhook-signature: $(sign < "$1")" \
    --data-binary @"$1" | jq .
}
```

Every event needs a unique `id`, a `type`, and a `data` object with `payment_id`, `order_id`, `amount`, and `currency` matching the payment. `amount` may be a string or a number.

### Success

```bash
cat > payment-success.json <<JSON
{"id":"evt_manual_success","type":"checkout.session.completed","data":{"payment_id":"$PAYMENT_ID","order_id":"$ORDER_ID","amount":"$ORDER_TOTAL","currency":"$ORDER_CURRENCY","provider_payment_id":"pi_manual_success"}}
JSON

post_event payment-success.json
# {"status":"ok"}

curl -sS "$BASE/api/v1/orders/$ORDER_ID" \
  -H "Authorization: Bearer $ALICE_TOKEN" | jq '{status, payment_status, paid_at}'
# confirmed, paid, timestamp
```

Repeating the same event `id` returns `200` and changes nothing. Stock stays reserved after success; only fulfillment consumes it.

### Failure and retry

Create a second order and session:

```bash
for ITEM in $(curl -sS "$BASE/api/v1/cart" -H "Authorization: Bearer $ALICE_TOKEN" | jq -r '.items[].id'); do
  curl -sS -o /dev/null -X DELETE "$BASE/api/v1/cart/items/$ITEM" \
    -H "Authorization: Bearer $ALICE_TOKEN"
done

curl -sS -o /dev/null -X POST "$BASE/api/v1/cart/items" \
  -H "Authorization: Bearer $ALICE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d "{\"variant_id\":\"$TEE_VARIANT\",\"quantity\":1}"

FAILURE_ORDER=$(curl -sS -X POST "$BASE/api/v1/orders/checkout" \
  -H "Authorization: Bearer $ALICE_TOKEN")
FAILURE_ORDER_ID=$(echo "$FAILURE_ORDER" | jq -r .id)
FAILURE_TOTAL=$(echo "$FAILURE_ORDER" | jq -r .total)
FAILURE_CURRENCY=$(echo "$FAILURE_ORDER" | jq -r .currency)

FAILURE_SESSION=$(curl -sS -X POST "$BASE/api/v1/orders/$FAILURE_ORDER_ID/payment-session" \
  -H "Authorization: Bearer $ALICE_TOKEN")
FAILURE_PAYMENT_ID=$(echo "$FAILURE_SESSION" | jq -r .payment_id)

cat > payment-failure.json <<JSON
{"id":"evt_manual_failure","type":"payment_intent.payment_failed","data":{"payment_id":"$FAILURE_PAYMENT_ID","order_id":"$FAILURE_ORDER_ID","amount":"$FAILURE_TOTAL","currency":"$FAILURE_CURRENCY","provider_payment_id":"pi_manual_failure"}}
JSON

post_event payment-failure.json
curl -sS "$BASE/api/v1/orders/$FAILURE_ORDER_ID" \
  -H "Authorization: Bearer $ALICE_TOKEN" | jq '{status, payment_status}'
# pending, failed
```

The order stays `pending`, stock stays reserved, and `POST /payment-session` again creates a **new** payment attempt.

### Expiry

Create a third order and session, then send `checkout.session.expired`:

```bash
for ITEM in $(curl -sS "$BASE/api/v1/cart" -H "Authorization: Bearer $ALICE_TOKEN" | jq -r '.items[].id'); do
  curl -sS -o /dev/null -X DELETE "$BASE/api/v1/cart/items/$ITEM" \
    -H "Authorization: Bearer $ALICE_TOKEN"
done

curl -sS -o /dev/null -X POST "$BASE/api/v1/cart/items" \
  -H "Authorization: Bearer $ALICE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d "{\"variant_id\":\"$TEE_VARIANT\",\"quantity\":1}"

EXPIRY_ORDER=$(curl -sS -X POST "$BASE/api/v1/orders/checkout" \
  -H "Authorization: Bearer $ALICE_TOKEN")
EXPIRY_ORDER_ID=$(echo "$EXPIRY_ORDER" | jq -r .id)
EXPIRY_TOTAL=$(echo "$EXPIRY_ORDER" | jq -r .total)
EXPIRY_CURRENCY=$(echo "$EXPIRY_ORDER" | jq -r .currency)

EXPIRY_SESSION=$(curl -sS -X POST "$BASE/api/v1/orders/$EXPIRY_ORDER_ID/payment-session" \
  -H "Authorization: Bearer $ALICE_TOKEN")
EXPIRY_PAYMENT_ID=$(echo "$EXPIRY_SESSION" | jq -r .payment_id)

cat > payment-expired.json <<JSON
{"id":"evt_manual_expired","type":"checkout.session.expired","data":{"payment_id":"$EXPIRY_PAYMENT_ID","order_id":"$EXPIRY_ORDER_ID","amount":"$EXPIRY_TOTAL","currency":"$EXPIRY_CURRENCY"}}
JSON

post_event payment-expired.json
curl -sS "$BASE/api/v1/orders/$EXPIRY_ORDER_ID" \
  -H "Authorization: Bearer $ALICE_TOKEN" | jq '{status, payment_status}'
# cancelled, failed
```

### Guards

| Action | Expected |
| --- | --- |
| Cancel while the hosted session is open (`payment_status=pending`) | `409 "Payment in progress"` |
| Cancel the paid order | `409 "Refund required"` |
| Admin confirm an unpaid order, then fulfill | `409 "Payment required"` |
| Webhook with a bad signature | `400 "Invalid webhook signature"` |
| Webhook path other than `/fake` | `404 "Unknown payment provider"` |
| Amount or currency mismatch | `200`; stored with `processing_error`, no state change |

The success order is already `confirmed`, so admin fulfillment consumes stock directly. The failure order must be confirmed by an admin first; fulfillment then hits the paid gate.

### Inspect the ledger

```bash
set -a && . ./.env && set +a
docker compose exec -T postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c \
  "select status, provider_session_id, provider_payment_id, amount, currency
   from payments order by created_at desc limit 5;"
```

Clean up the generated payload files when done:

```bash
rm -f payment-success.json payment-failure.json payment-expired.json
```

## 6. Handy mutations

### Update a product

`PATCH` accepts only the fields you send:

```bash
curl -sS -X PATCH "$BASE/api/v1/admin/catalog/products/$TEE" \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"name":"Classic Tee (Updated)","description":"Heavier cotton"}' | jq '{slug, name, description}'
```

### Update a variant

```bash
VARIANT_ID=$(curl -sS "$BASE/api/v1/admin/catalog/products/$TEE" \
  -H "Authorization: Bearer $ADMIN_TOKEN" | jq -r '.variants[] | select(.sku=="TEE-BLK-S") | .id')

curl -sS -X PATCH "$BASE/api/v1/admin/catalog/products/$TEE/variants/$VARIANT_ID" \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"price":"17.99","attributes":{"color":"black","size":"S","material":"cotton"}}' \
  | jq '{sku, price, attributes}'
```

### Add and delete a throwaway variant

```bash
EXTRA=$(variant "$TEE" '{"sku":"TEE-BLK-XL","name":"Black / XL","price":"19.99","attributes":{"color":"black","size":"XL"}}')

curl -sS -o /dev/null -w '%{http_code}\n' \
  -X DELETE "$BASE/api/v1/admin/catalog/products/$TEE/variants/$EXTRA" \
  -H "Authorization: Bearer $ADMIN_TOKEN"
# 204
```

---

## 7. Edge cases to try

| Case | Command | Expected |
| --- | --- | --- |
| Duplicate product slug | create `classic-tee` again | `409` |
| Missing brand | create a product without `brand` | `422` |
| Duplicate SKU | add `TEE-BLK-S` to `vintage-cap` | `409` |
| Publish with no variants | create a product, publish immediately | `409` |
| Invalid status filter | `?status=foo` | `422` |
| Invalid sort | `GET /api/v1/catalog/products?sort=cheapest` | `422` |
| Invalid availability | `GET /api/v1/catalog/products?available=maybe` | `422` |
| Negative price bound | `GET /api/v1/catalog/products?min_price=-1` | `422` |
| Invalid slug | create with `"My Product"` | `422` |
| Unknown catalog | create a product with a random `catalog_id` | `404` |
| Variant currency field | variant with `"currency":"USD"` | `422` (currency comes from the catalog) |
| Cart add above available | tracked tee, `quantity` above `available` | `409` |
| Cart update above available | `PATCH` to a quantity above `available` | `409` |
| Untracked variant | variant with no inventory row | unlimited; add succeeds |
| Set below reserved | `PATCH` `on_hand` below `reserved` | `409` |
| Delta below zero or reserved | `POST` a delta that would violate a stock invariant | `409` |

```bash
curl -sS -X POST "$BASE/api/v1/admin/catalog/products" \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d "$(jq -n --arg cid "$USD_CATALOG" \
    '{catalog_id: $cid, slug: "classic-tee", name: "Duplicate", brand: "Acme"}')"

curl -sS -X POST "$BASE/api/v1/admin/catalog/products/$CAP/variants" \
  -H "Authorization: Bearer $ADMIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"sku":"TEE-BLK-S","name":"Duplicate","price":"1.00"}'
```

Only send fields you intend to change in `PATCH` bodies; do not send `null` for `slug`, `name`, `sku`, or `price`.

---

## 8. Cleanup

Remove the seed data:

```bash
set -a && . ./.env && set +a

docker compose exec -T postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "
delete from payment_events
where order_id in (
  select id from orders
  where customer_email in ('admin@example.com','alice@example.com','bob@example.com')
);

delete from orders
where customer_email in ('admin@example.com','alice@example.com','bob@example.com');

delete from products
where slug in ('classic-tee','everyday-hoodie','vintage-cap',
               'winter-scarf','sample-mug','trail-sneaker');

delete from catalogs
where slug in ('us-store','eu-store');

delete from users
where email in ('admin@example.com','alice@example.com','bob@example.com');
"
```

Product variants and their inventory rows are removed by the `ondelete="CASCADE"` foreign key.

Full dev reset (destroys every row in these tables):

```bash
docker compose exec -T postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c \
  "truncate table payment_events, payments, order_items, orders, inventory, cart_items, carts, product_variants, products, catalogs, users restart identity cascade;"
```
