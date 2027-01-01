$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"  # the progress bar makes downloads many times slower

$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $Root

# uv installs its own Python, so this works on a machine with no Python at all.
function Resolve-Uv {
    $candidates = @(
        (Join-Path $Root "tools\uv.exe"),
        (Join-Path $env:USERPROFILE ".local\bin\uv.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\uv\uv.exe")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) { return $candidate }
    }

    $onPath = Get-Command uv -ErrorAction SilentlyContinue
    if ($onPath) { return $onPath.Source }

    # Write-Host, not Write-Output: this function returns a path, and Write-Output
    # would make the message part of the returned value.
    Write-Host "uv not found. Downloading it into tools\ ..."
    $tools = Join-Path $Root "tools"
    New-Item -ItemType Directory -Force -Path $tools | Out-Null
    $zip = Join-Path $env:TEMP "uv-windows.zip"
    try {
        Invoke-WebRequest `
            -Uri "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip" `
            -OutFile $zip
        Expand-Archive -Path $zip -DestinationPath $tools -Force
        Remove-Item $zip -Force -ErrorAction SilentlyContinue
    } catch {
        Write-Host "Could not download uv: $_"
        return $null
    }

    $uv = Join-Path $tools "uv.exe"
    if (Test-Path $uv) { return $uv }
    return $null
}

# Fallback when uv cannot be fetched: any locally installed Python 3.10-3.12.
function Resolve-Python {
    $candidates = @()
    foreach ($version in @("312", "311", "310")) {
        $candidates += Join-Path $env:LOCALAPPDATA "Programs\Python\Python$version\python.exe"
    }
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) { return $candidate }
    }
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        foreach ($version in @("3.12", "3.11", "3.10")) {
            $found = & py "-$version" -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $found) { return $found.Trim() }
        }
    } catch {
        # no py launcher on this machine
    } finally {
        $ErrorActionPreference = $previous
    }
    return $null
}

$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"

function Test-Venv {
    if (-not (Test-Path $VenvPython)) { return $false }
    # relaxed preference: a broken venv writes to stderr, which would abort the script
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $VenvPython -c "import sys" 2>&1 | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    } finally {
        $ErrorActionPreference = $previous
    }
}

if (-not (Test-Venv)) {
    if (Test-Path $VenvPython) {
        Write-Output "Existing .venv does not run on this machine (copied from another PC?). Recreating it."
    }

    $uv = Resolve-Uv
    if ($uv) {
        Write-Output "Creating virtualenv with uv (it fetches Python 3.11 if needed)..."
        # uv writes progress to stderr; check exit codes explicitly instead.
        & $uv venv --python 3.11 --clear --force .venv
        if ($LASTEXITCODE -ne 0) { throw "uv could not create .venv (exit $LASTEXITCODE)." }
        & $uv pip install --python $VenvPython -r requirements.txt
        if ($LASTEXITCODE -ne 0) { throw "uv could not install dependencies (exit $LASTEXITCODE)." }
    } else {
        $python = Resolve-Python
        if (-not $python) {
            throw "No uv and no Python 3.10-3.12 on this machine. Install Python 3.11 from https://www.python.org/downloads/ or give this machine internet access so uv can be downloaded."
        }
        Write-Output "Creating virtualenv with $python"
        & $python -m venv --clear .venv
        & $VenvPython -m pip install --upgrade pip setuptools wheel
        & $VenvPython -m pip install -r requirements.txt
    }
} else {
    Write-Output "Existing .venv works. Updating dependencies..."
    & $VenvPython -m ensurepip | Out-Null  # a .venv made by uv has no pip
    & $VenvPython -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw "pip could not install dependencies (exit $LASTEXITCODE)." }
}

if (-not (Test-Venv)) {
    throw "Virtualenv still not usable after setup."
}

New-Item -ItemType Directory -Force -Path models, voices, hf-cache | Out-Null

# Piper stays as the offline fallback engine.
if (-not (Test-Path "piper\piper.exe")) {
    $zip = Join-Path $env:TEMP "piper_windows_amd64.zip"
    Invoke-WebRequest `
        -Uri "https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_windows_amd64.zip" `
        -OutFile $zip

    if (Test-Path piper) { Remove-Item -Recurse -Force piper }
    if (Test-Path piper_tmp) { Remove-Item -Recurse -Force piper_tmp }

    Expand-Archive -Path $zip -DestinationPath piper_tmp -Force
    Move-Item -Path piper_tmp\piper -Destination piper
    Remove-Item -Recurse -Force piper_tmp
}

if (-not (Test-Path "models\vi_VN-vais1000-medium.onnx")) {
    Invoke-WebRequest `
        -Uri "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/vi/vi_VN/vais1000/medium/vi_VN-vais1000-medium.onnx?download=true" `
        -OutFile "models\vi_VN-vais1000-medium.onnx"

    Invoke-WebRequest `
        -Uri "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/vi/vi_VN/vais1000/medium/vi_VN-vais1000-medium.onnx.json?download=true" `
        -OutFile "models\vi_VN-vais1000-medium.onnx.json"
}

Write-Output ""
Write-Output "Setup completed."
if (-not (Test-Path "hf-cache\hub")) {
    Write-Output "The VieNeu model (~500 MB) downloads into hf-cache\ on the first server start."
}
