"""Usage signal: which memories actually earn their place.

Every retrieval, open and verdict is recorded, and the aggregate nudges
ranking. The point is less to promote winners than to catch losers — a note
marked wrong three times is worse than useless, because it is confidently
wrong, and it should sink and surface for review.

Deliberately NOT a learned ranker. At this scale — ~1,200 notes and a
handful of queries a day — there is nowhere near enough labelled data to
train anything; a model would fit noise and, worse, become impossible to
debug when it ranked something absurdly. Counters with decay do the same job
at this size, and you can always answer "why did this rank here".

Two failure modes the design guards against:

  * Rich-get-richer. Boosting whatever already gets retrieved entrenches the
    first thing that happened to rank, and a better note written later never
    surfaces. The boost is therefore CLAMPED — it reorders near-ties, it
    cannot lift an irrelevant note above a relevant one.
  * Stale enthusiasm. A note that was useful during one project shouldn't
    outrank a current one forever, so events decay with a 90-day half-life.
"""

from __future__ import annotations

import math
import sqlite3
import time
from pathlib import Path

from .config import PACKAGE_ROOT

DB_PATH = PACKAGE_ROOT / "usage.sqlite"
HALF_LIFE_DAYS = 90.0

# Weights: a wrong verdict outweighs a helpful one, because the cost of
# trusting a bad memory is higher than the cost of missing a good one.
WEIGHTS = {"served": 0.05, "opened": 0.3, "used": 0.5, "helpful": 1.0, "wrong": -2.2}
CLAMP = 2.5  # ceiling/floor on the ranking nudge, in BM25-score units

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    item_id TEXT NOT NULL,
    event TEXT NOT NULL,
    query TEXT,
    note TEXT,
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS events_item ON events(item_id);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
"""


def _connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def record(
    item_id: str,
    event: str,
    query: str | None = None,
    note: str | None = None,
    db_path: Path = DB_PATH,
) -> None:
    """Log one event. Unknown event names are kept but carry no weight."""
    conn = _connect(db_path)
    try:
        conn.execute(
            "INSERT INTO events (item_id, event, query, note, ts) VALUES (?,?,?,?,?)",
            (item_id, event, query, note, time.time()),
        )
        conn.commit()
    finally:
        conn.close()


def record_many(item_ids: list[str], event: str, query: str | None = None,
                db_path: Path = DB_PATH) -> None:
    """Log the same event for a batch — used for 'served' on a result page."""
    if not item_ids:
        return
    now = time.time()
    conn = _connect(db_path)
    try:
        conn.executemany(
            "INSERT INTO events (item_id, event, query, note, ts) VALUES (?,?,?,NULL,?)",
            [(i, event, query, now) for i in item_ids],
        )
        conn.commit()
    finally:
        conn.close()


def _decay(age_seconds: float) -> float:
    return 0.5 ** (age_seconds / (HALF_LIFE_DAYS * 86400))


def scores(db_path: Path = DB_PATH) -> dict[str, float]:
    """Decayed, clamped ranking nudge per item."""
    conn = _connect(db_path)
    try:
        rows = conn.execute("SELECT item_id, event, ts FROM events").fetchall()
    finally:
        conn.close()
    now = time.time()
    raw: dict[str, float] = {}
    for row in rows:
        weight = WEIGHTS.get(row["event"], 0.0)
        if weight:
            raw[row["item_id"]] = raw.get(row["item_id"], 0.0) + weight * _decay(
                now - row["ts"]
            )
    return {
        item: max(-CLAMP, min(CLAMP, math.copysign(math.log1p(abs(v)), v) * 1.6))
        for item, v in raw.items()
    }


def counts(item_id: str, db_path: Path = DB_PATH) -> dict[str, int]:
    conn = _connect(db_path)
    try:
        rows = conn.execute(
            "SELECT event, COUNT(*) n FROM events WHERE item_id=? GROUP BY event",
            (item_id,),
        ).fetchall()
    finally:
        conn.close()
    return {r["event"]: r["n"] for r in rows}


def flagged(min_wrong: int = 2, db_path: Path = DB_PATH) -> list[dict]:
    """Notes marked wrong repeatedly — the queue that actually matters."""
    conn = _connect(db_path)
    try:
        rows = conn.execute(
            "SELECT item_id, COUNT(*) n, MAX(ts) last, GROUP_CONCAT(note, ' | ') notes "
            "FROM events WHERE event='wrong' GROUP BY item_id HAVING n >= ? "
            "ORDER BY n DESC",
            (min_wrong,),
        ).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]
