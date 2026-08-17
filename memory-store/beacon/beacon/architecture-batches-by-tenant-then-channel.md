---
id: architecture-batches-by-tenant-then-channel
project: beacon
repository: beacon
type: architecture
title: Beacon batches by tenant then by channel, never interleaved
status: verified
verified_by: demo-seed
updated_at: '2025-10-01'
tags:
- dispatch
- multi-tenant
---
The dispatch queue groups outgoing notifications first by tenant, then by
channel within that tenant. A batch never mixes rows from two tenants.

This exists so one tenant's send volume can never delay another tenant's
sends: if batches were global and FIFO, a tenant blasting 50,000 emails could
push a different tenant's single password-reset email behind all of them. See
[[incident-2025-06-fifo-starvation]] for what happened before this changed.
