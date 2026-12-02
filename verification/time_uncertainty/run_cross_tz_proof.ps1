# Reproduces the host-timezone independence proof for the Plaso time
# uncertainty chain.
#
# Runs verify_time_uncertainty.py twice against the SAME evidence path with
# the process local timezone forced to UTC and to US Pacific (the POSIX TZ
# string is honored by the C runtime used by Python's time.localtime on
# Windows), then compares the TZ-independent semantic report blocks.
#
# Only synthetic temporary evidence under $BaseDir is created; no real disk
# or user logs are read.

param(
    [string]$Python = "python",
    [string]$BaseDir = (Join-Path $env:TEMP "plaso_uc_cross_tz")
)

$ErrorActionPreference = "Stop"
$Harness = Join-Path $PSScriptRoot "verify_time_uncertainty.py"
$Comparator = Join-Path $PSScriptRoot "compare_reports.py"
$SharedWorkDir = Join-Path $BaseDir "shared_evidence"
$ReportUtc = Join-Path $BaseDir "cross_utc.json"
$ReportPacific = Join-Path $BaseDir "cross_pacific.json"

New-Item -ItemType Directory -Force -Path $BaseDir | Out-Null

function Invoke-HarnessUnderTz {
    param(
        [string]$TimeZone,
        [string]$ReportPath
    )

    if (Test-Path $SharedWorkDir) {
        Remove-Item -Recurse -Force -LiteralPath $SharedWorkDir
    }

    $env:TZ = $TimeZone
    try {
        & $Python $Harness --work-dir $SharedWorkDir --report-path $ReportPath
        if ($LASTEXITCODE -ne 0) {
            throw "Verification harness failed under TZ=$TimeZone (exit $LASTEXITCODE)."
        }
    }
    finally {
        Remove-Item Env:\TZ -ErrorAction SilentlyContinue
    }
}

Write-Host "=== Run 1/2: host timezone UTC (TZ=UTC0) ==="
Invoke-HarnessUnderTz -TimeZone "UTC0" -ReportPath $ReportUtc

Write-Host "=== Run 2/2: host timezone US Pacific (TZ=PST8PDT,...) ==="
Invoke-HarnessUnderTz -TimeZone "PST8PDT,M3.2.0/2,M11.1.0/2" -ReportPath $ReportPacific

Write-Host "=== Comparing semantic reports ==="
& $Python $Comparator $ReportUtc $ReportPacific
if ($LASTEXITCODE -ne 0) {
    throw "Cross-timezone comparison failed."
}

Write-Host "Cross-timezone proof succeeded. Reports:"
Write-Host "  $ReportUtc"
Write-Host "  $ReportPacific"
