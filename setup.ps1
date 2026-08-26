# Product Memory — one-command setup for Windows.
#
# Right-click this folder, choose "Open in Terminal" (or open PowerShell and
# cd into this folder), then run:
#   .\setup.ps1
#
# If Windows blocks the script the first time, run this once first:
#   Set-ExecutionPolicy -Scope CurrentUser RemoteSigned

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

function Ok($msg)   { Write-Host "OK  $msg" -ForegroundColor Green }
function Warn($msg) { Write-Host "!   $msg" -ForegroundColor Yellow }
function Fail($msg) { Write-Host "X   $msg" -ForegroundColor Red; exit 1 }

Write-Host "Product Memory - setup" -ForegroundColor Cyan
Write-Host "This installs what's needed and gets the demo running. Should take under a minute."
Write-Host ""

# 1. Python
$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) {
    Fail "Python isn't installed. Get it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH' during install), then run this script again."
}
Ok "Python found ($(python --version))"

# 2. uv - manages this project's own Python environment, installs to your
#    user folder only, no admin rights needed.
$uv = Get-Command uv -ErrorAction SilentlyContinue
if (-not $uv) {
    Warn "uv isn't installed yet - installing it now."
    powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    if (-not $uv) {
        Fail "uv was installed but isn't on your PATH yet. Close this terminal window, open a new one, cd back into this folder, and run '.\setup.ps1' again."
    }
}
Ok "uv found"

# 3. Install dependencies
Write-Host ""
Write-Host "Installing dependencies (first run only, may take a minute)..."
uv sync --quiet
Ok "Dependencies installed"

# 4. Build the search index over the included demo store
uv run pm index | Out-Null
Ok "Demo memory store indexed"

# 5. Prove it actually works
Write-Host ""
Write-Host "Trying a real search against the demo store..."
Write-Host "> pm search `"why do idempotency keys come from the client`"" -ForegroundColor DarkGray
uv run pm search "why do idempotency keys come from the client" | Select-Object -First 3
Write-Host ""

# 6. Optional: connect it to Claude Code, if it's on this machine
$claude = Get-Command claude -ErrorAction SilentlyContinue
if ($claude) {
    $reply = Read-Host "Claude Code is on this machine. Connect Product Memory to it now, for every project? [y/N]"
    if ($reply -match '^[Yy]$') {
        $dir = (Get-Location).Path
        claude mcp add --scope user product-memory -- uv run --directory "$dir" python -m product_memory.server
        Ok "Connected."
    } else {
        Write-Host "Skipped - you can do this later, see README.md."
    }
} else {
    Write-Host "Claude Code CLI wasn't found on this machine - that's fine. See README.md for how to connect this to whatever coding agent you use." -ForegroundColor DarkGray
}

# 7. The rules that tell an agent WHEN to call the tools.
#
# Deliberately NOT nested inside step 6: registering the server and installing
# the rules are two independent things, and the common re-run case is someone
# who already registered it (so they answer "no" above) and would otherwise
# never be offered the half that actually changes agent behaviour.
if ($claude) {
    Write-Host ""
    Write-Host "The rules that tell an agent when to use this" -ForegroundColor White
    $wireOut = (uv run pm wire --check 2>&1 | Out-String)
    if ($LASTEXITCODE -eq 0) {
        Ok "$HOME\.claude\CLAUDE.md is already up to date."
    } elseif ($LASTEXITCODE -eq 2) {
        # Refused on purpose - offering an install that cannot succeed would be
        # worse than saying why.
        Warn "Not installing the rules:"
        Write-Host $wireOut
    } else {
        Write-Host "This adds a '## Product memory' section to $HOME\.claude\CLAUDE.md." -ForegroundColor DarkGray
        Write-Host "Your other sections are kept untouched, and anything replaced is backed up." -ForegroundColor DarkGray
        $reply = Read-Host "Install the instruction block? [y/N]"
        if ($reply -match '^[Yy]$') {
            # Exit 2 means it refused on purpose (e.g. the block here still has
            # the placeholder project list while the target is already filled in).
            uv run pm wire --yes
            if ($LASTEXITCODE -ne 0) {
                Write-Host "Not installed - see the message above." -ForegroundColor Yellow
            }
        } else {
            Write-Host "Skipped - run 'uv run pm wire' whenever you want it."
        }
    }
    Write-Host "Edit INSTRUCTION_BLOCK.md (start with the project list) and re-run 'uv run pm wire' to change the rules." -ForegroundColor DarkGray
    Ok "Restart Claude Code to pick everything up."
}

Write-Host ""
Ok "All set."
Write-Host "Try one of these next:"
Write-Host "  uv run pm serve             # opens a local web page to browse the memory"
Write-Host "  uv run pm dashboard --open  # same, as a single file, no server"
Write-Host "  uv run pm search ""...""     # search from the terminal"
