---
id: gotcha-refund-webhook-can-race-sync-response
project: orbitcart
repository: orbitcart
type: gotcha
title: the refund webhook can arrive before the synchronous refund API response
status: verified
verified_by: demo-seed
updated_at: '2025-12-02'
tags:
- payments
- webhooks
---
Calling the refund API returns a response confirming the refund was
initiated, but the `refund.completed` webhook can arrive before that HTTP
response does — the gateway sometimes fires the webhook the instant it
decides to refund, not after replying to the caller.

Code that does "call refund, then mark as refunded, then expect the webhook
to be a no-op confirmation" will occasionally process the webhook first and
then double-write the refunded state from the HTTP response path. Refund
completion must be idempotent on `refund_id`, not sequenced by which arrives
first.
