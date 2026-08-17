"""Local HTTP server for the review queue.

Replaces the generated-file workflow with a live one: search runs against the
FTS index instead of a snapshot embedded in the page, marks persist in SQLite
instead of one browser's localStorage, and approving something in `pm review`
shows up on the next request instead of the next `pm dashboard`.

Binds to 127.0.0.1 only, and says so on startup. The store holds production
hostnames, ops runbooks and business rules across every project; nothing here
authenticates, so it must not be reachable from anywhere but this machine.
Do not put it behind a tunnel or bind 0.0.0.0 without adding auth first.
"""

from __future__ import annotations

import sqlite3

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from . import index, usage
from .config import INBOX_DIR, PACKAGE_ROOT, STORE_DIR
from .dashboard import _collect

app = FastAPI(title="Product Memory", docs_url="/api/docs")

# The snapshot is still used for the initial paint and for fields the index
# does not carry (parsed sections, drift). Rebuilt on demand, not per request.
_cache: dict = {}


def _snapshot(refresh: bool = False) -> dict:
    """Rebuild when any store file is newer than the snapshot.

    Without this the module's own promise — that `pm review` shows up on the
    next request — was false: the snapshot was captured once at process start
    and never invalidated, so a browser reload after approving still served
    the old state.
    """
    newest = max(
        (p.stat().st_mtime for p in STORE_DIR.rglob("*.md")), default=0.0
    )
    if refresh or not _cache or newest > _cache.get("_built_at", 0.0):
        _cache.clear()
        _cache.update(_collect())
        _cache["_built_at"] = newest
    return _cache


class Feedback(BaseModel):
    item_id: str
    event: str  # opened | used | helpful | wrong
    query: str | None = None
    note: str | None = None


class Mark(BaseModel):
    item_id: str
    kind: str  # seen | short
    on: bool = True


def _marks_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(PACKAGE_ROOT / "marks.sqlite")
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS marks (item_id TEXT, kind TEXT, "
            "PRIMARY KEY (item_id, kind))"
        )
    except sqlite3.Error:
        conn.close()   # do not leak the handle when setup fails
        raise
    return conn


@app.get("/api/items")
def api_items(refresh: bool = False):
    """Full snapshot for the initial paint."""
    data = _snapshot(refresh)
    conn = _marks_conn()
    try:
        rows = conn.execute("SELECT item_id, kind FROM marks").fetchall()
    finally:
        conn.close()
    scores = usage.scores()
    payload = {k: v for k, v in data.items() if not k.startswith("_")}
    return JSONResponse({
        **payload,
        "marks": {
            "seen": [r[0] for r in rows if r[1] == "seen"],
            "short": [r[0] for r in rows if r[1] == "short"],
        },
        "usage": scores,
        "served": True,
    })


@app.get("/api/search")
def api_search(q: str, project: str | None = None, type: str | None = None,
               limit: int = 60):
    """Ranked search — the real index, not a substring match over a snapshot."""
    hits = index.search(
        q, project=project, types=[type] if type else None, limit=limit
    )
    ids = [h.item.id for h in hits]
    usage.record_many(ids[:10], "served", query=q)
    return {"query": q, "ids": ids,
            "scores": {h.item.id: round(h.score, 3) for h in hits}}


@app.post("/api/feedback")
def api_feedback(fb: Feedback):
    if fb.event not in ("opened", "used", "helpful", "wrong"):
        raise HTTPException(400, f"unknown event {fb.event!r}")
    usage.record(fb.item_id, fb.event, query=fb.query, note=fb.note)
    return {"ok": True, "counts": usage.counts(fb.item_id)}


@app.post("/api/mark")
def api_mark(mark: Mark):
    if mark.kind not in ("seen", "short"):
        raise HTTPException(400, f"unknown mark {mark.kind!r}")
    conn = _marks_conn()
    try:
        if mark.on:
            conn.execute("INSERT OR IGNORE INTO marks VALUES (?,?)",
                         (mark.item_id, mark.kind))
        else:
            conn.execute("DELETE FROM marks WHERE item_id=? AND kind=?",
                         (mark.item_id, mark.kind))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True}


@app.post("/api/marks/reset")
def api_marks_reset():
    conn = _marks_conn()
    try:
        conn.execute("DELETE FROM marks")
        conn.commit()
    finally:
        conn.close()
    return {"ok": True}


@app.get("/api/flagged")
def api_flagged(min_wrong: int = 2):
    """Notes repeatedly marked wrong — the queue that actually matters."""
    return {"flagged": usage.flagged(min_wrong)}


@app.get("/api/stats")
def api_stats():
    data = _snapshot()
    inbox = len(list(INBOX_DIR.glob("*.md"))) if INBOX_DIR.exists() else 0
    return {"items": len(data["items"]), "projects": data["projects"],
            "pending": inbox, "flagged": len(usage.flagged())}


@app.get("/", response_class=HTMLResponse)
def home():
    from .dashboard import _TEMPLATE

    # DATA is null in served mode; the page fetches /api/items on boot.
    return _TEMPLATE.replace("__DATA__", "null")


def serve(host: str = "127.0.0.1", port: int = 8787, reload: bool = False) -> None:
    import uvicorn

    print(f"Product Memory → http://{host}:{port}")
    print("Local only, no auth — do not expose this port.")
    uvicorn.run("product_memory.webapp:app", host=host, port=port, reload=reload,
                log_level="warning")
