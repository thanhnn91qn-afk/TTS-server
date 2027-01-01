$ErrorActionPreference = "Stop"

$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
$LogDir = Join-Path $Root "logs"
$OutLog = Join-Path $LogDir "server.out.log"
$ErrLog = Join-Path $LogDir "server.err.log"

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
if (-not (Test-Path $OutLog)) {
    New-Item -ItemType File -Path $OutLog | Out-Null
}
if (-not (Test-Path $ErrLog)) {
    New-Item -ItemType File -Path $ErrLog | Out-Null
}

Write-Output "Watching server logs. Press Ctrl+C to stop watching."
Write-Output "Stdout: $OutLog"
Write-Output "Stderr: $ErrLog"
Write-Output ""

Get-Content $OutLog, $ErrLog -Tail 80 -Wait
