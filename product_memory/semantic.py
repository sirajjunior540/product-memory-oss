"""Chunked semantic retrieval, fused with BM25.

Two accuracy problems this fixes:

  * LONG DOCUMENTS DILUTE. Half the store is imported documentation running
    to thousands of characters. BM25 scores a whole document, so a page that
    mentions settlement once in passing competes with a note that is entirely
    about settlement. Chunking scores the passage instead, and an item takes
    its best passage's score.

  * KEYWORD-ONLY MISSES PARAPHRASE. "driver has no money showing" never
    matches a note titled "cash_balance reads from the wallet". Vectors can
    catch that; BM25 catches exact identifiers like `statement_timeout`
    that vectors blur.

MEASURED RESULT, so nobody re-litigates this: on an 8-query set with known
answers, rank fusion made retrieval WORSE — MRR 0.597 keyword-only against
0.525 fused, and every semantic weight from 0.15 to 1.0 also lost. These
static embeddings (model2vec, no GPU, ~30MB, offline) are too weak to
reorder good BM25 hits. So the vector index is used for RECALL ONLY: it
appends candidates keyword missed, below the keyword ranking, never
reordering it. Precision therefore cannot regress.

Chunking is the part that pays off regardless of the model, and it also
sharpens the keyword side once the chunk index is used for BM25 too.
Upgrade the encoder before trying fusion again.
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

log = logging.getLogger(__name__)

from .config import PACKAGE_ROOT, STORE_DIR
from .store import iter_items

# Two encoders, switchable so the eval harness can compare them rather than
# argue about them. "static" is model2vec: ~30MB, instant, weakest. "onnx"
# is a real transformer via fastembed: ~130MB, a second to load, stronger.
ENCODER = os.environ.get("PM_ENCODER", "static")
MODELS = {"static": "minishlab/potion-base-8M", "onnx": "BAAI/bge-small-en-v1.5"}
MODEL_NAME = MODELS[ENCODER]
VECTORS_PATH = PACKAGE_ROOT / f"vectors-{ENCODER}.npy"
CHUNKS_PATH = PACKAGE_ROOT / f"chunks-{ENCODER}.json"

# Long enough to hold a complete thought, short enough that one topic
# dominates the passage.
CHUNK_CHARS = 700
CHUNK_OVERLAP = 120
RRF_K = 60

_model = None
_AVAILABLE: bool | None = None


def _load_model():
    """Loaded once per process, from the local HF cache — offline by default.

    The first load on a fresh machine downloads; every load after that must not,
    and `HF_HUB_OFFLINE` is set here to make sure of it. Without it this reached
    the Hugging Face Hub on every cold start of a tool whose whole premise is
    that it works locally: ~850ms of the first query, an "unauthenticated
    requests" rate limit sitting on the retrieval path, and a hard failure on a
    plane or behind a proxy. Set `PM_ALLOW_DOWNLOAD=1` for the one run that
    populates the cache.

    A missing backend is raised, not swallowed. It used to fall through to
    keyword-only with a log line, which is invisible in an MCP server — the
    caller sees plausible results and no indication that half the retrieval is
    switched off. `available()` is the supported way to ask.
    """
    global _model
    if _model is None:
        if not os.environ.get("PM_ALLOW_DOWNLOAD"):
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
        if ENCODER == "onnx":
            from fastembed import TextEmbedding

            _model = TextEmbedding(MODEL_NAME)
        else:
            from model2vec import StaticModel

            _model = StaticModel.from_pretrained(MODEL_NAME)
    return _model


def _encode(texts: list[str]):
    """Uniform interface over the two backends."""
    import numpy as np

    model = _load_model()
    if ENCODER == "onnx":
        return np.array(list(model.embed(texts)), dtype="float32")
    return np.asarray(model.encode(texts, show_progress_bar=False), dtype="float32")


def chunk_text(text: str, size: int = CHUNK_CHARS, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Split on paragraph boundaries where possible, hard-wrap when not."""
    text = re.sub(r"\n{3,}", "\n\n", text.strip())
    if len(text) <= size:
        return [text] if text else []
    chunks: list[str] = []
    buf = ""
    for para in text.split("\n\n"):
        # An oversize paragraph is hard-wrapped BEFORE it can be appended.
        # The first version only wrapped when the buffer happened to be
        # empty, so a long paragraph arriving after any content was swallowed
        # whole — producing chunks up to 3,309 chars against a 700 target,
        # which defeats the entire point of chunking.
        if len(para) > size:
            if buf.strip():
                chunks.append(buf)
                buf = ""
            for i in range(0, len(para), size - overlap):
                chunks.append(para[i:i + size])
            continue
        if len(buf) + len(para) + 2 <= size:
            buf = f"{buf}\n\n{para}" if buf else para
            continue
        if buf.strip():
            chunks.append(buf)
        buf = para
    if buf.strip():
        chunks.append(buf)
    return [c for c in (c.strip() for c in chunks) if c]


