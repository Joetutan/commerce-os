# Testing

## Current suite

Eleven suites (256 tests) run against a real Postgres database, from HTTP entry down to the schema. Some table entries are parametrized; each section heading reports the collected test count.

### Auth (`tests/test_auth_mvp.py`, 10 tests)

| Test | What it verifies |
| --- | --- |
| `test_register_success` | `201`, response shape, UUID, hashed password, `customer` role in Postgres |
| `test_register_rejects_invalid_email` | `422` with `loc == ["body", "email"]` |
| `test_register_rejects_duplicate_email` | `409` for an existing email |
| `test_login_success` | `200`, `token_type == "bearer"`, JWT `sub` matches the user UUID |
| `test_login_rejects_wrong_password` | `401` with the generic message |
| `test_login_unknown_email_matches_wrong_password` | Unknown email and wrong password return identical responses |
| `test_me_with_valid_token` | `200` and the correct `id`, `username`, `email` |
| `test_me_rejects_malformed_token` | `401` with `WWW-Authenticate: Bearer` |
| `test_me_rejects_expired_token` | `401` for an expired JWT |
| `test_duplicate_email_violates_db_constraint` | The database unique constraint rejects duplicates |

### Catalog (`tests/test_catalog_mvp.py`, 77 tests)

| Test | What it verifies |
| --- | --- |
| `test_list_products_returns_only_active` | List excludes draft and archived products |
| `test_list_products_paginates` | `limit`/`offset` slice results and echo in the envelope |
| `test_list_products_returns_empty_page` | Empty catalog returns `200` with `items: []` and `total: 0` |
| `test_list_products_filters_by_catalog` | `catalog_id` restricts the list to products in that catalog |
| `test_list_products_catalog_filter_applies_to_total` | `total` reflects the catalog filter, excluding other catalogs |
| `test_list_products_catalog_filter_paginates` | `limit`/`offset` page the catalog-filtered set |
| `test_list_products_catalog_filter_keeps_inactive_hidden` | Catalog scoping still excludes draft and archived products |
| `test_list_products_unknown_catalog_returns_empty_page` | Unknown `catalog_id` returns `200` with an empty page |
| `test_list_products_rejects_invalid_catalog_id` | Non-UUID `catalog_id` returns `422` |
| `test_search_matches_product_name` | `key_word` matches a product name |
| `test_search_matches_product_slug` | `key_word` matches a product slug |
| `test_search_matches_brand` | `key_word` matches a brand substring |
| `test_search_matches_description` | `key_word` matches the product description |
| `test_search_matches_variant_sku` | `key_word` matches a variant SKU |
| `test_search_matches_variant_name` | `key_word` matches a variant name |
| `test_search_is_case_insensitive` | `key_word` matching is case-insensitive |
| `test_search_treats_like_wildcards_literally` | `%` and `_` in `key_word` match literal characters, not wildcards |
| `test_search_trims_and_ignores_empty_key_word` | Padded `key_word` is trimmed; whitespace-only applies no filter |
| `test_search_keeps_inactive_products_hidden` | Matching draft products stay excluded |
| `test_search_no_match_returns_empty_page` | A non-matching `key_word` returns `200` with an empty page |
| `test_search_total_reflects_filter` | `total` reflects the search filter |
| `test_search_rejects_overlong_key_word` | `key_word` over 200 characters returns `422` |
| `test_list_products_filters_by_brand` | `brand` restricts the list to exact brand matches |
| `test_list_products_brand_filter_is_case_insensitive` | `brand` matching is case-insensitive |
| `test_list_products_brand_filter_requires_exact_match` | `brand` does not match superstrings or partial values |
| `test_list_products_brand_filter_trims_and_ignores_empty` | Padded `brand` is trimmed; empty and whitespace-only apply no filter |
| `test_list_products_brand_filter_combines_with_key_word_and_catalog` | `brand` combines with `key_word` and `catalog_id` |
| `test_list_products_brand_filter_applies_to_total` | `total` reflects the brand filter even when `limit` truncates the page |
| `test_list_products_rejects_overlong_brand` | `brand` over 255 characters returns `422` |
| `test_list_products_filters_by_min_price` | `min_price` includes products whose cheapest variant price is at or above the bound |
| `test_list_products_filters_by_max_price` | `max_price` includes products whose cheapest variant price is at or below the bound |
| `test_list_products_filters_by_price_range` | `min_price` and `max_price` combine as an inclusive range |
| `test_list_products_price_filter_uses_cheapest_variant` | Multi-variant products filter on `MIN(variant.price)`, not any or max variant |
| `test_list_products_price_filter_excludes_variantless_products` | Variant-less products stay listed without bounds and are excluded when either bound is set |
| `test_list_products_min_price_above_max_price_returns_empty_page` | `min_price > max_price` returns `200` with an empty page |
| `test_list_products_price_filter_applies_to_total` | `total` reflects the price filter even when `limit` truncates the page |
| `test_list_products_rejects_negative_min_price` | Negative `min_price` returns `422` |
| `test_list_products_rejects_negative_max_price` | Negative `max_price` returns `422` |
| `test_list_products_available_true_includes_untracked_variant` | `available=true` includes an untracked variant |
| `test_list_products_available_true_includes_in_stock_variant` | `available=true` includes a tracked variant with positive sellable stock |
| `test_list_products_available_true_excludes_fully_reserved_variant` | `available=true` excludes a fully reserved tracked variant |
| `test_list_products_available_false_returns_only_sold_out_products` | `available=false` returns only sold-out products, excluding untracked and in-stock variants |
| `test_list_products_available_false_includes_variantless_products` | Variant-less products are unavailable: excluded by `true`, included by `false` |
| `test_list_products_available_filter_applies_to_total` | `total` reflects the availability filter even when `limit` truncates the page |
| `test_list_products_rejects_invalid_available` | Non-boolean `available` returns `422` |
| `test_list_products_sorts_by_newest` | `sort=newest` orders by explicit `created_at` descending |
| `test_list_products_sorts_price_asc` | `sort=price_asc` orders by `MIN(variant.price)` ascending, including multi-variant products |
| `test_list_products_sorts_price_desc` | `sort=price_desc` orders by `MIN(variant.price)` descending, including multi-variant products |
| `test_list_products_price_sorts_place_variantless_last` | Variant-less products sort last in both price directions (`NULLS LAST`) |
| `test_list_products_defaults_to_name_sort` | Omitting `sort` keeps name ordering |
| `test_list_products_sort_combines_with_filters` | `sort` combines with filters and `limit`; `total` remains the filtered count |
| `test_list_products_rejects_invalid_sort` | Invalid `sort` returns `422` |
| `test_get_product_returns_active_product` | Detail by slug returns the product and its variants |
| `test_get_product_hides_inactive_products` | Draft and archived slugs return `404` (parametrized) |
| `test_get_product_unknown_slug_returns_404` | Unknown slug returns `404` |
| `test_get_variant_returns_active_variant` | Variant by SKU returns the variant |
| `test_get_variant_hides_inactive_products` | Variants of draft/archived products return `404` (parametrized) |
| `test_get_variant_unknown_sku_returns_404` | Unknown SKU returns `404` |
| `test_get_variant_availability_returns_tracked_stock` | Tracked variant returns `available = on_hand - reserved`, `in_stock: true`, and only public fields |
| `test_get_variant_availability_returns_out_of_stock_at_zero` | Tracked variant at `on_hand = 0` returns `available: 0`, `in_stock: false` |
| `test_get_variant_availability_counts_reserved_units` | Fully reserved variant returns `available: 0`, `in_stock: false` |
| `test_get_variant_availability_returns_null_for_untracked` | Untracked variant returns `available: null`, `in_stock: true`; the read creates no inventory row |
| `test_get_variant_availability_requires_no_auth` | Public availability read works without an `Authorization` header |
| `test_get_variant_availability_unknown_sku_returns_404` | Unknown SKU returns `404 "Variant not found"` |
| `test_get_variant_availability_hides_inactive_products` | Draft and archived product variants return `404 "Variant not found"` (parametrized) |
| `test_product_create_normalizes_slug` | `ProductCreate` trims and lowercases the slug |
| `test_product_create_allows_empty_variants` | `ProductCreate` does not require variants; they are added separately |
| `test_product_create_requires_brand` | `ProductCreate` rejects a missing `brand` |
| `test_product_create_rejects_blank_brand` | Whitespace-only `brand` is trimmed to empty and rejected |
| `test_product_create_rejects_overlong_brand` | `brand` longer than 255 characters is rejected |
| `test_product_create_trims_brand` | `ProductCreate` trims surrounding whitespace from `brand` |
| `test_variant_create_rejects_negative_price` | Negative prices fail schema validation |
| `test_variant_create_rejects_a_currency_field` | Variants cannot set `currency`; it comes from the catalog |
| `test_negative_price_violates_db_constraint` | The database check constraint rejects negative prices |

