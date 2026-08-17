---
id: worklog-migrated-queue-to-priority-queue
project: beacon
repository: beacon
type: worklog
title: Migrated dispatch queue from a Redis list to a per-tenant priority queue (#217)
status: verified
verified_by: demo-seed
refs:
- '#217'
updated_at: '2025-10-01'
---
Replaced the global Redis list queue with a per-tenant priority structure so
[[architecture-batches-by-tenant-then-channel]] could actually be enforced —
the old list had no concept of tenant boundaries, so batching by tenant meant
scanning and filtering the whole list per batch, which got slower as volume
grew. New structure keeps one sub-queue per tenant and a round-robin cursor
over tenants with pending work; see [[code-symbol-next-batch-for-tenant]].
