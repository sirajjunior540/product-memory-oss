"""Import Claude Code auto-memory (~/.claude/projects/*/memory/*.md).

This is the seed corpus: ~165 curated files across 7 projects. Source
frontmatter is `name` / `description` / `metadata.type`; mapping to store
types (naming convention wins over metadata when the filename is explicit):

    feedback  -> gotcha        (most are workflow/code gotchas)
    reference -> runbook
    project   -> architecture  (project/product state notes)
    user      -> skipped       (agent-personal, not product memory)

Everything lands as status='proposed'; the human review pass promotes.

SECURITY: auto-memory contains live credentials (server passwords, admin
logins). The store lives in a git repo, so values matching credential
patterns are REDACTED on import and replaced with a pointer to the original
memory file / vault. Always `git diff` memory-store/ before committing.
"""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path

import yaml

from ..models import MemoryItem
from ..store import write_item

CLAUDE_PROJECTS = Path("~/.claude/projects").expanduser()

# Claude project dir slug -> (project id, repository) in projects.yaml
DIR_TO_PROJECT: dict[str, tuple[str, str]] = {
    "-Users-admin-Documents-repo-murrsal-microservices": ("nine", "murrsal-microservices"),
    "-Users-admin-Documents-lamma": ("lamma", "lamma"),
    "-Users-admin-Documents-repo-enterprise-enterprise-backend": ("enterprise", "enterprise-backend"),
    "-Users-admin-Documents-repo-zakira": ("zakira", "zakira"),
    "-Users-admin-Documents-repo-jar-jarvis": ("jar", "jarvis"),
    "-Users-admin-Documents-repo-Enterviewer": ("enterviewer", "Enterviewer"),
    "-Users-admin-Documents-repo-murrsal-microservices-sirajjunior-back": ("nine", "sirajjunior-back"),
}

TYPE_MAP = {"feedback": "gotcha", "reference": "runbook", "project": "architecture"}

REDACTED = "[REDACTED — see vault / original memory]"

# Known live credentials, redacted unconditionally.
#
# These are loaded from a gitignored file, NEVER written here. Hardcoding the
# list defeats its own purpose: this module is tracked, so a literal added to
# protect a password publishes that password to every clone and to history.
# That mistake was made and is why the list moved out.
#
# Populate `secret-literals.txt` (one value per line, # for comments) or set
# PM_SECRET_LITERALS as a comma-separated list.
_LITERALS_FILE = Path(__file__).resolve().parent.parent.parent / "secret-literals.txt"


def _known_literals() -> list[str]:
    values: list[str] = []
    env = os.environ.get("PM_SECRET_LITERALS", "")
    values += [v.strip() for v in env.split(",") if v.strip()]
    if _LITERALS_FILE.exists():
        values += [
            line.strip() for line in _LITERALS_FILE.read_text().splitlines()
            if line.strip() and not line.startswith("#")
        ]
    return values

# Proximity rule: on a line that talks about credentials, any backticked
# high-entropy literal is treated as a secret. This catches the shapes the
# label regex misses — "was `abc123XYZ`", "(`abc123XYZ`) is STALE", "admin
# `abc123XYZ`" — which is how most credentials actually appear in notes.
_CRED_LINE_RE = re.compile(
    r"(?i)\b(password|passwd|credential|token|secret|api[_-]?key|admin|login|"
    r"unseal|passphrase)\b"
)
_BACKTICKED_RE = re.compile(r"`([A-Za-z0-9!@#$%^&*_.+-]{8,64})`")
# Words that look high-entropy but are commands, paths, versions, or env names.
_NOT_SECRET_RE = re.compile(
    r"^(?:[A-Z][A-Z0-9_]+|v?\d+[\d.]*|[a-z-]+(?:\.[a-z]+)+|/|\.|-|--)"
)


def _looks_like_secret(value: str) -> bool:
    if _NOT_SECRET_RE.match(value):
        return False  # ENV_VAR_NAMES, versions, hostnames, flags, paths
    if " " in value or "/" in value:
        return False  # commands and paths
    has_digit = any(c.isdigit() for c in value)
    has_upper = any(c.isupper() for c in value)
    has_lower = any(c.islower() for c in value)
    has_special = any(c in "!@#$%^&*" for c in value)
    return has_digit and has_lower and (has_upper or has_special)

# Generic patterns are deliberately strict (digit + uppercase/special required
# in the value) so prose like "token rotation" and paths/versions survive.
_LABEL_RE = re.compile(
    r"(?i)\b(password|passwd|pw|token|secret|api[_-]?key)\b(\s*[:=]?\s*)"
    r"[`'\"]?((?=[A-Za-z0-9!@#$%^&*_-]*\d)(?=[A-Za-z0-9!@#$%^&*_-]*[A-Z!@#$%^&*_])"
    r"[A-Za-z0-9!@#$%^&*_-]{8,})[`'\"]?"
)
# A trailing dot-extension means this is a filename, not a credential. Added
# because _PAIR_RE was firing on every `docs/VE-1234_some_plan.md` in the store:
# it demands a digit, an uppercase and a punctuation character in the value,
# which describes a ticket-prefixed filename exactly as well as it describes a
# password. Measured on the author's store before this changed: 104 memories had
# a POINTER destroyed this way versus 13 correct credential redactions — an 8:1
# false-positive ratio on a path that runs on every single write, and the pointer
# is the one thing a memory exists to carry.
_FILENAME_RE = re.compile(r"\.[A-Za-z][A-Za-z0-9]{0,5}$")

