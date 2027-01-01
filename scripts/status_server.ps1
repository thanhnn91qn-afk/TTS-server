param(
    [int]$Port = 8000
)

$ErrorActionPreference = "Stop"
. "$PSScriptRoot\server_process.ps1"

$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
$PidFile = Join-Path $Root ".runtime\server.pid"
$OutLog = Join-Path $Root "logs\server.out.log"
$ErrLog = Join-Path $Root "logs\server.err.log"

if (Test-Path $PidFile) {
    $PidValue = Get-Content $PidFile -ErrorAction SilentlyContinue
    if (Get-ServerProcess $PidValue) {
        Write-Output "Process: running"
        Write-Output "PID: $PidValue"
    } else {
        Write-Output "Process: stopped (stale PID file exists)"
    }
} else {
    $PortOwner = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($PortOwner) {
        Write-Output "Process: running (not tracked by PID file)"
        Write-Output "PID: $($PortOwner.OwningProcess)"
    } else {
        Write-Output "Process: stopped"
    }
}

try {
    $Health = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 3
    Write-Output "HTTP: healthy"
    Write-Output "Backend: $($Health.backend)"
    Write-Output "Model loaded: $($Health.model_loaded)"
    Write-Output "Model name: $($Health.model_name)"
} catch {
    Write-Output "HTTP: not responding on http://localhost:$Port"
}

Write-Output "URL: http://localhost:$Port"
Write-Output "Stdout log: $OutLog"
Write-Output "Stderr log: $ErrLog"
