---
id: integration-rule-promo-codes-stack-additively
project: orbitcart
repository: orbitcart
type: integration_rule
title: promo codes stack additively, capped at 30% off, never multiplicatively
status: verified
verified_by: demo-seed
updated_at: '2025-07-22'
tags:
- promotions
- checkout
---
When an order has more than one applicable promo code, their percentages add
(10% + 15% = 25% off), never compound (10% off, then 15% off the remainder).

This was a deliberate product call, not a technical default: compounding
reads as bigger on paper but is smaller in practice, and support was fielding
complaints that "20% + 20%" didn't produce "36% off." Additive stacking is
capped at 30% total so two large codes can't combine into a giveaway.
