---
id: intention-recheck-refund-reconciliation-on-capture-change
project: orbitcart
repository: orbitcart
type: intention
title: Re-check refund reconciliation when the capture contract changes
status: verified
verified_by: demo-seed
source: demo-seed
updated_at: '2026-01-12'
refs:
- domain-invariant-charged-equals-captured-minus-refunded
- code-symbol-capture-payment
tags:
- payments
- prospective
trigger_type: symbol
trigger_resource: orbitcart/payments/capture.py::capture_payment
state: pending
expires_at: '2030-12-31'
fired_count: 0
dedupe_key: symbol:orbitcart/payments/capture.py::capture_payment:recheck-refund
---
WHEN: capture_payment changes

DO: re-derive the refund path against the new capture contract before shipping.
Refunds are reconciled against the captured amount, so a change to what
"captured" means silently changes what a legal refund is — and the code that
computes it lives somewhere else and will not fail loudly. Read the two refs
first: the invariant says what must stay true, the why-card says why capture is
shaped the way it is.

NOTE (demo): expires 2030 so this repo's demo keeps working. A real intention
takes the 90-day default — an obligation with a long fuse is one nobody
remembers agreeing to.