### Catalog admin (`tests/test_catalog_admin.py`, 14 tests)

| Test | What it verifies |
| --- | --- |
| `test_create_list_and_get_catalog` | Catalog create returns `201`; list and detail work |
| `test_catalog_currency_must_be_iso` | Unknown (`ZZZ`) and lowercase (`usd`) codes return `422` |
| `test_duplicate_catalog_slug_returns_409` | Catalog slugs are unique |
| `test_create_product_requires_an_existing_catalog` | Unknown `catalog_id` returns `404` |
| `test_create_list_and_get_product` | Create returns `201` as a draft with no variants; admin list and detail work; drafts stay out of the public catalog |
| `test_update_product` | `PATCH` updates only the supplied fields and leaves the slug alone |
| `test_create_product_requires_brand` | Create without `brand` returns `422` |
| `test_create_product_rejects_blank_brand` | Whitespace-only `brand` returns `422` |
| `test_update_product_brand` | `PATCH` updates `brand` and preserves other fields |
| `test_update_product_rejects_null_brand` | Explicit `brand: null` on update returns `422` |
| `test_add_variant_and_publish` | Add variant returns `201` with the catalog currency; publishing returns `active` and the product appears publicly |
| `test_variant_rejects_a_currency_override` | Sending `currency` on a variant returns `422` |
| `test_update_and_delete_variant` | Variant `PATCH` updates price; `DELETE` returns `204` |
| `test_archive_and_delete_product` | Archive sets `archived`; `DELETE` returns `204` and the detail then returns `404` |

