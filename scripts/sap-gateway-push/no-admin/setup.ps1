# One-time setup of the SAP gateway and the push on this computer WITHOUT administrator rights (2026-12-15).
# In Windows PowerShell (a normal window, not "Run as administrator"), in this folder:
#   powershell -ExecutionPolicy Bypass -File .\setup.ps1
# Safe to run again: it fills in only what is missing, checks everything and says what to do next. When a value
# has to come from you it opens Notepad, says which one, and stops -- save, close Notepad, run setup.ps1 again.

. (Join-Path $PSScriptRoot "lib.ps1")
$ErrorActionPreference = "Stop"

function Read-PushValue([string]$Path, [string]$Name) {
    # $Name = "value" (or 'value') in a push script or its settings file; $null when empty or still PASTE_...
    if (-not (Test-Path $Path)) { return $null }
    try { $text = [IO.File]::ReadAllText($Path) } catch { return $null }
    $match = [regex]::Match($text, '(?m)^\s*\$' + $Name + '\s*=\s*["'']([^"''\r\n]*)["'']')
    if ($match.Success -and $match.Groups[1].Value -and -not $match.Groups[1].Value.StartsWith("PASTE_")) {
        return $match.Groups[1].Value
    }
    return $null
}

function Find-PushValue([string]$Name) {
    # From an older push set up on this computer: its settings file first, then values typed into an old script
    $desktop = [Environment]::GetFolderPath("Desktop")
    $files = @(
        (Join-Path $desktop "push-settings.ps1"),
        "C:\mgmg-push\push-settings.ps1",
        (Join-Path $desktop "push-ar-aging.ps1"),
        "C:\mgmg-push\push-ar-aging.ps1"
    )
    foreach ($file in $files) {
        $value = Read-PushValue $file $Name
        if ($value) { return $value }
    }
    return $null
}

