"""Per-tenant dispatch batching. See product-memory:
code-symbol-next-batch-for-tenant for why this is shaped the way it is."""

BATCH_SIZE = 500


def next_batch_for_tenant(tenant_id: str) -> list:
    raise NotImplementedError("demo stub — see memory-store/beacon for the real design notes")
