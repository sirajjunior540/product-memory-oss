---
id: code-symbol-next-batch-for-tenant
project: beacon
repository: beacon
type: code_symbol
title: next_batch_for_tenant
status: verified
verified_by: demo-seed
updated_at: '2025-10-01'
file: beacon/dispatch/scheduler.py
symbol: next_batch_for_tenant
tags:
- dispatch
---
WHAT: Picks the next batch of queued notifications for a single tenant,
capped at `BATCH_SIZE`, ordered oldest-first within that tenant only.

WHY: Batching per tenant is what makes [[architecture-batches-by-tenant-then-channel]]
true in code, not just in the design doc — this is the function a global
FIFO redesign would have to touch.

WHY THIS WAY: Uses tenant-priority round robin (`next_tenant()` advances a
cursor through tenants with pending work) rather than a single ORDER BY
enqueued_at across all tenants — see [[incident-2025-06-fifo-starvation]] for
why ORDER BY alone caused starvation.

GOTCHA: `enqueued_at` is stored in tenant-local time, not UTC. Comparing
`enqueued_at` across two tenants' rows directly (e.g. in a cross-tenant
report) without converting first will silently misorder them — this function
never needs to compare across tenants, so it was never forced to catch that,
which is exactly how the bug hides.
