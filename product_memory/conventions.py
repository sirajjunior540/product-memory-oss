"""Derive a repository's house style, so new code looks like the code already there.

The industry names for the thing being captured: **coding conventions** or
**house style** for the small stuff, **reference architecture** or **golden
path / paved road** for the shape of a service, and **architecture fitness
functions** for the rules a build can enforce automatically. What a new hire
does in their first week — read the code, notice how this team does things,
then write in that idiom — has no single agreed name; "onboarding" describes
the person, not the artefact. The artefact is a **conventions profile**, and
that is what this produces.

Two sources, in priority order, because they differ in trustworthiness:

  1. DECLARED — config files that already encode the rules (ruff, eslint,
     prettier, editorconfig, golangci, pre-commit, tsconfig). These are
     authoritative: the build enforces them, so they are facts, not guesses.
  2. OBSERVED — patterns counted across real source files: test naming,
     import style, error handling, directory layering. These are evidence,
     not law, so they are reported with the counts behind them and land as
     `proposed` for a human to confirm.

Never asserted without a number. "Tests are named test_*.py (89 of 94
files)" is checkable; "the team prefers pytest" is an opinion that will be
wrong somewhere and trusted anyway.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections import Counter
from pathlib import Path

# Config files that DECLARE rules, mapped to what a reader should conclude.
DECLARED_FILES = {
    "ruff.toml": "Ruff lints and formats Python",
    ".ruff.toml": "Ruff lints and formats Python",
    "setup.cfg": "setuptools/flake8 config",
    "pyproject.toml": "Python project config (check [tool.*] sections)",
    ".pre-commit-config.yaml": "pre-commit hooks run on every commit",
    ".editorconfig": "editor-level whitespace rules",
    ".prettierrc": "Prettier formats JS/TS",
    ".prettierrc.json": "Prettier formats JS/TS",
    ".eslintrc.json": "ESLint rules for JS/TS",
    ".eslintrc.js": "ESLint rules for JS/TS",
    "eslint.config.js": "ESLint flat config",
    "tsconfig.json": "TypeScript compiler settings",
    ".golangci.yml": "golangci-lint rules for Go",
    ".golangci.yaml": "golangci-lint rules for Go",
    "Makefile": "task entry points",
    "justfile": "task entry points",
}

# Vendored dependency trees masquerade as first-party code. Without `Pods`
# here, this monorepo profiled as a Swift codebase: 1,746 of 1,756 .swift
# files were CocoaPods dependencies, so "Language mix: swift 1756" described
# other people's code and buried the Python/TypeScript the team actually
# writes.
SKIP_DIRS = {
    "node_modules", ".git", "vendor", ".venv", "venv", "dist", "build",
    "__pycache__", ".next", "migrations", "worktrees", ".mypy_cache",
    "Pods", "Carthage", "DerivedData", "third_party", "bower_components",
    "generated", "Generated", ".gradle", "target", "coverage", "site-packages",
}

LANG_BY_SUFFIX = {
    ".py": "python", ".ts": "typescript", ".tsx": "typescript",
    ".js": "javascript", ".jsx": "javascript", ".go": "go",
    ".swift": "swift", ".kt": "kotlin", ".rb": "ruby", ".rs": "rust",
}

MAX_FILES_PER_LANG = 400


def _sample(paths: list[Path], cap: int = MAX_FILES_PER_LANG) -> list[Path]:
    """Even stride across the whole list, not the first N walked.

    Taking the first N biases the sample to whichever directory sorts first —
    on a monorepo that is one service, and its habits get reported as the
    repo's. A stride spreads the sample across every area.
    """
    if len(paths) <= cap:
        return paths
    step = len(paths) / cap
    return [paths[int(i * step)] for i in range(cap)]


def _iter_source(root: Path):
    """Walk source files, PRUNING heavy directories instead of filtering after.

    rglob("*") descends into node_modules and .venv and only then discards
    what it found; on this monorepo that is hundreds of thousands of paths
    and turns a scan into minutes. os.walk lets the skip list be applied to
    dirnames in place, so those trees are never entered at all.
    """
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")
        ]
        for name in filenames:
            lang = LANG_BY_SUFFIX.get(Path(name).suffix)
            if lang:
                yield lang, Path(dirpath) / name


def declared(root: Path) -> list[dict]:
    """Rules the repo already enforces. Authoritative — the build applies them.

    One pruned walk collecting all config names, rather than one rglob per
    name: 16 full traversals of a monorepo is 16 times the work for the same
    answer.
    """
    wanted = set(DECLARED_FILES)
    found: list[dict] = []
    seen: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")
        ]
        for name in filenames:
            if name in wanted:
                rel = str((Path(dirpath) / name).relative_to(root))
                key = f"{name}:{rel.count('/')}"
                if key in seen:
                    continue
                seen.add(key)
                found.append({"file": rel, "meaning": DECLARED_FILES[name]})
    return sorted(found, key=lambda d: d["file"].count("/"))[:20]


def _majority(a: int, b: int, if_a: str, if_b: str, if_split: str,
              margin: float = 0.2) -> str:
    """Only claim a norm when one side actually dominates.

    A near-even split reported as "X is the norm" is worse than reporting the
    split: an agent will follow it and be wrong about half the time. Biased
    sampling made named-vs-default exports look 2:1 here; evenly sampled it
    is 172 vs 193, which is no rule at all.
    """
    total = a + b
    if not total or abs(a - b) / total < margin:
        return if_split
    return if_a if a > b else if_b


def _evidence(hits: int, sampled: int, population: int, noun: str) -> str:
    """Never let a sampled count read as a full count."""
    if population > sampled:
        return f"{hits} of {sampled} {noun} (sampled from {population})"
    return f"{hits} of {sampled} {noun}"


def _test_convention(paths: list[Path]) -> dict | None:
    names = [p.name for p in paths]
    patterns = {
        "test_*.py": sum(1 for n in names if n.startswith("test_") and n.endswith(".py")),
        "*_test.py": sum(1 for n in names if n.endswith("_test.py")),
        "*_test.go": sum(1 for n in names if n.endswith("_test.go")),
        "*.test.ts(x)": sum(1 for n in names if ".test." in n),
        "*.spec.ts(x)": sum(1 for n in names if ".spec." in n),
    }
    top, count = max(patterns.items(), key=lambda kv: kv[1])
    total = sum(patterns.values())
    if not count:
        return None
    return {"claim": f"Test files are named `{top}`",
            "evidence": f"{count} of {total} test files"}


def _observed(root: Path) -> list[dict]:
    """Patterns counted in real source. Evidence, not law — counts included."""
    by_lang: dict[str, list[Path]] = {}
    for lang, path in _iter_source(root):
        by_lang.setdefault(lang, []).append(path)

    out: list[dict] = []
    test_paths = [p for paths in by_lang.values() for p in paths
                  if "test" in p.name.lower() or "spec" in p.name.lower()]
    if test_paths:
        conv = _test_convention(test_paths)
        if conv:
            out.append(conv)

    # Language mix tells a reader what the repo actually is.
    mix = Counter({lang: len(paths) for lang, paths in by_lang.items()})
    if mix:
        parts = ", ".join(f"{lang} {n}" for lang, n in mix.most_common(5))
        out.append({"claim": f"Language mix: {parts}",
                    "evidence": f"{sum(mix.values())} source files"})

    py_all = by_lang.get("python", [])
    py = _sample(py_all)
    if py:
        texts = []
        for path in py:
            try:
                texts.append(path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
        joined = "\n".join(texts)
        annotated = sum(1 for t in texts if re.search(r"def \w+\([^)]*\)\s*->", t))
        if texts:
            out.append({
                "claim": "Functions carry return type annotations"
                         if annotated > len(texts) * 0.6
                         else "Type annotations are inconsistent — match the file you edit",
                "evidence": _evidence(annotated, len(texts), len(py_all),
                                      "python files use `-> T`"),
            })
        future = sum(1 for t in texts if "from __future__ import annotations" in t)
        if future > len(texts) * 0.3:
            out.append({"claim": "Modules start with `from __future__ import annotations`",
                        "evidence": _evidence(future, len(texts), len(py_all),
                                              "python files")})
        logger = len(re.findall(r"logging\.getLogger\(", joined))
        prints = len(re.findall(r"^\s*print\(", joined, re.M))
        if logger or prints:
            out.append({
                "claim": _majority(
                    logger, prints,
                    "Logging goes through `logging.getLogger(__name__)`, not print()",
                    "print() is common — check the file before adding logging",
                    "Logging and print() are both common — match the file you edit"),
                "evidence": f"{logger} getLogger calls vs {prints} prints",
            })

    ts_all = by_lang.get("typescript", []) + by_lang.get("javascript", [])
    ts = _sample(ts_all)
    if ts:
        texts = []
        for path in ts:
            try:
                texts.append(path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
        if texts:
            default_exp = sum(1 for t in texts if re.search(r"^export default", t, re.M))
            named = sum(1 for t in texts if re.search(r"^export (const|function|class)", t, re.M))
            out.append({
                "claim": _majority(
                    named, default_exp,
                    "Named exports are the norm",
                    "Default exports are the norm",
                    "Exports are split between named and default — match the file you edit"),
                "evidence": f"{named} named vs {default_exp} default"
                            + (f" (sampled {len(texts)} of {len(ts_all)})"
                               if len(ts_all) > len(texts) else ""),
            })
    return out


def commit_style(root: Path, limit: int = 200) -> dict | None:
    """Commit subject convention, read from history rather than assumed."""
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "log", f"-{limit}", "--format=%s"],
            capture_output=True, text=True, timeout=20, check=True,
        ).stdout
    except subprocess.SubprocessError:
        return None
    subjects = [s for s in out.splitlines() if s.strip()]
    if not subjects:
        return None
    conventional = sum(
        1 for s in subjects
        if re.match(r"^(feat|fix|chore|docs|refactor|test|perf|build|ci|style|revert)"
                    r"(\([^)]+\))?!?: ", s)
    )
    scoped = Counter(
        m.group(1) for s in subjects
        if (m := re.match(r"^\w+\(([^)]+)\)", s))
    )
    claim = ("Commits follow Conventional Commits (`type(scope): subject`)"
             if conventional > len(subjects) * 0.6
             else "Commit subjects are free-form — match recent history")
    evidence = f"{conventional} of {len(subjects)} recent commits"
    if scoped:
        evidence += "; common scopes: " + ", ".join(s for s, _ in scoped.most_common(6))
    return {"claim": claim, "evidence": evidence}


def profile(project: str, repository: str, root: Path) -> dict:
    """Everything a new contributor should read before writing a line."""
    root = Path(root).expanduser()
    if not root.exists():
        raise FileNotFoundError(root)
    result = {
        "project": project,
        "repository": repository,
        "declared": declared(root),
        "observed": _observed(root),
    }
    style = commit_style(root)
    if style:
        result["observed"].append(style)
    return result


def as_memory_body(prof: dict) -> str:
    """Render a profile as a memory body — claims with their evidence."""
    lines = ["WHAT: how this repository writes code. Match it; do not import "
             "habits from another repo.", ""]
    if prof["declared"]:
        lines.append("DECLARED (enforced by the build — these are not optional):")
        for d in prof["declared"]:
            lines.append(f"- `{d['file']}` — {d['meaning']}")
        lines.append("")
    if prof["observed"]:
        lines.append("OBSERVED (counted in the code; evidence in brackets):")
        for o in prof["observed"]:
            lines.append(f"- {o['claim']}  [{o['evidence']}]")
        lines.append("")
    lines.append("GOTCHA: observed patterns are evidence, not law. When a file "
                 "disagrees with this profile, follow the file you are editing "
                 "and report the conflict.")
    return "\n".join(lines)


def to_json(prof: dict) -> str:
    return json.dumps(prof, indent=2)
