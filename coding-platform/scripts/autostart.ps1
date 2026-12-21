# Start Ollama, the web UI and the gateway at Windows logon, or remove that.
#   scripts\autostart.ps1            install (a per-user scheduled task "KD AI platform", no admin rights)
#   scripts\autostart.ps1 -Remove    uninstall
#   scripts\autostart.ps1 -Status    show whether it is installed
# The task only runs scripts\start.ps1 -Gateway (Ollama, UI and gateway), hidden. Nothing else.
param([switch]$Remove, [switch]$Status)
$name = 'KD AI platform'
$start = Join-Path $PSScriptRoot 'start.ps1'
if ($Status) {
    $t = Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
    if ($t) { "installed: $($t.State)"; ($t.Actions | % { "$($_.Execute) $($_.Arguments)" }) } else { 'not installed' }
    exit 0
}
if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
    'removed (services already running keep running until scripts\stop.ps1)'
    exit 0
}
$cmd = "& '$start' -Gateway"
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command `"$cmd`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description 'Starts Ollama, the KD AI web UI and gateway (D:\kd ai). Remove with scripts\autostart.ps1 -Remove.' -Force | Out-Null
"installed: '$name' runs at your next logon. Remove with: scripts\autostart.ps1 -Remove"
