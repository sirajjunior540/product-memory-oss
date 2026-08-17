---
id: proposed-code-symbol-batch-size-tuning
project: beacon
repository: beacon
type: code_symbol
title: BATCH_SIZE
status: proposed
source: 'agent proposal, task: investigate dispatch throughput'
updated_at: '2026-01-15'
file: beacon/dispatch/scheduler.py
symbol: BATCH_SIZE
tags:
- dispatch
---
WHAT: Constant capping how many notifications `next_batch_for_tenant` pulls
per call. Currently set to 500.

WHY (agent guess, unverified): likely tuned to keep a single batch's send
time under the worker's health-check timeout, but no source or commit
message confirms this — proposed from context, not from a citation. A human
should confirm the real reason before this is promoted, per the review gate.
