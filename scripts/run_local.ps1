$ErrorActionPreference = "Stop"

& "$PSScriptRoot\start_server.ps1"

Write-Output ""
Write-Output "This window can be closed. The server keeps running in the background."
Write-Output "Use .\scripts\status_server.ps1 to check it, or .\scripts\stop_server.ps1 to stop it."