function Find-OldGateway {
    # A gateway installed before on this computer: its package.json is named sap-b1-ai-gateway and its .env is there.
    # Looks in the top folders of C:, D:, E: (not Windows, Program Files, other users) and in this user's folder.
    $skip = @("Windows", "Program Files", "Program Files (x86)", "ProgramData", "Users", "Documents and Settings",
        "PerfLogs", "Recovery", "System Volume Information", '$Recycle.Bin', "AppData", "node_modules")
    $ErrorActionPreference = "Continue"
    $starts = @()
    foreach ($drive in @("C:\", "D:\", "E:\", "C:\Users\Public", $env:USERPROFILE)) {
        if (-not $drive -or -not (Test-Path -LiteralPath $drive)) { continue }
        $starts += @(Get-ChildItem -LiteralPath $drive -Directory -Force -ErrorAction SilentlyContinue |
            Where-Object { $skip -notcontains $_.Name })
    }
    foreach ($start in $starts) {
        $hits = @(Get-ChildItem -LiteralPath $start.FullName -Filter "package.json" -File -Recurse -Depth 3 -Force -ErrorAction SilentlyContinue)
        foreach ($hit in $hits) {
            if ($hit.FullName.IndexOf("\node_modules\", [StringComparison]::OrdinalIgnoreCase) -ge 0) { continue }
            if ($hit.DirectoryName -eq $GatewayDir) { continue }
            try { $text = [IO.File]::ReadAllText($hit.FullName) } catch { continue }
            if ($text -match '"name"\s*:\s*"sap-b1-ai-gateway"' -and (Test-Path (Join-Path $hit.DirectoryName ".env"))) {
                return $hit.DirectoryName
            }
        }
    }
    return $null
}

function Get-PortableNode {
    # The newest Node.js 24 for Windows x64 from nodejs.org, checked against its SHA-256 list; only node.exe is kept
    $base = "https://nodejs.org/dist/latest-v24.x"
    $sums = (Invoke-WebRequest -Uri "$base/SHASUMS256.txt" -UseBasicParsing -TimeoutSec 60).Content
    if ($sums -is [byte[]]) { $sums = [Text.Encoding]::ASCII.GetString($sums) }
    $match = [regex]::Match($sums, '(?m)^([0-9a-f]{64})\s+(node-v[0-9.]+-win-x64\.zip)\s*$')
    if (-not $match.Success) { throw "nodejs.org lists no Windows x64 zip" }
    $hash = $match.Groups[1].Value
    $name = $match.Groups[2].Value
    $work = Join-Path $Root "node-download"
    New-Item -ItemType Directory -Force -Path $work | Out-Null
    $zip = Join-Path $work $name
    Invoke-WebRequest -Uri "$base/$name" -OutFile $zip -UseBasicParsing -TimeoutSec 900
    if ((Get-FileHash -Path $zip -Algorithm SHA256).Hash.ToLowerInvariant() -ne $hash) {
        Remove-Item -Path $work -Recurse -Force
        throw "the download is damaged (its SHA-256 differs) -- run setup.ps1 again"
    }
    Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead($zip)
    try {
        $entry = $archive.Entries | Where-Object { $_.FullName -match '^node-v[0-9.]+-win-x64[\\/]node\.exe$' } | Select-Object -First 1
        if (-not $entry) { throw "node.exe is not in $name" }
        New-Item -ItemType Directory -Force -Path $NodeDir | Out-Null
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, (Join-Path $NodeDir "node.exe"), $true)
    } finally {
        $archive.Dispose()
    }
    Remove-Item -Path $work -Recurse -Force
    return (Join-Path $NodeDir "node.exe")
}

function Write-PushSettings([string]$ApiHost, [string]$Secret) {
    # The push talks to this folder's gateway with the key from gateway\.env
    $token = (Read-DotEnv)["API_TOKEN"]
    $lines = @(
        "# Made by setup.ps1 ($(Get-Date -Format 'dd.MM.yyyy HH:mm')). Stays on this computer: never in a chat or a repo.",
        "`$GatewayUrl = 'http://127.0.0.1:$(Get-GatewayPort)'",
        "`$GatewayToken = '$token'",
        "`$MgmgApiHost = '$ApiHost'",
        "`$PushSecret = '$Secret'",
        "# OMAI reads SAP data from the Command Center's database: no push of its own, leave this as it is.",
        "`$OmaiHost = 'PASTE_OMAI_HOST_HERE'"
    )
    Write-Utf8 $SettingsFile ($lines -join "`r`n")
    Protect-File $SettingsFile
}

Say "MGMG SAP gateway setup -- $(Get-Date -Format 'dd.MM.yyyy HH:mm') -- computer $env:COMPUTERNAME, user $env:USERNAME"
Get-ChildItem -Path $Root -Recurse -File -Include *.ps1, *.exe, *.node, *.dll -ErrorAction SilentlyContinue |
    Unblock-File -ErrorAction SilentlyContinue   # the zip came from the internet

# ------------------------------------------------------------------ 1. the folder
Say ""
Say "1. This folder: $Root"
$needed = @("gateway\src\server.js", "gateway\node_modules\@sap\hana-client\prebuilt\ntamd64\hana-client.node",
    "gateway\node_modules\express\package.json", "push\push-ar-aging.ps1")
$absent = @($needed | Where-Object { -not (Test-Path -LiteralPath (Join-Path $Root $_)) })
if ($absent.Count -gt 0) {
    Bad "missing: $($absent -join ', ') -- unzip the whole bundle again."
    exit 1
}
if ($Root.StartsWith($env:USERPROFILE, [StringComparison]::OrdinalIgnoreCase)) {
    Good "inside your own user folder (other users cannot read it)"
} else {
    Bad "not inside your own user folder -- better unzip it into $env:USERPROFILE (it will hold the HANA password)"
}

# ------------------------------------------------------------------ 2. Node.js
Say ""
Say "2. Node.js"
if (-not [Environment]::Is64BitOperatingSystem) {
    Bad "this Windows is 32-bit; SAP's HANA driver needs 64-bit Windows -- the gateway cannot run here."
    exit 1
}
$node = Find-Node
if (-not $node) {
    Say "   Not on this computer -- fetching the portable node.exe from nodejs.org (about 30 MB, checked by SHA-256) ..."
    try {
        $node = Get-PortableNode
    } catch {
        Bad "could not fetch it: $($_.Exception.Message)"
        Bad "Download 'Windows Standalone Binary (.zip)', x64, of Node.js 24 from https://nodejs.org/en/download,"
        Bad "put node.exe from it into $NodeDir and run setup.ps1 again."
        exit 1
    }
}
Good "$node ($(& $node --version))"

# ------------------------------------------------------------------ 3. the gateway's settings
Say ""
Say "3. The gateway's settings (gateway\.env)"
if (-not (Test-Path $EnvFile)) {
    Say "   Looking for a gateway installed earlier on this computer ..."
    $old = Find-OldGateway
    if ($old) {
        Copy-Item -Path (Join-Path $old ".env") -Destination $EnvFile
        Good "copied the settings of the gateway in $old"
    } else {
        $template = @(
            "# SAP HANA, the read-only user -- from the SAP administrator. Never send this file in a chat.",
            "HANA_SERVER=",
            "HANA_PORT=30015",
            "HANA_USER=",
            "HANA_PASSWORD=",
            "HANA_SCHEMA=MGM",
            "# The gateway answers on this computer only",
            "HOST=127.0.0.1",
            "PORT=3000",
            "# The push's key to the gateway -- made by setup.ps1, nothing to change",
            "API_TOKEN=$(New-Token)"
        )
        Write-Utf8 $EnvFile ($template -join "`r`n")
        Say "   No earlier gateway found on this computer -- made a new gateway\.env."
    }
}
Protect-File $EnvFile
$envValues = Read-DotEnv
$token = "$($envValues['API_TOKEN'])"
if ($token.Length -lt 24 -or $token -eq "CHANGE_ME_TO_A_LONG_RANDOM_TOKEN") { Set-DotEnvValue "API_TOKEN" (New-Token) }
if ($envValues["HOST"] -ne "127.0.0.1") { Set-DotEnvValue "HOST" "127.0.0.1" }   # never reachable from the network
$envValues = Read-DotEnv
$missing = @($HanaKeys | Where-Object { -not $envValues[$_] })
if ($missing.Count -gt 0) {
    Bad "fill in $($missing -join ', ') -- the read-only HANA user, from the SAP administrator. Notepad opens now."
    Bad "Save, close Notepad, then run setup.ps1 again."
    Start-Process -FilePath "notepad.exe" -ArgumentList "`"$EnvFile`""
    exit 2
}
Good "filled in; only you can read the file"

# ------------------------------------------------------------------ 4. HANA reachable?
Say ""
Say "4. Can this computer reach SAP HANA?"
$hanaHost = $envValues["HANA_SERVER"]
$hanaPort = 30015
if ("$($envValues['HANA_PORT'])" -match '^\d+$') { $hanaPort = [int]$envValues["HANA_PORT"] }
$client = New-Object System.Net.Sockets.TcpClient
$reached = $false
try {
    $wait = $client.BeginConnect($hanaHost, $hanaPort, $null, $null)
    if ($wait.AsyncWaitHandle.WaitOne(5000)) { $client.EndConnect($wait); $reached = $true }
} catch {
    $reached = $false
} finally {
    $client.Close()
}
if (-not $reached) {
    Bad "$($hanaHost) port $hanaPort does not answer from this computer: another network, a firewall, or a wrong"
    Bad "HANA_SERVER / HANA_PORT in gateway\.env. The gateway cannot work here until it answers."
    exit 1
}
Good "$($hanaHost) port $hanaPort answers"

# ------------------------------------------------------------------ 5. the push's settings
Say ""
Say "5. The push's settings (push\push-settings.ps1)"
$apiHost = Read-PushValue $SettingsFile "MgmgApiHost"
$secret = Read-PushValue $SettingsFile "PushSecret"
if (-not $apiHost) { $apiHost = Find-PushValue "MgmgApiHost" }
if (-not $secret) { $secret = Find-PushValue "PushSecret" }
if (-not $apiHost) { $apiHost = "mgmg-api-eeky.onrender.com" }
if (-not $secret) { $secret = "PASTE_SAP_PUSH_WEBHOOK_SECRET_HERE" }
Write-PushSettings $apiHost $secret
if ($secret.StartsWith("PASTE_")) {
    Bad "paste SAP_PUSH_WEBHOOK_SECRET (Render, environment group mgmg-shared) into `$PushSecret. Notepad opens now."
    Bad "Save, close Notepad, then run setup.ps1 again."
    Start-Process -FilePath "notepad.exe" -ArgumentList "`"$SettingsFile`""
    exit 2
}
Good "filled in; the gateway's key comes from gateway\.env; only you can read the file"

# ------------------------------------------------------------------ 6. the gateway
Say ""
Say "6. The SAP gateway"
$code = Invoke-GatewayHealth
if ($code -eq 401) {
    Bad "another program answers on port $(Get-GatewayPort) with a different key (an older gateway?)."
    Bad "Stop it, or put another PORT (e.g. 3001) into gateway\.env, then run setup.ps1 again."
    exit 1
}
if ($code -ne 200) {
    Say "   Starting it (hidden, no window) ..."
    if (-not (Start-Gateway)) { exit 1 }
}
Good "answers on http://127.0.0.1:$(Get-GatewayPort) and is connected to SAP HANA"

# ------------------------------------------------------------------ 7. the push, check only
Say ""
Say "7. The push -- a check only, it sends no data"
$global:LASTEXITCODE = 0
& (Join-Path $PushDir "push-ar-aging.ps1") -Check
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Say ""
Say "Set up. Use only this folder from now on (an older push-ar-aging.ps1 on the Desktop is not needed)."
Say "Next:"
Say "  1. Once, the catch-up (the days the push missed):"
Say "       powershell -ExecutionPolicy Bypass -File .\run.ps1 -CatchUpDays 92"
Say "  2. Every 30 minutes from now on (no administrator needed):"
Say "       powershell -ExecutionPolicy Bypass -File .\schedule.ps1"