### Cart (`tests/test_cart_mvp.py`, 22 tests)

| Test | What it verifies |
| --- | --- |
| `test_cart_routes_require_auth` | All four cart routes return `401` without a token |
| `test_get_cart_creates_one_empty_cart` | First `GET` creates exactly one cart, returns empty aggregates (`0`, `"0.00"`, `null`), and a second `GET` reuses the same id |
| `test_add_item_returns_cart_with_live_totals` | Nested response shape, variant attributes, `line_total`, `subtotal`, and `currency` |
| `test_adding_same_variant_increments_quantity` | `POST` is a delta: the same variant stays one line and quantity grows |
| `test_two_variants_are_separate_lines` | Two variants produce two lines with combined `total_quantity` and `subtotal` |
| `test_add_unknown_variant_returns_404` | Unknown `variant_id` returns `404 "Variant not found"` |
| `test_add_variant_from_draft_product_returns_404` | Only variants of active products are addable |
| `test_line_quantity_is_capped` | Adding past `99` returns `409` and leaves the line at `99` |
| `test_add_quantity_above_schema_limit_returns_422` | Request `quantity: 100` fails schema validation |
| `test_update_item_sets_absolute_quantity` | `PATCH` sets the quantity absolutely, recomputes totals, and is idempotent on repeat |
| `test_update_item_below_schema_limit_returns_422` | `quantity: 0` is rejected; removal is `DELETE` |
| `test_update_missing_item_returns_404` | Unknown `item_id` returns `404 "Cart item not found"` |
| `test_update_without_a_cart_returns_404` | `PATCH` does not create a cart; it returns `404 "Cart not found"` |
| `test_delete_item_removes_line_and_updates_totals` | `DELETE` returns `204`, totals recompute, and a repeated delete returns `404` |
| `test_delete_without_a_cart_returns_404` | `DELETE` does not create a cart; it returns `404 "Cart not found"` |
| `test_cart_is_scoped_to_the_authenticated_user` | One user cannot see, update, or delete another user's cart lines |
| `test_add_binds_cart_to_the_variant_catalog` | The first add sets `catalog_id` from `variant.product.catalog_id` |
| `test_add_from_another_catalog_returns_409` | Adding from a different catalog returns `409` and leaves the cart unchanged |
| `test_binding_is_by_catalog_not_currency` | Two USD catalogs still conflict, proving the binding is by catalog id |
| `test_delete_last_item_resets_the_catalog` | Removing the last line clears `catalog_id` and `currency` |
| `test_delete_one_of_two_items_keeps_the_catalog` | Removing one of two lines keeps the catalog binding |
| `test_emptied_cart_can_switch_catalogs` | After the cart empties, the next add may bind a different catalog |

