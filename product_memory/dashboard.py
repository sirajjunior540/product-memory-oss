"""Generate a local HTML review queue for the store.

Implements the Nocturne design delivered by the design team
(`.local/Review queue design decisions/`): dark blue-grey ground, a single
blurple accent used as line and glow rather than fill, Inter at medium
weight, compact 0.7x spacing, outlined buttons.

Deliberately a file on disk, not a hosted page: the store holds production
hosts, ops runbooks and business rules across every project, so it stays on
the machine that owns it. The design system's stylesheet is inlined rather
than linked for the same reason — one file, no network, works offline.

Read-only. Marking and shortlisting live in localStorage; promotion to
'verified' stays in `pm review`, the only human-gated path. The shortlist
exists to hand the terminal a list, not to bypass it.
"""

from __future__ import annotations

import json
import subprocess
from collections import defaultdict
from datetime import date
from pathlib import Path

from .config import INBOX_DIR, PACKAGE_ROOT, repo_path
from .store import iter_items

OUT_PATH = PACKAGE_ROOT / "dashboard.html"
CONTENT_PREVIEW = 6000
SESSION_TARGET = 20

# Body sections promoted into the detail pane's highlighted cards. These are
# what a reader came for; everything else renders as supporting prose.
KEY_SECTIONS = ("WHY", "NEED", "GOTCHA", "WHY THIS WAY")

# Rough ordering for "likely value": notes anchored to a function and linked
# to a ticket are the ones worth a human's attention first.
TYPE_WEIGHT = {
    "code_symbol": 5, "gotcha": 4, "product_rule": 4, "domain_invariant": 4,
    "adr": 3, "integration_rule": 3, "architecture": 2, "runbook": 2,
    "incident": 3, "worklog": 1, "risk": 2, "verification": 1,
}


def _changed_files_since(repo: Path, commit: str) -> set[str] | None:
    """Files touched between `commit` and HEAD. None when it can't be told."""
    try:
        out = subprocess.run(
            ["git", "-C", str(repo), "log", "--name-only", "--pretty=format:",
             f"{commit}..HEAD"],
            capture_output=True, text=True, timeout=30, check=True,
        ).stdout
    except subprocess.SubprocessError:
        return None
    return {line.strip() for line in out.splitlines() if line.strip()}


def _drift_map(items) -> dict[str, bool]:
    """Which items describe code that moved on since they were written.

    Batched by (repo, commit): one `git log` per distinct commit rather than
    per item, because an import stamps hundreds of items with the same SHA.
    """
    groups: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for item in items:
        anchor = item.file or (
            item.source if item.source and "/" in item.source
            and not item.source.startswith(("PR ", "http", "claude-auto-memory"))
            else None
        )
        if anchor and item.source_commit and item.repository:
            groups[(item.project, item.repository, item.source_commit)].add(item.id)

    changed_by_key: dict[tuple[str, str, str], set[str] | None] = {}
    for key in groups:
        project, repository, commit = key
        repo = repo_path(project, repository)
        changed_by_key[key] = (
            _changed_files_since(repo, commit) if repo and repo.exists() else None
        )

    drift: dict[str, bool] = {}
    for item in items:
        anchor = item.file or item.source
        key = (item.project, item.repository or "", item.source_commit or "")
        changed = changed_by_key.get(key)
        drift[item.id] = bool(
            changed and anchor and any(
                c == anchor or c.endswith("/" + anchor.split("/")[-1])
                for c in changed
            )
        )
    return drift


def _split_sections(content: str) -> tuple[list[dict], list[dict], str]:
    """Split a body into (key sections, prose sections, leftover text)."""
    import re

    pattern = re.compile(
        r"^(WHAT|WHY THIS WAY|WHY|NEED|GOTCHAS?|REFS?|OUTCOME)\s*:\s*",
        re.IGNORECASE | re.MULTILINE,
    )
    matches = list(pattern.finditer(content))
    if not matches:
        return [], [], content
    lead = content[: matches[0].start()].strip()
    key, prose = [], []
    for n, m in enumerate(matches):
        end = matches[n + 1].start() if n + 1 < len(matches) else len(content)
        label = m.group(1).upper().rstrip("S")
        text = content[m.end():end].strip()
        if not text:
            continue
        entry = {"label": m.group(1).upper(), "text": text}
        (key if label in ("WHY", "NEED", "GOTCHA", "WHY THIS WAY") else prose).append(entry)
    return key, prose, lead


def _age_days(d: date | None) -> int | None:
    return (date.today() - d).days if d else None


