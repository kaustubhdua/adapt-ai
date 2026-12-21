# Installs every coding agent from pinned sources (config\agents-install.json), so a fresh clone gets the same set.
#   scripts\install-agents.ps1                 install whatever is missing
#   scripts\install-agents.ps1 -List           show what would be installed and what is already there
#   scripts\install-agents.ps1 -Only goose,gptme   only these ids (npm agents install together as one lockfile)
#   scripts\install-agents.ps1 -Force          reinstall even if present
# Sources: npm registry (lockfile, npm ci), PyPI (exact versions), GitHub / nodejs.org release zips (sha256 checked before unpacking).
# Downloads total roughly 1.5 GB (Python venvs are the bulk). Needs scripts\setup.ps1 first (Python 3.12 in ai\tools\python312).
param([string[]]$Only = @(), [switch]$List, [switch]$Force)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\lib.ps1"
$m = Get-Content "$ROOT\config\agents-install.json" -Raw | ConvertFrom-Json
$want = { param($id) ($Only.Count -eq 0) -or ($Only -contains $id) }
$env:npm_config_cache = "$AI_HOME\cache\npm"; $env:npm_config_update_notifier = 'false'; $env:PIP_CACHE_DIR = "$AI_HOME\cache\pip"
$report = @()

function Get-Checked($url, $sha, $dest) {
    New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null
    if (-not (Test-Path $dest)) { Invoke-WebRequest $url -OutFile $dest -UseBasicParsing }
    $got = (Get-FileHash $dest -Algorithm SHA256).Hash.ToLower()
    if ($got -ne $sha) { Remove-Item $dest -Force; throw "sha256 mismatch for $url (got $got, expected $sha)" }
}

# --- portable Node (some agents need a newer Node than the system one)
foreach ($n in $m.node) {
    if (-not (& $want $n.id) -and -not (& $want 'node')) { continue }
    $dir = Join-Path $AI_HOME $n.dir
    $have = Test-Path "$dir\node.exe"
    if ($List) { $report += [pscustomobject]@{ id = $n.id; kind = 'node'; present = $have; source = $n.url }; continue }
    if ($have -and -not $Force) { continue }
    $zip = "$AI_HOME\tools\node-dl\$(Split-Path $n.url -Leaf)"
    Get-Checked $n.url $n.sha256 $zip
    Expand-Archive $zip -DestinationPath (Split-Path $dir) -Force
    Write-Host "node: $($n.id) ok"
}

# --- npm agents (one lockfile)
$npmIds = @($m.npm.agents)
$npmDir = Join-Path $AI_HOME $m.npm.dir
$npmWanted = ($Only.Count -eq 0) -or (@($Only | Where-Object { $npmIds -contains $_ -or $_ -eq 'npm' }).Count -gt 0)
if ($npmWanted) {
    $have = Test-Path "$npmDir\node_modules\opencode-ai"
    if ($List) { $report += [pscustomobject]@{ id = ($npmIds -join ','); kind = 'npm'; present = $have; source = 'config\agents-npm (lockfile)' } }
    elseif (-not $have -or $Force) {
        New-Item -ItemType Directory -Force $npmDir | Out-Null
        Copy-Item "$ROOT\$($m.npm.lock)\package.json", "$ROOT\$($m.npm.lock)\package-lock.json" $npmDir -Force
        Push-Location $npmDir
        try {
            npm ci --ignore-scripts --no-audit --no-fund --loglevel=error
            if ($LASTEXITCODE) { throw "npm ci failed" }
            npm rebuild @($m.npm.rebuild) --no-audit --no-fund --loglevel=error
            if ($LASTEXITCODE) { throw "npm rebuild failed" }
        } finally { Pop-Location }
        Write-Host "npm agents ok: $($npmIds -join ', ')"
    }
}
# --- MCP servers (Playwright MCP; no browser download, it drives the installed Edge)
if ((& $want 'mcp') -or $Only.Count -eq 0) {
    $mcpDir = Join-Path $AI_HOME $m.mcp_npm.dir
    $have = Test-Path "$mcpDir\node_modules\@playwright\mcp"
    if ($List) { $report += [pscustomobject]@{ id = 'playwright-mcp'; kind = 'npm'; present = $have; source = 'config\mcp-npm (lockfile)' } }
    elseif (-not $have -or $Force) {
        New-Item -ItemType Directory -Force $mcpDir | Out-Null
        Copy-Item "$ROOT\$($m.mcp_npm.lock)\package.json", "$ROOT\$($m.mcp_npm.lock)\package-lock.json" $mcpDir -Force
        $env:PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD = '1'
        Push-Location $mcpDir; try { npm ci --ignore-scripts --no-audit --no-fund --loglevel=error; if ($LASTEXITCODE) { throw "npm ci (mcp) failed" } } finally { Pop-Location }
        Write-Host "playwright mcp ok"
    }
}

# --- Python agents, one venv each
foreach ($p in $m.pip) {
    if (-not (& $want $p.id)) { continue }
    $venv = Join-Path $AI_HOME $p.venv
    $have = Test-Path "$venv\Scripts\python.exe"
    if ($List) { $report += [pscustomobject]@{ id = $p.id; kind = 'pip'; present = $have; source = ($p.packages -join ' ') }; continue }
    if ($have -and -not $Force) { continue }
    if (-not (Test-Path $PY_EXE)) { throw "Python not found at ${PY_EXE}: run scripts\setup.ps1 first" }
    & $PY_EXE -m venv $venv
    & "$venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check @($p.packages)
    if ($LASTEXITCODE) { throw "pip install failed for $($p.id)" }
    Write-Host "pip: $($p.id) ok"
}

# --- release binaries
foreach ($b in $m.binary) {
    if (-not (& $want $b.id)) { continue }
    $dir = Join-Path $AI_HOME $b.dir
    $have = (Test-Path $dir) -and @(Get-ChildItem $dir -Recurse -Filter '*.exe' -ErrorAction SilentlyContinue).Count -gt 0
    if ($List) { $report += [pscustomobject]@{ id = $b.id; kind = 'zip'; present = $have; source = $b.url }; continue }
    if ($have -and -not $Force) { continue }
    $zip = "$AI_HOME\agents\dl\$($b.id).zip"
    Get-Checked $b.url $b.sha256 $zip
    New-Item -ItemType Directory -Force $dir | Out-Null
    Expand-Archive $zip -DestinationPath $dir -Force
    Write-Host "zip: $($b.id) ok"
}

if ($List) { $report | Format-Table -AutoSize | Out-String -Width 200 } else { Write-Host "done. Check them with: scripts\ai.ps1 agents" }
