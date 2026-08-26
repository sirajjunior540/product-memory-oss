"""`pm` CLI — operate the store without an agent.

    pm index                 rebuild index.sqlite from memory-store/
    pm search "query"        test retrieval by hand (retrieval quality gate)
    pm stale                 items whose source changed since source_commit
    pm doctor                health checks — a memory store fails quietly
    pm reconcile             promote merged branch memories, retire dropped ones
    pm wire                  install the agent instruction block into CLAUDE.md
    pm intentions            open prospective-memory obligations
    pm fire --since REF      what those commits activated (git as event source)
    pm review                list/approve _inbox/ proposals
    pm ingest claude|docs    run importers (--apply to write, default dry-run)
    pm dashboard             generate a local HTML browser (never uploaded)
"""

from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pm", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("index", help="rebuild the search index from the store")
    sub.add_parser("embed", help="build the chunked vector index for hybrid search")

    p_eval = sub.add_parser("eval", help="score retrieval against eval/queries.json")
    p_eval.add_argument("--limit", type=int, default=10)

    p_conv = sub.add_parser("conventions",
                            help="derive a repo's house style (declared + observed)")
    p_conv.add_argument("--project", required=True)
    p_conv.add_argument("--repo", dest="repository", required=True)
    p_conv.add_argument("--save", action="store_true",
                        help="propose it as a memory instead of printing")

    p_serve = sub.add_parser("serve", help="run the live local server (search + feedback)")
    p_serve.add_argument("--port", type=int, default=8787)
    p_serve.add_argument("--host", default="127.0.0.1")

    p_dash = sub.add_parser("dashboard", help="generate a local HTML browser for the store")
    p_dash.add_argument("--open", action="store_true", dest="open_it",
                        help="open it in the default browser")

    p_search = sub.add_parser("search", help="ranked search against the index")
    p_search.add_argument("query")
    p_search.add_argument("--project")
    p_search.add_argument("--repo")
    p_search.add_argument("--limit", type=int, default=10)

    p_stale = sub.add_parser("stale", help="report memories whose source changed")
    p_stale.add_argument("--project")

    p_doc = sub.add_parser(
        "doctor", help="check the store's connection to reality (exit 1 on errors)")
    p_doc.add_argument("--project", help="limit the checks to one project")
    p_doc.add_argument("--strict", action="store_true",
                       help="fail on warnings too, not just errors")
    p_doc.add_argument("--quiet", action="store_true",
                       help="only print problems, not the checks that passed")
    p_doc.add_argument("--json", action="store_true", dest="as_json",
                       help="machine-readable output")

    p_rec = sub.add_parser(
        "reconcile",
        help="resolve branch-scoped memories against the default branch")
    p_rec.add_argument("--project")
    p_rec.add_argument("--dry-run", action="store_true", dest="dry_run",
                       help="classify without writing anything")

    p_wire = sub.add_parser(
        "wire", help="install the agent instruction block into ~/.claude/CLAUDE.md")
    p_wire.add_argument("--target", help="file to install into "
                        "(default ~/.claude/CLAUDE.md; use a repo's CLAUDE.md "
                        "or AGENTS.md to scope it to one project)")
    p_wire.add_argument("--check", action="store_true",
                        help="report what would change and exit non-zero if "
                             "the file is not current; writes nothing")
    p_wire.add_argument("--print", action="store_true", dest="print_only",
                        help="print the block and exit")
    p_wire.add_argument("--yes", action="store_true",
                        help="replace an existing, differing section without "
                             "asking (for setup scripts)")
    p_wire.add_argument("--no-backup", action="store_false", dest="backup",
                        help="skip the timestamped backup")

    p_int = sub.add_parser("intentions",
                            help="list prospective-memory obligations")
    p_int.add_argument("--project")
    p_int.add_argument("--repo", dest="repository")
    p_int.add_argument("--all", action="store_true", dest="show_all",
                       help="include closed (done/retired/expired) ones")

    p_fire = sub.add_parser(
        "fire", help="activate intentions against a range of commits")
    p_fire.add_argument("--since", default="HEAD~1",
                        help="base ref for the diff (default HEAD~1)")
    p_fire.add_argument("--until", default="HEAD")
    p_fire.add_argument("--project")
    p_fire.add_argument("--repo", dest="repository")
    p_fire.add_argument("--paths", nargs="*",
                        help="changed paths instead of asking git (testing)")
    p_fire.add_argument("--dry-run", action="store_true", dest="dry_run",
                        help="report without counting fires or retiring anything")

    p_review = sub.add_parser("review", help="walk _inbox/ proposals, promote or reject")
    p_review.add_argument("--by", default="siraj", help="verified_by name on approval")
    p_review.add_argument("--list-only", action="store_true", help="print, don't prompt")

    p_propose = sub.add_parser(
        "propose", help="create a proposed memory (same path the MCP tool uses)"
    )
    p_propose.add_argument("--type", required=True, dest="mem_type")
    p_propose.add_argument("--project", required=True)
    p_propose.add_argument("--repo", dest="repository")
    p_propose.add_argument("--title", required=True)
    p_propose.add_argument("--file", dest="anchor_file")
    p_propose.add_argument("--symbol")
    p_propose.add_argument("--source", help="PR number, doc path, or incident id")
    p_propose.add_argument("--tags", nargs="*", default=[])
    p_propose.add_argument("--content", help="raw body; or use --what/--why/...")
    p_propose.add_argument("--what")
    p_propose.add_argument("--why")
    p_propose.add_argument("--need", help="the PRD/ticket requirement behind it")
    p_propose.add_argument("--refs", nargs="*", default=[],
                           help="PRD paths, ticket ids, issue URLs")
    p_propose.add_argument("--why-this-way", dest="why_this_way")
    p_propose.add_argument("--gotcha")

    p_ingest = sub.add_parser("ingest", help="run an importer")
    p_ingest.add_argument("importer", choices=["claude", "docs", "tree"])
    p_ingest.add_argument("--apply", action="store_true", help="write (default dry-run)")
    p_ingest.add_argument("--path", help="tree: doc root to import")
    p_ingest.add_argument("--project", help="tree: project id")
    p_ingest.add_argument("--repo", dest="repository", help="tree: repository id")

    args = parser.parse_args(argv)

    if args.command == "index":
        from . import index
        n = index.build()
        print(f"indexed {n} items -> {index.DB_PATH.name}")
        return 0

    if args.command == "embed":
        from . import semantic
        items, chunks = semantic.build()
        print(f"embedded {chunks} chunks from {items} items -> {semantic.VECTORS_PATH.name}")
        return 0

    if args.command == "eval":
        from .evaluate import activation_report, report
        rc = report(limit=args.limit)
        return activation_report() or rc

    if args.command == "conventions":
        from datetime import date

        from .config import repo_path
        from .conventions import as_memory_body, profile
        from .models import MemoryItem
        from .store import write_proposed

        root = repo_path(args.project, args.repository)
        if root is None:
            parser.error(f"unknown repo {args.project}/{args.repository}")
        prof = profile(args.project, args.repository, root)
        body = as_memory_body(prof)
        if not args.save:
            print(body)
            return 0
        item = MemoryItem(
            id=f"convention-{args.project}-{args.repository}",
            project=args.project, repository=args.repository,
            type="integration_rule",
            title=f"House style — {args.repository}: how code is written here",
            status="proposed", source="derived by `pm conventions`",
            updated_at=date.today(), tags=["conventions", "style", "onboarding"],
            content=body,
        )
        print(f"proposed: {write_proposed(item)}")
        print("  review it — observed patterns are evidence, not law")
        return 0

    if args.command == "serve":
        from .webapp import serve
        serve(host=args.host, port=args.port)
        return 0

    if args.command == "dashboard":
        import subprocess as _sp

        from .dashboard import build
        path, n = build()
        print(f"{n} items -> {path}")
        if args.open_it:
            _sp.run(["open", str(path)], check=False)
        else:
            print(f"open it with:  open {path}")
        return 0

    if args.command == "search":
        from . import index
        hits = index.search(
            args.query, project=args.project, repository=args.repo, limit=args.limit
        )
        if not hits:
            print("no results")
            return 1
        for h in hits:
            i = h.item
            print(f"{h.score:6.2f}  [{i.type}/{i.status}] {i.id}")
            print(f"        {i.title}")
        return 0

    if args.command == "stale":
        from .staleness import stale_items
        reports = stale_items(project=args.project)
        for r in reports:
            print(f"{r.item_id}: {r.reason}")
        print(f"{len(reports)} stale/uncheckable item(s)")
        return 0 if not reports else 1

    if args.command == "doctor":
        import json as _json

        from . import doctor

        findings = doctor.run(project=args.project)
        errors = [f for f in findings if f.level == doctor.ERROR]
        warns = [f for f in findings if f.level == doctor.WARN]

        if args.as_json:
            print(_json.dumps([
                {"check": f.check, "level": f.level, "summary": f.summary,
                 "detail": f.detail, "fix": f.fix}
                for f in findings
            ], indent=2))
        else:
            mark = {doctor.ERROR: "FAIL", doctor.WARN: "WARN", doctor.OK: "ok  "}
            for f in findings:
                if args.quiet and f.level == doctor.OK:
                    continue
                print(f"{mark[f.level]}  [{f.check}] {f.summary}")
                for line in f.detail:
                    print(f"        {line}")
                if f.fix and f.level != doctor.OK:
                    print(f"        -> {f.fix}")
            print()
            if errors or warns:
                print(f"{len(errors)} error(s), {len(warns)} warning(s)")
            else:
                print("all checks passed")

        # Errors fail the run; warnings do not, unless asked. A store that
        # cannot be indexed is broken; one with a few dead anchors is degraded,
        # and failing a cron job over it would train someone to ignore the cron.
        if errors:
            return 1
        return 1 if (args.strict and warns) else 0

    if args.command == "reconcile":
        from . import branches

        result = branches.reconcile(project=args.project, dry_run=args.dry_run)
        labels = {
            branches.MERGED: "promoted (now true of the default branch)",
            branches.ABANDONED: "marked outdated (branch dropped, kept for history)",
            branches.OPEN: "left alone (branch still in flight)",
            branches.UNKNOWN: "could not classify",
        }
        total = sum(len(v) for v in result.values())
        if not total:
            print("no branch-scoped memories — nothing to reconcile")
            return 0
        for verdict, entries in result.items():
            if not entries:
                continue
            print(f"\n{labels[verdict]}: {len(entries)}")
            for e in entries:
                print(f"  {e['id']} [{e['branch']}]")
                print(f"    {e['reason']}")
                if e.get("reanchored_to"):
                    print(f"    source_commit re-anchored to {e['reanchored_to']}")
        acted = len(result[branches.MERGED]) + len(result[branches.ABANDONED])
        print(f"\n{total} scoped memory/ies; "
              + (f"{acted} would change (dry run)" if args.dry_run
                 else f"{acted} rewritten"))
        if acted and not args.dry_run:
            print("run `pm index` to pick the changes up")
        return 0

    if args.command == "wire":
        import difflib
        from pathlib import Path as _Path

        from . import instructions

        target = _Path(args.target).expanduser() if args.target else instructions.DEFAULT_TARGET
        try:
            result = instructions.plan(target)
        except (OSError, ValueError) as exc:
            print(f"cannot read the instruction block: {exc}")
            return 2

        if args.print_only:
            print(result["block"])
            return 0

        status = result["status"]
        if (
            status == "update"
            and result["placeholder"]
            and not instructions.placeholder_in(result["existing"] or "")
        ):
            print(f"refused: {target} has a filled-in '## Product memory' "
                  f"section, and this repo's INSTRUCTION_BLOCK.md still holds "
                  f"the placeholder {result['placeholder']!r}.")
            print("  Nothing was changed. Two clones of this project can hold "
                  "two different blocks aimed at the same file — edit the block "
                  "here, or pass --target.")
            return 2
        if status == "current":
            print(f"{target}: already current — nothing to do")
            return 0
        if status == "create":
            print(f"{target}: does not exist yet; the block will create it")
        elif status == "append":
            print(f"{target}: no '## Product memory' section; the block will be "
                  f"appended (nothing else is touched)")
        else:
            print(f"{target}: the '## Product memory' section differs from "
                  f"INSTRUCTION_BLOCK.md. Diff (current -> canonical):\n")
            diff = difflib.unified_diff(
                (result["existing"] or "").splitlines(),
                result["block"].splitlines(),
                fromfile="your CLAUDE.md", tofile="INSTRUCTION_BLOCK.md",
                lineterm="",
            )
            for line in diff:
                print(f"  {line}")
            print()

        if args.check:
            print("(--check: nothing written)")
            return 1

        if status == "update" and not args.yes:
            # Only this case asks. A create or an append cannot lose anything;
            # replacing a section the user may have edited by hand can.
            try:
                answer = input("Replace that section? [y/N] ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                # No tty (piped into a script, or Ctrl-C). Silence is not
                # consent for replacing a file the user maintains by hand.
                print("\nno answer — left alone. Use --yes in a script.")
                return 1
            if answer != "y":
                print("left alone. Re-run with --yes to replace it, or edit "
                      "INSTRUCTION_BLOCK.md if your version is the better one.")
                return 1

        try:
            written = instructions.apply(target, backup=args.backup)
        except instructions.PlaceholderWouldOverwrite as exc:
            print(f"refused: {exc}")
            print("  (a placeholder may create a new file, but never replace a "
                  "filled-in one)")
            return 2
        print(f"installed -> {written['target']}")
        if written["backup"]:
            print(f"  previous version kept at {written['backup']}")
        print("  restart Claude Code (or your agent) to pick it up")
        return 0

    if args.command == "intentions":
        from datetime import date

        from . import intentions as pm_intentions

        today = date.today()
        items = (
            pm_intentions.all_intentions(args.project, args.repository)
            if args.show_all
            else pm_intentions.live_intentions(args.project, args.repository)
        )
        if not items:
            print("no intentions" + ("" if args.show_all else " open"))
            return 0
        for item in items:
            state = item.state or "pending"
            if pm_intentions.is_live(item, today):
                mark = state
            else:
                mark = state if state not in pm_intentions.LIVE_STATES else "expired"
            print(f"[{mark:<8}] {item.id}")
            print(f"           {item.title}")
            print(f"           when {item.trigger_type}: {item.trigger_resource}")
            detail = [f"expires {item.expires_at}" if item.expires_at else "no expiry"]
            if item.fired_count:
                detail.append(f"fired {item.fired_count}x (last {item.last_fired})")
            if item.refs:
                detail.append("refs " + ", ".join(item.refs))
            print(f"           {' · '.join(detail)}")
        print(f"\n{len(items)} intention(s)")
        return 0

    if args.command == "fire":
        from . import intentions as pm_intentions

        result = pm_intentions.fire(
            since=args.since, until=args.until, project=args.project,
            repository=args.repository, paths=args.paths, dry_run=args.dry_run,
        )
        for entry in result["retired"]:
            print(f"retired {entry['id']}: {entry['reason']}")
        for entry in result["fired"]:
            print(f"FIRED {entry['id']}  [{entry['tier']}]")
            print(f"      {entry['intention']}")
            print(f"      because {entry['reason']}")
        for err in result["errors"]:
            print(f"skipped {err}")
        n = len(result["fired"])
        event = ("the given paths" if args.paths is not None
                 else f"{args.since}..{args.until}")
        print(f"\n{n} intention(s) activated by {event}"
              + (" (dry run)" if args.dry_run else ""))
        if n:
            print("resolve them with `resolve_intention` or let them expire")
        return 0

    if args.command == "propose":
        from datetime import date

        from .ingest.claude_memory import redact_secrets
        from .models import MemoryItem
        from .store import write_proposed

        body = args.content or "\n\n".join(
            f"{label}: {value}"
            for label, value in (
                ("WHAT", args.what), ("WHY", args.why), ("NEED", args.need),
                ("WHY THIS WAY", args.why_this_way), ("GOTCHA", args.gotcha),
            )
            if value
        )
        if not body.strip():
            parser.error("need --content or at least one of --what/--why/...")
        body, redactions = redact_secrets(body)
        import re as _re

        from .branches import current_branch, head_commit

        item = MemoryItem(
            id="{}-{}".format(
                args.mem_type,
                _re.sub(r"[^a-z0-9]+", "-", args.title.lower())[:60].strip("-"),
            ),
            project=args.project, repository=args.repository,
            type=args.mem_type, title=args.title[:200], status="proposed",
            source=args.source, updated_at=date.today(), tags=args.tags,
            source_commit=head_commit(args.project, args.repository),
            branch=current_branch(args.project, args.repository),
            file=args.anchor_file, symbol=args.symbol, content=body,
            refs=args.refs,
        )
        path = write_proposed(item)
        print(f"proposed: {path}")
        if redactions:
            print(f"  ({redactions} credential-looking value(s) redacted)")
        print("  approve with `pm review`")
        return 0

    if args.command == "ingest":
        if args.importer == "tree":
            from pathlib import Path

            from .config import repo_path
            from .ingest import doc_tree

            if not (args.path and args.project and args.repository):
                parser.error("ingest tree needs --path, --project and --repo")
            repo_root = repo_path(args.project, args.repository)
            if repo_root is None:
                parser.error(f"unknown repo {args.project}/{args.repository}")
            stats = doc_tree.run(
                args.project, args.repository, Path(args.path), repo_root,
                dry_run=not args.apply,
            )
            verb = "imported" if args.apply else "would import"
            print(f"{verb}: {stats['imported']}")
            print(f"  skipped vendored : {stats['vendored']}")
            print(f"  skipped duplicate: {stats['duplicate']}")
            print(f"  skipped too-short: {stats['too_short']}")
            print(f"  session reports -> worklog/outdated: {stats['session_reports']}")
            print(f"  credentials redacted: {stats['redactions']}")
            print(f"  by status: {stats['by_status']}")
            print(f"  by type  : {stats['by_type']}")
            print("  samples:")
            for s in stats["samples"]:
                print(f"    {s}")
            if args.apply:
                print("NOTE: run `pm index`, then review with `pm search`.")
            return 0

        if args.importer == "claude":
            from .ingest import claude_memory
            result = claude_memory.run(dry_run=not args.apply)
            print(f"{'created' if args.apply else 'would create'}: {len(result['created'])}")
            print(f"skipped: {len(result['skipped'])}  redactions: {result['redactions']}")
            for s in result["skipped"]:
                print(f"  skip {s}")
        else:
            from .config import load_registry
            from .ingest import docs
            registry = load_registry()
            total = 0
            for project, cfg in registry["projects"].items():
                for repository, rcfg in (cfg.get("repositories") or {}).items():
                    if rcfg.get("doc_sources"):
                        result = docs.run(project, repository, dry_run=not args.apply)
                        total += len(result["created"])
                        print(f"{project}/{repository}: {len(result['created'])} docs @ {result['commit']}")
                        for source in result["missing"]:
                            print(f"  MISSING doc_source: {source} (fix projects.yaml)")
            print(f"{'created' if args.apply else 'would create'}: {total}")
        if args.apply:
            print("NOTE: review `git diff`/`git status` on memory-store/ before committing.")
        return 0

    if args.command == "review":
        from .config import INBOX_DIR
        from .store import parse_item, promote

        pending = sorted(INBOX_DIR.glob("*.md"))
        if not pending:
            print("inbox empty — no proposals awaiting review")
            return 0
        print(f"{len(pending)} proposal(s) awaiting review\n")
        promoted = rejected = 0
        for path in pending:
            item = parse_item(path)
            print("=" * 72)
            print(f"{item.type}  {item.id}")
            print(f"  {item.title}")
            if item.file:
                print(f"  anchor: {item.file}:{item.symbol or ''}")
            print(f"  source: {item.source or '-'}")
            print("-" * 72)
            print(item.content[:1200])
            print("-" * 72)
            if args.list_only:
                continue
            choice = input("[a]pprove  [d]elete  [s]kip  [e]dit-then-skip? ").strip().lower()
            if choice == "a":
                new_path = promote(path, verified_by=args.by)
                print(f"  promoted -> {new_path.relative_to(new_path.parents[3])}")
                promoted += 1
            elif choice == "d":
                path.unlink()
                print("  deleted")
                rejected += 1
            elif choice == "e":
                print(f"  edit it at: {path}")
        if promoted or rejected:
            print(f"\npromoted {promoted}, deleted {rejected} — run `pm index` to refresh")
        return 0

    parser.error(f"unknown command {args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