_PAIR_RE = re.compile(
    r"\b([\w.@-]{3,})/[`'\"]?((?=[^\s/`'\"]*\d)(?=[^\s/`'\"]*[!@#$%^&*_-])"
    r"(?=[^\s/`'\"]*[A-Z])[A-Za-z0-9!@#$%^&*_.-]{8,})[`'\"]?"
)
_URL_CRED_RE = re.compile(r"(://[^:/\s`'\"]+:)([^@\s`'\"]+)(@)")


def redact_secrets(text: str) -> tuple[str, int]:
    """Replace credential-looking values. Returns (text, replacement_count)."""
    total = 0
    for literal in _known_literals():
        if literal in text:
            total += text.count(literal)
            text = text.replace(literal, REDACTED)
    text, n = _LABEL_RE.subn(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", text)
    total += n
    text, n = _URL_CRED_RE.subn(lambda m: f"{m.group(1)}{REDACTED}{m.group(3)}", text)
    total += n

    # Proximity pass, line by line. `word/Value1!` is indistinguishable from
    # `directory/File_1.md` on its own, so the pair pattern only fires on a line
    # that also names a credential — the same gate the backticked pass has always
    # used. Ungated, it ate filenames across the store.
    out_lines = []
    for line in text.split("\n"):
        if _CRED_LINE_RE.search(line):
            def _sub(m: re.Match) -> str:
                nonlocal total
                if _looks_like_secret(m.group(1)):
                    total += 1
                    return f"`{REDACTED}`"
                return m.group(0)

            line = _BACKTICKED_RE.sub(_sub, line)

            def _pair_sub(m: re.Match) -> str:
                nonlocal total
                value = m.group(2)
                if _FILENAME_RE.search(value) or not _looks_like_secret(value):
                    return m.group(0)
                total += 1
                return f"{m.group(1)}/{REDACTED}"

            line = _PAIR_RE.sub(_pair_sub, line)
        out_lines.append(line)
    return "\n".join(out_lines), total


def _parse_source(path: Path) -> dict | None:
    raw = path.read_text(encoding="utf-8")
    if not raw.startswith("---"):
        # plain markdown, no frontmatter: title from first heading
        heading = next(
            (l.lstrip("# ").strip() for l in raw.splitlines() if l.startswith("#")), ""
        )
        return {"meta": {"description": heading} if heading else {}, "body": raw.strip()}
    try:
        _, fm, body = raw.split("---", 2)
        meta = yaml.safe_load(fm) or {}
    except (ValueError, yaml.YAMLError):
        return None
    return {"meta": meta, "body": body.strip()}


def run(dry_run: bool = True, projects_root: Path = CLAUDE_PROJECTS) -> dict:
    """Convert every mapped memory dir into store items.

    Returns {"created": [ids], "skipped": [names], "redactions": int}.
    Idempotent: ids derive from source filenames, so re-runs overwrite.
    """
    created: list[str] = []
    skipped: list[str] = []
    redactions = 0

    for dir_slug, (project, repository) in DIR_TO_PROJECT.items():
        mem_dir = projects_root / dir_slug / "memory"
        if not mem_dir.is_dir():
            continue
        for path in sorted(mem_dir.glob("*.md")):
            if path.name == "MEMORY.md":
                continue
            parsed = _parse_source(path)
            if parsed is None:
                skipped.append(f"{path.name} (unparseable)")
                continue
            meta, body = parsed["meta"], parsed["body"]
            src_type = (meta.get("metadata") or {}).get("type", "project")
            # filename prefix is the stronger signal for type
            prefix = path.stem.split("_", 1)[0]
            src_type = prefix if prefix in ("feedback", "reference", "project", "user") else src_type
            if src_type == "user":
                skipped.append(f"{path.name} (type=user)")
                continue

            raw_slug = str(meta.get("name") or path.stem)
            slug = re.sub(r"[^A-Za-z0-9]+", "-", raw_slug).lower()[:70].strip("-")
            if not slug or " " in raw_slug:  # sentence-like name -> use filename
                slug = re.sub(r"[^A-Za-z0-9]+", "-", path.stem).strip("-").lower()
            title = (meta.get("description") or slug).strip()
            body, n_body = redact_secrets(body)
            title, n_title = redact_secrets(title)
            redactions += n_body + n_title

            item = MemoryItem(
                id=f"seed-{slug}",
                project=project,
                repository=repository,
                type=TYPE_MAP.get(src_type, "architecture"),
                title=title.split("\n")[0][:200],
                status="proposed",
                source=f"claude-auto-memory:{path}",
                updated_at=datetime.fromtimestamp(path.stat().st_mtime).date(),
                tags=[w for w in slug.split("-") if len(w) > 2][:8],
                content=body,
            )
            if not dry_run:
                write_item(item)
            created.append(item.id)

    return {"created": created, "skipped": skipped, "redactions": redactions}