def _collect() -> dict:
    items = list(iter_items(include_inbox=True))
    drift = _drift_map(items)
    today = date.today()

    rows = []
    for item in items:
        pending = INBOX_DIR in Path(item.store_path or ".").parents
        status = "pending" if pending else item.status
        key, prose, lead = _split_sections(item.content[:CONTENT_PREVIEW])
        links = list(item.refs)
        if item.file:
            links.insert(0, f"{item.file.split('/')[-1]}:{item.symbol}" if item.symbol
                         else item.file.split("/")[-1])
        age = _age_days(item.updated_at)
        rows.append({
            "id": item.id,
            "project": item.project,
            "repository": item.repository or "",
            "type": item.type,
            "status": status,
            "drifted": drift.get(item.id, False),
            "title": item.title,
            "source": item.source or "",
            "sha": item.source_commit or "",
            "anchor": (f"{item.file}:{item.symbol}" if item.symbol else item.file) or "",
            "refs": item.refs,
            "links": links[:3],
            "tags": item.tags,
            "updated": item.updated_at.isoformat() if item.updated_at else "",
            "age": age if age is not None else -1,
            "key": key,
            "prose": prose,
            "lead": lead,
            "truncated": len(item.content) > CONTENT_PREVIEW,
            "path": item.store_path or "",
            "score": (
                (3 if item.refs else 0) + (3 if item.file else 0)
                + TYPE_WEIGHT.get(item.type, 1)
                + (2 if status in ("pending", "proposed") else 0)
                - (5 if status == "outdated" else 0)
            ),
        })
    rows.sort(key=lambda r: (r["project"], r["title"].lower()))
    return {
        "items": rows,
        "target": SESSION_TARGET,
        "generated": today.isoformat(),
        "projects": sorted({r["project"] for r in rows}),
        "types": sorted({r["type"] for r in rows}),
    }


def build(out_path: Path = OUT_PATH) -> tuple[Path, int]:
    data = _collect()
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    out_path.write_text(
        _TEMPLATE.replace("__DATA__", payload), encoding="utf-8"
    )
    return out_path, len(data["items"])


_TEMPLATE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Product Memory</title>
<style>
/* Nocturne — dark blue-grey ground, one blurple accent used as line and
   glow, Inter at medium weight, compact 0.7x spacing, outlined buttons. */
:root{
  --font-heading:"Inter",system-ui,-apple-system,"Segoe UI",sans-serif;
  --font-body:"Inter",system-ui,-apple-system,"Segoe UI",sans-serif;
  --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  --radius-sm:4px; --radius-md:8px; --radius-lg:14px;
  --pm-ground:#161826; --pm-panel:#1c1e2b; --pm-panel-2:#232532;
  --pm-line:rgba(233,233,237,.13); --pm-line-2:rgba(233,233,237,.07);
  --pm-ink:#e9e9ed; --pm-ink-2:#b2b6ca; --pm-ink-3:#75798c;
  --pm-accent:#9184d9;
  --pm-verified:#b5abfc; --pm-verified-bg:#2b2741;
  --pm-proposed:#b2b6ca; --pm-proposed-bg:#292b31;
  --pm-archived:#75798c;
  --pm-drift:#d0a367; --pm-drift-bg:#33291b;
}
@media (prefers-color-scheme:light){
  :root:not([data-pm-theme]){
    --pm-ground:#e8eaf4; --pm-panel:#f3f5fe; --pm-panel-2:#fafbff;
    --pm-line:rgba(41,43,49,.16); --pm-line-2:rgba(41,43,49,.08);
    --pm-ink:#292b31; --pm-ink-2:#595d6c; --pm-ink-3:#75798c;
    --pm-accent:#5d5294;
    --pm-verified:#5d5294; --pm-verified-bg:#e7e5fe;
    --pm-proposed:#595d6c; --pm-proposed-bg:#e4e7f5;
    --pm-archived:#9397ab;
    --pm-drift:#7d5510; --pm-drift-bg:#f2e8d5;
  }
}
:root[data-pm-theme="light"]{
  --pm-ground:#e8eaf4; --pm-panel:#f3f5fe; --pm-panel-2:#fafbff;
  --pm-line:rgba(41,43,49,.16); --pm-line-2:rgba(41,43,49,.08);
  --pm-ink:#292b31; --pm-ink-2:#595d6c; --pm-ink-3:#75798c;
  --pm-accent:#5d5294;
  --pm-verified:#5d5294; --pm-verified-bg:#e7e5fe;
  --pm-proposed:#595d6c; --pm-proposed-bg:#e4e7f5;
  --pm-archived:#9397ab;
  --pm-drift:#7d5510; --pm-drift-bg:#f2e8d5;
}
*{box-sizing:border-box}
html,body{height:100%}
body{
  margin:0;background:var(--pm-ground);color:var(--pm-ink);
  font:15px/1.5 var(--font-body);-webkit-font-smoothing:antialiased;
}
::selection{background:color-mix(in oklab,var(--pm-accent) 34%,transparent)}
::-webkit-scrollbar{width:10px;height:10px}
::-webkit-scrollbar-thumb{background:var(--pm-line);border-radius:8px}
:focus-visible{outline:2px solid var(--pm-accent);outline-offset:2px}

