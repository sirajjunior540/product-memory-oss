---
id: domain-invariant-charged-equals-captured-minus-refunded
project: orbitcart
repository: orbitcart
type: domain_invariant
title: orders.total_charged must always equal captured minus refunded
status: verified
verified_by: demo-seed
updated_at: '2026-01-12'
tags:
- money-path
- payments
---
`orders.total_charged` is a derived, not a stored, quantity: it must always equal
`sum(captures) - sum(refunds)` for that order, computed at read time from the
ledger tables, never cached on the order row.

This holds even mid-flight — a capture that hasn't settled yet counts as soon
as the gateway acks it, not when the settlement webhook arrives days later.
Any code path that writes a `total_charged`-like value directly onto the
`orders` row instead of deriving it is a bug, not an optimization, because it
will drift the moment a partial refund or a late capture lands.
