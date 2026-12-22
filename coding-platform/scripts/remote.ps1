# Lets the UI hosted on Vercel talk to the engine on this PC (docs\HOSTING.md, option 1).
#   scripts\remote.ps1 -Origin https://your-app.vercel.app   allow that site (writes ai\run\remote.json, makes the remote token once)
#   scripts\remote.ps1 -Tunnel                               publish the engine over HTTPS with a Cloudflare quick tunnel; prints the address
#   scripts\remote.ps1 -CopyToken                            put the remote token on the clipboard (it is never printed)
#   scripts\remote.ps1 -Status | -Off                        show the setup, or switch remote access off and stop the tunnel
#   scripts\remote.ps1 -AddDevice laptop                     a token for one device (copied to the clipboard; only its hash is stored)
#   scripts\remote.ps1 -Devices | -RevokeDevice laptop       list devices, or revoke one
# Security: anyone with the tunnel address AND the token can run agents on this PC. Keep the token private; rotate it with
# -NewToken. A quick tunnel's address changes on every start and has no uptime guarantee; for a fixed address use a named
# Cloudflare tunnel with Cloudflare Access in front (needs your Cloudflare account).
param([string]$Origin = '', [switch]$Tunnel, [switch]$CopyToken, [switch]$NewToken, [switch]$Status, [switch]$Off,
      [string]$AddDevice = '', [string]$RevokeDevice = '', [switch]$Devices)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\lib.ps1"
New-Item -ItemType Directory -Force $RUN | Out-Null
$cfgPath = "$RUN\remote.json"; $tokPath = "$RUN\remote-token.txt"; $pidPath = "$RUN\tunnel.pid"; $devPath = "$RUN\devices.json"
$cfExe = "$AI_HOME\tools\cloudflared\cloudflared.exe"
$cfUrl = 'https://github.com/cloudflare/cloudflared/releases/download/2026.12.2/cloudflared-windows-amd64.exe'
$cfSha = '6957105acaf646bd45a85f651057bde93738a7124dc41d6324f8abfe530a7264'

function New-Token {
    $b = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
    ([Convert]::ToBase64String($b)).TrimEnd('=').Replace('+', '-').Replace('/', '_') | Set-Content $tokPath -NoNewline -Encoding ascii
}
function Get-Devices { if (Test-Path $devPath) { @((Get-Content $devPath -Raw | ConvertFrom-Json).devices) } else { @() } }
function Save-Devices($list) { @{ devices = @($list) } | ConvertTo-Json -Depth 4 | Set-Content $devPath -Encoding utf8 }
function Stop-Tunnel {
    if (Test-Path $pidPath) { $p = Get-Content $pidPath; Stop-Process -Id $p -Force -ErrorAction SilentlyContinue; Remove-Item $pidPath }
}

