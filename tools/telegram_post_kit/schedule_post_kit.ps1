# Registers a one-shot Windows task that sends a post kit to Telegram (send_post_kit.py --once).
# It wakes the PC from sleep for it, and runs as soon as possible if the PC was off at that time
# (the kit then says it is late). No Claude session has to stay open.
#
#   powershell -ExecutionPolicy Bypass -File tools\telegram_post_kit\schedule_post_kit.ps1 `
#       -Name WAT-PostKit-castly-p3 -Kit .tmp\instagram\castly\telegram-kits\castly-p3.json -At '2026-12-02 20:20'
#   Remove: Unregister-ScheduledTask -TaskName <Name> -Confirm:$false
param(
    [Parameter(Mandatory)] [string] $Name,
    [Parameter(Mandatory)] [string] $Kit,
    [Parameter(Mandatory)] [datetime] $At
)

$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$kitPath = (Resolve-Path (Join-Path $root $Kit) -ErrorAction SilentlyContinue)
if (-not $kitPath) { $kitPath = Resolve-Path $Kit }

# The first Python that has the packages (same rule as the System list task).
$candidates = @((& python -c "import sys; print(sys.executable)").Trim()) +
    @(Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe" -ErrorAction SilentlyContinue | ForEach-Object FullName)
$pythonw = $null
foreach ($python in $candidates) {
    $w = Join-Path (Split-Path $python) 'pythonw.exe'
    if (-not (Test-Path $w)) { continue }
    & $python -c "import requests, dotenv" 2>$null
    if ($LASTEXITCODE -eq 0) { $pythonw = $w; break }
}
if (-not $pythonw) { throw "No Python with requests + python-dotenv found." }

$action = New-ScheduledTaskAction -Execute $pythonw `
    -Argument "tools\telegram_post_kit\send_post_kit.py `"$kitPath`" --once" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Once -At $At
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10) `
    -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $Name -Action $action -Trigger $trigger -Settings $settings -Principal $principal `
    -Description "Sends the post kit $((Split-Path $kitPath -Leaf)) to Telegram (wat-framework)." -Force | Out-Null

$t = Get-ScheduledTask -TaskName $Name
$info = $t | Get-ScheduledTaskInfo
Write-Host "$Name registered: $($info.NextRunTime) ($pythonw)"
