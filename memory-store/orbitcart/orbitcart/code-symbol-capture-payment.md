---
id: code-symbol-capture-payment
project: orbitcart
repository: orbitcart
type: code_symbol
title: capture_payment
status: verified
verified_by: demo-seed
updated_at: '2026-01-12'
file: orbitcart/payments/capture.py
symbol: capture_payment
refs:
- ADR-0004
tags:
- payments
---
WHAT: Captures a previously-authorized payment against the gateway, using the
order's idempotency key, and writes a `captures` row on success.

WHY: An authorization only reserves funds; capture is the step that actually
moves money. Splitting them lets checkout authorize at "place order" time and
capture later at "ship" time, so we never charge for an order we end up
cancelling before it ships.

WHY THIS WAY: Passes the idempotency key as the gateway's `Idempotency-Key`
header rather than relying on a DB unique constraint alone — see
[[adr-0004-idempotency-keys-generated-client-side]]. A DB constraint alone
can't prevent a double-capture when two retries race each other before either
write commits; the gateway is the single source of truth for "did this exact
request already succeed."

GOTCHA: Never mint a fresh idempotency key on retry after a timeout. A gateway
timeout does not mean the capture failed — it may have succeeded and the
response was lost. Retrying with a new key captures twice. Always retry with
the same key the client already sent. See [[incident-2025-11-double-capture]].
