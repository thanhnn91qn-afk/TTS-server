# Shared by start/stop/status. Returns the process only when it really is this server:
# after a reboot Windows may hand the PID saved in server.pid to an unrelated program.
function Get-ServerProcess([string]$Id) {
    if ($Id -notmatch '^\s*\d+\s*$') { return $null }
    $process = Get-CimInstance Win32_Process -Filter "ProcessId=$($Id.Trim())" -ErrorAction SilentlyContinue
    if ($process -and $process.CommandLine -match "-m (app\.serve|uvicorn app\.main:app)") { return $process }
    return $null
}

function Get-PortOwner([int]$Port) {
    return Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1 -ExpandProperty OwningProcess
}
