#!/usr/bin/env bash
# Product Memory — one-command setup for macOS and Linux.
#
# Just open Terminal in this folder and run:
#   bash setup.sh
#
# It installs everything this project needs (nothing system-wide, nothing
# needs your admin password), builds the demo, and proves it works with a
# real search.
set -euo pipefail

BOLD=$'\033[1m'; DIM=$'\033[2m'; GREEN=$'\033[32m'; YELLOW=$'\033[33m'; RED=$'\033[31m'; RESET=$'\033[0m'

say()  { printf '%s\n' "$1"; }
ok()   { printf '%s✓ %s%s\n' "$GREEN" "$1" "$RESET"; }
warn() { printf '%s! %s%s\n' "$YELLOW" "$1" "$RESET"; }
fail() { printf '%s✗ %s%s\n' "$RED" "$1" "$RESET"; exit 1; }

cd "$(dirname "${BASH_SOURCE[0]}")"

say "${BOLD}Product Memory — setup${RESET}"
say "This installs what's needed and gets the demo running. Should take under a minute."
echo

# 1. Python
if ! command -v python3 >/dev/null 2>&1; then
  fail "Python 3 isn't installed. Get it from https://www.python.org/downloads/, then run this script again."
fi
ok "Python 3 found ($(python3 -c 'import platform; print(platform.python_version())'))"

# 2. uv — the tool this project uses to manage its own Python environment,
#    so it can't clash with anything else Python-related already on your
#    machine. Installs to your user folder only.
if ! command -v uv >/dev/null 2>&1; then
  warn "uv isn't installed yet — installing it now (no admin password needed)."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
  if ! command -v uv >/dev/null 2>&1; then
    fail "uv was installed but isn't on your PATH yet. Close this terminal window, open a new one, cd back into this folder, and run 'bash setup.sh' again."
  fi
fi
ok "uv found"

# 3. Install dependencies (first run only — cached after that)
say ""
say "Installing dependencies (first run only, may take a minute)..."
uv sync --quiet
ok "Dependencies installed"

# 4. Build the search index over the included demo store
uv run pm index >/dev/null
ok "Demo memory store indexed"

# 5. Prove it actually works
say ""
say "Trying a real search against the demo store..."
say "${DIM}> pm search \"why do idempotency keys come from the client\"${RESET}"
uv run pm search "why do idempotency keys come from the client" | head -3
echo

# 6. Optional: connect it to Claude Code, if it's on this machine
CLAUDE_PRESENT=0
if command -v claude >/dev/null 2>&1; then
  CLAUDE_PRESENT=1
  read -r -p "Claude Code is on this machine. Connect Product Memory to it now, for every project? [y/N] " REPLY
  if [[ "${REPLY:-}" =~ ^[Yy]$ ]]; then
    claude mcp add --scope user product-memory -- uv run --directory "$(pwd)" python -m product_memory.server
    ok "Connected."
  else
    say "Skipped — you can do this later, see README.md."
  fi
else
  say "${DIM}Claude Code CLI wasn't found on this machine — that's fine. See README.md for how to connect this to whatever coding agent you use.${RESET}"
fi

# 7. The rules that tell an agent WHEN to call the tools.
#
# Deliberately NOT nested inside step 6: registering the server and installing
# the rules are two independent things, and the common re-run case is someone
# who already registered it (so they answer "no" above) and would otherwise
# never be offered the half that actually changes agent behaviour. The server's
# own instructions are read once at connect; ~/.claude/CLAUDE.md is re-injected
# every session, which is why this step exists at all.
if [[ "$CLAUDE_PRESENT" == "1" ]]; then
  say ""
  say "${BOLD}The rules that tell an agent when to use this${RESET}"
  # `set -e` is on: a bare assignment from a failing command substitution would
  # abort the whole script, so the exit code is captured with `||` instead.
  WIRE_RC=0
  WIRE_OUT="$(uv run pm wire --check 2>&1)" || WIRE_RC=$?
  if [[ "$WIRE_RC" == "0" ]]; then
    ok "~/.claude/CLAUDE.md is already up to date."
  elif [[ "$WIRE_RC" == "2" ]]; then
    # Refused on purpose — offering an install that cannot succeed would be
    # worse than saying why.
    warn "Not installing the rules:"
    say "$WIRE_OUT"
  else
    say "${DIM}This adds a '## Product memory' section to ~/.claude/CLAUDE.md."
    say "Your other sections are kept untouched, and anything replaced is backed up.${RESET}"
    read -r -p "Install the instruction block? [y/N] " REPLY
    if [[ "${REPLY:-}" =~ ^[Yy]$ ]]; then
      # Exit 2 means it refused on purpose (e.g. the block here still has the
      # placeholder project list while the target is already filled in).
      uv run pm wire --yes || say "${YELLOW}Not installed — see the message above.${RESET}"
    else
      say "Skipped — run 'uv run pm wire' whenever you want it."
    fi
  fi
  say "${DIM}Edit INSTRUCTION_BLOCK.md (start with the project list) and re-run 'uv run pm wire' to change the rules.${RESET}"
  ok "Restart Claude Code to pick everything up."
fi

echo
ok "All set."
say "Try one of these next:"
say "  uv run pm serve            ${DIM}# opens a local web page to browse the memory${RESET}"
say "  uv run pm dashboard --open ${DIM}# same, as a single file, no server${RESET}"
say "  uv run pm search \"...\"     ${DIM}# search from the terminal${RESET}"
