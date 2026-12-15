# Shared by setup.ps1, run.ps1 and schedule.ps1 (2026-12-15): the SAP gateway and the push on a computer where we
# have NO administrator rights. Everything stays in this one folder and runs as this user. Windows PowerShell 5.1.
#
# The folder (made by make_bundle.py):
#   gateway\   the SAP gateway (sap-gateway in the repo) with its packages installed; gateway\.env made by setup.ps1
#   push\      push-ar-aging.ps1 and the rest; push\push-settings.ps1 made by setup.ps1
#   node\      node.exe, fetched by setup.ps1 from nodejs.org when this computer has no Node.js 18 or newer
# The gateway listens on 127.0.0.1 only. gateway\.env and push\push-settings.ps1 hold the secrets: setup.ps1 leaves
# them readable by this user only, and no script prints their values.

$Root = $PSScriptRoot
$GatewayDir = Join-Path $Root "gateway"
$PushDir = Join-Path $Root "push"
$NodeDir = Join-Path $Root "node"
$EnvFile = Join-Path $GatewayDir ".env"
$SettingsFile = Join-Path $PushDir "push-settings.ps1"
$LogFile = Join-Path $GatewayDir "gateway.log"
$PidFile = Join-Path $GatewayDir "gateway.pid"
$TaskName = "MGMG SAP push"
$HanaKeys = @("HANA_SERVER", "HANA_PORT", "HANA_USER", "HANA_PASSWORD", "HANA_SCHEMA")

[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$ProgressPreference = "SilentlyContinue"   # Windows PowerShell 5.1 downloads crawl while the progress bar is drawn

function Say([string]$Text) { Write-Host $Text }
function Good([string]$Text) { Write-Host "  [ok] $Text" -ForegroundColor Green }
function Bad([string]$Text) { Write-Host "  [!] $Text" -ForegroundColor Yellow }

function Write-Utf8([string]$Path, [string]$Text) {
    # UTF-8 without a BOM: what node's dotenv and PowerShell both read
    [IO.File]::WriteAllText($Path, $Text + "`r`n", (New-Object Text.UTF8Encoding $false))
}

function Read-DotEnv {
    # KEY=VALUE lines of gateway\.env, for the checks here -- the values are never printed
    $values = @{}
    if (-not (Test-Path $EnvFile)) { return $values }
    foreach ($line in [IO.File]::ReadAllLines($EnvFile)) {
        if ($line -match '^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
            $key = $Matches[1]
            $value = $Matches[2].Trim()
            if ($value -match '^"(.*)"$' -or $value -match "^'(.*)'$") { $value = $Matches[1] }
            elseif ($value -match '^(.*?)\s+#') { $value = $Matches[1] }
            $values[$key] = $value
        }
    }
    return $values
}

function Set-DotEnvValue([string]$Key, [string]$Value) {
    $lines = @()
    if (Test-Path $EnvFile) { $lines = @([IO.File]::ReadAllLines($EnvFile)) }
    $found = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match ('^\s*' + [regex]::Escape($Key) + '\s*=')) {
            $lines[$i] = "$Key=$Value"
            $found = $true
        }
    }
    if (-not $found) { $lines += "$Key=$Value" }
    Write-Utf8 $EnvFile ($lines -join "`r`n")
}

function New-Token {
    # 32 random bytes as 64 hex characters: the key the push shows the gateway
    $bytes = New-Object byte[] 32
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($bytes)
    $rng.Dispose()
    return (($bytes | ForEach-Object { $_.ToString("x2") }) -join "")
}

function Protect-File([string]$Path) {
    # Readable by this user only (the HANA password, the push key). The user's SID, not a name that might not resolve
    $ErrorActionPreference = "Continue"
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    & icacls.exe $Path /inheritance:r /grant:r "*$($sid):(M)" *> $null
}

function Get-GatewayPort {
    $port = (Read-DotEnv)["PORT"]
    if ("$port" -match '^\d+$') { return [int]$port }
    return 3000
}

function Find-Node {
    # node.exe 18 or newer: this folder's own copy first, then one installed on the computer
    $ErrorActionPreference = "Continue"
    $candidates = @(Join-Path $NodeDir "node.exe")
    $onPath = Get-Command node.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($onPath) { $candidates += $onPath.Path }
    if ($env:ProgramFiles) { $candidates += (Join-Path $env:ProgramFiles "nodejs\node.exe") }
    foreach ($candidate in $candidates) {
        if (-not (Test-Path $candidate)) { continue }
        try { $version = "$(& $candidate --version 2>$null | Select-Object -First 1)" } catch { continue }
        if ($version -match '^v(\d+)\.' -and [int]$Matches[1] -ge 18) { return $candidate }
    }
    return $null
}

function Invoke-GatewayHealth {
    # The gateway's own /health: 200 = it answers and HANA works, 503 = it lost HANA, 401 = some other gateway
    # (another key), 0 = nothing answers
    $token = (Read-DotEnv)["API_TOKEN"]
    $url = "http://127.0.0.1:$(Get-GatewayPort)/health"
    try {
        $response = Invoke-WebRequest -Uri $url -Headers @{ Authorization = "Bearer $token" } -UseBasicParsing -TimeoutSec 20
        return [int]$response.StatusCode
    } catch [System.Net.WebException] {
        if ($_.Exception.Response) { return [int]$_.Exception.Response.StatusCode }
        return 0
    } catch {
        return 0
    }
}

function Stop-Gateway {
    # Only the gateway this folder started: its process id is in gateway.pid and its command line names this folder
    $ErrorActionPreference = "Continue"
    if (-not (Test-Path $PidFile)) { return }
    $id = "$(Get-Content -Path $PidFile -TotalCount 1)".Trim()
    Remove-Item -Path $PidFile -Force -ErrorAction SilentlyContinue
    if ($id -notmatch '^\d+$') { return }
    $process = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId = $id" -ErrorAction SilentlyContinue
    if ($process -and "$($process.CommandLine)".IndexOf($GatewayDir, [StringComparison]::OrdinalIgnoreCase) -ge 0) {
        & taskkill.exe /PID $id /T /F *> $null
        Start-Sleep -Seconds 1
    }
}

function Start-Gateway {
    # Starts the gateway hidden (no window) and waits until /health answers -- it connects to HANA first, then
    # listens: at most a minute. Its own lines (started, HANA errors -- never SAP data) go to gateway\gateway.log.
    $node = Find-Node
    if (-not $node) {
        Bad "node.exe not found -- run setup.ps1 first."
        return $false
    }
    Stop-Gateway
    $server = Join-Path $GatewayDir "src\server.js"
    $cmdArgs = '/d /c ""' + $node + '" "' + $server + '" > "' + $LogFile + '" 2>&1"'
    $process = Start-Process -FilePath (Join-Path $env:SystemRoot "System32\cmd.exe") -ArgumentList $cmdArgs `
        -WorkingDirectory $GatewayDir -WindowStyle Hidden -PassThru
    Set-Content -Path $PidFile -Value $process.Id -Encoding ASCII
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 2
        if ((Invoke-GatewayHealth) -eq 200) { return $true }
        if ($process.HasExited) { break }
    }
    Bad "the gateway did not start. Its last lines (gateway\gateway.log):"
    if (Test-Path $LogFile) {
        Get-Content -Path $LogFile -Tail 15 -Encoding UTF8 -ErrorAction SilentlyContinue |
            Where-Object { $_.Trim() -and $_ -notmatch "dotenv|injected env" } |
            ForEach-Object { Say "      $_" }
    }
    return $false
}
