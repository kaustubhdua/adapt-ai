# Starts Ollama (CPU, models in ai\ollama-models) and the local UI. Records PIDs so stop.ps1 only stops what we started.
#   -Gateway   also starts the multi-provider gateway (tools\gateway.py) on 127.0.0.1:8787
param([switch]$Gateway)
. "$PSScriptRoot\lib.ps1"
New-Item -ItemType Directory -Force $RUN, "$AI_HOME\logs" | Out-Null
$pids = @{}
if (Test-Ollama) {
    Write-Host "Ollama already running - reusing it (stop.ps1 will leave it alone)."
} else {
    $exe = (Get-Command ollama -ErrorAction SilentlyContinue).Source
    if (-not $exe) { $exe = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" }
    $p = Start-Process $exe -ArgumentList 'serve' -WindowStyle Hidden -PassThru -RedirectStandardOutput "$AI_HOME\logs\ollama-serve.out.log" -RedirectStandardError "$AI_HOME\logs\ollama-serve.err.log"
    $pids.ollama = $p.Id
    for ($i = 0; $i -lt 20 -and -not (Test-Ollama); $i++) { Start-Sleep 1 }
}
if (-not (Test-Ollama)) { Write-Host "FAIL: Ollama did not start. See $AI_HOME\logs\ollama-serve.err.log"; exit 1 }

# any HTTP answer (even 401: the API needs its token) means the UI is up; only a refused connection means it is not
try { Invoke-RestMethod "http://127.0.0.1:$UI_PORT/api/status" -TimeoutSec 2 -Proxy $null | Out-Null; $up = $true } catch { $up = ($_.Exception.Response -ne $null) }
if ($up) { Write-Host "UI already running." } else {
    if (-not (Test-Path "$ROOT\ui\dist\index.html")) { Write-Host "UI not built yet: run scripts\build-ui.ps1"; }
    $u = Start-Process $VENV_PY -ArgumentList "`"$ROOT\tools\server.py`"", '--port', $UI_PORT -WindowStyle Hidden -PassThru -RedirectStandardOutput "$AI_HOME\logs\ui.out.log" -RedirectStandardError "$AI_HOME\logs\ui.err.log"
    $pids.ui = $u.Id
    Start-Sleep 2
}
if ($Gateway) {
    try { Invoke-RestMethod "http://127.0.0.1:8787/v1/models" -TimeoutSec 2 -Proxy $null | Out-Null; $gup = $true } catch { $gup = ($_.Exception.Response -ne $null) }
    if ($gup) { Write-Host "Gateway already running." } else {
        $g = Start-Process $VENV_PY -ArgumentList "-u", "`"$ROOT\tools\gateway.py`"", '--port', 8787 -WindowStyle Hidden -PassThru -RedirectStandardOutput "$AI_HOME\logs\gateway.out.log" -RedirectStandardError "$AI_HOME\logs\gateway.err.log"
        $pids.gateway = $g.Id
        Start-Sleep 2
    }
    Write-Host "Gateway: http://127.0.0.1:8787/v1   key: $AI_HOME\run\gateway-key.txt   (providers with no key env var are skipped; see docs\PROVIDERS.md)"
}
# merge with earlier runs, so a second start (e.g. the logon task finding everything up) does not forget what we started
if (Test-Path "$RUN\pids.json") {
    try {
        $old = Get-Content "$RUN\pids.json" -Raw | ConvertFrom-Json
        foreach ($k in $old.PSObject.Properties.Name) {
            if (-not $pids.ContainsKey($k) -and (Get-Process -Id $old.$k -ErrorAction SilentlyContinue)) { $pids[$k] = $old.$k }
        }
    } catch {}
}
$pids | ConvertTo-Json | Set-Content "$RUN\pids.json"
Write-Host "Ollama: $OLLAMA_URL   UI: http://127.0.0.1:$UI_PORT/   models: $((Get-OllamaModels | % name) -join ', ')"
