# Canonical agent instruction block

This is the single source of truth for the product-memory instructions given to
coding agents. It is installed at **user scope** (`~/.claude/CLAUDE.md`) so it
applies in every repository without editing each one.

Install or update it with `pm wire` — it replaces the existing
`## Product memory` section rather than stacking a second copy, backs up what
it replaces, and writes nothing when the file is already current. Scope it to
one repo instead with `pm wire --target ./CLAUDE.md`, or to Codex with
`pm wire --target ./AGENTS.md`.

---

## Product memory (MCP server: `product-memory`)

A local Product Memory server holds durable what/why knowledge for all of these
projects: <list your projects here — the ids you use in projects.yaml>.
It explains what the system MEANS and WHY it was built this way; the current
code is the source of truth for HOW.

**Before planning any non-trivial change**, call `get_task_context` with the
task, the project/repository if known, and the `paths` you expect to touch —
the paths are also what activate any prospective intentions.

**Also call:**
- `get_domain_rules` before touching money paths, wallets/settlement, auth, or
  tenant isolation.
- `why_code(file, symbol)` before rewriting an existing function — it returns
  why that function exists and why it is written that way. Do not undo a past
  decision you have not read.
- `get_related_decisions` when changing service boundaries, database ownership,
  message contracts, or public APIs.
- `get_project_overview` when entering a repository for the first time.

**Memory is advisory.** Current code, migrations, and tests win. When memory
contradicts the code, follow the code and REPORT the conflict — never silently
pick a side, and never edit code to match a stale memory.

**`pending_intentions` in the task context are obligations, not suggestions** —
work a past session promised to do when exactly this changed. Act on them, or
say plainly why not; call `resolve_intention` once you have. Call
`record_intention` for work you find but cannot do now, when its trigger is
nameable ("when capture.py changes, re-check the refund path") — better than a
TODO comment, because it goes looking for the next session instead of waiting to
be read.

**At task completion**, call `propose_memory` for:
- each function you added or meaningfully changed —
  `type='code_symbol'`, with `file` and `symbol` set, and a body of:
  `WHAT:` / `WHY:` / `WHY THIS WAY:` / `GOTCHA:` (omit sections that add
  nothing);
- the task itself — `type='worklog'`, what changed and why, with the PR number
  in `source` when there is one.

Also call it when the user asks "why does X work this way?" and you research the
answer — so the answer is remembered instead of re-derived.

Written memories are auto-approved by default and recorded with
`verified_by='auto'`, so a reader can always tell a machine-approved note from
one a person checked; `PM_REVIEW=1` queues them in an inbox for `pm review`
instead. What auto-approve never relaxes: secrets are redacted before the write,
and a memory a HUMAN verified is queued rather than overwritten. Never put
credentials, tokens, or passwords in a memory — the store is committed to git.
