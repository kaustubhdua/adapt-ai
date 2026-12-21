# Builds ui\dist with npm (cache on E:). Versions are pinned in ui\package.json.
. "$PSScriptRoot\lib.ps1"
$env:npm_config_cache = "$AI_HOME\cache\npm"
Push-Location "$ROOT\ui"
try {
    if (-not (Test-Path node_modules)) { npm install --no-audit --no-fund }
    npm run build
} finally { Pop-Location }
