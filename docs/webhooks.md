# Webhooks

A **webhook** is an HTTP request that a third-party service sends **to your app** when something happens on their side. It is the reverse of your app calling them.

## The basic idea

Normally, your app asks:

```text
Your app  ──►  Stripe: "Did order 123 get paid?"
Your app  ◄──  Stripe: "No"
```

With a webhook, Stripe tells you instead:

```text
Customer pays on Stripe
Stripe  ──►  Your app: POST /webhooks/payments/stripe
                        { "type": "checkout.session.completed", ... }
```

You register a URL with Stripe once, for example:

```text
https://api.example.com/api/v1/webhooks/payments/stripe
```

Then Stripe pushes events to it. That is all a webhook is: **an event notification delivered as an HTTP POST**.

## Why payments need them

With hosted checkout, the customer leaves your site and pays on Stripe's page. Your server is not part of that browser interaction, so it does not automatically know what happened.

You might be tempted to rely on the browser redirect back to `success_url`. Don't. The customer can:

- close the tab before the redirect,
- lose connection,
- hit back,
- or fake the redirect.

The redirect is a **UX hint**, not proof of payment. The webhook is a server-to-server message from Stripe, signed so you can verify it really came from them. That is why the plan says:

> A verified webhook is the source of truth; the browser redirect is not.

## What the request looks like

A webhook request has three important parts:

| Part | Example | Purpose |
| --- | --- | --- |
| URL | `/webhooks/payments/stripe` | Where the provider sends events |
| Body | JSON event payload | What happened |
| Signature header | `Stripe-Signature: t=...,v1=...` | Proof the body came from Stripe |

A simplified Stripe event:

```json
{
  "id": "evt_123",
  "type": "checkout.session.completed",
  "data": {
    "object": {
      "id": "cs_test_abc",
      "payment_intent": "pi_123",
      "amount_total": 2500,
      "currency": "usd",
      "client_reference_id": "order-uuid",
      "metadata": { "order_id": "order-uuid" }
    }
  }
}
```

## The critical security step: verify the signature

Anyone can POST JSON to a public URL. So the first thing your app must do is verify the signature **over the raw request body**.

That is why the provider protocol in this project takes bytes, not a parsed dict:

```python
parse_webhook(*, payload: bytes, signature: str) -> ProviderEvent
```

If you parse the JSON first and then re-serialize it, the bytes may change and the signature check fails. The raw body is what was signed.

If verification fails, you reject the request with `400`. You never apply the event.

## The reliability problem: duplicates and retries

Providers assume your server might be down, slow, or return an error. So they retry. That means:

- The same event may arrive **more than once**.
- Events may arrive **out of order**.
- A provider may send an event you do not care about.

So webhook handlers must be **idempotent**: processing the same event twice must not charge, confirm, or release stock twice.

This project plans two guards:

1. A `payment_events` table with a unique `(provider, event_id)` constraint. The first insert wins; a duplicate hits the constraint and is ignored.
2. Conditional updates on the payment and order, so a transition only applies if the current state allows it.

A duplicate should still return `200`, because returning an error tells the provider to retry forever.

## The full flow in this app

```text
Stripe
  │
  │ POST /api/v1/webhooks/payments/stripe
  │ body + signature header
  ▼
Route
  │ 1. read the raw body
  │ 2. call provider.parse_webhook(payload, signature)
  ▼
StripePaymentProvider
  │ 3. verify signature
  │ 4. normalize into ProviderEvent
  ▼
PaymentWebhookService
  │ 5. insert payment_events (provider, event_id)
  │       duplicate ──► 200, stop
  │ 6. resolve payment + order
  │ 7. compare amount and currency
  │ 8. apply the transition
  │       success ──► paid + confirm order
  │       failure ──► failed, order stays pending
  │       expiry  ──► cancelled + release stock
  │ 9. COMMIT
  ▼
Return 200
```

Notice the division of labor:

- The **adapter** only verifies and normalizes.
- The **service** owns the business rules and database changes.
- The **route** is thin.

That is why Phase 0 built `parse_webhook` and `ProviderEvent` now, even though the route and service come later.

## Webhook vs redirect vs polling

| Mechanism | Direction | Trustworthy? | Use for |
| --- | --- | --- | --- |
| Browser redirect | Provider → customer's browser → your frontend | No | Showing "thanks" |
| Webhook | Provider server → your server | Yes, if signature verifies | Source of truth |
| Polling | Your server → provider API repeatedly | Yes, but wasteful | Fallback/reconciliation |

Polling means asking "did it happen yet?" every few seconds. It works, but it is slow, noisy, and unnecessary when the provider can push events. Webhooks are the standard for payments.

## What a webhook is not

- It is not a browser callback or a redirect.
- It is not automatically trustworthy; it must be verified.
- It is not guaranteed to arrive exactly once.
- It is not guaranteed to arrive in order.
- It is not instant in every failure case; that is why retries and later reconciliation exist.

## In local development

Stripe cannot reach `localhost` directly. The usual solution is the Stripe CLI, which opens a tunnel and forwards events:

```bash
stripe listen --forward-to localhost:8000/api/v1/webhooks/payments/stripe
```

It prints a webhook signing secret like `whsec_...`, which you put in `PAYMENT_PROVIDER_WEBHOOK_SECRET`.

## Summary

A webhook is a signed, retried, server-to-server event notification. In this project it is the authoritative way the app learns that a payment succeeded, failed, or expired.
