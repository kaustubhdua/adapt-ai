# One-time (and repair) setup. Safe to re-run: every step checks first. PowerShell 5.1 compatible.
# Puts everything on E: (AI_HOME). Needs: winget, git, node, ollama already installed.
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\lib.ps1"

Write-Host "== folders"
foreach ($d in 'tools','cache\pip','cache\npm','cache\hf','logs','tmp','workspaces','sandbox-home','index','run','ollama-models') {
    New-Item -ItemType Directory -Force (Join-Path $AI_HOME $d) | Out-Null
}

Write-Host "== user environment variables (persistent, not secrets)"
$vars = @{ OLLAMA_MODELS = $OLLAMA_MODELS; PIP_CACHE_DIR = "$AI_HOME\cache\pip"; npm_config_cache = "$AI_HOME\cache\npm"; HF_HOME = "$AI_HOME\cache\hf" }
foreach ($k in $vars.Keys) { [Environment]::SetEnvironmentVariable($k, $vars[$k], 'User'); Set-Item "env:$k" $vars[$k] }

Write-Host "== python $PY_VERSION"
if (-not (Test-Path $PY_EXE)) {
    # Official python.org build via winget (hash is verified by winget).
    winget install --id Python.Python.3.12 --version $PY_VERSION --scope user --location "$AI_HOME\tools\python312" --accept-package-agreements --accept-source-agreements
}
if (-not (Test-Path $PY_EXE)) { throw "python not found at $PY_EXE after install" }

Write-Host "== venv + aider $AIDER_VERSION"
if (-not (Test-Path "$AI_HOME\venv\Scripts\python.exe")) { & $PY_EXE -m venv "$AI_HOME\venv" }
$vpy = "$AI_HOME\venv\Scripts\python.exe"
& $vpy -m pip install --disable-pip-version-check "aider-chat==$AIDER_VERSION"
& $vpy -m aider --version

Write-Host "== ui build"
& "$PSScriptRoot\build-ui.ps1"
Write-Host "setup done"
