"""Ingestion: converts external sources into store items.

Deterministic and idempotent — re-running an importer updates existing items
(matched by id) instead of duplicating them. Imported items land as
status='proposed' unless re-verified by a human.
"""
