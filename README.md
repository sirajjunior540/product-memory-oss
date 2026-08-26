# Product Memory

A what/why memory server for coding agents, over MCP. It answers what a
piece of a system *means* and *why it was built that way* — down to the
function level — so an agent (or you) stops re-deriving or re-breaking a
decision someone already made. The current code stays the source of truth
for *how*; this store never tries to replace it.

This repo ships with a small **synthetic demo store** (`memory-store/`) —
two fictional services, `orbitcart` (checkout/payments) and `beacon`
(notification dispatch) — so `pm eval`, the tests, and the MCP tools all run
out of the box without pointing at anyone's real codebase. Point
`projects.yaml` at your own repos to use it for real.

## Get it running — no coding experience needed

**1. Download it.** Pick whichever is easier:
   - If you have Git: open Terminal and run `git clone <this repo's URL>`
   - If you don't: on the GitHub page, click the green **Code** button →
     **Download ZIP**, then unzip it.

**2. Open a terminal inside the folder you just downloaded.**
   - **Mac:** find the folder in Finder, right-click it, choose *New Terminal
     at Folder* (or open Terminal and type `cd ` followed by dragging the
     folder in, then press Enter).
   - **Windows:** open the folder in File Explorer, hold Shift and
     right-click inside it, choose *Open PowerShell window here*.
   - **Linux:** right-click inside the folder in your file manager, choose
     *Open Terminal Here* (varies by desktop).

**3. Run the setup script.**
   - **Mac / Linux:** type `bash setup.sh` and press Enter.
   - **Windows:** type `.\setup.ps1` and press Enter. If it says the script
     is blocked, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`
     once first, then try again.

That's it — it installs everything this project needs (nothing system-wide,
no admin password), builds the included demo, and runs a real search to
prove it works. You'll see something like:

```
✓ Python 3 found (3.13.5)
✓ uv found
✓ Dependencies installed
✓ Demo memory store indexed

Trying a real search against the demo store...
  8.75  [adr/verified] adr-0004-idempotency-keys-generated-client-side
        ADR-0004: idempotency keys are generated client-side, not server-side
```

If Claude Code is already on your machine, the script will offer to connect
Product Memory to it — say yes, restart Claude Code, and it's live for every
project. If not, or if you use a different coding agent, see **MCP tools**
below and point your agent's MCP config at
`uv run --directory <this folder> python -m product_memory.server`.

**You never start this server yourself.** It speaks MCP over stdio, so the
agent launches it as a subprocess when it needs it and shuts it down after —
there is no port, no daemon, and nothing to leave running. `pm serve` is a
separate, optional thing: a local web page for *you* to browse the store.

To connect it by hand, or on another machine:

```bash
# every project on this machine (what setup.sh does)
claude mcp add --scope user product-memory -- \
    uv run --directory "$(pwd)" python -m product_memory.server

