"""Payment capture against the gateway. See product-memory:
code-symbol-capture-payment for why this is shaped the way it is."""


def capture_payment(order, idempotency_key: str) -> "CaptureResult":
    raise NotImplementedError("demo stub — see memory-store/orbitcart for the real design notes")