Money assertions normalize with `Decimal(str(value))`, so they hold whether FastAPI serializes `Decimal` as a string or a number.

### Orders (`tests/test_order_mvp.py`, 19 tests)

| Test | What it verifies |
| --- | --- |
| `test_order_routes_require_auth` | All four customer order routes return `401` without a token |
| `test_checkout_creates_order_from_cart` | Checkout snapshots lines, totals, and currency, and consumes the cart |
| `test_checkout_without_a_cart_returns_409` | Checkout with no cart returns `409 "Cart is empty"` |
| `test_checkout_twice_returns_409` | The second checkout finds an empty cart |
| `test_checkout_rejects_archived_product` | A product archived after the add blocks checkout |
| `test_checkout_rejects_mixed_currency_cart` | A directly seeded mixed-currency cart is rejected at checkout |
| `test_checkout_rejects_cart_mixing_catalogs` | A cart bound to one catalog rejects lines from another |
| `test_checkout_resets_the_cart_catalog` | Checkout clears `catalog_id` with the items |
| `test_list_orders_returns_newest_first_and_is_scoped` | `limit`/`offset`, newest-first order, and per-user scoping |
| `test_list_orders_filters_by_status` | `?status=` filters; an unknown status returns `422` |
| `test_get_order_returns_the_snapshot` | Changing the live product does not change an existing order |
| `test_get_order_of_another_user_returns_404` | Another user's order and an unknown id both return `404` |
| `test_cancel_pending_order_sets_status_and_timestamp` | Cancel sets `cancelled` and `cancelled_at` |
| `test_cancel_non_pending_order_returns_409` | Only `pending` orders can be cancelled |
| `test_cancel_while_payment_pending_returns_409` | `payment_status=pending` returns `409 "Payment in progress"` and keeps the order `pending` |
| `test_cancel_paid_order_returns_409` | `payment_status=paid` returns `409 "Refund required"` and keeps the order `pending` |
| `test_cancel_unpaid_order_expires_open_session` | Cancel closes the latest provider session, expires the local attempt, and releases stock |
| `test_cancel_twice_returns_409` | A cancelled order cannot be cancelled again |
| `test_cancel_another_users_order_returns_404` | Cancelling another user's order is a `404` |

### Orders admin (`tests/test_order_admin_mvp.py`, 21 tests)

