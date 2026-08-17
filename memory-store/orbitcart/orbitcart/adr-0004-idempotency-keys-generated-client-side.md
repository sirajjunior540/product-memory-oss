---
id: adr-0004-idempotency-keys-generated-client-side
project: orbitcart
repository: orbitcart
type: adr
title: 'ADR-0004: idempotency keys are generated client-side, not server-side'
status: verified
verified_by: demo-seed
updated_at: '2025-09-03'
refs:
- ADR-0004
tags:
- payments
- idempotency
---
Capture requests carry a client-generated idempotency key (UUID minted by the
checkout client at "place order" time), not a server-generated one.

A server-generated key can't protect against the exact failure it exists for:
if the client's network drops after it sends the request but before it gets
the response, a server-side key scheme has no way to tell "this is a retry of
that request" from "this is a new request" — the server never saw the first
one succeed or fail. A client-minted key survives across retries because the
client controls when a new one gets generated (only on a genuinely new order,
never on a retry of the same one).

Tradeoff accepted: this trusts the client to reuse the key correctly on
retry and only mint a fresh one for a genuinely new order. We accept that in
exchange for idempotency actually working across network partitions.