def build(store_dir: Path = STORE_DIR) -> tuple[int, int]:
    """Embed every chunk of every item. Returns (items, chunks)."""
    import numpy as np

    meta, texts = [], []
    items = 0
    for item in iter_items(store_dir):
        items += 1
        pieces = chunk_text(item.content) or [item.title]
        for n, piece in enumerate(pieces):
            # Title is prepended to every chunk so a passage keeps the
            # subject of the note it came from.
            texts.append(f"{item.title}\n\n{piece}")
            meta.append({"id": item.id, "n": n})

    vectors = _encode(texts)
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    vectors /= np.maximum(norms, 1e-9)

    # Written via temp + replace: these two files must agree, and a crash
    # between a plain np.save and write_text leaves vectors indexed against a
    # stale chunk list, which surfaces later as an IndexError inside search.
    tmp_v = VECTORS_PATH.with_name(VECTORS_PATH.name + ".tmp")
    tmp_c = CHUNKS_PATH.with_name(CHUNKS_PATH.name + ".tmp")
    # np.save appends ".npy" when handed a PATH, which silently defeated the
    # rename — write through an open handle so the name is exactly ours.
    with tmp_v.open("wb") as fh:
        np.save(fh, vectors)
    tmp_c.write_text(json.dumps(meta), encoding="utf-8")
    os.replace(tmp_v, VECTORS_PATH)
    os.replace(tmp_c, CHUNKS_PATH)
    return items, len(texts)


_cache: dict = {}


def _vectors():
    import numpy as np

    if "v" not in _cache:
        if not VECTORS_PATH.exists() or not CHUNKS_PATH.exists():
            return None, None
        vectors = np.load(VECTORS_PATH)
        meta = json.loads(CHUNKS_PATH.read_text())
        if len(meta) != len(vectors):
            raise ValueError(
                f"vector/chunk mismatch ({len(vectors)} vs {len(meta)}) — "
                "run `pm embed` to rebuild"
            )
        _cache["v"], _cache["m"] = vectors, meta
    return _cache["v"], _cache["m"]


def semantic_ids(query: str, limit: int = 60) -> list[str]:
    """Item ids ranked by their best-matching chunk."""
    import numpy as np

    vectors, meta = _vectors()
    if vectors is None:
        return []
    q = _encode([query])[0]
    q /= max(float(np.linalg.norm(q)), 1e-9)

    sims = vectors @ q
    # Partial selection: a full argsort of every chunk to keep a few hundred
    # is wasted work on every query.
    k = min(limit * 6, len(sims))
    top = np.argpartition(-sims, k - 1)[:k]
    best: dict[str, float] = {}
    for idx in top[np.argsort(-sims[top])]:
        item_id = meta[idx]["id"]
        score = float(sims[idx])
        if score > best.get(item_id, -2.0):
            best[item_id] = score
    return [i for i, _ in sorted(best.items(), key=lambda kv: -kv[1])][:limit]


def fuse(keyword_ids: list[str], semantic: list[str], limit: int = 20) -> list[str]:
    """Append semantic-only finds BELOW the keyword ranking, never reordering it.

    Rank fusion was tried first and measured worse: on an 8-query set with
    known answers, MRR fell from 0.597 (keyword alone) to 0.525 with equal
    weight, and every weight from 0.15 to 1.0 also lost. Static embeddings
    are simply not a strong enough partner to reorder good BM25 hits — they
    rescued one query (a cache note, rank 9 to 2) while pushing two exact
    matches down (rank 1 to 6, rank 3 to 5).

    Recall-only is the honest use of a weak signal: keyword order is
    preserved exactly, so precision cannot regress, and the vector index
    only contributes candidates keyword missed entirely. Revisit fusion if
    the embeddings are ever upgraded to a real encoder.
    """
    seen = set(keyword_ids)
    tail = [i for i in semantic if i not in seen]
    return (keyword_ids + tail)[:limit]


def available() -> bool:
    """Whether semantic recall can actually run — files AND backend.

    Checked the backend too, because file presence alone said "yes" in an
    environment where `model2vec` was not installed: the vectors sat on disk,
    this returned True, and the first query failed and fell back to keyword-only
    with a log line nobody sees in an MCP server. A degraded install looked
    exactly like a healthy one from the caller's side.

    Cached, so the import cost is paid once rather than per query.
    """
    global _AVAILABLE
    if _AVAILABLE is None:
        if not (VECTORS_PATH.exists() and CHUNKS_PATH.exists()):
            _AVAILABLE = False
        else:
            try:
                _load_model()
                _AVAILABLE = True
            except Exception as exc:  # noqa: BLE001 - any backend failure counts
                log.warning(
                    "semantic recall is OFF: vectors are present but the %r "
                    "backend will not load (%s). Retrieval is keyword-only. "
                    "Install the extra, or set PM_ALLOW_DOWNLOAD=1 once if the "
                    "model cache is empty.",
                    ENCODER, exc,
                )
                _AVAILABLE = False
    return _AVAILABLE
