# Safe, pinned updates. DRY RUN by default: shows what is pinned vs. what exists upstream and changes nothing.
#   update.ps1                         report only
#   update.ps1 -Apply aider            reinstall aider at the version in lib.ps1 (after you edit the pin)
#   update.ps1 -Apply ui               reinstall UI deps from ui\package.json (exact pins)
#   update.ps1 -Apply model -Model qwen2.5-coder:7b   re-pull a model tag (then update installed_pins in config\models.json)
# Ollama itself is NOT auto-updated: download the new installer from https://github.com/ollama/ollama/releases and review it first.
param([ValidateSet('', 'aider', 'ui', 'model')][string]$Apply = '', [string]$Model = '')
. "$PSScriptRoot\lib.ps1"

Write-Host "== pinned versions"
Write-Host "aider pinned: $AIDER_VERSION   python pinned: $PY_VERSION"
try { $latest = (Invoke-RestMethod 'https://pypi.org/pypi/aider-chat/json' -TimeoutSec 15).info.version; Write-Host "aider latest on PyPI: $latest" } catch { Write-Host "aider latest: (offline: $($_.Exception.Message))" }
try { $o = (Invoke-RestMethod 'https://api.github.com/repos/ollama/ollama/releases/latest' -TimeoutSec 15).tag_name; Write-Host "ollama installed: $((ollama --version) -join ' ')   latest release: $o" } catch { Write-Host "ollama latest: (offline)" }

if (-not $Apply) { Write-Host "`nDry run only. Nothing changed."; return }

# Always snapshot first so a bad update can be rolled back.
$snap = "$AI_HOME\logs\pip-freeze-$(Get-Date -Format yyyyMMdd-HHmmss).txt"
& $VENV_PY -m pip freeze | Set-Content $snap
Write-Host "snapshot: $snap (restore with: pip install -r <file>)"

switch ($Apply) {
    'aider' { & $VENV_PY -m pip install --disable-pip-version-check "aider-chat==$AIDER_VERSION"; & $VENV_PY -m aider --version }
    'ui'    { Push-Location "$ROOT\ui"; try { $env:npm_config_cache = "$AI_HOME\cache\npm"; npm ci --no-audit --no-fund; npm run build } finally { Pop-Location } }
    'model' {
        if (-not $Model) { throw 'pass -Model <tag>' }
        Write-Host "Pulling $Model (check its size first: https://ollama.com/library). Tags >2 GB: make sure you want this."
        ollama pull $Model
        (Get-OllamaModels | ? name -eq $Model | % digest) | ForEach-Object { Write-Host "digest: $($_.Substring(0,12)) -> put this in config\models.json installed_pins" }
    }
}
