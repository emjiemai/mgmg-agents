# Checks that the SAP push really runs on this computer (2026-12-01). Read-only: it changes nothing, starts nothing,
# pushes nothing and prints no secret.
#
# Run in PowerShell on the gateway computer (any Remote Desktop session; "Run as administrator" shows a bit more):
#   powershell -ExecutionPolicy Bypass -File C:\mgmg-push\check-push.ps1
#
# What it looks at:
#   1. the scheduled task "MGMG SAP push": exists, enabled, runs as SYSTEM, last run, result, next run;
#   2. other tasks that also run push-ar-aging.ps1 (they would push everything twice);
#   3. the last runs from the Task Scheduler history -- are they really every 30 minutes;
#   4. the gateway (node, localhost:3000): running, in which Windows session -- a gateway started by hand in a Remote
#      Desktop window stops when that session is logged off;
#   5. the gateway and the Command Center answer.
# The end says OK or what to fix.

$TaskName = "MGMG SAP push"
$Problems = New-Object System.Collections.Generic.List[string]
function Say([string]$Text) { Write-Host $Text }
function Bad([string]$Text) { Write-Host "  [!] $Text" -ForegroundColor Yellow; $Problems.Add($Text) }
function Good([string]$Text) { Write-Host "  [ok] $Text" -ForegroundColor Green }

