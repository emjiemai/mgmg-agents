# Every 30 minutes WITHOUT administrator rights (2026-12-15): a task for THIS user runs run.ps1 hidden -- the gateway
# is started when it doesn't answer, then SAP data is pushed. In Windows PowerShell (normal window), in this folder:
#   powershell -ExecutionPolicy Bypass -File .\schedule.ps1
# It runs while this user is signed in: leave Remote Desktop with the X (Disconnect), never "Sign out". After a
# restart nothing runs until someone signs in to this account. With administrator rights later, push\install-task.ps1
# (runs as SYSTEM, signed in or not) is the better one -- remove this task first:
#   Unregister-ScheduledTask -TaskName "MGMG SAP push" -Confirm:$false

. (Join-Path $PSScriptRoot "lib.ps1")
$ErrorActionPreference = "Stop"

if (-not (Test-Path $EnvFile) -or -not (Test-Path $SettingsFile)) {
    Bad "not set up yet -- run setup.ps1 first."
    exit 2
}

$runScript = Join-Path $Root "run.ps1"
$me = "$($env:USERDOMAIN)\$($env:USERNAME)"
$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$runScript`"" `
    -WorkingDirectory $Root
# Every 30 minutes from one minute from now, for ten years (the "forever" every Windows version accepts).
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 30) -RepetitionDuration (New-TimeSpan -Days 3650)
# Never two runs at once; a run missed while signed out comes soon after signing in; a run hung 20 minutes stops.
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 20)
# This user, only while signed in: the one kind of task Windows lets a normal user make for themselves.
$principal = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited

try {
    Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
        -Principal $principal -Force `
        -Description "MGMG: keeps the SAP gateway running and pushes SAP data to the Command Center every 30 minutes." | Out-Null
} catch {
    Bad "Windows did not allow the task: $($_.Exception.Message)"
    Bad "If a task with this name was made by an administrator, it is the better one -- keep it. Otherwise company"
    Bad "policy forbids tasks for normal users: run run.ps1 by hand until administrator rights come (push\install-task.ps1)."
    exit 1
}
Start-ScheduledTask -TaskName $TaskName

Good "task '$TaskName' made for $($me): every 30 minutes, the first run starts now."
Say "Check it in a minute:"
Say "  Get-ScheduledTaskInfo -TaskName '$TaskName' | Format-List LastRunTime, LastTaskResult, NextRunTime"
Say "LastTaskResult: 0 = good, 1 = a problem (run run.ps1 by hand to see it), 2 = not set up, 267009 = running now."
Say "It works while $($me) is signed in: leave Remote Desktop with the X (Disconnect), never 'Sign out'."
