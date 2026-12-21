# Health check: PASS / WARN / FAIL lines. Exit code 1 if anything FAILs. Read-only: changes nothing.
. "$PSScriptRoot\lib.ps1"
$script:fail = 0
function Out-Check($level, $name, $msg) {
    $c = @{ PASS = 'Green'; WARN = 'Yellow'; FAIL = 'Red' }[$level]
    Write-Host ("[{0}] {1}: {2}" -f $level, $name, $msg) -ForegroundColor $c
    if ($level -eq 'FAIL') { $script:fail++ }
}
$cfg = Get-Config

# Memory
$os = Get-CimInstance Win32_OperatingSystem
$totalGb = [math]::Round($os.TotalVisibleMemorySize / 1MB, 1); $freeGb = [math]::Round($os.FreePhysicalMemory / 1MB, 1)
if ($freeGb -lt 6) { Out-Check WARN 'RAM' "$freeGb GB free of $totalGb GB - close heavy apps before using the 7B model (needs ~6 GB)" } else { Out-Check PASS 'RAM' "$freeGb GB free of $totalGb GB" }

# Disk
foreach ($d in 'C','D') {
    $f = [math]::Round((Get-PSDrive $d -ErrorAction SilentlyContinue).Free / 1GB, 1)
    if ($f -lt 5) { Out-Check WARN "$d`: free" "$f GB" } else { Out-Check PASS "$d`: free" "$f GB" }
}
$aiGb = [math]::Round((Get-ChildItem $AI_HOME -Recurse -File -Force -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum / 1GB, 2)
Out-Check PASS 'project data' "$aiGb GB under $AI_HOME"

# Env
if ($env:OLLAMA_MODELS -and $env:OLLAMA_MODELS -ne $OLLAMA_MODELS) { Out-Check WARN 'OLLAMA_MODELS' "$env:OLLAMA_MODELS (expected $OLLAMA_MODELS)" } else { Out-Check PASS 'OLLAMA_MODELS' $OLLAMA_MODELS }

# Tools
foreach ($t in 'git','node','ollama') { if (Get-Command $t -ErrorAction SilentlyContinue) { Out-Check PASS $t ((& $t --version 2>&1 | Select-Object -First 1) -replace '\s+',' ') } else { Out-Check FAIL $t 'not found' } }
if (Test-Path $VENV_PY) { $v = & $VENV_PY -m aider --version 2>&1 | Select-Object -Last 1; if ("$v" -match [regex]::Escape($AIDER_VERSION)) { Out-Check PASS 'aider' "$v" } else { Out-Check WARN 'aider' "$v (pinned $AIDER_VERSION)" } } else { Out-Check FAIL 'venv' "missing - run scripts\setup.ps1" }

# Ollama + models vs config
if (Test-Ollama) {
    Out-Check PASS 'ollama server' "up at $OLLAMA_URL"
    $have = Get-OllamaModels | % name
    foreach ($r in 'autocomplete','embed','fast','strong') {
        $m = $cfg.roles.$r.model; if (-not $m) { $m = $cfg.roles.$r }
        if (($have -contains $m) -or ($m -notmatch ':' -and ($have -contains "${m}:latest"))) { Out-Check PASS "model[$r]" $m } else { Out-Check WARN "model[$r]" "$m not installed" }
    }
    foreach ($p in $cfg.installed_pins.PSObject.Properties) {
        $row = Get-OllamaModels | ? name -eq $p.Name
        if ($row) { if ($row.digest.Substring(0,12) -eq $p.Value) { Out-Check PASS "pin $($p.Name)" $p.Value } else { Out-Check WARN "pin $($p.Name)" "digest $($row.digest.Substring(0,12)) differs from pinned $($p.Value)" } }
    }
} else { Out-Check WARN 'ollama server' 'not running - start with scripts\start.ps1' }

# UI
if (Test-Path "$ROOT\ui\dist\index.html") { Out-Check PASS 'ui build' 'present' } else { Out-Check WARN 'ui build' 'missing - run scripts\build-ui.ps1' }

# Cloud
if ($env:AI_ALLOW_CLOUD -eq '1') { Out-Check WARN 'cloud fallback' "ENABLED (model=$env:AI_CLOUD_MODEL)" } else { Out-Check PASS 'cloud fallback' 'off (local only)' }

# Gateway + free-provider keys (names only; values are never printed)
$prov = (Get-Content "$ROOT\config\providers.json" -Raw | ConvertFrom-Json).providers
$withKey = @($prov | ? { $_.key_env -and [Environment]::GetEnvironmentVariable($_.key_env) }).Count
if ($withKey) { Out-Check PASS 'free providers' "$withKey provider key(s) set in environment" } else { Out-Check WARN 'free providers' 'no provider keys set - gateway will use the local model only (see docs\PROVIDERS.md)' }
try { Invoke-RestMethod "http://127.0.0.1:8787/v1/models" -TimeoutSec 2 -Proxy $null | Out-Null; $g = $true } catch { $g = ($null -ne $_.Exception.Response) }
if ($g) { Out-Check PASS 'gateway' 'running on 127.0.0.1:8787' } else { Out-Check WARN 'gateway' 'not running - start with scripts\ai.ps1 gateway' }
if ($env:AI_ALLOW_TRAINING_TIERS -eq '1') { Out-Check WARN 'privacy' 'AI_ALLOW_TRAINING_TIERS=1: providers that may train on prompts are allowed' } else { Out-Check PASS 'privacy' 'training-tier providers are skipped' }

# Secrets in the project (never commit keys)
$hits = Get-ChildItem $ROOT -Recurse -File -Force -ErrorAction SilentlyContinue | ? { $_.FullName -notmatch '\\(ai|node_modules|dist|\.git)\\' -and $_.Length -lt 1MB -and $_.Extension -in '.py','.ps1','.json','.md','.jsx','.js','.yaml','.env' } |
    Select-String -Pattern 'sk-ant-[A-Za-z0-9_-]{10,}','sk-[A-Za-z0-9]{32,}','AKIA[0-9A-Z]{16}','AIza[0-9A-Za-z_-]{30,}' -ErrorAction SilentlyContinue
if ($hits) { Out-Check FAIL 'secrets' ("possible key in " + ($hits | % { $_.Path } | Select-Object -Unique -First 3) -join ', ') } else { Out-Check PASS 'secrets' 'no key-like strings in project files' }

if ($script:fail) { Write-Host "$script:fail FAIL" -ForegroundColor Red; exit 1 } else { Write-Host 'doctor: no failures' -ForegroundColor Green }
