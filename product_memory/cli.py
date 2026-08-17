"""`pm` CLI — operate the store without an agent.

    pm index                 rebuild index.sqlite from memory-store/
    pm search "query"        test retrieval by hand (retrieval quality gate)
    pm stale                 items whose source changed since source_commit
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
        from .evaluate import report
        return report(limit=args.limit)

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

        item = MemoryItem(
            id="{}-{}".format(
                args.mem_type,
                _re.sub(r"[^a-z0-9]+", "-", args.title.lower())[:60].strip("-"),
            ),
            project=args.project, repository=args.repository,
            type=args.mem_type, title=args.title[:200], status="proposed",
            source=args.source, updated_at=date.today(), tags=args.tags,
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
