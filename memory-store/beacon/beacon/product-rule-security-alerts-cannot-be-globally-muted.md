---
id: product-rule-security-alerts-cannot-be-globally-muted
project: beacon
repository: beacon
type: product_rule
title: users can mute a channel per-project, but never globally silence security alerts
status: verified
verified_by: demo-seed
updated_at: '2025-09-28'
tags:
- notifications
- security
---
Per-project channel muting (Slack, email, in-app) is fully user-controlled.
The one carve-out: `security_alert` notifications ignore the mute setting and
always deliver on at least one channel per user, even if every channel is
muted for that project.

This was a deliberate product decision after a compromised-credential alert
went unseen because the affected user had muted email for that project for
unrelated noise reasons. Muting convenience does not extend to alerts the
user needs to see regardless of preference.
