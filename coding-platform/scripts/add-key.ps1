# Add a free-provider API key safely.
#   scripts\add-key.ps1                 shows the providers and which ones already have a key
#   scripts\add-key.ps1 groq            asks for the key (typing is hidden) and saves it as a USER environment variable
# The key is never written to a file in this folder and never printed. Restart the gateway afterwards (scripts\stop.ps1, scripts\ai.ps1 gateway).
param([string]$Provider = '')
. "$PSScriptRoot\lib.ps1"
$cfgPath = Join-Path (Split-Path $PSScriptRoot) 'config\providers.json'
$cfg = Get-Content $cfgPath -Raw | ConvertFrom-Json
$list = if ($cfg.providers) { $cfg.providers } else { $cfg }
$cloud = $list | Where-Object { $_.key_env -and -not $_.keyless }

if (-not $Provider) {
    Write-Host "Providers (non-training first). 'set' means a key is already in your environment:`n"
    foreach ($p in ($cloud | Sort-Object { [bool]$_.trains_on_prompts }, name)) {
        $has = [bool][Environment]::GetEnvironmentVariable($p.key_env, 'User') -or [bool][Environment]::GetEnvironmentVariable($p.key_env, 'Process')
        $train = if ($p.trains_on_prompts) { 'may train on prompts' } else { 'no training' }
        '{0,-16} {1,-26} {2,-22} {3}' -f $p.name, $p.key_env, $train, $(if ($has) { 'set' } else { '-' })
    }
    Write-Host "`nBest start for coding: groq (gpt-oss-120b), cerebras, openrouter-free. Sign up on the provider's own site, then run: scripts\add-key.ps1 <name>"
    exit 0
}
$p = $cloud | Where-Object { $_.name -eq $Provider }
if (-not $p) { Write-Host "unknown provider '$Provider' (run without arguments to see the list)"; exit 2 }
if ($p.trains_on_prompts) { Write-Host "NOTE: $($p.name) may train on your prompts. The gateway skips it unless you set AI_ALLOW_TRAINING_TIERS=1." }
$sec = Read-Host "Paste the $($p.key_env) (hidden)" -AsSecureString
$plain = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
if (-not $plain) { Write-Host 'nothing entered, nothing saved'; exit 1 }
[Environment]::SetEnvironmentVariable($p.key_env, $plain, 'User')
$plain = $null
Write-Host "Saved $($p.key_env) for your Windows user. Open a new PowerShell and restart the gateway to use it."
