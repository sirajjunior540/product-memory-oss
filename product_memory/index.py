"""SQLite FTS5 index over the store. Disposable — rebuilt from files any time.

Retrieval = BM25 (FTS5, title/tags weighted above body) + metadata filters
(project/repository/service/type/status) + Python re-rank boosts (verified >
proposed, freshness, exact-title). No embeddings in v1; sqlite-vec is a later
additive signal.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from .config import DB_PATH, STORE_DIR
from .digest import informative_terms
from .models import MemoryItem, SearchHit
from .store import iter_items

SCHEMA = """
DROP TABLE IF EXISTS items;
DROP TABLE IF EXISTS items_fts;
CREATE TABLE items (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    repository TEXT,
    service TEXT,
    type TEXT NOT NULL,
    status TEXT NOT NULL,
    title TEXT NOT NULL,
    source TEXT,
    source_commit TEXT,
    refs TEXT,           -- newline-joined PRD/ticket links
    branch TEXT,         -- non-default branch it was written on, if any
    updated_at TEXT,
    tags TEXT,
    file TEXT,
    symbol TEXT,
    -- intention (prospective memory) columns; NULL for every other type
    trigger_type TEXT,
    trigger_resource TEXT,
    state TEXT,
    expires_at TEXT,
    fired_count INTEGER DEFAULT 0,
    last_fired TEXT,
    dedupe_key TEXT,
    content TEXT,
    store_path TEXT
);
CREATE VIRTUAL TABLE items_fts USING fts5(
    title, content, tags, file, symbol,
    content='items', content_rowid='rowid',
    -- Porter stemming, because these notes and the questions asked of them use
    -- different forms of the same word: a note titled "charged equals captured
    -- minus refunded" was losing "can we charge past what was captured" to a
    -- note that merely shared the filler words, since unstemmed "charge" and
    -- "charged" are unrelated terms to FTS5. Measured on eval/queries.json:
    -- 0.812 -> 0.917 MRR. Stemming plus dropping stopwords from the query is
    -- what got it; either alone leaves most of the gain on the table (0.861
    -- with stemming only).
    tokenize='porter unicode61'
);
"""

# BM25 column weights: title, content, tags, file, symbol
BM25_WEIGHTS = (5.0, 1.0, 3.0, 2.0, 2.0)
BOOST_VERIFIED = 2.0
BOOST_EXACT_TITLE = 3.0
BOOST_FRESH_90D = 1.0
# Intentions are ACTIVATED, not retrieved: an open obligation is not an answer
# to "why does capture work this way". Measured on the demo set: the penalty
# moves MRR 0.808 -> 0.812 and drops the intention off the first page of a
# "why" query, while it stays rank 1 for a query actually about the obligation
# ("what did we promise to re-check about refunds"). Hence a penalty and not a
# filter — `pm search` can still find one when you are looking for it.
#
# The remaining gap to the 0.819 this set scored before the intention existed
# is not displacement: it is BM25 IDF shifting because the corpus gained a
# document containing "capture"/"refund". Adding any note does that.
PENALTY_INTENTION = -2.5
# A memory still scoped to a feature branch describes code that is not on the
# default branch yet. Penalised, never filtered: "why did we do it that way on
# that branch" is a real question, and the note is the only answer to it. Lighter
# than the intention penalty because it is usually true of SOME checkout, just
# not necessarily this one.
PENALTY_BRANCH_SCOPED = -1.5

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
log = logging.getLogger(__name__)


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def build(store_dir: Path = STORE_DIR, db_path: Path = DB_PATH) -> int:
    """Rebuild the index from the store. Returns item count."""
    conn = _connect(db_path)
    try:
        conn.executescript(SCHEMA)
        count = 0
        collisions: list[str] = []
        for item in iter_items(store_dir):
            # Plain INSERT, not OR REPLACE: a duplicate id means two store
            # files disagree about who owns it, and silently keeping the last
            # one made memories unreachable while the count still looked right.
            try:
                conn.execute(
                    "INSERT INTO items VALUES "
                    "(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                    item.id, item.project, item.repository, item.service,
                    item.type, item.status, item.title, item.source,
                    item.source_commit,
                    "\n".join(item.refs),
                    item.branch,
                    item.updated_at.isoformat() if item.updated_at else None,
                    " ".join(item.tags), item.file, item.symbol,
                    item.trigger_type, item.trigger_resource, item.state,
                    item.expires_at.isoformat() if item.expires_at else None,
                    item.fired_count,
                    item.last_fired.isoformat() if item.last_fired else None,
                    item.dedupe_key,
                        item.content, item.store_path,
                    ),
                )
            except sqlite3.IntegrityError:
                collisions.append(f"{item.id} ({item.store_path})")
                continue
            count += 1
        conn.execute("INSERT INTO items_fts(items_fts) VALUES('rebuild')")
        conn.commit()
        if collisions:
            raise ValueError(
                f"duplicate item ids, {len(collisions)} file(s) unreachable: "
                + ", ".join(collisions[:5])
            )
        return count
    finally:
        conn.close()


def _row_to_item(row: sqlite3.Row) -> MemoryItem:
    return MemoryItem(
        id=row["id"], project=row["project"], repository=row["repository"],
        service=row["service"], type=row["type"], status=row["status"],
        title=row["title"], source=row["source"],
        source_commit=row["source_commit"],
        refs=row["refs"].split("\n") if row["refs"] else [],
        branch=row["branch"],
        updated_at=date.fromisoformat(row["updated_at"]) if row["updated_at"] else None,
        tags=row["tags"].split() if row["tags"] else [],
        file=row["file"], symbol=row["symbol"],
        trigger_type=row["trigger_type"],
        trigger_resource=row["trigger_resource"],
        state=row["state"],
        expires_at=date.fromisoformat(row["expires_at"]) if row["expires_at"] else None,
        fired_count=row["fired_count"] or 0,
        last_fired=date.fromisoformat(row["last_fired"]) if row["last_fired"] else None,
        dedupe_key=row["dedupe_key"],
        content=row["content"], store_path=row["store_path"],
    )


def _score(row: sqlite3.Row, rank: float, tokens: list[str]) -> tuple[float, list[str]]:
    score = -rank  # fts5 bm25: smaller = better, so negate
    haystack_title = row["title"].lower()
    body = (row["content"] or "").lower()   # once per row, not once per token
    matched = [t for t in tokens if t in haystack_title or t in body]
    if tokens and all(t in haystack_title for t in tokens):
        score += BOOST_EXACT_TITLE
    if row["status"] == "verified":
        score += BOOST_VERIFIED
    if row["type"] == "intention":
        score += PENALTY_INTENTION
    if row["branch"]:
        score += PENALTY_BRANCH_SCOPED
    if row["updated_at"]:
        try:
            if date.fromisoformat(row["updated_at"]) >= date.today() - timedelta(days=90):
                score += BOOST_FRESH_90D
        except ValueError:
            pass
    return score, matched


def search(
    query: str,
    *,
    project: str | None = None,
    repository: str | None = None,
    service: str | None = None,
    types: list[str] | None = None,
    verified_only: bool = False,
    include_outdated: bool = False,
    use_usage: bool = True,
    hybrid: bool = True,
    limit: int = 10,
    db_path: Path = DB_PATH,
) -> list[SearchHit]:
    """Ranked search with metadata filters.

    Items marked 'outdated' (e.g. bulk-imported archive docs) are excluded by
    default — they are kept for history, not for answering current questions.
    So are closed intentions, for the same reason.
    """
    tokens = [t.lower() for t in _TOKEN_RE.findall(query)]
    if not tokens:
        return []
    # Stopwords out of the ranking, not just out of the reporting. "can we
    # charge past what was captured" is mostly filler, and while it was in the
    # query a note that merely shared "we"/"can"/"past" could outscore the
    # invariant that answers it — BM25 gives every matched term some weight,
    # and a common word matched in a short title is worth more than it should
    # be. Falls back to the raw tokens when a query is nothing but stopwords,
    # so "how do i do this" still searches for something.
    tokens = informative_terms(tokens) or tokens
    # OR-of-tokens for recall; boosts push complete matches up.
    fts_query = " OR ".join(f'"{t}"' for t in tokens)

    # One filter clause, shared by the keyword query and the semantic
    # backfill — when they diverged, `verified_only` silently returned
    # unverified items through the semantic tail.
    filt, fparams = [], []
    if project:
        filt.append("items.project = ?"); fparams.append(project)
    if repository:
        filt.append("items.repository = ?"); fparams.append(repository)
    if service:
        filt.append("items.service = ?"); fparams.append(service)
    if types:
        filt.append(f"items.type IN ({','.join('?' * len(types))})")
        fparams.extend(types)
    if verified_only:
        filt.append("items.status = 'verified'")
    elif not include_outdated:
        filt.append("items.status != 'outdated'")
    # A closed intention is history, not an answer: "we already migrated
    # RefundService" must not rank as a thing still to do. Kept in the store
    # (and in `include_outdated` results) because the record of having done it
    # is worth having.
    if not include_outdated:
        filt.append("(items.state IS NULL OR items.state NOT IN ('done','retired'))")

    where = ["items_fts MATCH ?", *filt]
    params = [fts_query, *fparams]

    sql = f"""
        SELECT items.*, bm25(items_fts, {','.join(map(str, BM25_WEIGHTS))}) AS rank
        FROM items_fts JOIN items ON items.rowid = items_fts.rowid
        WHERE {' AND '.join(where)}
        ORDER BY rank LIMIT ?
    """
    conn = _connect(db_path)
    try:
        rows = conn.execute(sql, [*params, limit * 3]).fetchall()
    finally:
        conn.close()

    # Usage nudges ordering among near-ties; it is clamped in usage.py so it
    # can never lift an irrelevant note above a relevant one.
    nudge: dict[str, float] = {}
    if use_usage:
        try:
            from .usage import scores as usage_scores
            nudge = usage_scores()
        except (ImportError, OSError, sqlite3.Error) as exc:
            # Ranking still works without the signal, but degrading in
            # silence hid a corrupt usage db for as long as it existed.
            log.warning("usage signal unavailable, ranking without it: %s", exc)

    hits = []
    for row in rows:
        score, matched = _score(row, row["rank"], tokens)
        score += nudge.get(row["id"], 0.0)
        hits.append(SearchHit(item=_row_to_item(row), score=score, matched_terms=matched))
    hits.sort(key=lambda h: h.score, reverse=True)

    # Fuse with the vector ranking. BM25 catches exact identifiers that
    # embeddings blur; embeddings catch paraphrase that BM25 misses. Fusion
    # is by rank position, never by mixing the two scales.
    if hybrid:
        try:
            from . import semantic
            if semantic.available():
                sem = semantic.semantic_ids(query, limit=limit * 3)
                if sem:
                    by_id = {h.item.id: h for h in hits}
                    missing = [i for i in sem if i not in by_id]
                    if missing:
                        conn2 = _connect(db_path)
                        try:
                            q = ",".join("?" * len(missing))
                            clause = " AND ".join(["items.id IN (" + q + ")", *filt])
                            rows2 = conn2.execute(
                                f"SELECT items.*, 0.0 AS rank FROM items WHERE {clause}",
                                [*missing, *fparams]).fetchall()
                        finally:
                            conn2.close()
                        for row in rows2 or []:
                            by_id[row["id"]] = SearchHit(
                                item=_row_to_item(row), score=0.0, matched_terms=[])
                    order = semantic.fuse([h.item.id for h in hits], sem,
                                          limit=limit * 2)
                    fused = [by_id[i] for i in order if i in by_id]
                    # Keyword hits keep their real scores; semantic-only
                    # finds sort below them and are marked as such.
                    kw_ids = {h.item.id for h in hits}
                    floor = min([h.score for h in hits], default=0.0)
                    for n, hit in enumerate(fused):
                        if hit.item.id not in kw_ids:
                            hit.score = round(floor - 1.0 - n * 0.01, 3)
                            hit.matched_terms = ["~semantic"]
                    return fused[:limit]
        except (ImportError, OSError, ValueError, IndexError) as exc:
            log.warning("semantic recall unavailable, keyword only: %s", exc)
    return hits[:limit]


def ensure(store_dir: Path = STORE_DIR, db_path: Path = DB_PATH) -> None:
    """Build the index if missing or older than the newest store file, so the
    MCP server never serves from a stale/absent index."""
    if not db_path.exists():
        build(store_dir, db_path)
        return
    db_mtime = db_path.stat().st_mtime
    if any(p.stat().st_mtime > db_mtime for p in store_dir.rglob("*.md")):
        build(store_dir, db_path)


def list_items(
    *,
    types: list[str] | None = None,
    project: str | None = None,
    repository: str | None = None,
    since: str | None = None,
    limit: int = 20,
    db_path: Path = DB_PATH,
) -> list[MemoryItem]:
    """Non-search listing, newest first — worklog feeds and overviews."""
    where, params = ["1=1"], []
    if types:
        where.append(f"type IN ({','.join('?' * len(types))})"); params.extend(types)
    if project:
        where.append("project = ?"); params.append(project)
    if repository:
        where.append("repository = ?"); params.append(repository)
    if since:
        where.append("updated_at >= ?"); params.append(since)
    conn = _connect(db_path)
    try:
        rows = conn.execute(
            f"SELECT * FROM items WHERE {' AND '.join(where)} "
            "ORDER BY updated_at DESC, id LIMIT ?",
            [*params, limit],
        ).fetchall()
    finally:
        conn.close()
    return [_row_to_item(r) for r in rows]


def lookup_symbol(
    file: str, symbol: str | None = None, *, db_path: Path = DB_PATH
) -> list[SearchHit]:
    """Exact-ish lookup of code_symbol items by file (+symbol) for why_code.
    Accepts full or suffix paths; falls back to FTS search on the symbol."""
    conn = _connect(db_path)
    try:
        sql = "SELECT items.*, 0.0 AS rank FROM items WHERE type='code_symbol' AND (file = ? OR file LIKE ?)"
        params: list = [file, f"%{file}"]
        if symbol:
            sql += " AND symbol = ?"
            params.append(symbol)
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    if rows:
        return [SearchHit(item=_row_to_item(r), score=10.0) for r in rows]
    # Fuzzy fallback must still anchor-match: same basename or exact symbol —
    # a why_code miss must return nothing, not the nearest unrelated card.
    basename = file.rsplit("/", 1)[-1]
    hits = search(f"{file} {symbol or ''}", types=["code_symbol"], db_path=db_path)
    return [
        h for h in hits
        if (symbol and h.item.symbol == symbol)
        or (h.item.file or "").endswith(basename)
    ]