| Test | What it verifies |
| --- | --- |
| `test_admin_order_routes_require_admin` | No token returns `401`; a customer returns `403` on all three routes |
| `test_list_orders_returns_every_users_orders_newest_first` | Admins see all users' orders, newest first |
| `test_list_orders_returns_an_empty_page` | An empty table returns the expected envelope |
| `test_list_orders_filters_by_status` | `?status=` filters; an unknown status returns `422` |
| `test_list_orders_filters_by_payment_status` | `?payment_status=` filters; an unknown value returns `422` |
| `test_list_orders_combines_status_and_payment_status` | Both filters apply together |
| `test_list_orders_paginates` | `limit`/`offset` slice and echo in the envelope |
| `test_get_order_returns_any_users_order` | Detail works across users and includes snapshotted items |
| `test_get_unknown_order_returns_404` | Unknown id returns `404 "Order not found"` |
| `test_transition_pending_to_confirmed` | Valid transition persists `confirmed` and returns it |
| `test_transition_confirmed_to_fulfilled` | A paid `confirmed` order moves to `fulfilled` |
| `test_transition_to_fulfilled_requires_paid` | Unpaid fulfillment returns `409 "Payment required"` and leaves the order `confirmed` |
| `test_transition_cancel_paid_order_returns_409` | Paid cancel returns `409 "Refund required"` and keeps the order `confirmed` |
| `test_transition_cancel_while_payment_pending_returns_409` | Pending payment cancel returns `409 "Payment in progress"` and keeps the order `pending` |
| `test_transition_pending_to_cancelled_sets_timestamp` | Admin cancel sets `cancelled_at` |
| `test_transition_rejects_invalid_moves` | `fulfilled → *`, `cancelled → *`, `pending → fulfilled`, and same-status moves return `409` (parametrized) |
| `test_transition_unknown_order_returns_404` | Transitioning an unknown id returns `404` |
| `test_transition_rejects_unknown_status` | An unknown target status returns `422` |

### Inventory admin (`tests/test_inventory_admin.py`, 19 tests)

| Test | What it verifies |
| --- | --- |
| `test_inventory_routes_require_admin` | No token returns `401`; a customer returns `403` on all four routes |
| `test_list_inventory_returns_an_empty_page` | An empty table returns the expected envelope |
| `test_list_inventory_returns_tracked_rows_only` | Untracked variants are excluded; `available` is computed |
| `test_list_inventory_orders_by_sku_and_paginates` | Rows are SKU-ordered; `limit`/`offset` slice and echo |
| `test_get_inventory_returns_the_tracked_variant` | Detail returns SKU, product fields, counters, and `available` |
| `test_get_inventory_unknown_variant_returns_404` | Unknown id returns `404 "Inventory not found"` |
| `test_get_inventory_untracked_variant_returns_404` | Existing but untracked variants return `404` |
| `test_set_inventory_creates_a_row_for_an_untracked_variant` | `PATCH` upserts with `reserved = 0` |
| `test_set_inventory_updates_on_hand_and_leaves_reserved` | Absolute set changes only `on_hand` |
| `test_set_inventory_rejects_on_hand_below_reserved` | `409` and the stored value is unchanged |
| `test_set_inventory_unknown_variant_returns_404` | Unknown id returns `404 "Variant not found"` |
| `test_set_inventory_rejects_negative_on_hand` | Negative `on_hand` returns `422` |
| `test_set_inventory_is_idempotent` | Repeating the same `PATCH` leaves the same state |
| `test_adjust_inventory_adds_and_subtracts` | Positive and negative deltas update `on_hand` only |
| `test_adjust_inventory_rejects_a_negative_result` | A result below zero returns `409` |
| `test_adjust_inventory_rejects_a_result_below_reserved` | A result below `reserved` returns `409` |
| `test_adjust_inventory_unknown_variant_returns_404` | Unknown id returns `404 "Variant not found"` |
| `test_adjust_inventory_untracked_variant_returns_404` | Existing but untracked variants return `404 "Inventory not found"` |
| `test_inventory_routes_reject_a_malformed_variant_id` | A non-UUID path segment returns `422` |

### Inventory integration (`tests/test_inventory_integration.py`, 16 tests)

