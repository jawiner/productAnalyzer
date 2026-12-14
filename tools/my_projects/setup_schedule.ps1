# Registers the project sync with Task Scheduler: at sign-in and every 2 hours while you're
# signed in to Windows, catching up when the PC comes back on. It doesn't wake the PC.
# Re-running replaces the task.
#
#   powershell -ExecutionPolicy Bypass -File tools\my_projects\setup_schedule.ps1
#   powershell -ExecutionPolicy Bypass -File tools\my_projects\setup_schedule.ps1 -Remove

param([switch]$Remove)

$name = "WAT-MyProjects"
if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output "Removed $name."
    return
}

$script = Join-Path $PSScriptRoot "sync.py"
$pythonw = (Get-Command pythonw.exe -ErrorAction Stop).Source
$action = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$script`"" -WorkingDirectory $PSScriptRoot
$first = (Get-Date).AddMinutes(5)
$every = New-ScheduledTaskTrigger -Once -At $first -RepetitionInterval (New-TimeSpan -Hours 2)
$logon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$logon.Delay = "PT3M"
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 15)
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $name -Action $action -Trigger @($every, $logon) -Settings $settings -Principal $principal `
    -Description "Keeps Mapflow's My projects in step with the project folders on this PC. Log: .tmp\my_projects\sync.log" -Force | Out-Null
Write-Output "Registered ${name}: at sign-in and every 2 hours, first run $($first.ToString('HH:mm'))."
