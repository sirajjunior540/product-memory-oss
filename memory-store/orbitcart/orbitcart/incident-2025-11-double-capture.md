---
id: incident-2025-11-double-capture
project: orbitcart
repository: orbitcart
type: incident
title: 2025-11 double-capture from retry-with-new-key after gateway timeout
status: verified
verified_by: demo-seed
updated_at: '2025-11-18'
tags:
- payments
- incident
---
A client-side retry helper generated a *new* idempotency key whenever a
capture call timed out, on the assumption that a timeout meant the request
had failed and it was safe to try again fresh. It wasn't: the gateway had
already captured the payment in several cases, and the retry — carrying a
different key — captured it a second time.

Root cause: the retry helper treated "no response" as "no effect," which is
only true if the key is unchanged. Fixed by removing the retry helper's key
regeneration entirely; capture retries now always reuse the same key. See
[[code-symbol-capture-payment]] for the gotcha this produced going forward.