[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$Folder = if ($PSScriptRoot) { $PSScriptRoot } else { "C:\mgmg-push" }
Say "SAP push check -- $(Get-Date -Format 'dd.MM.yyyy HH:mm') -- computer $env:COMPUTERNAME, user $env:USERNAME"

# ---------------------------------------------------------------- 1. the task
Say ""
Say "1. Scheduled task '$TaskName'"
$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($null -eq $task) {
    Bad "the task does not exist -- run install-task.ps1 as administrator"
} else {
    $info = Get-ScheduledTaskInfo -TaskName $TaskName
    Say "   State: $($task.State)   Runs as: $($task.Principal.UserId)   Script: $(($task.Actions | Select-Object -First 1).Arguments -replace '.*-File\s+', '')"
    Say "   Last run: $($info.LastRunTime)   Result: $($info.LastTaskResult)   Next run: $($info.NextRunTime)"
    if ($task.State -eq "Disabled") { Bad "the task is disabled" } else { Good "enabled" }
    if ($task.Principal.UserId -notmatch "SYSTEM") {
        Bad "runs as '$($task.Principal.UserId)', not SYSTEM -- it may stop when that user logs off; run install-task.ps1 again"
    } else { Good "runs as SYSTEM (works whoever is logged in, or nobody)" }
    switch ($info.LastTaskResult) {
        0 { Good "last run ended well (0)" }
        267009 { Good "running right now (267009)" }
        267011 { Bad "has never run yet (267011)" }
        1 { Bad "last run had a problem (1) -- run push-ar-aging.ps1 by hand to see it, or Admin Bot /texnik" }
        2 { Bad "settings not filled in (2) -- push-settings.ps1" }
        default { Bad "last result $($info.LastTaskResult) -- run push-ar-aging.ps1 by hand to see it" }
    }
    if ($info.LastRunTime -and $info.LastRunTime.Year -gt 2000) {
        $age = [int]((Get-Date) - $info.LastRunTime).TotalMinutes
        if ($age -gt 45) { Bad "last run was $age minutes ago (should be every 30)" } else { Good "last run $age minutes ago" }
    }
    if ($info.NextRunTime -and $info.NextRunTime -lt (Get-Date).AddMinutes(-5)) { Bad "next run time is in the past -- the schedule ended" }
}

# ---------------------------------------------------------------- 2. duplicates
Say ""
Say "2. Other tasks running push-ar-aging.ps1"
$dupes = @(Get-ScheduledTask | Where-Object {
    $_.TaskName -ne $TaskName -and (@($_.Actions | Where-Object { "$($_.Arguments) $($_.Execute)" -like "*push-ar-aging*" }).Count -gt 0) })
if ($dupes.Count -gt 0) {
    foreach ($d in $dupes) { Bad "task '$($d.TaskPath)$($d.TaskName)' also runs it (state $($d.State)) -- everything is pushed twice" }
} else { Good "none" }

# ---------------------------------------------------------------- 3. history
Say ""
Say "3. Runs in the last 6 hours (Task Scheduler history)"
try {
    $since = (Get-Date).AddHours(-6)
    $events = @(Get-WinEvent -FilterHashtable @{ LogName = "Microsoft-Windows-TaskScheduler/Operational"; Id = 102; StartTime = $since } -ErrorAction Stop |
        Where-Object { $_.Message -like "*$TaskName*" } | Sort-Object TimeCreated)
    if ($events.Count -eq 0) {
        Say "   no finished runs recorded (the history may be off: Task Scheduler -> 'Enable All Tasks History')"
    } else {
        Say "   finished runs: $($events.Count) (expected about 12)"
        $prev = $null
        foreach ($e in $events) {
            $gap = if ($prev) { " (+$([int]($e.TimeCreated - $prev).TotalMinutes) min)" } else { "" }
            Say "   $($e.TimeCreated.ToString('dd.MM HH:mm'))$gap"
            $prev = $e.TimeCreated
        }
        if ($events.Count -lt 8) { Bad "only $($events.Count) runs in 6 hours -- some were missed (computer asleep or off?)" } else { Good "runs come regularly" }
    }
} catch {
    Say "   history not readable: $($_.Exception.Message.Split([Environment]::NewLine)[0])"
}

# ---------------------------------------------------------------- 4. the gateway process
Say ""
Say "4. Gateway (node)"
$nodes = @(Get-Process -Name node -ErrorAction SilentlyContinue)
if ($nodes.Count -eq 0) {
    Bad "node is not running -- the gateway is stopped; start it with 'npm start' in the gateway folder"
} else {
    $sessions = @{}
    try { quser 2>$null | Select-Object -Skip 1 | ForEach-Object {
            $p = ($_ -replace '^\s*>?', '' -split '\s{2,}')
            if ($p.Count -ge 3) { $sessions[[int]($p | Where-Object { $_ -match '^\d+$' } | Select-Object -First 1)] = $p[0] } } } catch { }
    foreach ($n in $nodes) {
        $who = if ($sessions.ContainsKey($n.SessionId)) { "Remote Desktop / console session of '$($sessions[$n.SessionId])'" } elseif ($n.SessionId -eq 0) { "a service (session 0)" } else { "session $($n.SessionId)" }
        Say "   node, process $($n.Id), started $($n.StartTime), in $who"
        if ($n.SessionId -ne 0) {
            Bad "the gateway runs inside a user session -- if '$($sessions[$n.SessionId])' is LOGGED OFF (not just disconnected), it stops. Close the Remote Desktop window with the X (disconnect), never 'Sign out'"
        }
    }
    $listen = Get-NetTCPConnection -LocalPort 3000 -State Listen -ErrorAction SilentlyContinue
    if ($listen) { Good "something listens on port 3000" } else { Bad "nothing listens on port 3000" }
}

# ---------------------------------------------------------------- 5. answers
Say ""
Say "5. Gateway and Command Center answer"
$GatewayUrl = "http://localhost:3000"; $GatewayToken = ""; $MgmgApiHost = ""
foreach ($f in @((Join-Path $Folder "push-settings.ps1"), (Join-Path $Folder "push-ar-aging.ps1"))) {
    if (Test-Path $f) {
        foreach ($line in Get-Content $f) {
            if ($line -match '^\s*\$GatewayUrl\s*=\s*"([^"]+)"' -and -not $Matches[1].StartsWith("PASTE_")) { $GatewayUrl = $Matches[1] }
            if ($line -match '^\s*\$GatewayToken\s*=\s*"([^"]+)"' -and -not $Matches[1].StartsWith("PASTE_") -and -not $GatewayToken) { $GatewayToken = $Matches[1] }
            if ($line -match '^\s*\$MgmgApiHost\s*=\s*"([^"]+)"' -and -not $Matches[1].StartsWith("PASTE_") -and -not $MgmgApiHost) { $MgmgApiHost = $Matches[1] }
        }
    }
}
try {
    Invoke-RestMethod -Uri "$GatewayUrl/health" -Headers @{ Authorization = "Bearer $GatewayToken" } -TimeoutSec 20 | Out-Null
    Good "gateway answers ($GatewayUrl)"
} catch { Bad "gateway ($GatewayUrl) does not answer: $($_.Exception.Message)" }
if ($MgmgApiHost) {
    try {
        $h = Invoke-RestMethod -Uri "https://$MgmgApiHost/health" -TimeoutSec 60
        Good "Command Center answers (${MgmgApiHost}, $($h.status))"
    } catch { Bad "Command Center ($MgmgApiHost) does not answer: $($_.Exception.Message)" }
} else { Bad "MgmgApiHost not found in push-settings.ps1 / push-ar-aging.ps1" }

# ---------------------------------------------------------------- verdict
Say ""
if ($Problems.Count -eq 0) {
    Write-Host "OK -- the SAP push runs every 30 minutes. Server side: Admin Bot /texnik shows each push." -ForegroundColor Green
} else {
    Write-Host "$($Problems.Count) thing(s) to fix:" -ForegroundColor Yellow
    $Problems | ForEach-Object { Write-Host "  - $_" }
}
