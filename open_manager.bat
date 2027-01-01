@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Virtualenv not found. Please run scripts\setup_windows.ps1 first.
  pause
  exit /b 1
)

".venv\Scripts\python.exe" "manager_ui.py"

if errorlevel 1 (
  echo.
  echo TTS Manager exited with an error.
  pause
)
