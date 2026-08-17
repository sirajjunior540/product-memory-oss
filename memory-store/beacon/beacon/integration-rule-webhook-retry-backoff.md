---
id: integration-rule-webhook-retry-backoff
project: beacon
repository: beacon
type: integration_rule
title: webhook retries back off exponentially, capped at 6 attempts over 24h, then dead-letter
status: verified
verified_by: demo-seed
updated_at: '2025-08-19'
tags:
- webhooks
- dispatch
---
A failed outbound webhook delivery retries at 1m, 5m, 30m, 2h, 8h, 24h — six
attempts total — then moves to the dead-letter queue instead of retrying
forever. Customers can replay a dead-lettered delivery manually from the
dashboard, but Beacon never auto-retries past the sixth attempt.

24h was chosen as the ceiling because that's the point where a delivery is no
longer "late," it's stale — most consumers' downstream logic has already
moved on by then, so a very-late delivery is more likely to cause confusion
than value.
