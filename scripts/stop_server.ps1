param(
    [int]$Port = 8000
)

$ErrorActionPreference = "Stop"
. "$PSScriptRoot\server_process.ps1"

$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
$PidFile = Join-Path $Root ".runtime\server.pid"

$Stopped = $false
if (Test-Path $PidFile) {
    $PidValue = Get-Content $PidFile -ErrorAction SilentlyContinue
    if (Get-ServerProcess $PidValue) {
        Stop-Process -Id $PidValue -Force
        Write-Output "Server stopped. PID: $PidValue"
        $Stopped = $true
    }
    Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
}

if (-not $Stopped) {
    # Started some other way, or the PID file was stale.
    $Owner = Get-PortOwner $Port
    if (-not $Owner) {
        Write-Output "Server is not running."
    } elseif (Get-ServerProcess $Owner) {
        Stop-Process -Id $Owner -Force
        Write-Output "Server stopped by port lookup. PID: $Owner"
    } else {
        Write-Output "Port $Port belongs to another program (PID $Owner). Left it alone."
    }
}