.btn{
  font:inherit;font-size:13px;background:transparent;color:var(--pm-ink);
  border:1px solid var(--pm-line);border-radius:var(--radius-md);
  padding:6px 12px;cursor:pointer;transition:background .15s,border-color .15s;
}
.btn:hover{background:color-mix(in oklab,var(--pm-accent) 12%,transparent)}
.btn:active{background:color-mix(in oklab,var(--pm-accent) 20%,transparent)}
.btn-primary{color:var(--pm-accent);border-color:var(--pm-accent)}
.btn-ghost{border-color:transparent;color:var(--pm-accent);padding-inline:6px}
.btn[disabled]{opacity:.45;cursor:default}
.input{
  font:inherit;font-size:13px;width:100%;background:var(--pm-panel-2);
  color:var(--pm-ink);border:1px solid var(--pm-line);
  border-radius:var(--radius-md);padding:7px 10px;
}
.input::placeholder{color:var(--pm-ink-3)}

.app{min-height:100vh;display:flex;flex-direction:column}
.topbar{
  display:flex;align-items:center;gap:16px;padding:13px 22px;
  border-bottom:1px solid var(--pm-line);flex-wrap:wrap;
}
.brand{font-family:var(--font-heading);font-weight:500;font-size:16px;letter-spacing:-.01em}
.sub{font-size:12px;color:var(--pm-ink-3)}
.topbar .right{margin-left:auto;display:flex;gap:8px;align-items:center}

.sitting{
  display:flex;gap:22px;align-items:flex-end;flex-wrap:wrap;
  padding:16px 22px 15px;border-bottom:1px solid var(--pm-line);background:var(--pm-panel);
}
.sitting .grow{flex:1 1 320px;min-width:280px}
.sitting .head{display:flex;align-items:baseline;gap:10px;margin-bottom:9px;flex-wrap:wrap}
.kicker{font-size:11px;letter-spacing:.11em;text-transform:uppercase;color:var(--pm-ink-3);white-space:nowrap}
.count{font-family:var(--font-heading);font-weight:500;font-size:19px;letter-spacing:-.01em;font-variant-numeric:tabular-nums}
.count small{color:var(--pm-ink-3);font-size:14px}
.track{height:6px;border-radius:6px;background:var(--pm-line-2);overflow:hidden}
.bar{height:100%;border-radius:6px;background:var(--pm-verified);transition:width .28s ease}
.note{margin-top:8px;font-size:12px;color:var(--pm-ink-2)}

.main{flex:1;min-height:0;display:flex;flex-wrap:wrap;align-items:stretch}
.pane-list{
  flex:1 1 400px;min-width:330px;max-width:520px;display:flex;flex-direction:column;
  border-right:1px solid var(--pm-line);max-height:calc(100vh - 132px);
}
.filters{padding:12px 14px 10px;display:flex;flex-direction:column;gap:9px;border-bottom:1px solid var(--pm-line)}
.chips{display:flex;gap:6px;flex-wrap:wrap}
.chip{
  font:inherit;font-size:11.5px;padding:3px 9px;border-radius:999px;cursor:pointer;
  background:transparent;border:1px solid var(--pm-line);color:var(--pm-ink-2);
}
.chip:hover{border-color:var(--pm-accent)}
.chip[aria-pressed="true"]{border-color:var(--pm-accent);color:var(--pm-accent);background:color-mix(in oklab,var(--pm-accent) 12%,transparent)}
.chip b{font-weight:500;opacity:.65;font-size:11px;margin-left:4px;font-variant-numeric:tabular-nums}
.scope{display:flex;gap:7px}
.scope select{flex:1;min-width:0;font-size:12px;padding:5px 8px}
.listmeta{display:flex;gap:8px;align-items:center;font-size:12px;color:var(--pm-ink-3)}
.listmeta select{margin-left:auto;width:auto;padding:2px 8px;font-size:12px;min-height:28px}
.rows{flex:1;overflow-y:auto;overflow-x:hidden}
.row{
  display:flex;gap:10px;padding:11px 14px 11px 12px;cursor:pointer;
  border-bottom:1px solid var(--pm-line-2);border-left:3px solid transparent;
}
.row:hover{background:var(--pm-panel)}
.row[aria-selected="true"]{background:var(--pm-panel-2);border-left-color:var(--pm-accent)}
.row.seen{opacity:.5}
.row.out{opacity:.62}
.row .t{
  font-size:13.5px;font-weight:500;line-height:1.34;letter-spacing:-.005em;
  display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;
}
.row .m{margin-top:5px;display:flex;align-items:center;gap:7px;flex-wrap:wrap;font-size:11px;color:var(--pm-ink-3)}
.row .dot{opacity:.5}
.st{display:inline-flex;align-items:center;gap:4px}
.st .g{font-size:10px}
.st.verified{color:var(--pm-verified)}
.st.proposed,.st.pending{color:var(--pm-proposed)}
.st.outdated{color:var(--pm-archived)}
.drift{color:var(--pm-drift);display:inline-flex;align-items:center;gap:4px}
.drift i{width:5px;height:5px;border-radius:5px;background:var(--pm-drift);display:block}
.links{margin-top:7px;display:flex;gap:6px;flex-wrap:wrap}
.link{
  font-family:var(--mono);font-size:10.5px;padding:2px 7px;border-radius:5px;
  border:1px solid var(--pm-verified);color:var(--pm-verified);
}
.rowend{flex:none;display:flex;flex-direction:column;align-items:flex-end;gap:5px;font-size:10.5px;color:var(--pm-ink-3)}
.mark{color:var(--pm-accent);font-size:12px}