claude mcp get product-memory     # check it: should say ✔ Connected
```

Scopes, if you need a different one: `--scope user` is per-machine and
all-projects; `--scope local` is you-only in the current project; `--scope
project` writes a committed `.mcp.json`, which is how you hand a *team* the
same server — anyone who opens that repo is prompted to approve it, and
approval is all they do. The catch with `project` scope is that the command
line has to resolve on their machine too, so it only works if everyone has the
clone in the same relative place.

The MCP registration is only half of it. The tools exist as soon as the server
connects, but an agent still has to be told *when* to call them — that part
lives in `CLAUDE.md` — see **Wiring it into your agent** below for the block to
copy.

Once it's running, try:
```bash
uv run pm serve             # a local web page to browse the memory
uv run pm search "your question here"
```

When you're ready to use it for real (not the demo), open `projects.yaml`
and point it at your own repositories instead.

## The two design bets

**Nothing an agent writes is trusted on arrival.** Every fact proposed via
`propose_memory` gets `status: proposed` — never `verified` — until a human
runs `pm review`. Trusting a wrong memory costs more than missing a right
one, so the default is "written," not "true."

**Ranking is measured, not assumed.** `pm eval` scores keyword search (BM25
over SQLite FTS5) against a semantic vector index on a fixed set of real
questions with known answers, and re-checks it on every run rather than
settling it once. Whichever ranks better *this run* is the one that ranks —
in the author's private corpus (1,192 items) that's keyword at 0.785 MRR vs.
0.436 for semantic-only — with the vector index only appended below it as
extra recall, never reordering keyword's result. On this repo's small
12-question demo set, keyword alone finds all 12 (`pm eval` →
`0.917 MRR, 12/12`); run `pm embed` first if you want the semantic/fusion
rows in the comparison too. See `eval/queries.json` and
`product_memory/evaluate.py`. (The private-corpus figures predate the Porter
stemming + stopword change that took the demo set from 0.812 to 0.917; the
demo number is the current one.)

**And activation is measured separately, on its false-fire rate.** Prospective
memory (below) is not scored by MRR — there is no ranked list, an obligation
either fires or it does not, and the expensive mistake is asymmetric. A missed
fire costs one forgotten obligation; a false fire costs the reader's attention
on every later fire, including the real ones. So `eval/activations.json` states
the *complete* expected set for each event, and anything that fires outside it
fails the run. `pm eval` reports both scores.

## How memory gets populated

Never a full backfill — it would be stale before it finished. Four channels:

| # | Channel | When | What lands |
|---|---------|------|------------|
| 1 | Docs import | once per repo | pointers/summaries of CLAUDE.md, CONVENTIONS.md, planning docs — never forked copies |
| 1b | Doc-tree import | once per large docs tree | bulk import with hard filtering (drops vendored docs, stubs, duplicates, "✅ Fixed!" session reports) |
| 2 | Change-time capture | every finished agent task | agent calls `propose_memory` → lands as `proposed` → promoted with `pm review` |
| 3 | Ask-time backfill | whenever you ask "why does X work like this?" | the agent researches once, answers you, and proposes the answer as a memory |
| 4 | Prospective capture | when an agent finds work it cannot do yet | `record_intention` → an obligation that activates later, when the trigger it names actually happens |

## Layout

```
memory-store/           canonical store — markdown files in git, one fact each
  _inbox/               agent proposals awaiting human promotion (or auto-approved, see below)
  <project>/<repo>/     verified + promoted items
demo-repos/             tiny stub repos the demo store's code_symbol entries point at
projects.yaml           registry: project -> repos -> disk paths
product_memory/
  models.py             data contracts (MemoryItem, TaskContext, WhyCard, ...)
  store.py              parse/iterate/propose store files
  index.py              SQLite FTS5 build + ranked search (disposable index)
  semantic.py           chunking + vector index, used for recall only
  evaluate.py           `pm eval` — MRR per retrieval mode, the ranking gate
  conventions.py        derive a repo's house style (declared + observed)
  retrieval.py          packet assembly (deterministic, no LLM)
  intentions.py         prospective memory: obligations + the trigger matcher
  instructions.py       `pm wire` — installs the CLAUDE.md rules idempotently
  doctor.py             `pm doctor` — the checks for how this store has failed before
  branches.py           `pm reconcile` — did the branch this memory came from land?
  staleness.py           flags memories whose source code/doc changed since
  server.py             FastMCP stdio server — the MCP tools
  webapp.py             FastAPI local server (`pm serve`), loopback only
  dashboard.py          the review queue UI
  ingest/                importers + secret redaction
  cli.py                `pm` — the commands below