| Test | What it verifies |
| --- | --- |
| `test_cart_add_untracked_variant_is_allowed` | No inventory row means unlimited; no row is created |
| `test_cart_add_over_stock_returns_409` | A tracked add above `available` returns `409` and leaves the cart empty |
| `test_cart_add_counts_existing_line_quantity` | The check uses existing quantity plus the request |
| `test_cart_update_over_stock_returns_409` | An absolute update above `available` returns `409` and keeps the old quantity |
| `test_cart_update_untracked_variant_is_allowed` | Updating an untracked line is allowed |
| `test_checkout_reserves_stock` | Checkout increments `reserved` and leaves `on_hand` unchanged |
| `test_checkout_insufficient_stock_rolls_back_and_keeps_cart` | `409`, no order, cart intact, `reserved` unchanged |
| `test_checkout_failure_rolls_back_earlier_reservations` | A failing line undoes reservations made by earlier lines |
| `test_checkout_untracked_variant_does_not_create_inventory_row` | Untracked checkout succeeds without tracking the variant |
| `test_customer_cancel_releases_reservation` | Cancel decrements `reserved` and keeps `on_hand` |
| `test_customer_cancel_untracked_order_is_noop` | Cancelling an untracked line succeeds without an inventory row |
| `test_admin_confirm_does_not_change_stock` | `pending -> confirmed` leaves both counters unchanged |
| `test_admin_fulfill_consumes_stock` | `confirmed -> fulfilled` decrements both counters |
| `test_admin_cancel_releases_stock` | Admin cancel decrements `reserved` |
| `test_admin_double_fulfill_does_not_double_consume` | A repeated fulfill returns `409` and does not consume twice |
| `test_second_checkout_for_last_unit_returns_409` | Stock `1`: the first checkout wins, the second gets `409` and keeps its cart |

### Payments phase 0 (`tests/test_payments_phase0.py`, 14 tests)

| Test | What it verifies |
| --- | --- |
| `test_payment_settings_are_optional` | `Settings` loads with no payment configuration |
| `test_payment_settings_tolerate_comment_values` | Comment-only `.env` values fall back to defaults |
| `test_dependency_returns_fake_provider` | `PAYMENT_PROVIDER=fake` selects `FakePaymentProvider` |
| `test_stripe_provider_requires_an_api_key` | The Stripe adapter fails fast without a secret key |
| `test_stripe_provider_requires_a_webhook_secret` | The Stripe adapter fails fast without a webhook secret |
| `test_fake_provider_creates_a_session` | Fake sessions return an id, URL, and expiry |
| `test_fake_provider_rejects_a_non_positive_amount` | Zero amounts are rejected |
| `test_fake_provider_parses_a_signed_event` | A valid HMAC signature normalizes the event |
| `test_fake_provider_rejects_an_invalid_signature` | A bad signature raises `InvalidWebhookSignature` |
| `test_to_minor_units` | USD, JPY, and KWD round-trip through minor units |
| `test_to_minor_units_rounds_half_up` | Fractional minor units round half up |
| `test_to_minor_units_rejects_a_negative_amount` | Negative amounts raise `ValueError` |

### Payments session (`tests/test_payment_session.py`, 22 tests)