.pane-detail{flex:1 1 460px;min-width:320px;overflow-y:auto;max-height:calc(100vh - 132px);padding:22px 26px 60px}
.crumb{font-size:11px;color:var(--pm-ink-3);font-family:var(--mono);display:flex;gap:7px;flex-wrap:wrap}
.dtitle{font-family:var(--font-heading);font-weight:500;font-size:24px;line-height:1.24;letter-spacing:-.018em;margin:9px 0 12px;text-wrap:balance;max-width:30ch}
.driftbar{
  display:flex;gap:9px;align-items:flex-start;padding:11px 14px;border-radius:var(--radius-md);
  background:var(--pm-drift-bg);border:1px solid color-mix(in oklab,var(--pm-drift) 40%,transparent);
  color:var(--pm-drift);font-size:12.5px;margin-bottom:14px;
}
.meta{display:flex;gap:26px;flex-wrap:wrap;padding:13px 0;border-top:1px solid var(--pm-line-2);border-bottom:1px solid var(--pm-line-2);margin-bottom:18px}
.meta .lab{font-size:10.5px;letter-spacing:.09em;text-transform:uppercase;color:var(--pm-ink-3);margin-bottom:3px}
.meta .val{font-family:var(--mono);font-size:12.5px;color:var(--pm-ink-2)}
.meta .hi{border-left:2px solid var(--pm-verified);padding-left:11px}
.meta .hi .lab{color:var(--pm-verified)}
.meta .hi .val{color:var(--pm-ink)}
.keysec{margin-bottom:14px;padding:15px 18px 16px;border-radius:9px;background:var(--pm-verified-bg);border-left:3px solid var(--pm-verified)}
.keysec.gotcha{background:var(--pm-drift-bg);border-left-color:var(--pm-drift)}
.keysec .lab{font-size:10.5px;letter-spacing:.13em;text-transform:uppercase;color:var(--pm-verified);margin-bottom:7px}
.keysec.gotcha .lab{color:var(--pm-drift)}
.keysec .txt{font-size:16.5px;line-height:1.5;letter-spacing:-.005em;max-width:62ch;text-wrap:pretty;white-space:pre-wrap}
.prose{margin-top:22px;display:flex;flex-direction:column;gap:16px}
.prose .lab{font-size:10.5px;letter-spacing:.13em;text-transform:uppercase;color:var(--pm-ink-3);margin-bottom:5px}
.prose .txt{font-size:13.5px;line-height:1.62;color:var(--pm-ink-2);max-width:68ch;text-wrap:pretty;white-space:pre-wrap}
.prose .txt.md{white-space:normal}
.md .mdh{font:500 13px/1.4 var(--font-heading);letter-spacing:.02em;color:var(--pm-ink);margin:18px 0 6px}
.md .mdp{margin:0 0 10px}
.md code{font-family:var(--mono);font-size:12px;background:var(--pm-panel-2);border:1px solid var(--pm-line-2);border-radius:4px;padding:1px 4px}
.md pre.sh{margin:10px 0;max-height:260px;overflow:auto;white-space:pre}
.actions{margin-top:26px;display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.hint{font-size:11.5px;color:var(--pm-ink-3);font-family:var(--mono)}
.empty{padding:70px 26px;color:var(--pm-ink-3);max-width:44ch}
.empty h2{font-family:var(--font-heading);font-weight:500;font-size:17px;color:var(--pm-ink);margin:0 0 7px}
.done{padding:44px 26px;max-width:62ch}
.done h2{font-family:var(--font-heading);font-weight:500;font-size:21px;letter-spacing:-.015em;margin:0 0 8px}
pre.sh{
  background:var(--pm-panel-2);border:1px solid var(--pm-line);border-radius:var(--radius-md);
  padding:13px 15px;font:12.5px/1.65 var(--mono);overflow-x:auto;color:var(--pm-ink-2);
}
.toast{
  position:fixed;left:50%;bottom:26px;transform:translateX(-50%);
  background:var(--pm-panel-2);border:1px solid var(--pm-accent);color:var(--pm-ink);
  padding:9px 16px;border-radius:999px;font-size:13px;
  box-shadow:0 8px 30px rgba(0,0,0,.42);opacity:0;pointer-events:none;transition:opacity .2s;
}
.toast.on{opacity:1}
dialog{
  background:var(--pm-panel);color:var(--pm-ink);border:1px solid var(--pm-line);
  border-radius:var(--radius-lg);padding:22px 24px;max-width:420px;
}
dialog::backdrop{background:rgba(10,11,18,.62)}
dialog table{border-collapse:collapse;font-size:13px;width:100%}
dialog td{padding:5px 0}
dialog td:first-child{font-family:var(--mono);color:var(--pm-accent);width:78px}
@media (prefers-reduced-motion:reduce){*{transition:none!important}}
@media (max-width:820px){
  .pane-list{max-width:none;border-right:none;border-bottom:1px solid var(--pm-line);max-height:52vh}
  .pane-detail{max-height:none}
}
</style></head><body>
<div class="app">
  <div class="topbar">
    <div class="brand">Product&nbsp;Memory</div>
    <div class="sub" id="sub"></div>
    <div class="right">
      <button class="btn" id="theme">Light</button>
      <button class="btn btn-ghost" id="keys">Keys</button>
    </div>
  </div>

  <div class="sitting">
    <div class="grow">
      <div class="head">
        <div class="kicker">This sitting</div>
        <div class="count"><span id="done">0</span><small> / <span id="target"></span> reviewed</small></div>
        <div class="sub" style="margin-left:auto" id="remaining"></div>
      </div>
      <div class="track"><div class="bar" id="bar" style="width:0%"></div></div>
      <div class="note" id="note"></div>
    </div>
    <div style="display:flex;gap:8px;align-items:center">
      <button class="btn btn-primary" id="stop">Done for now</button>
      <button class="btn" id="reset">Reset marks</button>
    </div>
  </div>

  <div class="main">
    <div class="pane-list">
      <div class="filters">
        <input class="input" id="q" placeholder="Search titles and bodies  ( / )">
        <div class="chips" id="chips"></div>
        <div class="scope">
          <select class="input" id="project"></select>
          <select class="input" id="type"></select>
        </div>
        <div class="listmeta">
          <span id="summary"></span>
          <select class="input" id="sort">
            <option value="suggested">Sort: likely value</option>
            <option value="oldest">Sort: longest unreviewed</option>
            <option value="linked">Sort: most linked</option>
            <option value="title">Sort: title</option>
          </select>
        </div>
      </div>
      <div class="rows" id="rows"></div>
    </div>
    <div class="pane-detail" id="detail"></div>
  </div>
</div>

<div class="toast" id="toast"></div>
<dialog id="help">
  <h2 style="font:500 17px var(--font-heading);margin:0 0 12px">Keyboard</h2>
  <table>
    <tr><td>j / k</td><td>Move through the queue</td></tr>
    <tr><td>m</td><td>Mark as seen</td></tr>
    <tr><td>s</td><td>Shortlist for promotion</td></tr>
    <tr><td>c</td><td>Copy the note's id</td></tr>
    <tr><td>/</td><td>Jump to search</td></tr>
    <tr><td>Esc</td><td>Close this</td></tr>
  </table>
  <div style="margin-top:16px;text-align:right"><button class="btn btn-primary" onclick="help.close()">Close</button></div>
</dialog>

<script>
/* DATA is inlined when generated as a file, and null when served by
   `pm serve` — in which case the page fetches it and search hits the real
   FTS index instead of substring-matching a snapshot. */
let DATA = __DATA__;
const SERVED = DATA === null;
const $ = s => document.querySelector(s);
const LS = 'pm-review-v1';
let apiIds = null;   // id order returned by the server for the current query
const api = (path, body) => fetch(path, body ? {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify(body)} : undefined).then(r => r.json());
let state = {q:'', chip:'', project:'', type:'', sort:'suggested', sel:null, stopped:false};
let marks = JSON.parse(localStorage.getItem(LS) || '{"seen":[],"short":[]}');
const seen = new Set(marks.seen), short = new Set(marks.short);
function save(id, kind, on){
  if (SERVED){ if (id) api('/api/mark', {item_id:id, kind, on}); return; }
  localStorage.setItem(LS, JSON.stringify({seen:[...seen], short:[...short]}));
}

const esc = s => String(s).replace(/[&<>"]/g, c =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

/* Most notes are imported docs with no WHAT/WHY structure, so their body is
   raw markdown. Render just enough of it to be readable — headings, code,
   emphasis — and let fenced blocks and tables scroll in their own box
   instead of stretching the pane. */
function md(src){
  const blocks = esc(src).split(/```/);
  return blocks.map((b,i) => i % 2
    ? `<pre class="sh">${b.replace(/^\n/,'')}</pre>`
    : b.split(/\n{2,}/).map(par => {
        const h = par.match(/^(#{1,6})\s+(.*)$/m);
        if (h && par.trim().startsWith('#')) return `<h4 class="mdh">${h[2]}</h4>`;
        if (/^\s*\|/.test(par)) return `<pre class="sh">${par}</pre>`;
        return `<p class="mdp">${par
          .replace(/`([^`]+)`/g,'<code>$1</code>')
          .replace(/\*\*([^*]+)\*\*/g,'<strong>$1</strong>')}</p>`;
      }).join('')
  ).join('');
}
const LEAD_CAP = 1400;
const GLYPH = {verified:'●', proposed:'○', pending:'◐', outdated:'▪'};
const LABEL = {verified:'verified', proposed:'unreviewed', pending:'awaiting review', outdated:'archived'};

/* Theme: follow the OS until the reader chooses, then remember. */
const savedTheme = localStorage.getItem('pm-theme');
if (savedTheme) document.documentElement.dataset.pmTheme = savedTheme;
const isLight = () => document.documentElement.dataset.pmTheme === 'light' ||
  (!document.documentElement.dataset.pmTheme && matchMedia('(prefers-color-scheme:light)').matches);
function paintTheme(){ $('#theme').textContent = isLight() ? 'Dark' : 'Light'; }
$('#theme').onclick = () => {
  const next = isLight() ? 'dark' : 'light';
  document.documentElement.dataset.pmTheme = next;
  localStorage.setItem('pm-theme', next); paintTheme();
};

const CHIPS = [
  ['', 'Everything'],
  ['pending', 'Awaiting review'],
  ['proposed', 'Unreviewed'],
  ['verified', 'Verified'],
  ['drifted', 'Drifted'],
  ['linked', 'Linked to code'],
  ['outdated', 'Archived'],
];

function matchChip(r, chip){
  if (!chip) return r.status !== 'outdated';
  if (chip === 'drifted') return r.drifted;
  if (chip === 'linked') return r.anchor || r.refs.length;
  return r.status === chip;
}

function visible(){
  if (apiIds){
    const by = new Map(DATA.items.map(r => [r.id, r]));
    return apiIds.map(id => by.get(id)).filter(Boolean)
      .filter(r => matchChip(r, state.chip));
  }
  const q = state.q.toLowerCase().trim();
  let rows = DATA.items.filter(r => matchChip(r, state.chip) &&
    (!state.project || r.project === state.project) &&
    (!state.type || r.type === state.type) && (!q ||
    (r.title + ' ' + r.lead + ' ' + r.key.map(s=>s.text).join(' ') +
     ' ' + r.prose.map(s=>s.text).join(' ') + ' ' + r.anchor + ' ' +
     r.tags.join(' ') + ' ' + r.project).toLowerCase().includes(q)));
  const by = {
    suggested: (a,b) => b.score - a.score || a.title.localeCompare(b.title),
    oldest: (a,b) => (b.age|0) - (a.age|0),
    linked: (a,b) => (b.refs.length + (b.anchor?1:0)) - (a.refs.length + (a.anchor?1:0)),
    title: (a,b) => a.title.localeCompare(b.title),
  }[state.sort];
  return rows.sort(by);
}

function inScope(r){
  return (!state.project || r.project === state.project) &&
         (!state.type || r.type === state.type);
}
function renderChips(){
  $('#chips').innerHTML = CHIPS.map(([k,label]) => {
    const n = DATA.items.filter(r => inScope(r) && matchChip(r,k)).length;
    return `<button class="chip" data-chip="${k}" aria-pressed="${state.chip===k}">
      ${esc(label)}<b>${n}</b></button>`;
  }).join('');
}

function renderSitting(){
  const target = DATA.target;
  const n = seen.size;
  $('#target').textContent = target;
  $('#done').textContent = n;
  $('#bar').style.width = Math.min(100, n/target*100) + '%';
  const left = Math.max(0, target - n);
  $('#remaining').textContent = left ? `${left} to go` : 'target reached';
  const unreviewed = DATA.items.filter(r => r.status==='proposed'||r.status==='pending').length;
  $('#note').textContent = short.size
    ? `${short.size} shortlisted · ${unreviewed} unreviewed in the store`
    : `${unreviewed} unreviewed in the store. Mark as you go — nothing here changes the files.`;
}

function renderRows(){
  const rows = visible();
  $('#summary').textContent = `${rows.length} shown`;
  $('#rows').innerHTML = rows.map(r => `
    <div class="row ${seen.has(r.id)?'seen':''} ${r.status==='outdated'?'out':''}"
         data-id="${esc(r.id)}" aria-selected="${state.sel===r.id}">
      <div style="min-width:0;flex:1">
        <div class="t">${esc(r.title)}</div>
        <div class="m">
          <span class="st ${r.status}"><span class="g">${GLYPH[r.status]||'○'}</span>${LABEL[r.status]||r.status}</span>
          <span class="dot">·</span><span>${esc(r.type)}</span>
          <span class="dot">·</span><span>${esc(r.project)}</span>
          ${r.drifted?'<span class="drift"><i></i>drifted</span>':''}
        </div>
        ${r.links.length?`<div class="links">${r.links.map(l=>`<span class="link">${esc(l)}</span>`).join('')}</div>`:''}
      </div>
      <div class="rowend">
        <span>${r.age>=0? r.age+'d' : '—'}</span>
        ${short.has(r.id)?'<span class="mark">★</span>':seen.has(r.id)?'<span class="mark">✓</span>':''}
      </div>
    </div>`).join('') || '';
  if (!rows.length) $('#rows').innerHTML =
    `<div class="empty"><h2>Nothing matches that</h2>
     Clear the search, or widen the filter — archived notes are hidden unless you ask for them.
     <div style="margin-top:14px"><button class="btn" id="clear">Clear filters</button></div></div>`;
  if (!rows.find(r => r.id === state.sel)) state.sel = rows[0]?.id || null;
}

let lastRendered = null;
function renderDetail(){
  const r = DATA.items.find(x => x.id === state.sel);
  const d = $('#detail');
  if (state.sel !== lastRendered){
    d.scrollTop = 0; lastRendered = state.sel;
    if (SERVED && state.sel) api('/api/feedback',
      {item_id:state.sel, event:'opened', query:state.q || null});
  }
  if (state.stopped){
    const list = DATA.items.filter(x => short.has(x.id));
    d.innerHTML = `<div class="done">
      <div class="kicker">Stopped for now</div>
      <h2>${seen.size} reviewed this sitting.</h2>
      <p style="color:var(--pm-ink-2);font-size:14px">
        ${list.length ? 'Shortlisted, ready to promote in the terminal:' :
        'Nothing shortlisted. Promotion always happens in the terminal.'}</p>
      <pre class="sh">cd ~/Documents/repo/product-memory &amp;&amp; uv run pm review${
        list.length ? '\n\n# shortlisted:\n' + list.map(x=>'#  '+x.id).join('\n') : ''}</pre>
      <div class="actions">
        <button class="btn btn-primary" id="copysh">Copy commands</button>
        <button class="btn" id="keepgoing">Keep going</button>
      </div></div>`;
    return;
  }
  if (!r){ d.innerHTML = `<div class="empty"><h2>Nothing selected</h2>Pick a note on the left.</div>`; return; }
  const meta = [`<div><div class="lab">Written against</div><div class="val">${esc(r.sha||'—')}</div></div>`];
  if (r.anchor) meta.push(`<div class="hi"><div class="lab">Anchored to code</div><div class="val">${esc(r.anchor)}</div></div>`);
  if (r.refs.length) meta.push(`<div class="hi"><div class="lab">Asked for by</div><div class="val">${r.refs.map(esc).join(' · ')}</div></div>`);
  d.innerHTML = `
    <div class="crumb"><span>${esc(r.project)}${r.repository?' / '+esc(r.repository):''}</span>
      <span class="dot">·</span><span>${esc(r.type)}</span>
      <span class="dot">·</span><span>${esc(r.id)}</span></div>
    <h1 class="dtitle">${esc(r.title)}</h1>
    <div class="m" style="display:flex;gap:9px;align-items:center;font-size:12.5px;margin-bottom:14px">
      <span class="st ${r.status}"><span class="g">${GLYPH[r.status]||'○'}</span>${LABEL[r.status]||r.status}</span>
      ${r.updated?`<span class="dot">·</span><span class="sub">${esc(r.updated)}</span>`:''}
    </div>
    ${r.drifted?`<div class="driftbar"><b>Drifted.</b> The code this describes changed after the note was written — trust the code, then fix or retire this note.</div>`:''}
    <div class="meta">${meta.join('')}</div>
    ${r.key.map(s => `<div class="keysec ${s.label.startsWith('GOTCHA')?'gotcha':''}">
        <div class="lab">${esc(s.label)}</div><div class="txt">${esc(s.text)}</div></div>`).join('')}
    ${r.lead && !r.key.length ? `<div class="prose"><div class="txt md">${
        md(r.lead.slice(0, LEAD_CAP))}${r.lead.length > LEAD_CAP
        ? `<p class="hint">Excerpt. The whole note lives in the file below.</p>` : ''}</div></div>` : ''}
    ${r.prose.length?`<div class="prose">${r.prose.map(s=>`<div><div class="lab">${esc(s.label)}</div><div class="txt md">${md(s.text)}</div></div>`).join('')}</div>`:''}
    ${r.truncated?`<p class="hint" style="margin-top:18px">Truncated — full note at ${esc(r.path)}</p>`:''}
    <div class="actions">
      <button class="btn" id="aseen">${seen.has(r.id)?'Seen ✓':'Mark seen'}</button>
      <button class="btn ${short.has(r.id)?'btn-primary':''}" id="ashort">${short.has(r.id)?'Shortlisted ★':'Shortlist'}</button>
      <button class="btn btn-ghost" id="acopy">Copy id</button>
      <span style="width:1px;height:22px;background:var(--pm-line)"></span>
      <button class="btn" id="ahelp" title="Rank this higher next time">Helpful</button>
      <button class="btn" id="awrong" title="Sink this and flag it for review">Wrong</button>
      <span class="hint">j / k move · m mark · s shortlist · c copy</span>
    </div>`;
}

function render(){ fillScope(); renderChips(); renderSitting(); renderRows(); renderDetail();
  $('#sub').textContent = `${DATA.items.length.toLocaleString()} items · ${DATA.projects.length} projects · read-only`; }

let toastTimer;
function toast(msg){
  const t = $('#toast'); t.textContent = msg; t.classList.add('on');
  clearTimeout(toastTimer); toastTimer = setTimeout(()=>t.classList.remove('on'), 1600);
}
function move(step){
  const rows = visible();
  const i = rows.findIndex(r => r.id === state.sel);
  const next = rows[Math.max(0, Math.min(rows.length-1, i+step))];
  if (next){ state.sel = next.id; renderRows(); renderDetail();
    document.querySelector('.row[aria-selected="true"]')?.scrollIntoView({block:'nearest'}); }
}
function toggleSeen(){ if(!state.sel) return;
  const on = !seen.has(state.sel);
  on ? seen.add(state.sel) : seen.delete(state.sel);
  save(state.sel, 'seen', on); renderSitting(); renderRows(); renderDetail(); }
function toggleShort(){ if(!state.sel) return;
  const on = !short.has(state.sel);
  on ? short.add(state.sel) : short.delete(state.sel);
  save(state.sel, 'short', on); toast(on?'Shortlisted':'Removed from shortlist');
  renderSitting(); renderRows(); renderDetail(); }
function copyId(){ if(!state.sel) return;
  navigator.clipboard?.writeText(state.sel); toast('Copied id'); }

document.addEventListener('click', e => {
  const chip = e.target.closest('.chip');
  if (chip){ state.chip = chip.dataset.chip; render(); return; }
  const row = e.target.closest('.row');
  if (row){ state.sel = row.dataset.id; renderRows(); renderDetail(); return; }
  const id = e.target.id;
  if (id==='aseen') toggleSeen();
  else if (id==='ashort') toggleShort();
  else if (id==='acopy') copyId();
  else if (id==='keys') $('#help').showModal();
  else if (id==='stop'){ state.stopped = true; renderDetail(); }
  else if (id==='keepgoing'){ state.stopped = false; renderDetail(); }
  else if (id==='clear'){ state.q=''; state.chip=''; state.project=''; state.type='';
    $('#q').value=''; render(); }
  else if (id==='reset'){ seen.clear(); short.clear();
    SERVED ? api('/api/marks/reset', {}) : save(); toast('Marks cleared'); render(); }
  else if (id==='ahelp'||id==='awrong'){
    const ev = id==='ahelp' ? 'helpful' : 'wrong';
    if (SERVED && state.sel){ api('/api/feedback', {item_id:state.sel, event:ev, query:state.q});
      toast(ev==='helpful' ? 'Marked helpful — it will rank higher'
                           : 'Marked wrong — it will sink and be flagged'); }
    else toast('Feedback needs `pm serve`'); }
  else if (id==='copysh'){ navigator.clipboard?.writeText($('.sh').textContent); toast('Copied'); }
});
function fillScope(){
  const count = (key, v) => DATA.items.filter(r => r[key] === v).length;
  $('#project').innerHTML = '<option value="">All projects</option>' +
    DATA.projects.map(p => `<option value="${p}" ${state.project===p?'selected':''}>${p} (${count('project',p)})</option>`).join('');
  $('#type').innerHTML = '<option value="">All types</option>' +
    DATA.types.map(t => `<option value="${t}" ${state.type===t?'selected':''}>${t} (${count('type',t)})</option>`).join('');
}
$('#project').addEventListener('change', e => { state.project = e.target.value; render(); });
$('#type').addEventListener('change', e => { state.type = e.target.value; render(); });
let searchTimer;
$('#q').addEventListener('input', e => {
  state.q = e.target.value;
  if (!SERVED){ apiIds = null; renderRows(); renderDetail(); return; }
  clearTimeout(searchTimer);
  searchTimer = setTimeout(async () => {
    const q = state.q.trim();
    if (!q){ apiIds = null; renderRows(); renderDetail(); return; }
    const r = await api(`/api/search?q=${encodeURIComponent(q)}` +
      (state.project?`&project=${encodeURIComponent(state.project)}`:'') +
      (state.type?`&type=${encodeURIComponent(state.type)}`:''));
    apiIds = r.ids; renderRows(); renderDetail();
  }, 180);
});
$('#sort').addEventListener('change', e => { state.sort = e.target.value; renderRows(); renderDetail(); });
document.addEventListener('keydown', e => {
  if (e.target.matches('input,select,textarea')){ if(e.key==='Escape') e.target.blur(); return; }
  if (e.key==='j') move(1);
  else if (e.key==='k') move(-1);
  else if (e.key==='m') toggleSeen();
  else if (e.key==='s') toggleShort();
  else if (e.key==='c') copyId();
  else if (e.key==='/'){ e.preventDefault(); $('#q').focus(); }
  else if (e.key==='?') $('#help').showModal();
});
async function boot(){
  paintTheme();
  if (SERVED){
    DATA = await api('/api/items');
    (DATA.marks?.seen || []).forEach(i => seen.add(i));
    (DATA.marks?.short || []).forEach(i => short.add(i));
  }
  render();
}
boot();
</script></body></html>
"""
