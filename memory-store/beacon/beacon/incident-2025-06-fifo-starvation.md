---
id: incident-2025-06-fifo-starvation
project: beacon
repository: beacon
type: incident
title: 2025-06 FIFO queue let one high-volume tenant starve everyone else
status: verified
verified_by: demo-seed
updated_at: '2025-06-14'
tags:
- dispatch
- incident
---
The dispatch queue was a single global FIFO list. A tenant running a
50,000-recipient marketing blast filled the queue faster than workers could
drain it, so every other tenant's transactional notifications (password
resets, 2FA codes) queued behind it for over 40 minutes.

Fixed by moving to per-tenant round-robin batching — see
[[architecture-batches-by-tenant-then-channel]] — so a batch is always
bounded to one tenant's slice of the queue, never blocked behind another
tenant's backlog.
