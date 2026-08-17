---
id: worklog-partial-refund-support
project: orbitcart
repository: orbitcart
type: worklog
title: Added partial refund support (#482)
status: verified
verified_by: demo-seed
refs:
- '#482'
updated_at: '2025-08-05'
---
Added partial refunds: a capture can now be refunded in more than one pass,
as long as the running total of refunds against it never exceeds the
captured amount. Enforced with a CHECK constraint on `refunds`, not just
application logic, because the money-path invariant in
[[domain-invariant-charged-equals-captured-minus-refunded]] has to hold even
if a bug in application code tries to refund past what was captured.