| Test | What it verifies |
| --- | --- |
| `test_create_session_success` | Creates a `requires_payment` attempt, persists the URL and expiry, and sets the order `payment_status=pending` |
| `test_create_session_requires_auth` | The route returns `401` without a token |
| `test_create_session_rejects_non_owner` | Another user's order returns `404` |
| `test_create_session_rejects_non_pending_order` | A `confirmed`/`cancelled` order returns `409` |
| `test_create_session_rejects_paid_or_refunded_order` | `paid` and `refunded` orders return `409` (parametrized) |
| `test_create_session_rejects_zero_total` | A zero total returns `409 "Order total must be positive"` |
| `test_create_session_requires_config` | Missing success/cancel URLs return `503 "Payments are not configured"` |
| `test_create_session_provider_failure` | Provider error returns `502`, marks the attempt `failed`, and leaves the order payable |
| `test_create_session_retry_after_failure` | A retry creates a new attempt after the failed one |
| `test_create_session_reuses_open_payment` | A second call returns the same payment id and URL |
| `test_create_session_rejects_payment_still_creating` | An in-flight attempt returns `409 "Payment session is being created"` |
| `test_create_session_rejects_expired_payment` | A past `expires_at` returns `409 "Payment session expired"` |
| `test_create_session_rejects_incomplete_payment` | An open row without a URL returns `409 "Payment session is incomplete"` |
| `test_create_session_rejects_processing_payment` | `processing` returns `409 "Payment is processing"` |
| `test_create_session_recovers_when_open_payment_appears_mid_flight` | The partial unique index race reuses the winner instead of duplicating |
| `test_create_session_returns_409_when_session_advanced` | A late `set_session` loses to a newer state and returns `409` |
| `test_set_session_is_conditional` | Repository-level guard: only a `creating` row can be completed |
| `test_mark_failed_transitions_creating_payment` | Repository-level guard: `creating -> failed` succeeds |
| `test_mark_failed_is_noop_for_closed_payment` | Repository-level guard: terminal rows are not rewritten |

### Payments webhook (`tests/test_payment_webhook.py`, 22 tests)

| Test | What it verifies |
| --- | --- |
| `test_webhook_requires_a_signature` | A missing signature returns `400` |
| `test_webhook_rejects_a_bad_signature` | A bad HMAC returns `400` |
| `test_webhook_rejects_an_unknown_provider` | A path provider mismatch returns `404` |
| `test_webhook_rejects_malformed_json` | Invalid JSON returns `400` |
| `test_success_marks_payment_and_order_paid` | Success sets `succeeded`, `paid`, `paid_at`, and `confirmed` |
| `test_duplicate_event_is_idempotent` | A repeated event id has no side effects |
| `test_success_resolves_by_provider_session_id` | Resolution falls back to the provider session id |
| `test_success_resolves_by_order_open_payment` | Resolution falls back to the order's open attempt |
| `test_success_does_not_resurrect_an_expired_payment` | A late success cannot revive an expired attempt |
| `test_failure_marks_payment_and_order_failed` | Failure sets `failed`/`failed` and keeps the order `pending` |
| `test_expiry_marks_payment_expired_and_order_cancelled` | Expiry sets `expired`/`failed`, cancels the order, and sets `cancelled_at` |
| `test_success_keeps_stock_reserved` | Success does not consume or release the reservation |
| `test_expiry_cancels_order_and_releases_stock` | Expiry returns `reserved` to the pool |
| `test_failure_keeps_order_pending_and_stock_reserved` | A retryable failure leaves stock held |
| `test_success_after_cancel_does_not_resurrect_order` | Late success records `processing_error` and keeps the order cancelled |
| `test_success_does_not_override_a_failed_payment` | A success cannot rewrite a terminal failed attempt |
| `test_unknown_payment_is_stored_and_ignored` | Unknown ids are stored with `processing_error` and return `200` |
| `test_amount_mismatch_is_stored_and_ignored` | Amount mismatch is stored and ignored |
| `test_currency_mismatch_is_stored_and_ignored` | Currency mismatch is stored and ignored |
| `test_missing_amount_is_stored_and_ignored` | Missing amount/currency is stored and ignored |
| `test_unknown_event_type_is_stored_and_ignored` | Unsupported event types are stored and ignored |
| `test_insert_event_is_idempotent` | Repository-level unique event insert returns `None` on replay |

## Running the suite

Postgres must be running:

```bash
docker compose up -d postgres
```

Run the auth suite:

```bash
uv run pytest tests/test_auth_mvp.py -q
```

Run the catalog suite:

```bash
uv run pytest tests/test_catalog_mvp.py -q
```

Run the catalog admin suite:

```bash
uv run pytest tests/test_catalog_admin.py -q
```

Run the cart suite:

```bash
uv run pytest tests/test_cart_mvp.py -q
```

Run the order suites:

```bash
uv run pytest tests/test_order_mvp.py -q
uv run pytest tests/test_order_admin_mvp.py -q
```