if ($AddDevice) {
    if ($AddDevice -notmatch '^[A-Za-z0-9_-]{1,40}$') { throw 'device name: letters, digits, - and _ only' }
    $list = @(Get-Devices | Where-Object { $_.name -ne $AddDevice })
    $b = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
    $tok = ([Convert]::ToBase64String($b)).TrimEnd('=').Replace('+', '-').Replace('/', '_')
    $sha = -join ([Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($tok)) | ForEach-Object { $_.ToString('x2') })
    $list += [pscustomobject]@{ name = $AddDevice; sha256 = $sha; created = (Get-Date -Format 'yyyy-MM-dd HH:mm') }
    Save-Devices $list
    $tok | Set-Clipboard; $tok = $null
    "device '$AddDevice' added; its token is on the clipboard (only a hash is stored). Paste it into that device's Connect screen."
    exit 0
}
if ($RevokeDevice) {
    $list = @(Get-Devices)
    if (-not ($list | Where-Object { $_.name -eq $RevokeDevice })) { throw "no device named $RevokeDevice" }
    Save-Devices @($list | Where-Object { $_.name -ne $RevokeDevice }); "device '$RevokeDevice' revoked (takes effect on its next request)"; exit 0
}
if ($Devices) { Get-Devices | Select-Object name, created | Format-Table -AutoSize | Out-String; exit 0 }
if ($Off) { Stop-Tunnel; Remove-Item $cfgPath -ErrorAction SilentlyContinue; 'remote access off (restart the UI server: scripts\stop.ps1, scripts\start.ps1)'; exit 0 }
if ($NewToken) { New-Token; 'new remote token made; paste it into the hosted UI again (scripts\remote.ps1 -CopyToken)' }
if ($Origin) {
    if ($Origin -notmatch '^https://[a-z0-9.-]+(:\d+)?/?$') { throw 'origin must look like https://name.vercel.app' }
    $o = @(); if (Test-Path $cfgPath) { $o = @((Get-Content $cfgPath -Raw | ConvertFrom-Json).origins) }
    $o = @($o + $Origin.TrimEnd('/').ToLower() | Select-Object -Unique)
    @{ origins = $o } | ConvertTo-Json | Set-Content $cfgPath -Encoding utf8
    if (-not (Test-Path $tokPath)) { New-Token }
    "allowed: $($o -join ', ')  (the UI server reads this on each request; no restart needed)"
}
if ($CopyToken) {
    if (-not (Test-Path $tokPath)) { throw 'no remote token yet: run scripts\remote.ps1 -Origin https://your-app.vercel.app first' }
    Get-Content $tokPath -Raw | Set-Clipboard; 'remote token copied to the clipboard'
}
if ($Tunnel) {
    if (-not (Test-Path $cfgPath)) { throw 'allow your Vercel site first: scripts\remote.ps1 -Origin https://your-app.vercel.app' }
    if (-not (Test-Path $cfExe)) {
        New-Item -ItemType Directory -Force (Split-Path $cfExe) | Out-Null
        Invoke-WebRequest $cfUrl -OutFile $cfExe -UseBasicParsing
        if ((Get-FileHash $cfExe -Algorithm SHA256).Hash.ToLower() -ne $cfSha) { Remove-Item $cfExe; throw 'cloudflared sha256 mismatch' }
    }
    Stop-Tunnel
    $log = "$AI_HOME\logs\tunnel.log"; Remove-Item $log -ErrorAction SilentlyContinue
    # --http-host-header keeps the engine's Host check (DNS-rebinding guard) working behind the tunnel
    $p = Start-Process $cfExe -ArgumentList 'tunnel', '--no-autoupdate', '--url', "http://127.0.0.1:$UI_PORT", '--http-host-header', "127.0.0.1:$UI_PORT" `
        -WindowStyle Hidden -PassThru -RedirectStandardError $log -RedirectStandardOutput "$log.out"
    $p.Id | Set-Content $pidPath
    $url = $null
    for ($i = 0; $i -lt 40 -and -not $url; $i++) {
        Start-Sleep 1
        if (Test-Path $log) { $m = Select-String -Path $log -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' | Select-Object -First 1; if ($m) { $url = $m.Matches[0].Value } }
    }
    if ($url) { "engine address: $url   (enter it in the hosted UI under Connect, with the token from -CopyToken)" } else { "tunnel started but no address yet; see $log" }
}
if ($Status -or -not ($Origin -or $Tunnel -or $CopyToken -or $NewToken)) {
    $o = if (Test-Path $cfgPath) { (Get-Content $cfgPath -Raw | ConvertFrom-Json).origins -join ', ' } else { 'none (remote access off)' }
    $t = if (Test-Path $pidPath) { if (Get-Process -Id (Get-Content $pidPath) -ErrorAction SilentlyContinue) { 'running' } else { 'stopped' } } else { 'not started' }
    "allowed sites: $o"; "remote token: $(if (Test-Path $tokPath) { 'set' } else { 'not made' })"; "tunnel: $t"
}
