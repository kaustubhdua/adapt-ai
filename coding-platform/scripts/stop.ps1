# Stops only the processes start.ps1 recorded. -All also stops any Ollama (e.g. the tray app) and its model runners.
param([switch]$All)
. "$PSScriptRoot\lib.ps1"
$f = "$RUN\pids.json"
if (Test-Path $f) {
    $j = Get-Content $f -Raw | ConvertFrom-Json
    foreach ($n in 'gateway','ui','ollama') {
        $id = $j.$n
        if ($id) { Stop-Process -Id $id -Force -ErrorAction SilentlyContinue; Write-Host "stopped $n ($id)" }
    }
    Remove-Item $f
} else { Write-Host "no recorded processes" }
if ($All) { Get-Process ollama*, llama-server -ErrorAction SilentlyContinue | Stop-Process -Force; Write-Host "stopped all Ollama processes" }
