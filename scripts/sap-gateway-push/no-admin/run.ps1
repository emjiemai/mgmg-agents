# One run (2026-12-15, no administrator rights needed): the SAP gateway must answer -- it is started hidden when it
# doesn't -- then SAP data goes to the Command Center. schedule.ps1 runs this every 30 minutes. By hand:
#   powershell -ExecutionPolicy Bypass -File .\run.ps1                   # a normal push
#   powershell -ExecutionPolicy Bypass -File .\run.ps1 -CatchUpDays 92   # once, after the push was off (at most 92)
#   powershell -ExecutionPolicy Bypass -File .\run.ps1 -Check            # checks only, sends no data
# Exit code: 0 = done, 1 = a problem (shown above), 2 = not set up yet (setup.ps1).

param([switch]$Check, [ValidateRange(0, 92)][int]$CatchUpDays = 0)

. (Join-Path $PSScriptRoot "lib.ps1")

if (-not (Test-Path $EnvFile) -or -not (Test-Path $SettingsFile)) {
    Bad "not set up yet -- run setup.ps1 first."
    exit 2
}

$code = Invoke-GatewayHealth
if ($code -eq 401) {
    Bad "another program answers on port $(Get-GatewayPort) with a different key -- run setup.ps1 to see what to do."
    exit 1
}
if ($code -ne 200) {
    if ($code -eq 503) { Say "The SAP gateway lost its HANA connection -- starting it again ..." }
    else { Say "Starting the SAP gateway (hidden) ..." }
    if (-not (Start-Gateway)) { exit 1 }
}

$global:LASTEXITCODE = 0
& (Join-Path $PushDir "push-ar-aging.ps1") -Check:$Check -CatchUpDays $CatchUpDays
exit $LASTEXITCODE