INSTRUCTION_BLOCK.md    the agent rules — source of truth, installed by `pm wire`
eval/queries.json       retrieval cases with known answers
eval/activations.json   activation cases — including what must NOT fire
tests/
```

## Commands

```bash
pm serve                 # live local server: real search, feedback, persisted marks
pm dashboard --open      # generate the standalone review-queue file
pm search "query"        # ranked search from the terminal
pm eval                  # score retrieval against eval/queries.json — run before ranking changes
pm conventions --project beacon --repo beacon   # derive a repo's house style
pm review                # the only path from proposed to verified
pm index && pm embed     # rebuild the keyword index and the chunked vector index
pm stale                 # notes whose source moved on
pm doctor                # health checks; exit 1 on errors — wire it to a hook
pm reconcile             # resolve branch-scoped memories once the branch lands
pm wire                  # install the agent rules into ~/.claude/CLAUDE.md
pm wire --check          # is that file current? (writes nothing)
pm intentions            # open obligations (prospective memory)
pm intentions --all      # including the closed and retired ones
pm fire --since HEAD~5   # what those commits activated; git as the event source
pm fire --since HEAD~5 --dry-run   # same, without counting the fires
```

## MCP tools

`get_task_context` · `search_product_memory` · `get_project_overview` ·
`get_domain_rules` · `get_related_decisions` · `why_code(file, symbol)` ·
`get_recent_work` · `propose_memory` (writes `proposed`, or auto-approves with
redaction — see `PM_REVIEW=1` to force quarantine instead) ·
`record_intention` · `resolve_intention` · `get_pending_intentions`

## Prospective memory: what we promised to do later

Everything above is **pull**. An agent asks a question and the store answers
it; nothing surfaces unless somebody thinks to look. That leaves one specific
failure untouched — the thing an agent worked out correctly in one session and
nobody remembers in the session where it finally matters:

> "If the payment contract changes, the refund path needs re-deriving."

Recorded as a fact, that sentence only comes back if a future session happens
to search for it. Recorded as an **intention**, it comes back when
`capture.py` changes.

| Memory | Question it answers | How it reaches you |
|---|---|---|
| semantic (rules, ADRs, invariants) | what do we know | retrieved when you ask |
| episodic (incidents, worklog) | what happened | retrieved when you ask |
| **prospective (intentions)** | **what did we promise to do when X happens** | **activated by X** |

**There is no daemon, deliberately.** The store is markdown in git and
`index.sqlite` is disposable — that is what makes the whole thing reviewable in
a pull request, and a trigger daemon would buy push semantics by giving it up.
So activation borrows the moments an agent already crosses:

1. **`get_task_context(task, paths=…)`** — agents are already told to call this
   before planning, and it carries the paths the task is about. That is an event
   announcement in all but name, so any intention those paths activate rides
   back in `pending_intentions`. Read-only: it reports, it does not count fires.
2. **`pm fire --since <ref>`** — git as the event source. `staleness.py` already
   asks git "did this file change after the memory was written"; activation asks
   the same question with the opposite verb — did the world move *into* an
   obligation. Run it from a `post-commit` hook or in CI. This is the path that
   counts fires.
3. **`resolve_intention`** — the agent that satisfied an obligation is the only
   thing that knows it is closed.

Three trigger types, matched structurally before anything fuzzy is tried:

```
path    orbitcart/payments/capture.py      exact file
        orbitcart/payments/               anything in the directory
        orbitcart/payments/*.py           glob
symbol  orbitcart/payments/capture.py::capture_payment
                                          that name, in a diff to that file
date    2026-09-01                        on or after it
```

A trigger written as a bare `capture.py` matches that path exactly and *not*
every `capture.py` in the tree — the near-miss is the whole risk here, so
matching stays deliberately literal. Naming the task's own symbol in the task
text is a second tier, reported as `tier: "text"`, so a reader can tell "your
diff touched this" from "your sentence mentioned this".

**Two guards, neither optional.** Every intention expires (90 days by default),
and anything that fires five times without being resolved is retired as too
broad. The failure that kills a feature like this is not the fire it misses —
it is the false fire that teaches its reader to skip the block, which costs the
real fires too. `pm eval` scores exactly that (see the second design bet above),
and `state` (`pending → fired → done/retired`) is kept separate from `status`
(`proposed`/`verified`), so an agent closing an obligation can never launder a
proposal into a verified fact.

## Setup

New to this and just want it running? Use `bash setup.sh` (`.\setup.ps1` on
Windows) instead — see **Get it running** above. The manual steps below are
the same thing, spelled out:

```bash
git clone <this repo>
cd product-memory
uv sync
uv run pytest
uv run python -m product_memory.cli eval   # or: pm eval, once installed

# register for ALL repos (user scope):
claude mcp add --scope user product-memory -- \
  uv run --directory "$PWD" python -m product_memory.server

# and install the rules that tell an agent when to call it:
uv run pm wire
```

Then point `projects.yaml` at your own repositories, delete or keep the demo
`orbitcart`/`beacon` entries, and start capturing real memories with
`propose_memory` as you work.

## Branch-scoped memories

A memory written on a feature branch describes code that is not on the default
branch yet. Returned from `why_code` it reads exactly as authoritative as one
that is — the mirror image of staleness: wrong about the present rather than
about the past. `source_commit` cannot cover this. If the branch is abandoned,
staleness reports "the file changed since source_commit", which sounds like
*re-verify this* when the truth is *this was never adopted* — same signal,
opposite remedy.

So writes record the branch when it is not the default one, and `pm reconcile`
resolves them later:

```bash
pm reconcile --dry-run   # classify without writing
pm reconcile             # promote the merged, retire the dropped
```

| Verdict | What happens |
|---|---|
| **merged** | promoted: scope dropped, `source_commit` re-anchored to the default branch's tip so staleness measures from where the code actually is |
| **abandoned** | marked `outdated` — excluded from answers, **kept in the store**. "We tried this and dropped it" is often the most valuable note there is, and the next person to propose that design deserves to find it |
| **open** | left scoped, and penalised in ranking |
| **unknown** | reported, never guessed at (usually a missing checkout) |

Merged branches are still detected after the branch is deleted, which is the
normal case when a host deletes on merge: `source_commit` is what survives, and
that is why it is captured at write time.

**Branch is metadata, never part of the id.** Keying by branch would turn the
same fact written on two branches into two live rival notes under different ids —
the duplicate-id collision this store already had to fix once, except by design.
It would also break updates, since `write_verified` overwrites by id. A scoped
memory takes a rank penalty instead, and is never hidden: "why did we do it that
way on that branch" is a real question and the note is the only answer to it.

`pm doctor` reports what is unreconciled; `pm reconcile` is what changes the
store. Doctor stays read-only, with a test that says so.

## `pm doctor` — because a memory store fails quietly

Nothing errors when a memory store goes wrong. Answers just get worse, and
nobody is told. Every check in `pm doctor` exists because of something that
happened silently in a real store, not because it seemed prudent:

| Check | The failure it caught |
|---|---|
| `index` | `pm index` refused to rebuild for weeks. Writes never touch the index, so every `propose_memory` looked fine while retrieval served a stale one. |
| `registry` | The largest project in the store had no `projects.yaml` entry, so staleness could not check it and activation never scanned it. |
| `registry-paths` | Registry entries kept pointing at repositories that had moved. A moved checkout looks exactly like a clean bill of health. |
| `anchors` | A sixth of anchored memories described files that no longer existed — and kept being retrieved as authoritative. |
| `domain-rules` | Half the store was `proposed`, while `get_domain_rules` filters to verified only. The guard the instructions call mandatory was answering from a fraction of what the store knew. |
| `secrets` | Credential shapes in a git-committed store. |
| `intentions` | Obligations naming a repo that cannot be resolved, so no commit can ever activate them. |

```bash
pm doctor                # everything, with the checks that passed
pm doctor --quiet        # only problems
pm doctor --strict       # exit non-zero on warnings too, not just errors
pm doctor --json         # for a hook or CI
```

Errors fail the run; warnings do not, unless `--strict`. That split is
deliberate: a store that cannot be indexed is broken, while one with a few dead
anchors is merely degraded — and failing a cron job over the second kind trains
whoever reads it to ignore the first.

## Wiring it into your agent

Registering the server makes the tools *available*. It does not make an agent
*use* them — nothing here fires unless the agent is told when to call it. That
is a separate layer, and the two candidates are not equally strong: the server's
own instructions are read once when it connects, while `CLAUDE.md` is
re-injected every session. Use the strong one.

`INSTRUCTION_BLOCK.md` is the single source of truth for that text. Install it:

```bash
uv run pm wire                       # into ~/.claude/CLAUDE.md (all projects)
uv run pm wire --target ./CLAUDE.md  # or scope it to one repo
uv run pm wire --target ./AGENTS.md  # Codex reads this instead
uv run pm wire --check               # what would change; writes nothing
uv run pm wire --print               # just print the block
```

`setup.sh` / `setup.ps1` offer this straight after registering the server, so a
fresh install gets both layers.

It is safe to re-run. `pm wire` replaces *only* the `## Product memory` section
and leaves every other section byte for byte; it writes nothing at all when the
file is already current; it backs up what it replaces to
`CLAUDE.md.bak-<timestamp>`; and it asks before overwriting a section that
differs from the canonical block (`--yes` skips the prompt, for scripts). The
file belongs to you and you edit it by hand — those four properties are the
whole reason this is a command and not a `cat >>`.

Edit `INSTRUCTION_BLOCK.md` and re-run `pm wire` to change the rules; the first
thing to edit is the project list, which ships as a placeholder.

Until you do, `pm wire` will *create* a `CLAUDE.md` from the template but will
refuse to overwrite a section that already has a real project list in it — two
clones of this project (say a public one and your own) hold two different blocks
aimed at the same default file, and the placeholder must never win that race.

For the git-driven half of prospective memory, add a hook so commits activate
intentions without anyone remembering to ask:

```bash
# .git/hooks/post-commit  (chmod +x)
uv run --directory /path/to/product-memory pm fire --since HEAD~1 || true
```

## Secrets

Anything written into the store is passed through `redact_secrets` — a
known-literals list (`secret-literals.txt`, gitignored, or `PM_SECRET_LITERALS`)
plus a generic credential-shape heuristic (label + high-entropy value in
proximity). The demo store ships with nothing to redact; `pm eval`'s test
suite includes a CI guard (`test_demo_store_is_clean`) asserting exactly that.

## License

MIT — see [LICENSE](LICENSE).
