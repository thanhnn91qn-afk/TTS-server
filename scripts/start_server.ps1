param(
    [int]$Port = 8000
)

$ErrorActionPreference = "Stop"
. "$PSScriptRoot\server_process.ps1"

$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $Root

$RuntimeDir = Join-Path $Root ".runtime"
$LogDir = Join-Path $Root "logs"
$PidFile = Join-Path $RuntimeDir "server.pid"
$OutLog = Join-Path $LogDir "server.out.log"
$ErrLog = Join-Path $LogDir "server.err.log"
$Python = Join-Path $Root ".venv\Scripts\python.exe"

New-Item -ItemType Directory -Force -Path $RuntimeDir, $LogDir | Out-Null

if (-not (Test-Path $Python)) {
    throw "Virtualenv not found. Run .\scripts\setup_windows.ps1 first."
}

# A .venv copied from another PC still contains python.exe, but it points at a Python
# install that does not exist here. Catch that with a clear message.
# The probe runs with ErrorActionPreference relaxed: a failing native command writing to
# stderr would otherwise abort the script with PowerShell's own unhelpful error.
function Test-PythonRuns([string]$Exe) {
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $Exe -c "import sys" 2>&1 | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    } finally {
        $ErrorActionPreference = $previous
    }
}

if (-not (Test-PythonRuns $Python)) {
    throw ".venv khong chay duoc tren may nay (thuong do copy .venv tu may khac). Chay: .\scripts\setup_windows.ps1 de tao lai moi truong."
}

if (Test-Path $PidFile) {
    $ExistingPid = Get-Content $PidFile -ErrorAction SilentlyContinue
    if (Get-ServerProcess $ExistingPid) {
        Write-Output "Server is already running. PID: $ExistingPid"
        Write-Output "URL: http://localhost:$Port"
        Write-Output "Check status: .\scripts\status_server.ps1"
        exit 0
    }
}

$PortOwner = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($PortOwner) {
    try {
        Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 3 | Out-Null
        $PortOwner.OwningProcess | Set-Content $PidFile
        Write-Output "Server is already running on port $Port. Adopted PID: $($PortOwner.OwningProcess)"
        Write-Output "URL: http://localhost:$Port"
        Write-Output "Status: .\scripts\status_server.ps1"
        Write-Output "Stop: .\scripts\stop_server.ps1"
        exit 0
    } catch {
        throw "Port $Port is already in use by PID $($PortOwner.OwningProcess). Stop it or choose another port."
    }
}

# Vietnamese voice names are logged, so the child process must write UTF-8.
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

# Keep the downloaded VieNeu model inside the project folder, so copying the folder to
# another machine carries the model with it instead of re-downloading ~500 MB.
$env:HF_HOME = Join-Path $Root "hf-cache"

$Args = @("-m", "app.serve", "--port", "$Port")
$Process = Start-Process `
    -FilePath $Python `
    -ArgumentList $Args `
    -WorkingDirectory $Root `
    -RedirectStandardOutput $OutLog `
    -RedirectStandardError $ErrLog `
    -WindowStyle Hidden `
    -PassThru

$Process.Id | Set-Content $PidFile
Start-Sleep -Seconds 2

$StartedProcess = Get-Process -Id $Process.Id -ErrorAction SilentlyContinue
if (-not $StartedProcess) {
    Write-Output "Server failed to start. Error log:"
    if (Test-Path $ErrLog) {
        Get-Content $ErrLog -Tail 40
    }
    exit 1
}

Write-Output "Server started."
Write-Output "PID: $($Process.Id)"
Write-Output "URL: http://localhost:$Port"
Write-Output "Status: .\scripts\status_server.ps1"
Write-Output "Logs: .\scripts\watch_logs.ps1"
Write-Output "Stop: .\scripts\stop_server.ps1"
