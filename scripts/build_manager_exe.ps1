$ErrorActionPreference = "Stop"

$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $Root

$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    throw "Virtualenv not found. Run .\scripts\setup_windows.ps1 first."
}

& $Python -m ensurepip | Out-Null  # a .venv made by uv has no pip
& $Python -m pip install --quiet pyinstaller
if ($LASTEXITCODE -ne 0) { throw "Could not install PyInstaller (exit $LASTEXITCODE)." }

& $Python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name TTS-Manager `
    --exclude-module numpy `
    --exclude-module yaml `
    --distpath build\dist `
    --workpath build\work `
    --specpath build `
    manager_ui.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed (exit $LASTEXITCODE). Is TTS-Manager.exe still open?" }

Copy-Item -Path "build\dist\TTS-Manager.exe" -Destination "TTS-Manager.exe" -Force

Write-Output ""
Write-Output "Built TTS-Manager.exe in the project root."
Write-Output "Keep it there: it looks for scripts\ and logs\ next to itself."