Run the inventory admin suite:

```bash
uv run pytest tests/test_inventory_admin.py -q
```

Run the inventory integration suite:

```bash
uv run pytest tests/test_inventory_integration.py -q
```

Run the payments phase 0 suite:

```bash
uv run pytest tests/test_payments_phase0.py -q
```

Run the payment session suite:

```bash
uv run pytest tests/test_payment_session.py -q
```

Run the payment webhook suite:

```bash
uv run pytest tests/test_payment_webhook.py -q
```

Run everything:

```bash
uv run pytest -q
```

Expected:

```
........................................................................ [ 28%]
........................................................................ [ 56%]
........................................................................ [ 84%]
........................................                                 [100%]
256 passed
```

## How the test database works

`tests/conftest.py`:

- Reads `DATABASE_URL` from `.env` (or the environment) and derives a test database by appending `_test` if needed. For example, `commerce_db_dev` becomes `commerce_db_dev_test`.
- Honors `TEST_DATABASE_URL` when provided. It still appends `_test` unless the name already ends with `_test`.
- Creates the test database if it does not exist.
- Runs `alembic upgrade head` once per test session.
- Overrides `JWT_SECRET`, `JWT_ALGORITHM`, and expiry for deterministic tests.
- Sets `PAYMENT_PROVIDER=fake` and a test webhook secret, so payment tests never call the network.
- Truncates `payment_events`, `payments`, `order_items`, `orders`, `cart_items`, `carts`, `inventory`, `product_variants`, `products`, `catalogs`, and `users` before each test.
- Provides `client` (TestClient) and `db_session` fixtures.

The test database is separate from the development database. Tests never write to `commerce_db_dev`.

To point at a different server:

```bash
TEST_DATABASE_URL=postgresql+psycopg://user:pass@localhost:5433/commerce_db uv run pytest -q
```

The name becomes `commerce_db_test`.

## Why Postgres, not SQLite

- The schema uses native `UUID` columns.
- Role checks use a database `CHECK` constraint.
- `created_at` uses a server-side default.
- Unique-constraint behavior is part of the suite.

SQLite would require batch migrations and would not exercise the same constraints.

## Test structure

```
tests/
├── conftest.py                # test DB, migrations, isolation, fixtures
├── test_auth_mvp.py           # MVP auth workflow
├── test_catalog_mvp.py        # public catalog workflow
├── test_catalog_admin.py      # catalog admin happy paths
├── test_cart_mvp.py           # cart workflow and totals
├── test_order_mvp.py          # checkout and customer order lifecycle
├── test_order_admin_mvp.py    # admin order transitions
├── test_inventory_admin.py    # inventory admin API
├── test_inventory_integration.py  # cart/checkout/order stock effects
├── test_payments_phase0.py    # payment settings, adapters, money helpers
├── test_payment_session.py    # hosted session create, reuse, and races
└── test_payment_webhook.py    # signature, validation, transitions, stock
```

The suites are integration-oriented: they go through FastAPI, the service layer, SQLAlchemy, and Postgres. Unit tests for individual layers are on the waitlist.

## CI

CI runs lint, format checks, and the test suite with a Postgres 16 service container. The workflow sets `DATABASE_URL`, `REDIS_URL`, and JWT test values. `tests/conftest.py` creates `commerce_db_test` inside that service and applies migrations.

```yaml
services:
  postgres:
    image: postgres:16
    env:
      POSTGRES_USER: commerce_user
      POSTGRES_PASSWORD: commerce_password
      POSTGRES_DB: commerce_db
    ports:
      - 5432:5432
    options: >-
      --health-cmd "pg_isready -U commerce_user -d commerce_db"
      --health-interval 5s
      --health-timeout 5s
      --health-retries 10
```

The service user must be allowed to create the `commerce_db_test` database. The default Postgres superuser is, so the stock image works.

## Future coverage

The remaining tests are tracked in [`testing-waitlist.md`](testing-waitlist.md).
